"""管理后台接口：集群与资源池维护。

只有平台管理员可写（``CLUSTER_MANAGE`` 能力）。
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field

from mtcasp.domain.enums import ResourcePoolType
from mtcasp.domain.errors import DuplicateError
from mtcasp.domain.tenant.rbac import Capability
from mtcasp.infrastructure.db.catalog_repositories import ClusterRepository, ResourcePoolRepository
from mtcasp.infrastructure.security.executor_token import (
    generate_executor_token,
    hash_executor_token,
)
from mtcasp.interfaces.api.deps import DbSession, TenantCtx, require_capability
from mtcasp.interfaces.api.errors import ConflictError, NotFoundError, ValidationFailedError
from mtcasp.interfaces.api.schemas import ResourcePoolResponse
from mtcasp.settings import get_settings

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])


class ClusterCreate(BaseModel):
    """创建集群。"""

    slug: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=128)
    controller: str = Field(min_length=1, max_length=255)
    workspace_root: str = Field(default="/workspace", max_length=255)
    sched_type: str = Field(default="SLURM", max_length=32)


class ResourcePoolCreate(BaseModel):
    """创建资源池。"""

    slug: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=128)
    partition: str = Field(min_length=1, max_length=128)
    pool_type: str = Field(default="CPU")
    gpu_type: str | None = None
    total_cpu: int = Field(default=0, ge=0)
    total_mem_mb: int = Field(default=0, ge=0)
    total_gpu: int = Field(default=0, ge=0)
    weight: int = Field(default=100, ge=0)
    tenant_allowlist: list[uuid.UUID] = Field(default_factory=list)


@router.post("/clusters", status_code=status.HTTP_201_CREATED)
def create_cluster(
    payload: ClusterCreate,
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.CLUSTER_MANAGE))],
) -> dict[str, object]:
    """注册集群。"""
    repositories = ClusterRepository(session)
    try:
        cluster = repositories.create(
            slug=payload.slug,
            name=payload.name,
            controller=payload.controller,
            workspace_root=payload.workspace_root,
            sched_type=payload.sched_type,
        )
    except DuplicateError as exc:
        raise ConflictError(f"集群标识已存在: {payload.slug}") from exc
    return {
        "id": str(cluster.id),
        "slug": cluster.slug,
        "name": cluster.name,
        "status": cluster.status,
        "workspace_root": cluster.workspace_root,
    }


@router.get("/clusters")
def list_clusters(
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.CLUSTER_MANAGE))],
) -> list[dict[str, object]]:
    """集群列表（含状态与最后心跳）。"""
    clusters = ClusterRepository(session).list_all()
    return [
        {
            "id": str(cluster.id),
            "slug": cluster.slug,
            "name": cluster.name,
            "status": cluster.status,
            "last_heartbeat_at": cluster.last_heartbeat_at.isoformat()
            if cluster.last_heartbeat_at
            else None,
            "pools": [
                {
                    "id": str(pool.id),
                    "slug": pool.slug,
                    "partition": pool.partition,
                    "pool_type": pool.pool_type.value,
                }
                for pool in ResourcePoolRepository(session).list_by_cluster(cluster.id)
            ],
        }
        for cluster in clusters
    ]


@router.post("/clusters/{cluster_id}/executor-token")
def issue_executor_token(
    cluster_id: uuid.UUID,
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.CLUSTER_MANAGE))],
) -> dict[str, object]:
    """签发（并重置）集群的 Executor 令牌。

    **令牌只在这里返回一次**——平台只存哈希。
    重新签发会让旧令牌立即失效。
    """
    repositories = ClusterRepository(session)
    cluster = repositories.get(cluster_id)
    if cluster is None:
        raise NotFoundError("集群不存在")
    token = generate_executor_token()
    hashed = hash_executor_token(token, secret=get_settings().api_config.jwt_secret)
    repositories.set_executor_token(cluster_id, hashed)
    return {"cluster_id": str(cluster_id), "executor_token": token}


@router.post(
    "/clusters/{cluster_id}/pools",
    status_code=status.HTTP_201_CREATED,
    response_model=ResourcePoolResponse,
)
def create_resource_pool(
    cluster_id: uuid.UUID,
    payload: ResourcePoolCreate,
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.CLUSTER_MANAGE))],
) -> ResourcePoolResponse:
    """在集群下创建资源池。"""
    if ClusterRepository(session).get(cluster_id) is None:
        raise NotFoundError("集群不存在")
    try:
        pool_type = ResourcePoolType(payload.pool_type)
    except ValueError as exc:
        raise ValidationFailedError(
            "资源池类型非法",
            {"pool_type": payload.pool_type, "allowed": [item.value for item in ResourcePoolType]},
        ) from exc
    try:
        pool = ResourcePoolRepository(session).create(
            cluster_id=cluster_id,
            slug=payload.slug,
            name=payload.name,
            partition=payload.partition,
            pool_type=pool_type,
            gpu_type=payload.gpu_type,
            total_cpu=payload.total_cpu,
            total_mem_mb=payload.total_mem_mb,
            total_gpu=payload.total_gpu,
            weight=payload.weight,
            tenant_allowlist=payload.tenant_allowlist,
        )
    except DuplicateError as exc:
        raise ConflictError(f"资源池标识已存在: {payload.slug}") from exc
    return ResourcePoolResponse.from_domain(pool)
