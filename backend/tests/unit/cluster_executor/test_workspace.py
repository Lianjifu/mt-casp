"""工作目录规范的单元测试。

**跨租户不可读**是硬要求——目录权限要能证明这一点。
"""

from __future__ import annotations

import os
import uuid
from pathlib import Path

import pytest

from mtcasp.cluster_executor.core.workspace import (
    DIRECTORY_MODE,
    WorkspaceLayout,
    group_readable,
    is_world_readable,
)


def _layout(tmp_path: Path) -> WorkspaceLayout:
    return WorkspaceLayout.for_attempt(
        workspace_root=str(tmp_path),
        tenant_id=uuid.UUID(int=1),
        project_id=uuid.UUID(int=2),
        job_id=uuid.UUID(int=3),
        attempt_id=uuid.UUID(int=4),
    )


def test_layout_path_follows_the_spec(tmp_path: Path) -> None:
    """路径固定为 /workspace/{租户}/{项目}/{任务}/{尝试}/。"""
    layout = _layout(tmp_path)
    assert layout.root == (
        tmp_path
        / str(uuid.UUID(int=1))
        / str(uuid.UUID(int=2))
        / str(uuid.UUID(int=3))
        / str(uuid.UUID(int=4))
    )
    assert layout.input_dir.name == "input"
    assert layout.output_dir.name == "output"
    assert layout.logs_dir.name == "logs"
    assert layout.checkpoint_dir.name == "checkpoint"
    assert layout.metadata_path.name == "metadata.json"


def test_ensure_creates_the_directory_tree(tmp_path: Path) -> None:
    layout = _layout(tmp_path).ensure()
    for path in (
        layout.root,
        layout.input_dir,
        layout.output_dir,
        layout.logs_dir,
        layout.checkpoint_dir,
    ):
        assert path.is_dir()


def test_directories_are_not_world_readable(tmp_path: Path) -> None:
    """其他用户不可读——跨租户隔离靠的就是这个。"""
    layout = _layout(tmp_path).ensure()
    assert is_world_readable(layout.root) is False
    assert is_world_readable(layout.input_dir) is False


def test_directories_are_group_readable(tmp_path: Path) -> None:
    """同组可读——同一租户内的用户要能互相看得到。"""
    layout = _layout(tmp_path).ensure()
    assert group_readable(layout.root) is True


def test_metadata_file_is_written(tmp_path: Path) -> None:
    layout = _layout(tmp_path).ensure()
    layout.write_metadata({"job_id": "3", "parameters": {"encut": 520}})
    assert layout.metadata_path.is_file()
    assert "encut" in layout.metadata_path.read_text()


def test_metadata_file_is_not_world_readable(tmp_path: Path) -> None:
    layout = _layout(tmp_path).ensure()
    layout.write_metadata({"x": 1})
    assert is_world_readable(layout.metadata_path) is False


def test_ensure_is_idempotent(tmp_path: Path) -> None:
    layout = _layout(tmp_path)
    layout.ensure()
    layout.ensure()
    assert layout.input_dir.is_dir()


@pytest.mark.skipif(os.geteuid() == 0, reason="root 绕过权限位")
def test_directory_mode_is_applied(tmp_path: Path) -> None:
    layout = _layout(tmp_path).ensure()
    assert layout.root.stat().st_mode & 0o777 == DIRECTORY_MODE
