"""配额查询接口。

配额是租户在平台上的资源上限，提交任务前前端用它显示"还剩多少"。
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from mtcasp.application.quota_service import get_quota_usage
from mtcasp.domain.tenant.rbac import Capability
from mtcasp.interfaces.api.deps import DbSession, TenantCtx, require_capability
from mtcasp.interfaces.api.schemas import QuotaResponse

router = APIRouter(prefix="/api/v1/quotas", tags=["quotas"])


@router.get("", response_model=QuotaResponse)
def get_quotas(
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.QUOTA_READ))],
) -> QuotaResponse:
    """当前租户的配额：生效值、已用与剩余。"""
    usage = get_quota_usage(session, tenant_id=ctx.tenant_id)
    return QuotaResponse.from_usage(usage)
