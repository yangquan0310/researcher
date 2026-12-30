# researcher

`researcher` 是一个面向科研知识库管理的多平台技能仓库。它将文献检索、本地 wiki 知识库管理、Zotero 同步、WebDAV 附件传递、gbrain RAG 检索与 Quarto 论文排版组织为一套可追溯的科研工作流，用于处理研究过程中常见的资料发现、证据归档、笔记关联、知识查询与写作交付问题。

## 方案 C 开发与安全约定

本轮以独立 CLI 和本地 MCP 共享业务逻辑，Skill 随插件分发。实施前先阅读[安全规范](SECURITY.md)、[架构展望](docs/roadmap.md)和[开发计划](PLANS.md)。开发使用隔离工作树，发布包按文件清单从已提交版本生成。用户设置和凭据存放在 `~/.researcher/`，wiki 保持原位。

## 能力边界

- 外部检索：通过 Jina、Exa、Tavily MCP 发现网页与研究线索，通过万方、Semantic Scholar 和 arXiv 检索学术文献。
- 本地知识库管理：通过 Zotero Web API 读取条目、笔记与全文索引，并对齐已绑定 source 的条目属性；维护 `wiki/` 下的来源、综合笔记、概念、实体、报告和原始附件。
- 附件传递：坚果云通过 HTTPS WebDAV 传递普通文件，并保存 Zotero 存储型附件的 `.zip/.prop` 包；下载统一保存至 `wiki/raw/`。
- 笔记内容操作：使用 Obsidian CLI 读取、创建、编辑 Markdown 笔记及其属性、标签、任务和链接。
- RAG：通过 gbrain 的 MCP 或 CLI 入口生成 embedding，执行关键词检索、混合 RAG 查询与结构信息提取。
- Office 文档：通过 Office CLI 的 MCP 或 CLI 入口读取、检查和编辑 Word、Excel 与 PowerPoint 文件。
- 论文排版：APA 7 手稿使用 Quarto 的 `apaquarto` 扩展进行渲染与引用核验；不维护自定义 CSL。

外部检索、wiki 与 Zotero 同步、Obsidian 笔记编辑、gbrain RAG 分别由不同工具负责，不能互相替代。RAG 或检索结果只能作为线索；学术结论仍须回到原始文献、Zotero 条目和来源页面核验。

## 仓库结构

- `src/`：基本功能的唯一事实源，开发与修改均从这里开始。
- `dist/`：由基本功能生成的通用安装包。
- `dist/skills/researcher/`：唯一发布目录，包含可安装的技能内容。
- `docs/`：命令手册、适配说明、开发与维护文档。

## 安装

开发时直接使用 `src/`。建议将 `dist/skills/researcher/` 整个目录安装到用户根目录的 `~/.agents/skills/researcher/`。不同宿主可共享同一安装包，并按自己的技能发现机制加载该目录；安装包不携带凭据配置文件。

## 环境变量

技能根目录的 `config.json` 保存按 `search`、`summarize`、`manage` 分组的非敏感默认值。私有值可由技能根目录 `.env`、用户 Codex `.env` 或 `RESEARCHER_ENV` 指定的文件提供；宿主进程环境变量优先。`.env` 不提交、不打包；MCP 凭据由各 MCP 服务管理。已声明支持的环境变量可覆盖公开配置默认值；摘要模型只由 `config.json` 的 `summarize.model` 决定，不读取环境变量。

| 变量 | 用途 | 环境来源 |
|---|---|---|
| `WIKI_ROOT` | wiki 根目录；未设置时默认 `~/.agents/wiki` | researcher 宿主进程环境变量 |
| `JINA_API_KEY` | Jina MCP 的网页阅读、搜索和内容提取 | Jina MCP 宿主进程环境变量 |
| `EXA_API_KEY` | Exa MCP 的语义检索与研究型发现 | Exa MCP 宿主进程环境变量 |
| `TAVILY_API_KEY` | Tavily MCP 的联网检索 | Tavily MCP 宿主进程环境变量 |
| `SUMMARIZE_API_KEY` | `manage summarize` 的摘要结构化处理 | 私有 `.env` 或宿主进程环境变量 |
| `WFDATA_APP_KEY` | 万方关键词、语义检索与单条详情 | 私有 `.env` 或宿主进程环境变量 |
| `SEMANTIC_SCHOLAR_API_KEY` | Semantic Scholar 学术元数据检索 | researcher 宿主进程环境变量 |
| `ZOTERO_USER_ID` | Zotero Web API 的个人库 ID | researcher 宿主进程环境变量 |
| `ZOTERO_API_KEY` | Zotero Web API 写入与同步 | researcher 宿主进程环境变量 |
| `RESEARCHER_WEBDAV_URL` | Zotero WebDAV 文件夹的 HTTPS 地址 | 私有 `.env` 或宿主进程环境变量 |
| `RESEARCHER_WEBDAV_USER` | WebDAV 用户名 | 私有 `.env` 或宿主进程环境变量 |
| `RESEARCHER_WEBDAV_PASSWORD` | WebDAV 密码或应用密码 | 私有 `.env` 或宿主进程环境变量 |

### 本地应用与服务

| 依赖 | 作用 |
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

以下以开发目录为例，使用 `python src/scripts/main.py`。安装后请将命令中的路径替换为本地技能目录内的 `scripts/main.py`。完整参数和返回格式见 [命令手册](docs/manule.md)。

### 外部检索

Jina、Exa、Tavily 通过已配置的 MCP 服务直接使用。Python 检索入口依赖 `requests`，支持万方、Semantic Scholar 和 arXiv。解析 wiki 页面属性时另需 `PyYAML`。含汉字的检索词默认优先查询万方。原来显式指定 `cnki` 或 `google_scholar` 的命令需改用现有来源。

```powershell
python src/scripts/main.py search --keyword "工作记忆" --source wanfang --collections OpenPeriodical,OpenThesis --year-min 2020 --limit 10
python src/scripts/main.py search --keyword "工作记忆与学习成绩有什么关系" --source wanfang --vector --limit 5
python src/scripts/main.py search --source wanfang --collection OpenPeriodical --doc-id dbch202004054
python src/scripts/main.py search --keyword "quantum optics" --source arxiv
python src/scripts/main.py search --keyword "working memory" --source semantic_scholar --limit 10
```

### manager 与 Zotero 同步

`manage` 负责 wiki 结构检查、来源页管理、Zotero item 属性对齐和 WebDAV 附件传递：

```powershell
python src/scripts/main.py manage stats
python src/scripts/main.py manage validate
python src/scripts/main.py manage lint
python src/scripts/main.py manage list
python src/scripts/main.py manage get --source-id source.example
python src/scripts/main.py manage filter --has-zotero-key true
python src/scripts/main.py manage add --item-key TSGZHJMK --dry-run
python src/scripts/main.py manage pull --source-file sources/example.md
python src/scripts/main.py manage pull --source-file sources/example.md --yes
python src/scripts/main.py manage push --item-key ABCD1234
python src/scripts/main.py manage push --item-key ABCD1234 --yes
python src/scripts/main.py manage upload --file-path <pdf-path> --remote-path <webdav-path>
python src/scripts/main.py manage upload --file-path <pdf-path> --remote-path raw/<filename>.pdf
python src/scripts/main.py manage upload --file-path <pdf-path> --attachment-key ABCD1234 --yes
python src/scripts/main.py manage download --remote-url <webdav-url> --target-path raw/<filename>.pdf
python src/scripts/main.py manage download --remote-url <publisher-download-url> --referer <same-origin-article-url> --target-path raw/<filename>.pdf
python src/scripts/main.py manage download --attachment-key ABCD1234 --target-path raw/<filename>.pdf
python src/scripts/main.py manage summarize --item-key RM4V9XK8
python src/scripts/main.py manage audit --scope all --report reports/researcher-zotero-audit.md
python src/scripts/main.py manage merge --keep-item-key ABCD2345 --remove-item-key EFGH6789 --dry-run
python src/scripts/main.py manage backfill --scope all --dry-run
python src/scripts/main.py manage bind --source-file sources/example.md --item-key ABCD1234 --dry-run
python src/scripts/main.py manage refresh --source-file sources/example.md --dry-run
python src/scripts/main.py manage publish --source-file sources/example.md --ris metadata.ris --dry-run
python src/scripts/main.py manage tag --dry-run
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

### Obsidian 笔记操作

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

### gbrain 检索与 RAG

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
- [架构展望（讨论稿）](docs/roadmap.md)
- [审计整改说明](docs/researcher-audit-remediation-2026-09-17.md)
- [开发规范](AGENTS.md)
