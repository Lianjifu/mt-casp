"""软件与模板查询接口。

面向科研门户的"计算软件"与"任务模板"浏览，以及提交前的参数预校验。
预校验**不落库**，只是把校验规则跑一遍，让用户在提交前就知道哪里不合法。
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from mtcasp.domain.application.validation import validate_submission
from mtcasp.domain.resource.entities import ResourceRequest
from mtcasp.domain.tenant.rbac import Capability
from mtcasp.infrastructure.db.catalog_repositories import (
    ApplicationRepository,
    SoftwareGrantRepository,
    TemplateRepository,
)
from mtcasp.interfaces.api.deps import DbSession, TenantCtx, require_capability
from mtcasp.interfaces.api.errors import NotFoundError, ValidationFailedError
from mtcasp.interfaces.api.schemas import (
    ApplicationResponse,
    ApplicationVersionResponse,
    ResourcePoolResponse,
    TemplateResponse,
    ValidationResponse,
)

router = APIRouter(prefix="/api/v1", tags=["catalog"])


@router.get("/applications", response_model=list[ApplicationResponse])
def list_applications(
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.TEMPLATE_READ))],
    category: str | None = Query(default=None),
    q: str | None = Query(default=None, description="按名称或标识模糊匹配"),
) -> list[ApplicationResponse]:
    """软件列表。商业软件未获授权时仍可见，但标记为不可用。"""
    applications = ApplicationRepository(session).list_visible(
        tenant_id=ctx.tenant_id, category=category, keyword=q
    )
    grants = SoftwareGrantRepository(session)
    responses: list[ApplicationResponse] = []
    for application in applications:
        licensed = application.license_type != "COMMERCIAL" or grants.has_grant(
            tenant_id=ctx.tenant_id, application_id=application.id
        )
        responses.append(ApplicationResponse.from_domain(application, licensed=licensed))
    return responses


@router.get(
    "/applications/{application_id}/versions",
    response_model=list[ApplicationVersionResponse],
)
def list_application_versions(
    application_id: uuid.UUID,
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.TEMPLATE_READ))],
) -> list[ApplicationVersionResponse]:
    """软件版本列表。"""
    applications = ApplicationRepository(session)
    if applications.get(application_id) is None:
        raise NotFoundError("软件不存在")
    versions = applications.list_versions(application_id)
    return [ApplicationVersionResponse.from_domain(version) for version in versions]


@router.get("/templates", response_model=list[TemplateResponse])
def list_templates(
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.TEMPLATE_READ))],
    application_id: uuid.UUID | None = Query(default=None),
) -> list[TemplateResponse]:
    """模板列表。可按软件过滤。"""
    templates = TemplateRepository(session).list_visible(
        tenant_id=ctx.tenant_id, application_id=application_id
    )
    return [TemplateResponse.from_domain(template) for template in templates]


@router.get("/templates/{template_version_id}", response_model=TemplateResponse)
def get_template(
    template_version_id: uuid.UUID,
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.TEMPLATE_READ))],
) -> TemplateResponse:
    """模板详情：参数 Schema、默认值、必需输入与资源策略。"""
    template = TemplateRepository(session).get(template_version_id)
    if template is None or not _visible(template.tenant_id, ctx.tenant_id):
        raise NotFoundError("模板不存在")
    return TemplateResponse.from_domain(template)


class TemplateValidateRequest(BaseModel):
    """模板预校验请求。"""

    parameters: dict[str, Any] = Field(default_factory=dict)
    resource_request: dict[str, Any] | None = None
    input_roles: list[str] = Field(default_factory=list)


@router.post("/templates/{template_version_id}/validate", response_model=ValidationResponse)
def validate_template(
    template_version_id: uuid.UUID,
    payload: TemplateValidateRequest,
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.TEMPLATE_READ))],
) -> ValidationResponse:
    """提交前预校验：参数、必需输入文件、资源规格。

    **不落库**——只返回校验结论，让用户一次看到所有问题，
    而不是提交后逐个报错。
    """
    templates = TemplateRepository(session)
    template = templates.get(template_version_id)
    if template is None or not _visible(template.tenant_id, ctx.tenant_id):
        raise NotFoundError("模板不存在")

    applications = ApplicationRepository(session)
    app_version = applications.get_version(template.application_version_id)
    if app_version is None:
        raise NotFoundError("软件版本不存在")

    request = None
    if payload.resource_request:
        request = _build_resource_request(payload.resource_request)

    result = validate_submission(
        template=template,
        app_version=app_version,
        parameters=payload.parameters,
        resource_request=request,
        input_roles=payload.input_roles,
    )
    return ValidationResponse.from_result(result)


@router.get("/resource-pools", response_model=list[ResourcePoolResponse])
def list_resource_pools(
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.TEMPLATE_READ))],
) -> list[ResourcePoolResponse]:
    """当前租户可用的资源池。"""
    from mtcasp.infrastructure.db.catalog_repositories import ResourcePoolRepository

    pools = ResourcePoolRepository(session).list_for_tenant(ctx.tenant_id)
    return [ResourcePoolResponse.from_domain(pool) for pool in pools]


def _visible(template_tenant_id: uuid.UUID | None, tenant_id: uuid.UUID) -> bool:
    """公共模板（tenant_id 为空）对所有租户可见。"""
    return template_tenant_id is None or template_tenant_id == tenant_id


def _build_resource_request(payload: dict[str, Any]) -> ResourceRequest:
    """把请求体转成领域对象，非法字段直接报错。"""
    allowed = {
        "cpu_cores",
        "mem_mb",
        "gpu_count",
        "gpu_type",
        "nodes",
        "max_runtime_seconds",
    }
    unknown = set(payload) - allowed
    if unknown:
        raise ValidationFailedError(
            "资源请求包含未知字段", {"unknown": sorted(unknown), "allowed": sorted(allowed)}
        )
    try:
        return ResourceRequest(
            cpu_cores=int(payload.get("cpu_cores", 1)),
            mem_mb=int(payload.get("mem_mb", 4096)),
            gpu_count=int(payload.get("gpu_count", 0)),
            gpu_type=payload.get("gpu_type"),
            nodes=int(payload.get("nodes", 1)),
            max_runtime_seconds=int(payload.get("max_runtime_seconds", 86_400)),
        )
    except (TypeError, ValueError) as exc:
        raise ValidationFailedError("资源请求字段类型非法", {"resource_request": payload}) from exc
