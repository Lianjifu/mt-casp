"""本地提交记录（SQLite）。

**为什么需要本地存储**：``sbatch`` 返回回执后、平台收到回执前，
Executor 可能崩溃或网络断开。此时作业**可能已经提交了**——
盲目重提会重复占用资源。

本地记录让 Executor 重启后能回答："这个 attempt 我提交过吗？
提交回执是什么？"——据此决定是重提还是补写回执。

表刻意保持简单：只记"我做了什么"，不缓存平台状态。
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

#: 提交记录表
_SCHEMA = """
CREATE TABLE IF NOT EXISTS submit_receipts (
    attempt_id       TEXT PRIMARY KEY,
    idempotency_token TEXT NOT NULL,
    external_job_id  TEXT,
    sbatch_stdout    TEXT,
    script_path      TEXT,
    submitted_at     TEXT NOT NULL,
    confirmed        INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_submit_receipts_confirmed
    ON submit_receipts (confirmed, submitted_at);

-- 已执行的命令：command_id 唯一，用于命令幂等
CREATE TABLE IF NOT EXISTS processed_commands (
    command_id   TEXT PRIMARY KEY,
    command_type TEXT NOT NULL,
    status       TEXT NOT NULL,
    result       TEXT,
    processed_at TEXT NOT NULL
);

-- 心跳记录：用于观测上报成功率
CREATE TABLE IF NOT EXISTS heartbeats (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    sent_at    TEXT NOT NULL,
    ok         INTEGER NOT NULL,
    detail     TEXT
);

-- 跟踪中的作业：Executor 定期把这些作业的状态推给平台。
-- 平台不主动连集群（ADR-1），对账靠这份推送。
CREATE TABLE IF NOT EXISTS tracked_attempts (
    attempt_id       TEXT PRIMARY KEY,
    external_job_id  TEXT,
    submitted_at     TEXT NOT NULL,
    last_state       TEXT,
    last_reported_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_tracked_attempts_last_state
    ON tracked_attempts (last_state);
"""

#: 终态——到了这里就不用再跟踪了
TERMINAL_STATES = frozenset({"COMPLETED", "FAILED", "CANCELLED", "TIMEOUT", "MISSING"})


@dataclass(frozen=True, slots=True)
class SubmitRecord:
    """一条提交记录。"""

    attempt_id: uuid.UUID
    idempotency_token: str
    external_job_id: str | None
    sbatch_stdout: str
    script_path: str
    submitted_at: datetime
    confirmed: bool

    @property
    def needs_lookup(self) -> bool:
        """是否需要反查——提交了但回执还没确认。"""
        return not self.confirmed


@dataclass(frozen=True, slots=True)
class TrackedAttempt:
    """一个跟踪中的作业。"""

    attempt_id: uuid.UUID
    external_job_id: str | None
    submitted_at: datetime
    last_state: str | None = None
    last_reported_at: datetime | None = None


class LocalStore:
    """本地 SQLite 存储。

    **每次操作独立开连接**——Executor 是单进程多线程的模型，
    SQLite 连接不能跨线程共享。
    """

    def __init__(self, path: str) -> None:
        self._path = Path(path)
        if self._path.parent and not self._path.parent.exists():
            self._path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self._path, timeout=30.0)
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.executescript(_SCHEMA)

    # ---- 提交记录 ----

    def record_submit(
        self,
        *,
        attempt_id: uuid.UUID,
        idempotency_token: str,
        external_job_id: str | None,
        sbatch_stdout: str,
        script_path: str,
        confirmed: bool,
    ) -> SubmitRecord:
        """写入提交记录。

        **同一 attempt 只写一次**——重复写入会覆盖已有的外部作业号，
        丢掉"已提交"的证据。
        """
        submitted_at = datetime.now(UTC)
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO submit_receipts
                    (attempt_id, idempotency_token, external_job_id,
                     sbatch_stdout, script_path, submitted_at, confirmed)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(attempt_id) DO NOTHING
                """,
                (
                    str(attempt_id),
                    idempotency_token,
                    external_job_id,
                    sbatch_stdout,
                    script_path,
                    submitted_at.isoformat(),
                    1 if confirmed else 0,
                ),
            )
        record = self.get_submit(attempt_id)
        if record is None:  # pragma: no cover - 插入后立刻查不到属于异常
            raise RuntimeError("提交记录写入后读不到")
        return record

    def get_submit(self, attempt_id: uuid.UUID) -> SubmitRecord | None:
        """取一条提交记录。"""
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM submit_receipts WHERE attempt_id = ?", (str(attempt_id),)
            ).fetchone()
        if row is None:
            return None
        return SubmitRecord(
            attempt_id=uuid.UUID(row["attempt_id"]),
            idempotency_token=row["idempotency_token"],
            external_job_id=row["external_job_id"],
            sbatch_stdout=row["sbatch_stdout"] or "",
            script_path=row["script_path"] or "",
            submitted_at=datetime.fromisoformat(row["submitted_at"]),
            confirmed=bool(row["confirmed"]),
        )

    def confirm_submit(self, attempt_id: uuid.UUID, external_job_id: str) -> None:
        """确认提交成功（回执已送达平台）。"""
        with self._connect() as connection:
            connection.execute(
                """
                UPDATE submit_receipts
                   SET external_job_id = ?, confirmed = 1
                 WHERE attempt_id = ?
                """,
                (external_job_id, str(attempt_id)),
            )

    def forget_submit(self, attempt_id: uuid.UUID) -> None:
        """删除提交记录。

        只在"确认上次确实没提交成功"时调用——
        删掉记录就等于放弃了"已提交"的证据，
        下一次会真的再提一次作业。
        """
        with self._connect() as connection:
            connection.execute(
                "DELETE FROM submit_receipts WHERE attempt_id = ?", (str(attempt_id),)
            )

    def pending_receipts(self, *, older_than_seconds: int = 0) -> list[SubmitRecord]:
        """取待反查的提交记录。

        ``older_than_seconds`` 用于只挑"等够久"的——
        刚提交的作业可能还没进 Slurm 的记账，立刻反查会查不到。
        """
        cutoff = datetime.now(UTC).timestamp() - older_than_seconds
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM submit_receipts WHERE confirmed = 0 ORDER BY submitted_at"
            ).fetchall()
        records = [
            SubmitRecord(
                attempt_id=uuid.UUID(row["attempt_id"]),
                idempotency_token=row["idempotency_token"],
                external_job_id=row["external_job_id"],
                sbatch_stdout=row["sbatch_stdout"] or "",
                script_path=row["script_path"] or "",
                submitted_at=datetime.fromisoformat(row["submitted_at"]),
                confirmed=bool(row["confirmed"]),
            )
            for row in rows
        ]
        return [record for record in records if record.submitted_at.timestamp() <= cutoff]

    # ---- 作业状态跟踪 ----

    def track_attempt(
        self,
        *,
        attempt_id: uuid.UUID,
        external_job_id: str | None,
        submitted_at: datetime | None = None,
    ) -> None:
        """登记一个需要跟踪状态的作业。

        已登记的只更新作业号——**不要覆盖已上报的状态**，
        否则每次重新跟踪都会让平台以为状态又变了。
        """
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO tracked_attempts
                    (attempt_id, external_job_id, submitted_at)
                VALUES (?, ?, ?)
                ON CONFLICT(attempt_id) DO UPDATE SET
                    external_job_id = COALESCE(
                        excluded.external_job_id, tracked_attempts.external_job_id
                    )
                """,
                (
                    str(attempt_id),
                    external_job_id,
                    (submitted_at or datetime.now(UTC)).isoformat(),
                ),
            )

    def pending_tracking(self) -> list[TrackedAttempt]:
        """还没到终态、需要继续上报状态的作业。"""
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM tracked_attempts
                 WHERE last_state IS NULL OR last_state NOT IN (?, ?, ?, ?, ?)
                 ORDER BY submitted_at
                """,
                tuple(sorted(TERMINAL_STATES)),
            ).fetchall()
        return [
            TrackedAttempt(
                attempt_id=uuid.UUID(row["attempt_id"]),
                external_job_id=row["external_job_id"],
                submitted_at=datetime.fromisoformat(row["submitted_at"]),
                last_state=row["last_state"],
                last_reported_at=(
                    datetime.fromisoformat(row["last_reported_at"])
                    if row["last_reported_at"]
                    else None
                ),
            )
            for row in rows
        ]

    def get_tracked(self, attempt_id: uuid.UUID) -> TrackedAttempt | None:
        """取一个跟踪记录。"""
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM tracked_attempts WHERE attempt_id = ?", (str(attempt_id),)
            ).fetchone()
        if row is None:
            return None
        return TrackedAttempt(
            attempt_id=uuid.UUID(row["attempt_id"]),
            external_job_id=row["external_job_id"],
            submitted_at=datetime.fromisoformat(row["submitted_at"]),
            last_state=row["last_state"],
            last_reported_at=(
                datetime.fromisoformat(row["last_reported_at"]) if row["last_reported_at"] else None
            ),
        )

    def mark_reported(self, *, attempt_id: uuid.UUID, state: str) -> None:
        """记下已上报的状态。"""
        with self._connect() as connection:
            connection.execute(
                """
                UPDATE tracked_attempts
                   SET last_state = ?, last_reported_at = ?
                 WHERE attempt_id = ?
                """,
                (state, datetime.now(UTC).isoformat(), str(attempt_id)),
            )

    # ---- 命令幂等 ----

    def claim_command(self, *, command_id: uuid.UUID, command_type: str) -> bool:
        """认领一条命令。

        返回 ``True`` 表示**本次是首次认领**——
        ``False`` 表示这条命令之前已经处理过，调用方应跳过，
        避免同一条命令被执行两次。

        **认领与记录结果是两件事**——认领只插入不改写，
        否则重放命令会把已记录的终态抹成 ``PROCESSING``。
        """
        with self._connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO processed_commands
                    (command_id, command_type, status, result, processed_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(command_id) DO NOTHING
                """,
                (
                    str(command_id),
                    command_type,
                    "PROCESSING",
                    "{}",
                    datetime.now(UTC).isoformat(),
                ),
            )
            return cursor.rowcount > 0

    def finish_command(
        self,
        *,
        command_id: uuid.UUID,
        status: str,
        result: dict[str, Any] | None = None,
    ) -> None:
        """记录命令的处理结果。"""
        with self._connect() as connection:
            connection.execute(
                """
                UPDATE processed_commands
                   SET status = ?, result = ?, processed_at = ?
                 WHERE command_id = ?
                """,
                (
                    status,
                    json.dumps(result or {}, ensure_ascii=False),
                    datetime.now(UTC).isoformat(),
                    str(command_id),
                ),
            )

    def get_command(self, command_id: uuid.UUID) -> dict[str, Any] | None:
        """取命令处理记录。"""
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM processed_commands WHERE command_id = ?", (str(command_id),)
            ).fetchone()
        if row is None:
            return None
        return {
            "command_id": row["command_id"],
            "command_type": row["command_type"],
            "status": row["status"],
            "result": json.loads(row["result"] or "{}"),
            "processed_at": row["processed_at"],
        }

    # ---- 心跳 ----

    def record_heartbeat(self, *, ok: bool, detail: str | None = None) -> None:
        """记录一次心跳上报的结果。"""
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO heartbeats (sent_at, ok, detail) VALUES (?, ?, ?)",
                (datetime.now(UTC).isoformat(), 1 if ok else 0, detail),
            )

    def heartbeat_stats(self) -> tuple[int, int]:
        """心跳统计：``(成功次数, 失败次数)``。

        排查"平台为什么把集群标成 SUSPECT"时用——
        失败次数持续增长说明心跳发不出去。
        """
        with self._connect() as connection:
            row = connection.execute(
                "SELECT"
                " sum(CASE WHEN ok = 1 THEN 1 ELSE 0 END),"
                " sum(CASE WHEN ok = 0 THEN 1 ELSE 0 END)"
                " FROM heartbeats"
            ).fetchone()
        return int(row[0] or 0), int(row[1] or 0)
