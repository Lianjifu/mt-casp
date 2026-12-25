"""软件注册表领域模型。

软件（Application）、软件版本（ApplicationVersion）、模板版本（TemplateVersion）。

**版本不可变**：软件版本与模板版本发布后不可修改，任何变更都新建版本。
已提交的任务引用固定的版本 ID，因此可复现（见 docs/01-backend.md §2.2）。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass(frozen=True, slots=True)
class Application:
    """计算软件。``tenant_id`` 为空表示平台级公共软件。"""

    id: uuid.UUID
    slug: str
    name: str
    category: str
    vendor: str | None = None
    license_type: str = "INTERNAL"
    license_note: str | None = None
    tenant_id: uuid.UUID | None = None
    is_active: bool = True
    created_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class ApplicationVersion:
    """软件的某个版本：固定运行环境、输入契约与输出规范。"""

    id: uuid.UUID
    application_id: uuid.UUID
    version: str
    container_image: str | None = None
    module_name: str | None = None
    binary_path: str | None = None
    runtime_env: dict[str, str] = field(default_factory=dict)
    input_schema: dict[str, Any] = field(default_factory=dict)
    output_spec: dict[str, Any] = field(default_factory=dict)
    parser_key: str | None = None
    resource_bounds: dict[str, Any] = field(default_factory=dict)
    is_active: bool = True
    created_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class TemplateVersion:
    """计算模板的一个版本。

    ``spec`` 结构::

        {
          "parameters": {<JSON Schema>},        # 参数校验规则
          "defaults": {"encut": 520},           # 默认值
          "required_inputs": ["structure"],      # 必需输入文件的角色
          "resource_policy": {                  # 资源范围与约束
            "cpu_cores": {"min": 1, "max": 256},
            "mem_mb": {"min": 4096, "max": 1048576},
            "gpu_count": {"min": 0, "max": 0},
            "max_runtime_seconds": {"max": 86400},
            "pools": ["gpu-pool"],              # 允许的资源池
            "data_residency": "cn-north"
          }
        }
    """

    id: uuid.UUID
    application_version_id: uuid.UUID
    name: str
    version: int
    spec: dict[str, Any] = field(default_factory=dict)
    resource_policy: dict[str, Any] = field(default_factory=dict)
    tenant_id: uuid.UUID | None = None
    is_active: bool = True
    created_at: datetime | None = None
