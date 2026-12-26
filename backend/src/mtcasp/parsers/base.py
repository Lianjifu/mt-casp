"""解析器框架与版本化注册表（RUN-02）。

**解析器按 ``parser_key`` + 版本号定位**：软件版本上记着 ``parser_key``，
注册表负责把它解析到具体的解析器实现。版本找不到要**明确报错**——
静默退回默认解析器只会产出看似正常、实则无意义的结果。

解析器是纯逻辑：不碰数据库，不发网络请求，输入输出都是值对象。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any, Protocol

from mtcasp.domain.enums import ComputationStatus


class ParserError(Exception):
    """解析失败。"""


class ParserNotFoundError(ParserError):
    """解析器不存在或版本缺失。"""


class ParserInputError(ParserError):
    """输入不满足解析前提（缺文件、格式不对）。"""


@dataclass(frozen=True, slots=True)
class ArtifactInput:
    """一个待解析的文件。"""

    filename: str
    content: bytes

    @property
    def text(self) -> str:
        """按 UTF-8 解码。解码失败抛 ``ParserInputError``。"""
        try:
            return self.content.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ParserInputError(f"文件不是合法 UTF-8 文本: {self.filename}") from exc


@dataclass(frozen=True, slots=True)
class ParseRequest:
    """解析输入。"""

    attempt_id: uuid.UUID
    job_id: uuid.UUID
    project_id: uuid.UUID
    #: 待解析的产物
    artifacts: tuple[ArtifactInput, ...] = ()
    #: 任务参数
    parameters: dict[str, Any] = field(default_factory=dict)
    #: 软件版本的 ``output_spec``——期望产物与元数据 schema
    output_spec: dict[str, Any] = field(default_factory=dict)

    def artifact(self, filename: str) -> ArtifactInput:
        """按文件名取产物。取不到抛 ``ParserInputError``。"""
        for item in self.artifacts:
            if item.filename == filename:
                return item
        raise ParserInputError(f"缺少产物文件: {filename}")

    def find_artifact(self, filename: str) -> ArtifactInput | None:
        """按文件名取产物，取不到返回 ``None``。"""
        for item in self.artifacts:
            if item.filename == filename:
                return item
        return None


@dataclass(frozen=True, slots=True)
class Metric:
    """一个抽取出来的指标。"""

    value: float
    unit: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"value": self.value, "unit": self.unit}


@dataclass(frozen=True, slots=True)
class ParseResult:
    """解析结果。

    ``computation_status`` 是**解析器自己的判断**——
    规则引擎随后会再判一次，两者的结论都要落到
    ``result_summaries`` 里，便于事后追溯是谁给的结论。
    """

    metrics: dict[str, Metric] = field(default_factory=dict)
    #: 解析器读到的收敛标志；读不到就是 ``None``（不是"没收敛"）
    converged: bool | None = None
    computation_status: ComputationStatus = ComputationStatus.UNKNOWN
    #: 解析过程中的附加信息（迭代次数、警告等）
    detail: dict[str, Any] = field(default_factory=dict)

    def metrics_dict(self) -> dict[str, Any]:
        """指标的可存储形式。"""
        return {name: metric.to_dict() for name, metric in self.metrics.items()}


class Parser(Protocol):
    """解析器协议。

    **实现必须无副作用**——同一个输入重复解析给出同样的输出，
    解析重试（RUN-06）靠这个性质保证幂等。
    """

    #: 解析器标识，与 ``application_versions.parser_key`` 对应
    key: str
    #: 解析器版本
    version: str

    def parse(self, request: ParseRequest) -> ParseResult:
        """解析。失败抛 ``ParserError``。"""
        ...


@dataclass(frozen=True, slots=True)
class ParserInfo:
    """注册表里的解析器信息。"""

    key: str
    version: str
    description: str = ""


class ParserRegistry:
    """版本化解析器注册表。

    **按 key + version 精确查找**；只给 key 时取**最新版**。
    版本缺失明确报错——不静默退回别的版本。
    """

    def __init__(self) -> None:
        self._parsers: dict[tuple[str, str], Parser] = {}

    def register(self, parser: Parser) -> None:
        """注册一个解析器。同一 key+version 后注册覆盖先注册。"""
        self._parsers[(parser.key, parser.version)] = parser

    def get(self, key: str, version: str | None = None) -> Parser:
        """取解析器。

        ``version`` 为空时取最新版（版本号按语义化比较，取最大的）。
        指定版本但不存在 → ``ParserNotFoundError``。
        """
        if version:
            parser = self._parsers.get((key, version))
            if parser is None:
                available = sorted(v for k, v in self._parsers if k == key)
                raise ParserNotFoundError(
                    f"解析器版本不存在: {key} v{version}（可用版本: {available or '无'}）"
                )
            return parser

        versions = [v for k, v in self._parsers if k == key]
        if not versions:
            raise ParserNotFoundError(f"没有登记的解析器: {key}")
        latest = max(versions, key=_version_sort_key)
        return self._parsers[(key, latest)]

    def resolve(self, parser_key: str | None) -> Parser | None:
        """按软件版本上的 ``parser_key`` 解析。

        **没配解析器返回 ``None``**——不是错误，
        只是这个软件不做结构化解析。
        """
        if not parser_key:
            return None
        try:
            return self.get(parser_key)
        except ParserNotFoundError:
            raise

    def list_parsers(self) -> list[ParserInfo]:
        """列出登记的解析器。"""
        return [ParserInfo(key=key, version=version) for key, version in sorted(self._parsers)]


def _version_sort_key(version: str) -> tuple[int, ...]:
    """版本号排序键。

    ``v1`` / ``v2`` / ``v10`` 都能正确排序——
    纯字符串比较会把 ``v10`` 排到 ``v2`` 前面。
    """
    parts: list[int] = []
    for chunk in version.lstrip("vV").split("."):
        digits = "".join(char for char in chunk if char.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts)
