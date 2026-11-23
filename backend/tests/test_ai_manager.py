from uuid import UUID

from app.core.security import create_access_token, hash_password
from app.database.session import get_db
from app.main import app
from app.models.user import User, UserRole


def _staff(client, owner_headers, role):
    owner = client.get("/auth/me", headers=owner_headers).json()
    generator = app.dependency_overrides[get_db]()
    session = next(generator)
    staff = User(name=f"Test {role.value}", email=f"{role.value.lower()}@ai.test",
        password_hash=hash_password("long-test-password"), role=role,
        business_id=UUID(owner["business_id"]), is_active=True)
    session.add(staff)
    session.commit()
    headers = {"Authorization": f"Bearer {create_access_token(staff.id)}"}
    staff_id = str(staff.id)
    generator.close()
    return headers, staff_id


def _owner(client):
    response = client.post("/auth/register", json={"business_name": "AI Test Store",
        "owner_name": "AI Owner", "email": "ai-owner@test.example",
        "password": "Strong-test-password-123!", "confirm_password": "Strong-test-password-123!"})
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def test_ai_owner_default_and_staff_grant_does_not_elevate_role(client):
    owner = _owner(client)
    cashier, cashier_id = _staff(client, owner, UserRole.CASHIER)
    assert client.get("/ai-manager/status", headers=owner).status_code == 200
    assert client.get("/ai-manager/status", headers=cashier).status_code == 403
    grant = client.patch(f"/ai-manager/staff/{cashier_id}/access", headers=owner, json={"enabled": True})
    assert grant.status_code == 200, grant.text
    assert client.get("/ai-manager/status", headers=cashier).status_code == 200
    # AI access does not grant this cashier permission to financial analytics.
    denied = client.post("/ai-manager/chat", headers=cashier, json={"message": "sales this month"})
    assert denied.status_code == 403
    assert client.patch(f"/ai-manager/staff/{cashier_id}/access", headers=owner, json={"enabled": False}).status_code == 200
    assert client.get("/ai-manager/status", headers=cashier).status_code == 403


def test_conversation_is_private_to_creating_user(client):
    owner = _owner(client)
    assert client.post("/ai-manager/chat", headers=owner, json={"message": "sales this month"}).status_code == 200
    conversation = client.get("/ai-manager/conversations", headers=owner).json()[0]
    staff, staff_id = _staff(client, owner, UserRole.ADMIN)
    client.patch(f"/ai-manager/staff/{staff_id}/access", headers=owner, json={"enabled": True})
    response = client.get(f"/ai-manager/conversations/{conversation['id']}", headers=staff)
    assert response.status_code == 404
