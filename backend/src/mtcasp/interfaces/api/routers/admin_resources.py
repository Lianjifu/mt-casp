"""管理后台接口：集群与资源池维护。

只有平台管理员可写（``CLUSTER_MANAGE`` 能力）。
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Annotated, Any

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field

from mtcasp.domain.enums import ResourcePoolType
from mtcasp.domain.errors import DuplicateError
from mtcasp.domain.resource.usage import PriceBook, PriceBookStatus, PriceItem
from mtcasp.domain.tenant.rbac import Capability
from mtcasp.infrastructure.db.catalog_repositories import ClusterRepository, ResourcePoolRepository
from mtcasp.infrastructure.db.dispatch_repositories import ClusterSnapshotRepository
from mtcasp.infrastructure.db.usage_repositories import PriceBookRepository
from mtcasp.infrastructure.security.executor_token import (
    generate_executor_token,
    hash_executor_token,
)
from mtcasp.interfaces.api.deps import DbSession, TenantCtx, require_capability
from mtcasp.interfaces.api.errors import ConflictError, NotFoundError, ValidationFailedError
from mtcasp.interfaces.api.schemas import (
    ClusterPoolSummary,
    ClusterSnapshotSummary,
    ClusterSummaryResponse,
    PriceBookCreate,
    PriceBookResponse,
    PriceItemCreate,
    PriceItemResponse,
    ResourcePoolResponse,
)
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


@router.get("/clusters", response_model=list[ClusterSummaryResponse])
def list_clusters(
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.CLUSTER_MANAGE))],
) -> list[ClusterSummaryResponse]:
    """集群列表（含状态、心跳与资源快照）。"""
    clusters = ClusterRepository(session).list_all()
    pools_by_cluster: dict[uuid.UUID, list[ClusterPoolSummary]] = {}
    pool_repo = ResourcePoolRepository(session)
    for pool in pool_repo.list_all():
        pools_by_cluster.setdefault(pool.cluster_id, []).append(
            ClusterPoolSummary(
                id=str(pool.id),
                slug=pool.slug,
                partition=pool.partition,
                pool_type=pool.pool_type.value,
            )
        )
    snapshots = ClusterSnapshotRepository(session)
    return [
        ClusterSummaryResponse(
            id=str(cluster.id),
            slug=cluster.slug,
            name=cluster.name,
            status=cluster.status,
            last_heartbeat_at=cluster.last_heartbeat_at.isoformat()
            if cluster.last_heartbeat_at
            else None,
            pools=pools_by_cluster.get(cluster.id, []),
            snapshot=_to_snapshot_summary(snapshots.latest(cluster.id)),
        )
        for cluster in clusters
    ]


def _to_snapshot_summary(snapshot: Any) -> ClusterSnapshotSummary | None:
    """快照摘要。**没上报过就是 None**——不是零值队列。"""
    if snapshot is None:
        return None
    payload = snapshot.payload or {}
    partitions = payload.get("partitions")
    return ClusterSnapshotSummary(
        captured_at=snapshot.captured_at.isoformat(),
        queue_length=snapshot.queue_length,
        queue_capacity=snapshot.queue_capacity,
        software_available=list(snapshot.software_available),
        partitions=list(partitions) if isinstance(partitions, list) else [],
    )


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


@router.get("/resource-pools", response_model=list[ResourcePoolResponse])
def list_admin_resource_pools(
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.CLUSTER_MANAGE))],
) -> list[ResourcePoolResponse]:
    """列出所有集群下的资源池。

    **管理视角不看租户白名单**——白名单是"谁能用这个池"，
    不是"这个池存不存在"。
    """
    return [
        ResourcePoolResponse.from_domain(pool)
        for pool in ResourcePoolRepository(session).list_all()
    ]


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


# ---------------------------------------------------------------------------
# 单价簿（API-29）
# ---------------------------------------------------------------------------


def _price_book_response(book: PriceBook, items: Sequence[PriceItem]) -> PriceBookResponse:
    return PriceBookResponse(
        id=book.id,
        scope_type=book.scope_type,
        scope_id=book.scope_id,
        currency=book.currency,
        name=book.name,
        effective_from=book.effective_from,
        effective_to=book.effective_to,
        status=book.status,
        items=[
            PriceItemResponse(
                id=item.id,
                price_book_id=item.price_book_id,
                resource_type=item.resource_type,
                unit=item.unit,
                unit_price=float(item.unit_price),
                min_charge=float(item.min_charge),
            )
            for item in items
        ],
    )


@router.post("/price-books", response_model=PriceBookResponse, status_code=status.HTTP_201_CREATED)
def create_price_book(
    payload: PriceBookCreate,
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.PRICE_MANAGE))],
) -> PriceBookResponse:
    """创建价簿。

    **新建的价簿是草稿**——草稿可以随便改，激活后锁定。
    """
    if payload.scope_type != "GLOBAL" and payload.scope_id is None:
        raise ValidationFailedError(
            "非全局价簿必须给出作用域对象", {"scope_type": payload.scope_type}
        )
    book = PriceBookRepository(session).create(
        scope_type=payload.scope_type,
        scope_id=payload.scope_id,
        name=payload.name,
        currency=payload.currency,
        effective_from=payload.effective_from,
        effective_to=payload.effective_to,
        status=PriceBookStatus.DRAFT,
    )
    return _price_book_response(book, [])


@router.get("/price-books", response_model=list[PriceBookResponse])
def list_price_books(
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.PRICE_MANAGE))],
) -> list[PriceBookResponse]:
    """列出所有价簿。"""
    repo = PriceBookRepository(session)
    return [_price_book_response(book, repo.list_items(book.id)) for book in repo.list_all()]


@router.post("/price-books/{price_book_id}/items", response_model=PriceItemResponse)
def add_price_item(
    price_book_id: uuid.UUID,
    payload: PriceItemCreate,
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.PRICE_MANAGE))],
) -> PriceItemResponse:
    """给价簿加一条单价。

    **已激活的价簿拒绝修改**——历史账单要对得上，改价只能新建价簿。
    """
    repo = PriceBookRepository(session)
    if repo.get(price_book_id) is None:
        raise NotFoundError("价簿不存在")
    try:
        item = repo.add_item(
            price_book_id=price_book_id,
            resource_type=payload.resource_type,
            unit=payload.unit,
            unit_price=payload.unit_price,
            min_charge=payload.min_charge,
        )
    except ValueError as exc:
        raise ConflictError(str(exc)) from exc
    except DuplicateError as exc:
        raise ConflictError(str(exc)) from exc
    return PriceItemResponse(
        id=item.id,
        price_book_id=item.price_book_id,
        resource_type=item.resource_type,
        unit=item.unit,
        unit_price=float(item.unit_price),
        min_charge=float(item.min_charge),
    )


@router.post("/price-books/{price_book_id}/activate", response_model=PriceBookResponse)
def activate_price_book(
    price_book_id: uuid.UUID,
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.PRICE_MANAGE))],
) -> PriceBookResponse:
    """激活价簿。激活后不可再改。"""
    repo = PriceBookRepository(session)
    if repo.get(price_book_id) is None:
        raise NotFoundError("价簿不存在")
    book = repo.activate(price_book_id)
    return _price_book_response(book, repo.list_items(price_book_id))
