# 前端设计方案

前端在**后端 API 契约稳定后**启动开发。所有页面围绕一条主线：创建计算任务 → 观察执行 → 取回结果 → 核算资源。

---

## 1. 技术选型

| 项 | 选型 | 理由 |
| --- | --- | --- |
| 框架 | React 18 + TypeScript 5.5（strict） | — |
| 构建 | Vite 5 | 快、配置简单 |
| 路由 | React Router 6 (data router) | 嵌套路由 + loader 权限守卫 |
| UI 组件 | Ant Design 5 | 科研/管理后台以表格、表单、抽屉为主，AntD 覆盖度高，自带中文与 a11y |
| 服务端状态 | TanStack Query v5 | 任务列表/详情/配额等缓存与轮询策略统一管理 |
| 客户端状态 | Zustand | 仅存向导草稿、UI 偏好（列宽、密度） |
| 表单 | AntD Form + zod | zod 与后端 JSON Schema 校验对齐 |
| 图表 | ECharts 5 (echarts-for-react) | 用量趋势、队列分布 |
| 日志查看 | 自研虚拟滚动日志组件（@tanstack/react-virtual） | 10 万行日志不卡 |
| 请求 | fetch 封装 + openapi-typescript | 类型由 OpenAPI 自动生成，杜绝手写漂移 |
| 测试 | Vitest + React Testing Library + Playwright | 单测 + E2E |
| 状态可视化 | MSW (mock) | 后端未就绪时前端可独立开发 |
| 代码规范 | ESLint + Prettier + husky + lint-staged | — |

**前后端联调方式**：后端提供 `/api/v1/openapi.json`，前端用 `openapi-typescript` 生成 `src/api/schema.d.ts`，接口变更即类型报错。

**构建产物**：静态资源由 Nginx 托管，`/api` 反代到 API 服务；`vite` dev server 用 proxy 指向本地后端。

---

## 2. 工程结构

```
frontend/
├── src/
│   ├── main.tsx
│   ├── app/
│   │   ├── App.tsx
│   │   ├── router.tsx            # 路由表 + 守卫
│   │   ├── providers.tsx         # QueryClient / Theme / Auth / Config
│   │   └── layouts/
│   │       ├── PortalLayout.tsx   # 科研门户布局
│   │       ├── AdminLayout.tsx    # 管理后台布局
│   │       └── AuthLayout.tsx
│   ├── api/
│   │   ├── client.ts             # fetch 封装、错误归一、request_id 透传
│   │   ├── schema.d.ts           # openapi-typescript 生成，禁止手改
│   │   ├── jobs.ts  projects.ts  batches.ts  quotas.ts  usage.ts
│   │   ├── applications.ts  templates.ts  admin.ts  auth.ts
│   │   └── hooks/                # TanStack Query hooks（useJobs, useJobDetail...）
│   ├── features/                 # 按业务能力切分，页面复用组件
│   │   ├── auth/                 # 登录、SSO 回调、令牌刷新
│   │   ├── projects/
│   │   ├── job-create/           # 任务创建向导（5 步）
│   │   ├── job-center/           # 任务列表 + 详情
│   │   ├── batch/                # 批量计算
│   │   ├── catalog/              # 软件与模板浏览
│   │   ├── usage/                # 用量统计
│   │   └── admin/                # 租户/成员/集群/资源池/配额/模板/审计
│   ├── components/               # 通用组件
│   │   ├── common/               # PageHeader, EmptyState, StatusTag, ErrorBoundary
│   │   ├── charts/               # 折线/柱状/饼图封装
│   │   ├── files/                # 文件上传、Artifact 列表、下载
│   │   └── log/                  # LogViewer（虚拟滚动 + 搜索 + 跟随）
│   ├── types/                    # 业务枚举、联合类型（与后端枚举一一对应）
│   ├── hooks/                    # useAuth, useTenant, usePermissions, usePolling
│   ├── styles/                   # 全局样式、主题变量、密度变量
│   ├── constants/                # 状态色表、状态中文名、映射
│   └── mocks/                    # MSW handlers + fixtures
├── tests/
│   ├── unit/  e2e/
├── public/
├── .env.example
├── vite.config.ts
└── package.json
```

---

## 3. 路由与权限

### 3.1 路由表

**认证**

| 路径 | 说明 |
| --- | --- |
| `/login` | 账号密码 / OIDC 跳转 |
| `/sso/callback` | OIDC 回调 |

**科研门户**（`PortalLayout`）

| 路径 | 页面 | 所需权限 |
| --- | --- | --- |
| `/` | 工作台 | 登录 |
| `/projects` | 项目管理 | 登录 |
| `/projects/:projectId` | 项目概览（任务/文件/用量） | 项目成员 |
| `/projects/:projectId/settings` | 项目设置与成员 | PROJECT_ADMIN |
| `/catalog` | 软件管理 | 登录 |
| `/catalog/applications/:appId` | 软件详情与版本 | 登录 |
| `/jobs` | 作业管理 | 登录 |
| `/jobs/new` | 创建作业向导 | RESEARCHER+ |
| `/jobs/:jobId` | 作业详情 | 作业所属项目成员 |
| `/workflows` | 工作流引擎（列表） | job.submit |
| `/workflows/new` | 工作流编排向导 | job.submit |
| `/workflows/:workflowId` | 工作流详情（步骤依赖图） | 项目成员 |
| `/batches` | 批次列表 | 登录 |
| `/batches/new` | 创建批次 | RESEARCHER+ |
| `/batches/:batchId` | 批次详情 | 项目成员 |
| `/usage` | 用量统计（含成本估算） | 登录 |
| `/files` | 文件管理（目录树、上传下载） | file.read |
| `/artifacts` | 数据管理（产物检索） | file.read |
| `/knowledge` | 知识库列表 | knowledge.read |
| `/knowledge/:kbId` | 知识库详情（文档、检索） | knowledge.read |
| `/sessions` | 交互式会话列表 | session.read |
| `/sessions/:sessionId` | 会话详情（SSH 接入、Web 终端） | session.read |

**管理后台**（`AdminLayout`，前缀 `/admin`）

| 路径 | 页面 | 所需权限 |
| --- | --- | --- |
| `/admin/tenants` | 租户管理 | PLATFORM_ADMIN |
| `/admin/tenants/:tenantId` | 租户详情（成员、配额、授权） | PLATFORM_ADMIN |
| `/admin/clusters` | 集群管理（心跳、队列压力、可用软件） | PLATFORM_ADMIN |
| `/admin/resource-pools` | 资源池管理（分区与容量） | PLATFORM_ADMIN |
| `/admin/quotas` | 配额管理 | PLATFORM_ADMIN |
| `/admin/price-books` | 单价簿管理 | PLATFORM_ADMIN |
| `/admin/applications` | 软件注册表 | PLATFORM_ADMIN |
| `/admin/templates` | 模板版本管理 | PLATFORM_ADMIN |
| `/admin/jobs` | 全局任务监控 | PLATFORM_ADMIN |
| `/admin/usage` | 全局计量 | PLATFORM_ADMIN |
| `/admin/audit` | 审计日志 | PLATFORM_ADMIN |
| `/admin/users` | 用户管理（增删改、租户身份分配、重置密码） | PLATFORM_ADMIN |
| `/admin/groups` | 课题组列表 | group.manage |
| `/admin/groups/:groupId` | 课题组详情（组员、项目） | 组员 / TENANT_ADMIN |
| `/admin/permissions` | 权限管理（角色 × 能力速查、成员分布） | group.manage |

**"组织与权限"整组放在管理后台**——管人和授权是同一件事的两面，
门户只留"用平台干活"的部分。守卫逐路由挂：平台级页面要平台管理员，
课题组与权限管理按能力放行（租户管理员管自己租户的课题组）。

### 3.2 守卫逻辑

三级守卫，顺序执行：

1. **认证守卫**：无 token → `/login`，带 `redirect` 回跳。
2. **租户守卫**：URL 或 header 中的 `tenantId` 必须在用户 memberships 内；否则跳回默认租户并提示。
3. **角色守卫**：路由 `meta.requiredRole` 与当前用户在该租户的角色比对；平台级页面额外检查 `is_platform_admin`。无权限 → 403 页（不是重定向，避免掩盖问题）。

**数据层二次防护**：即使前端放行，后端仍独立校验。前端守卫只负责体验，不作为安全边界。

**租户切换**：顶栏下拉切换 `X-Tenant-Id`，切换后清空 QueryClient 缓存（`queryClient.clear()`）避免跨租户数据串台。

---

## 4. 关键页面设计

### 4.1 工作台（`/`）

**按"该先处理什么"排序**，不是把数据表罗列一遍：待处理的 → 在跑的 → 花了的。

- **页头四个入口**：新建作业、交互式会话、文件管理、知识库——工作台也是启动器，
  新用户不用先在菜单里找路。入口按能力显示（没有 `job.submit` 就不给"新建作业"）。
- **四张状态卡**：待处理（失败/等待重试，>0 时标红）、运行中的作业（含排队占比）、
  交互式会话（在跑的节点数）、剩余可提交并发。
- **需要处理**卡：失败或等待重试的作业，**失败原因直接摆出来**——
  只给一个"失败"标签，用户还得点进去才知道为什么；可重试的作业给"重试"按钮。
- **时长是最该有的信息**：排队多久、跑了多久、会话节点还剩多久。
  只看状态看不出"这个作业已经排了二十分钟"。页面上有时钟自己走，
  不靠用户刷新。
- **配额余量**：并发、内存、CPU 核数、GPU、周期核时五条进度条，
  上限为 0 表示不限（不画条）。
- **用量与成本**：近 30 天核时/GPU 时/存储占用 + 累计成本估算 + 各项目核时 Top 5。
  **两个口径不同要写清楚**——用量按时间窗，成本是按全部已记录用量算的累计值。
- **空状态引导**：什么都没有时给"建项目 → 传输入 → 提第一个作业"三步，
  别让空页面变成死路。

### 4.2 任务创建向导（`/jobs/new`）

五步向导（AntD `Steps` + 每步独立表单校验）。**向导草稿存 Zustand + localStorage**，刷新不丢失；切换模板时校验并提示草稿冲突。

**Step 1 — 选择项目**
- 项目下拉（仅显示用户有成员身份的项目），支持搜索。
- 未创建项目 → 内联弹窗创建，成功后自动选中。

**Step 2 — 选择软件与模板**
- 左侧软件目录（按 category 分组：DFT / MD / 结构优化 / 后处理），右侧版本列表。
- 选版本后加载模板；模板显示：参数项、默认资源范围（CPU 1–256 / 内存 4–1024 GB / 最长运行时间）、必需输入文件、预计产出。
- 不可用原因显式说明：`license_type=COMMERCIAL` 且租户未授权 → 按钮禁用 + tooltip"商业软件未授权，请联系租户管理员"。

**Step 3 — 参数与文件**
- 参数区由 `template_version.spec`（JSON Schema）动态渲染：
  - `type=number/integer` → `InputNumber`，带单位后缀；
  - `enum` → `Select`；
  - `boolean` → `Switch`；
  - `string` → `Input`；
  - 超出模板允许范围 → 字段级错误提示（同时保留后端 422 的错误映射）。
- 文件区：拖拽上传 → 先申请预签名直传（`POST /api/v1/files/upload-url`），前端直传对象存储后提交 `artifact_id`。
  - 上传前客户端算 sha256，与后端校验值比对（可选，字段大时跳过）。
  - 必填文件缺失 → 该步不可提交。
- 参数"从已有任务复制"入口：选历史任务 → 带出参数与文件引用。

**Step 4 — 资源规格**
- 滑块 + 数字输入联动：CPU 核数、内存 GB、GPU 数与类型、最长运行时间。
- 实时显示配额余量（`GET /api/v1/quotas`）：如"剩余可提交并发 3 / 6"，超限则禁用提交并标红。
- 大任务提示：预估等待时间 + 队列长度（"当前 CPU 队列 42 个任务，预计等待 ≥ 25 min"）。
- 高级项（默认折叠）：优先级、专属资源池选择、数据驻留要求。

**Step 5 — 确认提交**
- 汇总表：项目 / 软件版本 / 模板版本 / 关键参数 / 文件清单 / 资源规格 / 预计消耗。
- `Idempotency-Key` 由前端生成 UUID 存于草稿；网络重试复用同一 key，避免重复提交。
- 提交中禁用按钮；成功后跳 `/jobs/:jobId`，并 toast "任务已提交"。

**错误处理**：提交失败按错误码分流——`QUOTA_EXCEEDED` → 跳回 Step 4 并高亮；`TEMPLATE_INVALID` → 跳回 Step 3 并定位字段；`IDEMPOTENCY_KEY_CONFLICT` → 提示并提供"查看已有任务"链接。

### 4.3 任务中心（`/jobs`）

- 筛选区（可折叠）：项目、状态（多选）、软件、批次、集群、提交时间范围、名称关键字。
- 表格列：任务名、状态标签、软件/模板、项目、集群、优先级、排队时长、运行时长、核时、提交人、创建时间、操作。
- 状态标签色板（前后端一致的常量表）：
  `CREATED/VALIDATING` 灰、`QUEUED` 蓝、`DISPATCHING/SUBMITTED` 靛、`RUNNING` 绿（带脉冲动画）、`COLLECTING` 青、`SUCCEEDED` 绿实、`FAILED` 红、`CANCELLED/CANCELLING` 橙、`RETRY_WAIT/REJECTED` 紫/褐。
- 排序：默认按优先级 + 创建时间倒序；活跃任务（QUEUED/RUNNING）置顶分组。
- 实时性：对活跃任务用 `refetchInterval: 5000`（页面可见时），不可见时暂停。
- 行操作：查看、取消、重试、下载结果、复制链接。
- 批量操作（多选）：取消、导出 CSV。
- 空态与错误态分开设计；列表加载用骨架屏。

### 4.4 任务详情（`/jobs/:jobId`）

页头：任务名 + 状态标签 + 核心元信息（软件版本、模板版本、集群、Slurm JobID、优先级）+ 操作按钮（取消 / 重试 / 下载全部结果 / 复制 Job ID）。

**Tab 1 — 概览**
- 参数快照（只读 key-value，按模板分组）、输入文件清单（含 sha256）、资源规格、实际用量（核时/卡时/内存 GB·h）、时间戳（创建/排队/开始/结束）。
- 结果摘要卡：解析器给出的关键指标（值 + 单位 + 是否通过有效性规则），NOT_CONVERGED 用醒目提示。

**Tab 2 — 时间线**
- 数据源 `GET /jobs/{id}/events`。
- 左侧竖向时间线：状态迁移节点 + 事件（谁触发：用户/调度器/执行器/系统）、耗时区间（上一节点到本节点的时长）。
- 失败节点展开显示 `failure_category` + 详情。

**Tab 3 — 日志**
- 数据源 `GET /jobs/{id}/logs?attempt_id=&tail=`。
- LogViewer：虚拟滚动、关键字高亮、跳转到错误行、自动跟随尾部、下载完整日志。
- 多 Attempt 时用 Tabs 切换（Attempt 1 / Attempt 2 …），标注每次的结果。

**Tab 4 — 结果文件**
- Artifact 列表：文件名、类型、大小、sha256、创建时间、保留策略、下载。
- 目录树视图（按 output/ logs/ checkpoint/ 分组）。
- 下载走预签名 URL，前端不缓存内容。

**Tab 5 — 历史 Attempt**
- 表格：Attempt #、集群、Slurm JobID、状态、退出码、失败类别、提交/开始/结束时间、该次用量。
- 明确区分"本次尝试"与"任务整体结果"。

**Tab 6 — 用量**
- 本任务的计量明细与周期配额消耗。

### 4.5 批量计算（`/batches/new` 与详情）

**创建**
- 选择项目 → 模板 → 参数来源三种模式：
  1. **参数网格**：结构化字段（每个维度一行 key + 值列表），自动生成笛卡尔积；
  2. **上传参数文件**：CSV/JSONL，每行一组参数；
  3. **结构集合**：上传多个结构文件（如 100 个 POSCAR），逐个跑同一套参数。
- 预览：生成总数、参数组数表格（前 20 行）、估算核时。
- 并发上限设置（受租户/批次/资源池余量约束，超出显示原因）。
- 可选"预算上限"（周期核时）与"高成本批次需审批"开关（后端返回 `requires_approval` 时，页面显示"等待管理员审批"并提供审批入口）。

**详情**
- 顶部：总数 / 成功 / 失败 / 运行中 / 等待中 五个计数卡 + 进度条 + 失败率。
- 分片状态分布（横向堆叠条 + 图例）。
- 任务表（复用任务中心表格，增加"参数索引"列）。
- 操作：取消全部、重试失败项、按失败原因导出 CSV、下载成功结果汇总（打包为 zip）。

### 4.6 软件目录（`/catalog`）

- 分类筛选 + 搜索；卡片列表显示软件名、类别、厂商、许可类型、可用版本数、是否租户已授权。
- 详情页：版本列表（含运行环境、镜像摘要、资源范围）、可用的模板列表、输出规范说明、"用此模板新建任务"入口。

### 4.7 用量统计（`/usage`）

- 时间范围选择（今日/本周/本月/自定义）、项目筛选、分组维度（项目 / 软件 / 集群 / 用户）。
- 指标卡：核时、GPU 卡时、内存 GB·小时、存储 GB·天、任务数、失败率。
- 图表：用量趋势折线（按天/小时）、项目占比饼图、Top10 软件柱状图。
- 表格：按维度展开的明细，支持导出 CSV。
- **成本视图**：按同一时间窗展示成本估算（`GET /api/v1/costs/estimate`），与用量逐条对应——同一行同时显示核时与金额，避免两个页面数字对不上。
- 存储卡片：当前占用与配额（来自最新快照），标注统计口径是"当期峰值"。
- 平台管理员在 `/admin/usage` 额外看到租户维度对比与"平台估算 vs sacct"数据质量标记。

### 4.8 科研数据检索（`/artifacts`）

- 左侧筛选：项目、文件类型（输入/输出/日志/结果）、时间范围。
- 元数据过滤区（由后端 `metadata` schema 驱动，动态渲染）：材料体系、成分、计算类型、关键参数、标签。过滤条件以 chip 形式展示，可一键清除。
- 关键字搜索框：文件名模糊匹配（后端 trigram 索引）。
- 结果表格：文件名、类型、大小、所属任务、项目、创建时间、保留策略、下载。
- 批量选择 → 批量下载（后端逐条校验权限后返回 URL 列表，个别无权限的条目单独标注原因）。
- 结果为空时区分"无数据"与"筛选无命中"，并提供"清除筛选"入口。
- 详情抽屉：元数据全量展示、校验和、关联任务与 Attempt 链路。

### 4.9 课题组管理（`/admin/groups`）

- 课题组列表（名称、组长、组员数、项目数、状态），租户管理员可创建/编辑。
- 课题组详情：组员与角色（组长/组员）、本组项目列表（按 `projects.group_id` 归属）。
- 项目详情页增加"共享访问"面板：把项目授权给其他课题组（只读/可写），可撤销。
- 权限展示统一由后端 `/api/v1/auth/me` 下发的能力集合驱动，前端不自行推断课题组规则。

### 4.10 登录页（`/login`）

- **分屏布局**：左栏品牌区（标题、能力介绍），右栏表单区；窄屏下品牌区收起。
- **三个身份入口**：平台管理员 / 租户管理员 / 租户操作员，用 `Segmented` 切换。入口不是装饰——`login_as` 送到后端，后端校验账号确实持有该身份，不匹配直接拒绝。
- **演示账号一键直登**（仅开发环境）：`VITE_DEMO_ACCOUNTS=true` 时动态 `import('./demoAccounts')` 拉取演示账号列表，登录页渲染可点击条目，点击即切入口、填表并提交。**演示口令单独成块且动态加载，生产构建不设该变量即不进产物**。

### 4.11 管理后台
- **租户管理**：列表（名称、状态、成员数、配额使用率）、创建/编辑、成员管理与角色调整、平台管理员数据授权（`admin_data_grants`，带有效期）。
- **集群与节点**：集群卡片（状态灯、最后心跳、Executor 版本）、资源池表（partition、类型、GPU 型号、容量、租户白名单）、资源快照曲线。
- **配额**：按租户设置上限（并发任务、CPU、GPU、内存、存储、周期核时），支持调整历史（写入审计）。
- **单价管理**：单价簿列表（作用域、币种、生效期、状态），新建单价簿并录入条目；已激活的价簿只读，修改需新建版本。
- **软件注册表**：新建软件、发布版本（输入 Schema 编辑器：JSON Schema 表单化）、绑定解析器、授权设置。
- **模板管理**：基于应用版本创建模板、版本发布、参数范围与资源策略编辑、停用旧版本。
- **全局任务监控**：跨租户任务列表，可按集群/状态筛选；平台管理员查看科研数据受 `admin_data_grants` 约束，未授权时列表脱敏（不展示参数与文件名，只展示状态与用量）。
- **审计日志**：时间、操作者、动作、资源、结果筛选，详情抽屉展示完整 JSON。
- **用户管理**：平台级的用户目录——列表（邮箱、显示名、租户身份、平台管理员标记、状态），按邮箱/姓名搜索、按租户筛选；新建/编辑/删除用户，分配租户身份（租户 + 角色），重置密码。**租户身份整组替换而非追加**——编辑框里给的是"最终的身份列表"，后端据此对齐。

### 4.12 文件管理（`/files`）

**按云盘的样式做**——文件管理器的心智模型是"一格一格看"，
不是"表格里查字段"。用户想的是"我的文件长什么样"。

- **大图标 + 文件名 + 勾选框**：文件夹图标用 CSS 画（图标字体拼不出那个形状），
  文件是带几行字的纸页。蓝色是"目录"的语义色，暗色主题下也不变。
- **两种视图**：列表视图（云盘的列表样式）与网格视图（云盘的网格样式），
  右上角一个开关切换。
- **表头可排序**：文件名、大小、修改时间三列都能点，排序箭头紧跟列名。
  表头与行的列宽必须对齐——对不齐看数就得自己换算。
- **表头右侧给总数**（"已全部加载，共 N 个"）——一次拉一整层，
  说清楚是"全部"而不是"一页"。
- **单击选中、双击打开**：目录双击进入，文件双击下载。
  下载是有副作用的动作，单击就下载容易误伤（想选中结果下错了）。
- **批量操作**：勾选后出现批量条，可批量下载（逐个取限时地址，错开触发，
  避免浏览器当成弹窗拦掉）与批量删除。
- **单项操作收在 ⋮ 菜单里**：下载、重命名、删除。
- 左侧目录树逐层懒加载；**树里只放目录**——文件不是目录，混进去点开是空的。
- 项目选择器放在页头——**文件属于项目**（数据边界是项目），
  换一个项目就是换一棵树。
- 目录与文件同表（`project_files`），目录靠 `parent_id` 自引用形成树；
  前端不自己拼路径，路径由后端按父链算出来。
- 上传走 multipart 直传平台（单文件上限 100MB），下载走后端签发的限时 URL，
  前端拿到 URL 再触发浏览器下载。
- 重名由后端唯一索引挡（409），前端把后端消息原样透出，不做本地猜测。
- **窄屏下目录树与大小/时间列让位**：树固定 220px，手机上内容区只剩一百多像素，
  文件名会被挤到换行；面包屑本来就能往上走。

### 4.13 知识库（`/knowledge`）

**知识库用卡片墙，不用表格**——它通常只有几个，用户找的是"哪个库装了什么"，
不是"哪一列是什么"。一张带封面的卡片一眼就分得清。

- **封面按标识定色**：同一个库每次进来颜色都一样，扫一眼就知道自己在哪个库里。
  色相由标识哈希决定（固定六色板内取），不随排序变化，也不给每个库单独配色。
- 卡片上有名称、描述、文档数与状态；**操作收在 ⋮ 菜单里**（进入、编辑、归档、删除）。
- **归档而不是删除**：归档后不再出现在常用列表里，文档仍保留。
- 标识建好后不能改——它已经出现在对象键与文档路径里，改了会让老文档对不上。

**详情页分三块**：信息卡（名称、标识、状态、描述、文档数与切片数、重命名与归档）、
检索结果、文档清单。

- **检索结果单独一栏**：命中的是正文片段，跟文档清单混在一张表里看不出命中在哪。
  片段里的关键词用 `<mark>` 标出来——**不用 `dangerouslySetInnerHTML`**，
  搜索词是用户输入的，插进 HTML 就是注入口。
- 点一条命中直接打开该文档的**切片抽屉**：检索是按块算的，
  用户得能看见"这份文档被切成了什么"，否则命中位置是一片黑。
- **文档清单用云盘式的条目**：图标加标题，比五列表格好认；
  来源、大小、切片数分列，窄屏下只留标题与操作。
- 切片由后端按句边界切成约 400 字一块；**一个字符都不能丢**——
  块之间按句边界拼，长句宁可切两半也不能把内容吞掉。
- 上传限 txt/md（纯文本）：二进制文档的解析要走专门的流水线，不在知识库这一层做。
- 检索是关键词匹配，不引入向量库：中文按子串命中，命中词越多排得越前。

### 4.14 交互式会话（`/sessions`）

- 会话列表（名称、状态、项目、资源规格、时限、创建时间），新建 Modal
  选项目、镜像、CPU/内存与时限分钟。
- 详情页三块：
  1. **状态卡**：状态、节点名、到期时间与**倒计时**（每秒刷新，时限到了自动回收）；
  2. **SSH 接入卡**：主机、端口、用户名、口令，各带复制按钮；
     凭据从独立的 `/access` 接口取，**不塞进列表与详情响应**；
  3. **操作区**：命令执行面板（输入命令 → 看到 stdout/stderr/退出码/耗时）
     与 Web 终端（原生 WebSocket + `<pre>` 显示输出，不引入终端渲染库）。
- Web 终端只认会话口令，**口令过期即断连**；释放会话后终端立即关闭。
- **远程桌面（VNC/桌面环境）本期不做**——需要带 X11 的镜像与 guacamole 类代理，
  先把 SSH 与 Web 终端做扎实。

---

## 5. 状态管理与数据获取

### 5.1 TanStack Query 约定

```ts
// 统一 key 前缀，租户切换时整体失效
const keys = {
  jobs:      (p?: JobQuery) => ['jobs', tenantId, p],
  job:       (id: string) => ['job', tenantId, id],
  jobEvents: (id: string) => ['job-events', tenantId, id],
  jobLogs:   (id: string, a?: string) => ['job-logs', tenantId, id, a],
  artifacts: (id: string) => ['artifacts', tenantId, id],
  batches:   (p?: BatchQuery) => ['batches', tenantId, p],
  quotas:    () => ['quotas', tenantId],
  usage:     (p?: UsageQuery) => ['usage', tenantId, p],
}
```

| 场景 | 策略 |
| --- | --- |
| 任务列表 | `staleTime: 5s`；含活跃任务时 `refetchInterval: 5s`，页面隐藏时暂停 |
| 任务详情 | `staleTime: 3s`；活跃状态 `refetchInterval: 4s` |
| 事件时间线 | `refetchInterval: 6s`（状态已终态则停止轮询） |
| 配额 | `staleTime: 15s`，提交失败后 `invalidate` |
| 用量统计 | `staleTime: 60s` |
| 集群心跳（管理端） | `refetchInterval: 10s` |

**乐观更新**：仅用于取消操作（立即把状态置为 CANCELLING）；失败时回滚并 toast。

**失效联动**：任务成功 → invalidate `job`、`artifacts`、`usage`、`quotas`。

### 5.2 Zustand 职责边界

| store | 内容 |
| --- | --- |
| `useAuthStore` | 当前用户、memberships、平台管理员标记、令牌过期时间 |
| `useTenantStore` | 当前租户 id / 角色 |
| `useJobDraftStore` | 向导草稿（含 `idempotencyKey`，localStorage 持久化） |
| `useUiStore` | 表格密度、列显隐、主题（浅/深）、语言 |

不使用 Redux：全局共享状态少，Query 已覆盖服务端状态。

### 5.3 错误处理

`api/client.ts` 统一处理：

- HTTP 状态 → 错误码映射（与后端 `error.code` 对齐）。
- 401 → 触发令牌刷新；刷新失败 → 登出。
- 403 → 跳转 403 页（区分"平台管理员缺数据授权"）。
- 409 幂等冲突 → 抛出可识别的 `IdempotencyConflictError`，页面提示"查看已有任务"。
- 422 校验错误 → 映射为表单字段错误（按 `details.fields`）。
- 429 → 提示 + 指数退避重试。
- 5xx → 展示 request_id 便于报障。

---

## 6. 通用组件

| 组件 | 说明 |
| --- | --- |
| `StatusTag` | 任务/批次/Attempt 状态标签，色板与后端枚举一一对应；RUNNING 带脉冲 |
| `PageHeader` | 标题 + 描述 + 右侧操作区 |
| `EmptyState` | 空态（区分"无数据"与"筛选无结果"） |
| `LogViewer` | 虚拟滚动日志、关键字高亮、跟随尾部、跳转到错误 |
| `ParameterForm` | 由 JSON Schema 动态渲染参数表单（含单位、范围、枚举、必填） |
| `FileUploader` | 拖拽上传、直传对象存储、进度、sha256、类型限制 |
| `ArtifactTable` | 结果文件列表 + 目录树视图 + 下载 |
| `ResourceSlider` | CPU/内存/GPU 滑块联动 + 配额余量提示 |
| `QuotaMeter` | 配额使用进度条（多维度） |
| `Timeline` | 状态时间线 |
| `ConfirmAction` | 危险操作二次确认（取消任务、删除、调整配额） |
| `ErrorBoundary` | 路由级错误兜底 |

---

## 7. 主题与视觉规范

**一套令牌管两套主题**——明暗只换值，不换结构。

- 令牌定义在 `styles/tokens.css`（CSS 变量）与 `constants/theme.ts`（AntD token），
  两处取值必须一致；`ConfigProvider` 的 token 与 `<html data-theme>` 同时切换。
- 主色：科研蓝 `#2563eb`（暗色下 `#60a5fa`）；成功/警告/错误 `#16a34a` / `#d97706` / `#dc2626`。
- 中性色偏冷（Slate 家族），让主色成为唯一有彩色的东西；
  层级靠「1px 边框 + 极淡阴影」拉开，不用重阴影。
- 圆角：控件 8px、卡片 12px；控件高度 34px。
- 间距走 8px 网格（`--sp-1` 至 `--sp-10`）。
- 层级用 `.app-card` / `.stat-card` / `.filter-bar` / `.metric-tile` 等工具类，
  页面不写死颜色与圆角。
- 表格默认紧凑密度（`size="middle"`）；数字对齐用等宽数字（`font-variant-numeric: tabular-nums`）。
- 状态色同时配合图标与文字，不单独依赖颜色（无障碍要求）。
- 暗色模式：跟随系统，可手动覆盖；系统偏好变化时实时生效，不需刷新。
- 响应式：≥1280px 三栏；1024–1280px 两栏；<1024px 侧栏折叠，表格转卡片列表。

---

## 8. 前端安全

- 所有渲染用户/参数内容禁止 `dangerouslySetInnerHTML`（模板描述、失败信息、日志内容一律文本渲染 + 语法高亮用 `<span>` 切分，不用 HTML 注入）。
- 预签名 URL 不落 localStorage，仅存内存；下载走 `<a download>` + `rel="noopener"`。
- 令牌存 `sessionStorage`（降低 XSS 后持久化风险），配合 `HttpOnly` refresh cookie（需后端配合 `/api/v1/auth/refresh`）。
- CSP 头由 Nginx 下发：`default-src 'self'; img-src 'self' data: blob:; connect-src 'self' https://api...`。
- 敏感信息（密码、私有 endpoint）在前端一律不落盘。

---

## 9. 测试与质量

| 类型 | 范围 |
| --- | --- |
| 单元 | `ParameterForm`（schema → 表单渲染）、`StatusTag`、`LogViewer` 虚拟滚动、`api/client` 错误映射 |
| 组件 | 用 MSW mock 渲染任务列表/详情/批次页，断言关键交互 |
| 集成 | 向导全流程（选模板 → 填参 → 上传文件 → 提交 → 跳转详情） |
| E2E（Playwright） | 登录 → 建项目 → 提交任务 → 轮询到成功 → 下载结果；越权访问返回 403；取消与重试 |
| 性能 | 1000 行任务列表滚动、10 万行日志渲染 |
| 无障碍 | 键盘可达、焦点可见、对比度（AA） |

**质量门禁**：lint + 类型检查 + 单测 + 构建 + OpenAPI 类型漂移检查（后端契约变更未同步类型则失败）。

---

## 10. 前端交付顺序（对齐后端里程碑）

| 里程碑 | 页面 | 依赖的后端能力 |
| --- | --- | --- |
| F1 | 工程骨架、登录、租户切换、布局、路由守卫、API 客户端与类型生成 | B1（鉴权、租户、项目） |
| F2 | 工作台、项目列表/详情、软件目录 | B1 + B3 |
| F3 | 任务创建向导（5 步）、任务列表、任务详情（概览/时间线/日志） | B2 + B3 + B4 |
| F4 | 任务重试/取消交互、日志增强、结果文件下载 | B5 |
| F5 | 配额视图、批量计算（创建 + 详情 + 失败导出） | B6 |
| F6 | 结果结构化展示、用量统计图表、解析结果卡 | B7 |
| F7 | 管理后台全量页面、审计日志、告警联动 | B8 |

**并行策略**：F1–F2 可在后端 B1–B2 期间用 MSW mock 开发；F3 起切换真实后端联调。

---

## 11. 前端风险与对策

| 风险 | 影响 | 对策 |
| --- | --- | --- |
| 后端契约频繁变动 | 返工 | OpenAPI 自动生成类型，契约变更即编译失败，尽早暴露 |
| 任务列表高频轮询压垮 API | P95 超标 | 只对活跃任务轮询、页面隐藏暂停、聚合服务端过滤而非前端过滤 |
| 动态参数表单复杂（JSON Schema 全特性） | 工期长 | MVP 只支持 number/integer/string/enum/boolean/array 基础类型，其余字段降级为 JSON 编辑器 |
| 长时间任务需实时反馈 | 用户体验差 | TanStack Query 轮询 + `job_events` 增量时间线；后续可加 SSE |
| 大日志卡顿 | 浏览器崩溃 | 虚拟滚动 + 服务端 tail/grep 分页 |
| 权限在前后端重复实现漂移 | 越权或误拒 | 前端角色表由后端 `/api/v1/auth/me` 下发，不硬编码 |
| 图表在低端机性能差 | 卡顿 | ECharts 按需引入 + 数据抽样 |
