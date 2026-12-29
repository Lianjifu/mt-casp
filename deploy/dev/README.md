# 本地全链路环境

**一条命令把整条链路跑起来**——平台四个进程 + 前端 + 一个用假 Slurm 驱动的
Executor，任务能从提交一路走到 `SUCCEEDED`，不用真集群。

```bash
./deploy/dev/local-stack.sh up
```

起来之后：

| 地址 | 说明 |
| --- | --- |
| http://localhost:5180 | 前端 |
| http://localhost:8020 | 后端 |
| `admin@example.com` / `ChangeMe123!` | 演示账号（平台管理员） |

演示账号会**直接列在登录页上**（`VITE_DEMO_ACCOUNTS=true`，由 `local-stack.sh` 注入），
点一下就登录。三种身份各一个：

| 账号 | 身份 | 登录后落在 |
| --- | --- | --- |
| `admin@example.com` | 平台管理员 | `/admin/tenants` |
| `tenant-admin@example.com` | 租户管理员（租户 `demo`） | `/` |
| `tenant-operator@example.com` | 租户操作员（租户 `demo`） | `/` |

密码都是 `ChangeMe123!`。**生产构建不设 `VITE_DEMO_ACCOUNTS`，演示口令不进产物。**

停止：`./deploy/dev/local-stack.sh down`，看状态：`./deploy/dev/local-stack.sh status`。

## 为什么需要它

**没有集群，任务就只会停在 `QUEUED`**——调度器挑不到候选集群，
调度日志里写的是 `dispatch_no_candidate`，但看不出到底缺什么。
本地要有集群才有完整的反馈闭环。

## 组成

| 文件 | 作用 |
| --- | --- |
| `local-stack.sh` | 起停全栈：四个后端进程 + 前端 + Executor |
| `demo-solver.sh` | 演示求解器——产出 demo 解析器认的 `key = value` 文本 |
| `../backend/src/mtcasp/cluster_executor/testing/fake_slurm_cli.py` | 假 Slurm 命令 |
| `../backend/src/mtcasp/tools/register_cluster.py` | 注册集群、资源池并签发 Executor 令牌 |

### 假 Slurm

`fake_slurm_cli.py` **替换 `sbatch` / `squeue` / `sacct` / `scancel` / `sinfo` / `module`**
这几个二进制，让**真实的 Executor 代码原封不动地跑一遍**——
脚本渲染、产物采集、记账回执都是真的。

**作业是真的会执行的**：`sbatch` 把脚本交给 `bash` 跑，
`squeue` / `sacct` 从状态目录里读执行结果，按 Slurm 的输出格式吐出来。

它还照做真实 Slurm 的两件事：

- **在提交目录里跑脚本**——求解器写相对路径的产物，才会落到该次尝试的 `output/` 里
- **标准输出写进 `#SBATCH --output` 指的地方**——`%j` 替换成作业号，
  日志目录里才有文件，产物分类（结果文件 vs 日志）才验得到

它与 `fake_slurm.py` 的分工：

- `fake_slurm.py`——进程内的 `SchedulerAdapter` 替身，给**单元测试**用
- `fake_slurm_cli.py`——替换二进制，给**本地全链路**用

### 集群注册

`register_cluster.py` 走管理接口把三样东西备齐：

1. 集群（`POST /admin/clusters`）
2. 资源池（`POST /admin/clusters/{id}/pools`）
3. Executor 令牌（`POST /admin/clusters/{id}/executor-token`）

**幂等**——集群与资源池已存在就复用。令牌每次重新签发
（平台只存哈希，重新签发会让旧令牌立刻失效）。

它还会把 Executor 需要的环境变量写成文件：

```bash
python -m mtcasp.tools.register_cluster \
    --platform-url http://localhost:8020 \
    --email admin@example.com --password 'ChangeMe123!' \
    --fake-slurm-bin /tmp/mtcasp-dev/fake-slurm/bin \
    --env-out /tmp/mtcasp-dev/executor.env
```

## 前置条件

```bash
# 1) 数据库（Docker 起一个 Postgres 就够）
cd deploy/compose && docker compose up -d postgres && cd -

# 2) 后端依赖
cd backend && python3.12 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

# 3) 前端依赖
cd frontend && pnpm install
```

数据库端口默认 5433（避开本机常用的 5432），可用 `DB_PORT` 覆盖。

## 演示数据

`up` 会跑一遍 seed。它造出的模板能真正跑完任务，缺一不可：

| 字段 | 少了会怎样 |
| --- | --- |
| `spec.entry_arguments` | Executor 渲染不出 sbatch 脚本，`SUBMIT` 直接失败 |
| `parser_key` | 跑完也判不出科学有效性，记成「软件版本未配置解析器」 |
| `output_spec.rules` | 五层成功判定的第三层过不去，结果是 `UNKNOWN` |

**模板发布后不可原地改**——历史任务引用的模板必须保持原样。
所以求解器路径变了，seed 会**发布一个新版本**，而不是偷偷改旧的。

求解器路径由 `--solver-path` 指定，默认 `/tmp/mtcasp-dev/solver/demo-solver.sh`，
`local-stack.sh` 会把 `demo-solver.sh` 拷到那里。

### 演示文件树

seed 还会给「第一性原理」项目造一棵文件树，**内容是真的科学计算输入输出**——
INCAR、KPOINTS、POSCAR、提交脚本、收敛表、能带与态密度数据。
演示环境里放几个"截图.png""说明文档.md"之类的，
文件管理页一眼就看出是凑数的。

```
01_公共流程与势函数/   README.md  INCAR.common  run_vasp.sbatch  POTCAR.spec
02_Fe_bcc_晶格收敛/    INCAR  KPOINTS  POSCAR  submit.sbatch  convergence.csv  OUTCAR.summary
03_Si_声子与热输运/    INCAR  KPOINTS  POSCAR  phonopy.conf  band.dat
04_NaCl_岩盐_能带/     INCAR  KPOINTS  POSCAR  dos.dat
```

目录名前的序号就是跑的顺序——先收敛，再声子，最后校准。
内容定义在 `backend/src/mtcasp/tools/demo_files.py`。

### 其余页面的数据

`up` 还会跑 `mtcasp.tools.seed_demo_data`——把租户、项目、课题组、邀请、
知识库、交互式会话、集群与资源池、配额、价目表、存储快照都补上。
**幂等**，重复跑不会造出第二份；单独补一次：

```bash
cd backend
python -m mtcasp.tools.seed_demo_data --password 'ChangeMe123!'
```

各学科的项目各有一棵**自己那套**文件树——分子动力学放力场与系综，
燃烧放网格与边界条件，声子放 q 点与收敛表。
内容定义在 `backend/src/mtcasp/tools/demo_content.py`。

交互式会话分两种：

- **运行中的那个是真起了一个容器**——Web 终端与 SSH 接入信息都能用；
- **已过期与分配失败的两个是历史记录**——用假节点供应方造的，
  不用为它们留活着的容器。

真会话走接口路径（`mtcasp.tools.submit_demo_job --session`），
因为它要真分配节点。它申请两核两 G——**本机 Docker 默认只分到两个 CPU**，
要多了容器起不来，会话直接变成"分配失败"。

## 常见问题

**任务一直 `QUEUED`**

看调度器日志（`/tmp/mtcasp-dev/logs/scheduler.log`）里的 `dispatch_no_candidate`，
`reasons` 里会写明卡在哪一条硬性条件：

| 原因 | 含义 |
| --- | --- |
| `CLUSTER_UNHEALTHY` | Executor 没在发心跳——检查它是否在跑 |
| `SOFTWARE_UNAVAILABLE` | 集群快照里没有模板要的软件——检查集群上报的模块清单（演示环境由 `FAKE_SLURM_SOFTWARE` 决定） |
| `POOL_CAPACITY_EXCEEDED` | 资源池容量不够——`register_cluster.py` 的 `--total-cpu` 等 |
| `RESOURCE_OUT_OF_BOUNDS` | 申请的资源超出模板或软件版本允许的范围 |

**Executor 报「命令不存在: module」**

`PATH` 里没有假 Slurm 的 bin 目录。`local-stack.sh` 会处理好，
手动起 Executor 时要自己带上：

```bash
export PATH="/tmp/mtcasp-dev/fake-slurm/bin:$PATH"
```

**任务报「软件版本未配置解析器」**

数据库里的 `application_versions.parser_key` 是空的——
多半是早于解析器支持的旧种子数据，重跑 seed 即可。

## 不受影响的东西

**容器内部端口没变**——Dockerfile 的 `EXPOSE`、compose 服务名、
Prometheus 抓取地址仍是 8000，那是容器网络里的端口。
宿主机暴露的端口由 `API_HOST_PORT` 控制（默认 8020）。
