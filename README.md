# researcher

`researcher` 提供文献检索、wiki 初始化、本地 Markdown 笔记写入与查询。安装基础 CLI 即可操作本地文件。Zotero、gbrain、Obsidian、WebDAV 等扩展可以按需接入。

## 方案 C 开发与安全约定

本轮以独立 CLI 和本地 MCP 共享业务逻辑，Skill 随插件分发。实施前先阅读[安全规范](SECURITY.md)、[架构展望](docs/roadmap.md)和[开发计划](PLANS.md)。开发使用隔离工作树，发布包按文件清单从已提交版本生成。用户设置和凭据存放在 `~/.researcher/`，wiki 保持原位。

## 基础功能与可选扩展

- 文献检索直接访问所选来源。显式选择 arXiv 只需联网，万方和 Semantic Scholar 分别使用各自的密钥。需要补充网页线索时可选用 Jina、Exa 或 Tavily。
- 本地知识库管理：通过 Zotero Web API 读取条目、笔记与全文索引，并对齐已绑定 source 的条目属性；维护 `wiki/` 下的来源、综合笔记、概念、实体、报告和原始附件。
- 附件传递：坚果云通过 HTTPS WebDAV 传递普通文件，并保存 Zotero 存储型附件的 `.zip/.prop` 包；下载统一保存至 `wiki/raw/`。
- `manage write` 创建本地 Markdown，`manage query` 直接查找或读取文件。可选用 Obsidian 编辑笔记和维护属性、标签与链接。
- RAG：通过 gbrain 的 MCP 或 CLI 入口生成 embedding，执行关键词检索、混合 RAG 查询与结构信息提取。
- Office 文档：通过 Office CLI 的 MCP 或 CLI 入口读取、检查和编辑 Word、Excel 与 PowerPoint 文件。
- 论文排版：APA 7 手稿使用 Quarto 的 `apaquarto` 扩展进行渲染与引用核验；不维护自定义 CSL。

检索结果仅作为线索。学术结论应回到原始文献或可核查的来源页面。启用 Zotero 后，已绑定条目的元数据以 Zotero 为准。

## 安装与首次使用

使用 Python 3.11 或更高版本。下载并核对同版本的 wheel 与插件 ZIP 后，在发布目录打开终端。下例用 `uv` 创建隔离安装。CLI 和 MCP 启动时都无需调用 `uv`。

```powershell
uv tool install "./researcher_workbench-0.3.0b1-py3-none-any.whl[mcp]"
researcher --version
researcher config status
researcher config init
researcher config init --yes
researcher manage init
researcher manage init --yes
researcher manage validate --strict
researcher manage stats
```

`config init` 设置用户配置，`manage init` 初始化 wiki。两者都先预览，核对位置后才执行对应的 `--yes` 命令。wiki 默认位于 `~/.agents/wiki/`。初始化会补齐 `AGENTS.md`、六个核心目录和五个原始材料子目录，保留已有文件。指定其他位置见[命令手册](docs/manule.md#manage-init)。

仅使用 CLI 时去掉 `[mcp]`。也可以在自己的虚拟环境里用 `python -m pip install` 安装同一 wheel。只需将该环境的命令目录加入宿主的 `PATH`，无需激活开发环境。插件通过标准输入输出启动 `researcher-mcp`，提供 11 个检索、核查与预览工具。详细步骤见[发布与安装](docs/researcher-distribution.md)和[MCP 手册](docs/mcp.md)。

## 仓库结构

- `src/researcher/` 存放 `researcher`、`researcher-mcp` 两个命令入口与共用业务模块。
- `src/plugin/` 包含插件清单、Skill、参考指南与通用图标。
- `src/config.json` 和 `src/VERSION.json` 分别存放公开默认值、版本与源码基线。
- `test/`、`tools/` 和 `docs/` 分别维护测试、构建校验及开发手册。`dist/<版本>/` 仅保存本地生成的发布物。

## 环境变量

进程环境优先。用户设置位于 `~/.researcher/config.json`，私有值使用 `~/.researcher/.env` 或 `RESEARCHER_ENV` 指定的文件。迁移前先运行 `researcher config migrate`，核对来源和冲突，确认后才加 `--yes`。摘要模型只读 `config.json` 中的 `summarize.model`。详见[配置与迁移](docs/configuration.md)。

| 变量 | 用途 | 环境来源 |
|---|---|---|
| `WIKI_ROOT` | wiki 根目录；未设置时默认 `~/.agents/wiki` | 私有 `.env` 或宿主进程环境变量 |
| `JINA_API_KEY` | Jina MCP 的网页阅读、搜索和内容提取 | Jina MCP 宿主进程环境变量 |
| `EXA_API_KEY` | Exa MCP 的语义检索与研究型发现 | Exa MCP 宿主进程环境变量 |
| `TAVILY_API_KEY` | Tavily MCP 的联网检索 | Tavily MCP 宿主进程环境变量 |
| `SUMMARIZE_API_KEY` | `manage summarize` 的摘要结构化处理 | 私有 `.env` 或宿主进程环境变量 |
| `WFDATA_APP_KEY` | 万方关键词、语义检索与单条详情 | 私有 `.env` 或宿主进程环境变量 |
| `SEMANTIC_SCHOLAR_API_KEY` | Semantic Scholar 学术元数据检索 | 私有 `.env` 或宿主进程环境变量 |
| `ZOTERO_USER_ID` | Zotero Web API 的个人库 ID | 私有 `.env` 或宿主进程环境变量 |
| `ZOTERO_API_KEY` | Zotero Web API 写入与同步 | 私有 `.env` 或宿主进程环境变量 |
| `RESEARCHER_WEBDAV_URL` | Zotero WebDAV 文件夹的 HTTPS 地址 | 私有 `.env` 或宿主进程环境变量 |
| `RESEARCHER_WEBDAV_USER` | WebDAV 用户名 | 私有 `.env` 或宿主进程环境变量 |
| `RESEARCHER_WEBDAV_PASSWORD` | WebDAV 密码或应用密码 | 私有 `.env` 或宿主进程环境变量 |

### 可选应用与服务

| 扩展 | 作用 |
|---|---|
| Obsidian 与 `obsidian-cli` | Markdown 笔记内容、属性、标签、任务和链接维护 |
| Zotero Web API | 条目、笔记、全文索引、标签与元数据同步 |
| Quarto | 文稿渲染、APA 7 排版和引用核验 |
| gbrain（MCP 或 CLI） | embedding、关键词检索、混合 RAG 查询与结构提取 |
| Office CLI（MCP 或 CLI） | Word、Excel、PowerPoint 文件的读取、检查和编辑 |
| Jina、Exa、Tavily MCP | 外部网页与研究线索检索 |
| DeepSeek API | 根据 Zotero 摘要生成单篇来源的结构化总结 |

使用前检查当前宿主提供的 gbrain 与 Office CLI 入口；可通过已配置的 MCP 服务或可执行 CLI 调用，命令和服务配置以所在环境为准。gbrain 的安装与使用方法详见 [gbrain 官方仓库](https://github.com/garrytan/gbrain)。

WebDAV 配置统一使用 `RESEARCHER_WEBDAV_URL`、`RESEARCHER_WEBDAV_USER`、`RESEARCHER_WEBDAV_PASSWORD`；三项需同时填写，URL 是直接指向 Zotero 文件夹的完整 HTTPS 地址。未配置时使用默认坚果云 Zotero 文件夹地址。普通文件通过 `manage upload --remote-path` 指定位置；已有 Zotero 存储型附件以 `--attachment-key` 访问该文件夹根目录中的 `<key>.zip` 与 `<key>.prop`。附件下载文件应保存到 wiki 的 `raw/` 目录。

`manage summarize` 的 API 凭据使用 `SUMMARIZE_API_KEY`；服务地址和超时由环境变量 `SUMMARIZE_API_BASE`、`SUMMARIZE_TIMEOUT` 覆盖 `config.json` 默认值。模型只在 `config.json` 的 `summarize.model` 中配置，当前默认模型为 `deepseek-flash`。

## 知识库操作

下列命令通过已安装的 CLI 运行。外部检索与摘要服务可能计费，请按需调用。完整参数和返回格式见 [命令手册](docs/manule.md)。

### 外部检索

Jina、Exa、Tavily 通过已配置的 MCP 服务直接使用。Python 检索入口依赖 `requests`，支持万方、Semantic Scholar 和 arXiv。解析 wiki 页面属性时另需 `PyYAML`。含汉字的检索词默认优先查询万方。原来显式指定 `cnki` 或 `google_scholar` 的命令需改用现有来源。

```powershell
researcher search --keyword "工作记忆" --source wanfang --collections OpenPeriodical,OpenThesis --year-min 2020 --limit 10
researcher search --keyword "工作记忆与学习成绩有什么关系" --source wanfang --vector --limit 5
researcher search --source wanfang --collection OpenPeriodical --doc-id dbch202004054
researcher search --keyword "quantum optics" --source arxiv
researcher search --keyword "working memory" --source semantic_scholar --limit 10
```

### 本地笔记

```powershell
researcher manage write --path "raw/notes/阅读记录.md" --content "核对文章中的记忆测量方法。"
researcher manage write --path "raw/notes/阅读记录.md" --content "核对文章中的记忆测量方法。" --yes
researcher manage query --keyword "记忆测量"
researcher manage query --path "raw/notes/阅读记录.md"
```

第一条命令预览，第二条只新建文件。查询直接读取本地 wiki，无需网络、数据库或索引。完整的页面格式与参数见[命令手册](docs/manule.md#manage-write-和-manage-query)。

### 本地检查与可选的 Zotero 同步

`manage` 负责 wiki 结构检查、来源页管理、Zotero item 属性对齐和 WebDAV 附件传递：

```powershell
researcher manage stats
researcher manage validate
researcher manage lint
researcher manage list
researcher manage get --source-id source.example
researcher manage filter --has-zotero-key true
researcher manage add --item-key TSGZHJMK --dry-run
researcher manage pull --source-file sources/example.md
researcher manage pull --source-file sources/example.md --yes
researcher manage push --item-key ABCD1234
researcher manage push --item-key ABCD1234 --yes
researcher manage upload --file-path <pdf-path> --remote-path <webdav-path>
researcher manage upload --file-path <pdf-path> --remote-path raw/<filename>.pdf
researcher manage upload --file-path <pdf-path> --attachment-key ABCD1234 --yes
researcher manage download --remote-url <webdav-url> --target-path raw/<filename>.pdf
researcher manage download --remote-url <publisher-download-url> --referer <same-origin-article-url> --target-path raw/<filename>.pdf
researcher manage download --attachment-key ABCD1234 --target-path raw/<filename>.pdf
researcher manage summarize --item-key RM4V9XK8
researcher manage audit --scope all --report reports/researcher-zotero-audit.md
researcher manage merge --keep-item-key ABCD2345 --remove-item-key EFGH6789 --dry-run
researcher manage backfill --scope all --dry-run
researcher manage bind --source-file sources/example.md --item-key ABCD1234 --dry-run
researcher manage refresh --source-file sources/example.md --dry-run
researcher manage publish --source-file sources/example.md --ris metadata.ris --dry-run
researcher manage tag --dry-run
```

`manage pull/push` 默认只预览已唯一绑定的 Zotero 顶层 item 与 source YAML 之间的属性差异；加 `--yes` 才写入。不再传输 Zotero 子笔记或 wiki 正文。`pull` 新增题录字段时保持 YAML 公共基础字段、source 目录字段与扩展字段的分组顺序。
支持对齐可选的 source YAML `zotero_pmid` 与 Zotero `PMID` 字段；PMID 必须是经核实的 1–10 位纯数字，包含早期短编号。

`manage summarize` 只读 Zotero 条目并返回 JSON，不会创建或改写 source 页面；不支持的 Zotero 原生条目类型返回 `unsupported-zotero-item-type`，不会默认归为 `paper`。JSON 的 `yaml`、`bibliography`、`one_sentence_summary`、`key_points` 分别对应 source 页面 YAML 头、题录、一句话总结与关键内容；`abstract` 保留为可核验原文。默认使用 Zotero 的 `abstractNote`，可用 `--abstract` 显式覆盖。纯 URL、Markdown/HTML 单链接等仅含链接而无摘要正文的 `abstractNote` 会被判定为非实质性内容，并回退到唯一绑定 source 的原文提取；两者缺失时，会尝试从唯一绑定 source 的 `raw_path` PDF 前 12 页提取摘要，支持带 `Abstract`/`摘要` 标题、连字符或破折号连接摘要首词的 `Abstract—First` 格式、同一行标题大小写 `Abstract` 加大写句首且无冒号的摘要格式、摘要末尾 `Key points`/`Keywords`/`关键词`/`关键字` 分隔线、多级编号的 `Introduction/Method/Results/Discussion` 等结构化摘要，以及能由标题和清晰版面边界识别的无标签摘要块；双栏 PDF 可依据摘要栏的行距与正文段落间隔截断，避免将相邻栏或摘要后的正文并入摘要；明确标记的摘要跨相邻页时会合并相邻页文本后按现有边界校验；清理学位论文摘要中的独立页眉与罗马数字页码；只有文本层未能提取时才尝试 OCR。

`manage audit` 只读检查 Zotero item 与 `sources/` 的绑定，不审计综合页正文或题录事实；全库审计分页读取 Zotero 顶层条目，`--path`/`--item-key` 子集审计只请求目标 item key，但仍扫描本地 sources 检查重复绑定。`manage lint` 检查必要 YAML 字段及链接格式与断链，可用 `--path` 检查子集。顶层 `search` 与所有 `manage` 命令返回统一 JSON：`success` 表示执行状态，`consistent` 表示一致性；只有 `--strict` 会因一致性问题返回非零。`backfill`、`bind`、`refresh`、`publish` 与 `tag` 均需先预览，再以 `--yes` 确认写入。

`manage merge` 用于在强标识符一致时合并两条 Zotero 顶层记录；先 dry-run 查看字段差异，非空冲突字段须显式指定保留方。待移除项若有附件/子项或 source 绑定，命令会阻止操作。`--yes` 执行时先版本条件更新并核验保留项，再版本条件删除并核验重复项。

`manage summarize` 不把明确的章节目录文本（如 `This chapter contains sections titled:`）当作内容摘要；只接受唯一绑定 source 的 PDF/TXT 中有明确摘要边界的内容，不以首页正文段落替代摘要，仍无法取得时返回结构化错误。

时长校验区分日历年月与持续时间，例如 `April 2022` 与“2022年4月”是同一日历日期，不会被误判为四个月；明确的持续时长仍须由摘要支持。

摘要应保留中介分析实际检验的路径：链式路径中的变量不能被扩写为独立中介，明确不显著的路径不得写成显著。对观察性、相关性、问卷调查或横断面证据，默认只表述关联或预测；统计中介不自动代表因果机制。只有摘要明确提供足以支持因果解释的研究设计与证据时，才使用因果措辞。

总结和关键内容中的普通英文行文会触发两次常规修正、一次最终语言修正和一次证据约束修正；仍未通过时，再用仅含现有 JSON 的短上下文进行一次专用翻译重试。必要专名、缩写和软件包标识符可以保留；最终候选仍有普通英文时返回结构化错误，不输出不合规内容。模型响应的 JSON 内容为空或语法无效时，对相同请求最多重试两次，连续三次仍无效则返回结构化错误，不切换模型或生成替代内容。软件包标识符紧邻“包”“库”“软件包”“程序包”等中文类别词时视为名称；常用 R 接口包名 `rstan` 即使直接接中文动词也视为专名，不触发语言修正重试。

### Obsidian 笔记操作（可选）

Obsidian CLI 只处理 wiki 中 Markdown 笔记的内容层与关系层，不承担 embedding 或 RAG 检索：

```powershell
obsidian read file="笔记名"
obsidian create name="笔记名" content="内容"
obsidian append file="笔记名" content="追加内容"
obsidian property:set name="status" value="done" file="笔记名"
obsidian backlinks file="笔记名"
obsidian tasks daily todo
obsidian tags sort=count counts
```

### gbrain 检索与 RAG（可选）

gbrain 负责知识库向量化、精确或关键词检索、混合 RAG 查询及结构信息提取。以下为 CLI 示例；使用 MCP 时调用当前环境中对应的工具：

```text
gbrain embed
gbrain search "working memory"
gbrain query "工作记忆训练的长期迁移证据" --limit 10
gbrain extract
```

### Office 文档操作

Office CLI 可通过 MCP 或 CLI 入口处理 Word、Excel 与 PowerPoint 文件。先查看当前入口提供的命令或工具说明，再按具体文档格式读取、编辑和验证；论文引用与排版仍以文稿所选的 Quarto 配置为准。

## 文档

- [命令手册](docs/manule.md)
- [通用发布说明](docs/researcher-distribution.md)
- [架构展望](docs/roadmap.md)
- [审计整改说明](docs/researcher-audit-remediation-2026-09-17.md)
- [开发规范](AGENTS.md)
