from datetime import date, datetime, time, timezone
from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database.session import get_db
from app.dependencies.auth import Permission, require_permission
from app.models.customer import Customer
from app.models.payment import Payment, PaymentAllocation, PaymentType
from app.models.party_adjustment import PartyAdjustment
from app.models.purchase import Purchase
from app.models.purchase_return import PurchaseReturn
from app.models.sale import Sale, SaleStatus
from app.models.sale_return import SaleReturn
from app.models.supplier import Supplier
from app.models.user import User
from app.schemas.commerce import PartyAdjustmentCreate
from app.services.audit import record_audit
from app.services.commerce import create_party_adjustment, reverse_party_adjustment

router = APIRouter(prefix="/ledgers", tags=["Ledgers"])
ZERO = Decimal("0.00")


@router.get("/{party_type}/{party_id}")
def party_statement(party_type: str, party_id: UUID, start_date: date | None = None, end_date: date | None = None,
    user: User = Depends(require_permission(Permission.FINANCIAL_READ)), db: Session = Depends(get_db)) -> dict:
    model = Customer if party_type == "customer" else Supplier if party_type == "supplier" else None
    if model is None:
        raise HTTPException(status_code=404, detail="Ledger not found")
    party = db.scalar(select(model).where(model.id == party_id, model.business_id == user.business_id))
    if party is None:
        raise HTTPException(status_code=404, detail="Party not found")
    rows: list[dict] = []
    opening = Decimal(party.opening_balance or ZERO)
    rows.append({"date": datetime.min.replace(tzinfo=timezone.utc), "reference": "OPENING", "description": "Opening balance",
                 "debit": opening if party_type == "customer" else ZERO, "credit": opening if party_type == "supplier" else ZERO})
    if party_type == "customer":
        sales = db.scalars(select(Sale).where(Sale.business_id == user.business_id, Sale.customer_id == party_id, Sale.status != SaleStatus.VOIDED)).all()
        for sale in sales:
            returned = db.scalar(select(func.coalesce(func.sum(SaleReturn.refund_amount), 0)).where(SaleReturn.sale_id == sale.id, SaleReturn.business_id == user.business_id)) or ZERO
            rows.append({"date": sale.sale_date, "reference": sale.invoice_number, "description": "Sale", "debit": Decimal(sale.total_amount) + Decimal(returned), "credit": ZERO})
        payments = db.scalars(select(Payment).where(Payment.business_id == user.business_id, Payment.customer_id == party_id)).all()
        for payment in payments:
            if payment.payment_type == PaymentType.INCOMING:
                rows.append({"date": payment.payment_date, "reference": payment.reference_number or str(payment.id), "description": "Payment received", "debit": ZERO, "credit": Decimal(payment.amount)})
            else:
                rows.append({"date": payment.payment_date, "reference": payment.reference_number or str(payment.id), "description": "Customer refund", "debit": Decimal(payment.amount), "credit": ZERO})
        for returned in db.scalars(select(SaleReturn).join(Sale, Sale.id == SaleReturn.sale_id).where(SaleReturn.business_id == user.business_id, Sale.customer_id == party_id)):
            sale = next((item for item in sales if item.id == returned.sale_id), None)
            rows.append({"date": returned.created_at, "reference": sale.invoice_number if sale else str(returned.id), "description": "Sales return", "debit": ZERO, "credit": Decimal(returned.refund_amount)})
        invoices = [{"id": str(x.id), "reference": x.invoice_number, "date": x.sale_date, "total": str(x.total_amount), "outstanding": str(x.outstanding_amount)} for x in sales if Decimal(x.outstanding_amount) > ZERO]
    else:
        purchases = db.scalars(select(Purchase).where(Purchase.business_id == user.business_id, Purchase.supplier_id == party_id)).all()
        for purchase in purchases:
            returned = db.scalar(select(func.coalesce(func.sum(PurchaseReturn.amount), 0)).where(PurchaseReturn.purchase_id == purchase.id, PurchaseReturn.business_id == user.business_id)) or ZERO
            rows.append({"date": datetime.combine(purchase.purchase_date, time.min, tzinfo=timezone.utc), "reference": purchase.invoice_number, "description": "Purchase", "debit": ZERO, "credit": Decimal(purchase.total_amount) + Decimal(returned)})
        for returned in db.scalars(select(PurchaseReturn).join(Purchase, Purchase.id == PurchaseReturn.purchase_id).where(PurchaseReturn.business_id == user.business_id, Purchase.supplier_id == party_id)):
            purchase = next((item for item in purchases if item.id == returned.purchase_id), None)
            rows.append({"date": returned.created_at, "reference": purchase.invoice_number if purchase else str(returned.id), "description": "Purchase return", "debit": Decimal(returned.amount), "credit": ZERO})
        for payment in db.scalars(select(Payment).where(Payment.business_id == user.business_id, Payment.supplier_id == party_id, Payment.payment_type == PaymentType.OUTGOING)):
            rows.append({"date": payment.payment_date, "reference": payment.reference_number or str(payment.id), "description": "Payment made", "debit": Decimal(payment.amount), "credit": ZERO})
        invoices = [{"id": str(x.id), "reference": x.invoice_number, "date": x.purchase_date, "total": str(x.total_amount), "outstanding": str(x.outstanding_amount)} for x in purchases if Decimal(x.outstanding_amount) > ZERO]
    adjustments = db.scalars(select(PartyAdjustment).where(PartyAdjustment.business_id == user.business_id, PartyAdjustment.party_type == party_type, PartyAdjustment.party_id == party_id)).all()
    reversed_ids = {adj.reversal_of for adj in adjustments if adj.reversal_of}
    for adj in adjustments:
        rows.append({"date": adj.created_at, "reference": adj.reference or str(adj.id), "description": f"Adjustment {adj.direction}: {adj.reason}",
                     "debit": Decimal(adj.amount) if adj.direction == "debit" else ZERO,
                     "credit": Decimal(adj.amount) if adj.direction == "credit" else ZERO,
                     "adjustment_id": str(adj.id), "can_reverse": adj.reversal_of is None and adj.id not in reversed_ids})
    def date_sort_key(row):
        value = row["date"]
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value, row["reference"]
    rows.sort(key=date_sort_key)
    running = ZERO
    filtered = []
    for row in rows:
        if party_type == "customer":
            running += row["debit"] - row["credit"]
        else:
            running += row["credit"] - row["debit"]
        if row["date"] == datetime.min.replace(tzinfo=timezone.utc):
            continue
        day = row["date"].date()
        if (start_date and day < start_date) or (end_date and day > end_date):
            continue
        filtered.append({**row, "debit": str(row["debit"]), "credit": str(row["credit"]), "balance": str(running)})
    allocations = db.scalars(select(PaymentAllocation).join(Payment, Payment.id == PaymentAllocation.payment_id).where(
        PaymentAllocation.business_id == user.business_id,
        Payment.customer_id == party_id if party_type == "customer" else Payment.supplier_id == party_id)).all()
    advances = []
    payments = db.scalars(select(Payment).where(Payment.business_id == user.business_id, Payment.customer_id == party_id if party_type == "customer" else Payment.supplier_id == party_id)).all()
    for payment in payments:
        allocated = sum((Decimal(a.amount) for a in allocations if a.payment_id == payment.id), ZERO)
        remaining = Decimal(payment.amount) - allocated
        if remaining > ZERO:
            advances.append({"payment_id": str(payment.id), "date": payment.payment_date, "amount": str(remaining), "reference": payment.reference_number, "method": payment.payment_method.value})
    if party_type == "supplier":
        for credit in db.scalars(select(PurchaseReturn).join(Purchase, Purchase.id == PurchaseReturn.purchase_id).where(PurchaseReturn.business_id == user.business_id, Purchase.supplier_id == party_id, PurchaseReturn.supplier_credit > ZERO)):
            advances.append({"return_id": str(credit.id), "date": credit.created_at, "amount": str(credit.supplier_credit), "reference": f"Supplier credit {credit.id}", "method": "Supplier credit"})
    allocation_history = [{"payment_id": str(x.payment_id), "invoice_type": x.invoice_type, "invoice_id": str(x.invoice_id), "amount": str(x.amount), "created_at": x.created_at} for x in allocations]
    if party_type == "customer":
        ledger_receivable = max(ZERO, running)
        stored_balance = Decimal(party.current_balance)
    else:
        invoice_due = sum((Decimal(x["outstanding"]) for x in invoices), ZERO)
        # Open invoices plus opening balance, less unallocated cash advances and supplier credits.
        supplier_credit_total = sum((Decimal(x["amount"]) for x in advances if x.get("return_id")), ZERO)
        payment_advance_total = sum((Decimal(x["amount"]) for x in advances if x.get("payment_id")), ZERO)
        adjustment_net = sum(((Decimal(adj.amount) if adj.direction == "credit" else -Decimal(adj.amount)) for adj in adjustments), ZERO)
        ledger_receivable = Decimal(party.opening_balance or ZERO) + invoice_due - supplier_credit_total - payment_advance_total + adjustment_net
        stored_balance = ledger_receivable
    reconciliation_difference = ((max(ZERO, running) if party_type == "customer" else running) - (ledger_receivable if party_type == "customer" else stored_balance)).quantize(Decimal("0.01"))
    return {"party_type": party_type, "party_id": str(party.id), "party_name": party.name, "opening_balance": str(opening),
            "current_balance": str(running), "transactions": filtered, "outstanding_invoices": invoices,
            "advances": advances, "allocation_history": allocation_history,
            "reconciliation": {"ledger_balance": str(running), "reconciled_balance": str(ledger_receivable if party_type == "customer" else stored_balance), "difference": str(reconciliation_difference), "is_reconciled": abs(reconciliation_difference) <= Decimal("0.01")},
            "start_date": start_date, "end_date": end_date}


@router.post("/adjustments", status_code=201)
def add_adjustment(payload: PartyAdjustmentCreate, user: User = Depends(require_permission(Permission.FINANCIAL_WRITE)), db: Session = Depends(get_db)) -> dict:
    try:
        record = create_party_adjustment(db, user, payload)
        from app.services.accounting import post_transaction
        party_debit = payload.direction == "debit"
        if payload.party_type == "customer":
            entries = [
                {"mapping": "accounts_receivable", "debit": record.amount if party_debit else 0, "credit": 0 if party_debit else record.amount, "party_type": "customer", "party_id": record.party_id},
                {"mapping": "party_adjustments", "debit": 0 if party_debit else record.amount, "credit": record.amount if party_debit else 0},
            ]
        else:
            entries = [
                {"mapping": "accounts_payable", "debit": record.amount if party_debit else 0, "credit": 0 if party_debit else record.amount, "party_type": "supplier", "party_id": record.party_id},
                {"mapping": "party_adjustments", "debit": 0 if party_debit else record.amount, "credit": record.amount if party_debit else 0},
            ]
        post_transaction(db, user.business_id, user.id, day=date.today(), source_type="party_adjustment",
            source_id=record.id, description=f"Party adjustment {record.reason}", journal_type="general", lines=entries)
        record_audit(db, user.business_id, user.id, "create", "party_adjustment", record.id, f"{payload.direction} adjustment {record.amount}: {record.reason}")
        db.commit()
        return {"id": str(record.id), "party_type": record.party_type, "party_id": str(record.party_id), "direction": record.direction, "amount": str(record.amount), "reason": record.reason, "reference": record.reference}
    except Exception:
        db.rollback()
        raise


@router.post("/adjustments/{adjustment_id}/reverse", status_code=201)
def reverse_adjustment(adjustment_id: UUID, reason: str, user: User = Depends(require_permission(Permission.FINANCIAL_WRITE)), db: Session = Depends(get_db)) -> dict:
    try:
        record = reverse_party_adjustment(db, user, adjustment_id, reason)
        original_journal = db.scalar(select(PartyAdjustment).where(PartyAdjustment.id == adjustment_id,
            PartyAdjustment.business_id == user.business_id))
        if original_journal:
            from app.models.accounting import JournalEntry
            from app.services.accounting import reverse_entry
            accounting_entry = db.scalar(select(JournalEntry).where(JournalEntry.business_id == user.business_id,
                JournalEntry.source_type == "party_adjustment", JournalEntry.source_id == str(adjustment_id)))
            if accounting_entry:
                reverse_entry(db, user, accounting_entry, reason)
        record_audit(db, user.business_id, user.id, "reverse", "party_adjustment", record.id, f"Reversed adjustment {adjustment_id}: {reason}")
        db.commit()
        return {"id": str(record.id), "reversal_of": str(record.reversal_of), "direction": record.direction, "amount": str(record.amount), "reason": record.reason}
    except Exception:
        db.rollback()
        raise
