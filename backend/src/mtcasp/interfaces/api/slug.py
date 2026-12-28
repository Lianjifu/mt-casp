"""标识（slug）生成。

**中文名转不出 ASCII 标识**——``"计算材料组"`` 抽掉非字母数字后是空串。
标识不能是空的，所以退回一个短随机标识；用户之后可以在编辑里改。

三处各写一份的话，改一次就要改三处——放这里。
"""

from __future__ import annotations

import re
import uuid

#: 合法标识：小写字母、数字与连字符，以字母或数字开头，最长 64
SLUG_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")

_NON_SLUG = re.compile(r"[^a-zA-Z0-9-]+")
_DASHES = re.compile(r"-{2,}")


def slugify(name: str) -> str:
    """名称转标识。

    **抽不出内容就退回随机标识**——中文名是常态，
    让它直接失败等于告诉用户"这个功能不支持中文"。
    """
    slug = _NON_SLUG.sub("-", name).strip("-").lower()
    slug = _DASHES.sub("-", slug)
    if not slug:
        slug = f"g-{uuid.uuid4().hex[:8]}"
    return slug[:64]
