"""平台控制面客户端（Executor 侧）。

**只有出站请求**——Executor 连平台，平台不连集群（ADR-1）。

认证：``Authorization: Bearer <集群令牌>`` + ``X-Cluster-Id: <集群标识>``。

**传输错误统一翻译成 ``PlatformError``**——调用方不该区分
"连接被拒"和"超时"，它们都是"这轮没连上，下轮再试"。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

import httpx

from mtcasp.infrastructure.observability.tracing import current_traceparent


class PlatformError(Exception):
    """平台调用失败。"""


@dataclass(frozen=True, slots=True)
class PlatformCommand:
    """平台下发的命令。"""

    id: uuid.UUID
    command_type: str
    attempt_id: uuid.UUID | None
    job_id: uuid.UUID | None
    payload: dict[str, Any]


class PlatformClient:
    """平台控制面 HTTP 客户端。

    ``client`` 可注入——测试用 ``TestClient`` 走真实的路由与依赖，
    但不经过网络。
    """

    def __init__(
        self,
        *,
        base_url: str,
        cluster_id: str,
        token: str,
        timeout_seconds: float = 30.0,
        client: httpx.Client | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._cluster_id = cluster_id
        self._token = token
        self._owns_client = client is None
        # **不读系统代理**——Executor 与平台控制面之间是集群内网通信，
        # 走本机的 HTTP 代理（macOS 的系统代理设置会被 httpx 自动读取）
        # 会让请求被代理吞掉，返回 503 之类的错误。
        self._client = client or httpx.Client(
            base_url=self._base_url, timeout=timeout_seconds, trust_env=False
        )

    def _headers(self) -> dict[str, str]:
        """认证头。**每个请求都带**——不依赖客户端级别的默认头。"""
        headers = {
            "Authorization": f"Bearer {self._token}",
            "X-Cluster-Id": self._cluster_id,
        }
        # 链路上下文（OBS-02）——平台与集群跨进程，靠这个头把链路接上
        traceparent = current_traceparent()
        if traceparent:
            headers["traceparent"] = traceparent
        return headers

    def _request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        """发请求并把传输错误翻译成 ``PlatformError``。"""
        try:
            return self._client.request(method, url, headers=self._headers(), **kwargs)
        except httpx.HTTPError as exc:
            raise PlatformError(f"平台请求失败: {exc}") from exc

    def pull_commands(self, *, limit: int = 10) -> list[PlatformCommand]:
        """拉取待执行命令。

        长轮询由平台侧实现——这里给一个较长的超时。
        """
        response = self._request("GET", "/api/v1/executor/commands", params={"limit": limit})
        if response.status_code != 200:
            raise PlatformError(f"拉取命令失败: {response.status_code} {response.text}")
        body = response.json()
        commands: list[PlatformCommand] = []
        for item in body.get("items", []):
            commands.append(
                PlatformCommand(
                    id=uuid.UUID(item["id"]),
                    command_type=item["command_type"],
                    attempt_id=uuid.UUID(item["attempt_id"]) if item.get("attempt_id") else None,
                    job_id=uuid.UUID(item["job_id"]) if item.get("job_id") else None,
                    payload=item.get("payload") or {},
                )
            )
        return commands

    def ack_command(
        self,
        command_id: uuid.UUID,
        *,
        status: str,
        result: dict[str, Any] | None = None,
        error_message: str | None = None,
    ) -> None:
        """回执。

        **重复回执是幂等的**——网络抖动导致的重复发送不会出错。
        """
        payload: dict[str, Any] = {"status": status, "result": result or {}}
        if error_message:
            payload["error_message"] = error_message
        response = self._request(
            "POST", f"/api/v1/executor/commands/{command_id}/ack", json=payload
        )
        if response.status_code != 200:
            raise PlatformError(f"回执失败: {response.status_code} {response.text}")

    def heartbeat(self, *, status: str, snapshot: dict[str, Any]) -> None:
        """心跳与资源快照上报。"""
        response = self._request(
            "POST", "/api/v1/executor/heartbeat", json={"status": status, "snapshot": snapshot}
        )
        if response.status_code != 200:
            raise PlatformError(f"心跳失败: {response.status_code} {response.text}")

    def report_submit(
        self,
        *,
        attempt_id: uuid.UUID,
        external_job_id: str,
        sbatch_stdout: str = "",
        receipt_recovered: bool = False,
    ) -> None:
        """回写提交结果。

        与命令 ACK 分开——回执丢失后原命令可能已过期，
        这时要能直接按 attempt 补写。
        """
        response = self._request(
            "POST",
            f"/api/v1/executor/attempts/{attempt_id}/submit",
            json={
                "external_job_id": external_job_id,
                "sbatch_stdout": sbatch_stdout[:1024],
                "receipt_recovered": receipt_recovered,
            },
        )
        if response.status_code != 200:
            raise PlatformError(f"提交回写失败: {response.status_code} {response.text}")

    def report_attempt_status(
        self,
        *,
        attempt_id: uuid.UUID,
        state: str,
        exit_code: int | None = None,
        external_job_id: str | None = None,
        detail: dict[str, Any] | None = None,
    ) -> None:
        """上报作业状态。

        **平台不主动连集群**（ADR-1）——对账的数据靠这份推送。
        重复上报是幂等的：平台只追加记录，不在这里改状态。
        """
        payload: dict[str, Any] = {"state": state, "detail": detail or {}}
        if exit_code is not None:
            payload["exit_code"] = exit_code
        if external_job_id:
            payload["external_job_id"] = external_job_id
        response = self._request(
            "POST", f"/api/v1/executor/attempts/{attempt_id}/status", json=payload
        )
        if response.status_code != 200:
            raise PlatformError(f"状态上报失败: {response.status_code} {response.text}")

    def report_usage(self, *, attempt_id: uuid.UUID, steps: list[dict[str, Any]]) -> None:
        """上报调度器记账。

        **计量的主数据源**——平台按它算核时，
        平台自己的估算只在拿不到这份数据时兜底。
        """
        response = self._request(
            "POST",
            f"/api/v1/executor/attempts/{attempt_id}/usage",
            json={"steps": steps},
        )
        if response.status_code != 200:
            raise PlatformError(f"用量上报失败: {response.status_code} {response.text}")

    def request_upload_url(
        self, *, attempt_id: uuid.UUID, kind: str, filename: str
    ) -> dict[str, Any]:
        """申请预签名上传 URL。"""
        response = self._request(
            "POST",
            "/api/v1/executor/artifacts/upload-url",
            json={
                "attempt_id": str(attempt_id),
                "kind": kind,
                "filename": filename,
            },
        )
        if response.status_code != 200:
            raise PlatformError(f"申请上传 URL 失败: {response.status_code} {response.text}")
        body: dict[str, Any] = response.json()
        return body

    def put_to_url(self, url: str, content: bytes) -> None:
        """直接 PUT 到预签名 URL。

        **文件不经过平台**——这是"大文件不走 HTTP 中转"的落点。
        相对路径走注入的客户端，绝对路径（S3）另开一个临时连接。
        """
        if url.startswith("http://") or url.startswith("https://"):
            try:
                # 直传同样不走系统代理——见 __init__ 的说明
                with httpx.Client(timeout=300.0, trust_env=False) as direct:
                    response = direct.put(url, content=content)
            except httpx.HTTPError as exc:
                raise PlatformError(f"上传失败: {exc}") from exc
        else:
            response = self._request("PUT", url, content=content)
        if response.status_code not in (200, 201, 204):
            raise PlatformError(f"上传失败: {response.status_code} {response.text}")

    def report_artifact(self, *, attempt_id: uuid.UUID, **fields: Any) -> None:
        """回传产物元数据。"""
        payload = {
            "attempt_id": str(attempt_id),
            "kind": fields.get("kind", "OUTPUT"),
            "filename": fields.get("filename", ""),
            "object_key": fields.get("object_key", ""),
            "size_bytes": int(fields.get("size_bytes", 0)),
            "checksum_sha256": fields.get("checksum_sha256", ""),
        }
        response = self._request("POST", "/api/v1/executor/artifacts", json=payload)
        if response.status_code not in (200, 201):
            raise PlatformError(f"产物回传失败: {response.status_code} {response.text}")

    def absolute_url(self, url: str) -> str:
        """把相对地址补成绝对地址。

        **预签名地址可能是 API 内部路径**（本地对象存储后端就是这样），
        直接拿去下载会失败。
        """
        if url.startswith("http://") or url.startswith("https://"):
            return url
        return f"{self._base_url}{url}"

    def request_input_urls(self, *, attempt_id: uuid.UUID) -> list[dict[str, Any]]:
        """重新签发输入文件的下载地址。

        **预签名 URL 会过期**——命令在队列里放久了，URL 就失效了。
        失效时重新要一次，而不是把任务判死。
        """
        response = self._request("POST", f"/api/v1/executor/attempts/{attempt_id}/inputs")
        if response.status_code != 200:
            raise PlatformError(f"申请输入下载地址失败: {response.status_code} {response.text}")
        body: dict[str, Any] = response.json()
        items = body.get("items") or []
        return [dict(item) for item in items]

    def close(self) -> None:
        """关闭连接。"""
        if self._owns_client:
            self._client.close()
