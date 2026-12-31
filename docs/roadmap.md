# Researcher 架构与展望

Researcher 采用方案 C，组合通用 Skill、独立 CLI 和本地 MCP 服务。CLI 是基础入口，插件为支持该协议的宿主提供工作流和只读工具。可用的命令见[命令手册](cli.md)，工具参数见[MCP 手册](mcp.md)。

## 已实现的使用方式

- 只安装基础 Python 包即可创建 wiki、写入本地笔记、检索本地 Markdown、读取来源页和检查链接。这些操作不需要在线账户或后台服务。
- 搜索论文需要联网。显式指定 `--source arxiv` 时只查询 arXiv，无需密钥。选择万方或 Semantic Scholar 时需要相应的凭据。
- 按需启用 Zotero、WebDAV、摘要服务、Obsidian 或 gbrain。即使没有这些扩展，也可以用正式题名、出版方链接和原文标识符整理来源证据。

## 组件分工

| 组件 | 使用者与职责 | 与其他组件的关系 |
|---|---|---|
| Researcher Skill | 指导助手选择检索来源、核验原文、整理来源页、执行写作与审计流程 | 随插件提供 `SKILL.md`、`references/` 和 `assets/`。优先使用宿主已提供的 Researcher 工具，在允许执行本地命令的环境中也可调用独立 CLI |
| 独立 CLI | 用户或脚本通过 `researcher search`、`researcher manage …` 运行任务 | 解析参数、调用共享业务代码、输出标准 JSON 和退出码。单独安装后即可运行，无需启动 MCP 服务 |
| Researcher MCP 服务 | 宿主发现具有明确名称、参数和返回字段的工具，按授权范围调用 | 校验工具参数，直接调用与 CLI 相同的业务代码，将结果转换为 MCP 响应。服务只开放已定义的操作，不接受任意命令行 |

共享代码负责检索路由、去重、摘要证据选择、Zotero 与来源页绑定、附件传输、配置读取和写入检查。CLI 与 MCP 各自处理输入输出，业务规则只维护一份。技能说明如何判断证据是否充分，以及何时需要用户决定。

文献检索直接使用所选数据源。`manage init`、`manage write` 和 `manage query` 直接操作本地 Markdown 文件。Zotero 同步、WebDAV 传输、Obsidian 编辑、gbrain 嵌入和 RAG、Quarto 与 Office CLI 文档处理均为可选扩展。外部检索工具使用各自的连接与凭据，缺少扩展时仍可使用基础功能。

## 源码分工与依赖方向

CLI 和 MCP 共用 `researcher.main.execute`。CLI 提供检索命令 `search`、`config` 的 3 条子命令和 `manage` 的 25 条子命令。MCP 把 11 个只读工具映射到对应命令。

在 [Python 源码目录](../src/researcher/)中，`search/` 选择检索来源并合并结果，`reading/` 从本地文献提取文本和摘要，`download.py` 处理公开 HTTPS 下载和文件校验。`wiki/` 负责 `manage` 下的 `init`、`write`、`query`、`validate`、`lint`、`list`、`get`、`filter` 和 `stats`。这九条命令和四个本地只读工具可以独立运行。

`extensions/zotero/` 处理书目、来源页绑定、属性同步、笔记和附件包。`extensions/webdav.py` 负责目录认证和文件传输。`extensions/summarize.py` 按条目选择证据，由 `extensions/deepseek.py` 向模型请求摘要。写作、Obsidian 和 gbrain 的使用方法由 Skill 提供。

扩展可以调用基础模块。基础模块不导入扩展，两层都不依赖 CLI 或 MCP 入口。[入口与依赖测试](../test/test_architecture.py)核对命令集合、工具映射和模块的导入方向。

## 从命令到工具

当前 MCP 服务提供 11 个只读工具，工具可用性以宿主实际发现结果为准。文件创建和修改均由 CLI 按各命令的授权规则执行。

| 任务 | 现有 CLI 子命令 | MCP 工具 | 需要保留的行为 |
|---|---|---|---|
| 本地 wiki | `manage init`、`manage write`、`manage query` | 仅 CLI | 预览后创建目录和指南、以排他方式新建笔记、按关键词或路径读取内容 |
| 文献检索 | `search` | `search_papers` | 支持指定来源、多源合并和自动路由，保留主来源、补查来源、文献标识和去重计数 |
| 万方语义检索与详情 | `search --source wanfang --vector`、`search --source wanfang --collection … --doc-id …` | `search_wanfang_sentences`、`get_wanfang_document` | 命中句单独返回。查询详情时按需提供资源库和文献 ID |
| 单篇摘要 | `manage summarize` | `summarize_paper` | 根据 Zotero 条目和可核验证据返回结构化摘要。证据不足时说明原因，摘要工具不写来源页 |
| 查询来源页与检查知识库 | `manage stats`、`manage validate`、`manage get`、`manage lint`、`manage audit` | `wiki_stats`、`validate_wiki`、`get_source`、`lint_wiki`、`audit_bindings` | 分别处理统计、目录结构校验、来源页读取、YAML 与链接检查、Zotero 绑定核查。只读工具直接返回结果，生成报告需另行授权 |
| 对齐属性 | `manage pull`、`manage push` | `preview_pull`、`preview_push` | `pull` 从 Zotero 更新来源页 YAML，`push` 反向更新条目。预览仅列出拟变更的字段和冲突 |

### 从万方命中句到单篇摘要

1. Skill 指导助手用自然语言问题做全文语义检索。展示 `matchedSentence`，用 `sentenceId` 保留命中位置，避免将片段当成论文摘要。
2. 选定文献后，将 `externalIds.WanfangCollection` 和 `paperId` 交给详情工具。只查询选定的记录，避免逐条自动请求。
3. 核对题名、作者、年份和可用的 DOI，确认对应的 Zotero 条目后，用该条目的 item key 调用摘要工具。无法唯一匹配时，列出待核对项。

### 结果与写入约定

- 保持 CLI 的 JSON 字段和含义。MCP 的结构化结果沿用 `schema_version`、`success`、`consistent`、`dry_run`、`items`、`stats` 和 `errors` 等字段。检查执行成功但发现断链时，保留 `success: true` 和 `consistent: false` 两个判断。
- 一次业务请求只选一个执行入口。服务拒绝、计费失败或请求结果不明时，返回可核查的错误，避免自动换用 CLI 重发同一请求。只读请求也可能产生费用。
- 写操作逐项评审。属性同步只处理唯一绑定的 Zotero 顶层条目与来源页。先预览目标、方向、字段和差异，用户明确确认后再核对条目版本与来源页内容。目标或内容发生变化时重新预览。只写入已映射并获准的属性，完成后回读核验。
- 附件上传、下载落盘、条目合并和删除各有不同的影响范围。开放对应工具前，分别确定路径限制、覆盖条件、授权方式及失败后的核查步骤。

## 安装、配置与升级

### 分发方式

沿用同一仓库，分别构建 Python 包和本地插件。独立 CLI 与 MCP 服务由同一 Python 包提供两个启动入口，插件负责分发技能与连接声明。

| 发布物 | 交付内容 | 验证重点 |
|---|---|---|
| Python 包 | 用 `pyproject.toml` 声明依赖与控制台入口，用 `uv` 构建和安装。基础安装提供 CLI，可选依赖提供 MCP 服务 | 在没有技能目录的环境中运行 CLI。安装 MCP 依赖后，宿主能启动服务并发现工具 |
| 本地插件 | GitHub 市场指向 `plugins/researcher/`，其中 `plugin.json` 声明插件身份和版本，`skills/researcher/` 保存工作流材料，`mcp.json` 声明本地服务的启动方式 | 按[安装指南](installation.md)从 GitHub 安装后，在新会话中验证技能加载、工具发现和一次只读调用 |

服务采用本地 `stdio` 连接。宿主启动 MCP 进程，标准输出只传协议消息，诊断信息经脱敏后写入标准错误。宿主应能定位已安装的服务入口，缺少依赖或版本不兼容时提示所需组件和版本。

插件和 Python 包由同一源码基线生成，版本号按各自的发布格式对应。`schema_version` 只描述结果格式。升级插件时保留用户配置和 wiki 数据。终端和自动化脚本统一使用 `researcher`。

### 配置迁移

- 现有私有配置可来自技能目录的 `.env`、`~/.codex/.env` 或 `RESEARCHER_ENV` 指定的文件。迁移时保留显式选择配置文件的能力。
- 用户配置集中到 `~/.researcher/`。`config.json` 保存非敏感偏好，`.env` 保存 Researcher 使用的私有凭据。wiki 数据保持在用户指定的位置，默认路径为 `~/.agents/wiki/`。
- CLI 与 MCP 共用配置解析。允许覆盖的字段依次优先采用显式参数、进程环境变量、用户私有环境文件、用户配置和包内默认值。凭据只从私有环境文件或进程环境读取。`summarize.model` 继续只从配置文件读取。
- 迁移先预览来源、目标、字段名和冲突，用户确认后再写入，并保留原文件以便回退。凭据缺失时指出所需配置项。插件包、工具参数、返回结果、日志和报告中均不得包含密钥或密码。

## 发布验收

每次变更按[工程规则](../AGENTS.md)从任务分支合入 `alpha`，完成核查和清理后再推进到 `beta`。版本、回归与签收记录见[开发计划](PLANS.md)。发布前按[发布说明](researcher-distribution.md)检查独立环境中的 CLI、本地 MCP、插件加载以及已知的拒绝路径。

## 后续决策

- **GitHub 发布**。确认公开的源码范围、历史提交身份、项目许可证和目标仓库。发布物与用户数据分离。详细检查见[安全规范](../SECURITY.md)。
- **MCP 权限**。当前保持只读。若以后增加写入，须单独核定允许的操作、用户授权、预览时效与回读验证，并补齐拒绝路径测试。
- **仓库与分发**。当前同一仓库分别构建两个包。将来根据独立发版需求和维护成本决定是否拆分。
