"""知识库的集成测试。

**检索是这里最要紧的行为**——切块与检索规则一旦退化，
用户会以为知识库里没有东西。
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from mtcasp.domain.enums import TenantRole
from mtcasp.infrastructure.db.repositories import (
    MembershipRepository,
    TenantRepository,
    UserRepository,
)
from mtcasp.infrastructure.security.password import hash_password

pytestmark = pytest.mark.integration

PASSWORD = "CorrectHorse123"


@pytest.fixture
def workspace(db_session: Session) -> dict[str, Any]:
    """租户 + 管理员 + 一个只读的研究员。"""
    tenant = TenantRepository(db_session).create(slug="demo", name="演示租户")
    users = UserRepository(db_session)
    admin = users.create(
        email="admin@example.com",
        display_name="管理员",
        password_hash=hash_password(PASSWORD),
    )
    reader = users.create(
        email="reader@example.com",
        display_name="只读审计员",
        password_hash=hash_password(PASSWORD),
    )
    MembershipRepository(db_session).add(
        tenant_id=tenant.id, user_id=admin.id, role=TenantRole.TENANT_ADMIN
    )
    MembershipRepository(db_session).add(
        tenant_id=tenant.id, user_id=reader.id, role=TenantRole.AUDITOR
    )
    db_session.commit()
    return {"tenant_id": tenant.id, "admin_id": admin.id, "reader_id": reader.id}


def _login(client: TestClient, email: str, tenant_id: Any) -> dict[str, str]:
    response = client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200, response.text
    return {
        "Authorization": f"Bearer {response.json()['tokens']['access_token']}",
        "X-Tenant-Id": str(tenant_id),
    }


def _create_base(
    client: TestClient, workspace: dict[str, Any], name: str = "计算手册"
) -> dict[str, Any]:
    headers = _login(client, "admin@example.com", workspace["tenant_id"])
    response = client.post(
        "/api/v1/knowledge-bases",
        json={"name": name, "description": "常用参数与算例"},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_create_knowledge_base(client: TestClient, workspace: dict[str, Any]) -> None:
    base = _create_base(client, workspace)
    # 中文名转不出标识——由后端补随机后缀，不能是空串
    assert base["slug"]
    assert base["document_count"] == 0
    assert base["status"] == "ACTIVE"


def test_duplicate_slug_is_rejected(client: TestClient, workspace: dict[str, Any]) -> None:
    headers = _login(client, "admin@example.com", workspace["tenant_id"])
    first = client.post(
        "/api/v1/knowledge-bases",
        json={"name": "计算手册", "slug": "manual"},
        headers=headers,
    )
    assert first.status_code == 201, first.text

    response = client.post(
        "/api/v1/knowledge-bases",
        json={"name": "另一本", "slug": "manual"},
        headers=headers,
    )
    assert response.status_code == 409, response.text


def test_duplicate_chinese_name_gets_distinct_slug(
    client: TestClient, workspace: dict[str, Any]
) -> None:
    """同名也要建得起来——标识由后端兜底，不能撞车。"""
    first = _create_base(client, workspace)
    second = _create_base(client, workspace)
    assert first["slug"] != second["slug"]


def test_list_filters_by_keyword(client: TestClient, workspace: dict[str, Any]) -> None:
    _create_base(client, workspace, name="计算手册")
    _create_base(client, workspace, name="实验记录")
    headers = _login(client, "admin@example.com", workspace["tenant_id"])

    response = client.get("/api/v1/knowledge-bases", headers=headers)
    assert response.status_code == 200, response.text
    assert len(response.json()["items"]) == 2

    response = client.get("/api/v1/knowledge-bases", params={"q": "计算"}, headers=headers)
    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert len(items) == 1
    assert items[0]["name"] == "计算手册"


def test_create_document_chunks_content(client: TestClient, workspace: dict[str, Any]) -> None:
    base = _create_base(client, workspace)
    headers = _login(client, "admin@example.com", workspace["tenant_id"])
    content = "第一段讲收敛判据。第二段讲时间步长。"

    response = client.post(
        f"/api/v1/knowledge-bases/{base['id']}/documents",
        json={"title": "求解器说明", "content": content},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    document = response.json()
    assert document["source"] == "MANUAL"
    assert document["chunk_count"] >= 1

    listing = client.get(f"/api/v1/knowledge-bases/{base['id']}/documents", headers=headers)
    assert listing.status_code == 200, listing.text
    assert len(listing.json()["items"]) == 1


def test_list_document_chunks_returns_ordered_blocks(
    client: TestClient, workspace: dict[str, Any]
) -> None:
    """切片要能按顺序取出来——用户就是靠它看文档被怎么切开的。"""
    base = _create_base(client, workspace)
    headers = _login(client, "admin@example.com", workspace["tenant_id"])
    content = "第一段讲收敛判据。" + "细节内容。" * 120 + "第二段讲时间步长。"

    created = client.post(
        f"/api/v1/knowledge-bases/{base['id']}/documents",
        json={"title": "求解器说明", "content": content},
        headers=headers,
    )
    assert created.status_code == 201, created.text
    document = created.json()
    assert document["chunk_count"] >= 2

    response = client.get(
        f"/api/v1/knowledge-bases/{base['id']}/documents/{document['id']}/chunks",
        headers=headers,
    )
    assert response.status_code == 200, response.text
    chunks = response.json()
    assert len(chunks) == document["chunk_count"]
    assert [chunk["ordinal"] for chunk in chunks] == list(range(len(chunks)))
    assert all(chunk["char_count"] == len(chunk["content"]) for chunk in chunks)
    # **切片拼回去要等于原文**——切分不能吞内容
    assert "".join(chunk["content"] for chunk in chunks).replace(" ", "") == content.replace(
        " ", ""
    )


def test_list_document_chunks_of_unknown_document_returns_404(
    client: TestClient, workspace: dict[str, Any]
) -> None:
    base = _create_base(client, workspace)
    headers = _login(client, "admin@example.com", workspace["tenant_id"])
    response = client.get(
        f"/api/v1/knowledge-bases/{base['id']}/documents/{uuid.uuid4()}/chunks",
        headers=headers,
    )
    assert response.status_code == 404, response.text


def test_empty_document_is_rejected(client: TestClient, workspace: dict[str, Any]) -> None:
    base = _create_base(client, workspace)
    headers = _login(client, "admin@example.com", workspace["tenant_id"])
    response = client.post(
        f"/api/v1/knowledge-bases/{base['id']}/documents",
        json={"title": "空的", "content": "   "},
        headers=headers,
    )
    assert response.status_code == 422, response.text


def test_upload_text_document(client: TestClient, workspace: dict[str, Any], tmp_path: Any) -> None:
    base = _create_base(client, workspace)
    headers = _login(client, "admin@example.com", workspace["tenant_id"])

    path = tmp_path / "notes.txt"
    path.write_text("上传的正文：电子自洽迭代的收敛阈值。", encoding="utf-8")
    data = path.read_bytes()

    response = client.post(
        f"/api/v1/knowledge-bases/{base['id']}/documents/upload",
        params={"filename": "notes.txt"},
        content=data,
        headers={**headers, "Content-Type": "application/octet-stream"},
    )
    assert response.status_code == 201, response.text
    document = response.json()
    assert document["source"] == "UPLOAD"
    assert document["filename"] == "notes.txt"
    assert document["chunk_count"] >= 1


def test_upload_rejects_non_text(client: TestClient, workspace: dict[str, Any]) -> None:
    base = _create_base(client, workspace)
    headers = _login(client, "admin@example.com", workspace["tenant_id"])
    response = client.post(
        f"/api/v1/knowledge-bases/{base['id']}/documents/upload",
        params={"filename": "model.bin"},
        content=b"\x00\x01\x02",
        headers={**headers, "Content-Type": "application/octet-stream"},
    )
    assert response.status_code == 422, response.text


def test_search_finds_chinese_keyword(client: TestClient, workspace: dict[str, Any]) -> None:
    base = _create_base(client, workspace)
    headers = _login(client, "admin@example.com", workspace["tenant_id"])
    client.post(
        f"/api/v1/knowledge-bases/{base['id']}/documents",
        json={"title": "收敛指南", "content": "电子自洽迭代的收敛阈值是 1e-6。"},
        headers=headers,
    )

    response = client.get(
        f"/api/v1/knowledge-bases/{base['id']}/search",
        params={"q": "收敛阈值"},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    hits = response.json()
    assert len(hits) == 1
    assert hits[0]["document_title"] == "收敛指南"
    assert "收敛阈值" in hits[0]["snippet"]
    assert hits[0]["score"] > 0


def test_search_without_match_returns_empty(client: TestClient, workspace: dict[str, Any]) -> None:
    base = _create_base(client, workspace)
    headers = _login(client, "admin@example.com", workspace["tenant_id"])
    response = client.get(
        f"/api/v1/knowledge-bases/{base['id']}/search",
        params={"q": "不存在的词"},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    assert response.json() == []


def test_delete_base_removes_documents(client: TestClient, workspace: dict[str, Any]) -> None:
    base = _create_base(client, workspace)
    headers = _login(client, "admin@example.com", workspace["tenant_id"])
    client.post(
        f"/api/v1/knowledge-bases/{base['id']}/documents",
        json={"title": "文档", "content": "正文"},
        headers=headers,
    )

    deleted = client.delete(f"/api/v1/knowledge-bases/{base['id']}", headers=headers)
    assert deleted.status_code == 204, deleted.text

    detail = client.get(f"/api/v1/knowledge-bases/{base['id']}", headers=headers)
    assert detail.status_code == 404


def test_auditor_cannot_write(client: TestClient, workspace: dict[str, Any]) -> None:
    """审计员只有读权限——写知识库要 KNOWLEDGE_WRITE。"""
    headers = _login(client, "reader@example.com", workspace["tenant_id"])
    response = client.post("/api/v1/knowledge-bases", json={"name": "偷偷建的库"}, headers=headers)
    assert response.status_code == 403, response.text


def test_unknown_base_returns_404(client: TestClient, workspace: dict[str, Any]) -> None:
    headers = _login(client, "admin@example.com", workspace["tenant_id"])
    response = client.get(f"/api/v1/knowledge-bases/{uuid.uuid4()}", headers=headers)
    assert response.status_code == 404
