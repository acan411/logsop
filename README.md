# logsop — 日志 SOP 巡检器

按运维 SOP 规则扫描日志，定位日志里暴露的问题，并用业务语言说明「这是什么错、为什么发生、怎么处理」，输出可直接交给非技术人员的报告。

核心原则：

- **确定性**：同一份日志 + 同一套规则，结果完全可复现，不使用 LLM。
- **可解释**：每条问题都带证据（文件、行号、原文片段）与处置建议。
- **可演进**：规则是外置 YAML，不改代码即可扩充。
- **离线单文件**：PyInstaller 打包成 exe，目标机无需 Python，Web UI 只监听 `127.0.0.1`。

## 目录结构

```text
logsop/
├─ bin/
│  ├─ logsop.py               启动壳，转交 adapters/cli.py
│  └─ version.py              版本号唯一来源
├─ domain/                    领域层（纯 Python，零外部依赖）
│  ├─ models.py               规则、命中证据结构
│  ├─ rules.py                schema 校验与正则预编译
│  ├─ parser.py               编码、多行合并、时间戳归一
│  └─ engine.py               匹配、去重、聚合
├─ application/               应用层，只编排用例
│  ├─ config.py               配置值对象
│  └─ scan.py                 扫描用例
├─ adapters/                  适配层，负责一切外部 IO
│  ├─ cli.py                  scan / validate / report / ui
│  ├─ web/                    Flask 服务（app.py / api.py / static/）
│  ├─ storage/                规则、配置、回收站、内置规则同步
│  ├─ sources/                本地目录、压缩包
│  ├─ reporting/              Markdown / HTML / JSON 渲染
│  └─ logging_setup.py        工具自身日志
├─ config/
│  ├─ logsop.config.yaml      入库基线配置
│  └─ local.config.yaml       本机覆盖（不入库）
├─ defaults/
│  ├─ config.sample.yaml      配置样例
│  └─ rules/                  内置规则基线（140 条，入库）
├─ rules/                     运行副本（不入库，含用户自定义规则）
├─ templates/report.html      HTML 报告模板
├─ tests/                     pytest 用例与规则样例回归
├─ build/                     build.py（跨平台）+ build.ps1（Windows 包装）
└─ logs/ reports/ uploads/    运行时生成（不入库）
```

依赖方向严格单向：`adapters → application → domain`。`domain/` 不 import flask / yaml 等外部库。

## 快速开始

### 开发运行（uv 管理）

```bash
uv sync                 # Python 3.12 + 依赖，按 uv.lock 安装
uv run logsop ui        # 启动本地 Web 界面，自动打开浏览器
uv run pytest           # 运行全部测试
```

### 命令行

```bash
uv run logsop scan ./logs --name 订单服务 --format md,html,json
uv run logsop validate --rules-dir rules
uv run logsop report reports/20261208/scan_xxx.json --format html
uv run logsop ui --no-browser --port 18080
```

| 命令 | 说明 |
| --- | --- |
| `scan` | 扫描日志并生成报告；支持 `--rules` 前缀过滤、`--mask` 脱敏 |
| `validate` | 校验规则文件，输出规则清单、未生效规则与字段级错误 |
| `report` | 读取已有 JSON 报告重新渲染为 md / html / json |
| `ui` | 启动本地 Web UI，`--port 0` 表示随机端口 |

退出码：`0` 无问题 / `1` 存在 high / `2` 存在 critical 或参数错误，便于接入 CI。

### 打包 exe

```bash
python build/build.py                  # 只带内置基线规则（默认）
python build/build.py --rules all      # 带上运行目录里的自定义规则
python build/build.py --rules both     # 两个包都出
```

流程：清理 → 建构建 venv（项目依赖含 dev 组按 `uv.lock` 精确导出）→ pytest → PyInstaller（onefile + onedir 兜底）→ 冒烟（--version / validate / UI 健康检查）→ zip + `sha256.txt`。

发布包解压后双击 `logsop.exe` 或在同目录执行 `.\logsop.exe ui` 即可启动 Web UI；无参数时默认走 `ui`。首次运行会在 exe 同目录生成 `config/`、`rules/`、`reports/`、`logs/`、`uploads/`。

- `builtin`：`logsop-<version>-<平台>.zip`，只含 `defaults/`（内置规则 140 条）。
- `all`：`logsop-<version>-<平台>-custom.zip`，额外带 `rules/` 运行副本（内置 + 用户自定义）。
- 平台后缀为 `win64` / `macos` / `linux64`。

首次启动若缺 `config/logsop.config.yaml` 或 `rules/`，会自动从内置 `defaults/` 释放；`reports/`、`uploads/`、`logs/` 自动创建。

## 规则

一条规则一个文件：`rules/<id>.yaml`。内置规则基线在 `defaults/rules/`（140 条），`rules/` 是运行副本，首次启动自动复制，之后不随版本覆盖——升级只覆盖 `defaults/`。

```yaml
schema_version: 1
meta:
  name: 数据库连接池耗尽
  created_at: '2026-12-08T09:38:04+08:00'
  updated_at: '2026-12-08T10:12:08+08:00'
rules:
  - id: db4f1a2c              # 后端生成，界面不可见
    enabled: true
    title: 数据库连接池耗尽
    severity: high            # critical / high / medium / low
    tags: [db, availability]
    match:
      any:
        - regex: 'HikariPool.*Connection is not available'
      within: 60s
      threshold: 3
    context: 3
    explain: |
      应用无法从连接池获取连接，请求会持续排队直至超时。
    action:
      - 排查慢 SQL 与长事务，确认连接正常归还
      - 核对连接池 maxPoolSize 与实际并发量
```

- 规则 ID 由后端生成 `sha1(uuid4())[:8]`，前端不展示、不输入；新增走 `POST /api/rules`，编辑走 `PUT /api/rules/<id>`。
- 写文件采用临时文件 + `os.replace` 原子替换；保存时刷新 `meta.updated_at`。
- `enabled: false` 的规则保留但不参与扫描。
- 界面「规则」页区分「用户自定义」与「系统内置」；内置页签顶部展示 `基线 / 缺失 / 已修改` 统计，点「恢复默认」可补齐缺失并重置被改动的内置规则。

## 配置

配置分两层，浅层递归合并，`local.config.yaml` 覆盖同名键：

| 文件 | 是否入库 | 用途 |
| --- | --- | --- |
| `config/logsop.config.yaml` | 是 | 团队/发布基线，可直接编辑 |
| `config/local.config.yaml` | 否 | 本机个人项（日志目录、保留天数等），由界面设置写回 |

主要字段：

| 字段 | 默认 | 说明 |
| --- | --- | --- |
| `rules.dir` | `rules` | 规则运行目录 |
| `rules.include` | `[]` | 按规则 ID 前缀过滤，空表示全部 |
| `reports.dir` / `keep_days` | `reports` / `30` | 报告目录与保留天数，0 表示不清理 |
| `scan.log_dir` / `log_dirs` | 空 | 默认日志目录与常用目录 |
| `scan.max_files` / `max_total_gb` | `500` / `2` | 单次目录扫描上限，超限直接报错 |
| `scan.max_line_chars` | `4096` | 单行截断长度，避免正则灾难性回溯 |
| `scan.keyword_watch` | 见样例 | 未识别高危关键字，用于发现规则缺口 |
| `upload.max_file_mb` / `max_total_gb` | `500` / `2` | 上传限制 |
| `web.host` / `port` | `127.0.0.1` / `0` | 仅本机访问，0 表示随机端口 |
| `log.level` / `max_bytes` / `backups` | `INFO` / 1000000 / 3 | 工具自身日志轮转 |

## Web 界面

导航顺序：**扫描 / 历史报告 / 规则 / 回收站**。

- **扫描**：目录扫描为主入口，支持进入子目录勾选文件、勾选目录递归扫描或整体扫描；另有单文件扫描（上传 `.log` / `.txt` / `.gz` / `.zip`，不影响默认目录）。扫描为异步任务，同一时刻只允许一个；结束后自动清理过期报告。
- **历史报告**：列出历史扫描，HTML 在线预览；单条下载 md / html / json，或勾选后按所选格式批量打包下载；支持批量删除。
- **规则**：表单 + 原始 YAML 双模式编辑（YAML 为唯一事实来源）；标签胶囊输入；支持导入 `.yaml` / `.zip`（含 `manifest.yaml` 与 sha256 校验）、导出、批量删除、样例试跑。
- **回收站**：软删除规则可展开只读预览，支持批量还原或彻底删除。

明暗主题跟随系统并可手动切换，选择存 `localStorage`。

## 安全与隐私

- Web 服务只绑定 `127.0.0.1`，启动时生成随机 token 并注入请求头，外部无法直接调用接口。
- 规则写入限制在规则目录内，拒绝路径穿越；压缩包导入校验解压路径与总大小。
- 以下内容不纳入版本控制：`config/local.config.yaml`、`rules/`（含用户自定义规则）、`logs/`、`reports/`、`uploads/`、`.venv/`、构建产物，由 `.gitignore` 统一忽略。

## 测试

```bash
uv run pytest                      # 全量测试
uv run pytest tests/test_web.py    # 单文件
```

规则变更需同步 `tests/cases/rules/<id>/` 下的正例与负例；缺少样例不影响规则生效，但会失去回归保护。

## 许可

[MIT](LICENSE)
