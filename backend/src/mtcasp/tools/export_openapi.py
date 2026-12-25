"""导出 OpenAPI 契约。

前端据此生成 TypeScript 类型（见 docs/02-frontend.md 的契约同步流程），
契约变更若未同步类型，CI 会失败。

用法::

    python -m mtcasp.tools.export_openapi [输出路径]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from mtcasp.interfaces.api.app import create_app

DEFAULT_OUTPUT = Path("openapi.json")


def export(output: Path) -> None:
    """生成 OpenAPI JSON 到指定路径。"""
    app = create_app()
    payload = app.openapi()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    print(f"已导出 {output}（{len(payload.get('paths', {}))} 个路径）")


def main() -> None:
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_OUTPUT
    export(target)
    sys.exit(0)


if __name__ == "__main__":
    main()
