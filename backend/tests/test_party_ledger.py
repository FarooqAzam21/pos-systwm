from decimal import Decimal
from uuid import uuid4


def owner(client, business="Ledger Test", email="ledger@test.local"):
    response = client.post("/auth/register", json={"business_name": business, "owner_name": "Ledger Owner", "email": email,
        "password": "Strong-test-password-123!", "confirm_password": "Strong-test-password-123!"})
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def supplier_product(client, auth):
    supplier = client.post("/suppliers", headers=auth, json={"name": "Ledger Supplier", "opening_balance": "25"}).json()
    category = client.post("/categories", headers=auth, json={"name": "Ledger Goods"}).json()
    product = client.post("/products", headers=auth, json={"category_id": category["id"], "sku": "LEDGER-1", "name": "Ledger Item",
        "unit": "pcs", "cost_price": "100", "selling_price": "150", "minimum_stock": "0", "opening_stock": "0"}).json()
    return supplier, product


def purchase(client, auth, supplier, product, invoice, quantity="10"):
    response = client.post("/purchases", headers=auth, json={"supplier_id": supplier["id"], "invoice_number": invoice,
        "items": [{"product_id": product["id"], "quantity": quantity, "unit_cost": "100"}]})
    assert response.status_code == 201, response.text
    return response.json()


def test_payment_allocations_advances_idempotency_and_tenant_scope(client):
    auth = owner(client)
    supplier, product = supplier_product(client, auth)
    first = purchase(client, auth, supplier, product, "ALLOC-1")
    second = purchase(client, auth, supplier, product, "ALLOC-2")
    key = str(uuid4())
    payload = {"party_type": "supplier", "party_id": supplier["id"], "amount": "1200", "payment_method": "bank_transfer",
        "idempotency_key": key, "allocations": [{"invoice_id": first["id"], "amount": "300"}, {"invoice_id": second["id"], "amount": "500"}]}
    saved = client.post("/payments/party", headers=auth, json=payload)
    retry = client.post("/payments/party", headers=auth, json=payload)
    assert saved.status_code == retry.status_code == 201
    assert saved.json()["id"] == retry.json()["id"]
    assert Decimal(saved.json()["advance_amount"]) == Decimal("400.00")
    statement = client.get(f"/ledgers/supplier/{supplier['id']}", headers=auth).json()
    due_by_ref = {row["reference"]: Decimal(row["outstanding"]) for row in statement["outstanding_invoices"]}
    assert due_by_ref["ALLOC-1"] == Decimal("700.00")
    assert Decimal(statement["advances"][0]["amount"]) == Decimal("400.00")
    allocation_batch = {"idempotency_key": str(uuid4()), "allocations": [
        {"invoice_id": first["id"], "amount": "300"}, {"invoice_id": second["id"], "amount": "100"}]}
    allocated = client.post(f"/payments/{saved.json()['id']}/allocations", headers=auth, json=allocation_batch)
    assert allocated.status_code == 200, allocated.text
    replay_allocation = client.post(f"/payments/{saved.json()['id']}/allocations", headers=auth, json=allocation_batch)
    assert replay_allocation.status_code == 200
    again = client.post("/payments/party", headers=auth, json={"party_type": "supplier", "party_id": supplier["id"], "amount": "200",
        "payment_method": "cash", "idempotency_key": str(uuid4()), "allocations": [{"invoice_id": first["id"], "amount": "200"}]})
    assert again.status_code == 201, again.text
    detail = client.get(f"/ledgers/supplier/{supplier['id']}", headers=auth).json()
    assert len(detail["allocation_history"]) == 5
    assert detail["reconciliation"]["is_reconciled"]
    other = owner(client, "Other Ledger", "other-ledger@test.local")
    assert client.post("/payments/party", headers=other, json={**payload, "idempotency_key": str(uuid4())}).status_code == 404
    assert client.get(f"/payments/{saved.json()['id']}/voucher", headers=other).status_code == 404


def test_purchase_return_supplier_credit_sales_refund_and_adjustment_reversal(client):
    auth = owner(client, "Returns and Adjustments", "returns-ledger@test.local")
    supplier, product = supplier_product(client, auth)
    purchased = purchase(client, auth, supplier, product, "RETURN-1", "5")
    payment = client.post("/payments/party", headers=auth, json={"party_type": "supplier", "party_id": supplier["id"], "amount": "500",
        "payment_method": "cash", "idempotency_key": str(uuid4()), "allocations": [{"invoice_id": purchased["id"], "amount": "500"}]})
    assert payment.status_code == 201, payment.text
    purchase_item = purchased["items"][0]["id"]
    returned = client.post(f"/purchases/{purchased['id']}/returns", headers=auth, json={"items": [{"purchase_item_id": purchase_item, "quantity": "2"}]})
    assert returned.status_code == 201, returned.text
    assert Decimal(returned.json()["supplier_credit"]) == Decimal("200.00")
    supplier_statement = client.get(f"/ledgers/supplier/{supplier['id']}", headers=auth).json()
    assert Decimal(supplier_statement["current_balance"]) == Decimal("-175.00")
    assert any(Decimal(item["amount"]) == Decimal("200.00") for item in supplier_statement["advances"])
    assert supplier_statement["reconciliation"]["is_reconciled"]
    customer = client.post("/customers", headers=auth, json={"name": "Opening Customer", "opening_balance": "50"}).json()
    adjust = client.post("/ledgers/adjustments", headers=auth, json={"party_type": "customer", "party_id": customer["id"], "direction": "debit",
        "amount": "25", "reason": "Opening correction", "reference": "ADJ-1"})
    assert adjust.status_code == 201, adjust.text
    customer_statement = client.get(f"/ledgers/customer/{customer['id']}", headers=auth).json()
    assert Decimal(customer_statement["current_balance"]) == Decimal("75.00")
    assert customer_statement["reconciliation"]["is_reconciled"]
    reversed_record = client.post(f"/ledgers/adjustments/{adjust.json()['id']}/reverse", headers=auth, params={"reason": "Entered in error"})
    assert reversed_record.status_code == 201, reversed_record.text
    assert client.post(f"/ledgers/adjustments/{adjust.json()['id']}/reverse", headers=auth, params={"reason": "Duplicate reversal"}).status_code == 409
    assert Decimal(client.get(f"/customers/{customer['id']}", headers=auth).json()["current_balance"]) == Decimal("50.00")
    buyer = client.post("/customers", headers=auth, json={"name": "Refund Customer"}).json()
    sale = client.post("/sales", headers=auth, json={"customer_id": buyer["id"], "paid_amount": "150", "items": [{"product_id": product["id"], "quantity": "1"}]}).json()
    sale_detail = client.get(f"/sales/{sale['id']}", headers=auth).json()
    refund = client.post(f"/sales/{sale['id']}/returns", headers=auth, json={"items": [{"sale_item_id": sale_detail["items"][0]["id"], "quantity": "1"}], "payment_method": "cash"})
    assert refund.status_code == 201, refund.text
    refund_ledger = client.get(f"/ledgers/customer/{buyer['id']}", headers=auth).json()
    assert Decimal(refund_ledger["current_balance"]) == Decimal("0.00")
    assert refund_ledger["reconciliation"]["is_reconciled"]


def test_customer_payment_advance_and_allocation_to_sales(client):
    auth = owner(client, "Customer Allocations", "customer-alloc@test.local")
    supplier, product = supplier_product(client, auth)
    stocked = purchase(client, auth, supplier, product, "STOCK-CUST", "8")
    customer = client.post("/customers", headers=auth, json={"name": "Credit Customer"}).json()
    sale = client.post("/sales", headers=auth, json={"customer_id": customer["id"], "items": [{"product_id": product["id"], "quantity": "2"}]}).json()
    key = str(uuid4())
    advance = client.post("/payments/party", headers=auth, json={"party_type": "customer", "party_id": customer["id"], "amount": "100",
        "payment_method": "cash", "idempotency_key": key, "allocations": []})
    assert advance.status_code == 201, advance.text
    assert Decimal(advance.json()["advance_amount"]) == Decimal("100.00")
    applied = client.post(f"/payments/{advance.json()['id']}/allocations", headers=auth, json={"idempotency_key": str(uuid4()), "allocations": [{"invoice_id": sale["id"], "amount": "100"}]})
    assert applied.status_code == 200, applied.text
    sale = client.get(f"/sales/{sale['id']}", headers=auth).json()
    assert Decimal(sale["outstanding_amount"]) == Decimal("200.00")
    statement = client.get(f"/ledgers/customer/{customer['id']}", headers=auth).json()
    assert Decimal(statement["advances"][0]["amount"]) == Decimal("0.00") if statement["advances"] else True
    assert statement["reconciliation"]["is_reconciled"]
    future_customer = client.post("/customers", headers=auth, json={"name": "Advance First"}).json()
    future_advance = client.post("/payments/party", headers=auth, json={"party_type": "customer", "party_id": future_customer["id"], "amount": "100",
        "payment_method": "cash", "idempotency_key": str(uuid4()), "allocations": []}).json()
    future_sale = client.post("/sales", headers=auth, json={"customer_id": future_customer["id"], "items": [{"product_id": product["id"], "quantity": "1"}]}).json()
    future_ledger = client.get(f"/ledgers/customer/{future_customer['id']}", headers=auth).json()
    assert Decimal(future_ledger["current_balance"]) == Decimal("50.00")
    assert future_ledger["reconciliation"]["is_reconciled"]
    later = client.post(f"/payments/{future_advance['id']}/allocations", headers=auth, json={"idempotency_key": str(uuid4()), "allocations": [{"invoice_id": future_sale["id"], "amount": "50"}]})
    assert later.status_code == 200
    assert Decimal(client.get(f"/customers/{future_customer['id']}", headers=auth).json()["current_balance"]) == Decimal("50.00")
