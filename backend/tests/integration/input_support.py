"""测试里登记输入文件的助手。

**输入必须先上传再引用**——任务提交时只给角色不给产物 ID 会被拒，
所以凡是提交带输入的任务，都得先走一遍真实的上传链路。
"""

from __future__ import annotations

import hashlib
from typing import Any

from fastapi.testclient import TestClient


def upload_input(
    client: TestClient,
    headers: dict[str, str],
    *,
    project_id: Any,
    filename: str = "POSCAR",
    content: bytes = b"POSCAR CONTENT",
) -> str:
    """走真实上传链路登记一个输入产物，返回产物 ID。"""
    url_response = client.post(
        "/api/v1/files/upload-url",
        json={"project_id": str(project_id), "filename": filename},
        headers=headers,
    )
    assert url_response.status_code == 200, url_response.text
    body = url_response.json()

    put_response = client.put(body["upload_url"], content=content)
    assert put_response.status_code == 201, put_response.text

    register = client.post(
        "/api/v1/files",
        json={
            "project_id": str(project_id),
            "filename": filename,
            "object_key": body["object_key"],
            "size_bytes": len(content),
            "checksum_sha256": hashlib.sha256(content).hexdigest(),
        },
        headers=headers,
    )
    assert register.status_code == 201, register.text
    return str(register.json()["artifact_id"])
