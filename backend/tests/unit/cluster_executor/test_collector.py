"""采集与直传的单元测试。

**大文件不走平台中转**——这里验证的是"Executor 直传、平台只收元数据"。
"""

from __future__ import annotations

import hashlib
import uuid
from pathlib import Path
from typing import Any

import pytest

from mtcasp.cluster_executor.core.collector import Collector


class RecordingTarget:
    """记录上传内容的假上传目标。"""

    def __init__(self) -> None:
        self.uploads: list[tuple[str, str, bytes]] = []

    def upload(self, *, kind: str, filename: str, content: bytes) -> str:
        self.uploads.append((kind, filename, content))
        return f"job/{kind}/{filename}"


class RecordingPlatform:
    """记录产物回传的假平台。"""

    def __init__(self) -> None:
        self.reports: list[dict[str, Any]] = []

    def report_artifact(self, *, attempt_id: uuid.UUID, **fields: Any) -> None:
        self.reports.append({"attempt_id": str(attempt_id), **fields})


@pytest.fixture
def platform() -> RecordingPlatform:
    """假平台。"""
    return RecordingPlatform()


@pytest.fixture
def target() -> RecordingTarget:
    """假上传目标。"""
    return RecordingTarget()


def _dirs(tmp_path: Path) -> dict[str, Path]:
    """建三组目录并放几个文件。"""
    layout: dict[str, Path] = {}
    for kind, files in (
        ("output", {"OUTCAR": "result data"}),
        ("logs", {"slurm-1.out": "log line"}),
        ("checkpoint", {"ckpt.1": "checkpoint data"}),
    ):
        directory = tmp_path / kind
        directory.mkdir(parents=True, exist_ok=True)
        for name, content in files.items():
            (directory / name).write_text(content)
        layout[kind] = directory
    return layout


def test_collector_uploads_each_group(
    tmp_path: Path, platform: RecordingPlatform, target: RecordingTarget
) -> None:
    collector = Collector(platform=platform)  # type: ignore[arg-type]
    attempt_id = uuid.uuid4()
    collected = collector.collect(attempt_id=attempt_id, layout_dirs=_dirs(tmp_path), target=target)

    assert len(collected) == 3
    # 目录名要映射成平台认的产物类型——平台只认 OUTPUT/LOG/CHECKPOINT
    assert {item["kind"] for item in collected} == {"OUTPUT", "LOG", "CHECKPOINT"}


def test_collector_reports_metadata_with_checksum(
    tmp_path: Path, platform: RecordingPlatform, target: RecordingTarget
) -> None:
    """回调的元数据要带 sha256——平台据此校验内容完整性。"""
    collector = Collector(platform=platform)  # type: ignore[arg-type]
    attempt_id = uuid.uuid4()
    collector.collect(attempt_id=attempt_id, layout_dirs=_dirs(tmp_path), target=target)

    report = next(item for item in platform.reports if item["filename"] == "OUTCAR")
    expected = hashlib.sha256(b"result data").hexdigest()
    assert report["checksum_sha256"] == expected
    assert report["size_bytes"] == len(b"result data")


def test_collector_uploads_content_verbatim(
    tmp_path: Path, platform: RecordingPlatform, target: RecordingTarget
) -> None:
    """上传的内容与磁盘上的一致——不能被截断或改写。"""
    collector = Collector(platform=platform)  # type: ignore[arg-type]
    collector.collect(attempt_id=uuid.uuid4(), layout_dirs=_dirs(tmp_path), target=target)
    uploaded = next(item for item in target.uploads if item[1] == "OUTCAR")
    assert uploaded[2] == b"result data"


def test_collector_skips_missing_directories(
    tmp_path: Path, platform: RecordingPlatform, target: RecordingTarget
) -> None:
    """目录不存在就跳过——不是错误。"""
    collector = Collector(platform=platform)  # type: ignore[arg-type]
    collected = collector.collect(
        attempt_id=uuid.uuid4(),
        layout_dirs={"output": tmp_path / "nope", "logs": tmp_path / "nope2"},
        target=target,
    )
    assert collected == []
    assert target.uploads == []


def test_collector_collects_nested_files(
    tmp_path: Path, platform: RecordingPlatform, target: RecordingTarget
) -> None:
    """子目录里的文件也要采集——求解器常把结果分目录放。"""
    nested = tmp_path / "output" / "sub"
    nested.mkdir(parents=True)
    (nested / "deep.txt").write_text("deep")
    collector = Collector(platform=platform)  # type: ignore[arg-type]
    collected = collector.collect(
        attempt_id=uuid.uuid4(),
        layout_dirs={"output": tmp_path / "output"},
        target=target,
    )
    assert [item["filename"] for item in collected] == ["deep.txt"]


def test_collector_records_relative_path(
    tmp_path: Path, platform: RecordingPlatform, target: RecordingTarget
) -> None:
    """相对路径要记下来——平台侧要还原目录结构。"""
    nested = tmp_path / "output" / "sub"
    nested.mkdir(parents=True)
    (nested / "deep.txt").write_text("deep")
    collector = Collector(platform=platform)  # type: ignore[arg-type]
    collected = collector.collect(
        attempt_id=uuid.uuid4(),
        layout_dirs={"output": tmp_path / "output"},
        target=target,
    )
    assert collected[0]["relative_path"] == "sub/deep.txt"


def test_upload_target_is_used_for_every_file(
    tmp_path: Path, platform: RecordingPlatform, target: RecordingTarget
) -> None:
    collector = Collector(platform=platform)  # type: ignore[arg-type]
    collector.collect(attempt_id=uuid.uuid4(), layout_dirs=_dirs(tmp_path), target=target)
    assert len(target.uploads) == 3


def test_collector_accepts_any_upload_target(
    tmp_path: Path, platform: RecordingPlatform, target: RecordingTarget
) -> None:
    """采集器只依赖协议——换实现不用改采集逻辑。"""
    collector = Collector(platform=platform)  # type: ignore[arg-type]
    collected = collector.collect(
        attempt_id=uuid.uuid4(), layout_dirs=_dirs(tmp_path), target=target
    )
    assert len(collected) == 3
