"""RBAC 权限求值测试。"""

from __future__ import annotations

from mtcasp.domain.enums import GroupRole, ProjectRole, SharedPermission, TenantRole
from mtcasp.domain.tenant.rbac import Capability, resolve_capabilities


def test_viewer_is_read_only() -> None:
    caps = resolve_capabilities(project_role=ProjectRole.VIEWER)
    assert Capability.PROJECT_READ in caps
    assert Capability.JOB_READ in caps
    assert Capability.FILE_READ in caps
    assert Capability.JOB_SUBMIT not in caps
    assert Capability.FILE_WRITE not in caps
    assert Capability.PROJECT_MANAGE_MEMBERS not in caps


def test_researcher_can_submit_but_not_manage_members() -> None:
    caps = resolve_capabilities(project_role=ProjectRole.RESEARCHER)
    assert Capability.JOB_SUBMIT in caps
    assert Capability.JOB_CANCEL in caps
    assert Capability.BATCH_CREATE in caps
    assert Capability.FILE_WRITE in caps
    assert Capability.PROJECT_MANAGE_MEMBERS not in caps


def test_project_admin_can_manage_members() -> None:
    caps = resolve_capabilities(project_role=ProjectRole.PROJECT_ADMIN)
    assert Capability.PROJECT_MANAGE_MEMBERS in caps
    assert Capability.PROJECT_WRITE in caps


def test_tenant_admin_has_management_capabilities() -> None:
    caps = resolve_capabilities(tenant_role=TenantRole.TENANT_ADMIN)
    assert Capability.TENANT_MANAGE in caps
    assert Capability.GROUP_MANAGE in caps
    assert Capability.QUOTA_READ in caps
    assert Capability.USAGE_READ in caps
    assert Capability.PROJECT_MANAGE_MEMBERS in caps


def test_auditor_can_read_usage_but_not_write() -> None:
    caps = resolve_capabilities(tenant_role=TenantRole.AUDITOR)
    assert Capability.USAGE_READ in caps
    assert Capability.JOB_READ in caps
    assert Capability.JOB_SUBMIT not in caps
    assert Capability.PROJECT_WRITE not in caps


def test_group_leader_covers_all_projects_of_the_group() -> None:
    caps = resolve_capabilities(group_role=GroupRole.LEADER)
    assert Capability.PROJECT_MANAGE_MEMBERS in caps
    assert Capability.PROJECT_WRITE in caps


def test_group_member_is_read_only() -> None:
    caps = resolve_capabilities(group_role=GroupRole.MEMBER)
    assert Capability.PROJECT_READ in caps
    assert Capability.JOB_SUBMIT not in caps


def test_shared_write_grants_researcher_level() -> None:
    caps = resolve_capabilities(shared=SharedPermission.WRITE)
    assert Capability.JOB_SUBMIT in caps
    assert Capability.PROJECT_MANAGE_MEMBERS not in caps


def test_platform_admin_without_data_grant_cannot_touch_research_data() -> None:
    caps = resolve_capabilities(is_platform_admin=True, has_data_grant=False)
    assert Capability.TENANT_MANAGE in caps
    assert Capability.QUOTA_READ in caps
    assert Capability.FILE_READ not in caps
    assert Capability.PROJECT_READ not in caps


def test_platform_admin_with_data_grant_can_read_research_data() -> None:
    caps = resolve_capabilities(is_platform_admin=True, has_data_grant=True)
    assert Capability.FILE_READ in caps
    assert Capability.PROJECT_READ in caps


def test_roles_are_unioned_not_replaced() -> None:
    caps = resolve_capabilities(tenant_role=TenantRole.AUDITOR, project_role=ProjectRole.RESEARCHER)
    assert Capability.USAGE_READ in caps
    assert Capability.JOB_SUBMIT in caps
