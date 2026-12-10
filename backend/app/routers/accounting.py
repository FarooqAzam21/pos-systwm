from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database.session import get_db
from app.dependencies.auth import Permission, require_permission
from app.models.accounting import Account, AccountMapping, AccountType, AccountingPeriod, Branch, JournalEntry, JournalLine, JournalStatus
from app.models.user import User
from app.models.expense import Expense, ExpenseCategory
from app.models.payment import Payment
from app.models.product import Product
from app.models.purchase import Purchase
from app.models.sale import Sale
from app.schemas.accounting import AccountCreate, AccountMappingUpdate, AccountUpdate, JournalCreate, OpeningBalanceCreate, PeriodCreate
from app.services.audit import record_audit
from app.services.accounting import DEFAULTS, ensure_defaults, ensure_expense_mapping

router = APIRouter(prefix="/accounting", tags=["Accounting"])
ZERO = Decimal("0.00")
def money(value):
    return Decimal(str(value or 0)).quantize(Decimal("0.01"))

DEFAULT_ACCOUNTS = [
    ("1000", "Cash", "asset"), ("1010", "Bank", "asset"), ("1100", "Accounts Receivable", "asset"),
    ("1200", "Inventory", "asset"), ("2000", "Accounts Payable", "liability"), ("2100", "Tax Payable", "liability"),
    ("1300", "Input Tax", "asset"), ("1400", "Supplier Advances", "asset"), ("2200", "Customer Advances", "liability"),
    ("3000", "Owner's Equity", "equity"), ("4000", "Sales Revenue", "revenue"), ("4010", "Sales Returns", "revenue"), ("4020", "Sales Discounts", "revenue"),
    ("5000", "Cost of Goods Sold", "expense"), ("5010", "Purchase Discounts", "expense"), ("5020", "Purchase Returns", "expense"), ("5030", "Inventory Loss", "expense"), ("6000", "Operating Expenses", "expense"), ("7000", "Inventory Adjustment Gain", "revenue"), ("9800", "Party Adjustments Clearing", "equity"),
    ("9999", "Opening Balances Clearing", "equity"),
]


def _account_dict(a):
    return {"id": str(a.id), "code": a.code, "name": a.name, "account_type": a.account_type.value,
            "parent_id": str(a.parent_id) if a.parent_id else None, "description": a.description,
            "is_active": a.is_active, "is_system": a.is_system}


def _line_dict(l):
    return {"id": str(l.id), "account_id": str(l.account_id), "debit": str(l.debit), "credit": str(l.credit),
            "description": l.description, "party_type": l.party_type, "party_id": str(l.party_id) if l.party_id else None,
            "branch_id": str(l.branch_id) if l.branch_id else None}


def _entry_dict(db, entry):
    lines = db.scalars(select(JournalLine).where(JournalLine.business_id == entry.business_id,
                          JournalLine.journal_entry_id == entry.id)).all()
    return {"id": str(entry.id), "reference": entry.reference, "transaction_date": entry.transaction_date.isoformat(),
            "description": entry.description, "journal_type": entry.journal_type, "status": entry.status.value,
            "source_type": entry.source_type, "source_id": entry.source_id,
            "reversal_of": str(entry.reversal_of) if entry.reversal_of else None, "lines": [_line_dict(x) for x in lines]}


def _period_for_date(db, business_id, day):
    periods = db.scalars(select(AccountingPeriod).where(AccountingPeriod.business_id == business_id,
        AccountingPeriod.starts_on <= day, AccountingPeriod.ends_on >= day)).all()
    if len(periods) != 1:
        raise HTTPException(status_code=422, detail="Create exactly one accounting period covering the transaction date")
    return periods[0]


def _validate_lines(db, business_id, lines, check_balance=True):
    total_debit = sum((Decimal(line.debit) for line in lines), ZERO)
    total_credit = sum((Decimal(line.credit) for line in lines), ZERO)
    if total_debit <= ZERO or total_debit != total_credit:
        raise HTTPException(status_code=422, detail="Journal debits and credits must be equal and greater than zero")
    for line in lines:
        debit, credit = Decimal(line.debit), Decimal(line.credit)
        if debit < ZERO or credit < ZERO or ((debit > ZERO) == (credit > ZERO)):
            raise HTTPException(status_code=422, detail="Each journal line must contain either a positive debit or a positive credit")
        account = db.scalar(select(Account).where(Account.id == line.account_id, Account.business_id == business_id))
        if account is None:
            raise HTTPException(status_code=422, detail="Journal account does not belong to this business")
        if not account.is_active:
            raise HTTPException(status_code=422, detail=f"Account {account.code} is inactive")
        if line.branch_id and not db.scalar(select(Branch.id).where(Branch.id == line.branch_id, Branch.business_id == business_id, Branch.is_active.is_(True))):
            raise HTTPException(status_code=422, detail="Branch does not belong to this business or is inactive")
    return total_debit


def _create_entry(db, user, payload, *, post_now=False, reversal_of=None):
    period = _period_for_date(db, user.business_id, payload.transaction_date)
    if period.is_closed:
        raise HTTPException(status_code=422, detail="Accounting period is closed")
    _validate_lines(db, user.business_id, payload.lines)
    reference = payload.reference or f"JE-{uuid4().hex[:12].upper()}"
    entry = JournalEntry(business_id=user.business_id, period_id=period.id, reference=reference,
        transaction_date=payload.transaction_date, description=payload.description, journal_type=payload.journal_type,
        source_type=payload.source_type, source_id=payload.source_id, reversal_of=reversal_of,
        status=JournalStatus.POSTED if post_now else JournalStatus.DRAFT, created_by=user.id,
        posted_by=user.id if post_now else None, posted_at=datetime.now(timezone.utc) if post_now else None)
    db.add(entry)
    db.flush()
    for line in payload.lines:
        db.add(JournalLine(business_id=user.business_id, journal_entry_id=entry.id, account_id=line.account_id,
            debit=line.debit, credit=line.credit, description=line.description, party_type=line.party_type,
            party_id=line.party_id, branch_id=line.branch_id))
    db.flush()
    return entry


@router.get("/dashboard")
def dashboard(user: User = Depends(require_permission(Permission.ACCOUNTING_READ)), db: Session = Depends(get_db)):
    counts = db.execute(select(JournalEntry.status, func.count(JournalEntry.id)).where(
        JournalEntry.business_id == user.business_id).group_by(JournalEntry.status)).all()
    accounts = db.scalar(select(func.count(Account.id)).where(Account.business_id == user.business_id)) or 0
    period = db.scalar(select(AccountingPeriod).where(AccountingPeriod.business_id == user.business_id,
        AccountingPeriod.starts_on <= date.today(), AccountingPeriod.ends_on >= date.today()))
    return {"account_count": accounts, "journal_counts": {status.value: count for status, count in counts},
            "current_period": {"id": str(period.id), "name": period.name, "is_closed": period.is_closed} if period else None}


@router.post("/setup")
def setup(user: User = Depends(require_permission(Permission.ACCOUNTING_WRITE)), db: Session = Depends(get_db)):
    existing = db.scalar(select(func.count(Account.id)).where(Account.business_id == user.business_id)) or 0
    if not existing:
        for code, name, kind in DEFAULT_ACCOUNTS:
            db.add(Account(business_id=user.business_id, code=code, name=name, account_type=AccountType(kind), is_system=True))
    if not db.scalar(select(AccountingPeriod.id).where(AccountingPeriod.business_id == user.business_id)):
        year = date.today().year
        db.add(AccountingPeriod(business_id=user.business_id, name=f"FY {year}", starts_on=date(year, 1, 1), ends_on=date(year, 12, 31), created_by=user.id))
    record_audit(db, user.business_id, user.id, "setup", "accounting", user.business_id, "Initialized default chart and current accounting year")
    db.commit()
    return {"accounts": db.scalars(select(Account).where(Account.business_id == user.business_id).order_by(Account.code)).all() and [_account_dict(a) for a in db.scalars(select(Account).where(Account.business_id == user.business_id).order_by(Account.code)).all()]}


@router.get("/accounts")
def list_accounts(user: User = Depends(require_permission(Permission.ACCOUNTING_READ)), db: Session = Depends(get_db)):
    return [_account_dict(a) for a in db.scalars(select(Account).where(Account.business_id == user.business_id).order_by(Account.code)).all()]


@router.post("/accounts", status_code=201)
def create_account(payload: AccountCreate, user: User = Depends(require_permission(Permission.ACCOUNTING_WRITE)), db: Session = Depends(get_db)):
    parent = None
    if payload.parent_id:
        parent = db.scalar(select(Account).where(Account.id == payload.parent_id, Account.business_id == user.business_id))
        if not parent or parent.account_type != payload.account_type:
            raise HTTPException(status_code=422, detail="Parent account must exist in this business and have the same account type")
    account = Account(business_id=user.business_id, code=payload.code.strip(), name=payload.name.strip(), account_type=payload.account_type,
        parent_id=payload.parent_id, description=payload.description, is_active=payload.is_active)
    db.add(account)
    db.flush()
    record_audit(db, user.business_id, user.id, "create", "account", account.id, f"Created account {account.code} {account.name}")
    db.commit()
    return _account_dict(account)


@router.patch("/accounts/{account_id}")
def update_account(account_id: UUID, payload: AccountUpdate, user: User = Depends(require_permission(Permission.ACCOUNTING_WRITE)), db: Session = Depends(get_db)):
    account = db.scalar(select(Account).where(Account.id == account_id, Account.business_id == user.business_id))
    if not account:
        raise HTTPException(status_code=404, detail="Account not found")
    values = payload.model_dump(exclude_unset=True)
    if account.is_system and "is_active" in values and not values["is_active"]:
        raise HTTPException(status_code=422, detail="System accounts cannot be deactivated")
    parent_id = values.get("parent_id")
    if parent_id:
        parent = db.scalar(select(Account).where(Account.id == parent_id, Account.business_id == user.business_id))
        if not parent or parent.id == account.id or parent.account_type != account.account_type:
            raise HTTPException(status_code=422, detail="Invalid parent account")
        # Do not permit a cycle through an existing descendant.
        node = parent
        while node and node.parent_id:
            if node.parent_id == account.id:
                raise HTTPException(status_code=422, detail="Account hierarchy cannot contain a cycle")
            node = db.scalar(select(Account).where(Account.id == node.parent_id, Account.business_id == user.business_id))
    for key, value in values.items():
        setattr(account, key, value)
    record_audit(db, user.business_id, user.id, "update", "account", account.id, "Updated chart of accounts record")
    db.commit()
    return _account_dict(account)


@router.get("/mappings")
def list_account_mappings(user: User = Depends(require_permission(Permission.ACCOUNTING_READ)), db: Session = Depends(get_db)):
    ensure_defaults(db, user.business_id, user.id, date.today())
    for category_id in db.scalars(select(ExpenseCategory.id).where(ExpenseCategory.business_id == user.business_id)).all():
        ensure_expense_mapping(db, user.business_id, category_id, date.today(), user.id)
    mappings = db.scalars(select(AccountMapping).where(AccountMapping.business_id == user.business_id).order_by(AccountMapping.mapping_key)).all()
    accounts = {a.id: a for a in db.scalars(select(Account).where(Account.business_id == user.business_id)).all()}
    db.commit()
    return [{"mapping_key": row.mapping_key, "account": _account_dict(accounts[row.account_id])}
            for row in mappings if row.account_id in accounts]


@router.put("/mappings/{mapping_key:path}")
def update_account_mapping(mapping_key: str, payload: AccountMappingUpdate,
    user: User = Depends(require_permission(Permission.ACCOUNTING_WRITE)), db: Session = Depends(get_db)):
    ensure_defaults(db, user.business_id, user.id, date.today())
    mapping = db.scalar(select(AccountMapping).where(AccountMapping.business_id == user.business_id,
        AccountMapping.mapping_key == mapping_key).with_for_update())
    if mapping is None:
        raise HTTPException(status_code=404, detail="Accounting mapping not found")
    account = db.scalar(select(Account).where(Account.id == payload.account_id, Account.business_id == user.business_id))
    if account is None or not account.is_active:
        raise HTTPException(status_code=422, detail="Mapped account must be active and belong to this business")
    expected = DEFAULTS.get(mapping_key)
    required_type = expected[2] if expected else AccountType.EXPENSE if mapping_key.startswith("expense_category:") else None
    if required_type and account.account_type != required_type:
        raise HTTPException(status_code=422, detail=f"Mapping requires an account of type '{required_type.value}'")
    mapping.account_id = account.id
    record_audit(db, user.business_id, user.id, "update", "account_mapping", mapping.id,
        f"Mapped {mapping_key} to account {account.code}")
    db.commit()
    return {"mapping_key": mapping.mapping_key, "account": _account_dict(account)}


@router.get("/periods")
def list_periods(user: User = Depends(require_permission(Permission.ACCOUNTING_READ)), db: Session = Depends(get_db)):
    return [{"id": str(x.id), "name": x.name, "starts_on": x.starts_on.isoformat(), "ends_on": x.ends_on.isoformat(), "is_closed": x.is_closed}
            for x in db.scalars(select(AccountingPeriod).where(AccountingPeriod.business_id == user.business_id).order_by(AccountingPeriod.starts_on)).all()]


@router.post("/periods", status_code=201)
def create_period(payload: PeriodCreate, user: User = Depends(require_permission(Permission.ACCOUNTING_WRITE)), db: Session = Depends(get_db)):
    if payload.ends_on < payload.starts_on:
        raise HTTPException(status_code=422, detail="Period end must be on or after period start")
    overlap = db.scalar(select(AccountingPeriod.id).where(AccountingPeriod.business_id == user.business_id,
        AccountingPeriod.starts_on <= payload.ends_on, AccountingPeriod.ends_on >= payload.starts_on))
    if overlap:
        raise HTTPException(status_code=409, detail="Accounting periods may not overlap")
    period = AccountingPeriod(business_id=user.business_id, name=payload.name, starts_on=payload.starts_on, ends_on=payload.ends_on, created_by=user.id)
    db.add(period)
    record_audit(db, user.business_id, user.id, "create", "accounting_period", None, f"Created accounting period {period.name}")
    db.commit()
    return {"id": str(period.id), "name": period.name, "starts_on": period.starts_on.isoformat(), "ends_on": period.ends_on.isoformat(), "is_closed": period.is_closed}


@router.post("/periods/{period_id}/close")
def close_period(period_id: UUID, user: User = Depends(require_permission(Permission.ACCOUNTING_WRITE)), db: Session = Depends(get_db)):
    period = db.scalar(select(AccountingPeriod).where(AccountingPeriod.id == period_id, AccountingPeriod.business_id == user.business_id).with_for_update())
    if not period:
        raise HTTPException(status_code=404, detail="Accounting period not found")
    period.is_closed = True
    record_audit(db, user.business_id, user.id, "close", "accounting_period", period.id, f"Closed accounting period {period.name}")
    db.commit()
    return {"id": str(period.id), "is_closed": period.is_closed}


@router.get("/branches")
def list_branches(user: User = Depends(require_permission(Permission.ACCOUNTING_READ)), db: Session = Depends(get_db)):
    return [{"id": str(x.id), "code": x.code, "name": x.name, "is_active": x.is_active} for x in db.scalars(select(Branch).where(Branch.business_id == user.business_id).order_by(Branch.code)).all()]


@router.post("/branches", status_code=201)
def create_branch(code: str, name: str, user: User = Depends(require_permission(Permission.ACCOUNTING_WRITE)), db: Session = Depends(get_db)):
    branch = Branch(business_id=user.business_id, code=code.strip(), name=name.strip())
    db.add(branch)
    db.flush()
    record_audit(db, user.business_id, user.id, "create", "branch", branch.id, f"Created branch {branch.code}")
    db.commit()
    return {"id": str(branch.id), "code": branch.code, "name": branch.name, "is_active": branch.is_active}


@router.get("/journals")
def list_journals(user: User = Depends(require_permission(Permission.ACCOUNTING_READ)), db: Session = Depends(get_db)):
    entries = db.scalars(select(JournalEntry).where(JournalEntry.business_id == user.business_id).order_by(JournalEntry.transaction_date.desc(), JournalEntry.created_at.desc())).all()
    return [_entry_dict(db, x) for x in entries]


@router.post("/journals", status_code=201)
def create_journal(payload: JournalCreate, user: User = Depends(require_permission(Permission.ACCOUNTING_WRITE)), db: Session = Depends(get_db)):
    if bool(payload.source_type) != bool(payload.source_id):
        raise HTTPException(status_code=422, detail="Source type and source ID must be supplied together")
    if payload.source_type and db.scalar(select(JournalEntry.id).where(JournalEntry.business_id == user.business_id,
        JournalEntry.source_type == payload.source_type, JournalEntry.source_id == payload.source_id)):
        raise HTTPException(status_code=409, detail="This source document already has a journal entry")
    entry = _create_entry(db, user, payload)
    record_audit(db, user.business_id, user.id, "create", "journal_entry", entry.id, f"Created draft journal {entry.reference}")
    db.commit()
    return _entry_dict(db, entry)


@router.post("/journals/{entry_id}/post")
def post_journal(entry_id: UUID, user: User = Depends(require_permission(Permission.ACCOUNTING_WRITE)), db: Session = Depends(get_db)):
    entry = db.scalar(select(JournalEntry).where(JournalEntry.id == entry_id, JournalEntry.business_id == user.business_id).with_for_update())
    if not entry:
        raise HTTPException(status_code=404, detail="Journal entry not found")
    if entry.status != JournalStatus.DRAFT:
        raise HTTPException(status_code=409, detail="Only draft journals can be posted")
    period = db.scalar(select(AccountingPeriod).where(AccountingPeriod.id == entry.period_id, AccountingPeriod.business_id == user.business_id))
    lines = db.scalars(select(JournalLine).where(JournalLine.business_id == user.business_id, JournalLine.journal_entry_id == entry.id)).all()
    matching_period = _period_for_date(db, user.business_id, entry.transaction_date)
    if matching_period.id != period.id:
        raise HTTPException(status_code=422, detail="Journal entry period does not match its transaction date")
    if period.is_closed:
        raise HTTPException(status_code=422, detail="Accounting period is closed")
    _validate_lines(db, user.business_id, lines)
    entry.status = JournalStatus.POSTED
    entry.posted_by = user.id
    entry.posted_at = datetime.now(timezone.utc)
    record_audit(db, user.business_id, user.id, "post", "journal_entry", entry.id, f"Posted journal {entry.reference}")
    db.commit()
    return _entry_dict(db, entry)


@router.post("/journals/{entry_id}/reverse", status_code=201)
def reverse_journal(entry_id: UUID, user: User = Depends(require_permission(Permission.ACCOUNTING_WRITE)), db: Session = Depends(get_db)):
    original = db.scalar(select(JournalEntry).where(JournalEntry.id == entry_id, JournalEntry.business_id == user.business_id).with_for_update())
    if not original:
        raise HTTPException(status_code=404, detail="Journal entry not found")
    if original.status != JournalStatus.POSTED:
        raise HTTPException(status_code=409, detail="Only posted journals can be reversed")
    if db.scalar(select(JournalEntry.id).where(JournalEntry.business_id == user.business_id, JournalEntry.reversal_of == original.id)):
        raise HTTPException(status_code=409, detail="Journal entry has already been reversed")
    _period_for_date(db, user.business_id, date.today())
    original_lines = db.scalars(select(JournalLine).where(JournalLine.business_id == user.business_id, JournalLine.journal_entry_id == original.id)).all()
    from types import SimpleNamespace
    payload = SimpleNamespace(transaction_date=date.today(), reference=None, description=f"Reversal of {original.reference}",
        journal_type=original.journal_type, source_type="reversal", source_id=str(original.id),
        lines=[SimpleNamespace(account_id=x.account_id, debit=x.credit, credit=x.debit, description=x.description,
                               party_type=x.party_type, party_id=x.party_id, branch_id=x.branch_id) for x in original_lines])
    reversal = _create_entry(db, user, payload, post_now=True, reversal_of=original.id)
    original.status = JournalStatus.REVERSED
    record_audit(db, user.business_id, user.id, "reverse", "journal_entry", original.id, f"Reversed journal {original.reference} with {reversal.reference}")
    db.commit()
    return _entry_dict(db, reversal)


@router.post("/opening-balances", status_code=201)
def opening_balances(payload: OpeningBalanceCreate, user: User = Depends(require_permission(Permission.ACCOUNTING_WRITE)), db: Session = Depends(get_db)):
    if db.scalar(select(JournalEntry.id).where(JournalEntry.business_id == user.business_id, JournalEntry.source_type == "opening_balances")):
        raise HTTPException(status_code=409, detail="Opening balances have already been posted")
    from types import SimpleNamespace
    entry_payload = SimpleNamespace(reference=None, transaction_date=payload.transaction_date, description="Opening balances",
        journal_type="opening", source_type="opening_balances", source_id=str(user.business_id), lines=payload.lines)
    entry = _create_entry(db, user, entry_payload, post_now=True)
    record_audit(db, user.business_id, user.id, "post", "opening_balances", entry.id, "Posted opening balance journal")
    db.commit()
    return _entry_dict(db, entry)


def _balances(db, business_id, start_date=None, end_date=None, account_id=None):
    stmt = select(JournalLine, JournalEntry, Account).join(JournalEntry, JournalEntry.id == JournalLine.journal_entry_id).join(Account, Account.id == JournalLine.account_id).where(
        JournalLine.business_id == business_id, JournalEntry.business_id == business_id, Account.business_id == business_id,
        JournalEntry.status.in_([JournalStatus.POSTED, JournalStatus.REVERSED]))
    if start_date:
        stmt = stmt.where(JournalEntry.transaction_date >= start_date)
    if end_date:
        stmt = stmt.where(JournalEntry.transaction_date <= end_date)
    if account_id:
        stmt = stmt.where(Account.id == account_id)
    return db.execute(stmt.order_by(JournalEntry.transaction_date, JournalEntry.reference)).all()


@router.get("/trial-balance")
def trial_balance(start_date: date | None = None, end_date: date | None = None,
    user: User = Depends(require_permission(Permission.ACCOUNTING_READ)), db: Session = Depends(get_db)):
    if start_date and end_date and end_date < start_date:
        raise HTTPException(status_code=422, detail="End date cannot be before start date")
    accounts = db.scalars(select(Account).where(Account.business_id == user.business_id).order_by(Account.code)).all()
    totals = {a.id: {"opening_debit": ZERO, "opening_credit": ZERO, "period_debit": ZERO, "period_credit": ZERO} for a in accounts}
    for line, entry, account in _balances(db, user.business_id, end_date=end_date):
        bucket = "period" if not start_date or entry.transaction_date >= start_date else "opening"
        totals[account.id][f"{bucket}_debit"] += Decimal(line.debit)
        totals[account.id][f"{bucket}_credit"] += Decimal(line.credit)
    rows = []
    total_debit = total_credit = ZERO
    for a in accounts:
        item = totals[a.id]
        net = item["opening_debit"] - item["opening_credit"] + item["period_debit"] - item["period_credit"]
        item["closing_debit"], item["closing_credit"] = max(net, ZERO), max(-net, ZERO)
        total_debit += item["closing_debit"]
        total_credit += item["closing_credit"]
        rows.append({"account_id": str(a.id), "code": a.code, "name": a.name, **{k: str(v) for k, v in item.items()}})
    return {"rows": rows, "total_debit": str(total_debit), "total_credit": str(total_credit), "is_balanced": total_debit == total_credit}


@router.get("/general-ledger/{account_id}")
def general_ledger(account_id: UUID, start_date: date | None = None, end_date: date | None = None,
    user: User = Depends(require_permission(Permission.ACCOUNTING_READ)), db: Session = Depends(get_db)):
    account = db.scalar(select(Account).where(Account.id == account_id, Account.business_id == user.business_id))
    if not account:
        raise HTTPException(status_code=404, detail="Account not found")
    if start_date and end_date and end_date < start_date:
        raise HTTPException(status_code=422, detail="End date cannot be before start date")
    all_rows = _balances(db, user.business_id, end_date=end_date, account_id=account_id)
    normal_debit = account.account_type in (AccountType.ASSET, AccountType.EXPENSE)
    opening = sum((Decimal(l.debit) - Decimal(l.credit) for l, e, _ in all_rows if start_date and e.transaction_date < start_date), ZERO)
    if not normal_debit:
        opening = -opening
    running = opening
    transactions = []
    for line, entry, _ in all_rows:
        if start_date and entry.transaction_date < start_date:
            continue
        delta = Decimal(line.debit) - Decimal(line.credit)
        running += delta if normal_debit else -delta
        transactions.append({"date": entry.transaction_date.isoformat(), "reference": entry.reference, "description": line.description or entry.description,
            "debit": str(line.debit), "credit": str(line.credit), "balance": str(running), "source_type": entry.source_type, "source_id": entry.source_id})
    return {"account": _account_dict(account), "opening_balance": str(opening), "transactions": transactions, "closing_balance": str(running)}


def _date_window(start_date, end_date):
    if start_date and end_date and end_date < start_date:
        raise HTTPException(status_code=422, detail="End date cannot be before start date")


@router.get("/reports/profit-and-loss")
def profit_and_loss(start_date: date | None = None, end_date: date | None = None,
    user: User = Depends(require_permission(Permission.ACCOUNTING_READ)), db: Session = Depends(get_db)):
    _date_window(start_date, end_date)
    accounts = db.scalars(select(Account).where(Account.business_id == user.business_id,
        Account.account_type.in_([AccountType.REVENUE, AccountType.EXPENSE])).order_by(Account.code)).all()
    totals = {account.id: [ZERO, ZERO] for account in accounts}
    for line, _entry, account in _balances(db, user.business_id, start_date, end_date):
        if account.id in totals:
            totals[account.id][0] += Decimal(line.debit)
            totals[account.id][1] += Decimal(line.credit)
    revenue_total = expense_total = ZERO
    rows = []
    for account in accounts:
        debit, credit = totals[account.id]
        net = credit - debit if account.account_type == AccountType.REVENUE else debit - credit
        if account.account_type == AccountType.REVENUE:
            revenue_total += net
        else:
            expense_total += net
        rows.append({"account_id": str(account.id), "code": account.code, "name": account.name,
                     "account_type": account.account_type.value, "debit": str(debit), "credit": str(credit), "net": str(net)})
    return {"start_date": start_date, "end_date": end_date, "rows": rows,
            "revenue": str(revenue_total), "expenses": str(expense_total), "net_income": str(revenue_total - expense_total)}


@router.get("/reports/balance-sheet")
def balance_sheet(as_of: date | None = None, user: User = Depends(require_permission(Permission.ACCOUNTING_READ)), db: Session = Depends(get_db)):
    as_of = as_of or date.today()
    accounts = db.scalars(select(Account).where(Account.business_id == user.business_id,
        Account.account_type.in_([AccountType.ASSET, AccountType.LIABILITY, AccountType.EQUITY])).order_by(Account.code)).all()
    totals = {account.id: [ZERO, ZERO] for account in accounts}
    all_rows = _balances(db, user.business_id, end_date=as_of)
    for line, _entry, account in all_rows:
        if account.id in totals:
            totals[account.id][0] += Decimal(line.debit)
            totals[account.id][1] += Decimal(line.credit)
    rows = []
    assets = liabilities = equity = ZERO
    for account in accounts:
        debit, credit = totals[account.id]
        balance = debit - credit if account.account_type == AccountType.ASSET else credit - debit
        if account.account_type == AccountType.ASSET:
            assets += balance
        elif account.account_type == AccountType.LIABILITY:
            liabilities += balance
        else:
            equity += balance
        rows.append({"account_id": str(account.id), "code": account.code, "name": account.name,
                     "account_type": account.account_type.value, "balance": str(balance)})
    income = profit_and_loss(None, as_of, user, db)["net_income"]
    equity_with_income = equity + Decimal(income)
    return {"as_of": as_of, "rows": rows, "assets": str(assets), "liabilities": str(liabilities),
            "equity": str(equity_with_income), "current_earnings": income,
            "is_balanced": assets == liabilities + equity_with_income}


@router.get("/reports/cash-flow")
def cash_flow(start_date: date | None = None, end_date: date | None = None,
    user: User = Depends(require_permission(Permission.ACCOUNTING_READ)), db: Session = Depends(get_db)):
    _date_window(start_date, end_date)
    mappings = db.scalars(select(AccountMapping).where(AccountMapping.business_id == user.business_id,
        AccountMapping.mapping_key.in_(["cash", "bank"]))).all()
    cash_ids = {row.account_id for row in mappings}
    totals = {}
    for line, entry, account in _balances(db, user.business_id, start_date, end_date):
        if account.id not in cash_ids:
            continue
        net = Decimal(line.debit) - Decimal(line.credit)
        bucket = totals.setdefault(entry.source_type or entry.journal_type, {"inflows": ZERO, "outflows": ZERO})
        if net >= ZERO:
            bucket["inflows"] += net
        else:
            bucket["outflows"] += -net
    rows = [{"source": source, "inflows": str(values["inflows"]), "outflows": str(values["outflows"]),
             "net": str(values["inflows"] - values["outflows"])} for source, values in sorted(totals.items())]
    return {"start_date": start_date, "end_date": end_date, "rows": rows,
            "inflows": str(sum((x["inflows"] for x in totals.values()), ZERO)),
            "outflows": str(sum((x["outflows"] for x in totals.values()), ZERO))}


def _aging_bucket(days):
    return "0_30" if days <= 30 else "31_60" if days <= 60 else "61_90" if days <= 90 else "over_90"


@router.get("/reports/receivables-aging")
def receivables_aging(as_of: date | None = None, user: User = Depends(require_permission(Permission.ACCOUNTING_READ)), db: Session = Depends(get_db)):
    as_of = as_of or date.today()
    balances = {key: ZERO for key in ("0_30", "31_60", "61_90", "over_90")}
    invoices = db.scalars(select(Sale).where(Sale.business_id == user.business_id, Sale.outstanding_amount > 0)).all()
    details = []
    for invoice in invoices:
        day = invoice.sale_date.date() if isinstance(invoice.sale_date, datetime) else invoice.sale_date
        days = max(0, (as_of - day).days)
        bucket = _aging_bucket(days)
        balances[bucket] += Decimal(invoice.outstanding_amount)
        details.append({"invoice_id": str(invoice.id), "reference": invoice.invoice_number, "party_id": str(invoice.customer_id) if invoice.customer_id else None,
            "date": day.isoformat(), "days_overdue": days, "outstanding": str(invoice.outstanding_amount), "bucket": bucket})
    control = db.scalar(select(AccountMapping).where(AccountMapping.business_id == user.business_id, AccountMapping.mapping_key == "accounts_receivable"))
    control_balance = ZERO
    if control:
        for line, _entry, _account in _balances(db, user.business_id, end_date=as_of, account_id=control.account_id):
            control_balance += Decimal(line.debit) - Decimal(line.credit)
    total = sum(balances.values(), ZERO)
    return {"as_of": as_of, "buckets": {key: str(value) for key, value in balances.items()}, "total": str(total),
            "control_account_balance": str(control_balance), "reconciliation_difference": str(control_balance - total), "invoices": details}


@router.get("/reports/payables-aging")
def payables_aging(as_of: date | None = None, user: User = Depends(require_permission(Permission.ACCOUNTING_READ)), db: Session = Depends(get_db)):
    as_of = as_of or date.today()
    balances = {key: ZERO for key in ("0_30", "31_60", "61_90", "over_90")}
    invoices = db.scalars(select(Purchase).where(Purchase.business_id == user.business_id, Purchase.outstanding_amount > 0)).all()
    details = []
    for invoice in invoices:
        days = max(0, (as_of - invoice.purchase_date).days)
        bucket = _aging_bucket(days)
        balances[bucket] += Decimal(invoice.outstanding_amount)
        details.append({"invoice_id": str(invoice.id), "reference": invoice.invoice_number, "party_id": str(invoice.supplier_id),
            "date": invoice.purchase_date.isoformat(), "days_overdue": days, "outstanding": str(invoice.outstanding_amount), "bucket": bucket})
    control = db.scalar(select(AccountMapping).where(AccountMapping.business_id == user.business_id, AccountMapping.mapping_key == "accounts_payable"))
    control_balance = ZERO
    if control:
        for line, _entry, _account in _balances(db, user.business_id, end_date=as_of, account_id=control.account_id):
            control_balance += Decimal(line.credit) - Decimal(line.debit)
    total = sum(balances.values(), ZERO)
    return {"as_of": as_of, "buckets": {key: str(value) for key, value in balances.items()}, "total": str(total),
            "control_account_balance": str(control_balance), "reconciliation_difference": str(control_balance - total), "invoices": details}


@router.get("/reports/inventory-valuation")
def inventory_valuation(user: User = Depends(require_permission(Permission.ACCOUNTING_READ)), db: Session = Depends(get_db)):
    products = db.scalars(select(Product).where(Product.business_id == user.business_id, Product.current_stock != 0).order_by(Product.sku)).all()
    rows = [{"product_id": str(p.id), "sku": p.sku, "name": p.name, "quantity": str(p.current_stock),
             "weighted_average_cost": str(p.cost_price), "value": str(money(Decimal(p.current_stock) * Decimal(p.cost_price)))} for p in products]
    valuation = sum((Decimal(row["value"]) for row in rows), ZERO)
    mapping = db.scalar(select(AccountMapping).where(AccountMapping.business_id == user.business_id, AccountMapping.mapping_key == "inventory"))
    ledger_value = sum((Decimal(line.debit) - Decimal(line.credit) for line, _entry, _account in _balances(db, user.business_id, account_id=mapping.account_id))) if mapping else ZERO
    return {"method": "weighted_average", "rows": rows, "valuation_total": str(valuation), "inventory_account_balance": str(ledger_value),
            "reconciliation_difference": str(ledger_value - valuation)}


@router.get("/historical/reconciliation-preview")
def historical_reconciliation_preview(user: User = Depends(require_permission(Permission.ACCOUNTING_READ)), db: Session = Depends(get_db)):
    counts = {"sales": db.scalar(select(func.count(Sale.id)).where(Sale.business_id == user.business_id)) or 0,
        "purchases": db.scalar(select(func.count(Purchase.id)).where(Purchase.business_id == user.business_id)) or 0,
        "payments": db.scalar(select(func.count(Payment.id)).where(Payment.business_id == user.business_id)) or 0,
        "expenses": db.scalar(select(func.count(Expense.id)).where(Expense.business_id == user.business_id)) or 0,
        "journal_entries": db.scalar(select(func.count(JournalEntry.id)).where(JournalEntry.business_id == user.business_id)) or 0}
    return {"counts": counts, "automatic_backfill": False,
        "message": "Historical source documents are not backfilled automatically. Reconcile invoice, payment, return, stock and opening balances before importing opening journals."}
