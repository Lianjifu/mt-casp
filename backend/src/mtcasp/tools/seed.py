"""开发用数据初始化工具。

在空库上快速造出可登录的演示环境，不往迁移里塞种子数据——
迁移保持"只管结构"，演示数据由显式命令生成，避免生产库被误种。

用法::

    python -m mtcasp.tools.seed --tenant demo --email admin@example.com \\
        --password 'ChangeMe123!' --admin
"""

from __future__ import annotations

import argparse
import sys

from mtcasp.domain.enums import ProjectRole, TenantRole
from mtcasp.infrastructure.db.engine import session_scope
from mtcasp.infrastructure.db.repositories import (
    MembershipRepository,
    ProjectRepository,
    TenantRepository,
    UserRepository,
)
from mtcasp.infrastructure.security.password import hash_password


def seed(
    *,
    tenant_slug: str,
    tenant_name: str,
    email: str,
    display_name: str,
    password: str,
    is_platform_admin: bool,
    tenant_role: TenantRole,
    project_slug: str | None,
    project_name: str | None,
) -> None:
    """创建租户、用户、成员与可选项目。"""
    with session_scope() as session:
        tenants = TenantRepository(session)
        tenant = tenants.get_by_slug(tenant_slug)
        if tenant is None:
            tenant = tenants.create(slug=tenant_slug, name=tenant_name)

        users = UserRepository(session)
        user = users.get_by_email(email)
        if user is None:
            user = users.create(
                email=email,
                display_name=display_name,
                password_hash=hash_password(password),
                is_platform_admin=is_platform_admin,
            )

        memberships = MembershipRepository(session)
        roles = memberships.list_roles(user.id)
        if tenant.id not in roles:
            memberships.add(tenant_id=tenant.id, user_id=user.id, role=tenant_role)

        if project_slug and project_name:
            projects = ProjectRepository(session)
            project = projects.get_by_slug(tenant.id, project_slug)
            if project is None:
                project = projects.create(
                    tenant_id=tenant.id,
                    slug=project_slug,
                    name=project_name,
                    description=None,
                    owner_user_id=user.id,
                )
                projects.add_member(
                    project_id=project.id, user_id=user.id, role=ProjectRole.PROJECT_ADMIN
                )

        print(
            f"就绪：租户 {tenant.slug} / 用户 {user.email} / "
            f"平台管理员={is_platform_admin} / 租户角色={tenant_role.value}"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="初始化开发演示数据")
    parser.add_argument("--tenant", default="demo", help="租户标识")
    parser.add_argument("--tenant-name", default="演示租户")
    parser.add_argument("--email", default="admin@example.com")
    parser.add_argument("--display-name", default="平台管理员")
    parser.add_argument("--password", default="ChangeMe123!")
    parser.add_argument("--admin", action="store_true", help="设为平台管理员")
    parser.add_argument(
        "--role",
        choices=[role.value for role in TenantRole],
        default=TenantRole.TENANT_ADMIN.value,
        help="租户内角色",
    )
    parser.add_argument("--project", default=None, help="同时创建的项目标识")
    parser.add_argument("--project-name", default=None)
    args = parser.parse_args()

    seed(
        tenant_slug=args.tenant,
        tenant_name=args.tenant_name,
        email=args.email,
        display_name=args.display_name,
        password=args.password,
        is_platform_admin=args.admin,
        tenant_role=TenantRole(args.role),
        project_slug=args.project,
        project_name=args.project_name,
    )
    sys.exit(0)


if __name__ == "__main__":
    main()
