"""Small, parameterized analytics catalog for AI Manager. No model supplied SQL."""
from datetime import date, timedelta
from decimal import Decimal
from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session
from app.models.business import Business
from app.models.category import Category
from app.models.customer import Customer
from app.models.expense import Expense, ExpenseCategory
from app.models.product import Product
from app.models.sale import Sale, SaleItem, SaleStatus
from app.models.sale_return import SaleReturn, SaleReturnItem
from app.services.dates import business_datetime_bounds, business_today

ZERO = Decimal("0")


def period_dates(db: Session, business_id, period: str | None) -> tuple[date, date]:
    today = business_today(db, business_id)
    if period == "today":
        start = end = today
    elif period == "yesterday":
        start = end = today - timedelta(days=1)
    elif period == "last_month":
        end = today.replace(day=1) - timedelta(days=1)
        start = end.replace(day=1)
    elif period == "this_month":
        start, end = today.replace(day=1), today
    elif period == "this_week":
        start, end = today - timedelta(days=today.weekday()), today
    else:
        end, start = today, today - timedelta(days=29)
    return start, end


def _bounds(db, business_id, start, end):
    if (end - start).days > 366 or end < start:
        raise ValueError("Choose a valid date range of no more than 367 days")
    return business_datetime_bounds(db, business_id, start, end)


def sales_summary(db: Session, business_id, start: date, end: date) -> dict:
    lo, hi = _bounds(db, business_id, start, end)
    row = db.execute(select(
        func.coalesce(func.sum(Sale.subtotal), 0), func.coalesce(func.sum(Sale.discount), 0),
        func.coalesce(func.sum(Sale.tax), 0), func.count(Sale.id),
    ).where(Sale.business_id == business_id, Sale.sale_date >= lo, Sale.sale_date < hi, Sale.status != SaleStatus.VOIDED)).one()
    returns = db.execute(select(func.coalesce(func.sum(SaleReturn.refund_amount), 0)).where(
        SaleReturn.business_id == business_id, SaleReturn.created_at >= lo, SaleReturn.created_at < hi)).scalar_one()
    gross, discounts, tax, count = [Decimal(str(x or 0)) for x in row]
    refunds = Decimal(str(returns or 0))
    sales_total = gross - discounts + tax
    returned_cogs = db.execute(select(func.coalesce(func.sum(SaleReturnItem.cogs), 0)).select_from(SaleReturnItem)
        .join(SaleReturn, SaleReturn.id == SaleReturnItem.return_id).where(SaleReturn.business_id == business_id,
        SaleReturn.created_at >= lo, SaleReturn.created_at < hi)).scalar_one()
    original_cogs = db.execute(select(func.coalesce(func.sum(SaleItem.cogs), 0)).join(Sale,
        and_(Sale.id == SaleItem.sale_id, Sale.business_id == business_id)).where(SaleItem.business_id == business_id,
        Sale.sale_date >= lo, Sale.sale_date < hi, Sale.status != SaleStatus.VOIDED)).scalar_one()
    cogs = Decimal(str(original_cogs or 0)) - Decimal(str(returned_cogs or 0))
    net = sales_total - refunds
    return {"start": start.isoformat(), "end": end.isoformat(), "gross_sales": str(gross), "discounts": str(discounts), "tax": str(tax),
            "sales_total": str(sales_total), "returns_refunds": str(refunds), "net_sales": str(net), "transactions": int(count),
            "average_order_value": str(net / count if count else ZERO), "cogs": str(cogs), "gross_profit": str(net-cogs),
            "definition": "Gross sales less discounts plus tax are attributed to sale date; refunds are attributed to return date and deducted once. Voided sales are excluded. COGS uses sale-line cost snapshots less return-line COGS recorded in the period."}


def expenses_summary(db: Session, business_id, start: date, end: date) -> dict:
    _bounds(db, business_id, start, end)
    rows = db.execute(select(ExpenseCategory.name, func.sum(Expense.amount)).join(
        ExpenseCategory, and_(ExpenseCategory.id == Expense.category_id, ExpenseCategory.business_id == business_id)
    ).where(Expense.business_id == business_id, Expense.expense_date >= start, Expense.expense_date <= end)
      .group_by(ExpenseCategory.name).order_by(func.sum(Expense.amount).desc())).all()
    return {"start": start.isoformat(), "end": end.isoformat(), "total": str(sum((Decimal(str(v or 0)) for _, v in rows), ZERO)),
            "by_category": [{"category": name, "amount": str(v or 0)} for name, v in rows],
            "definition": "Recorded expenses in the selected date range. Purchases are not operating expenses here."}


def inventory_summary(db: Session, business_id) -> dict:
    rows = db.execute(select(Product.name, Product.sku, Product.current_stock, Product.minimum_stock,
        Product.cost_price, Product.selling_price).where(Product.business_id == business_id, Product.is_active.is_(True))
        .order_by(Product.current_stock.asc()).limit(100)).all()
    products = [{"product": n, "sku": sku, "stock": str(stock), "minimum_stock": str(minimum), "stock_value_at_current_cost": str(Decimal(str(stock))*Decimal(str(cost)))}
                for n, sku, stock, minimum, cost, _ in rows]
    return {"product_count": len(products), "low_stock": [p for p in products if Decimal(p["stock"]) <= Decimal(p["minimum_stock"])],
            "products": products, "definition": "Valuation uses current product cost_price and is an estimate, not historical COGS or cash expenditure."}


def top_products(db: Session, business_id, start: date, end: date, *, by: str = "units") -> dict:
    lo, hi = _bounds(db, business_id, start, end)
    rows = db.execute(select(Product.name, func.sum(SaleItem.quantity-SaleItem.returned_quantity),
        func.sum(SaleItem.line_total), func.sum(SaleItem.cogs)).join(SaleItem, and_(SaleItem.product_id == Product.id, SaleItem.business_id == business_id))
        .join(Sale, and_(Sale.id == SaleItem.sale_id, Sale.business_id == business_id)).where(
            Product.business_id == business_id, Sale.sale_date >= lo, Sale.sale_date < hi, Sale.status != SaleStatus.VOIDED)
        .group_by(Product.name).order_by((func.sum(SaleItem.quantity-SaleItem.returned_quantity) if by == "units" else func.sum(SaleItem.line_total)).desc()).limit(10)).all()
    return {"start": start.isoformat(), "end": end.isoformat(), "products": [{"product": n, "units": str(u or 0), "revenue": str(r or 0), "gross_profit": str(Decimal(str(r or 0))-Decimal(str(c or 0)))} for n,u,r,c in rows]}


def category_performance(db: Session, business_id, start: date, end: date) -> dict:
    lo, hi = _bounds(db, business_id, start, end)
    rows = db.execute(select(func.coalesce(Category.name, "Uncategorized"), func.sum(SaleItem.quantity-SaleItem.returned_quantity),
        func.sum(SaleItem.line_total), func.sum(SaleItem.cogs), func.count(func.distinct(Sale.id)),
        func.count(func.distinct(Sale.customer_id))).select_from(SaleItem).join(Sale, and_(Sale.id == SaleItem.sale_id, Sale.business_id == business_id))
        .join(Product, and_(Product.id == SaleItem.product_id, Product.business_id == business_id))
        .outerjoin(Category, and_(Category.id == Product.category_id, Category.business_id == business_id))
        .where(SaleItem.business_id == business_id, Sale.sale_date >= lo, Sale.sale_date < hi, Sale.status != SaleStatus.VOIDED)
        .group_by(Category.name).order_by(func.sum(SaleItem.line_total).desc()).limit(20)).all()
    return {"start": start.isoformat(), "end": end.isoformat(), "categories": [{"category": n, "units": str(u or 0), "revenue": str(r or 0),
        "gross_profit": str(Decimal(str(r or 0))-Decimal(str(c or 0))), "transactions": int(t), "unique_customers": int(customers)} for n,u,r,c,t,customers in rows],
        "definition": "Customer count is distinct non-null customer IDs on sales containing category products; it is not inferred from transaction count."}
