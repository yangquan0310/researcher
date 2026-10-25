# researcher

`researcher` 是一个面向科研知识库管理的多平台技能仓库。它将文献检索、本地 wiki 知识库管理、Zotero 同步、WebDAV 附件传递、gbrain RAG 检索与 Quarto 论文排版组织为一套可追溯的科研工作流，用于处理研究过程中常见的资料发现、证据归档、笔记关联、知识查询与写作交付问题。

## 能力边界

- 外部检索：通过 Jina、Exa、Tavily MCP 发现网页与研究线索，并用 Semantic Scholar 检索和核验论文与引用元数据。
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

开发时直接使用 `src/`。建议将 `dist/skills/researcher/` 整个目录安装到用户根目录的 `~/.agents/skills/researcher/`。安装时保留目标目录已有的 `.env`；发布包只分发非敏感的 `config.json`。不同宿主可共享同一安装包，并按自己的技能发现机制加载该目录。

## 配置

技能根目录的 `config.json` 按模块保存可公开的默认参数；本机未跟踪的 `.env` 只保存密钥、个人路径及私有覆盖值。进程环境变量优先；可用 `RESEARCHER_ENV` 指定其他 `.env` 路径，未指定时依次读取技能根目录 `.env` 与 `~/.codex/.env`。公开仓库与提交记录中不得写入真实密钥、密码或个人绝对路径。

### 环境变量

`RESEARCHER_ENV` 可指向另一份私有 `.env`。其他变量按使用模块列出，组内按名称排序；非敏感默认值见 `config.json`。

| 模块 | 环境变量 | 用途 |
|---|---|---|
| Search | `ARXIV_REQUEST_INTERVAL` | arXiv 请求间隔 |
| Search | `GOOGLE_SCHOLAR_HL` | Google Scholar 语言 |
| Search | `GOOGLE_SCHOLAR_REQUEST_INTERVAL` | Google Scholar 请求间隔 |
| Search | `SEMANTIC_SCHOLAR_API_KEY` | Semantic Scholar 凭据 |
| Search | `SEMANTIC_SCHOLAR_FIELDS` | Semantic Scholar 返回字段 |
| Search | `SEMANTIC_SCHOLAR_REQUEST_INTERVAL` | Semantic Scholar 请求间隔 |
| Summarize | `SUMMARIZE_API_BASE` | 摘要服务地址 |
| Summarize | `SUMMARIZE_API_KEY` | 摘要服务凭据 |
| Summarize | `SUMMARIZE_MODEL` | 模型名称 |
| Summarize | `SUMMARIZE_TIMEOUT` | 请求超时 |
| Manage | `RESEARCHER_WEBDAV_PASSWORD` | WebDAV 密码 |
| Manage | `RESEARCHER_WEBDAV_URL` | Zotero 远端文件夹完整 HTTPS 地址 |
| Manage | `RESEARCHER_WEBDAV_USER` | WebDAV 用户名 |
| Manage | `VALIDATION_FORBIDDEN_ROOT_ITEMS` | `manage validate` 检查的禁止根项目，逗号分隔 |
| Manage | `WIKI_ROOT` | wiki 根目录 |
| Manage | `ZOTERO_API_KEY` | Zotero Web API 凭据 |
| Manage | `ZOTERO_LIBRARY_TYPE` | Zotero 库类型 |
| Manage | `ZOTERO_PULL_EXCLUDED_PARENT_TITLES` | pull 时排除的父项题名 |
| Manage | `ZOTERO_USER_ID` | Zotero 库 ID |
| Manage | `ZOTERO_WEB_API_URL` | Zotero Web API 地址 |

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

WebDAV 配置统一使用 `RESEARCHER_WEBDAV_URL`、`RESEARCHER_WEBDAV_USER`、`RESEARCHER_WEBDAV_PASSWORD`；三项需同时填写，URL 是 Zotero 远端文件夹本身的完整 HTTPS 地址。未配置时使用默认坚果云地址和 `zotero` 子目录。普通文件通过 `manage upload --remote-path` 指定位置；已有 Zotero 存储型附件以 `--attachment-key` 访问对应的 `zotero/<key>.zip` 与 `zotero/<key>.prop`。附件下载文件应保存到 wiki 的 `raw/` 目录。

`manage summarize` 的 API 配置使用 `SUMMARIZE_API_KEY`、`SUMMARIZE_API_BASE`、`SUMMARIZE_MODEL` 和 `SUMMARIZE_TIMEOUT`；默认服务为 DeepSeek。

## 知识库操作

以下以开发目录为例，使用 `python src/scripts/main.py`。安装后请将命令中的路径替换为本地技能目录内的 `scripts/main.py`。完整参数和返回格式见 [命令手册](docs/manule.md)。

### 外部检索

Jina、Exa、Tavily 通过已配置的 MCP 服务直接使用。Semantic Scholar 及脚本化检索使用 Python 入口：

```powershell
python src/scripts/main.py search --keyword "working memory" --limit 10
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
python src/scripts/main.py manage download --attachment-key ABCD1234 --target-path raw/<filename>.pdf
python src/scripts/main.py manage summarize --item-key RM4V9XK8
python src/scripts/main.py manage audit --scope all --report reports/researcher-zotero-audit.md
python src/scripts/main.py manage backfill --scope all --dry-run
python src/scripts/main.py manage bind --source-file sources/example.md --item-key ABCD1234 --dry-run
python src/scripts/main.py manage remove --keep-item-key ABCD1234 --remove-item-key EFGH5678 --dry-run
python src/scripts/main.py manage refresh --source-file sources/example.md --dry-run
python src/scripts/main.py manage publish --source-file sources/example.md --ris metadata.ris --dry-run
python src/scripts/main.py manage tag --dry-run
```

`manage pull/push` 默认只预览已唯一绑定的 Zotero 顶层 item 与 source YAML 之间的属性差异；加 `--yes` 才写入。不再传输 Zotero 子笔记或 wiki 正文。
支持对齐可选的 source YAML `zotero_pmid` 与 Zotero `PMID` 字段；PMID 必须是经核实的纯数字。

`manage summarize` 只读 Zotero 条目并返回 JSON，不会创建或改写 source 页面。JSON 的 `yaml`、`bibliography`、`one_sentence_summary`、`key_points` 分别对应 source 页面 YAML 头、题录、一句话总结与关键内容；`abstract` 保留为可核验原文。默认使用 Zotero 的 `abstractNote`，可用 `--abstract` 显式覆盖。两者缺失时，会尝试从唯一绑定 source 的 `raw_path` PDF 前 12 页提取摘要，支持带 `Abstract`/`摘要` 标题、摘要末尾 `Key points`/`Keywords`/`关键词`/`关键字` 分隔线、多级编号的 `Introduction/Method/Results/Discussion` 等结构化摘要，以及能由标题和清晰版面边界识别的无标签摘要块；清理学位论文摘要中的独立页眉与罗马数字页码；只有文本层未能提取时才尝试 OCR。

`manage audit` 只读检查 Zotero item 与 `sources/` 的绑定，不审计综合页正文或题录事实；全库审计分页读取 Zotero 顶层条目，`--path`/`--item-key` 子集审计只请求目标 item key，但仍扫描本地 sources 检查重复绑定。`manage lint` 检查必要 YAML 字段及链接格式与断链，可用 `--path` 检查子集。顶层 `search` 与所有 `manage` 命令返回统一 JSON：`success` 表示执行状态，`consistent` 表示一致性；只有 `--strict` 会因一致性问题返回非零。`backfill`、`bind`、`refresh`、`publish` 与 `tag` 均需先预览，再以 `--yes` 确认写入。

`manage remove` 只对 DOI、题名、年份、原生条目类型及作者身份强匹配的重复 Zotero 顶层条目开放；待删除项有子项、source 绑定或未保全标签/集合时阻止删除。默认预览，确认后须加 `--yes`。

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
- [审计整改说明](docs/researcher-audit-remediation-2026-09-17.md)
- [开发规范](AGENTS.md)
