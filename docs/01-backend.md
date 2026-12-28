# 后端设计方案

面向多租户算力与作业调度运营平台。模块化单体 + 独立 Scheduler / Worker / Reconciler + 独立 Cluster Executor。

> **术语**：本文中 "Executor" 均指部署在集群侧的 **Cluster Executor（集群执行代理）**，与外部 "AI 编排客户端" 是完全不同的东西，命名约定见 [README 术语表](../README.md#零术语表避免歧义代码与文档统一使用)。
> **已确认决策**：本文遵循 README 第 1.1 节的三项 ADR —— ADR-1（Executor 出站长轮询 + 数据库命令队列）、ADR-2（配额预占与检查同事务 + `FOR UPDATE`）、ADR-3（成功判定五层模型）。相关章节：第 5.1 / 5.2 / 6.4 / 8 节。

---

## 1. 工程结构

单仓库（monorepo），后端与前端、Executor 同仓：

```
mt-casp/
├── backend/
│   ├── pyproject.toml            # 单一依赖清单 + uv/poetry 锁定
│   ├── alembic.ini
│   ├── migrations/               # Alembic 版本化迁移
│   ├── src/
│   │   └── mtcasp/
│   │       ├── domain/           # 纯领域：实体、枚举、状态机、值对象、策略接口
│   │       │   ├── job/          #   job.py, attempt.py, state_machine.py, events.py
│   │       │   ├── resource/     #   cluster.py, pool.py, quota.py, request.py
│   │       │   ├── tenant/       #   tenant.py, membership.py, rbac.py
│   │       │   ├── application/  #   software.py, template.py, parser.py
│   │       │   ├── batch/        #   batch.py, workflow.py
│   │       │   └── artifact/     #   artifact.py, usage.py
│   │       ├── parsers/          # 版本化解析器（纯逻辑，不碰数据库）
│   │       │   ├── base.py       #   Parser 协议、ParserRegistry、输入输出模型
│   │       │   ├── validity.py   #   RuleEngine：规则 JSON → 判定结果
│   │       │   ├── vasp/v1.py, demo/v1.py
│   │       │   └── registry.py   #   内置解析器装配
│   │       ├── application/      # 用例层（用例 = 一个事务边界）
│   │       │   ├── job_service.py, dispatch_service.py, batch_service.py
│   │       │   ├── quota_service.py, artifact_service.py, usage_service.py
│   │       │   ├── collection_service.py, completion_service.py
│   │       │   ├── cost_service.py, storage_usage.py
│   │       │   ├── template_service.py, tenant_service.py
│   │       ├── infrastructure/
│   │       │   ├── db/           # engine, session, base, repositories
│   │       │   ├── messaging/    # outbox publisher, rabbitmq consumer, bus.py
│   │       │   ├── object_storage/ # s3 client, multipart, checksum
│   │       │   ├── slurm/        # sbatch/squeue/sacct/scancel 封装 + 解析
│   │       │   └── observability/ # logging, tracing, metrics
│   │       ├── interfaces/
│   │       │   ├── api/          # routers, schemas(pydantic), deps, errors, pagination
│   │       │   └── executor_api/   # 供 Cluster Executor 调用的接口
│   │       ├── entrypoints/     # api.py / scheduler.py / worker.py / reconciler.py
│   │       ├── cluster_executor/  # Executor 客户端（跑在集群侧，见 §6.5）
│   │       │   ├── core/         # config, loop, command_executor, workspace, collector
│   │       │   ├── adapters/     # base.py, slurm_adapter.py, sbatch_script.py
│   │       │   ├── store/        # local_store.py（SQLite 提交记录）
│   │       │   └── testing/      # fake_slurm.py（假集群替身）
│   │       └── settings.py      # pydantic-settings
│   └── tests/
│       ├── unit/  integration/  contract/  e2e/
├── frontend/                     # 见 docs/02-frontend.md
├── deploy/
│   ├── docker/                   # Dockerfile × 4（api/scheduler/worker/reconciler）+ executor
│   ├── compose/                  # 本地开发：pg + rabbit + minio
│   ├── k8s/                      # manifests, hpa, pdb, ingress
│   └── slurm/                    # executor 部署脚本、systemd 单元、健康检查
└── docs/
```

**Executor 与控制面同仓同包**（`src/mtcasp/cluster_executor/`）：
它跑在集群登录节点上，但共享同一份依赖清单与工具链，
省掉一个独立的发布流程；配置前缀独立（`MTCASP_EXECUTOR_`），
部署时互不影响。

**分层规则（强制）**

- `domain/` 不 import 任何框架，只含纯逻辑与 Protocol 接口；单元测试零 mock。
- `application/` 编排领域对象与仓储，一个公开方法 = 一个事务边界。
- `infrastructure/` 实现 domain 定义的 Protocol（如 `ObjectStorage`、`SchedulerBackend`、`EventBus`）。
- `interfaces/` 只做协议转换（HTTP ↔ 用例），不写业务分支。

**技术栈**

| 项 | 选型 | 版本 |
| --- | --- | --- |
| 语言 | Python | 3.12 |
| Web | FastAPI + Uvicorn | 0.115 / 0.32 |
| ORM | SQLAlchemy 2.0 (Mapped[]) + psycopg3 | 2.0.36 / 3.2 |
| 迁移 | Alembic | 1.14 |
| 校验 | Pydantic v2 | 2.9 |
| 消息 | aio-pika（RabbitMQ） | 9.4 |
| 对象存储 | boto3 | 1.35 |
| 测试 | pytest + pytest-asyncio + testcontainers | 8.3 |
| 观测 | OpenTelemetry SDK + prometheus-client | — |
| Cluster Executor | httpx + pydantic | — |

---

## 2. 数据库设计（PostgreSQL 16）

所有表带 `created_at` / `updated_at`；多租户表首列 `tenant_id`，并在仓储层强制 `WHERE tenant_id = :ctx.tenant_id`（不允许无租户上下文的查询，代码评审红线）。

### 2.1 租户与权限

```sql
CREATE TABLE tenants (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  slug          text NOT NULL UNIQUE,
  name          text NOT NULL,
  status        text NOT NULL DEFAULT 'ACTIVE',   -- ACTIVE/SUSPENDED
  settings      jsonb NOT NULL DEFAULT '{}',
  created_at    timestamptz NOT NULL DEFAULT now()
  updated_at    timestamptz NOT NULL DEFAULT now(),
);

CREATE TABLE users (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  email         citext NOT NULL UNIQUE,
  display_name  text NOT NULL,
  password_hash text,                 -- 走外部 IdP 时为 NULL
  mfa_enabled   boolean NOT NULL DEFAULT false,
  is_platform_admin boolean NOT NULL DEFAULT false,
  status        text NOT NULL DEFAULT 'ACTIVE',
  created_at    timestamptz NOT NULL DEFAULT now()
  updated_at    timestamptz NOT NULL DEFAULT now(),
);

-- 用户在租户内的身份
CREATE TABLE memberships (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES tenants(id),
  user_id       uuid NOT NULL REFERENCES users(id),
  role          text NOT NULL,        -- TENANT_ADMIN | RESEARCHER | AUDITOR
  status        text NOT NULL DEFAULT 'ACTIVE',
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, user_id)
);

-- 平台管理员对科研数据的独立授权（越权访问需单独授权 + 审计）
-- 刷新令牌落库：访问令牌无状态，刷新令牌必须落库才能吊销与防重放
-- 成员邀请（按邮箱邀请——被邀请的人可能还没有账号）
CREATE TABLE invitations (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id    uuid NOT NULL REFERENCES tenants(id),
  email        citext NOT NULL,
  scope_type   text NOT NULL,        -- TENANT | GROUP
  scope_id     uuid,                 -- 课题组 ID；租户级邀请为空
  tenant_role  text NOT NULL DEFAULT 'RESEARCHER',  -- 接受后在租户内的角色
  role         text NOT NULL DEFAULT '',            -- 接受后在组内的角色
  invited_by   uuid NOT NULL REFERENCES users(id),
  status       text NOT NULL DEFAULT 'PENDING',     -- PENDING | ACCEPTED | REVOKED
  message      text,
  expires_at   timestamptz,
  accepted_at  timestamptz,
  accepted_by  uuid REFERENCES users(id),
  created_at   timestamptz NOT NULL DEFAULT now(),
  updated_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON invitations (tenant_id, created_at DESC);
CREATE INDEX ON invitations (email);

CREATE TABLE refresh_tokens (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id       uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  jti           text NOT NULL,
  expires_at    timestamptz NOT NULL,
  revoked_at    timestamptz,
  replaced_by   text,
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (jti)
);

CREATE TABLE admin_data_grants (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  admin_user_id uuid NOT NULL REFERENCES users(id),
  tenant_id     uuid NOT NULL REFERENCES tenants(id),
  scope         text NOT NULL DEFAULT 'READ',  -- READ | WRITE
  granted_by    uuid NOT NULL REFERENCES users(id),
  expires_at    timestamptz,
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (admin_user_id, tenant_id, scope)
);

CREATE TABLE projects (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES tenants(id),
  slug          text NOT NULL,
  name          text NOT NULL,
  description   text,
  owner_user_id uuid NOT NULL REFERENCES users(id),
  status        text NOT NULL DEFAULT 'ACTIVE',
  version       integer NOT NULL DEFAULT 1,     -- 乐观锁
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, slug)
);

CREATE TABLE project_members (
  project_id    uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  user_id       uuid NOT NULL REFERENCES users(id),
  role          text NOT NULL,        -- PROJECT_ADMIN | RESEARCHER | VIEWER
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (project_id, user_id)
);
```

**课题组层级**：租户 → 课题组 → 项目 三层。

- **课题组（`groups`）是组织与授权维度，不是数据隔离边界**。数据的物理与逻辑边界仍然是项目（`project_id`），
  所有任务、文件、计量都挂在项目下，跨课题组的数据可见性通过显式授权实现，而不是通过改变归属。
- 项目归属一个课题组（`projects.group_id`，可空表示租户直管项目）。
- 课题组组长对本组全部项目拥有 `PROJECT_ADMIN` 等效权限；组内成员默认对本组项目只读。
- 一个项目可被多个课题组共享访问（`project_group_access`），用于跨组合作；
  共享只授到项目粒度，不打通文件直传权限——文件仍需按 `artifacts` 的授权单独放行。

```sql
CREATE TABLE groups (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES tenants(id),
  slug          text NOT NULL,
  name          text NOT NULL,
  leader_user_id uuid REFERENCES users(id),
  status        text NOT NULL DEFAULT 'ACTIVE',
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, slug)
);

CREATE TABLE group_members (
  group_id      uuid NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
  user_id       uuid NOT NULL REFERENCES users(id),
  role          text NOT NULL,        -- LEADER | MEMBER
  created_at    timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (group_id, user_id)
);

-- 跨课题组共享项目（显式授权，默认只读）
CREATE TABLE project_group_access (
  project_id    uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  group_id      uuid NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
  permission    text NOT NULL,        -- VIEW | WRITE
  granted_by    uuid REFERENCES users(id),
  created_at    timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (project_id, group_id)
);

ALTER TABLE projects ADD COLUMN group_id uuid REFERENCES groups(id);
CREATE INDEX ON projects (group_id);
```

**权限求值取四条路径的并集**（`domain/tenant/rbac.py` `AccessRoles`，
求值在 `application/access_service.py` `resolve_access`）：

| 路径 | 来源 | 效果 |
| --- | --- | --- |
| 租户角色 | `memberships.role` | 租户管理员在租户内可见全部项目 |
| 项目角色 | `project_members.role` | 项目成员按角色获得能力 |
| 课题组角色 | `group_members.role` | 组长对本组项目有项目管理等效权限 |
| 跨组共享 | `project_group_access.permission` | 被授权组的成员可读（`WRITE` 可写） |

规则：

- **每次访问重新求值，不缓存**——撤权立即生效（ADR-5）。
- 列表类接口**按可见项目过滤**，看不到任何项目的人拿到空列表而不是 403。
- 详情类接口对无权访问的对象**一律 404**——403 会泄露"这个对象确实存在"。
- 跨租户访问一律 404（不区分"不存在"与"无权访问"）。

角色矩阵（后端 `domain/tenant/rbac.py` 中以常量表固化，前端同表镜像）：

| 角色 | 作用域 | 能力 |
| --- | --- | --- |
| PLATFORM_ADMIN | 全局 | 租户/集群/模板/配额管理；科研数据需 `admin_data_grants` |
| TENANT_ADMIN | 租户 | 课题组与项目管理、成员、配额申请、软件授权、用量 |
| GROUP_LEADER | 课题组 | 本组全部项目的管理、成员、模板可见性 |
| PROJECT_ADMIN | 项目 | 项目内任务/批次/文件管理、模板可见性 |
| RESEARCHER | 项目 | 提交/取消/重试任务、创建批次、下载授权文件 |
| AUDITOR | 租户 | 只读 + 审计日志 |
| VIEWER | 项目 | 只读 |
| SERVICE_CLIENT | 服务 | 机器对机器调用（AI 编排客户端等），凭据独立签发，不继承任何租户管理员权限 |
| EXECUTOR | 服务 | Cluster Executor 接入，仅可访问 `/api/v1/executor/*`，凭据绑定集群并可轮换 |

**权限求值顺序**（任一命中即通过，取并集）：

```
平台管理员（需 data_grant）
  → 租户管理员
    → 课题组组长（本组全部项目）
      → 课题组成员（本组项目只读）
        → 项目成员（按 project_members.role）
          → 跨组共享授权（按 project_group_access.permission）
```

判定实现为纯函数 `resolve_permission(ctx) -> set[Capability]`，输入租户上下文与资源归属，
输出能力集合；**每次访问都重新求值，不缓存跨请求的能力结论**，避免撤权后旧权限残留。

### 2.2 软件与模板

```sql
-- 租户对商业软件的授权：派发前硬过滤用
CREATE TABLE tenant_software_grants (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  application_id uuid NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
  license_note  text,
  expires_at    timestamptz,
  granted_by    uuid NOT NULL REFERENCES users(id),
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, application_id)
);

CREATE TABLE applications (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid REFERENCES tenants(id),  -- NULL = 平台级公共软件
  slug          text NOT NULL,
  name          text NOT NULL,
  category      text NOT NULL,        -- DFT | MD | OPTIMIZATION | POST_PROCESS
  vendor        text,
  license_type  text NOT NULL,        -- INTERNAL | COMMERCIAL | OPEN_SOURCE
  license_note  text,
  is_active     boolean NOT NULL DEFAULT true,
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (COALESCE(tenant_id,'00000000-0000-0000-0000-000000000000'::uuid), slug)
);

CREATE TABLE application_versions (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  application_id uuid NOT NULL REFERENCES applications(id),
  version       text NOT NULL,
  container_image text,               -- 容器化运行时镜像（可选）
  module_name   text,                 -- 环境模块/HPC module
  binary_path   text,
  runtime_env   jsonb NOT NULL DEFAULT '{}',   -- {"OMP_NUM_THREADS":"auto",...}
  input_schema  jsonb NOT NULL,       -- JSON Schema：参数与文件定义
  output_spec   jsonb NOT NULL,       -- 期望产物、类型、是否必需
  parser_key    text,                 -- 指向解析器版本
  resource_bounds jsonb NOT NULL,     -- {"cpu_min":1,"cpu_max":256,"mem_min_mb":4096,...}
  is_active     boolean NOT NULL DEFAULT true,
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (application_id, version)
);

CREATE TABLE template_versions (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid REFERENCES tenants(id),
  application_version_id uuid NOT NULL REFERENCES application_versions(id),
  name          text NOT NULL,
  version       integer NOT NULL,
  spec          jsonb NOT NULL,       -- 参数 schema / 校验 / 默认值
  resource_policy jsonb NOT NULL,     -- 允许的资源范围、超时、节点约束
  is_active     boolean NOT NULL DEFAULT true,
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (application_version_id, name, version)
);
```

模板与软件版本**不可变**：已发布行不可 UPDATE 业务字段，任何修改都新建版本（`version+1`）。任务只引用 `template_version_id` / `application_version_id` 快照。

### 2.3 集群与资源

```sql
CREATE TABLE clusters (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  slug          text NOT NULL UNIQUE,
  name          text NOT NULL,
  status        text NOT NULL DEFAULT 'UNKNOWN', -- HEALTHY|SUSPECT|DOWN|DISABLED
  sched_type    text NOT NULL DEFAULT 'SLURM',
  controller    text NOT NULL,        -- ssh 别名/主机
  workspace_root text NOT NULL,       -- /workspace
  storage_mounts jsonb NOT NULL DEFAULT '[]',
  executor_token_hash text,
  last_heartbeat_at timestamptz,
  version       integer NOT NULL DEFAULT 1,   -- 乐观锁
  created_at    timestamptz NOT NULL DEFAULT now()
  updated_at    timestamptz NOT NULL DEFAULT now(),
);

CREATE TABLE resource_pools (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  cluster_id    uuid NOT NULL REFERENCES clusters(id),
  slug          text NOT NULL,
  name          text NOT NULL,
  partition     text NOT NULL,        -- 映射 Slurm partition
  pool_type     text NOT NULL,        -- CPU | GPU | HIGH_MEM | DEDICATED
  gpu_type      text,
  total_cpu     integer NOT NULL DEFAULT 0,
  total_mem_mb  bigint  NOT NULL DEFAULT 0,
  total_gpu     integer NOT NULL DEFAULT 0,
  weight        integer NOT NULL DEFAULT 100,  -- 评分用权重
  tenant_allowlist uuid[],            -- 空 = 全租户可用
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (cluster_id, slug)
);

CREATE TABLE cluster_snapshots (        -- Executor 上报的资源快照（仅供选址参考）
  cluster_id    uuid NOT NULL REFERENCES clusters(id),
  captured_at   timestamptz NOT NULL DEFAULT now(),
  payload       jsonb NOT NULL,
  PRIMARY KEY (cluster_id, captured_at)
);
```

### 2.4 配额与预占

```sql
CREATE TABLE tenant_quotas (
  tenant_id     uuid NOT NULL REFERENCES tenants(id),
  scope_type    text NOT NULL,          -- TENANT | POOL | PROJECT
  scope_id      uuid,                   -- pool_id / project_id，NULL 表示租户级
  max_concurrent_jobs integer NOT NULL DEFAULT 10,
  max_cpu_cores integer NOT NULL DEFAULT 0,       -- 0 = 不限
  max_gpu_count integer NOT NULL DEFAULT 0,
  max_mem_mb    bigint NOT NULL DEFAULT 0,
  max_storage_mb bigint NOT NULL DEFAULT 0,
  max_core_hours_period numeric NOT NULL DEFAULT 0,
  period_start  date,                   -- 周期配额窗口
  period_end    date,
  updated_at    timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id, scope_type, scope_id)
);

-- 调度令牌桶：份额状态跨 Scheduler 实例共享（单租户不可独占队列）
CREATE TABLE tenant_dispatch_tokens (
  tenant_id     uuid PRIMARY KEY REFERENCES tenants(id),
  tokens        numeric NOT NULL DEFAULT 0,   -- 当前可用令牌
  burst         numeric NOT NULL DEFAULT 10,  -- 桶容量
  refill_rate   numeric NOT NULL DEFAULT 1,   -- 每秒补充速率
  last_refill_at timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now()
);

-- 配额预占：调度派发前原子写入，作业确认终止后释放
CREATE TABLE resource_reservations (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES tenants(id),
  project_id    uuid NOT NULL REFERENCES projects(id),
  pool_id       uuid NOT NULL REFERENCES resource_pools(id),
  job_id        uuid NOT NULL REFERENCES jobs(id),
  attempt_id    uuid,                   -- 派发后回填
  cpu_cores     integer NOT NULL,
  mem_mb        bigint NOT NULL,
  gpu_count     integer NOT NULL DEFAULT 0,
  status        text NOT NULL DEFAULT 'HELD',  -- HELD|ACTIVE|RELEASED
  reserved_at   timestamptz NOT NULL DEFAULT now(),
  released_at   timestamptz
);
CREATE INDEX ON resource_reservations (tenant_id, status);
CREATE INDEX ON resource_reservations (job_id);
CREATE UNIQUE INDEX ON resource_reservations (attempt_id) WHERE attempt_id IS NOT NULL;
```

**预占不释放的条件**：作业已被 Slurm 接收且未确认终止；回执不确定时保持 HELD，交给 Reconciler 判定。

**周期配额窗口**：`period_start` / `period_end` 圈定一个窗口（左闭右开），
窗口内的已用核时从 `usage_records` 聚合而来（见 §9.1）。
**窗口切换后已用量自动归零重算**——不需要额外的"清零"动作，
聚合的窗口本身就是口径。周期核时用满后不再放新任务进来，
但已发生的用量不改历史（见 §9.3 的冲正流程）。

### 2.5 任务

```sql
CREATE TABLE jobs (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES tenants(id),
  project_id    uuid NOT NULL REFERENCES projects(id),
  batch_id      uuid REFERENCES batches(id),
  template_version_id uuid NOT NULL REFERENCES template_versions(id),
  application_version_id uuid NOT NULL REFERENCES application_versions(id),
  status        text NOT NULL,
  priority      integer NOT NULL DEFAULT 100,   -- 数值越大越优先
  parameters    jsonb NOT NULL,
  resource_request jsonb NOT NULL,
  input_manifest jsonb NOT NULL,   -- [{artifact_id, role, sha256, filename}]
  env_snapshot  jsonb NOT NULL,     -- 软件版本/镜像/运行时变量快照
  idempotency_key text NOT NULL,
  request_hash  text NOT NULL,      -- 归一化请求体的 sha256，用于幂等冲突判定
  submitter_id  uuid NOT NULL REFERENCES users(id),
  name          text,
  error_code    text,
  error_message text,
  version       integer NOT NULL DEFAULT 1,     -- 乐观锁
  queued_at     timestamptz,
  started_at    timestamptz,
  finished_at   timestamptz,
  next_eligible_at timestamptz,        -- 再次参与调度的最早时刻（退避重试）
  skip_count    integer NOT NULL DEFAULT 0,  -- 连续被拒次数
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, idempotency_key)
);
CREATE INDEX ON jobs (status, priority DESC, created_at);
CREATE INDEX ON jobs (tenant_id, project_id, created_at DESC);
CREATE INDEX ON jobs (batch_id);

CREATE TABLE job_attempts (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  job_id        uuid NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
  attempt_number integer NOT NULL,
  cluster_id    uuid REFERENCES clusters(id),
  pool_id       uuid REFERENCES resource_pools(id),
  external_job_id text,              -- Slurm JobID
  status        text NOT NULL,        -- PREPARING|SUBMITTED|RUNNING|COLLECTING|SUCCEEDED|FAILED|CANCELLED
  exit_code     integer,
  failure_category text,             -- INPUT_ERROR|RUNTIME_ERROR|OOM|NOT_CONVERGED|NODE_FAILURE|TIMEOUT|CANCELLED
  failure_detail jsonb,
  submitted_at  timestamptz,
  started_at    timestamptz,
  finished_at   timestamptz,
  workspace_path text,               -- /workspace/{t}/{p}/{job}/{attempt}
  submit_receipt jsonb,              -- Executor 侧持久化回执副本
  collect_retries integer NOT NULL DEFAULT 0,  -- 采集命令重发次数
  sync_requested_at timestamptz,     -- 最近一次请求 Executor 同步该尝试的时刻
  last_report_at timestamptz,        -- 已经消化的状态上报时刻
  version       integer NOT NULL DEFAULT 1,
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (job_id, attempt_number)
);
CREATE INDEX ON job_attempts (status);
CREATE INDEX ON job_attempts (external_job_id);

-- Executor 上报的作业状态：平台不主动连集群（ADR-1），
-- 由 Executor 拉调度器状态推上来，平台存下来交给协调器比对（REC-04、REC-05）
CREATE TABLE attempt_status_reports (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  attempt_id    uuid NOT NULL REFERENCES job_attempts(id) ON DELETE CASCADE,
  state         text NOT NULL,        -- PENDING|RUNNING|COMPLETED|FAILED|CANCELLED|TIMEOUT|UNKNOWN|MISSING
  exit_code     integer,
  external_job_id text,
  detail        jsonb NOT NULL DEFAULT '{}',
  reported_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON attempt_status_reports (attempt_id, reported_at DESC);

-- 消费去重表：消息总线是至少一次投递，同一事件重复投递只生效一次（REC-02）
CREATE TABLE consumed_events (
  event_id      text PRIMARY KEY,
  topic         text NOT NULL,
  consumed_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE job_events (
  id            bigserial PRIMARY KEY,
  job_id        uuid NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
  attempt_id    uuid REFERENCES job_attempts(id),
  seq           integer NOT NULL,     -- 同一 job 内递增
  from_status   text,
  to_status     text NOT NULL,
  actor_type    text NOT NULL,        -- USER|SYSTEM|EXECUTOR|SCHEDULER
  actor_id      uuid,
  message       text,
  payload       jsonb NOT NULL DEFAULT '{}',
  created_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (job_id, seq)
);
CREATE INDEX ON job_events (job_id, seq);
```

`job_events` 是**只追加**的事件流，前端"状态时间线"直接渲染它，不自行推导状态。

### 2.6 批次与工作流

```sql
CREATE TABLE batches (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES tenants(id),
  project_id    uuid NOT NULL REFERENCES projects(id),
  template_version_id uuid NOT NULL REFERENCES template_versions(id),
  name          text NOT NULL,
  status        text NOT NULL DEFAULT 'CREATING', -- CREATING|RUNNING|DONE|CANCELLED|FAILED
  param_set    jsonb NOT NULL,        -- [{index, parameters, resource_request}]
  inputs       jsonb NOT NULL DEFAULT '[]',  -- 所有分片共用的输入文件
  total_count  integer NOT NULL,
  success_count integer NOT NULL DEFAULT 0,
  failed_count integer NOT NULL DEFAULT 0,
  max_concurrency integer NOT NULL,
  priority      integer NOT NULL DEFAULT 100,
  created_by    uuid NOT NULL REFERENCES users(id),
  created_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE batch_jobs (
  batch_id      uuid NOT NULL REFERENCES batches(id) ON DELETE CASCADE,
  parameter_index integer NOT NULL,
  job_id        uuid NOT NULL REFERENCES jobs(id),
  status        text NOT NULL,
  created_at    timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (batch_id, parameter_index)   -- 防重复生成
);

CREATE TABLE workflow_runs (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES tenants(id),
  project_id    uuid NOT NULL REFERENCES projects(id),
  definition    jsonb NOT NULL,       -- 有序步骤 + 依赖
  definition_version integer NOT NULL DEFAULT 1,
  status        text NOT NULL,
  name          text,
  created_by    uuid REFERENCES users(id),
  created_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE workflow_steps (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  run_id        uuid NOT NULL REFERENCES workflow_runs(id) ON DELETE CASCADE,
  step_index    integer NOT NULL,
  template_version_id uuid NOT NULL REFERENCES template_versions(id),
  depends_on    integer[],            -- 前置 step_index 数组（MVP 为链式）
  job_id        uuid REFERENCES jobs(id),
  status        text NOT NULL,
  error_message text,
  created_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (run_id, step_index)
);
```

### 2.7 文件、结果与计量

```sql
CREATE TABLE artifacts (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES tenants(id),
  project_id    uuid NOT NULL REFERENCES projects(id),
  job_id        uuid REFERENCES jobs(id),
  attempt_id    uuid REFERENCES job_attempts(id),
  kind          text NOT NULL,        -- INPUT|OUTPUT|LOG|CHECKPOINT|RESULT_SUMMARY
  filename      text NOT NULL,
  object_key    text NOT NULL,        -- s3://bucket/tenant/project/...
  content_type  text,
  size_bytes    bigint NOT NULL,
  checksum_sha256 text NOT NULL,
  metadata      jsonb NOT NULL DEFAULT '{}',   -- 结构化科研元数据（见下）
  retention_class text NOT NULL DEFAULT 'STANDARD', -- PERMANENT|STANDARD|EPHEMERAL
  expires_at    timestamptz,
  created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON artifacts (job_id, kind);
CREATE INDEX ON artifacts (tenant_id, project_id, created_at DESC);
-- 幂等：同一尝试的同名同类产物只登记一次（Executor 重复回传不产生重复行）
CREATE UNIQUE INDEX uq_artifacts_attempt_kind_filename ON artifacts (attempt_id, kind, filename)
  WHERE attempt_id IS NOT NULL;
-- 检索索引：JSONB 条件检索 + 文件名模糊匹配
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE INDEX ix_artifacts_metadata_gin ON artifacts USING GIN (metadata jsonb_path_ops);
CREATE INDEX ix_artifacts_filename_trgm ON artifacts USING GIN (filename gin_trgm_ops);
```

**Artifact 结构化元数据与检索**

`artifacts.metadata` 是科研数据检索的基础，字段由模板的 `output_spec.metadata_schema` 定义，
解析器在归档时写入。约定字段（非强制，模板可扩展）：

| 字段 | 含义 | 示例 |
| --- | --- | --- |
| `material_system` | 材料体系 | `"Fe-BCC"` |
| `composition` | 成分/配比 | `{"Fe": 0.9, "C": 0.1}` |
| `structure_type` | 结构类型 | `"bulk" \| "surface" \| "defect"` |
| `calculation_type` | 计算类型 | `"scf" \| "relax" \| "md"` |
| `parameters` | 关键计算参数 | `{"encut": 520, "kpoint": "8 8 8"}` |
| `tags` | 人工标注标签 | `["候选", "2026-Q4"]` |
| `dataset_id` | 数据集标识 | 同批次同参数的结果可归组 |

检索能力分三级，逐级启用：

| 级别 | 实现 | 适用规模 | 成本 |
| --- | --- | --- | --- |
| L1 元数据过滤 | `metadata @> '{"material_system":"Fe-BCC"}'` + GIN 索引 | 10 万级 | 低，PostgreSQL 内完成 |
| L2 文件名模糊 | `filename ILIKE '%Fe%'` + trigram 索引 | 10 万级 | 低 |
| L3 正文全文检索 | `content_text tsvector` 生成列 + GIN | 100 万级 | 中，需抽取正文（结构文件、报告） |

MVP 做 L1 + L2，L3 预留 `artifacts.content_text` 字段但默认不写入。
检索一律在 SQL 层过滤并强制 `tenant_id`/`project_id` 条件，**不做跨租户的全库检索**；
排序支持按 `created_at`、`size_bytes`、相关度（文件名匹配度）。

**对象存储相关约定**：

- 内容寻址：`checksum_sha256` 相同的对象在写入时去重（同租户内复用对象键），节省存储并加快归档。
- 大文件走预签名直传，平台不中转字节；分片上传由 SDK 负责，断点续传用 multipart 的 uploadId 恢复。
- 生命周期：`retention_class` 驱动清理（`EPHEMERAL` 可配天数、`STANDARD` 随项目保留策略、`PERMANENT` 不清理）。

```sql
CREATE TABLE result_summaries (         -- 解析产物
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES tenants(id),
  project_id    uuid NOT NULL REFERENCES projects(id),
  job_id        uuid NOT NULL REFERENCES jobs(id),
  attempt_id    uuid NOT NULL REFERENCES job_attempts(id),
  parser_key    text NOT NULL,
  parser_version text NOT NULL,
  computation_status text NOT NULL,    -- CONVERGED|NOT_CONVERGED|INVALID|UNKNOWN
  metrics       jsonb NOT NULL,       -- {"energy_per_atom":{"value":-3.21,"unit":"eV"},...}
  validation    jsonb NOT NULL DEFAULT '{}',  -- 规则/阈值/通过与否
  artifact_id   uuid REFERENCES artifacts(id),
  created_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (attempt_id, parser_key, parser_version)
);

CREATE TABLE usage_records (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES tenants(id),
  project_id    uuid NOT NULL REFERENCES projects(id),
  job_id        uuid NOT NULL REFERENCES jobs(id),
  attempt_id    uuid NOT NULL REFERENCES job_attempts(id),
  pool_id       uuid REFERENCES resource_pools(id),
  user_id       uuid REFERENCES users(id),       -- 谁跑的这条用量（成本按人分摊）
  application_id uuid REFERENCES applications(id), -- 跑的哪个软件（用量按软件统计）
  source        text NOT NULL,        -- SLURM_SACCT | PLATFORM_ESTIMATE
  external_ref  text,                 -- sacct JobID+step，去重键
  cpu_cores     integer NOT NULL,
  gpu_count     integer NOT NULL DEFAULT 0,
  mem_mb        bigint NOT NULL,
  duration_seconds numeric NOT NULL,
  core_hours    numeric NOT NULL,     -- cpu_cores * hours
  gpu_hours     numeric NOT NULL,
  mem_gb_hours  numeric NOT NULL,
  storage_gb_days numeric NOT NULL DEFAULT 0,  -- 当日存储占用折算的 GB·天（派生自快照）
  status        text NOT NULL,        -- CHARGED | VOID | BILLED
  recorded_at   timestamptz NOT NULL DEFAULT now(),
  UNIQUE (attempt_id, external_ref)
);
CREATE INDEX ON usage_records (tenant_id, recorded_at DESC);

-- 存储存量计量（口径与计费规则见 §9.2）
CREATE TABLE storage_usage_snapshots (
  tenant_id     uuid NOT NULL REFERENCES tenants(id),
  project_id    uuid NOT NULL REFERENCES projects(id),
  month         date NOT NULL,          -- 快照月份，月初 1 日
  total_bytes   bigint NOT NULL,        -- 当期期末占用
  peak_bytes    bigint NOT NULL,        -- 当期峰值
  artifact_count integer NOT NULL,
  measured_at   timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id, project_id, month)
);

-- 单价簿与单价明细（计价规则见 §9.4）
CREATE TABLE price_books (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  scope_type    text NOT NULL,        -- GLOBAL | TENANT | RESOURCE_POOL
  scope_id      uuid,                 -- tenant_id / pool_id，NULL 表示全局
  currency      text NOT NULL DEFAULT 'CNY',
  name          text NOT NULL,
  effective_from date NOT NULL,
  effective_to  date,                 -- NULL = 长期有效
  status        text NOT NULL DEFAULT 'ACTIVE',  -- DRAFT|ACTIVE|EXPIRED
  created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_price_books_scope ON price_books (scope_type, scope_id, effective_from);

CREATE TABLE price_items (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  price_book_id uuid NOT NULL REFERENCES price_books(id) ON DELETE CASCADE,
  resource_type text NOT NULL,        -- CPU_CORE_HOUR|GPU_HOUR|MEM_GB_HOUR|STORAGE_GB_MONTH
  unit          text NOT NULL,        -- core·hour | gpu·hour | GB·hour | GB·month
  unit_price    numeric NOT NULL,     -- 单价
  min_charge    numeric NOT NULL DEFAULT 0,  -- 起步计费量
  created_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (price_book_id, resource_type)
);

CREATE TABLE audit_logs (
  id            bigserial PRIMARY KEY,
  tenant_id     uuid,
  actor_user_id uuid,
  actor_type    text NOT NULL,        -- USER|SYSTEM|EXECUTOR
  action        text NOT NULL,        -- JOB_CANCEL / DATA_DOWNLOAD / ADMIN_DATA_ACCESS ...
  resource_type text NOT NULL,
  resource_id   text,
  result        text NOT NULL,        -- ALLOW | DENY
  detail        jsonb NOT NULL DEFAULT '{}',
  ip            inet,
  created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON audit_logs (tenant_id, created_at DESC);
```

### 2.8 知识库、项目文件树与交互式会话

```sql
-- 知识库：租户级的资料库
CREATE TABLE knowledge_bases (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  slug          text NOT NULL,
  name          text NOT NULL,
  description   text,
  status        text NOT NULL DEFAULT 'ACTIVE',
  created_by    uuid REFERENCES users(id) ON DELETE SET NULL,
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, slug)
);

CREATE TABLE knowledge_documents (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  knowledge_base_id uuid NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
  title         text NOT NULL,
  filename      text,
  source        text NOT NULL DEFAULT 'MANUAL',   -- MANUAL | UPLOAD
  content_type  text,
  size_bytes    bigint NOT NULL DEFAULT 0,
  object_key    text,                              -- 正文在对象存储里的键
  status        text NOT NULL DEFAULT 'READY',
  chunk_count   integer NOT NULL DEFAULT 0,
  error_message text,
  created_by    uuid REFERENCES users(id) ON DELETE SET NULL,
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE knowledge_chunks (                  -- 检索的最小单位
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  knowledge_base_id uuid NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
  document_id   uuid NOT NULL REFERENCES knowledge_documents(id) ON DELETE CASCADE,
  ordinal       integer NOT NULL DEFAULT 0,      -- 在文档中的序号
  content       text NOT NULL,
  created_at    timestamptz NOT NULL DEFAULT now()
);

-- 项目文件树：目录与文件同表，用 parent_id 自引用
CREATE TABLE project_files (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  project_id    uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  parent_id     uuid REFERENCES project_files(id) ON DELETE CASCADE,
  name          text NOT NULL,
  kind          text NOT NULL DEFAULT 'FILE',    -- FOLDER | FILE
  object_key    text,
  size_bytes    bigint NOT NULL DEFAULT 0,
  content_type  text,
  checksum_sha256 text,
  created_by    uuid REFERENCES users(id) ON DELETE SET NULL,
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now()
);
-- 同目录不能重名。根目录与子目录各一个部分唯一索引——
-- Postgres 里 NULL 不等于 NULL，混在一个约束里根目录会漏判重名
CREATE UNIQUE INDEX uq_project_files_root_name
  ON project_files (project_id, name) WHERE parent_id IS NULL;
CREATE UNIQUE INDEX uq_project_files_child_name
  ON project_files (project_id, parent_id, name) WHERE parent_id IS NOT NULL;

-- 交互式会话：临时分配的计算节点
CREATE TABLE interactive_sessions (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  project_id    uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  owner_user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name          text NOT NULL,
  image         text NOT NULL,                   -- 运行环境镜像
  cpu_cores     integer NOT NULL DEFAULT 2,
  mem_mb        integer NOT NULL DEFAULT 4096,
  gpu_count     integer NOT NULL DEFAULT 0,
  partition     text,
  status        text NOT NULL DEFAULT 'PENDING',
  node_name     text,
  endpoint      text,
  ssh_port      integer,
  ssh_username  text,
  access_secret text,                            -- 一次性沙箱节点的访问口令
  container_name text,
  error_message text,
  expires_at    timestamptz,                      -- 到点回收
  released_at   timestamptz,
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now()
);
```

**三张表的取舍**

- **知识库属于租户，不属于项目**：资料跨课题复用，绑到项目上等于逼每个课题重传一遍。
- **目录不是另一张表**：目录就是 `project_files.kind='FOLDER'` 的行，
  少一张表就少一处"两边的目录对不上"的可能。
- **会话不是作业**：作业跑完就走，会话要人盯着手动调参，
  所以有时限、到点主动回收。

### 2.9 消息、Executor 命令与幂等

```sql
-- Transactional Outbox：与业务写同事务提交
CREATE TABLE outbox_events (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  topic         text NOT NULL,
  aggregate_type text NOT NULL,
  aggregate_id  uuid NOT NULL,
  payload       jsonb NOT NULL,
  status        text NOT NULL DEFAULT 'PENDING', -- PENDING|PUBLISHED
  attempts      integer NOT NULL DEFAULT 0,
  available_at  timestamptz NOT NULL DEFAULT now(),
  published_at  timestamptz,
  created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON outbox_events (status, available_at);

-- 平台 → Executor 的持久化命令（Executor 出站拉取）
CREATE TABLE executor_commands (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  cluster_id    uuid NOT NULL REFERENCES clusters(id),
  command_type  text NOT NULL,        -- PREPARE|SUBMIT|CANCEL|COLLECT|SYNC
  attempt_id    uuid REFERENCES job_attempts(id),
  job_id        uuid REFERENCES jobs(id),
  payload       jsonb NOT NULL,
  status        text NOT NULL DEFAULT 'PENDING', -- PENDING|ACKED|DONE|FAILED
  seq           bigint NOT NULL DEFAULT nextval('executor_commands_seq_seq'), -- 单调序号，按它领取
  result        jsonb,
  available_at  timestamptz NOT NULL DEFAULT now(),
  lease_until   timestamptz,
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON executor_commands (cluster_id, status, available_at);

-- Executor 提交回执（回执丢失时按 attempt_id 反查 Slurm 元数据）
CREATE TABLE submit_receipts (
  attempt_id    uuid PRIMARY KEY REFERENCES job_attempts(id),
  external_job_id text,
  submitted_at  timestamptz,
  sbatch_stdout text,
  idempotency_token text NOT NULL,
  created_at    timestamptz NOT NULL DEFAULT now()
);

-- 派发记录：一次派发一行，attempt_id 唯一（派发幂等的判定依据）
CREATE TABLE dispatch_records (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  job_id        uuid NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
  attempt_id    uuid NOT NULL REFERENCES job_attempts(id) ON DELETE CASCADE,
  tenant_id     uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  cluster_id    uuid NOT NULL REFERENCES clusters(id) ON DELETE CASCADE,
  pool_id       uuid NOT NULL REFERENCES resource_pools(id) ON DELETE CASCADE,
  created_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (attempt_id)
);
```

**退避字段**：`jobs.next_eligible_at`（再次参与调度的最早时刻）与
`jobs.skip_count`（连续被拒次数）——配额不足或没有可用集群时写入，
连续被拒达 `max_skip` 后任务切到 `RETRY_WAIT`。

**幂等键规则**：`idempotency_key` 在租户内唯一。重复请求：
- `request_hash` 相同 → 返回原 Job（HTTP 200 + 原 id）；
- `request_hash` 不同 → HTTP 409 `IDEMPOTENCY_KEY_CONFLICT`。

`request_hash` = 对 `{"template_version_id","parameters","resource_request","input_manifest"}` 做 key 排序 + 规范化 JSON 后 sha256。

---

## 3. 任务状态机

### 3.1 Job 状态

```
                 ┌──────────────┐
                 │   CREATED    │
                 └──────┬───────┘
                        │ 校验通过
                 ┌──────▼───────┐   校验失败
                 │  VALIDATING  ├──────────────► REJECTED (终态)
                 └──────┬───────┘
                        │
                 ┌──────▼───────┐   配额/资源不可满足
                 │   QUEUED     ├──────────────► REJECTED
                 └──────┬───────┘
                        │ 派发成功
                 ┌──────▼───────┐   派发失败且可重试
                 │ DISPATCHING  ├──────────────► RETRY_WAIT ──┐
                 └──────┬───────┘                              │
                        │ 提交确认                       ┌──────▼────┐
                 ┌──────▼───────┐                       │  QUEUED   │
                 │  SUBMITTED   │◄──────────────────────┤（重新排队）│
                 └──────┬───────┘                       └───────────┘
                        │ 作业开始
                 ┌──────▼───────┐
                 │   RUNNING    │
                 └──────┬───────┘
                        │ 作业结束
                 ┌──────▼───────┐
                 │  COLLECTING  │  日志与结果回传 + 解析 + 归档
                 └──────┬───────┘
                        │
          ┌─────────────┼─────────────┐
          ▼             ▼             ▼
    ┌──────────┐  ┌──────────┐  ┌──────────┐
    │ SUCCEEDED│  │  FAILED  │  │ CANCELLED│   （终态）
    └──────────┘  └────┬─────┘  └──────────┘
                        │ 用户显式重试
                   ┌────▼─────┐
                   │RETRY_WAIT│ ──► QUEUED（重新排队）
                   └──────────┘

  取消请求：DISPATCHING / SUBMITTED / RUNNING / COLLECTING ──► CANCELLING ──► CANCELLED（终态）
```

规则：

- 状态迁移由 `domain/job/state_machine.py` 的一张静态表定义，非法迁移抛 `InvalidTransitionError`，禁止在业务代码里直接写 `job.status = ...`。
- 每次迁移在**同一事务**内写 `jobs.status` 与 `job_events` 一行（`seq = max(seq)+1`），保证时间线与状态永不脱节。
- `jobs.version` 乐观锁：更新语句带 `WHERE id=:id AND version=:ver`，影响行数为 0 → 抛 `ConcurrentModification`，由上层重试（≤3 次）。
- **Job 状态 ≠ Attempt 状态**：Attempt 失败时 Job 可能进入 `RETRY_WAIT`，由重试策略决定是否重新排队；达到重试上限才 `FAILED`。
- **业务成功 ≠ 退出码 0**：`COLLECTING` 阶段必须通过解析器的科学有效性判定，才允许进入 `SUCCEEDED`。判定失败 → `FAILED(failure_category=NOT_CONVERGED)`，且**不自动重算**。
- **`FAILED` 是终态，但可以被用户显式重试拉回 `RETRY_WAIT`**（`POST /jobs/{id}/retry`）——
  自动流程不会碰它，只有用户主动操作会。重试会新建 Attempt，历史尝试与计量记录全部保留。
- **取消不是一步到位的**：`DISPATCHING`/`SUBMITTED`/`RUNNING`/`COLLECTING` 收到取消请求后进入
  `CANCELLING`，由 Executor 确认底层作业终止后才落 `CANCELLED`——
  直接判死会出现"平台说取消了，作业还在跑"。

### 3.2 Attempt 状态

`PREPARING → SUBMITTED → RUNNING → COLLECTING → SUCCEEDED | FAILED | CANCELLED`

Attempt 与 Job 分离的目的：重试产生新 Attempt 行，旧 Attempt 保留集群映射、退出码、失败原因与计量记录，便于事后追责与成本归因。

### 3.3 重试策略（配置于 `application_versions.runtime_env.retry_policy`）

| 失败类别 | 自动重试 | 次数 | 退避 |
| --- | --- | --- | --- |
| NODE_FAILURE | 是 | 2 | 指数退避 60s / 120s（封顶 5min） |
| RUNTIME_ERROR / UNKNOWN | 是 | 1 | 指数退避 60s |
| TIMEOUT | 否（仅允许用户显式重试并调整资源） | 0 | — |
| OOM | 否（除非模板允许自动扩容且未超上限） | 0 | — |
| INPUT_ERROR / PARAM_ERROR | 否 | 0 | — |
| NOT_CONVERGED | 否（必须人工/算法侧调整参数） | 0 | — |
| NETWORK / ARCHIVE / PARSE | 是 | 5 | 指数退避 10s~5min（只重试归档/解析，不重算） |

退避为 `base × 2^(n-1)`，封顶 5 分钟。实现是纯函数（`domain/job/retry_policy.py`），
判定输入只有"失败类别 + 已重试次数 + 策略覆盖"，不依赖数据库与时钟。
模板的 `spec.retry_policy` 覆盖软件版本的默认策略；`allow_auto_scale` 为真时 OOM 才允许重试。

---

## 4. API 契约

### 4.1 通用约定

- 基址 `/api/v1`；请求与响应均为 `application/json`，文件上传用 `multipart/form-data` 或预签名直传。
- 鉴权：`Authorization: Bearer <JWT>`。JWT claims 含 `sub`(user_id)、`tenants[]`(role 映射)、`is_platform_admin`、`exp`。
- 租户上下文：请求头 `X-Tenant-Id`（或 JWT 中单租户默认），服务端强制校验用户在该租户的 membership。
- Executor 鉴权：`Authorization: Bearer <cluster_executor_token>`，只可访问 `/api/v1/executor/*`。
- 分页：游标式 `?cursor=&limit=`（默认 50，最大 200），响应含 `next_cursor`。列表响应统一包一层：`{"items":[...], "next_cursor": "..."}`。
- **列表排序分两类**：活动类列表（作业、交互式会话、知识库、库内文档）按 `created_at` **倒序**——
  用户找的是刚提交/刚开的那个，最新的必须在最前面；管理类列表（用户、项目、课题组）与
  流水类列表（用量、审计）保持正序。游标编码的是最后一条的 `(created_at, id)`，
  倒序翻页时"游标之后"指更旧的一侧，比较符相应取反。
- 错误体统一：
  ```json
  {"error": {"code": "QUOTA_EXCEEDED", "message": "并发任务数已达上限 (10)", "details": {...}, "request_id": "01J..."}}
  ```
  错误码表：`VALIDATION_ERROR` `TENANT_FORBIDDEN` `PROJECT_FORBIDDEN` `NOT_FOUND` `IDEMPOTENCY_KEY_CONFLICT` `QUOTA_EXCEEDED` `RESOURCE_UNAVAILABLE` `TEMPLATE_INVALID` `SOFTWARE_NOT_LICENSED` `INVALID_TRANSITION` `CONCURRENT_MODIFICATION` `RATE_LIMITED` `INTERNAL_ERROR`。
- 所有响应带 `X-Request-Id`，与 `job_id`/`attempt_id` 一起进入日志与链路追踪。
- 写接口支持 `Idempotency-Key` 头（与 `jobs.idempotency_key` 同值语义）。

### 4.2 主要端点

**认证**

```
POST   /api/v1/auth/login      账号密码登录 → 访问令牌 + 刷新令牌
POST   /api/v1/auth/refresh    刷新令牌轮换（旧令牌立即作废，防重放）
POST   /api/v1/auth/logout     吊销刷新令牌（幂等）
GET    /api/v1/auth/me         当前用户、所属租户与在当前租户下的能力集合
```

- 访问令牌为 JWT（HS256），默认 15 分钟；刷新令牌落库（`refresh_tokens`），支持轮换与吊销。
- 租户上下文来自 `X-Tenant-Id` 请求头，**接受租户标识（slug）或 UUID**；未指定时取用户的第一个租户身份。
- `GET /api/v1/auth/me` 下发能力集合（`capabilities`），前端据此渲染菜单与按钮，**不硬编码角色规则**。
- 平台管理员访问科研数据需 `admin_data_grants` 独立授权，无授权则能力集合中不含文件与项目内容。

**项目**

```
POST   /api/v1/projects                      创建项目
GET    /api/v1/projects?cursor=&limit=       项目列表（租户内）
GET    /api/v1/projects/{project_id}         项目详情
PATCH  /api/v1/projects/{project_id}         更新项目（乐观锁，请求带 version）
GET    /api/v1/projects/{project_id}/members 成员列表
POST   /api/v1/projects/{project_id}/members 添加成员
GET    /api/v1/users                       本租户成员目录（加人时选人，不抄 UUID）
GET    /api/v1/invitations                 发给我的邀请（按邮箱匹配，含未加入租户的）
GET    /api/v1/invitations/tenant         本租户发出的邀请（租户管理员）
POST   /api/v1/invitations                 发邀请（按邮箱；作用域 TENANT | GROUP）
POST   /api/v1/invitations/{id}/accept     接受邀请（接受即加入租户与作用域）
DELETE /api/v1/invitations/{id}            撤销邀请
GET    /api/v1/permissions/matrix          角色 × 能力矩阵（后端权威，含能力中文名与业务域）
GET    /api/v1/permissions/members         本租户成员持有的全部身份（租户/组/项目角色）
PUT    /api/v1/permissions/members/{user_id}
                                        改成员的租户角色（租户管理员；
                                        不能降级最后一个租户管理员）
DELETE /api/v1/projects/{project_id}/members/{user_id}
```

**课题组**

```
POST   /api/v1/groups                          创建课题组
GET    /api/v1/groups?cursor=&limit=           课题组列表（租户内）
GET    /api/v1/groups/{group_id}               课题组详情（含项目列表）
GET    /api/v1/groups/{group_id}/members       组员与角色
POST   /api/v1/groups/{group_id}/members       添加/调整组员
DELETE /api/v1/groups/{group_id}/members/{user_id}
PATCH  /api/v1/groups/{group_id}               改课题组（改名 / 换组长 / 解散）
DELETE /api/v1/groups/{group_id}               解散课题组（成员与跨组共享级联清除）
POST   /api/v1/projects/{project_id}/groups    授权其他课题组访问该项目（VIEW|WRITE）
DELETE /api/v1/projects/{project_id}/groups/{group_id}
```

**软件与模板**

```
GET    /api/v1/applications?category=&q=            软件列表（租户可见；商业软件未授权时 licensed=false）
GET    /api/v1/applications/{application_id}/versions 软件版本列表
GET    /api/v1/templates?application_id=             模板列表
GET    /api/v1/templates/{template_version_id}       模板详情（参数 Schema、默认值、必需输入、资源策略）
POST   /api/v1/templates/{template_version_id}/validate  提交前预校验（不落库，返回全部问题）
GET    /api/v1/resource-pools                       当前租户可用的资源池
```

- **预校验一次报出全部问题**，而不是提交后逐个报错：参数（JSON Schema）、必需输入文件、
  资源规格（模板策略 ∩ 软件版本上下限，取更严的一方）、GPU 资源池约束。
- 模板未声明的参数视为非法——否则用户会以为它生效了。
- 资源池对租户可见性由 `tenant_allowlist` 决定；专属池只对白名单租户可见。

**管理后台（平台级）**

```
POST   /api/v1/admin/tenants                / GET / PATCH
POST   /api/v1/admin/users/{id}/grant-data  平台管理员的数据授权
GET    /api/v1/admin/users?cursor=&q=&tenant_id=  用户列表（游标分页）
POST   /api/v1/admin/users                创建用户（含租户成员身份）
GET    /api/v1/admin/users/{id}           用户详情
PATCH  /api/v1/admin/users/{id}           改显示名 / 状态 / 平台管理员标记 / 成员身份
PUT    /api/v1/admin/users/{id}/password  重置口令
DELETE /api/v1/admin/users/{id}           删除用户
GET    /api/v1/admin/clusters               集群列表 + 心跳
POST   /api/v1/admin/clusters               注册集群
POST   /api/v1/admin/clusters/{id}/pools    创建资源池
PUT    /api/v1/admin/quotas/{tenant_id}     设置配额
POST   /api/v1/admin/templates              发布模板版本
GET    /api/v1/admin/audit-logs             审计日志查询
GET    /api/v1/admin/price-books            单价簿列表
POST   /api/v1/admin/price-books            新建单价簿（含条目，版本不可变）
PUT    /api/v1/admin/price-books/{id}/status  激活/停用（已激活的单价簿不可修改）
```

- **用户是全局身份，租户身份靠成员关系表达**：`users` 表里一个人只有一行，
  他属于哪些租户、在每个租户里是什么角色，由 `memberships` 表一行行记。
  所以"把用户加进租户"是加成员关系，不是改用户本身。
- **邮箱不可改**——它是登录标识，改了等于换一个人；改显示名、状态、平台管理员标记都行。
- **成员身份整体替换**：PATCH 传了 `memberships` 就按新的来，没传就保持原样。
- **不能删自己**；删了别人的话，`memberships` 会级联清掉，但用户若是某些项目的
  owner，删除会被外键挡住——先转移项目归属。

**任务**

```
POST   /api/v1/jobs                         提交任务 → 202 + {id, status}
GET    /api/v1/jobs?project_id=&status=&batch_id=&from=&to=&cursor=
GET    /api/v1/jobs/{job_id}                详情（含 attempts、artifacts 摘要、usage）
GET    /api/v1/jobs/{job_id}/events         事件时间线
GET    /api/v1/jobs/{job_id}/logs?attempt_id=&tail=  日志（返回预签名 URL 或文本片段）
GET    /api/v1/jobs/{job_id}/artifacts      结果文件列表
GET    /api/v1/jobs/{job_id}/usage          本任务的计量明细
POST   /api/v1/jobs/{job_id}/cancel         取消
POST   /api/v1/jobs/{job_id}/retry          重试（可指定新资源规格）
GET    /api/v1/jobs/{job_id}/result         结构化解析结果
```

提交任务请求体：

```json
{
  "project_id": "uuid",
  "template_version_id": "uuid",
  "parameters": {"kpoint": "8 8 8", "encut": 520, "max_scf_iter": 100},
  "resource_request": {"cpu_cores": 32, "mem_mb": 65536, "gpu_count": 0, "max_runtime_seconds": 86400},
  "inputs": [{"role": "structure", "artifact_id": "uuid", "filename": "POSCAR"}],
  "name": "Fe-8x8x8-scf",
  "idempotency_key": "user-supplied-or-server-derived",
  "priority": 100
}
```

响应 `202 Accepted`：

```json
{
  "id": "…uuid",
  "status": "CREATED",
  "created_at": "2026-12-25T09:00:00Z",
  "idempotent_replay": false,
  "_links": {"self": "/api/v1/jobs/…", "events": "/api/v1/jobs/…/events"}
}
```

**批次**

```
POST   /api/v1/batches                      创建批次（异步分片生成 job）
GET    /api/v1/batches?project_id=&status=   批次列表（status 支持 CREATING/RUNNING/DONE/FAILED/CANCELLED）
GET    /api/v1/batches/{batch_id}           批次详情（含分片状态分布）
GET    /api/v1/batches/{batch_id}/jobs      批次内任务（分页）
POST   /api/v1/batches/{batch_id}/cancel   批量取消
POST   /api/v1/batches/{batch_id}/retry_failed  失败重试
GET    /api/v1/batches/{batch_id}/export   失败原因导出 CSV
```

**工作流**

```
POST   /api/v1/workflows                    创建工作流（定义一次性校验）
GET    /api/v1/workflows?project_id=&status=  工作流列表（status 支持 RUNNING/DONE/FAILED/CANCELLED）
GET    /api/v1/workflows/{run_id}           工作流详情（含步骤与状态分布）
GET    /api/v1/workflows/{run_id}/steps     步骤列表
```

**配额与用量**

```
GET    /api/v1/quotas                       当前租户配额（生效值 + 已用 + 剩余）
GET    /api/v1/quotas/projects/{project_id}  项目配额（生效值 + 已用 + 剩余）
PUT    /api/v1/quotas/projects/{project_id}  分配项目配额（租户管理员；不得超过租户配额）
GET    /api/v1/usage?from=&to=&group_by=   用量统计（core_hours/gpu_hours/mem_gb_hours/storage_gb_days）
                                        group_by = PROJECT | JOB | MONTH | USER | SOFTWARE
                                        （按人显示邮箱，按软件显示软件名）
GET    /api/v1/usage/records?project_id=    用量流水明细（游标分页）
GET    /api/v1/usage/cost?from=&to=        成本估算（按生效单价计算，见 §9.4）
GET    /api/v1/usage/export                 用量明细导出 CSV（固定列，便于对账）
```

**运维端点**

```
GET    /healthz                存活探针
GET    /readyz                 就绪探针（数据库可访问）
GET    /metrics                Prometheus 指标（队列深度、派发结果、等待时长）
```

**文件与检索**

```
POST   /api/v1/files/upload-url            申请预签名直传 URL（大文件不经过平台）
POST   /api/v1/files                        登记已上传的输入文件（返回产物 ID，任务按它引用）
GET    /api/v1/artifacts?project_id=&kind=&metadata=&q=&from=&to=&cursor=
                                           科研数据检索（§2.7 的 L1 元数据过滤 + L2 文件名模糊）
GET    /api/v1/artifacts/{artifact_id}      文件详情（含元数据与校验和）
POST   /api/v1/artifacts/batch-download-urls  批量生成下载 URL（按权限逐条校验）
```

**项目文件树**

```
GET    /api/v1/projects/{project_id}/files?parent_id=&q=  列出目录内容（文件夹在前）
POST   /api/v1/projects/{project_id}/folders         新建目录
POST   /api/v1/projects/{project_id}/files            上传文件（multipart）
POST   /api/v1/projects/{project_id}/files/{id}/rename  重命名
DELETE /api/v1/projects/{project_id}/files/{id}       删除（目录递归删子树）
GET    /api/v1/projects/{project_id}/files/{id}/download-url  取限时下载 URL
```

- **目录不是另一张表**——目录就是 `project_files.kind='FOLDER'` 的行，
  用 `parent_id` 自引用形成树。少一张表就少一处"两边的目录对不上"的可能。
- **同目录不能重名**：根目录与子目录各一个部分唯一索引——
  Postgres 里 `NULL` 不等于 `NULL`，混在一个约束里根目录会漏判重名。
- **下载要带文件名**：预签名地址返回 `Content-Disposition: attachment`，
  同时给 ASCII 兜底名与 RFC 5987 的 UTF-8 名。
  不带的话浏览器会把文件当纯文本直接打开——用户点了"下载"，
  看到的是个标签页，不是存下来的文件。
- **删目录要自己清对象存储**：数据库靠 `ON DELETE CASCADE` 删行，
  但对象存储里的字节不会跟着走，得逐个删。

**知识库**

```
GET    /api/v1/knowledge-bases?cursor=&q=      知识库列表（租户内游标分页）
POST   /api/v1/knowledge-bases                 新建知识库
GET    /api/v1/knowledge-bases/{id}            知识库详情
PATCH  /api/v1/knowledge-bases/{id}            改名 / 改描述 / 停用
DELETE /api/v1/knowledge-bases/{id}            删除（级联删文档与切片）
GET    /api/v1/knowledge-bases/{id}/documents?cursor=  文档列表
POST   /api/v1/knowledge-bases/{id}/documents  录入文档（标题 + 正文）
POST   /api/v1/knowledge-bases/{id}/documents/upload  上传文档（txt/md）
DELETE /api/v1/knowledge-bases/{id}/documents/{doc_id}  删除文档
GET    /api/v1/knowledge-bases/{id}/documents/{doc_id}/chunks  文档的切片（看它被怎么切开）
GET    /api/v1/knowledge-bases/{id}/search?q=&limit=     检索
```

- **知识库属于租户，不属于项目**——资料是跨课题复用的，
  绑到项目上等于逼每个课题重复上传一遍。
- **检索的最小单位是切片**：正文按段落切块入库（约 400 字一块），
  命中的是块不是整篇，返回时带上下文片段。
- **检索先做关键词匹配，不上向量库**：中文按子串命中，命中词越多排得越前。
  语义检索是后面的事，先把"能搜到、搜得准、看得懂命中在哪"做扎实。

**交互式会话**

```
GET    /api/v1/sessions?cursor=&status=        会话列表
POST   /api/v1/sessions                        申请会话（分配节点）
GET    /api/v1/sessions/{id}                   会话详情
POST   /api/v1/sessions/{id}/release           释放会话（幂等）
POST   /api/v1/sessions/{id}/access            取 SSH 接入凭据（仅 owner）
POST   /api/v1/sessions/{id}/exec              在节点上执行一条命令
WS     /api/v1/sessions/{id}/terminal          Web 终端（凭据走 query token）
```

- **会话不是作业**：作业跑完就走，会话要人盯着手动调参，
  所以**有时限，到点主动回收**——不等用户想起来关。
- **节点承载是可替换的**：`SessionNodeProvider` 协议 + 本机 docker 实现。
  本机实现是开发环境的落地方式，生产应当由集群侧分配节点，
  协议不变、只换实现。
- **凭据不进列表与详情响应**：口令单独走 `/access` 接口，且只有会话 owner 能取。
- **Web 终端用口令鉴权**：口令随会话释放而失效，断连即止。
- **远程桌面本期不做**：要带 X11 的镜像与 guacamole 类代理，
  先把 SSH 与 Web 终端做扎实。


**Executor 接口（仅服务凭据）**

```
POST   /api/v1/executor/heartbeat              心跳 + 资源快照
GET    /api/v1/executor/commands?limit=        拉取待执行命令（长轮询）
POST   /api/v1/executor/commands/{id}/ack      命令回执
POST   /api/v1/executor/attempts/{id}/submit   提交 Slurm 后回写 external_job_id
POST   /api/v1/executor/attempts/{id}/status   状态上报
POST   /api/v1/executor/attempts/{id}/usage    调度器记账上报（sacct 核时/卡时/内存）
POST   /api/v1/executor/attempts/{id}/inputs    重新签发输入文件下载地址（预签名过期时）
POST   /api/v1/executor/artifacts/upload-url   申请预签名上传 URL
POST   /api/v1/executor/artifacts              产物元数据回传（校验和）
```

**Executor 认证**：每个集群一个令牌，注册集群时签发（`POST /api/v1/admin/clusters/{id}/executor-token`），
**只展示一次**，平台只存 HMAC-SHA256 哈希。请求需同时带
`Authorization: Bearer <token>` 与 `X-Cluster-Id`——只凭令牌无法确定是哪个集群，
只凭集群 ID 则任何人都能冒充，两者必须匹配。

**已实现**：心跳与快照、命令拉取（带租约）、命令回执、提交回写与状态上报、
产物元数据回传、调度器记账上报。

---

## 5. 调度器（apps/scheduler）

### 5.1 主循环

```
每 2 秒（可配）：
  0. 批次分片：把 CREATING 的批次补成分片任务（幂等，见 §5.6）
  1. 事务 A：SELECT ... FROM jobs WHERE status='QUEUED' 
        ORDER BY priority DESC, queued_at ASC
        FOR UPDATE SKIP LOCKED LIMIT 32
     → 拿到候选（多实例并发不冲突）
     → 同时把退避到期的 RETRY_WAIT 任务放回队列
  2. 排队顺序（优先级优先，同优先级内按公平份额，见 §5.4）
  3. 对每个候选（**每个任务一个事务**）：
       a. 硬性过滤 → 无可用集群则退回 QUEUED 并退避（连续失败达上限 → RETRY_WAIT）
       b. 候选集群评分 → 选最高分
       c. 事务 B（原子）：再次锁 job → 三重上限（批次/资源池/租户，见 §5.5）
          → 写 resource_reservations(HELD)
          → 建 job_attempts(PREPARING) → job.status=DISPATCHING
          → 写 dispatch_records + executor_commands(SUBMIT)
          → 写 outbox_event → 提交
  4. 事务 C：Outbox 发布器扫描 PENDING → 发到 RabbitMQ → 标 PUBLISHED
```

**领取与派发分两个事务**是刻意的：慢的派发不会一直占着行锁；
进程在派发途中被杀时数据库自动回滚，任务回到队列，不会丢（SCH-12）。
派发时撞上别的实例抢先（乐观锁冲突）不算失败——让给赢家即可。

**关键约束**：配额检查与预占必须在**同一事务**内（`SELECT ... FOR UPDATE` 锁住 `tenant_quotas` 行 + `resource_reservations` 聚合），否则多实例会超卖。实现方式：

```sql
-- 事务 B 内
SELECT coalesce(sum(cpu_cores),0) FROM resource_reservations
 WHERE tenant_id=:t AND status IN ('HELD','ACTIVE');
-- 与 quota.max_cpu_cores 比较，超限则整笔回滚并把 job 退回 QUEUED（记录 next_eligible_at）
```

**退避语义**：配额不足或没有可用集群**不是终态**——任务退回 `QUEUED`，
写 `next_eligible_at` 与 `skip_count`，连续被拒达 `max_skip`（默认 3）次后进入
`RETRY_WAIT`，退避到期再放回队列并清零计数。退避期间任务不会被反复领取，
避免一个永远派不出去的任务每 2 秒争抢一次。

**退避记录必须提交**：它是**有意的**状态变更，与"派发失败回滚"不同——
回滚会把退避信息一起丢掉，任务就会无限重试。

### 5.2 硬性过滤（任一不满足即淘汰）

1. 集群健康：`clusters.status = 'HEALTHY'` 且 `last_heartbeat_at` 在 90s 内。
2. 租户授权：资源池 `tenant_allowlist` 含该租户或为空。
3. 软件可用：该 `application_version` 在该集群的 `module_name` / `container_image` 已就绪（由 Executor 上报的 `software_availability` 判断）。
   **没有快照时视为不可用**——不知道就不派过去，避免把任务投到跑不起来的集群。
4. 资源规格：请求落在 `resource_bounds` 与资源池容量之内。
5. 许可：`license_type = COMMERCIAL` 的软件需要租户有有效授权（`tenant_software_grants`）。
6. 数据驻留：模板声明 `data_residency` 约束时，只选满足的集群。
   约束写在模板 `spec.data_residency`（允许区域列表），集群的区域由 `storage_mounts`
   里带 `region` 字段的挂载点给出。

过滤结果会带上淘汰原因统计，便于观测调度瓶颈（是健康问题还是授权问题）。

### 5.3 集群评分

```
score = w_pool * pool_weight_norm
      + w_fit * resource_fit        -- 请求/池容量 的匹配度（过小浪费、过大不可调度）
      + w_queue * (1 - queue_pressure)  -- 由 Executor 上报的队列长度归一化
      + w_data * data_locality        -- 输入文件所在区域与集群一致则满分
```

权重为配置项，默认 `w_fit=0.35, w_queue=0.30, w_data=0.20, w_pool=0.15`。评分只在候选集合内使用，不做全局最优。

匹配度取 CPU 与内存两个维度"请求占池容量的比例"的均值——**池越大、请求越占满池，匹配度越高**；
容量未登记的维度按中性 0.5 计。过大装不下的请求已在硬过滤里排除。

同分时按集群 ID 再按池 ID 排序，保证结果稳定可复现——否则多实例调度会在同分候选之间来回摇摆。

**快照缓存**（SCH-09）：选址参考数据（集群、资源池、集群快照）按 TTL 缓存，
调度器每 2 秒跑一轮，每次都把整张表读一遍纯属浪费。
**缓存过期只影响评分，不影响派发正确性**：

- 硬性过滤（软件是否就绪）用**最后一次已知**的快照——
  从来没见过的池不放行（不知道就不派过去），
  但见过且已经过期的仍然放行：软件列表不会几分钟一变，
  真变了的话 Executor 会把作业失败掉，不会算出错结果；
- 评分里的排队压力在快照过期时按**中性值**算——
  宁可评分粗一点，也不要因为数据旧就把池判死。

### 5.4 公平性

- **优先级压过公平性**：排队顺序先按老化后的有效优先级降序，
  同优先级内再按 `tokens / 需求` 降序。高优先级任务必须先于普通任务被领取，
  但份额不能把高优先级任务压到低优先级任务后面（SCH-08）。
- 每个租户维护 `dispatch_tokens`（令牌桶，按租户权重分配），调度器按 `tokens / 需求` 排序取任务，防止单租户独占队列。
- 老化：`effective_priority = priority + floor(waiting_seconds / aging_interval)`（默认 interval=300s），避免大任务饥饿。
- **抢占**：运行中的作业不抢占——杀掉底层作业代价高、风险大（已烧掉的机时、可能写坏的结果文件）。
  真正要保证的是排队顺序；策略见 `domain/scheduling/priority.py`。
- 允许有限跳过（`max_skip = 3`）：连续 3 次因配额/资源被拒后，向下顺延取下一个候选；仍不可行则 job 进入 `RETRY_WAIT` 并延后重试。
- 空闲资源可借用，但**不得突破硬配额**（软上限可临时上浮 ≤10%，在 `scheduler_borrow_percent` 配置）。

**令牌桶状态落库**（`tenant_dispatch_tokens`，SCH-15）：份额状态必须跨实例共享——
多个 Scheduler 各算各的就谈不上公平。补充与扣减都在行锁（`FOR UPDATE`）下做，
否则两个实例同时补充等于速率翻倍、同时扣减等于同一个令牌用两次。

- 桶按租户维护，容量（burst）与补充速率可配置；**补充速率按租户权重放大**，
  权重从配额里的 `max_concurrent_jobs` 推导——配额大的租户补充得快，
  小租户自然让路。
- 派发前扣令牌；派发没成（配额不足、退避）把令牌还回去。
- 桶空的租户本轮不派发，任务留在队列里等补充——**不判失败**。
- 排序仍是优先级优先、同优先级内按 `tokens / 需求`；令牌不足让路的排在同优先级末尾。

### 5.5 三重上限（SCH-07）

派发之前要过三道闸：

| 上限 | 口径 | 判定时机 |
| --- | --- | --- |
| 批次并发 | 该批次同时占用资源的分片数 ≤ `batches.max_concurrency` | 锁批次行后判定 |
| 资源池容量 | 池里已占用资源 + 本次请求 ≤ 池容量 | 锁资源池行后判定 |
| 租户并发 | 租户配额里的并发任务数 | 锁配额行后判定（ADR-2） |

**判定都在派发事务内做，且判定前先锁住对应的行**——
否则两个调度实例会各自看到"还有余量"，一起放行超过上限的任务。
**锁的顺序固定**：批次 → 资源池 → 配额，所有派发路径一致，不会死锁。

超限不是失败——任务退回 `QUEUED` 并退避（连续被拒达上限则进 `RETRY_WAIT`）。

**池容量没登记的维度不拦**——未登记不等于零容量；
容量检查整体可通过 `scheduler_enforce_pool_capacity` 关掉。

### 5.6 批次与分片（DB-20）

**批次不是新的一等资源**——批次里的每个分片都是普通任务，
走同一套校验、调度、计量与取消流程。批次额外提供三件事：

1. 一组参数（`param_set`）的批量提交；
2. 一个并发上限（`max_concurrency`）——批次不能把资源池占满；
3. 一个汇总视图（成功/失败计数、状态分布）。

**分片是异步生成的**：创建批次只落参数集并校验，
由调度器的一轮（`run_batch_tick`）补齐分片任务。

**并发生成分片不会产生重复分片**——两道防线：

- `batch_jobs` 的主键 `(batch_id, parameter_index)` + `ON CONFLICT DO NOTHING`；
- 分片任务的幂等键由「批次 ID + 分片序号」决定，重复生成命中同一把键。

分片序号重复在**创建批次时就拒**（422）——报错比生成到一半失败好。

### 5.7 幂等与恢复

- 派发前检查 `dispatch_records`（唯一键 `attempt_id`）：已存在则不重复派发。
- Executor 侧 `submit_receipts` 落 SQLite 原子写（`attempt_id` 唯一）。若 `sbatch` 返回回执丢失，Executor 用 `idempotency_token`（= attempt_id）在 Slurm 侧反查 `sacct -j`；查到 → 补写回执；查不到且超阈值 → 报 `SUBMIT_UNKNOWN`，Job 进入协调态，由 Reconciler 判定。

---

## 6. Cluster Executor（集群执行代理）

### 6.1 形态与职责

每个集群登录节点部署一个 Executor（systemd 或 K8s Deployment + hostPath 挂载 Slurm 命令）。职责：

- **资源发现**：周期采集 `sinfo` / `scontrol show nodes` / `squeue` 聚合队列 → 上报快照。
- **输入准备**：按 `executor_commands(PREPARE)` 拉取输入文件到工作目录，校验 sha256。
  平台派发时把任务的输入清单解析成**输入描述**（角色、文件名、校验和、预签名下载地址），
  先下发 PREPARE 再下发 SUBMIT；Executor 下载后校验，**校验不过或没就位就不提交**。
- **提交**：按模板生成 sbatch 脚本 → `sbatch --parsable` → 回写 `external_job_id`。
- **状态同步**：`squeue` + `sacct` 查询 → 上报。
- **取消**：`scancel`。
- **采集**：日志 tail、结果文件打包 → 对象存储直传 → 回调元数据。
- **心跳**：每 30s；连续 3 次缺失 → 集群标记 `SUSPECT`。

### 6.2 工作目录规范

```
/workspace/{tenant_id}/{project_id}/{job_id}/{attempt_id}/
├── input/      # 校验后的输入文件
├── output/     # 求解器产物
├── logs/       # slurm-%j.out, stderr, app.log
├── checkpoint/ # 检查点
└── metadata.json  # attempt、模板、参数、资源、sbatch 脚本副本
```

目录权限：运行身份 = 该租户的受限服务账号（`slurm` uid + tenant gid），跨租户不可读；`metadata.json` 记录软件版本、镜像摘要、sbatch 脚本内容，供追溯。

### 6.3 sbatch 脚本生成

由模板 `resource_policy` 渲染，禁止用户直接提交脚本：

```bash
#!/bin/bash
#SBATCH --job-name={job_name}
#SBATCH --partition={partition}
#SBATCH --cpus-per-task={cpu_cores}
#SBATCH --mem={mem_mb}M
#SBATCH --gres=gpu:{gpu_count}:{gpu_type}
#SBATCH --nodes={nodes}
#SBATCH --time={hh:mm:ss}
#SBATCH --output={logs}/slurm-%j.out
#SBATCH --error={logs}/slurm-%j.err
set -euo pipefail
module load {module_name}
{entry_command} {param_flags}
```

`entry_command` 与 `param_flags` 来自审批后的模板定义 + 参数 schema 渲染，参数一律用 `--flag=value` 形式并做 shell 转义（禁止拼接裸字符串，防命令注入）。

### 6.4 Executor ↔ 平台协议

- Executor 出站长轮询 `GET /api/v1/executor/commands`（长轮询 30s），平台返回待执行命令 + 租约。
- Executor 执行后 `POST /api/v1/executor/commands/{id}/ack` 回传结果；失败命令 `FAILED` + 错误信息，由平台决定重试。
- 命令幂等：Executor 记录已处理的 `command_id`，重复下发不重复执行（除 CANCEL 幂等天然安全）。
- 大文件不走 HTTP：Executor 向平台申请预签名 URL，直传对象存储，完成后回调元数据 + sha256。

**命令顺序**：一次派发可能同时产生 PREPARE 与 SUBMIT 两条命令，
命令按单调序号 `executor_commands.seq` 领取，**PREPARE 必然排在 SUBMIT 之前**。
预签名下载地址有效期 ≤15 min，命令在队列里放久了会失效——
Executor 收到 403 时调用 `POST /api/v1/executor/attempts/{id}/inputs` 重新签发。

**输入文件怎么进平台**：用户先 `POST /api/v1/files/upload-url` 拿预签名地址，
直传对象存储，再 `POST /api/v1/files` 登记成输入产物（`kind=INPUT`），
提交任务时用产物 ID 引用。**只给角色不给产物 ID 一律拒绝**——
那等于让任务在没有输入的情况下跑。

**已实现的端点**：

| 端点 | 用途 |
| --- | --- |
| `POST /api/v1/executor/heartbeat` | 心跳 + 资源快照（软件就绪列表、队列压力、分区） |
| `GET /api/v1/executor/commands` | 拉取待执行命令（带租约） |
| `POST /api/v1/executor/commands/{id}/ack` | 命令回执 |
| `POST /api/v1/executor/attempts/{id}/submit` | 回写提交结果（与 ACK 分开，供回执丢失后补写） |
| `POST /api/v1/executor/attempts/{id}/status` | 上报作业状态（对账的数据来源，见 §7.1） |
| `POST /api/v1/executor/artifacts/upload-url` | 申请预签名上传 URL |
| `POST /api/v1/executor/artifacts` | 回传产物元数据与 sha256 |

**回执丢失的处理**（EXE-15）：``sbatch`` 提交后、平台收到回执前，Executor 可能崩溃。
本地 SQLite 记下"我提交过这个 attempt"，重启后按幂等键
（= attempt_id，写进作业名）反查 Slurm：

- 查到 → 作业确实提交了，补写回执，**不重提**；
- 查不到且未超阈值 → 状态未知，等下一轮再查，**不重提**；
- 查不到且超阈值 → 判定上次确实没提交成功，才允许重提。

**绝不盲目重提**——重复提交会重复占用集群资源，且用户会看到两个作业。

### 6.5 Executor 的代码位置与依赖

Executor 与控制面**同仓同包**（`src/mtcasp/cluster_executor/`），
但**配置前缀独立**（`MTCASP_EXECUTOR_`）——两者跑在不同机器上，
共用前缀会让人误以为配的是同一份配置。

包内分层：

```
cluster_executor/
├── core/          # 配置、长轮询、命令执行、状态上报、工作目录、输入准备、采集
├── adapters/      # base.py（协议）、slurm_adapter.py、sbatch_script.py
├── store/         # local_store.py（SQLite 提交记录与跟踪中的作业）
└── testing/       # fake_slurm.py（假集群替身）
```

**只依赖 httpx 与 pydantic**——不引入数据库与 Web 框架，
它跑在集群登录节点上，不该拖着整个控制面的依赖。

| 任务 | 状态 | 产物 |
| --- | --- | --- |
| EXE-01 | ✅ | `core/config.py` + `cli.py`（`--help` 可用） |
| EXE-02 | ✅ | `core/loop.py` 长轮询（断线自动重连） |
| EXE-03 | ✅ | `core/command_executor.py`（命令幂等 + 分发） |
| EXE-04 | ✅ | `store/local_store.py`（SQLite，attempt_id 唯一） |
| EXE-05 | ✅ | `adapters/sbatch_script.py` + `slurm_adapter.py`（渲染 + 严格转义） |
| EXE-06 | ✅ | `slurm_adapter.py` 状态映射与取消 |
| EXE-07 | ✅ | `slurm_adapter.py` 队列与分区采集（纯函数解析，可单测） |
| EXE-08 | ✅ | `core/loop.py` 心跳线程 + 快照上报 |
| EXE-09 | ✅ | `core/command_executor.py` 输入准备与 sha256 校验 |
| EXE-10 | ✅ | `core/workspace.py`（目录规范 + 权限位） |
| EXE-11 | ✅ | `core/collector.py`（直传 + 元数据回调） |
| EXE-12 | ✅ | `core/collector.py`（output/logs/checkpoint 分组） |
| EXE-13 | ✅ | `testing/fake_slurm.py`（提交/运行/完成/失败/超时/回执丢失） |
| EXE-14 | ✅ | `deploy/slurm/`（systemd 单元 + 安装脚本 + 健康检查） |
| EXE-15 | ✅ | `core/command_executor.py` `recover_pending_receipts` |
| EXE-16 | ✅ | `core/status_reporter.py`（状态上报 + `SYNC`/`COLLECT` 命令处理） |

---

## 7. Reconciler（状态协调器）

周期 15s 执行三组对账。**多实例下用 PostgreSQL advisory lock 保证单活**（REC-03）——
拿不到锁的实例本轮直接跳过。

### 7.1 对账方向：Executor 推，平台比

ADR-1 定了平台不主动连集群，所以"平台问作业怎么了"只能由 Executor 主动推：

```
Executor ──拉 sacct/squeue──► 拿到作业状态
        ──POST /api/v1/executor/attempts/{id}/status──► attempt_status_reports
Reconciler ──读 attempt_status_reports──► 与 jobs.status 比对 ──► 推进状态
```

- **常态**：Executor 每 30s 把跟踪中的作业状态推上来（`cluster_executor/core/status_reporter.py`）。
- **平台主动问的时候**：平台下发 `SYNC` 命令，Executor 用同一条上报通道回答
  （"没提交过"与"提交过但回执丢了"都靠这条回答区分）。
- **上报只记录不推进状态**：状态推进统一由 Reconciler 做——"谁改了任务状态"只能有一个答案。

**"查不到"要分两种**：刚提交不久查不到是正常的（作业可能还没进调度器记账，报 `UNKNOWN`）；
等够久还查不到才是"作业没了"（报 `MISSING`）。混为一谈会把刚提交的作业误判成失败。

### 7.2 A. 平台 ↔ Executor

- 平台记录了 `DISPATCHING` 但 `job_attempts.external_job_id` 为空且超过阈值（120s）→
  下发 `SYNC` 命令问一次（`job_attempts.sync_requested_at` 记录已问过，不重复问）。
- Executor 回答 `MISSING` 且该尝试从未拿到作业号 → 判定未提交 → 释放预占，
  尝试置 `FAILED(failure_category=RUNTIME_ERROR)`，任务按重试策略退避重试。
- Executor 回答 `MISSING` 且该尝试已有作业号 → 作业消失（被外部删除/节点故障）→
  置 `FAILED(failure_category=NODE_FAILURE)` → 按策略重试。
- **只有 Executor 明确回答"没有"才判失败**——"没回答"不能当失败的证据，
  集群失联时尤其不能（见 7.5）。

### 7.3 B. 平台 ↔ Slurm（经由 Executor 上报）

- Slurm 已 COMPLETED 而平台仍 SUBMITTED/RUNNING → 推进到 `COLLECTING` 并下发 `COLLECT` 命令。
- Slurm RUNNING → 平台推进到 `RUNNING`。
- Slurm FAILED → 写 `failure_category`（取上报明细里的值，缺省 `RUNTIME_ERROR`）并触发重试策略。
- Slurm TIMEOUT → `failure_category=TIMEOUT`，**不自动重试**（要调资源后由用户显式重试）。
- Slurm CANCELLED → 尝试置 `CANCELLED`；任务在 `CANCELLING` 则落 `CANCELLED`。

**重试策略**（`domain/job/retry_policy.py`，纯函数）：失败类别决定要不要重试、退避多久。
策略配置在 `application_versions.runtime_env.retry_policy`，模板的 `spec.retry_policy` 可覆盖。

| 失败类别 | 默认重试次数 | 退避基数 | 重算 |
|---|---|---|---|
| `NODE_FAILURE` | 2 | 60s | 是 |
| `RUNTIME_ERROR` / `UNKNOWN` | 1 | 60s | 是 |
| `NETWORK` / `ARCHIVE` / `PARSE` | 5 | 10s | **否**（只重试采集/解析） |
| `INPUT_ERROR` / `PARAM_ERROR` / `TIMEOUT` / `OOM` / `NOT_CONVERGED` | 0 | — | — |
| `CANCELLED` | 0 | — | — |

退避为指数退避（`base × 2^(n-1)`），封顶 5 分钟。重试额度用尽 → 任务落 `FAILED`；
额度未用尽 → 任务落 `RETRY_WAIT`，调度器退避到期后放回 `QUEUED`，**新建 Attempt，历史不覆盖**。

> 当前限制：`recompute=False` 的类别（归档/解析类）还没有"只重采不重算"的通道，
> 暂按终态处理并告警；该通道随 B7 的采集与解析一起落地。

### 7.4 C. 内部一致性

- `resource_reservations` 仍为 HELD/ACTIVE，但对应 Attempt 或任务已终态 → 释放（REC-06）。
- `jobs.status` 与最近 `job_events.to_status` 不一致 → 以事件流为准修正并告警（REC-10）。
- 长时间停留在 `COLLECTING`（默认 30min）→ 重新下发 COLLECT 命令，最多 3 次
  （`job_attempts.collect_retries`）；次数用尽 → 判定采集失败并告警（REC-09）。
- `outbox_events` PENDING 超过 5min → 告警（REC-12）。

### 7.5 关键原则：集群失联 ≠ 任务失败

集群 `SUSPECT` 时暂停新派发（硬过滤 `CLUSTER_UNHEALTHY`），但保留 `RUNNING` 任务状态
直到集群恢复或人工介入。判定集群失联的依据是心跳超时（默认 90s），
**不能反推任务失败**——Executor 的上报是独立通道，它报了才算。

### 7.6 相关接口与代码

| 接口 / 模块 | 说明 |
|---|---|
| `POST /api/v1/executor/attempts/{id}/status` | Executor 上报作业状态（对账数据来源） |
| `POST /api/v1/jobs/{id}/cancel` | 取消请求落库并下发 `CANCEL` 命令（REC-07） |
| `POST /api/v1/jobs/{id}/retry` | 重试失败任务，新 Attempt 保留历史（API-12） |
| `application/reconcile_service.py` | 三组对账的用例实现 |
| `infrastructure/messaging/outbox.py` | Outbox 发布器，失败指数退避（REC-01） |
| `infrastructure/messaging/consumer.py` | 幂等消费，去重表 `consumed_events`（REC-02） |
| `infrastructure/db/advisory_lock.py` | 协调器单活锁（REC-03） |
| `infrastructure/observability/alerts.py` | 告警出口与告警码（REC-10、REC-12） |


---

## 8. 结果解析与科学有效性

解析器注册表：`application_versions.parser_key` → `src/mtcasp/parsers/{key}/v{n}.py`。
注册表按 `key + 版本号` 精确查找；只给 key 时取**最新版**（版本号按数字比较，
`v10` 比 `v2` 新）。**版本缺失明确报错**——静默退回别的版本只会产出看似正常、
实则无意义的结果。

**产物就绪事件**：Executor 的采集命令回执成功 → 平台发 `artifact.ready` 事件
（`outbox_events`，与业务写同事务）→ Worker 消费后解析。解析放在 Worker 而不是 API
进程里——解析可能很慢（产物大、规则多），不能占着请求的连接。

**按分区消费**（RUN-13）：分区键 = `aggregate_type:aggregate_id`（即任务 ID）。
同一任务的事件进同一分区，一次只处理该分区最老的一条，别的分区并行；
发布时再拿分区 advisory lock（键用 blake2b 派生，跨实例一致），
别的实例看到锁被占就跳过这个分区。因此同一任务的状态迁移不会并发发生——
状态机不会看到互相矛盾的中间态。

流程（Worker）：

```
1. 检查退出码与输出完整性（output_spec 中必需产物是否存在、size>0）
2. 调用版本化解析器 → 抽取指标 + 单位 + 计算状态
3. 规则判定（由算法团队定义的 rules JSON）：
     {"required": ["energy_per_atom"],
      "rules": [{"metric":"energy_per_atom","op":"<","value":-3.0,"unit":"eV"}],
      "convergence": {"field":"scf_iterations","max":100,"converged_field":"converged"}}
4. 判定：CONVERGED / NOT_CONVERGED / INVALID / UNKNOWN
5. 写 result_summaries + 归档产物
```

**规则的来源优先级**：模板 `spec.rules` 覆盖软件版本 `output_spec.rules`——
同一个软件在不同课题组里可能有不同的收敛判据，模板更贴近具体业务。

**单位对不上判不出来**：规则要求 `eV` 而指标是 `Hartree` 时，判定结果是 `UNKNOWN`
而不是"规则没过"——数值根本没法比。缺必需指标同样是 `UNKNOWN`：
**没判出来不等于合法**，绝不默认放行。

区分五层成功：

| 层次 | 判定 |
| --- | --- |
| 进程成功 | exit_code == 0 |
| 计算正常结束 | Slurm COMPLETED |
| 数值收敛 | 解析器读到收敛标志 |
| 科学有效 | 规则集通过 |
| 解析成功 | 指标抽取无异常 |

任一层失败 → Job 不得进入 `SUCCEEDED`。**解析失败只重试解析**（幂等重写 `result_summaries`），不重算。

---

## 9. 资源计量

### 9.1 计算类用量（流量）

- 主数据源：Slurm `sacct`（`JobID` + `State` + `AllocCPUS` + `AllocTRES` + `Elapsed` + `MaxRSS`）。
  Executor 在采集命令里跑 `sacct -X -j <作业号>`（作业总量口径），
  解析成每作业一条记账，经 `POST /api/v1/executor/attempts/{id}/usage` 回传平台。
  **只取主作业行**——`.batch` / `.extern` 是调度开销，单独计一份等于重复收费。
- 去重：`usage_records UNIQUE(attempt_id, external_ref)`；`external_ref` 用调度器给的作业号。
- 公式：
  - `core_hours = AllocCPUS × ElapsedHours`
  - `gpu_hours = AllocTRES 中 gpu 数 × ElapsedHours`
  - `mem_gb_hours = MaxRSS(GB) × ElapsedHours`
- 失败、取消、重试尝试**全额计入**（已占用资源），除非模板标记 `no_charge_on_failure`（默认不标记）。
  免计费只对**失败的尝试**生效，成功的那次照样计。
- 周期配额按 `usage_records.status='CHARGED'` 聚合，与 `tenant_quotas.period_start/end` 对齐。
- 平台估算值（`source=PLATFORM_ESTIMATE`）仅在 sacct 不可得时兜底，并在管理后台标记数据质量。
  **两份不重复记**：调度器记账已经记过的尝试，平台估算就跳过——否则等于重复计费。

### 9.2 存储用量（存量）

存储与计算的口径不同：计算是**流量**（用多少核时），存储是**存量**（占多少空间）。
因此存储不记在 `usage_records`（那是按 Attempt 记的流量表），而是按月快照计量，
快照表定义见 §2.7 的 `storage_usage_snapshots`。

- 口径：`storage_gb_months = 期末占用字节数 ÷ 1GB`；配额按"当期峰值"判定，避免月中清理导致月末账面低于实际。
- 计量方式：每日由 Reconciler 扫 `artifacts` 聚合（按 `retention_class` 与 `expires_at` 排除待清理项），写当日快照；**一天只跑一次**（快照是日粒度的，每次对账都重扫一遍产物是白烧数据库）；月末固化该月峰值。
- 计入 `usage_records` 的对应字段：`storage_gb_days`（当日快照占用 × 1 天），使账单与用量明细在同一条流水上聚合；快照表是权威，流水是派生。
- `tenant_quotas.max_storage_mb` 校验的是**当前实时占用**（快照表最新一期），不是周期累计。

### 9.3 一致性校验与差异修复

- 每次用量上报时顺带比对平台估算值与 sacct 记账，差异 >2% 告警。
  **平台侧没有可比数据时不告警**——没起止时间就估不出核时，这时候报"差异 100%"是假警报。
- 差异修复遵循**不可改历史、只做冲正**的原则：
  1. 定位差异区间（按 `attempt_id` 与 `external_ref`）；
  2. 标记可疑记录 `status='VOID'`（不删除）；
  3. 写入修正记录（新 `usage_record`，`source='PLATFORM_ESTIMATE'` 并标注修正原因），与原记录成对出现在明细中；
  4. 修正操作写 `audit_logs`，由租户管理员审批。
- 已出账（`status='BILLED'`）的记录**不可作废**，只能在下期冲正——保证账单可复现。

### 9.4 成本估算与单价表

计量回答"用了多少"，**计价**回答"值多少钱"。两者必须分开建模：用量是不可变事实，
单价会随时间、随租户协议变化，因此单价进独立的表并带生效期，用量与单价在查询时相乘。
表结构见 §2.7 的 `price_books` / `price_items`。

- **匹配顺序**：资源池级 → 租户级 → 全局（越具体越优先）；同级取 `effective_from` 最新且在生效期内的一本。
  匹配结果与生效期一并记录到计算结果，保证同一份用量在任何时间重算都得到相同金额（价格可回溯）。
  找不到生效中的价簿就是**没有价**——不拿 0 冒充免费。
- **计算式**：`cost = Σ(用量 × unit_price)`，`min_charge` 在单个 job 维度生效（不足起步量按起步量计）。
- MVP 只输出**内部成本估算**（供科研经费复盘与配额换算），不出账单、不做商业结算。
  但数据结构先立起来：后续要做结算时，只需增加账单实体与账期冻结，不需要重构用量与价格。
- 成本查询与用量查询共用同一时间窗与过滤条件，保证"用量明细"与"成本明细"逐条对得上。

---

## 10. 消息与最终一致性

- Transactional Outbox：业务写与 `outbox_events` 同事务提交；独立发布器（Scheduler 进程内的一个线程，或单独 `outbox` 进程）扫描 PENDING 发 RabbitMQ，成功标 PUBLISHED，失败按指数退避重试（`attempts` 计数 + `available_at`）。
- 消费语义：**至少一次**。幂等靠：
  - 事件 ID 去重表 `processed_events(event_id PK, processed_at)`；
  - 状态机只接受合法迁移（重复投递不改变结果）；
  - `job_attempts` 唯一约束 `(job_id, attempt_number)`；
  - 乐观锁 `version`。
- 消息仅用于**唤醒**（"有新任务待调度"、"有作业状态变化"），任何消费者都必须能通过读库重新得到真实状态；禁止把消息内容当作事实来源。
- 跨 PostgreSQL 与 Slurm **不承诺分布式 Exactly Once**，一致性由 Reconciler 兜底。

---

## 11. 鉴权、隔离与安全

- 认证：OIDC / LDAP 登录后签发 JWT（15 min）+ Refresh Token；Executor 用独立静态 token（哈希存储、可轮换、绑定集群 IP 白名单）。
- 授权：每个查询入口必须经过 `TenantContext` + `require_project_role(...)` 依赖；平台管理员访问科研数据需 `admin_data_grants` 且每次访问写 `audit_logs`（result=DENY 也记录）。
- 文件访问：Artifact 下载走预签名 URL，签名有效期 ≤ 15 min，且 URL 由服务端按权限检查后才签发；跨租户引用在服务层硬拒。
- 禁止：任意路径访问（工作目录由平台生成并校验前缀）、普通用户提交任意脚本（只允许模板渲染）、未授权软件执行。
- 传输：内网 TLS；对象存储服务端加密 + 私有桶。
- 审计：任务提交/取消/重试、文件下载、配额变更、模板发布、平台管理员数据访问，全部落 `audit_logs`。

---

## 12. 可观测性

**指标（Prometheus）**——统一 `mtcasp_` 前缀，定义在 `infrastructure/observability/metrics.py`，由 `GET /metrics` 暴露。

| 指标 | 类型 | 标签 | 用途 |
| --- | --- | --- | --- |
| `mtcasp_api_request_duration_seconds` | Histogram | `method, path, status` | API 延迟（`path` 用路由模板而非真实路径，避免高基数） |
| `mtcasp_scheduler_queue_depth` | Gauge | — | 排队中的任务数 |
| `mtcasp_scheduler_dispatch_total` | Counter | `result` | 派发结果 |
| `mtcasp_scheduler_wait_seconds` | Histogram | — | 任务从排队到被派发的等待时长 |
| `mtcasp_scheduler_tick_seconds` | Histogram | — | 单轮调度耗时 |
| `mtcasp_job_status_total` | Counter | `status` | 任务状态流转 |
| `mtcasp_cluster_heartbeat_age_seconds` | Gauge | `cluster` | 集群健康 |
| `mtcasp_artifact_archive_total` | Counter | `result` | 归档结果（校验和不符单独计） |
| `mtcasp_usage_metering_deviation_ratio` | Gauge | — | 计量一致性 |
| `mtcasp_executor_command_latency_seconds` | Histogram | `type` | Executor 指令从下发到回执的时延 |
| `mtcasp_storage_usage_ratio` | Gauge | `tenant, project` | 存储占用占配额的比例 |
| `mtcasp_batch_shards_total` | Counter | `result` | 批次分片生成结果 |

**看板与告警**：`deploy/observability/dashboards/mtcasp-overview.json`
（Grafana 看板：API / 调度 / 集群 / 归档与计量四组面板）、
`deploy/observability/alerts.yml`（Prometheus 告警规则 8 条）。

**追踪**：W3C Trace Context。请求进来时取 `traceparent` 头（没有就新开一条），
trace id 绑进结构化日志上下文，响应头回传；平台把 `traceparent` 放进 Executor 命令载荷，
Executor 执行命令与回传状态时带上——链路因此从
`request → job → attempt → dispatch → slurm → artifact` 串得起来。
当前不依赖 OpenTelemetry SDK（自行解析与拼装，格式与 OpenTelemetry 一致）；
接入 SDK 后只需把 span 换成真正的 span，传递路径不用动。

**日志**：结构化 JSON，含 `request_id/job_id/attempt_id/tenant_id/trace_id`。禁止打印参数明文中的敏感字段与密码。

**告警**：集群离线、调度积压 > N 分钟、派发失败率突增、对象存储不足、失败率突增、归档失败率、计量偏差超阈值。

---

## 13. 部署与高可用

**当前阶段（前期）**：单实例 Docker Compose 部署 —— Postgres + 控制平面四进程（同镜像、单副本）。
不引入 Kubernetes 编排，不建设 CD 发布流水线（镜像构建推送、版本打标、部署编排均暂缓）。
本节下方的多副本与 K8s 形态是**后续扩容目标**，当前不实施；扩容触发条件与迁移路径见 §10 与 README 的 ADR-4。

目标形态（多副本 / 私有化客户场景）：

| 组件 | 副本 | 说明 |
| --- | --- | --- |
| api | 2+ | 无状态，Nginx/Ingress 负载均衡 |
| scheduler | 2+ | 通过 SKIP LOCKED 并行工作；建议 ≤4，过多会加剧行锁争用 |
| worker | 2+ | 按队列分区消费 |
| reconciler | 1（主备 + 分布式锁） | 使用 PG advisory lock 保证单活 |
| executor | 每集群 1（+ 守护重启） | systemd `Restart=always` |
| PostgreSQL | 主备 + WAL 归档 | 定期全备 + PITR |
| RabbitMQ | 镜像队列 | 允许重投 |
| MinIO/S3 | 多副本 | 版本管理 + 跨机架冗余 |

**暂缓项（本期不做）**

| 项 | 状态 | 触发条件 |
| --- | --- | --- |
| Kubernetes 编排（manifests / HPA / PDB / NetworkPolicy） | 暂缓 | 需要多副本或跨机房部署时 |
| CD 发布流水线（镜像构建推送、版本打标、部署编排、迁移自动执行） | 暂缓 | 交付节奏稳定后 |
| Ingress / TLS 证书自动续期 | 暂缓 | 对外暴露域名时 |
| 跨地域多活 | 暂缓 | 明确有多机房诉求时 |

暂缓不等于取消：当前 Compose 结构按"同镜像、不同启动命令"组织，多副本化时只需在 Compose
里加副本数或换成编排系统，**不需要拆分代码或重构进程模型**。

关键点：
- Scheduler / Worker / Reconciler 无状态，崩溃重启不丢任务（事实在库里）。
- Executor 提交记录本地持久化（SQLite），进程崩溃后可恢复"已提交未回执"的作业。
- 数据库恢复演练：季度级 PITR 演练 + 一致性校验脚本。
- 对象存储：跨租户桶前缀隔离 + 生命周期规则按 `retention_class` 清理。

---

## 14. 测试策略

**单元（无 mock，纯 domain）**
- 状态机：全部合法/非法迁移用例。
- 配额聚合、评分函数、模板 schema 校验、参数渲染转义。
- Slurm 输出解析（sacct/squeue/sinfo 样本固化为 fixture）。
- 解析器：各软件解析与规则判定。
- 权限求值：课题组组长 / 组员 / 项目成员 / 跨组共享 四条路径的能力集合断言。
- 单价匹配：租户级 > 池级 > 全局的优先级；生效期边界（生效前/生效后取不同价簿）。

**集成（testcontainers 起 PG + Rabbit + MinIO）**
- 事务边界：预占与配额同事务（并发 20 线程提交，断言不超卖）。
- Outbox → 消息 → 消费幂等（重复投递 3 次，结果一致）。
- 乐观锁并发更新冲突。
- 幂等键：同键同请求返回原 job；同键异请求返回 409。
- 游标分页稳定性。
- 检索：元数据过滤与文件名模糊命中正确，且检索结果不越租户（注入跨租户 id 断言为空）。
- 存储快照：按 `retention_class` 排除项后聚合字节数正确；月末峰值固化正确。
- 计量冲正：作废原记录 + 写修正记录成对出现，历史不被改写。

**契约（cluster-executor 与平台）**
- Executor 协议：命令下发/ack/失败重试、预签名上传、状态上报。
- 用 OpenAPI 生成 mock server 做双向契约测试。

**端到端（docker-compose + 假 Slurm）**
- 完整闭环：提交 → 派发 → Executor 模拟执行 → 回传 → 解析 → 归档 → 计量 → 释放预占。
- 故障注入：API 重启、Scheduler 重启、Executor 重启、回执丢失、消息重复、集群断网、节点故障、归档失败、取消与完成竞争。
- 隔离测试：跨租户访问 job/文件、越权取消、未授权软件、配额绕过、跨课题组越权访问项目与文件。

**性能**
- 10 万 job 数据量下的查询 P95、1000 并发的提交 P95、队列积压恢复速度。
- 10 万 artifact 下的检索 P95（GIN 索引生效验证，`EXPLAIN` 不走全表扫描）。

---

## 15. 后端交付顺序（与前端并行但先后端可跑通）

| 里程碑 | 内容 | 完成标志 |
| --- | --- | --- |
| B1 | 工程骨架、配置、日志、DB 迁移、鉴权、租户/项目/RBAC | curl 可创建租户与项目 |
| B2 | 领域模型、状态机、Job 持久化、幂等提交 API | 提交返回 202 + Job ID |
| B3 | 模板/软件注册表、参数校验、资源校验 | 非法参数被 400 拒绝 |
| B4 | Cluster Executor + Slurm 适配（假集群可跑）+ 派发 | 状态能从 CREATED 走到 SUCCEEDED |
| B5 | Reconciler、取消、重试、故障注入通过 | 断网/重启不丢任务 |
| B6 | 配额、预占、评分、公平性、批次 | 多租户并发不超卖 |
| B7 | Artifact 归档、解析器、结果结构化、计量 | 计量与 sacct 差异 ≤2% |
| B8 | 管理后台 API、审计、可观测性、压测 | 指标看板与告警就绪 |

---

## 16. 后端风险与对策

| 风险 | 影响 | 对策 |
| --- | --- | --- |
| Slurm 会计数据延迟（sacct 异步落库） | 计量滞后、末次任务漏计 | 计量延迟 5 min 落账；Reconciler 定期回补最近 24h |
| 集群网络策略不允许入站 | Executor 无法被调用 | Executor 出站长轮询 + 数据库命令队列（已设计） |
| 无 SlurmDBD | 无历史计量 | Executor 定期导出 sacct 回传；否则用 PLATFORM_ESTIMATE 并标记质量 |
| 模板参数注入 | 命令注入 | 仅模板定义 flag，值走 `--flag=value` + 严格转义；审计模板发布 |
| 商业软件许可 | 违规使用 | 授权表 + 派发前硬过滤 + 审计 |
| 多调度器超卖 | 配额击穿 | 配额行 `FOR UPDATE` + 预占同事务（已设计） |
| 大量 Job 查询慢 | P95 超标 | 复合索引 + 按项目分区（后续按 created_at 分区） |
| 解析器随软件版本漂移 | 结果不可复现 | 解析器版本化，result_summaries 记录 parser_version |
