"""安全用例的夹具。

**复用集成测试的数据库夹具**——安全用例要真的落库、
真的发请求，才算验证了越权路径。
"""

from __future__ import annotations

from tests.integration.conftest import (  # noqa: F401 - 夹具再导出
    api_settings,
    clean_db,
    client,
    db_session,
    engine,
)
