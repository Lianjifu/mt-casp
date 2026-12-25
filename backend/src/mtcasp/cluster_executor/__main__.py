"""``python -m mtcasp.cluster_executor`` 入口。"""

from __future__ import annotations

import sys

from mtcasp.cluster_executor.cli import main

if __name__ == "__main__":  # pragma: no cover - 进程入口
    sys.exit(main())
