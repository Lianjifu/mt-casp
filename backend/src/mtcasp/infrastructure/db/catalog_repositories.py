"""软件注册表与资源池仓储。

两条规则：

1. **租户可见性**：软件分平台公共（``tenant_id`` 为空）与租户私有；
   列表接口按"公共 + 本租户私有"过滤，不返回别人的私有软件。
2. **版本不可变**：已发布的软件版本与模板版本不可修改，
   变更一律新建版本（见 ``publish_*`` 方法）。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Select, select
from sqlalchemy.orm import Session

from mtcasp.domain.application.entities import (
    Application,
    ApplicationVersion,
    TemplateVersion,
)
from mtcasp.domain.enums import ResourcePoolType
from mtcasp.domain.errors import NotFoundError
from mtcasp.domain.resource.entities import Cluster, ResourcePool
from mtcasp.infrastructure.db.models import (
    Application as ApplicationModel,
)
from mtcasp.infrastructure.db.models import (
    ApplicationVersion as ApplicationVersionModel,
)
from mtcasp.infrastructure.db.models import (
    Cluster as ClusterModel,
)
from mtcasp.infrastructure.db.models import (
    ResourcePool as ResourcePoolModel,
)
from mtcasp.infrastructure.db.models import (
    TemplateVersion as TemplateVersionModel,
)
from mtcasp.infrastructure.db.models import (
    TenantSoftwareGrant as TenantSoftwareGrantModel,
)
from mtcasp.infrastructure.db.repositories import flush_or_duplicate


class ApplicationRepository:
    """软件注册表仓储。"""

    def __init__(self, session: Session) -> None:
        self._session = session

    def list_visible(
        self,
        *,
        tenant_id: uuid.UUID,
        category: str | None = None,
        keyword: str | None = None,
    ) -> list[Application]:
        """列出当前租户可见的软件：平台公共 + 本租户私有。"""
        stmt: Select[Any] = select(ApplicationModel).where(
            (ApplicationModel.tenant_id.is_(None)) | (ApplicationModel.tenant_id == tenant_id)
        )
        if category:
            stmt = stmt.where(ApplicationModel.category == category)
        if keyword:
            pattern = f"%{keyword.strip().lower()}%"
            stmt = stmt.where(
                ApplicationModel.name.ilike(pattern) | ApplicationModel.slug.ilike(pattern)
            )
        stmt = stmt.order_by(ApplicationModel.category, ApplicationModel.name)
        models = self._session.execute(stmt).scalars().all()
        return [_to_application(model) for model in models]

    def get(self, application_id: uuid.UUID) -> Application | None:
        model = self._session.get(ApplicationModel, application_id)
        return _to_application(model) if model else None

    def get_by_slug(self, tenant_id: uuid.UUID | None, slug: str) -> Application | None:
        stmt = select(ApplicationModel).where(ApplicationModel.slug == slug)
        if tenant_id is None:
            stmt = stmt.where(ApplicationModel.tenant_id.is_(None))
        else:
            stmt = stmt.where(
                (ApplicationModel.tenant_id.is_(None)) | (ApplicationModel.tenant_id == tenant_id)
            )
        model = self._session.execute(stmt).scalars().first()
        return _to_application(model) if model else None

    def create(
        self,
        *,
        slug: str,
        name: str,
        category: str,
        tenant_id: uuid.UUID | None = None,
        vendor: str | None = None,
        license_type: str = "INTERNAL",
        license_note: str | None = None,
    ) -> Application:
        model = ApplicationModel(
            slug=slug,
            name=name,
            category=category,
            tenant_id=tenant_id,
            vendor=vendor,
            license_type=license_type,
            license_note=license_note,
        )
        self._session.add(model)
        flush_or_duplicate(self._session, duplicate_message=f"软件标识已存在: {slug}")
        return _to_application(model)

    def list_versions(self, application_id: uuid.UUID) -> list[ApplicationVersion]:
        stmt = (
            select(ApplicationVersionModel)
            .where(ApplicationVersionModel.application_id == application_id)
            .order_by(ApplicationVersionModel.created_at.desc())
        )
        models = self._session.execute(stmt).scalars().all()
        return [_to_application_version(model) for model in models]

    def list_by_ids(self, application_ids: list[uuid.UUID]) -> list[Application]:
        """按 ID 批量取软件。**用量按软件分组时要显示软件名。**"""
        if not application_ids:
            return []
        stmt = select(ApplicationModel).where(ApplicationModel.id.in_(application_ids))
        models = self._session.execute(stmt).scalars().all()
        return [_to_application(model) for model in models]

    def get_version(self, version_id: uuid.UUID) -> ApplicationVersion | None:
        model = self._session.get(ApplicationVersionModel, version_id)
        return _to_application_version(model) if model else None

    def publish_version(
        self,
        *,
        application_id: uuid.UUID,
        version: str,
        input_schema: dict[str, Any] | None = None,
        output_spec: dict[str, Any] | None = None,
        resource_bounds: dict[str, Any] | None = None,
        runtime_env: dict[str, str] | None = None,
        module_name: str | None = None,
        container_image: str | None = None,
        binary_path: str | None = None,
        parser_key: str | None = None,
    ) -> ApplicationVersion:
        """发布软件版本。已存在的版本号视为重复，不做原地修改。"""
        model = ApplicationVersionModel(
            application_id=application_id,
            version=version,
            input_schema=input_schema or {},
            output_spec=output_spec or {},
            resource_bounds=resource_bounds or {},
            runtime_env=runtime_env or {},
            module_name=module_name,
            container_image=container_image,
            binary_path=binary_path,
            parser_key=parser_key,
        )
        self._session.add(model)
        flush_or_duplicate(
            self._session,
            duplicate_message=f"软件版本已存在: {version}",
        )
        return _to_application_version(model)


class TemplateRepository:
    """模板版本仓储。"""

    def __init__(self, session: Session) -> None:
        self._session = session

    def list_visible(
        self, *, tenant_id: uuid.UUID, application_id: uuid.UUID | None = None
    ) -> list[TemplateVersion]:
        """列出可见模板：公共 + 本租户私有。"""
        stmt: Select[Any] = select(TemplateVersionModel).where(
            (TemplateVersionModel.tenant_id.is_(None))
            | (TemplateVersionModel.tenant_id == tenant_id)
        )
        if application_id is not None:
            stmt = stmt.join(
                ApplicationVersionModel,
                ApplicationVersionModel.id == TemplateVersionModel.application_version_id,
            ).where(ApplicationVersionModel.application_id == application_id)
        stmt = stmt.order_by(TemplateVersionModel.name, TemplateVersionModel.version.desc())
        models = self._session.execute(stmt).scalars().all()
        return [_to_template_version(model) for model in models]

    def get(self, template_version_id: uuid.UUID) -> TemplateVersion | None:
        model = self._session.get(TemplateVersionModel, template_version_id)
        return _to_template_version(model) if model else None

    def get_visible(
        self, *, tenant_id: uuid.UUID, template_version_id: uuid.UUID
    ) -> TemplateVersion | None:
        """按 ID 取模板，只返回本租户可见的（公共 + 本租户私有）。

        **别的租户的私有模板当不存在**——创建任务时按 ID 引用模板，
        猜中别人的模板 ID 不该得到任何反馈。
        """
        template = self.get(template_version_id)
        if template is None:
            return None
        if template.tenant_id is not None and template.tenant_id != tenant_id:
            return None
        return template

    def find_by_name(
        self, *, application_version_id: uuid.UUID, name: str
    ) -> TemplateVersion | None:
        """按名字找模板的最新版。

        种子脚本用它保证幂等——``publish`` 对同名模板是**递增版本**，
        重复调用会造出一串同名模板。
        """
        stmt = (
            select(TemplateVersionModel)
            .where(TemplateVersionModel.application_version_id == application_version_id)
            .where(TemplateVersionModel.name == name)
            .order_by(TemplateVersionModel.version.desc())
            .limit(1)
        )
        model = self._session.execute(stmt).scalar_one_or_none()
        return _to_template_version(model) if model else None

    def next_version(self, *, application_version_id: uuid.UUID, name: str) -> int:
        """同名模板的下一个版本号。"""
        stmt = select(TemplateVersionModel.version).where(
            TemplateVersionModel.application_version_id == application_version_id,
            TemplateVersionModel.name == name,
        )
        versions = self._session.execute(stmt).scalars().all()
        return max(versions, default=0) + 1

    def publish(
        self,
        *,
        application_version_id: uuid.UUID,
        name: str,
        spec: dict[str, Any] | None = None,
        resource_policy: dict[str, Any] | None = None,
        tenant_id: uuid.UUID | None = None,
    ) -> TemplateVersion:
        """发布模板版本。**不修改已有版本**，同名自动递增版本号。"""
        version = self.next_version(application_version_id=application_version_id, name=name)
        model = TemplateVersionModel(
            application_version_id=application_version_id,
            name=name,
            version=version,
            spec=spec or {},
            resource_policy=resource_policy or {},
            tenant_id=tenant_id,
        )
        self._session.add(model)
        self._session.flush()
        return _to_template_version(model)

    def deactivate(self, template_version_id: uuid.UUID) -> None:
        """停用模板版本（不删除历史——已提交的任务仍引用它）。"""
        model = self._session.get(TemplateVersionModel, template_version_id)
        if model is None:
            raise NotFoundError("模板版本不存在")
        model.is_active = False
        self._session.flush()


class ClusterRepository:
    """集群仓储。"""

    def __init__(self, session: Session) -> None:
        self._session = session

    def list_all(self) -> list[Cluster]:
        stmt = select(ClusterModel).order_by(ClusterModel.slug)
        models = self._session.execute(stmt).scalars().all()
        return [_to_cluster(model) for model in models]

    def get(self, cluster_id: uuid.UUID) -> Cluster | None:
        model = self._session.get(ClusterModel, cluster_id)
        return _to_cluster(model) if model else None

    def create(
        self,
        *,
        slug: str,
        name: str,
        controller: str,
        workspace_root: str = "/workspace",
        sched_type: str = "SLURM",
        storage_mounts: list[Any] | None = None,
    ) -> Cluster:
        model = ClusterModel(
            slug=slug,
            name=name,
            controller=controller,
            workspace_root=workspace_root,
            sched_type=sched_type,
            storage_mounts=storage_mounts or [],
        )
        self._session.add(model)
        flush_or_duplicate(self._session, duplicate_message=f"集群标识已存在: {slug}")
        return _to_cluster(model)

    def touch_heartbeat(
        self, cluster_id: uuid.UUID, *, status: str | None = None, at: datetime | None = None
    ) -> None:
        """记录心跳时间，可同时更新集群健康状态。"""
        model = self._session.get(ClusterModel, cluster_id)
        if model is None:
            return
        model.last_heartbeat_at = at or datetime.now(UTC)
        if status is not None:
            model.status = status
        self._session.flush()

    def set_executor_token(self, cluster_id: uuid.UUID, hashed: str) -> None:
        """设置 Executor 令牌哈希。"""
        model = self._session.get(ClusterModel, cluster_id)
        if model is None:
            return
        model.executor_token_hash = hashed
        self._session.flush()

    def set_status(self, cluster_id: uuid.UUID, status: str) -> None:
        """设置集群健康状态。

        协调器据此把失联集群标记为 ``SUSPECT`` 并暂停派发。
        """
        model = self._session.get(ClusterModel, cluster_id)
        if model is None:
            return
        model.status = status
        self._session.flush()


class ResourcePoolRepository:
    """资源池仓储。"""

    def __init__(self, session: Session) -> None:
        self._session = session

    def list_for_tenant(self, tenant_id: uuid.UUID) -> list[ResourcePool]:
        """列出该租户可用的资源池（空白名单对所有租户开放）。"""
        models = (
            self._session.execute(
                select(ResourcePoolModel).order_by(
                    ResourcePoolModel.cluster_id, ResourcePoolModel.slug
                )
            )
            .scalars()
            .all()
        )
        pools = [_to_resource_pool(model) for model in models]
        return [pool for pool in pools if pool.allows_tenant(tenant_id)]

    def list_by_cluster(self, cluster_id: uuid.UUID) -> list[ResourcePool]:
        stmt = (
            select(ResourcePoolModel)
            .where(ResourcePoolModel.cluster_id == cluster_id)
            .order_by(ResourcePoolModel.slug)
        )
        models = self._session.execute(stmt).scalars().all()
        return [_to_resource_pool(model) for model in models]

    def list_all(self) -> list[ResourcePool]:
        """列出所有资源池。

        **不按租户白名单过滤**——管理后台要看全量，
        租户侧的过滤在 :meth:`list_for_tenant`。
        """
        models = (
            self._session.execute(
                select(ResourcePoolModel).order_by(
                    ResourcePoolModel.cluster_id, ResourcePoolModel.slug
                )
            )
            .scalars()
            .all()
        )
        return [_to_resource_pool(model) for model in models]

    def get(self, pool_id: uuid.UUID) -> ResourcePool | None:
        model = self._session.get(ResourcePoolModel, pool_id)
        return _to_resource_pool(model) if model else None

    def create(
        self,
        *,
        cluster_id: uuid.UUID,
        slug: str,
        name: str,
        partition: str,
        pool_type: ResourcePoolType = ResourcePoolType.CPU,
        gpu_type: str | None = None,
        total_cpu: int = 0,
        total_mem_mb: int = 0,
        total_gpu: int = 0,
        weight: int = 100,
        tenant_allowlist: list[uuid.UUID] | None = None,
    ) -> ResourcePool:
        model = ResourcePoolModel(
            cluster_id=cluster_id,
            slug=slug,
            name=name,
            partition=partition,
            pool_type=pool_type.value,
            gpu_type=gpu_type,
            total_cpu=total_cpu,
            total_mem_mb=total_mem_mb,
            total_gpu=total_gpu,
            weight=weight,
            tenant_allowlist=[str(item) for item in (tenant_allowlist or [])],
        )
        self._session.add(model)
        flush_or_duplicate(self._session, duplicate_message=f"资源池标识已存在: {slug}")
        return _to_resource_pool(model)


class SoftwareGrantRepository:
    """租户对商业软件的授权。"""

    def __init__(self, session: Session) -> None:
        self._session = session

    def has_grant(self, *, tenant_id: uuid.UUID, application_id: uuid.UUID) -> bool:
        """是否持有有效授权。"""
        stmt = select(TenantSoftwareGrantModel.id).where(
            TenantSoftwareGrantModel.tenant_id == tenant_id,
            TenantSoftwareGrantModel.application_id == application_id,
            (TenantSoftwareGrantModel.expires_at.is_(None))
            | (TenantSoftwareGrantModel.expires_at > datetime.now(UTC)),
        )
        return self._session.execute(stmt).scalar_one_or_none() is not None

    def grant(
        self,
        *,
        tenant_id: uuid.UUID,
        application_id: uuid.UUID,
        granted_by: uuid.UUID,
        license_note: str | None = None,
        expires_at: datetime | None = None,
    ) -> None:
        model = TenantSoftwareGrantModel(
            tenant_id=tenant_id,
            application_id=application_id,
            granted_by=granted_by,
            license_note=license_note,
            expires_at=expires_at,
        )
        self._session.add(model)
        flush_or_duplicate(self._session, duplicate_message="该租户已持有此软件的授权")


def _to_application(model: ApplicationModel) -> Application:
    return Application(
        id=model.id,
        slug=model.slug,
        name=model.name,
        category=model.category,
        vendor=model.vendor,
        license_type=model.license_type,
        license_note=model.license_note,
        tenant_id=model.tenant_id,
        is_active=model.is_active,
        created_at=model.created_at,
    )


def _to_application_version(model: ApplicationVersionModel) -> ApplicationVersion:
    return ApplicationVersion(
        id=model.id,
        application_id=model.application_id,
        version=model.version,
        container_image=model.container_image,
        module_name=model.module_name,
        binary_path=model.binary_path,
        runtime_env=dict(model.runtime_env or {}),
        input_schema=dict(model.input_schema or {}),
        output_spec=dict(model.output_spec or {}),
        parser_key=model.parser_key,
        resource_bounds=dict(model.resource_bounds or {}),
        is_active=model.is_active,
        created_at=model.created_at,
    )


def _to_template_version(model: TemplateVersionModel) -> TemplateVersion:
    return TemplateVersion(
        id=model.id,
        application_version_id=model.application_version_id,
        name=model.name,
        version=model.version,
        spec=dict(model.spec or {}),
        resource_policy=dict(model.resource_policy or {}),
        tenant_id=model.tenant_id,
        is_active=model.is_active,
        created_at=model.created_at,
    )


def _to_cluster(model: ClusterModel) -> Cluster:
    return Cluster(
        id=model.id,
        slug=model.slug,
        name=model.name,
        status=model.status,
        sched_type=model.sched_type,
        controller=model.controller,
        workspace_root=model.workspace_root,
        storage_mounts=list(model.storage_mounts or []),
        last_heartbeat_at=model.last_heartbeat_at,
        executor_token_hash=model.executor_token_hash,
        version=model.version,
        created_at=model.created_at,
    )


def _to_resource_pool(model: ResourcePoolModel) -> ResourcePool:
    allowlist: tuple[uuid.UUID, ...] = ()
    if model.tenant_allowlist:
        allowlist = tuple(uuid.UUID(str(item)) for item in model.tenant_allowlist)
    return ResourcePool(
        id=model.id,
        cluster_id=model.cluster_id,
        slug=model.slug,
        name=model.name,
        partition=model.partition,
        pool_type=ResourcePoolType(model.pool_type),
        gpu_type=model.gpu_type,
        total_cpu=model.total_cpu,
        total_mem_mb=model.total_mem_mb,
        total_gpu=model.total_gpu,
        weight=model.weight,
        tenant_allowlist=allowlist,
        created_at=model.created_at,
    )
