# 电商运营中枢 EcomOps Hub · 智能运营工作台

> 项目实战 2.6 「电商运营助手」全栈实现 —— **前端 / 后端 / Agent / RAG 四端一体**
> 零第三方依赖，Python 3.10+ 标准库即可直接运行；内置示例店铺与商品运营数据集，开箱即可完整演示业务闭环。
>
> **项目英文名**：`EcomOps_Hub`（PyCharm 项目名 / 目录名）　**中文名**：电商运营中枢
>
> **验收状态**：接口层断言 **101/101** + 真实浏览器验收 **93/93** + 两个场景端到端闭环，均已通过（见 [`docs/最终验收核对报告.md`](docs/最终验收核对报告.md) 与 [`docs/验收自测报告.md`](docs/验收自测报告.md)）

---

## 一、项目定位

面向**电商运营团队**的智能运营工作台。以**单品经营全生命周期**为核心，构建端到端智能闭环：

```
① 商品建档与竞品诊断  →  ② 视觉方案与视频脚本生成  →  ③ 异步素材制作
      ↑                                                        ↓
⑦ 闭环复盘（一键回流下一轮诊断）  ←  ⑥ 经营数据回填  ←  ⑤ 人工审批  ←  ④ 投放实验建议
```

**核心价值主张**

| 痛点                         | 本项目的解法                                                                       |
| ---------------------------- | ---------------------------------------------------------------------------------- |
| 运营诊断靠经验、结论不可追溯 | Agent 编排 + 全链路 trace，每条结论可回溯到竞品数据 / 历史经营数据 / 知识库片段    |
| 创意方案"只看不能用"         | 主图 ≥3 组差异化方向、脚本 ≥3 套结构化分镜，**全部支持在线富文本编辑**后确认或归档 |
| 生图 / 生视频耗时阻塞工作流  | 独立异步任务队列，五状态机 + 进度回传 + 失败重试 + 超时回收 + 人工取消             |
| 投放靠拍脑袋、无法闭环       | 投放建议仅作参考，强制人工审批；执行后回填数据自动生成复盘报告并回流下一轮诊断     |
| 平台账号泄露风险             | **严禁存储明文密码 / Cookie**，仅落库接入标识与脱敏授权状态，多层硬校验拦截        |

---

## 二、四端架构

```
┌──────────────────────────────────────────────────────────────────────────┐
│  前端（frontend/）  ·  无框架原生 ES Module + hash 路由                     │
│  运营大盘 │ 商品工作台（档案诊断/创意素材/投放复盘 三栏） │ 导入中心 │ 素材库 │ 系统配置 │
└───────────────────────────────┬──────────────────────────────────────────┘
                                │  REST + SSE（/api/tasks/stream）
┌───────────────────────────────▼──────────────────────────────────────────┐
│  后端（backend/routes + services + queue）                                 │
│  · 微型 Web 框架 webframework（路径参数路由 / multipart / 静态服务 / SSE）    │
│  · 业务路由 8 模块 · 92 个接口 · SQLite 23 张表                            │
│  · 异步任务调度引擎（原子抢占 / 并发配额 / 心跳 / 退避重试 / 超时回收 / 取消）   │
│  · 素材服务 media_service（offline SVG 渲染 / http_json 远程 provider）      │
└───────────────────────────────┬──────────────────────────────────────────┘
                                │
        ┌───────────────────────┴────────────────────────┐
        ▼                                                ▼
┌───────────────────────────────┐        ┌───────────────────────────────┐
│  Agent 端（backend/agent）      │        │  RAG 端（backend/rag）          │
│  编排运行时 orchestrator        │◄──────►│  切分 chunker（标题分层+句滑窗） │
│  · 上下文装配（tools 从库取数）   │  检索   │  嵌入 embedder（中文 n-gram）   │
│  · 工具调用 + RAG 检索           │        │  混合检索 retriever（BM25+向量）│
│  · 结构化生成 + Schema 校验      │        │  small-to-big 上下文补全         │
│  · 合规自检 + 落库 + trace       │        │  知识图谱 graph 301 实体/215 关系│
│  双模 LLM：offline 规则合成引擎  │        │  10 篇知识库 / 85 片段 / 离线评估 │
│           openai_compatible     │        └───────────────────────────────┘
└───────────────────────────────┘
```

### 2.1 离线可跑的关键设计

环境无外网、无法 pip 安装任何三方包（fastapi / openpyxl / httpx 均不可用）。因此：

- **Web 框架自研**（`backend/webframework.py`）：支持路径参数 `/api/products/{pid}/skus`、JSON 与 multipart 解析、静态文件服务（防目录穿越）、SSE 事件流、统一错误映射、请求上下文角色权限。
- **XLSX 读写自研**（`backend/utils/xlsx.py`）：`zipfile` + `ElementTree` 手写 OOXML，支持 sharedStrings / inlineStr / 日期序列号，导出带表头加粗样式。
- **Agent 双模**：`offline` 走规则合成引擎 `offline_engine.py`（**不是占位符，而是真实的数据驱动推理**）；配置 `openai_compatible` 后可接真实大模型，两者输出 **Schema 完全同构**，在线失败自动降级离线。
- **素材矢量渲染**：无真实生图 / 生视频服务时，用 SVG 程序化渲染 **1024×1024 主图视觉稿**（构图 / 文案 / 卖点角标 / 价格贴）与**分镜接触印样 + 视频封面**，链路真实、产物可视。

---

## 三、目录结构

```
EcomOps_Hub/
├── run.py                        # 一键启动：python run.py [--port 8787] [--open]
├── requirements.txt              # 依赖清单（刻意为空：零第三方依赖，详见文件内说明）
├── README.md                     # 本文档
├── .venv/                        # 项目级虚拟环境（已 gitignore；PyCharm 解释器指向此处）
│
├── backend/
│   ├── config.py                 # 路径配置 + 六分组默认参数 + 凭据禁用键名白名单
│   ├── db.py                     # SQLite 数据层（23 表 / WAL / 线程局部连接 / 事务 / 审计 / AI 用量）
│   ├── seed.py                   # 示例数据集：3 店铺 / 5 商品 / 15 SKU / 竞品 / 历史经营数据
│   ├── webframework.py           # 微型 Web 框架（路由 / 请求 / 响应 / EventBus / serve）
│   ├── events.py                 # 全局事件总线（容量 800）
│   ├── app.py                    # 应用装配 build_app() + main()
│   │
│   ├── utils/
│   │   ├── xlsx.py               # 零依赖 XLSX 读 / 写 + CSV/TSV 分隔符嗅探
│   │   └── media.py              # SVG 主图 / 分镜 / 视频封面渲染 + 合规扫描器
│   │
│   ├── rag/
│   │   ├── chunker.py            # Markdown 标题分层 + 段内句边界滑窗切分
│   │   ├── embedder.py           # 中文 unigram+bigram 分词 + 768 维哈希向量（远程优先本地兜底）
│   │   ├── store.py              # KB 加载（YAML front matter）/ 指纹增量索引 / 统计
│   │   ├── retriever.py          # BM25 + 向量混合检索 / small-to-big 上下文补全 / 可配置超参
│   │   ├── graph.py              # 知识图谱提纯层：规则+LLM 抽取、实体对齐、两跳图查询
│   │   └── vectorstore.py        # 向量存储抽象层：Flat（精确）/ IVF（近似）+ 外部适配器注册表
│   │
│   ├── agent/
│   │   ├── orchestrator.py       # Agent 运行时：run_diagnosis / run_creatives / run_campaign / run_review
│   │   ├── offline_engine.py     # 规则合成引擎（诊断/主图/脚本/投放/复盘 五场景推理核心）
│   │   ├── tools.py              # 工具集：get_product / get_competitors / get_metrics / retrieve_knowledge ...
│   │   ├── tooling.py            # 工具注册表与权限沙箱：@tool 登记 / RBAC 鉴权 / 失败隔离 / 审计
│   │   ├── prompts.py            # 在线模式 System Prompt + 五场景 JSON Schema
│   │   └── llm.py                # LLM 客户端（urllib）+ 在线失败降级 + 用量记录
│   │
│   ├── queue/worker.py           # 异步任务调度引擎 TaskQueue（全局单例 task_queue）
│   ├── services/media_service.py # 素材生成服务（offline / http_json）
│   │
│   └── routes/
│       ├── dashboard.py          # 大盘概览 / 商品列表 / 元数据选项
│       ├── products.py           # 店铺·商品·SKU·多平台规格映射·竞品 CRUD + 7 阶段状态机时间线
│       ├── ai.py                 # Agent 生成 / 编辑 / 采纳 + 任务入队 + KB + AG 工具调试台
│       ├── tasks.py              # 任务查询·取消·重试 + 队列状态 + 素材审核
│       ├── data.py               # 经营数据 + 导入三件套（模板 / 预览校验 / 局部事务提交）
│       ├── kg.py                 # 知识图谱：统计 / 检索 / 实体 / 关系 / 原文反查 / 重建
│       └── settings.py           # 系统配置 / 平台授权 / 系统状态 / 审计日志 / 重置种子
│
├── frontend/
│   ├── index.html                # 侧栏（5 导航 + 四端能力展示）+ 顶栏（面包屑 / 身份切换）
│   ├── css/app.css               # 设计系统 ~700 行（面板/表格/KPI/时间线/编辑态/Toast/Modal…）
│   └── js/
│       ├── api.js                # 请求封装 + 状态码映射 + 格式化 + Toast/Modal/Markdown 渲染
│       ├── charts.js             # 手绘 SVG 图表库（组合图/分组条形/横向条形/价格带尺/环形/漏斗/迷你折线）
│       ├── sheet.js              # 客户端表格解析（CSV/TSV/XLSX，零第三方库）
│       ├── validate.js           # 客户端即时校验（与服务端规则同源）
│       ├── app.js                # hash 路由 + 视图调度 + 徽标刷新 + 引擎信息
│       └── views/
│           ├── dashboard.js      # 运营大盘与店铺概览
│           ├── workbench.js      # 商品智能运营工作台（~1225 行，三栏 + 25+ 交互动作）
│           ├── imports.js        # 批量导入与数据中心（客户端预检 + 错误行高亮）
│           ├── assets.js         # 素材库与审核队列（含版本徽标与历史版本）
│           └── settings.js       # 系统与服务配置
│
├── data/
│   ├── kb/                       # 10 篇运营知识库（防晒服饰/主图规范/分镜结构/投放实验/复盘归因/合规红线…）
│   ├── eval/qa.csv               # RAG 评测集：68 条问答，标准答案取自 kb 原文
│   └── templates/                # 导入模板落盘目录
│
├── tests/
│   ├── env_check.py              # 环境自检：验证解释器/标准库完整性与零依赖约束
│   ├── acceptance_test.py        # 接口层断言测试：101 项（自带隔离存储，可重复执行）
│   ├── browser_check.mjs         # 真实浏览器验收：93 项（CDP 驱动本机 Edge，零 npm 安装）
│   ├── rag_eval.py               # RAG 离线评估：RAGAS 口径指标 + Bad Case 清单 + Markdown 报告
│   └── tune_rag.py               # 检索参数网格搜索，以评估集为适应度并支持写回配置
│
├── docs/
│   ├── 最终版确认清单.md           # ★ 先看这个：版本指纹 + 五项核验 + 3 条复现命令
│   ├── PyCharm启动与测试指南.md    # 从建 venv 到界面走查的完整上手步骤
│   ├── 最终验收核对报告.md         # 需求逐条对照 / 代码质量 / 技术路线 / 结论
│   ├── 代码审计报告.md             # 死代码与冗余清理清单、保留项理由
│   ├── 验收自测报告.md            # 两层验收的完整实测证据（按轮次累积）
│   ├── RAG评估报告.md             # 离线评估自动生成（python tests/rag_eval.py --report）
│   ├── 技术栈对齐与优化路线.md      # 与培训课程体系的逐项对齐分析
│   └── 提交截图/                 # 提交用页面截图（桌面端整页 + 移动端真机视口）
│
└── storage/
    ├── ecomops_hub.db            # SQLite 数据库（首次启动自动建表并灌入示例数据）
    ├── assets/<product_id>/      # 生成的素材文件（SVG）
    └── exports/                  # 导出文件
```

---

## 四、快速开始

### 4.1 环境要求

- **Python 3.10+**（仅需标准库，**无需 pip install 任何依赖**）
  - 已在 **3.10.0 / 3.12.8 / 3.13.12** 上实测：接口验收均 **101 / 101** 通过
- 现代浏览器（Chrome / Edge / Safari，支持 ES Module 与 SSE）

> `requirements.txt` **刻意为空**（只有说明注释）。这是设计结果而非缺漏：
> 对 backend + tests + run.py 共 42 个 `.py` 做 AST 扫描，非标准库 import = **0 处**。
> PyCharm 提示「安装 requirements」时直接确认即可，不会有任何下载。

### 4.2 在 PyCharm 中启动与调试

> 这是给「用 PyCharm 打开项目跑一遍」的完整步骤（含界面走查清单与调试技巧），
> **全程不需要联网装包**。也可直接看独立文档 [`docs/PyCharm启动与测试指南.md`](docs/PyCharm启动与测试指南.md)。

#### 第 1 步：创建项目级虚拟环境（推荐，用于与系统 Python 隔离）

本项目的 `run.py` 只依赖标准库，所以**用哪个解释器都能跑**。
但如果你的系统 Python 被其它项目装乱了，给本项目单独建一个空 venv 就彻底隔离 ——
venv 默认不继承系统 `site-packages`，也禁用用户级 `site-packages`，
所以**系统环境再乱也不影响它**。

命令行方式（在项目根目录执行，二选一）：

```bash
# 方式 A：用系统 Python 自带的 venv 模块（推荐，无需联网）
python -m venv .venv

# 方式 B：若系统 Python 本身出过问题，改用另一个干净的解释器
"C:\Users\16797\AppData\Local\Programs\Python\Python310\python.exe" -m venv .venv
```

> 项目根目录已经建好一个 `.venv`（Python 3.12.8，里面只有 `pip`，无任何第三方包），
> 可直接跳到第 2 步；若你删过它，按上面命令重建即可。

#### 第 2 步：在 PyCharm 中选择解释器

1. 用 PyCharm 打开项目根目录（即包含 `run.py` 的那一层）：
   `File → Open…` → 选中 `EcomOps_Hub` 文件夹 → 若提示 trust project 选 **Trust**
2. 右下角状态栏点 **Python Interpreter**（或 `File → Settings → Project: EcomOps_Hub → Python Interpreter`）
3. 点齿轮 / **Add Local Interpreter…** → 左侧选 **Existing**（不是 Virtualenv，因为第 1 步已建好）
4. Interpreter 一栏粘贴：

   ```
   C:\Users\16797\WorkBuddy\2026-09-24-09-39-11\EcomOps_Hub\.venv\Scripts\python.exe
   ```

   或点 `…` 浏览到项目下的 `.venv\Scripts\python.exe`

5. 确定。状态栏应显示 **Python 3.12 (.venv)**

> 若你在第 1 步没建 venv，也可以选 **Virtualenv Environment → New**，
> Base interpreter 选 3.10 / 3.12 / 3.13 任一，Location 填 `<项目>\.venv`，
> 然后**不要勾选** "Install packages from requirements.txt"（本项目没有依赖）。
>
> **前提**：PyCharm 的 Node 解释器与本项目无关（前端是原生 ES Module，无构建步骤），
> 不用管它。若你日后想跑浏览器验收脚本，才需要 Node ≥ 22（见 4.5 节）。

#### 第 3 步：运行

在 PyCharm 中右键 `run.py` → **Run 'run.py'**（或顶部 Run 按钮）。

- 无需配置任何环境变量，无需编辑 Run Configuration
- 启动成功后控制台会打印四端加载横幅与访问地址 **http://127.0.0.1:8787/**（默认不自动打开浏览器，请自行访问）
- 默认端口 **8787**；若被占用会**自动向后让位**（8788…，最多 10 个），因此与 KnowledgeBase_Hub 可同时启动。想固定端口就编辑 Run Configuration 的 `Parameters` 填：`--port 9000`（需要自动开浏览器再加 `--open`）

#### 第 4 步：验证跑通（按顺序做这 4 件事）

| #   | 操作                     | 预期结果                                                                                       |
| --- | ------------------------ | ---------------------------------------------------------------------------------------------- |
| 1   | 看控制台横幅             | `服务已启动：http://127.0.0.1:8787/`，并打印知识库 10 篇 / 85 片段、图谱 301 实体 / 215 关系   |
| 2   | 浏览器打开首页           | 侧栏 5 个导航（大盘 / 工作台 / 素材 / 导入 / 配置），大盘显示 3 家店铺与库存预警               |
| 3   | 进「商品智能运营工作台」 | 顶部可切单品；档案区能看到 **多平台规格映射**（天猫 / 抖音 / 京东 三个分组按钮）               |
| 4   | 发起一次诊断             | 点「生成结构化商品诊断」→ 几秒后出现诊断看板（客群 / 价格带 / 卖点矩阵 / 转化卡点 / 优化方向） |

#### 第 5 步：跑自动化验收（可选，用于自证）

在 PyCharm 的 Terminal（会自动激活 `.venv`）里：

```bash
python tests/env_check.py           # 环境自检（换了机器/清过 Python 后先跑这个）
python tests/acceptance_test.py     # 接口层断言，自带隔离存储，预期 101/101
python tests/rag_eval.py --graph    # RAG 离线评估（含知识图谱提纯层命中率）
```

> **注意**：`tests/browser_check.mjs` 是真实浏览器验收（93 项），需要 Node ≥ 22，
> 且**必须先启动服务**；建议用隔离存储避免污染示例数据：
>
> ```bash
> # Git Bash
> ECOMOPS_STORAGE_DIR=/tmp/bcheck python run.py --port 8899 &
> node tests/browser_check.mjs http://127.0.0.1:8899
> ```

#### 常见问题

| 现象                       | 原因与处理                                                                                                                                                              |
| -------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 端口 8787 无法绑定         | 正常不会遇到：8787 被占用时会**自动向后让位**到 8788…。若 10 个端口全被占才会报错 —— 用 `--port 9000` 指定，或 `netstat -ano \| findstr :8787` 查占用进程               |
| 浏览器打开是空白页         | 确认地址是 `http://127.0.0.1:8787/`（末尾斜杠）；F12 看 Network 是否有 404 —— 静态资源路径依赖项目根目录，别把 `frontend/` 单独拷出去跑                                 |
| 「地址已被占用」但照常能用 | Windows 上两个实例可能同时绑定同一端口（`SO_REUSEADDR` 语义差异），请求会被随机分流。本项目已关闭该行为并显式独占，端口冲突时不会静默分流，而是**自动让位到下一个端口** |
| PyCharm 提示装依赖         | 直接确认。`requirements.txt` 是空的，不会有下载                                                                                                                         |
| 想重置示例数据             | 界面「系统与服务配置」页 → 重置数据集（仅管理员身份）；或删掉 `storage/` 后重启                                                                                         |

### 4.3 启动服务（命令行方式）

#### 命令行启动

```bash
cd EcomOps_Hub
python run.py
```

默认地址 **http://127.0.0.1:8787/**（默认不自动打开浏览器，请自行访问）。可选参数：

```bash
python run.py --port 9000        # 指定端口
python run.py --open             # 启动后自动打开浏览器（默认不打开）
python run.py --host 0.0.0.0     # 允许局域网访问
```

首次启动会自动完成：建表 → 灌入示例数据集 → 构建 RAG 索引 → 启动异步任务队列。

启动日志示例：

```
==================================================================
  电商运营中枢 EcomOps Hub · 智能运营工作台（前端 / 后端 / Agent / RAG 全栈）
==================================================================
  ▸ 初始化数据库…
  ▸ 检查示例数据集…
     已灌入示例店铺与商品运营数据集
  ▸ 构建 RAG 知识库索引…
     知识库：10 篇文档 / 85 个检索片段

  ▸ 运营工作台地址：http://127.0.0.1:8787/
  ▸ 按 Ctrl+C 停止服务
```

#### 在 PyCharm 里启动

**不需要安装任何依赖、不需要配置虚拟环境**（项目只用 Python 标准库）。

1. `File → Open`，选择项目目录 `EcomOps_Hub`（**选目录本身，不要选里面的子目录**）
2. 设置解释器：`File → Settings → Project: EcomOps_Hub → Python Interpreter`，
   选本机已装的 **Python 3.10+** 即可（已验证 3.12 / 3.13 均可）。
   若列表里没有，用 `Add Interpreter → System Interpreter` 指向本机 python.exe
3. 右侧 `run.py` 右键 → `Run 'run'`；或右上角 `Add Configuration → Python`，
   **Script path** 选 `run.py`，**Working directory** 保持为项目根目录 `EcomOps_Hub`
4. 控制台出现 `▸ 运营工作台地址：http://127.0.0.1:8787/` 即启动成功，
   默认不自动打开浏览器，请自行在浏览器访问该地址
5. 停止：控制台红色 ⏹ 按钮，或 `Ctrl+C`

> **Working directory 必须是项目根目录**：`run.py` 会 `sys.path.insert` 项目根并据此定位
> `frontend/`、`data/kb/`、`storage/`。若报 `ModuleNotFoundError: backend`，就是这个配置错了。
>
> **端口被占用**：默认端口 8787 被占用时会**自动向后让位**（8788…），控制台会打印
> `端口 8787 已被占用，已自动切换到 8788`；如需固定端口，在 Run Configuration 的
> `Parameters` 里填 `--port 8899` 再运行。

### 4.5 自动化验收测试

两套测试都**自带隔离存储**（`ECOMOPS_STORAGE_DIR` 指向临时目录、结束后清理），
可反复运行且结果确定，不会污染主库。

```bash
# ① 接口层断言测试：101 项，覆盖 2.6.1 ~ 2.6.10 全部需求（自动拉起隔离服务）
python tests/acceptance_test.py

# ② 真实浏览器验收：93 项，驱动本机已安装的 Edge/Chrome（零 npm 安装）
#    需先启动服务：python run.py
node tests/browser_check.mjs http://127.0.0.1:8787
```

② 用 Chrome DevTools Protocol 直连浏览器，真实执行「上传表格 → 浏览器内解析 → 错误行高亮」，
并用**真实鼠标事件**点击各视图与弹窗（程序化 `element.click()` 测不出「被图层遮挡」这类缺陷）。
截图默认输出到**系统临时目录**（可用 `ECOMOPS_SHOT_DIR` 指定）—— `docs/` 下只保留人工精选的
[`docs/提交截图/`](docs/提交截图/)，避免仓库里同时存在两套同名不同源的图。完整实测证据见 `docs/验收自测报告.md`。

### 4.6 重置数据

工作台「系统与服务配置页 → 环境与合规」点击**重置示例数据**，或调用 `POST /api/system/reseed`。
若想彻底回到初始状态，删除 `storage/ecomops_hub.db*` 后重启即可（首次启动会自动建表并重新灌入示例数据）。

---

### 4.7 响应式与移动端适配

**桌面端是主力操作界面**，移动端是「随时查看 + 轻操作」的补充，两者共用同一套 DOM 与接口，
仅通过 CSS 断点切换布局 —— 没有第二套代码，也没有按 UA 分发的分支。

| 断点                | 布局变化                                                                                                                                                                                                                                                                                   |
| ------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| > 1180px            | **桌面完整版**：214px 侧栏常驻、工作台左右双栏、g2/g3/g4 多列网格、表格原样展开                                                                                                                                                                                                            |
| ≤ 1180px            | 工作台收为单栏（原有规则）                                                                                                                                                                                                                                                                 |
| ≤ 900px             | 侧栏转为**离屏抽屉**（顶栏汉堡按钮唤出，带遮罩、开时锁背景滚动、选完菜单自动收起）；g3/g4 → 2 列、g2 → 1 列；页签改为**换行铺开**（不再横滚把后面的页签藏起来）；表格容器内横向滚动并带**右侧滚动提示**；弹窗接近全屏；提示条改为顶部通栏；顶栏控件统一 36px 高；小按钮抬到 ≥32px 可点高度 |
| ≤ 560px             | g3 → 单列、g4 保持 2×2；卡片列表单列；顶栏进一步压缩，身份选择器收窄                                                                                                                                                                                                                       |
| 触摸设备            | 关闭点击高亮延迟、`touch-action: manipulation`、`-webkit-text-size-adjust: 100%`（避免 iOS 横竖屏字号跳变）                                                                                                                                                                                |
| 支持 `dvh` 的浏览器 | 窄屏用 `100dvh` 替代 `100vh`，修掉移动端地址栏收放导致底部被裁的问题                                                                                                                                                                                                                       |

**桌面端零回归（A/B 实测）**：所有适配规则都在 `@media` / `@supports` 内，
新增的汉堡按钮与遮罩层在桌面端由 `display:none` 保持「不参与布局」。
在 1280 / 1366 / 1440 / 1600 / 1920 五档宽度下，逐属性比对「含适配段」与「去掉适配段」的
核心组件 computed style 与几何量，**结果完全一致**（16 个选择器 × 13 个属性 × 2 个页面）。

移动端实测（390×844 真机视口，真实触摸事件驱动）：**22 项断言全部通过** ——
无横向滚动条、抽屉可唤出/可命中点击/选后自动收起、各页面正常渲染、弹窗不超宽且按钮可点；
并额外校验**汉堡按钮三条横线在按钮框内水平+垂直居中**（±1px）、**顶栏控件等高对齐**、
**工作台页签换行且不横向滚动**。
截图见 [`docs/提交截图/`](docs/提交截图/) 中 `11-` ~ `14-` 的「移动端」系列。

---

## 五、示例数据集

| 店铺           | 定位         | 商品数 |
| -------------- | ------------ | ------ |
| 青野户外旗舰店 | 户外防晒主线 | 3      |
| 青野运动专营店 | 运动服饰     | 1      |
| 极简数码优选   | 数码配件     | 1      |

| 单品编码         | 商品                             | 类目     | 售价 | 生命周期 |
| ---------------- | -------------------------------- | -------- | ---- | -------- |
| `QY-FSY-2026-01` | 青野 冰感凉感防晒衣 女款 UPF100+ | 防晒服饰 | ¥159 | 冷启动   |
| `JJ-WX-15W-02`   | 极简 15W 磁吸无线充电器          | 数码配件 | —    | 成长期   |
| `QY-LY-102`      | 青野 便携折叠露营桌              | 户外装备 | —    | 成熟期   |
| `QY-YG-330`      | 青野 高弹瑜伽裤 女款             | 运动服饰 | —    | 成长期   |
| `QY-ETM-07`      | 青野 儿童防晒帽                  | 亲子防晒 | —    | 冷启动   |

**数据集内置的可诊断信号**（让 Agent 结论有据可依，而非空谈）：

- 15 个 SKU 含**真实库存异常**：`XXL` 断货、`M` 与「雾霾蓝·L」低于安全库存线
- 竞品数据（蕉下 / ohsunny / 觅橘等）含公开**评价痛点** `weak_points`，用于归纳可攻击差异点
- 每单品含近 7～14 天**历史经营数据**（曝光 / 点击 / 花费 / 转化 / GMV），作为投放基线与复盘对比基准
- `PLATFORM_AUTHS` 平台授权占位：仅保存 `vault://` 接入标识与脱敏状态，**无任何明文凭据**

---

## 六、核心业务流程

### 6.1 商品建档与诊断生成

```
POST /api/shops → POST /api/products → POST /api/products/{pid}/skus（自动写库存流水）
→ POST /api/products/{pid}/competitors（录竞品 + 评价痛点）
→ POST /api/products/{pid}/diagnosis（Agent 编排执行）
```

诊断结构化输出 **6 大板块**：目标客群 persona、价格带分析、核心卖点矩阵（strong/medium/weak/opportunity）、转化卡点、优化方向、竞品差异点，附 `confidence` 置信度。

### 6.2 创意生成与素材制作

```
POST /api/products/{pid}/creatives/generate
   → 主图 ≥3 组差异化方向（构图版式 / 核心文案 / 主打卖点 / 视觉呈现建议）
   → 视频脚本 ≥3 套结构化分镜（3 秒黄金钩子 / 画面描述 / 口播台词 / 促单话术 / 语气）
POST /api/creatives/{cid}/generate-task   → 单个入队
POST /api/products/{pid}/generate-tasks/batch → 批量入队
GET  /api/tasks/{tid}                     → 轮询状态与进度
```

**所有 AI 生成内容均可在线编辑**：`PUT /api/diagnoses/{did}/content`、`PUT /api/creatives/{cid}`，前端用 `contenteditable` 直接改文案、改分镜表，再走 `POST .../adopt` 采纳或归档。

### 6.3 投放策略确认与经营复盘

```
POST /api/products/{pid}/campaign          → 生成投放实验方案（仅建议）
POST /api/campaigns/{cid}/review           → 人工审批（主管权限，通过 / 驳回）
POST /api/campaigns/{cid}/mark-executed    → 标记已在平台侧人工执行
POST /api/products/{pid}/metrics           → 回填实际经营数据
POST /api/products/{pid}/review            → 自动装配复盘报告
GET  /api/reviews/{rid}/markdown           → 下载 Markdown 报告
POST /api/reviews/{rid}/carry-forward      → 结论一键回流为下一轮诊断输入
```

---

## 七、异步任务调度引擎

**五状态机**：`pending` → `running` → `succeeded` / `failed` / `timeout`（含人工 `canceled`）

| 能力         | 实现要点                                                                                                            |
| ------------ | ------------------------------------------------------------------------------------------------------------------- |
| 并发安全抢占 | `UPDATE gen_tasks SET status='running', worker=? WHERE id=? AND status='pending'`，靠 `rowcount` 判定，杜绝重复消费 |
| 并发配额     | N 个工作线程，线程数由 `queue.max_concurrency` 动态控制（配置页可改）                                               |
| 进度回传     | `on_progress` 回调逐点写 `task_events`，前端 1200ms 轻量轮询或 `/api/tasks/stream` SSE                              |
| 心跳保活     | 每 `heartbeat_sec` 刷新心跳，用于区分"卡死"与"正常长任务"                                                           |
| 失败重试     | 退避重试（`retry_backoff_sec`，写入 `not_before`），上限 `max_retry`，成功后清空 `error_msg`                        |
| 超时回收     | 独立看门线程 `_reaper_loop` 扫描超过 `task_timeout_sec` 的任务，标记 `timeout`                                      |
| 人工取消     | `cancel_flag` 在进度检查点抛出 `_Canceled`，工作线程安全退出并回写 `canceled`                                       |
| 演示钩子     | 任务 `params.simulate_failure=N` 让前 N 次尝试主动失败，用于演示重试链路                                            |

---

## 八、RAG 检索层

### 8.1 切分与嵌入

- **知识库**：`data/kb/` 10 篇运营方法论文档（防晒服饰类目、主图高转化构图、短视频分镜结构、投放实验设计、复盘归因、广告合规红线、详情页卡点清单、库存健康度、数码配件要点、冷启动 SOP）
- **切分**：Markdown 标题分层 → 段内按句边界滑窗（`chunk_size=320`，`overlap=60`），保留标题路径元数据
- **嵌入**：中文 `unigram + bigram + 数字单位` 组合分词；768 维哈希向量（MD5 trick + 符号散列）。配置远程 embedding 时优先远程，失败自动本地兜底
- **工程细节**：chunks / df / tf / avgdl 进程内缓存；KB 文件指纹比对做**增量索引**，内容未变不重复向量化

### 8.2 双通道混合检索

BM25 稀疏召回（默认 k1=1.5，b=0.75）+ 向量余弦稠密召回，各自 min-max 归一化后加权融合：

```
score = min(1.0, α · vec_norm + (1-α) · bm25_norm)      α = 0.40
```

双通道同时命中（各自 > 0.35）的片段额外加权 `×1.12`。

`α` 不是拍脑袋定的：`tests/tune_rag.py` 在 68 条评测集上跑了 380 组网格搜索，
α ∈ [0.05, 0.40] 是同一指标平台，取平台**右端** 0.40 ——
既吃到 BM25 对关键词的敏感度，又保留 40% 语义通道，避免为了评测分数把混合检索退化成纯稀疏检索。

### 8.3 短片段上下文补全（small-to-big）

按「标题 + 段落」切分时，一个小节常被拆成「导语 / 列表本体 / 收尾」三片。
问句里的判别词（如"自检""审核"）多半落在导语里，于是导语片段拿到高分，
而真正承载答案的列表片段却排不进 Top-K —— 这是离线评估捞出的一类真实 Bad Case。

解法：短于 120 字的命中片段，按 `seq` 向左右各扩散若干格，把同一小节的相邻正文拼回来
（上限 640 字）。**只影响返回给模型的上下文，不改变打分与库内切片**，
因此既保住细粒度检索的精确度，又补上被切断的语义完整性。

### 8.4 知识图谱提纯层（对应课程 Neo4j 位置）

切片给**证据**，图谱给**逻辑**。长切片里混着背景、操作、例外，模型容易串语境；
图谱把同一批原文里的约束关系压成短三元组 `实体—关系—实体`，让约束显式化。

| 课程方案（Neo4j）             | 本项目（SQLite，零依赖）                               |
| ----------------------------- | ------------------------------------------------------ |
| 实体节点 (name, item_name)    | `kg_entities(scope, name, etype, description)`         |
| 关系边 (head)-[REL]->(tail)   | `kg_relations(scope, head, relation, tail, evidence)`  |
| 逐切片 LLM 抽 JSON            | 规则抽取（默认）/ LLM 抽取（可配），共用同一套清洗校验 |
| 幂等更新（按 item_name 清理） | `rebuild(scope=...)` 先删后写 + 唯一索引去重           |

- **关系闭集 9 种**：REQUIRES / PROHIBITS / CAUSES / PRIOR_TO / JUDGED_BY / USED_FOR / INCLUDES / EXEMPLIFIES / DEFINES
- **实体闭集 9 种**：SEGMENT / METRIC / METHOD / ASSET / PRODUCT / RISK / STORAGE / TIMING / CONCEPT
- **抽取要点**：触发词位置抢占（避免同句「不应」与「应」产出矛盾三元组）、引号区间占用（引号内是反例）、
  实体 2 字前缀对齐、种子集相对阈值筛选
- **查询**：实体对齐 → 两跳双向扩展 → 转成 Prompt 文本注入，与切片上下文**双路并行**给到模型
- **当前规模**：10 篇文档 → 301 实体 / 215 条关系（规则抽取）

图谱会随知识库变更自动重建：`ensure_graph()` 比对「文档构成 + 切片总数 + 抽取算法版本」指纹，
知识库重建或切片重排后图谱同步刷新，保证 `chunk_id` 反查链不断。

### 8.5 离线评估闭环

```bash
python tests/rag_eval.py                    # 全量评估，输出指标表 + Bad Case 清单
python tests/rag_eval.py --graph --report   # 附加图谱命中统计并生成 docs/RAG评估报告.md
python tests/tune_rag.py                    # 检索参数网格搜索（380 组）
python tests/tune_rag.py --quick --write    # 只搜 α 并写回配置
```

RAGAS 口径指标；评测集 `data/eval/qa.csv` 68 条，关键点全部取自 `data/kb` 原文：

| 指标                                          | 当前值     | 是否需要大模型 |
| --------------------------------------------- | ---------- | -------------- |
| Context Precision@5                           | 0.9239     | 否             |
| Context Recall@5                              | 1.0000     | 否             |
| Source Recall@5                               | 1.0000     | 否             |
| MRR@5                                         | 1.0000     | 否             |
| Faithfulness / Answer Relevancy / Correctness | 需在线模型 | 是             |

### 8.6 可插拔向量存储

课程用 Milvus 做向量检索，本项目零依赖，但把"怎么找候选集"抽成一层极薄的接口
（`backend/rag/vectorstore.py`），换索引只需改配置 `rag.vector_store`：

| 索引   | 特点                                   | 适用规模                    |
| ------ | -------------------------------------- | --------------------------- |
| `flat` | 全量比对，召回 100%                    | 数百 ~ 数千切片（当前默认） |
| `ivf`  | k-means 倒排 + `nprobe` 探针，近似召回 | 万级以上                    |

接入真实向量库只需实现 `add / remove / clear / scores / stats` 后 `register_store()` 注册。

---

## 九、合规与安全边界（硬约束）

| 红线                           | 落地方式                                                                                                                                                |
| ------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **严禁存储明文密码 / Cookie**  | `FORBIDDEN_CREDENTIAL_KEYS` 白名单校验（password / cookie / token / secret / 密码…），命中即拒；平台授权强制 `vault://` 前缀；接口返回统一 `_mask` 脱敏 |
| **严禁自动创建广告计划与扣费** | `compliance.allow_auto_ad_launch = False` 硬开关、配置页只读展示；投放方案仅生成建议文本，执行动作必须人工在平台侧完成                                  |
| **高风险投放必须人工审批**     | `require_approval_for_campaign = True`，`/api/campaigns/{cid}/review` 校验主管角色                                                                      |
| **对外文案合规自检**           | 三类扫描：绝对化用语、承诺性表述、指名竞品。**仅扫描对外投放文案字段**（白名单 `COPY_KEYS`），不误伤内部策略说明                                        |
| **不可篡改审计**               | 所有写操作落 `audit_logs`；AI 调用记录 `ai_usage_logs`（场景 / 引擎 / 耗时 / token）                                                                    |

---

## 十、API 清单（92 条注册路由 + 1 个 SSE 通道）

> 下表与 `backend/routes/*.py` 中的 `@app.route` 注册条目**逐条对应**（92 条，去重后）；
> 另有 `GET /api/tasks/stream` 由框架的 SSE 分支直接处理，不经过路由表。
> 一键复核：`grep -rhoE '@app\.route\("[A-Z]+", "[^"]+"' backend | sort -u | wc -l`

<details>
<summary><b>展开完整接口列表</b></summary>

### 大盘与元数据

| 方法 | 路径                      | 说明                             |
| ---- | ------------------------- | -------------------------------- |
| GET  | `/api/health`             | 健康检查（KB / 队列 / LLM 引擎） |
| GET  | `/api/dashboard/overview` | 运营大盘概览                     |
| GET  | `/api/products`           | 商品列表（含聚合指标）           |
| GET  | `/api/meta/options`       | 元数据枚举选项                   |

### 店铺 / 商品 / SKU / 竞品

| 方法               | 路径                               | 说明                                                                  |
| ------------------ | ---------------------------------- | --------------------------------------------------------------------- |
| GET / POST         | `/api/shops`                       | 店铺列表 / 创建                                                       |
| PUT                | `/api/shops/{sid}`                 | 更新店铺                                                              |
| GET / POST         | `/api/products`                    | 商品列表 / 创建                                                       |
| GET / PUT / DELETE | `/api/products/{pid}`              | 商品详情（含 skus/sku_map/competitors/metrics/库存预警）/ 更新 / 删除 |
| GET / POST         | `/api/products/{pid}/skus`         | SKU 列表 / 新增（自动写库存流水，并补默认平台映射）                   |
| PUT                | `/api/skus/{sid}`                  | 更新 SKU                                                              |
| GET                | `/api/products/{pid}/stock-logs`   | 库存流水                                                              |
| GET / POST         | `/api/products/{pid}/sku-map`      | 多平台规格映射：按平台分组的编码/售价/分仓库存/同步状态               |
| PUT / DELETE       | `/api/sku-map/{mid}`               | 更新 / 移除单条规格—平台映射                                          |
| POST               | `/api/products/{pid}/sku-map/sync` | 批量推进待同步映射至已同步（仅本地状态，不推送平台）                  |
| GET / POST         | `/api/products/{pid}/competitors`  | 竞品列表 / 新增                                                       |
| PUT / DELETE       | `/api/competitors/{cid}`           | 更新 / 删除竞品                                                       |
| GET                | `/api/products/{pid}/timeline`     | 单品 7 阶段闭环状态机时间线                                           |

### Agent 生成

| 方法 | 路径                                       | 说明                             |
| ---- | ------------------------------------------ | -------------------------------- |
| POST | `/api/products/{pid}/diagnosis`            | 生成结构化诊断                   |
| GET  | `/api/products/{pid}/diagnoses`            | 诊断历史（多版本）               |
| GET  | `/api/diagnoses/{did}`                     | 诊断详情（含 trace / RAG 命中）  |
| PUT  | `/api/diagnoses/{did}/content`             | **在线编辑诊断内容**             |
| POST | `/api/diagnoses/{did}/adopt`               | 采纳诊断                         |
| POST | `/api/products/{pid}/creatives/generate`   | 生成主图方向 + 视频脚本          |
| GET  | `/api/products/{pid}/creatives`            | 创意列表                         |
| PUT  | `/api/creatives/{cid}`                     | **在线编辑创意 / 分镜**          |
| POST | `/api/creatives/{cid}/status`              | 创意状态流转（采纳 / 归档）      |
| POST | `/api/creatives/{cid}/generate-task`       | 创意 → 素材任务入队              |
| POST | `/api/products/{pid}/generate-tasks/batch` | 批量入队                         |
| POST | `/api/products/{pid}/campaign`             | 生成投放实验方案                 |
| GET  | `/api/products/{pid}/campaigns`            | 投放方案列表                     |
| GET  | `/api/campaigns/{cid}`                     | 投放方案详情                     |
| POST | `/api/campaigns/{cid}/review`              | 人工审批（主管权限）             |
| POST | `/api/campaigns/{cid}/mark-executed`       | 标记已执行                       |
| POST | `/api/products/{pid}/review`               | 生成复盘报告                     |
| GET  | `/api/products/{pid}/reviews`              | 复盘列表                         |
| GET  | `/api/reviews/{rid}`                       | 复盘详情                         |
| GET  | `/api/reviews/{rid}/markdown`              | 下载 Markdown 报告               |
| POST | `/api/reviews/{rid}/carry-forward`         | 结论回流下一轮诊断               |
| GET  | `/api/products/{pid}/agent-context`        | Agent 上下文预览（演示装配过程） |

### RAG 知识库

| 方法 | 路径                | 说明                                    |
| ---- | ------------------- | --------------------------------------- |
| GET  | `/api/kb/stats`     | 知识库统计与检索配置                    |
| GET  | `/api/kb/documents` | 文档清单                                |
| POST | `/api/kb/search`    | 检索测试（返回 BM25 / 向量 / 融合分数） |
| POST | `/api/kb/reindex`   | 重建索引（自动级联重建知识图谱）        |

### 知识图谱提纯层

| 方法 | 路径                             | 说明                                           |
| ---- | -------------------------------- | ---------------------------------------------- |
| GET  | `/api/kg/stats`                  | 实体/关系规模、类型分布、抽取器与类型闭集      |
| POST | `/api/kg/search`                 | 图谱检索：返回对齐到的种子实体与三元组         |
| POST | `/api/kg/context`                | 预览注入 Prompt 的图谱上下文（可解释性调试）   |
| GET  | `/api/kg/entities`               | 实体浏览（按度数排序，支持 `q` / `etype`）     |
| GET  | `/api/kg/triples`                | 关系浏览（支持 `q` / `scope` / `relation`）    |
| GET  | `/api/kg/triples/{tid}/evidence` | 反查支撑该关系的原始切片与文档元信息           |
| POST | `/api/kg/rebuild`                | 重建图谱（需 admin/supervisor，可选 LLM 抽取） |

### Agent 能力

| 方法 | 路径                                | 说明                                                   |
| ---- | ----------------------------------- | ------------------------------------------------------ |
| GET  | `/api/agent/tools`                  | Agent 工具清单：描述、参数、所需角色、当前角色授权情况 |
| POST | `/api/agent/tools/{name}`           | 工具调试台：RBAC 鉴权 + 拒绝副作用工具 + 全程审计      |
| GET  | `/api/products/{pid}/agent-context` | 展示 Agent 推理时看到的完整上下文                      |

### 异步任务与素材

| 方法 | 路径                                 | 说明                                    |
| ---- | ------------------------------------ | --------------------------------------- |
| GET  | `/api/products/{pid}/tasks`          | 单品任务列表                            |
| GET  | `/api/tasks` / `/api/tasks/{tid}`    | 任务列表 / 详情（含事件流与产物）       |
| POST | `/api/tasks/{tid}/cancel`            | 人工取消                                |
| POST | `/api/tasks/{tid}/retry`             | 失败重试                                |
| GET  | `/api/tasks/queue/status`            | 队列运行状态（并发 / 负载）             |
| GET  | `/api/tasks/events/recent`           | 最近事件                                |
| GET  | `/api/tasks/stream`                  | **SSE 事件流**                          |
| GET  | `/api/products/{pid}/assets`         | 素材列表                                |
| GET  | `/api/products/{pid}/asset-versions` | 素材历史版本（按创意分组 + 最新版标记） |
| GET  | `/api/assets/{aid}/file`             | 素材预览（inline）                      |
| GET  | `/api/assets/{aid}/download`         | 素材下载                                |
| POST | `/api/assets/{aid}/review`           | 素材审核（通过 / 驳回 / 打标 / 归档）   |
| PUT  | `/api/assets/{aid}`                  | 更新素材元数据                          |
| POST | `/api/assets/{aid}/compliance-check` | 素材合规自检                            |
| GET  | `/api/assets/review-queue`           | 待审队列                                |

### 经营数据与导入

| 方法       | 路径                                  | 说明                                       |
| ---------- | ------------------------------------- | ------------------------------------------ |
| GET / POST | `/api/products/{pid}/metrics`         | 经营数据列表 / 单条录入                    |
| DELETE     | `/api/metrics/{mid}`                  | 删除数据                                   |
| GET        | `/api/products/{pid}/metrics/summary` | 汇总（时序 / 环比 / 目标对比）             |
| GET        | `/api/import/schemas`                 | 三类导入 schema（product / sku / metrics） |
| GET        | `/api/import/templates/{kind}`        | 下载模板（xlsx / csv）                     |
| POST       | `/api/import/preview`                 | 上传预览：自动表头映射 + 逐行校验          |
| POST       | `/api/import/commit`                  | 局部事务逐行提交导入                       |
| GET        | `/api/import/batches` / `{bid}`       | 导入批次列表 / 明细                        |

### 系统配置

| 方法      | 路径                           | 说明                             |
| --------- | ------------------------------ | -------------------------------- |
| GET       | `/api/settings`                | 六分组配置（密钥掩码返回）       |
| PUT       | `/api/settings/{section}`      | 更新配置分组                     |
| GET / PUT | `/api/platform-auths` `/{aid}` | 平台授权（强制 `vault://` 脱敏） |
| GET       | `/api/system/status`           | 系统与合规状态                   |
| GET       | `/api/audit-logs`              | 审计日志                         |
| POST      | `/api/system/reseed`           | 重置示例数据                     |

</details>

---

## 十一、端到端闭环：界面走查顺序

运营闭环的 13 个环节如下（数据全程链式驱动：后一步读取前一步的落库结果）。
按此顺序在界面上走一遍，即可完整复现「新季服饰单品冷启动测款」全流程；
同样的 13 个环节已由 `tests/acceptance_test.py` 的 7 个分组断言逐条覆盖（101/101 通过）。

| 步骤 | 内容                            | 验证点                                                                                 |
| ---- | ------------------------------- | -------------------------------------------------------------------------------------- |
| 1    | 运营大盘与店铺概览              | 聚合指标、库存预警                                                                     |
| 2    | 选定单品：新季防晒衣冷启动      | 商品档案与竞品数据                                                                     |
| 3    | 智能商品诊断（Agent + RAG）     | 6 大结构化板块 + RAG 命中 + trace                                                      |
| 4    | 创意方案生成                    | 5 组主图方向 + 3 套分镜脚本                                                            |
| 5    | 异步素材制作                    | 入队 → 状态回传（0%→12%→35%→58%→80%→100%）→ 产物落盘；含**失败重试**与**人工取消**演示 |
| 6    | 素材库审核 → 打标 → 归档        | 审核队列流转                                                                           |
| 7    | 投放实验建议 → 人工审批闸门     | 仅建议不执行；越权审批被拒                                                             |
| 8    | 经营数据回填（7 天测款实际）    | 数据录入与校验                                                                         |
| 9    | 闭环复盘报告                    | 目标 vs 实际对比、环比、归因、行动项                                                   |
| 10   | 闭环回流：复盘结论 → 下一轮诊断 | 生成诊断 v2                                                                            |
| 11   | 单品全链路状态机时间线          | 7 阶段状态完整性                                                                       |
| 12   | 批量导入中心                    | 模板下载 → 校验预览（**错误行高亮**）→ 局部事务提交                                    |
| 13   | 合规安全边界核验                | 三条明文凭据写入被拒 + 自动投放开关关闭                                                |

实测输出片段（Agent 从库内真实数据推导，非模板套话）：

```
本品售价 ¥159，低于竞品均价 ¥195.67 约 18.7%，处于 100-200 价格带第 2 分位
核心卡点：主推规格 XXL 断货，详情页缺少凉感体感证明，承接断层导致转化率低于类目均值
投放预期：日均花费 ¥276 / 预估 CPC ¥0.83 / 预估 ROI 4.23（基线 CTR +8%，CVR +10%）
```

---

## 十二、角色与权限

请求头 `X-Actor`（percent-encoded）与 `X-Role` 传递身份，后端在请求上下文中校验：

| 角色                | 权限                                                                                       |
| ------------------- | ------------------------------------------------------------------------------------------ |
| `运营人员`          | 维护商品与竞品、发起诊断与创意任务、审核素材、**确认投放（提交审批）**、回填数据、查看复盘 |
| `运营主管 / 管理员` | 以上全部 + **审批高风险投放**、管理店铺授权、维护大模型参数与队列并发配额、重置数据        |

前端顶栏可一键切换身份，用于演示权限差异（如运营人员审批投放会被拒绝）。

---

## 十三、验收标准对照

| #   | 验收项                                           | 实现位置                                                                                                    | 状态 |
| --- | ------------------------------------------------ | ----------------------------------------------------------------------------------------------------------- | ---- |
| 1   | 店铺创建 / 单品建档 / SKU 库存维护               | `routes/products.py`、大盘页商品弹窗（多规格动态添加）                                                      | ✅   |
| 2   | 竞品录入 + 结构化诊断                            | `routes/products.py` + `agent/offline_engine._diagnosis`                                                    | ✅   |
| 3   | ≥3 组主图方案 + ≥3 套脚本，**支持在线编辑**      | 5 组主图 + 3 套脚本（每套 7-8 镜），`contenteditable` + `PUT /api/creatives/{cid}`                          | ✅   |
| 4   | 异步图片与视频任务（状态查看 / 失败重试 / 取消） | `queue/worker.py` + 工作台任务列表 + `simulate_failure` 演示钩子                                            | ✅   |
| 5   | 素材库审核打标归档                               | 素材库页 + `POST /api/assets/{aid}/review`                                                                  | ✅   |
| 6   | 投放建议 + 人工确认驳回                          | `agent/offline_engine._campaign` + `POST /api/campaigns/{cid}/review`                                       | ✅   |
| 7   | 经营数据录入导入 + 自动复盘报告                  | `routes/data.py` 导入三件套 + `_review` 自动装配 + Markdown 下载                                            | ✅   |
| 8   | 至少一个单品全流程演示                           | 场景一「新季服饰冷启动测款」13 步全链路（见第十一节）；`acceptance_test.py` 的 `2.6.10-1 ~ -7` 分组逐条断言 | ✅   |

**场景一（新季服饰单品冷启动测款闭环）**：13 个环节全部由示例数据链式驱动，界面走查顺序见第十一节。
**场景二（数码配件爆款防守与降本提效）**：示例数据已备好 `JJ-WX-15W-02`（成长期、含竞品与历史数据），可直接在工作台切换该单品重复全流程。

### 13.1 两层自动化验收

| 层级         | 手段                                                               | 结果          |
| ------------ | ------------------------------------------------------------------ | ------------- |
| ① 接口契约   | `python tests/acceptance_test.py`（101 项断言，覆盖 2.6.1~2.6.10） | **101 / 101** |
| ② 真实浏览器 | `node tests/browser_check.mjs`（93 项断言，CDP 驱动本机 Edge）     | **93 / 93**   |

① 逐条断言需求原文，分组覆盖：`2.6.10-1`(7) / `2.6.10-2`(9) / `2.6.10-3`(12) / `2.6.10-4`(12) /
`2.6.10-5`(8) / `2.6.10-6`(9) / `2.6.10-7`(18) / `2.6.4` 合规(4) / `2.6.2` 权限(6) / 系统与知识库(6)。

② 覆盖接口测试**测不到**的前端层：浏览器内解 ZIP 读 OOXML 还原 XLSX、CSV 引号转义与分隔符嗅探、
客户端即时校验（并与服务端权威校验比对错误行号一致性）、上传后错误行整行高亮、
五个视图真实渲染且 0 条未捕获 JS 异常、SPA 路由与身份切换、素材版本徽标。

> ② 实际抓出并修复了 1 个 ① ② 都漏掉的真实前端缺陷：运营大盘因把 `/api/shops`（不含 `metrics`）
> 的返回交给需要 `metrics` 的店铺卡片渲染函数，导致整页抛错、KPI 与图表全部不渲染。
> 接口返回完全正常（接口断言全绿），只在前端渲染时失败 —— 详见 `docs/验收自测报告.md`「二、2」。
>
> 后续又补入第 ⑫ 组 7 项守卫（真实鼠标点弹窗「确定」→ 回查数据库是否真的改变 + `Image.onload`
> 实际解码素材图），修掉「弹窗确定被取消分支抢先结算导致删除/驳回静默失效」与
> 「中文文件名破坏 HTTP 响应头导致素材图片全站破图」两个同样被 ① ② 漏过的致命缺陷。

---

## 十四、常见问题

**Q：为什么不用 FastAPI / Flask？**
A：目标环境无外网，`pip install` 全部失败（官方源与镜像均报 `No matching distribution found`）。改用标准库自研框架后，项目**开箱即跑、零安装成本**，反而更适合作为可交付的演示系统。

**Q：离线模式的文案是假数据吗？**
A：不是。`offline_engine.py` 从数据库抽取真实运营事实（本品售价、竞品均价与分位、折扣幅度、SKU 断货情况、历史 CTR/CVR/ROI/客单价、竞品评价痛点），再做价格分位测算、卖点强度定级、卡点归因、投放基线推算。所有数字都可回溯到库内数据。接入真实大模型时切换到 `openai_compatible` 即可，Schema 同构。

**Q：素材是怎么"生成"的？**
A：同环境下无法访问真实生图 / 生视频服务。`utils/media.py` 用 SVG 程序化渲染出可视化的主图视觉稿与分镜接触印样 —— 构图版式、核心文案、卖点角标、价格贴、分镜台词栏一应俱全。链路（任务入队 → 调度 → 进度回传 → 产物落盘 → 审核归档）完全真实，替换 provider 即可接真实服务。

**Q：数据库存在哪？**
A：`storage/ecomops_hub.db`。可用环境变量 `ECOMOPS_DB_PATH` 指定数据库文件，或用 `ECOMOPS_STORAGE_DIR` 整体替换存储根目录（数据库与素材一并迁移）。

**Q：端口被占用怎么办？**
A：无需处理 —— 默认端口 8787 被占用时会**自动向后让位**（8788…，最多 10 个），控制台会打印实际地址；若要固定端口，用 `python run.py --port 9000`。
