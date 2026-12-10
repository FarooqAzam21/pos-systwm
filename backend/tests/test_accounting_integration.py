from datetime import date
from decimal import Decimal
from uuid import uuid4


def auth_for(client, business, email):
    response = client.post("/auth/register", json={"business_name": business, "owner_name": "Integration Owner",
        "email": email, "password": "Strong-test-password-123!", "confirm_password": "Strong-test-password-123!"})
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def inventory_fixture(client, auth):
    supplier = client.post("/suppliers", headers=auth, json={"name": "Integration Supplier"})
    category = client.post("/categories", headers=auth, json={"name": "Integration Stock"})
    assert supplier.status_code == category.status_code == 201
    product = client.post("/products", headers=auth, json={"category_id": category.json()["id"], "sku": "INT-1",
        "name": "Integration item", "unit": "pcs", "cost_price": "10", "selling_price": "20", "opening_stock": "0"})
    assert product.status_code == 201, product.text
    return supplier.json(), product.json()


def source_journals(client, auth):
    response = client.get("/accounting/journals", headers=auth)
    assert response.status_code == 200, response.text
    return response.json()


def test_purchase_sale_and_partial_payments_post_balanced_accounting_once(client):
    auth = auth_for(client, "Commerce Accounting Store", "commerce-accounting@example.test")
    supplier, product = inventory_fixture(client, auth)
    purchase = client.post("/purchases", headers=auth, json={"supplier_id": supplier["id"], "invoice_number": "ACC-P-1",
        "paid_amount": "50", "items": [{"product_id": product["id"], "quantity": "10", "unit_cost": "10"}]})
    assert purchase.status_code == 201, purchase.text
    supplier_payment = client.post("/payments/supplier", headers=auth, json={"purchase_id": purchase.json()["id"],
        "idempotency_key": str(uuid4()), "amount": "10", "payment_method": "cash"})
    assert supplier_payment.status_code == 201, supplier_payment.text
    purchase_return = client.post(f"/purchases/{purchase.json()['id']}/returns", headers=auth, json={
        "items": [{"purchase_item_id": purchase.json()["items"][0]["id"], "quantity": "1"}]})
    assert purchase_return.status_code == 201, purchase_return.text
    customer = client.post("/customers", headers=auth, json={"name": "Ledger Customer"})
    assert customer.status_code == 201, customer.text
    sale_payload = {"client_transaction_id": str(uuid4()), "customer_id": customer.json()["id"], "paid_amount": "20",
        "items": [{"product_id": product["id"], "quantity": "2", "expected_unit_price": "20"}]}
    sale = client.post("/sales", headers=auth, json=sale_payload)
    retry = client.post("/sales", headers=auth, json=sale_payload)
    assert sale.status_code == retry.status_code == 201
    assert retry.json()["id"] == sale.json()["id"]
    payment = client.post("/payments/sale", headers=auth, json={"sale_id": sale.json()["id"], "idempotency_key": str(uuid4()),
        "amount": "10", "payment_method": "bank_transfer"})
    assert payment.status_code == 201, payment.text
    sources = [x["source_type"] for x in source_journals(client, auth)]
    assert sources.count("purchase") == 1
    assert sources.count("sale") == 1
    assert sources.count("purchase_return") == 1
    assert sources.count("payment") == 4
    balance = client.get("/accounting/trial-balance", headers=auth).json()
    assert balance["is_balanced"] is True
    assert Decimal(balance["total_debit"]) == Decimal(balance["total_credit"])
    ar = client.get("/accounting/reports/receivables-aging", headers=auth).json()
    assert Decimal(ar["total"]) == Decimal(ar["control_account_balance"]) == Decimal("10.00")
    ap = client.get("/accounting/reports/payables-aging", headers=auth).json()
    assert Decimal(ap["total"]) == Decimal(ap["control_account_balance"]) == Decimal("30.00")
    inventory = client.get("/accounting/reports/inventory-valuation", headers=auth).json()
    assert Decimal(inventory["valuation_total"]) == Decimal(inventory["inventory_account_balance"]) == Decimal("70.00")


def test_customer_advance_allocation_sale_return_and_return_journal(client):
    auth = auth_for(client, "Advance Accounting Store", "advance-accounting@example.test")
    _supplier, product = inventory_fixture(client, auth)
    stock = client.post(f"/inventory/{product['id']}/opening-stock", headers=auth, json={"quantity": "5", "unit_cost": "10"})
    assert stock.status_code == 200, stock.text
    customer = client.post("/customers", headers=auth, json={"name": "Advance Customer"}).json()
    sale = client.post("/sales", headers=auth, json={"customer_id": customer["id"], "paid_amount": "0",
        "items": [{"product_id": product["id"], "quantity": "2", "expected_unit_price": "20"}]})
    assert sale.status_code == 201, sale.text
    payment = client.post("/payments/party", headers=auth, json={"party_type": "customer", "party_id": customer["id"],
        "amount": "15", "payment_method": "cash", "idempotency_key": str(uuid4()), "allocations": []})
    assert payment.status_code == 201, payment.text
    allocation = client.post(f"/payments/{payment.json()['id']}/allocations", headers=auth, json={
        "idempotency_key": str(uuid4()), "allocations": [{"invoice_id": sale.json()["id"], "amount": "15"}]})
    assert allocation.status_code == 200, allocation.text
    returned = client.post(f"/sales/{sale.json()['id']}/returns", headers=auth, json={
        "items": [{"sale_item_id": sale.json()["items"][0]["id"], "quantity": "1"}]})
    assert returned.status_code == 201, returned.text
    sources = [x["source_type"] for x in source_journals(client, auth)]
    assert sources.count("sale") == 1 and sources.count("payment") == 1
    assert sources.count("advance_allocation") == 1 and sources.count("sale_return") == 1
    trial = client.get("/accounting/trial-balance", headers=auth).json()
    assert trial["is_balanced"] is True
    pl = client.get("/accounting/reports/profit-and-loss", headers=auth).json()
    assert Decimal(pl["revenue"]) == Decimal("20.00")
    assert Decimal(pl["expenses"]) == Decimal("10.00")
    ar = client.get("/accounting/reports/receivables-aging", headers=auth).json()
    assert Decimal(ar["total"]) == Decimal(ar["control_account_balance"]) == Decimal("5.00")
    inventory = client.get("/accounting/reports/inventory-valuation", headers=auth).json()
    assert Decimal(inventory["valuation_total"]) == Decimal(inventory["inventory_account_balance"]) == Decimal("40.00")


def test_expense_updates_and_deletes_use_reversal_journals(client):
    auth = auth_for(client, "Expense Accounting Store", "expense-accounting@example.test")
    categories = client.get("/expenses/categories", headers=auth).json()
    rent = next(x for x in categories if x["name"] == "Rent")
    expense = client.post("/expenses", headers=auth, json={"category_id": rent["id"], "description": "Office rent",
        "amount": "100", "expense_date": date.today().isoformat(), "payment_method": "bank_transfer"})
    assert expense.status_code == 201, expense.text
    updated = client.put(f"/expenses/{expense.json()['id']}", headers=auth, json={"amount": "120"})
    assert updated.status_code == 200, updated.text
    deleted = client.delete(f"/expenses/{expense.json()['id']}", headers=auth)
    assert deleted.status_code == 204
    journals = source_journals(client, auth)
    assert sum(x["source_type"] in {"expense", "expense_revision"} for x in journals) == 2
    assert sum(x["source_type"] == "reversal" for x in journals) == 2
    assert client.get("/accounting/trial-balance", headers=auth).json()["is_balanced"] is True


def test_party_ledger_adjustment_posts_and_reverses_control_account(client):
    auth = auth_for(client, "Party Adjustment Accounting", "party-adjustment-accounting@example.test")
    customer = client.post("/customers", headers=auth, json={"name": "Adjustment Customer"}).json()
    adjustment = client.post("/ledgers/adjustments", headers=auth, json={"party_type": "customer", "party_id": customer["id"],
        "direction": "debit", "amount": "25", "reason": "Opening correction"})
    assert adjustment.status_code == 201, adjustment.text
    journals = source_journals(client, auth)
    assert sum(row["source_type"] == "party_adjustment" for row in journals) == 1
    reversal = client.post(f"/ledgers/adjustments/{adjustment.json()['id']}/reverse", headers=auth, params={"reason": "Wrong amount"})
    assert reversal.status_code == 201, reversal.text
    assert client.get("/accounting/trial-balance", headers=auth).json()["is_balanced"] is True
    gl = client.get("/accounting/reports/balance-sheet", headers=auth).json()
    assert gl["is_balanced"] is True
