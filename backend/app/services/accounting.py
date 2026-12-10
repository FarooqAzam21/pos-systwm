from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.accounting import Account, AccountMapping, AccountType, AccountingPeriod, JournalEntry, JournalLine, JournalStatus
from app.models.payment import PaymentMethod
from app.services.audit import record_audit

ZERO = Decimal("0.00")
CENT = Decimal("0.01")
DEFAULTS = {
    "cash": ("1000", "Cash", AccountType.ASSET),
    "bank": ("1010", "Bank", AccountType.ASSET),
    "accounts_receivable": ("1100", "Accounts Receivable", AccountType.ASSET),
    "inventory": ("1200", "Inventory", AccountType.ASSET),
    "purchase_tax": ("1300", "Input Tax", AccountType.ASSET),
    "supplier_advances": ("1400", "Supplier Advances", AccountType.ASSET),
    "accounts_payable": ("2000", "Accounts Payable", AccountType.LIABILITY),
    "tax_payable": ("2100", "Tax Payable", AccountType.LIABILITY),
    "customer_advances": ("2200", "Customer Advances", AccountType.LIABILITY),
    "opening_equity": ("3000", "Owner's Equity", AccountType.EQUITY),
    "sales_revenue": ("4000", "Sales Revenue", AccountType.REVENUE),
    "sales_returns": ("4010", "Sales Returns", AccountType.REVENUE),
    "sales_discounts": ("4020", "Sales Discounts", AccountType.REVENUE),
    "cost_of_goods_sold": ("5000", "Cost of Goods Sold", AccountType.EXPENSE),
    "purchase_discounts": ("5010", "Purchase Discounts", AccountType.EXPENSE),
    "purchase_returns": ("5020", "Purchase Returns", AccountType.EXPENSE),
    "stock_loss": ("5030", "Inventory Loss", AccountType.EXPENSE),
    "operating_expense": ("6000", "Operating Expenses", AccountType.EXPENSE),
    "stock_adjustment_gain": ("7000", "Inventory Adjustment Gain", AccountType.REVENUE),
    "opening_clearing": ("9999", "Opening Balances Clearing", AccountType.EQUITY),
    "party_adjustments": ("9800", "Party Adjustments Clearing", AccountType.EQUITY),
}


def money(value) -> Decimal:
    return Decimal(str(value or 0)).quantize(CENT)


def ensure_defaults(db: Session, business_id, created_by, on_date: date) -> dict[str, Account]:
    accounts = {}
    for key, (code, name, kind) in DEFAULTS.items():
        account = db.scalar(select(Account).where(Account.business_id == business_id, Account.code == code).with_for_update())
        if account is None:
            account = Account(business_id=business_id, code=code, name=name, account_type=kind, is_system=True)
            db.add(account)
            db.flush()
        if account.account_type != kind:
            raise HTTPException(status_code=409, detail=f"Default accounting account {code} has an incompatible type; review the Chart of Accounts")
        accounts[key] = account
        if db.scalar(select(AccountMapping.id).where(AccountMapping.business_id == business_id, AccountMapping.mapping_key == key)) is None:
            db.add(AccountMapping(business_id=business_id, mapping_key=key, account_id=account.id))

    # SessionLocal disables autoflush. Flush seeded mappings before a caller
    # queries for one (for example, the first sale in an existing business).
    db.flush()

    period = db.scalars(select(AccountingPeriod).where(AccountingPeriod.business_id == business_id,
        AccountingPeriod.starts_on <= on_date, AccountingPeriod.ends_on >= on_date).with_for_update()).all()
    if not period:
        year = on_date.year
        starts, ends = date(year, 1, 1), date(year, 12, 31)
        overlap = db.scalar(select(AccountingPeriod.id).where(AccountingPeriod.business_id == business_id,
            AccountingPeriod.starts_on <= ends, AccountingPeriod.ends_on >= starts))
        if overlap:
            raise HTTPException(status_code=422, detail="Transaction date is outside configured accounting periods")
        db.add(AccountingPeriod(business_id=business_id, name=f"FY {year}", starts_on=starts, ends_on=ends, created_by=created_by))
        db.flush()
    elif len(period) != 1:
        raise HTTPException(status_code=409, detail="Accounting periods overlap for this transaction date")
    return accounts


def mapping_account(db: Session, business_id, key: str, on_date: date, created_by):
    accounts = ensure_defaults(db, business_id, created_by, on_date)
    mapping = db.scalar(select(AccountMapping).where(AccountMapping.business_id == business_id,
        AccountMapping.mapping_key == key))
    if mapping is None:
        raise HTTPException(status_code=422, detail=f"Accounting mapping '{key}' is not configured")
    account = db.scalar(select(Account).where(Account.id == mapping.account_id, Account.business_id == business_id))
    if account is None or not account.is_active:
        raise HTTPException(status_code=422, detail=f"Mapped account for '{key}' is missing or inactive")
    return account


def ensure_expense_mapping(db: Session, business_id, category_id, on_date, created_by):
    key = f"expense_category:{category_id}"
    if db.scalar(select(AccountMapping.id).where(AccountMapping.business_id == business_id, AccountMapping.mapping_key == key)) is None:
        default = mapping_account(db, business_id, "operating_expense", on_date, created_by)
        db.add(AccountMapping(business_id=business_id, mapping_key=key, account_id=default.id))
        db.flush()
    return mapping_account(db, business_id, key, on_date, created_by)


def post_transaction(db: Session, business_id, created_by, *, day: date, source_type: str, source_id,
                    description: str, journal_type: str, lines: list[dict]):
    """Post an immutable, balanced source journal inside the caller's transaction."""
    source_id = str(source_id)
    existing = db.scalar(select(JournalEntry).where(JournalEntry.business_id == business_id,
        JournalEntry.source_type == source_type, JournalEntry.source_id == source_id).with_for_update())
    if existing:
        return existing
    ensure_defaults(db, business_id, created_by, day)
    period = db.scalar(select(AccountingPeriod).where(AccountingPeriod.business_id == business_id,
        AccountingPeriod.starts_on <= day, AccountingPeriod.ends_on >= day).with_for_update())
    if period is None:
        raise HTTPException(status_code=422, detail="No accounting period covers this transaction date")
    if period.is_closed:
        raise HTTPException(status_code=422, detail="Accounting period is closed")
    resolved = []
    debit_total = credit_total = ZERO
    for item in lines:
        debit, credit = money(item.get("debit")), money(item.get("credit"))
        if debit == ZERO and credit == ZERO:
            continue
        if debit < ZERO or credit < ZERO or ((debit > ZERO) == (credit > ZERO)):
            raise HTTPException(status_code=422, detail="Journal lines must have either a debit or a credit")
        account = mapping_account(db, business_id, item["mapping"], day, created_by)
        debit_total += debit
        credit_total += credit
        resolved.append((account, debit, credit, item))
    if not resolved or debit_total <= ZERO or debit_total != credit_total:
        raise HTTPException(status_code=422, detail="Generated accounting journal is not balanced")
    entry = JournalEntry(business_id=business_id, period_id=period.id,
        reference=f"AUTO-{uuid4().hex[:12].upper()}", journal_type=journal_type, transaction_date=day,
        description=description[:500], source_type=source_type, source_id=source_id,
        status=JournalStatus.POSTED, created_by=created_by, posted_by=created_by,
        posted_at=datetime.now(timezone.utc))
    db.add(entry)
    db.flush()
    for account, debit, credit, item in resolved:
        db.add(JournalLine(business_id=business_id, journal_entry_id=entry.id, account_id=account.id,
            debit=debit, credit=credit, description=item.get("description"), party_type=item.get("party_type"),
            party_id=item.get("party_id"), branch_id=item.get("branch_id")))
    record_audit(db, business_id, created_by, "post", "journal_entry", entry.id,
        f"Automatically posted {journal_type} source {source_type}:{source_id}")
    db.flush()
    return entry


def cash_mapping(method) -> str:
    method = method.value if isinstance(method, PaymentMethod) else str(method)
    return "cash" if method == PaymentMethod.CASH.value else "bank"


def post_sale(db: Session, user, sale):
    total = money(sale.total_amount)
    discount = money(sale.discount)
    tax = money(sale.tax)
    subtotal = money(sale.subtotal)
    cogs = money(sale.cogs_amount)
    lines = [
        {"mapping": "accounts_receivable", "debit": total, "credit": 0, "party_type": "customer", "party_id": sale.customer_id},
        {"mapping": "sales_discounts", "debit": discount, "credit": 0},
        {"mapping": "sales_revenue", "debit": 0, "credit": subtotal},
        {"mapping": "tax_payable", "debit": 0, "credit": tax},
        {"mapping": "cost_of_goods_sold", "debit": cogs, "credit": 0},
        {"mapping": "inventory", "debit": 0, "credit": cogs},
    ]
    return post_transaction(db, user.business_id, user.id, day=sale.sale_date.date() if isinstance(sale.sale_date, datetime) else sale.sale_date,
        source_type="sale", source_id=sale.id, description=f"Sale {sale.invoice_number}", journal_type="sales", lines=lines)


def post_purchase(db: Session, user, purchase, lines_data):
    lines = [
        {"mapping": "inventory", "debit": money(purchase.subtotal), "credit": 0, "description": "Inventory received"},
        {"mapping": "purchase_tax", "debit": money(purchase.tax), "credit": 0},
        {"mapping": "accounts_payable", "debit": 0, "credit": money(purchase.total_amount), "party_type": "supplier", "party_id": purchase.supplier_id},
        {"mapping": "purchase_discounts", "debit": 0, "credit": money(purchase.discount)},
    ]
    return post_transaction(db, user.business_id, user.id, day=purchase.purchase_date,
        source_type="purchase", source_id=purchase.id, description=f"Purchase {purchase.invoice_number}", journal_type="purchase", lines=lines)


def post_payment(db: Session, user, payment, allocations):
    allocated = sum((money(row.amount) for row in allocations), ZERO)
    advance = money(payment.amount) - allocated
    cash = cash_mapping(payment.payment_method)
    if payment.payment_type.value == "incoming":
        advance_key = "customer_advances"
        lines = [
            {"mapping": cash, "debit": money(payment.amount), "credit": 0, "description": "Customer receipt"},
            {"mapping": "accounts_receivable", "debit": 0, "credit": allocated, "party_type": "customer", "party_id": payment.customer_id},
            {"mapping": advance_key, "debit": 0, "credit": advance, "party_type": "customer", "party_id": payment.customer_id},
        ]
    else:
        lines = [
            {"mapping": "accounts_payable", "debit": allocated, "credit": 0, "party_type": "supplier", "party_id": payment.supplier_id},
            {"mapping": "supplier_advances", "debit": advance, "credit": 0, "party_type": "supplier", "party_id": payment.supplier_id},
            {"mapping": cash, "debit": 0, "credit": money(payment.amount), "description": "Supplier disbursement"},
        ]
    when = payment.payment_date.date() if isinstance(payment.payment_date, datetime) else payment.payment_date
    return post_transaction(db, user.business_id, user.id, day=when, source_type="payment", source_id=payment.id,
        description=payment.notes or "Party payment", journal_type="cash" if cash == "cash" else "bank", lines=lines)


def post_sale_return(db: Session, user, record, sale, return_items, debt_reduction, cash_refund, refund_method="cash"):
    amount = money(record.refund_amount)
    debt_reduction, cash_refund = money(debt_reduction), money(cash_refund)
    original_total = money(sale.total_amount) + amount
    tax_return = money(amount * money(sale.tax) / original_total) if original_total else ZERO
    cogs = sum((money(row[4]) for row in return_items), ZERO)
    lines = [
        {"mapping": "sales_returns", "debit": amount - tax_return, "credit": 0},
        {"mapping": "tax_payable", "debit": tax_return, "credit": 0},
        {"mapping": "accounts_receivable", "debit": 0, "credit": debt_reduction, "party_type": "customer", "party_id": sale.customer_id},
        {"mapping": cash_mapping(refund_method), "debit": 0, "credit": cash_refund, "description": "Customer refund"},
        {"mapping": "inventory", "debit": cogs, "credit": 0},
        {"mapping": "cost_of_goods_sold", "debit": 0, "credit": cogs},
    ]
    day = record.created_at.date() if record.created_at else date.today()
    return post_transaction(db, user.business_id, user.id, day=day, source_type="sale_return", source_id=record.id,
        description=f"Return for sale {sale.invoice_number}", journal_type="sales", lines=lines)


def post_purchase_return(db: Session, user, record, purchase, return_items):
    amount = money(record.amount)
    credit_advance = money(record.supplier_credit)
    payable_reduction = amount - credit_advance
    inventory_cost = sum((money(Decimal(quantity) * Decimal(product.cost_price)) for _line, product, quantity, _amount in return_items), ZERO)
    difference = amount - inventory_cost
    lines = [
        {"mapping": "accounts_payable", "debit": payable_reduction, "credit": 0, "party_type": "supplier", "party_id": purchase.supplier_id},
        {"mapping": "supplier_advances", "debit": credit_advance, "credit": 0, "party_type": "supplier", "party_id": purchase.supplier_id},
        {"mapping": "inventory", "debit": 0, "credit": inventory_cost},
        {"mapping": "purchase_returns", "debit": 0 if difference > ZERO else -difference, "credit": difference if difference > ZERO else 0},
    ]
    day = record.created_at.date() if record.created_at else date.today()
    return post_transaction(db, user.business_id, user.id, day=day, source_type="purchase_return", source_id=record.id,
        description=f"Purchase return {purchase.invoice_number}", journal_type="purchase", lines=lines)


def post_later_advance_allocation(db: Session, user, payment, allocation):
    if payment.customer_id:
        lines = [
            {"mapping": "customer_advances", "debit": allocation.amount, "credit": 0, "party_type": "customer", "party_id": payment.customer_id},
            {"mapping": "accounts_receivable", "debit": 0, "credit": allocation.amount, "party_type": "customer", "party_id": payment.customer_id},
        ]
    elif payment.supplier_id:
        lines = [
            {"mapping": "accounts_payable", "debit": allocation.amount, "credit": 0, "party_type": "supplier", "party_id": payment.supplier_id},
            {"mapping": "supplier_advances", "debit": 0, "credit": allocation.amount, "party_type": "supplier", "party_id": payment.supplier_id},
        ]
    else:
        raise HTTPException(status_code=409, detail="Payment is not attached to a customer or supplier")
    return post_transaction(db, user.business_id, user.id,
        day=date.today(),
        source_type="advance_allocation", source_id=allocation.id, description="Apply payment advance to invoice",
        journal_type="general", lines=lines)


def post_expense(db: Session, user, expense, revision=False):
    day = expense.expense_date
    expense_account = ensure_expense_mapping(db, user.business_id, expense.category_id, day, user.id)
    cash = cash_mapping(expense.payment_method)
    source_type = "expense_revision" if revision else "expense"
    source_id = expense.id if source_type == "expense" else f"{expense.id}:{uuid4()}"
    return post_transaction(db, user.business_id, user.id, day=day, source_type=source_type, source_id=source_id,
        description=expense.description, journal_type="cash" if cash == "cash" else "bank", lines=[
            {"mapping": f"expense_category:{expense.category_id}", "debit": expense.amount, "credit": 0},
            {"mapping": cash, "debit": 0, "credit": expense.amount},
        ])


def reverse_entry(db: Session, user, entry: JournalEntry, reason: str):
    if entry.status != JournalStatus.POSTED:
        raise HTTPException(status_code=409, detail="Only posted accounting entries can be reversed")
    if db.scalar(select(JournalEntry.id).where(JournalEntry.business_id == user.business_id, JournalEntry.reversal_of == entry.id)):
        raise HTTPException(status_code=409, detail="Accounting entry has already been reversed")
    day = date.today()
    ensure_defaults(db, user.business_id, user.id, day)
    period = db.scalar(select(AccountingPeriod).where(AccountingPeriod.business_id == user.business_id,
        AccountingPeriod.starts_on <= day, AccountingPeriod.ends_on >= day).with_for_update())
    if period is None or period.is_closed:
        raise HTTPException(status_code=422, detail="An open accounting period is required to reverse this entry")
    original_lines = db.scalars(select(JournalLine).where(JournalLine.business_id == user.business_id,
        JournalLine.journal_entry_id == entry.id)).all()
    reversal = JournalEntry(business_id=user.business_id, period_id=period.id,
        reference=f"AUTO-{uuid4().hex[:12].upper()}", journal_type=entry.journal_type, transaction_date=day,
        description=f"Reversal: {reason}"[:500], source_type="reversal", source_id=str(entry.id),
        status=JournalStatus.POSTED, reversal_of=entry.id, created_by=user.id, posted_by=user.id,
        posted_at=datetime.now(timezone.utc))
    db.add(reversal)
    db.flush()
    for line in original_lines:
        db.add(JournalLine(business_id=user.business_id, journal_entry_id=reversal.id, account_id=line.account_id,
            debit=line.credit, credit=line.debit, description=f"Reversal of {entry.reference}", party_type=line.party_type,
            party_id=line.party_id, branch_id=line.branch_id))
    entry.status = JournalStatus.REVERSED
    record_audit(db, user.business_id, user.id, "reverse", "journal_entry", entry.id,
        f"Reversed {entry.reference}: {reason}")
    db.flush()
    return reversal


def reverse_current_expense_posting(db: Session, user, expense, reason: str):
    candidates = db.scalars(select(JournalEntry).where(JournalEntry.business_id == user.business_id,
        JournalEntry.status == JournalStatus.POSTED,
        ((JournalEntry.source_type == "expense") & (JournalEntry.source_id == str(expense.id))) |
        ((JournalEntry.source_type == "expense_revision") & (JournalEntry.source_id.like(f"{expense.id}:%")))
    ).order_by(JournalEntry.created_at.desc())).all()
    if candidates:
        reverse_entry(db, user, candidates[0], reason)


def post_stock_movement(db: Session, user, movement, product_name: str):
    kind = movement.movement_type.value
    if kind not in {"opening_stock", "adjustment_in", "adjustment_out", "damage"}:
        return None
    value = money(Decimal(movement.quantity) * Decimal(movement.unit_cost or 0))
    if value <= ZERO:
        return None
    if kind == "opening_stock":
        lines = [{"mapping": "inventory", "debit": value, "credit": 0}, {"mapping": "opening_clearing", "debit": 0, "credit": value}]
        journal_type = "opening"
    elif kind == "adjustment_in":
        lines = [{"mapping": "inventory", "debit": value, "credit": 0}, {"mapping": "stock_adjustment_gain", "debit": 0, "credit": value}]
        journal_type = "general"
    else:
        lines = [{"mapping": "stock_loss", "debit": value, "credit": 0}, {"mapping": "inventory", "debit": 0, "credit": value}]
        journal_type = "general"
    day = movement.created_at.date() if movement.created_at else date.today()
    return post_transaction(db, user.business_id, user.id, day=day, source_type="stock_movement", source_id=movement.id,
        description=f"Inventory {kind}: {product_name}", journal_type=journal_type, lines=lines)
