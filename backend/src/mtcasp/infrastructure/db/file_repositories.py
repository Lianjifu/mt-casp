"""项目文件树仓储。

**目录与文件同表**——``parent_id`` 自引用形成树，
目录就是 ``kind='FOLDER'`` 的那一类节点。分开建表的话，
"目录里的文件"和"文件表里的文件"迟早对不上。

查询一律带 ``tenant_id`` 与 ``project_id``——
**跨项目的文件一律当作不存在**，不用 403 告诉调用方"确实有这么个东西"。
"""

from __future__ import annotations

import uuid

from sqlalchemy import Select, case, select
from sqlalchemy.orm import Session

from mtcasp.domain.files.entities import ProjectFile
from mtcasp.infrastructure.db.models import ProjectFile as ProjectFileModel
from mtcasp.infrastructure.db.repositories import flush_or_duplicate

#: 目录节点
KIND_FOLDER = "FOLDER"
#: 文件节点
KIND_FILE = "FILE"


class ProjectFileRepository:
    """项目文件仓储。租户与项目作用域强制。"""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create_folder(
        self,
        *,
        tenant_id: uuid.UUID,
        project_id: uuid.UUID,
        parent_id: uuid.UUID | None,
        name: str,
        created_by: uuid.UUID | None = None,
    ) -> ProjectFile:
        """建目录。"""
        model = ProjectFileModel(
            tenant_id=tenant_id,
            project_id=project_id,
            parent_id=parent_id,
            name=name,
            kind=KIND_FOLDER,
            created_by=created_by,
        )
        self._session.add(model)
        flush_or_duplicate(self._session, duplicate_message=f"同名目录已存在: {name}")
        return _to_file(model)

    def create_file(
        self,
        *,
        tenant_id: uuid.UUID,
        project_id: uuid.UUID,
        parent_id: uuid.UUID | None,
        name: str,
        object_key: str,
        size_bytes: int,
        content_type: str | None = None,
        checksum_sha256: str | None = None,
        created_by: uuid.UUID | None = None,
    ) -> ProjectFile:
        """登记一个已上传的文件。"""
        model = ProjectFileModel(
            tenant_id=tenant_id,
            project_id=project_id,
            parent_id=parent_id,
            name=name,
            kind=KIND_FILE,
            object_key=object_key,
            size_bytes=size_bytes,
            content_type=content_type,
            checksum_sha256=checksum_sha256,
            created_by=created_by,
        )
        self._session.add(model)
        flush_or_duplicate(self._session, duplicate_message=f"同名文件已存在: {name}")
        return _to_file(model)

    def get(
        self, *, tenant_id: uuid.UUID, project_id: uuid.UUID, file_id: uuid.UUID
    ) -> ProjectFile | None:
        """按 ID 取节点。跨租户或跨项目一律取不到。"""
        stmt = (
            select(ProjectFileModel)
            .where(ProjectFileModel.id == file_id)
            .where(ProjectFileModel.tenant_id == tenant_id)
            .where(ProjectFileModel.project_id == project_id)
        )
        model = self._session.execute(stmt).scalar_one_or_none()
        return _to_file(model) if model else None

    def list_children(
        self,
        *,
        tenant_id: uuid.UUID,
        project_id: uuid.UUID,
        parent_id: uuid.UUID | None = None,
        keyword: str | None = None,
    ) -> list[ProjectFile]:
        """列某一层的直接子节点。

        **目录排在文件前面**——文件管理界面里目录是导航入口，
        混在文件中间会让人找不到路。
        """
        stmt: Select[tuple[ProjectFileModel]] = (
            select(ProjectFileModel)
            .where(ProjectFileModel.tenant_id == tenant_id)
            .where(ProjectFileModel.project_id == project_id)
        )
        if parent_id is None:
            stmt = stmt.where(ProjectFileModel.parent_id.is_(None))
        else:
            stmt = stmt.where(ProjectFileModel.parent_id == parent_id)
        if keyword:
            # 关键字里可能带 % 与 _，转义掉——否则 LIKE 会把它们当通配符
            pattern = f"%{_escape_like(keyword)}%"
            stmt = stmt.where(ProjectFileModel.name.ilike(pattern, escape="\\"))
        stmt = stmt.order_by(
            # 目录排在文件前面——按字母排的话 "FILE" 会排在 "FOLDER" 前面
            case((ProjectFileModel.kind == KIND_FOLDER, 0), else_=1),
            ProjectFileModel.name,
            ProjectFileModel.id,
        )
        models = self._session.execute(stmt).scalars().all()
        return [_to_file(model) for model in models]

    def exists_same_name(
        self,
        *,
        tenant_id: uuid.UUID,
        project_id: uuid.UUID,
        parent_id: uuid.UUID | None,
        name: str,
        exclude_id: uuid.UUID | None = None,
    ) -> bool:
        """同一目录下是否已有同名节点。"""
        stmt = (
            select(ProjectFileModel.id)
            .where(ProjectFileModel.tenant_id == tenant_id)
            .where(ProjectFileModel.project_id == project_id)
            .where(ProjectFileModel.name == name)
        )
        if parent_id is None:
            stmt = stmt.where(ProjectFileModel.parent_id.is_(None))
        else:
            stmt = stmt.where(ProjectFileModel.parent_id == parent_id)
        if exclude_id is not None:
            stmt = stmt.where(ProjectFileModel.id != exclude_id)
        return self._session.execute(stmt).first() is not None

    def rename(
        self, *, tenant_id: uuid.UUID, project_id: uuid.UUID, file_id: uuid.UUID, name: str
    ) -> ProjectFile | None:
        """改名。**不能跨目录移动**——移动要重写整棵子树的键，代价太高。

        节点不存在或不属于当前租户/项目时返回 ``None``。
        """
        model = self._session.get(ProjectFileModel, file_id)
        if model is None or model.tenant_id != tenant_id or model.project_id != project_id:
            return None
        model.name = name
        flush_or_duplicate(self._session, duplicate_message=f"同名节点已存在: {name}")
        return _to_file(model)

    def list_subtree(
        self, *, tenant_id: uuid.UUID, project_id: uuid.UUID, root_id: uuid.UUID
    ) -> list[ProjectFile]:
        """取一棵子树（含自己）。

        **逐层下探而不是一条递归 SQL**——层数就是目录深度，
        用户能造出来的深度有限，逐层查反而更好读。
        """
        collected: list[ProjectFile] = []
        frontier = [root_id]
        seen: set[uuid.UUID] = set()
        while frontier:
            current = frontier.pop()
            if current in seen:
                continue
            seen.add(current)
            stmt = (
                select(ProjectFileModel)
                .where(ProjectFileModel.tenant_id == tenant_id)
                .where(ProjectFileModel.project_id == project_id)
                .where(ProjectFileModel.parent_id == current)
            )
            models = self._session.execute(stmt).scalars().all()
            for model in models:
                collected.append(_to_file(model))
                frontier.append(model.id)
        return collected

    def delete(self, *, tenant_id: uuid.UUID, project_id: uuid.UUID, file_id: uuid.UUID) -> bool:
        """删节点。**子节点由数据库的级联删除收尾**。

        返回是否真的删掉了——节点不存在或不属于当前租户/项目时返回 ``False``。
        """
        model = self._session.get(ProjectFileModel, file_id)
        if model is None or model.tenant_id != tenant_id or model.project_id != project_id:
            return False
        self._session.delete(model)
        self._session.flush()
        return True

    def count_by_kind(self, *, tenant_id: uuid.UUID, project_id: uuid.UUID, kind: str) -> int:
        """统计某一类节点的数量。"""
        stmt = (
            select(ProjectFileModel.id)
            .where(ProjectFileModel.tenant_id == tenant_id)
            .where(ProjectFileModel.project_id == project_id)
            .where(ProjectFileModel.kind == kind)
        )
        return len(self._session.execute(stmt).all())


def _escape_like(value: str) -> str:
    """转义 LIKE 里的通配符。"""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _to_file(model: ProjectFileModel) -> ProjectFile:
    return ProjectFile(
        id=model.id,
        tenant_id=model.tenant_id,
        project_id=model.project_id,
        parent_id=model.parent_id,
        name=model.name,
        kind=model.kind,
        object_key=model.object_key,
        size_bytes=model.size_bytes,
        content_type=model.content_type,
        checksum_sha256=model.checksum_sha256,
        created_by=model.created_by,
        created_at=model.created_at,
        updated_at=model.updated_at,
    )


__all__ = ["KIND_FILE", "KIND_FOLDER", "ProjectFile", "ProjectFileRepository"]
