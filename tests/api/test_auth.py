from __future__ import annotations

from sqlalchemy import delete, select, update

from app.models.customer import Customer
from tests.conftest import API, DEFAULT_PASSWORD


async def test_register_returns_customer_without_secrets(client):
    r = await client.post(
        f"{API}/auth/register",
        json={
            "email": "New.User@Example.com",
            "password": DEFAULT_PASSWORD,
            "full_name": "New User",
            "company_name": "Acme",
        },
    )
    assert r.status_code == 201
    body = r.json()
    assert body["email"] == "new.user@example.com"
    assert "password" not in r.text and "hashed_password" not in body
    assert r.headers["X-Request-ID"]


async def test_password_is_stored_hashed(client, db_session):
    await client.post(
        f"{API}/auth/register",
        json={"email": "h@example.com", "password": DEFAULT_PASSWORD, "full_name": "H"},
    )
    customer = (await db_session.execute(select(Customer))).scalar_one()
    assert customer.hashed_password.startswith("$argon2id$")
    assert DEFAULT_PASSWORD not in customer.hashed_password


async def test_duplicate_email_conflict_is_case_insensitive(client, register_and_login):
    await register_and_login("dup@example.com")
    r = await client.post(
        f"{API}/auth/register",
        json={"email": "DUP@example.com", "password": DEFAULT_PASSWORD, "full_name": "X"},
    )
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "email_taken"


async def test_weak_password_rejected_without_echoing_input(client):
    r = await client.post(
        f"{API}/auth/register",
        json={"email": "w@example.com", "password": "onlyletters", "full_name": "W"},
    )
    assert r.status_code == 422
    body = r.json()
    assert body["error"]["code"] == "validation_error"
    assert "onlyletters" not in r.text  # raw input is never echoed back


async def test_register_rejects_unknown_fields(client):
    r = await client.post(
        f"{API}/auth/register",
        json={
            "email": "x@example.com",
            "password": DEFAULT_PASSWORD,
            "full_name": "X",
            "is_active": False,
        },
    )
    assert r.status_code == 422


async def test_login_success_returns_bearer_token(client, register_and_login):
    await register_and_login("login@example.com")
    r = await client.post(
        f"{API}/auth/login", json={"email": "LOGIN@example.com", "password": DEFAULT_PASSWORD}
    )
    assert r.status_code == 200
    body = r.json()
    assert body["token_type"] == "bearer"
    assert body["access_token"].count(".") == 2
    assert body["expires_in"] > 0


async def test_login_wrong_password_and_unknown_email_are_indistinguishable(
    client, register_and_login
):
    await register_and_login("known@example.com")
    wrong = await client.post(
        f"{API}/auth/login", json={"email": "known@example.com", "password": "WrongPass123"}
    )
    unknown = await client.post(
        f"{API}/auth/login", json={"email": "ghost@example.com", "password": "WrongPass123"}
    )
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json()["error"]["message"] == unknown.json()["error"]["message"]
    assert wrong.headers["WWW-Authenticate"] == "Bearer"


async def test_login_disabled_account(client, register_and_login, db_session):
    await register_and_login("disabled@example.com")
    await db_session.execute(update(Customer).values(is_active=False))
    await db_session.commit()
    r = await client.post(
        f"{API}/auth/login", json={"email": "disabled@example.com", "password": DEFAULT_PASSWORD}
    )
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "account_disabled"


async def test_me_requires_token(client):
    r = await client.get(f"{API}/auth/me")
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "authentication_failed"


async def test_me_rejects_garbage_token(client):
    r = await client.get(f"{API}/auth/me", headers={"Authorization": "Bearer not-a-token"})
    assert r.status_code == 401


async def test_me_returns_authenticated_customer(client, customer_a):
    r = await client.get(f"{API}/auth/me", headers=customer_a["headers"])
    assert r.status_code == 200
    assert r.json()["id"] == customer_a["id"]
    assert r.json()["email"] == "customer.a@example.com"


async def test_token_of_deleted_customer_is_rejected(client, customer_a, db_session):
    await db_session.execute(delete(Customer))
    await db_session.commit()
    r = await client.get(f"{API}/auth/me", headers=customer_a["headers"])
    assert r.status_code == 401


async def test_token_of_deactivated_customer_is_rejected(client, customer_a, db_session):
    await db_session.execute(update(Customer).values(is_active=False))
    await db_session.commit()
    r = await client.get(f"{API}/auth/me", headers=customer_a["headers"])
    assert r.status_code == 401
