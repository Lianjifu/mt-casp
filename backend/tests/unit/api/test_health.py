"""API 层测试：健康探针与统一错误体。"""

from __future__ import annotations

from fastapi.testclient import TestClient


def test_healthz_returns_ok(client: TestClient) -> None:
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_response_carries_request_id(client: TestClient) -> None:
    response = client.get("/healthz")
    assert response.headers.get("X-Request-Id")


def test_incoming_request_id_is_reused(client: TestClient) -> None:
    response = client.get("/healthz", headers={"X-Request-Id": "trace-123"})
    assert response.headers["X-Request-Id"] == "trace-123"


def test_unknown_path_returns_structured_error(client: TestClient) -> None:
    response = client.get("/api/v1/does-not-exist")
    assert response.status_code == 404
    body = response.json()
    assert body["error"]["code"] == "NOT_FOUND"
    assert body["error"]["request_id"] == response.headers["X-Request-Id"]


def test_openapi_schema_is_generated(client: TestClient) -> None:
    response = client.get("/openapi.json")
    assert response.status_code == 200
    assert response.json()["info"]["title"]


def test_readyz_reports_database_status(client: TestClient) -> None:
    """就绪探针必须反映数据库可达性：可达 200，不可达 503，都不能崩溃。"""
    response = client.get("/readyz")
    assert response.status_code in (200, 503)
    body = response.json()
    assert body["status"] in ("ready", "unavailable")
