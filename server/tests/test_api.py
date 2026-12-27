"""API smoke tests for the real Nakupko store.

Run from the repository root:
    python -m pytest server/tests -q
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest

TMP_DIR = Path(tempfile.mkdtemp(prefix="nakupko-test-"))
os.environ["DATABASE_URL"] = "sqlite:///" + (TMP_DIR / "test.db").as_posix()
os.environ["ADMIN_EMAIL"] = "admin@test.local"
os.environ["ADMIN_PASSWORD"] = "12345678"
os.environ["PUBLIC_BASE_URL"] = "http://testserver"
os.environ["STRIPE_SECRET_KEY"] = ""
os.environ["STRIPE_WEBHOOK_SECRET"] = ""

from fastapi.testclient import TestClient  # noqa: E402

from server.main import app  # noqa: E402


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(scope="module")
def product_id(client) -> str:
    data = client.get("/api/bootstrap").json()
    return data["products"][0]["id"]


def test_health(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json()["ok"] is True


def test_security_headers(client):
    response = client.get("/")
    assert response.status_code == 200
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "strict-origin-when-cross-origin"
    assert "content-security-policy" in response.headers
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]


def test_robots_and_sitemap(client):
    robots = client.get("/robots.txt")
    assert robots.status_code == 200
    assert "Sitemap: http://testserver/sitemap.xml" in robots.text
    assert "/admin.html" in robots.text

    sitemap = client.get("/sitemap.xml")
    assert sitemap.status_code == 200
    assert sitemap.headers["content-type"].startswith("application/xml")
    assert sitemap.text.lstrip().startswith("<?xml")
    assert "<urlset" in sitemap.text
    assert "/product.html?id=" in sitemap.text
    assert "/category.html?cat=" in sitemap.text


def test_branded_404_for_browsers(client):
    page = client.get("/missing-page.html", headers={"Accept": "text/html"})
    assert page.status_code == 404
    assert "Napaka 404" in page.text

    api = client.get("/api/missing-endpoint")
    assert api.status_code == 404
    assert api.headers["content-type"].startswith("application/json")


def test_admin_responses_are_not_cached(client):
    login = client.post(
        "/api/admin/login",
        json={"email": "admin@test.local", "password": "12345678"},
    )
    assert login.status_code == 200
    session = client.get("/api/admin/session")
    assert session.status_code == 200
    assert session.headers["cache-control"] == "no-store"

    admin_page = client.get("/admin.html")
    assert admin_page.headers["x-robots-tag"] == "noindex, nofollow"
    client.post("/api/admin/logout")


def test_rate_limit_blocks_after_limit():
    from fastapi import HTTPException
    from starlette.requests import Request

    from server.security import rate_limit, reset_rate_limits

    reset_rate_limits()
    request = Request({"type": "http", "client": ("10.0.0.99", 1234), "headers": []})
    for _ in range(3):
        rate_limit(request, "unit-test", limit=3, window=60)
    with pytest.raises(HTTPException) as error:
        rate_limit(request, "unit-test", limit=3, window=60)
    assert error.value.status_code == 429
    reset_rate_limits()


def test_database_url_uses_psycopg(monkeypatch):
    from server.config import _database_url

    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@host:5432/db")
    assert _database_url() == "postgresql+psycopg://u:p@host:5432/db"

    monkeypatch.setenv("DATABASE_URL", "postgres://u:p@host:5432/db")
    assert _database_url() == "postgresql+psycopg://u:p@host:5432/db"

    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@host/db")
    assert _database_url() == "postgresql+psycopg://u:p@host/db"


def test_bootstrap_catalog(client):
    data = client.get("/api/bootstrap").json()
    assert data["mode"] == "live"
    assert len(data["products"]) >= 20
    assert len(data["categories"]) == 8
    assert data["coupons"]["NAKUP10"]["value"] == 10
    assert data["settings"]["freeShippingThreshold"] == 50
    assert data["session"]["admin"] is None


def test_admin_login_rejects_wrong_password(client):
    response = client.post(
        "/api/admin/login",
        json={"email": "admin@test.local", "password": "wrong"},
    )
    assert response.status_code == 401


def test_admin_login_and_session(client):
    response = client.post(
        "/api/admin/login",
        json={"email": "admin@test.local", "password": "12345678"},
    )
    assert response.status_code == 200
    assert "nk_admin" in response.cookies
    session = client.get("/api/admin/session")
    assert session.status_code == 200
    assert session.json()["email"] == "admin@test.local"


def test_order_totals_and_public_lookup(client, product_id):
    response = client.post(
        "/api/orders",
        json={
            "items": [{"id": product_id, "qty": 1}],
            "customer": {
                "name": "Ana Testna",
                "email": "ana@example.com",
                "phone": "+386 31 234 567",
                "address": "Tržaška cesta 12",
                "postal": "1000",
                "city": "Ljubljana",
                "note": "",
            },
            "delivery": "standard",
            "payment": "cod",
            "coupon": "NAKUP10",
        },
    )
    assert response.status_code == 201, response.text
    data = response.json()
    order = data["order"]
    assert order["status"] == "new"
    assert order["paymentStatus"] == "unpaid"
    assert order["totals"]["subtotal"] == pytest.approx(429.9)
    assert order["totals"]["discount"] == pytest.approx(42.99)
    assert order["totals"]["shipping"] == 0
    assert order["totals"]["fee"] == pytest.approx(1.5)
    assert order["totals"]["total"] == pytest.approx(388.41)
    assert order["customer"]["name"] == "Ana Testna"

    lookup = client.get(
        f"/api/orders/{order['id']}",
        params={"token": data["accessToken"]},
    )
    assert lookup.status_code == 200
    assert lookup.json()["order"]["id"] == order["id"]

    denied = client.get(f"/api/orders/{order['id']}", params={"token": "nope"})
    assert denied.status_code == 404

    client.admin_order_id = order["id"]
    client.admin_order_total = order["totals"]["total"]


def test_admin_order_flow(client):
    orders = client.get("/api/admin/orders")
    assert orders.status_code == 200
    ids = [order["id"] for order in orders.json()["orders"]]
    assert client.admin_order_id in ids

    approved = client.patch(
        f"/api/admin/orders/{client.admin_order_id}",
        json={"status": "approved"},
    )
    assert approved.status_code == 200
    assert approved.json()["order"]["status"] == "approved"

    shipped = client.patch(
        f"/api/admin/orders/{client.admin_order_id}",
        json={"status": "shipped"},
    )
    assert shipped.status_code == 200
    assert shipped.json()["order"]["status"] == "shipped"


def test_order_rejects_unknown_product(client):
    response = client.post(
        "/api/orders",
        json={
            "items": [{"id": "missing", "qty": 1}],
            "customer": {
                "name": "Ana Testna",
                "email": "ana@example.com",
                "phone": "+386 31 234 567",
                "address": "Tržaška cesta 12",
                "postal": "1000",
                "city": "Ljubljana",
            },
            "delivery": "standard",
            "payment": "cod",
        },
    )
    assert response.status_code == 400


def test_order_rejects_bad_stock(client, product_id):
    response = client.post(
        "/api/orders",
        json={
            "items": [{"id": product_id, "qty": 50}],
            "customer": {
                "name": "Ana Testna",
                "email": "ana@example.com",
                "phone": "+386 31 234 567",
                "address": "Tržaška cesta 12",
                "postal": "1000",
                "city": "Ljubljana",
            },
            "delivery": "standard",
            "payment": "cod",
        },
    )
    assert response.status_code == 409


def test_stripe_order_without_key_fails_cleanly(client, product_id):
    response = client.post(
        "/api/orders",
        json={
            "items": [{"id": product_id, "qty": 1}],
            "customer": {
                "name": "Ana Testna",
                "email": "ana@example.com",
                "phone": "+386 31 234 567",
                "address": "Tržaška cesta 12",
                "postal": "1000",
                "city": "Ljubljana",
            },
            "delivery": "express",
            "payment": "card",
        },
    )
    assert response.status_code == 503


def test_admin_product_crud(client):
    payload = {
        "name": "Testni Izdelek",
        "brand": "Test",
        "category": "dom",
        "price": 19.9,
        "oldPrice": None,
        "art": "lamp",
        "palette": ["#ffffff", "#146b56", "#123c36"],
        "badge": "",
        "colors": [],
        "description": "Testni opis.",
        "features": ["Lastnost"],
        "specs": {"Barva": "bela"},
        "tags": [],
        "stockQty": 7,
        "active": True,
        "sku": "TEST-1",
    }
    created = client.post("/api/admin/products", json=payload)
    assert created.status_code == 201, created.text
    product = created.json()["product"]
    assert product["id"] == "testni-izdelek"
    assert product["stock"] is True

    payload["price"] = 24.9
    payload["stockQty"] = 0
    updated = client.put(f"/api/admin/products/{product['id']}", json=payload)
    assert updated.status_code == 200
    assert updated.json()["product"]["price"] == 24.9
    assert updated.json()["product"]["stock"] is False

    deleted = client.delete(f"/api/admin/products/{product['id']}")
    assert deleted.status_code == 200
    assert client.get(f"/api/products/{product['id']}").status_code == 404

    restored = client.post(f"/api/admin/products/{product['id']}/restore")
    assert restored.status_code == 200
    assert client.get(f"/api/products/{product['id']}").status_code == 200


def test_bank_transfer_order_and_mark_paid(client):
    catalog = client.get("/api/products").json()["products"]
    product = next(item for item in catalog if item["active"] and item["stockQty"] >= 3)
    before = product["stockQty"]

    response = client.post(
        "/api/orders",
        json={
            "items": [{"id": product["id"], "qty": 2}],
            "customer": {
                "name": "Boris Banka",
                "email": "boris@example.com",
                "phone": "+386 41 111 222",
                "address": "Prešernova cesta 1",
                "postal": "1000",
                "city": "Ljubljana",
                "note": "",
            },
            "delivery": "standard",
            "payment": "bank",
        },
    )
    assert response.status_code == 201, response.text
    order = response.json()["order"]
    assert order["status"] == "new"
    assert order["paymentStatus"] == "unpaid"
    assert order["payment"]["method"] == "bank"

    after_order = client.get(f"/api/products/{product['id']}").json()["product"]
    assert after_order["stockQty"] == before - 2

    paid = client.post(f"/api/admin/orders/{order['id']}/paid")
    assert paid.status_code == 200
    assert paid.json()["order"]["paymentStatus"] == "paid"
    assert paid.json()["order"]["status"] == "new"

    again = client.post(f"/api/admin/orders/{order['id']}/paid")
    assert again.status_code == 200
    assert again.json()["order"]["paymentStatus"] == "paid"

    after_paid = client.get(f"/api/products/{product['id']}").json()["product"]
    assert after_paid["stockQty"] == before - 2


def test_admin_shortcut_serves_admin_page(client):
    response = client.get("/admin")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-robots-tag"] == "noindex, nofollow"


def test_security_warnings_detect_insecure_production(monkeypatch):
    from server.config import Settings

    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("SECRET_KEY", "dev-only-change-me")
    monkeypatch.setenv("ADMIN_PASSWORD", "12345678")
    monkeypatch.setenv("PUBLIC_BASE_URL", "http://example.com")
    monkeypatch.setenv("ALLOWED_ORIGINS", "http://localhost:8000")
    monkeypatch.delenv("STRIPE_SECRET_KEY", raising=False)
    monkeypatch.delenv("SMTP_HOST", raising=False)

    cfg = Settings()
    warnings = cfg.security_warnings()
    assert any("SECRET_KEY" in item for item in warnings)
    assert any("ADMIN_PASSWORD" in item for item in warnings)
    assert any("https://" in item for item in warnings)
    assert any("localhost" in item for item in warnings)
    assert any("STRIPE_SECRET_KEY" in item for item in warnings)
    assert any("SMTP_HOST" in item for item in warnings)


def test_security_warnings_clean_for_realistic_production(monkeypatch):
    from server.config import Settings

    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("SECRET_KEY", "a-real-long-random-secret")
    monkeypatch.setenv("ADMIN_PASSWORD", "strong-admin-password-123")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://shop.example.com")
    monkeypatch.setenv("ALLOWED_ORIGINS", "https://shop.example.com")
    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_example")
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")

    cfg = Settings()
    assert cfg.security_warnings() == []


def test_admin_password_change(client):
    login = client.post(
        "/api/admin/login",
        json={"email": "admin@test.local", "password": "12345678"},
    )
    assert login.status_code == 200

    bad = client.post(
        "/api/admin/password",
        json={"current_password": "wrong", "new_password": "nove-geslo-123"},
    )
    assert bad.status_code == 400

    same = client.post(
        "/api/admin/password",
        json={"current_password": "12345678", "new_password": "12345678"},
    )
    assert same.status_code == 400

    ok = client.post(
        "/api/admin/password",
        json={"current_password": "12345678", "new_password": "nove-geslo-123"},
    )
    assert ok.status_code == 200
    assert ok.json()["ok"] is True

    client.post("/api/admin/logout")
    old = client.post(
        "/api/admin/login",
        json={"email": "admin@test.local", "password": "12345678"},
    )
    assert old.status_code == 401

    fresh = client.post(
        "/api/admin/login",
        json={"email": "admin@test.local", "password": "nove-geslo-123"},
    )
    assert fresh.status_code == 200

    # restore original password so other tests that rely on fixture state are unaffected
    restore = client.post(
        "/api/admin/password",
        json={"current_password": "nove-geslo-123", "new_password": "12345678"},
    )
    assert restore.status_code == 200


def test_favicon_redirect(client):
    response = client.get("/favicon.ico", follow_redirects=False)
    assert response.status_code == 307
    assert response.headers["location"] == "/assets/img/favicon.svg"


def test_admin_endpoints_require_login(client):
    client.post("/api/admin/logout")
    assert client.get("/api/admin/orders").status_code == 401
    assert client.get("/api/admin/products").status_code == 401
