"""工作目录规范。

路径固定为::

    /workspace/{tenant_id}/{project_id}/{job_id}/{attempt_id}/
    ├── input/      # 校验后的输入文件
    ├── output/     # 求解器产物
    ├── logs/       # slurm-%j.out, stderr, app.log
    ├── checkpoint/ # 检查点
    └── metadata.json  # attempt、模板、参数、资源、sbatch 脚本副本

**跨租户不可读**——目录权限按"租户 gid"设置，同一租户内的用户可读，
别的租户读不到。
"""

from __future__ import annotations

import json
import os
import stat
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

#: 目录权限。属主可读写，同组可读（受限于 gid），其他人无权限。
DIRECTORY_MODE = 0o750
#: 文件权限。同组可读，其他人无权限。
FILE_MODE = 0o640


@dataclass(frozen=True, slots=True)
class WorkspaceLayout:
    """一次执行的工作目录布局。"""

    root: Path
    input_dir: Path
    output_dir: Path
    logs_dir: Path
    checkpoint_dir: Path
    metadata_path: Path

    @classmethod
    def for_attempt(
        cls,
        *,
        workspace_root: str,
        tenant_id: uuid.UUID,
        project_id: uuid.UUID,
        job_id: uuid.UUID,
        attempt_id: uuid.UUID,
    ) -> WorkspaceLayout:
        """按规范拼出目录。"""
        base = (
            Path(workspace_root).resolve()
            / str(tenant_id)
            / str(project_id)
            / str(job_id)
            / str(attempt_id)
        )
        return cls(
            root=base,
            input_dir=base / "input",
            output_dir=base / "output",
            logs_dir=base / "logs",
            checkpoint_dir=base / "checkpoint",
            metadata_path=base / "metadata.json",
        )

    def ensure(self) -> WorkspaceLayout:
        """建好目录树并设置权限。"""
        for path in (
            self.root,
            self.input_dir,
            self.output_dir,
            self.logs_dir,
            self.checkpoint_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)
            _apply_mode(path, DIRECTORY_MODE)
        return self

    def write_metadata(self, metadata: dict[str, Any]) -> Path:
        """写 ``metadata.json``——供事后追溯。"""
        self.metadata_path.write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        _apply_mode(self.metadata_path, FILE_MODE)
        return self.metadata_path


def _apply_mode(path: Path, mode: int) -> None:
    """设置权限位。

    **不跟随符号链接**——``chmod`` 跟随链接会改到别处的文件。
    """
    os.chmod(path, mode, follow_symlinks=False)


def is_world_readable(path: Path) -> bool:
    """路径是否对其他用户可读。跨租户隔离的检查项。"""
    info = path.stat()
    return bool(info.st_mode & stat.S_IROTH)


def group_readable(path: Path) -> bool:
    """路径是否对同组可读（同租户共享）。"""
    info = path.stat()
    return bool(info.st_mode & stat.S_IRGRP)
