"""假 Slurm 命令行。

**与 :mod:`mtcasp.cluster_executor.testing.fake_slurm` 的区别**——
那个是进程内的 ``SchedulerAdapter`` 替身，给单元测试用；
这个是**替换 ``sbatch`` / ``squeue`` / ``sacct`` 等二进制**，
让真实的 Executor 代码原封不动地跑完整条链路。

用法：每个命令写一个包装脚本，转调本模块并把命令名作为第一个参数传进来
（本模块按该参数分发）::

    #!/bin/bash
    exec python /path/to/fake_slurm_cli.py sbatch "$@"

**作业是真的会执行的**——``sbatch`` 真的把脚本丢给 ``bash`` 跑，
``squeue`` / ``sacct`` 从状态目录里读执行结果，按 Slurm 的输出格式吐出来。
这样 Executor 的脚本渲染、产物采集、记账回执都是真跑一遍。

状态目录由 ``FAKE_SLURM_STATE`` 指定，默认为 ``/tmp/mtcasp-fake-slurm``。
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

#: 状态目录——作业记录、计数器与每个作业的日志
STATE_ENV = "FAKE_SLURM_STATE"
DEFAULT_STATE_DIR = Path("/tmp/mtcasp-fake-slurm")

#: 首个作业号。Slurm 的作业号通常从 1 开始，但与平台无关，用个大点儿的基数更真实。
FIRST_JOB_ID = 1000

#: 可用的命令名
COMMANDS = ("sbatch", "squeue", "sacct", "scancel", "sinfo", "module")


def state_dir() -> Path:
    """状态目录。"""
    return Path(os.environ.get(STATE_ENV, str(DEFAULT_STATE_DIR)))


def jobs_dir() -> Path:
    """每个作业一个子目录。"""
    return state_dir() / "jobs"


def job_file(job_id: str) -> Path:
    """作业状态文件。"""
    return jobs_dir() / f"{job_id}.json"


#: 本进程启动的子进程。**用完要回收**——否则留下僵尸进程。
#: 子进程的输出直接重定向到日志文件，走的是字节流，所以是 ``Popen[bytes]``。
_CHILDREN: list[subprocess.Popen[bytes]] = []


def _reap_children() -> None:
    """回收已结束的子进程。

    **僵尸进程会让 ``os.kill(pid, 0)`` 仍然成功**——
    靠进程是否还活着判断作业状态会永远判成"还在跑"。
    """
    for proc in list(_CHILDREN):
        if proc.poll() is not None:
            _CHILDREN.remove(proc)


def _next_job_id() -> int:
    """取下一个作业号。"""
    jobs_dir().mkdir(parents=True, exist_ok=True)
    counter = state_dir() / "counter"
    current = int(counter.read_text()) if counter.exists() else FIRST_JOB_ID
    current += 1
    counter.write_text(str(current))
    return current


def _read_job(job_id: str) -> dict[str, Any]:
    """读作业状态；顺带把进程状态同步进去。"""
    path = job_file(job_id)
    if not path.exists():
        return {}
    record: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    if record.get("state") != "RUNNING":
        return record

    # **退出码文件是判定的依据**——不能靠进程是否还活着：
    # 作业进程退出后会变成僵尸，``os.kill(pid, 0)`` 对僵尸仍然成功，
    # 靠它判断会把已经跑完的作业永远当成"还在跑"。
    code_file = jobs_dir() / job_id / "exit_code"
    if code_file.exists():
        exit_code = int(code_file.read_text(encoding="utf-8").strip() or 0)
        record["state"] = "COMPLETED" if exit_code == 0 else "FAILED"
        record["exit_code"] = exit_code
        record["finished_at"] = time.time()
        path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
    return record


def _write_job(record: dict[str, Any]) -> None:
    """写作业状态。"""
    job_file(str(record["job_id"])).write_text(
        json.dumps(record, ensure_ascii=False), encoding="utf-8"
    )


def _parse_script_header(script_path: str) -> tuple[str, str]:
    """从批处理脚本的头里取 ``--output`` / ``--error`` 路径。

    **真实 Slurm 会把作业的标准输出写进 ``#SBATCH --output`` 指的地方**，
    假 Slurm 也得照做——否则日志目录是空的，
    产物分类（结果文件 vs 日志）就验不到。

    ``%j`` 要替换成作业号——Slurm 的占位符，不替换的话
    文件名会带着字面量 ``%j``。
    """
    output = ""
    error = ""
    try:
        text = Path(script_path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return output, error
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped.startswith("#SBATCH"):
            continue
        body = stripped[len("#SBATCH") :].strip()
        for key, target in (("--output", "output"), ("--error", "error")):
            if body.startswith(key + "="):
                value = body[len(key) + 1 :].strip()
                if target == "output":
                    output = value
                else:
                    error = value
    return output, error


def _parse_cpus_per_task(script_path: str) -> int:
    """从批处理脚本的头里取 ``--cpus-per-task``。

    **真实 Slurm 靠它算作业占了几个核**——``squeue`` 的 ``%C``
    报的已分配核数就是从这儿来的。假 Slurm 也得读，
    否则队列容量永远按 1 核算，排队压力算不准。
    """
    try:
        text = Path(script_path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return 1
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped.startswith("#SBATCH"):
            continue
        body = stripped[len("#SBATCH") :].strip()
        if body.startswith("--cpus-per-task="):
            try:
                value = int(body.split("=", 1)[1].strip())
            except ValueError:
                continue
            if value > 0:
                return value
    return 1


def cmd_sbatch(argv: list[str]) -> int:
    """提交作业：真的把脚本跑起来。

    **在提交目录里执行**——真实 Slurm 也是这样，
    求解器把产物写进同级的 ``output/``，Executor 从那里收集。
    """
    script_path = ""
    name = ""
    partition = "cpu"
    index = 0
    while index < len(argv):
        arg = argv[index]
        if arg == "--job-name" and index + 1 < len(argv):
            name = argv[index + 1]
            index += 2
            continue
        if arg.startswith("--job-name="):
            name = arg.split("=", 1)[1]
        elif arg == "--partition" and index + 1 < len(argv):
            partition = argv[index + 1]
            index += 2
            continue
        elif arg.startswith("--partition="):
            partition = arg.split("=", 1)[1]
        elif not arg.startswith("-"):
            script_path = arg
        index += 1

    if not script_path:
        print("sbatch: 缺少脚本路径", file=sys.stderr)
        return 1

    job_id = str(_next_job_id())
    job_dir = jobs_dir() / job_id
    job_dir.mkdir(parents=True, exist_ok=True)

    # **在提交目录里跑脚本**——真实 Slurm 也是这样。
    # 提交目录由调用方给出（Executor 传的是本次尝试的目录），
    # 求解器写相对路径的产物才会落到该尝试的 output/ 里。
    work_dir = str(Path.cwd())
    Path(work_dir).mkdir(parents=True, exist_ok=True)

    # 标准输出/错误按脚本头里的 --output/--error 落盘——
    # %j 是作业号占位符，跟真实 Slurm 一样要替换掉。
    out_path, err_path = _parse_script_header(script_path)
    out_path = out_path.replace("%j", job_id) if out_path else str(job_dir / "slurm.out")
    err_path = err_path.replace("%j", job_id) if err_path else str(job_dir / "slurm.err")
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    Path(err_path).parent.mkdir(parents=True, exist_ok=True)

    # 退出码单独落文件——父进程拿不到已退出子进程的 wait 状态
    runner = job_dir / "run.sh"
    runner.write_text(
        f'#!/bin/bash\nbash "{script_path}"\necho $? > "{job_dir / "exit_code"}"\n',
        encoding="utf-8",
    )
    _reap_children()
    with open(out_path, "w", encoding="utf-8") as out, open(err_path, "w", encoding="utf-8") as err:
        proc = subprocess.Popen(  # noqa: S603 - 固定参数，不经 shell
            ["/bin/bash", str(runner)],
            stdout=out,
            stderr=err,
            cwd=work_dir,
            env={**os.environ, "SLURM_JOB_ID": job_id},
        )
    _CHILDREN.append(proc)
    _write_job(
        {
            "job_id": job_id,
            "name": name,
            "partition": partition,
            "pid": proc.pid,
            "script": script_path,
            "work_dir": work_dir,
            "stdout_path": out_path,
            "stderr_path": err_path,
            "cpu_cores": _parse_cpus_per_task(script_path),
            "started_at": time.time(),
            "state": "RUNNING",
        }
    )
    print(job_id)
    return 0


def cmd_squeue(argv: list[str]) -> int:
    """查询排队中的作业。查不到就是空的——Executor 会转去问 ``sacct``。

    **要认 ``-o`` 格式串**——真实 Slurm 按格式串吐字段，
    假 Slurm 也得认，否则调用方按固定位置解析会解析出表头。
    """
    job_id = ""
    fmt = ""
    index = 0
    while index < len(argv):
        arg = argv[index]
        if arg == "-j" and index + 1 < len(argv):
            job_id = argv[index + 1]
            index += 2
            continue
        if arg.startswith("--format="):
            fmt = arg.split("=", 1)[1]
        elif arg in ("--format", "-o") and index + 1 < len(argv):
            fmt = argv[index + 1]
            index += 2
            continue
        index += 1

    if job_id:
        record = _read_job(job_id)
        if not record or record.get("state") != "RUNNING":
            return 0
        elapsed = int(time.time() - record.get("started_at", time.time()))
        partition = record.get("partition", "cpu")
        print(f"{job_id}|{record.get('state', 'RUNNING')}|{elapsed}|{partition}|fakehost")
        return 0

    # 没有指定作业号：**按作业逐行吐**——真实 ``squeue`` 每个作业一行，
    # 队列空时一行都没有。假 Slurm 若吐一行汇总，
    # 调用方按行数算队列长度就会永远算成 1。
    if fmt == "%T|%C":
        for path in sorted(jobs_dir().glob("*.json")):
            record = _read_job(path.stem)
            state = record.get("state")
            if state not in ("RUNNING", "PENDING", "CONFIGURING"):
                continue
            # ``%C`` 是「已分配核数/空闲核数」
            allocated = _allocated_cores(record)
            print(f"{state}|{allocated}/{max(FAKE_NODE_CORES - allocated, 0)}")
    return 0


#: 假集群的节点核数。``%C`` 的分母。
FAKE_NODE_CORES = 64


def _allocated_cores(record: dict[str, Any]) -> int:
    """作业占用的核数。

    **读不到就按 1 核算**——宁可报小也不报大：
    报大了会低估队列压力，把作业派到满载的集群。
    """
    cores = record.get("cpu_cores")
    if isinstance(cores, int) and cores > 0:
        return cores
    return 1


def cmd_sinfo(argv: list[str]) -> int:
    """分区信息。

    **要认 ``-o`` 格式串**——Executor 用 ``%P|%c|%D|%t`` 取
    分区名、已分配核数、节点数与状态。位置对不上就全解析错了。
    """
    fmt = ""
    index = 0
    while index < len(argv):
        arg = argv[index]
        if arg.startswith("--format="):
            fmt = arg.split("=", 1)[1]
        elif arg in ("--format", "-o") and index + 1 < len(argv):
            fmt = argv[index + 1]
            index += 2
            continue
        index += 1

    if fmt == "%P|%c|%D|%t":
        # 分区名 | 已分配核数 | 节点数 | 状态
        print("cpu|0|1|mix")
        return 0
    print("PartitionName|State|NodeList|AllocCPUS")
    print("cpu|allocated|fakehost|64")
    return 0


def cmd_sacct(argv: list[str]) -> int:
    """查询已完成作业的记账与状态。"""
    job_id = ""
    name_filter = ""
    fmt = ""
    index = 0
    while index < len(argv):
        arg = argv[index]
        if arg == "-j" and index + 1 < len(argv):
            job_id = argv[index + 1]
            index += 2
            continue
        if arg == "--name" and index + 1 < len(argv):
            name_filter = argv[index + 1]
            index += 2
            continue
        if arg.startswith("--format="):
            fmt = arg.split("=", 1)[1]
        index += 1

    records: list[dict[str, Any]] = []
    if job_id:
        if job_file(job_id).exists():
            records.append(_read_job(job_id))
    elif name_filter:
        for path in sorted(jobs_dir().glob("*.json")):
            record = _read_job(path.stem)
            if record.get("name") == name_filter:
                records.append(record)

    for record in records:
        if not record:
            continue
        state = record.get("state", "COMPLETED")
        exit_code = record.get("exit_code", 0)
        started = record.get("started_at", time.time())
        elapsed = max(1, int(record.get("finished_at", time.time()) - started))
        if "JobIDRaw,JobIDName,State" in fmt:
            print(f"{record['job_id']}|{record.get('name', '')}|{state}")
        elif "JobID,State,Elapsed,AllocCPUS,MaxRSS,AllocTRES" in fmt:
            print(f"{record['job_id']}|{state}|{elapsed}|1|1024|cpu=1")
        else:
            print(f"{record['job_id']}|{state}|{exit_code}:0")
    return 0


def cmd_scancel(argv: list[str]) -> int:
    """取消作业。"""
    for job_id in argv:
        if job_id.startswith("-"):
            continue
        record = _read_job(job_id)
        pid = record.get("pid")
        if pid:
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, 15)
        if record:
            _write_job({**record, "state": "CANCELLED", "exit_code": 0})
    return 0


def cmd_module(argv: list[str]) -> int:
    """列出已加载的 module。

    **集群上"装了什么软件"就是这里报上来的**——调度器据此判断
    某个软件版本能不能派到这个集群。空的会导致所有任务被判
    ``SOFTWARE_UNAVAILABLE``。

    命令名在 ``SlurmAdapter`` 里是硬编码的、不可配，
    所以这个假命令必须放在 ``PATH`` 里。
    """
    if "--available" not in argv:
        return 0
    for name in os.environ.get("FAKE_SLURM_SOFTWARE", "demo/1.0.0").split(","):
        name = name.strip()
        if name:
            print(f"{name}    1.0.0    /opt/{name}")
    return 0


HANDLERS = {
    "sbatch": cmd_sbatch,
    "squeue": cmd_squeue,
    "sacct": cmd_sacct,
    "scancel": cmd_scancel,
    "sinfo": cmd_sinfo,
    "module": cmd_module,
}


def main(argv: list[str] | None = None) -> int:
    """入口。按命令名分发到对应命令。

    命令名可以是第一个参数（包装脚本传进来的），
    也可以从 ``argv[0]`` 的文件名推断（直接以命令名调用时）。
    """
    args = list(sys.argv[1:] if argv is None else argv)
    command = Path(sys.argv[0]).name if not argv else ""
    if command not in HANDLERS:
        command = args.pop(0) if args else ""
    handler = HANDLERS.get(command)
    if handler is None:
        print(f"未知命令: {command}", file=sys.stderr)
        return 1
    return handler(args)


if __name__ == "__main__":
    sys.exit(main())
