from datetime import date
from uuid import uuid4


def register(client, business, email):
    response = client.post("/auth/register", json={"business_name": business, "owner_name": "Accounting Owner",
        "email": email, "password": "Strong-test-password-123!", "confirm_password": "Strong-test-password-123!"})
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def setup(client, auth):
    response = client.post("/accounting/setup", headers=auth)
    assert response.status_code == 200, response.text
    accounts = client.get("/accounting/accounts", headers=auth).json()
    return {account["code"]: account["id"] for account in accounts}


def test_accounting_balanced_post_trial_balance_and_reversal(client):
    auth = register(client, "Accounting Test", "accounting-test@example.test")
    accounts = setup(client, auth)
    journal = client.post("/accounting/journals", headers=auth, json={
        "transaction_date": date.today().isoformat(), "description": "Test cash investment", "journal_type": "general",
        "lines": [{"account_id": accounts["1000"], "debit": "125.00"},
                  {"account_id": accounts["3000"], "credit": "125.00"}],
    })
    assert journal.status_code == 201, journal.text
    posted = client.post(f"/accounting/journals/{journal.json()['id']}/post", headers=auth)
    assert posted.status_code == 200, posted.text
    trial_balance = client.get("/accounting/trial-balance", headers=auth)
    assert trial_balance.status_code == 200, trial_balance.text
    assert trial_balance.json()["is_balanced"] is True
    assert trial_balance.json()["total_debit"] == trial_balance.json()["total_credit"] == "125.00"
    reversal = client.post(f"/accounting/journals/{journal.json()['id']}/reverse", headers=auth)
    assert reversal.status_code == 201, reversal.text
    trial_balance = client.get("/accounting/trial-balance", headers=auth).json()
    assert trial_balance["is_balanced"] is True
    assert trial_balance["total_debit"] == trial_balance["total_credit"] == "0.00"


def test_accounting_rejects_unbalanced_and_foreign_tenant_accounts(client):
    first_auth = register(client, "Accounting Tenant A", "accounting-a@example.test")
    second_auth = register(client, "Accounting Tenant B", "accounting-b@example.test")
    first_accounts = setup(client, first_auth)
    setup(client, second_auth)
    invalid = client.post("/accounting/journals", headers=first_auth, json={
        "transaction_date": date.today().isoformat(), "description": "Unbalanced", "lines": [
            {"account_id": first_accounts["1000"], "debit": "10.00"},
            {"account_id": first_accounts["3000"], "credit": "9.00"}],
    })
    assert invalid.status_code == 422
    foreign = client.post("/accounting/journals", headers=first_auth, json={
        "transaction_date": date.today().isoformat(), "description": "Cross tenant", "lines": [
            {"account_id": first_accounts["1000"], "debit": "10.00"},
                {"account_id": str(uuid4()), "credit": "10.00"}],
    })
    assert foreign.status_code == 422


def test_accounting_hierarchy_and_closed_period_validation(client):
    auth = register(client, "Accounting Structure", "accounting-structure@example.test")
    accounts = setup(client, auth)
    parent = client.post("/accounting/accounts", headers=auth, json={"code": "1015", "name": "Cash Drawer",
        "account_type": "asset", "parent_id": accounts["1000"]})
    assert parent.status_code == 201, parent.text
    wrong_type_parent = client.post("/accounting/accounts", headers=auth, json={"code": "1016", "name": "Bad child",
        "account_type": "expense", "parent_id": accounts["1000"]})
    assert wrong_type_parent.status_code == 422
    period = client.get("/accounting/periods", headers=auth).json()[0]
    closed = client.post(f"/accounting/periods/{period['id']}/close", headers=auth)
    assert closed.status_code == 200
    journal = client.post("/accounting/journals", headers=auth, json={"transaction_date": date.today().isoformat(),
        "description": "Must not post", "lines": [{"account_id": accounts["1000"], "debit": "1.00"},
            {"account_id": accounts["3000"], "credit": "1.00"}]})
    assert journal.status_code == 422


def test_opening_balances_post_once_and_source_documents_are_unique(client):
    auth = register(client, "Opening Balance Store", "opening-balance@example.test")
    accounts = setup(client, auth)
    payload = {"transaction_date": date.today().isoformat(), "lines": [
        {"account_id": accounts["1000"], "debit": "500.00"},
        {"account_id": accounts["3000"], "credit": "500.00"},
    ]}
    opened = client.post("/accounting/opening-balances", headers=auth, json=payload)
    assert opened.status_code == 201, opened.text
    duplicate_opening = client.post("/accounting/opening-balances", headers=auth, json=payload)
    assert duplicate_opening.status_code == 409
    source = {"transaction_date": date.today().isoformat(), "description": "Source document", "source_type": "test_source",
        "source_id": "same-document", "lines": [
            {"account_id": accounts["1000"], "debit": "10.00"},
            {"account_id": accounts["3000"], "credit": "10.00"},
        ]}
    assert client.post("/accounting/journals", headers=auth, json=source).status_code == 201
    duplicate_source = client.post("/accounting/journals", headers=auth, json=source)
    assert duplicate_source.status_code == 409


def test_journal_line_cannot_have_both_debit_and_credit(client):
    auth = register(client, "Journal Line Store", "journal-lines@example.test")
    accounts = setup(client, auth)
    response = client.post("/accounting/journals", headers=auth, json={"transaction_date": date.today().isoformat(),
        "description": "Invalid line", "lines": [
            {"account_id": accounts["1000"], "debit": "10.00", "credit": "10.00"},
            {"account_id": accounts["3000"], "credit": "10.00"},
        ]})
    assert response.status_code == 422


def test_account_mapping_is_workspace_scoped_and_type_checked(client):
    auth = register(client, "Mapping Store", "mapping-store@example.test")
    setup(client, auth)
    mappings = client.get("/accounting/mappings", headers=auth)
    assert mappings.status_code == 200, mappings.text
    revenue = client.post("/accounting/accounts", headers=auth, json={"code": "4050", "name": "Retail Sales",
        "account_type": "revenue"})
    assert revenue.status_code == 201, revenue.text
    changed = client.put("/accounting/mappings/sales_revenue", headers=auth, json={"account_id": revenue.json()["id"]})
    assert changed.status_code == 200, changed.text
    invalid = client.put("/accounting/mappings/cash", headers=auth, json={"account_id": revenue.json()["id"]})
    assert invalid.status_code == 422
    other = register(client, "Mapping Other Store", "mapping-other@example.test")
    assert client.get("/accounting/mappings", headers=other).json()
    assert all(row["account"]["id"] != revenue.json()["id"] for row in client.get("/accounting/mappings", headers=other).json())
