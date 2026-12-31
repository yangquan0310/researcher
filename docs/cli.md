# Researcher 命令手册

安装 [Researcher 独立 CLI](../README.md) 后，直接运行 `researcher`。运行时无需 uv、Skill 或 MCP。用 `researcher --version` 查看版本，用 `researcher manage write --help` 查看某个命令的用法。

| 要完成的工作 | 入口 | 使用条件 |
|---|---|---|
| 初始化 wiki、新建和查询笔记 | [manage init](#manage-init)、[manage write 和 manage query](#manage-write-和-manage-query) | 本地目录，无需账号、网络或数据库 |
| 校验目录、检查笔记、列出来源 | [本地检查与统计](#本地检查与统计) | 本地 wiki |
| 设置默认目录、管理凭据 | [config](#config) | 本机用户配置 |
| 在线检索文献 | [search](#search) | 网络及所选来源要求的凭据 |
| 导入、摘要、核对绑定、同步与去重 | [Zotero 扩展](#zotero-扩展) | Zotero Web API，生成摘要还需要摘要服务 |
| 下载原文、上传文件或替换附件包 | [文件传输](#文件传输) | 公开 HTTPS 地址、WebDAV 或 Zotero 个人库加 WebDAV，依操作而定 |
| 自动化判断成功、冲突和失败 | [返回格式与退出码](#返回格式与退出码) | 读取 JSON 和进程退出码 |

Zotero、WebDAV、Obsidian 和 gbrain 均为可选扩展。本地笔记命令直接读写 Markdown，不启动这些服务，也不触发同步。外部检索、题录读取和摘要请求会向相应服务发送数据，可能计费。实际写入使用 CLI，[MCP](mcp.md) 只开放选定的只读与预览工具。

**执行前先核对写入方式。** 以下示例逐条使用。`ABCD1234` 等条目键、文献编号、文件名和网址均为演示值，请按实际对象替换。请勿把密钥、密码或含认证参数的链接写入命令行。传入正文前，留意终端历史记录和进程参数可能暴露内容。

| 命令 | 怎样预览 | 怎样写入 |
|---|---|---|
| `config init`、`config migrate`、`manage init`、`manage write` | 默认预览，也可加 `--dry-run` | 加 `--yes`，与 `--dry-run` 互斥 |
| `manage pull`、`push`、`bind`、`refresh`、`backfill`、`publish`、`tag`、`merge`、`remove`、`reparent`、`detach` | 默认预览，显式 `--dry-run` 优先 | 核对对象、范围与差异并获准后，加 `--yes`，去掉 `--dry-run` |
| `manage add`、普通 `manage upload` | 必须加 `--dry-run` | 去掉 `--dry-run` 即写入，无需 `--yes` |
| `manage upload --attachment-key` | 必须同时加 `--dry-run --yes` | 保留 `--yes`，去掉 `--dry-run` 即替换远端附件包 |
| `manage audit` | 不带 `--report` 时只读 | 指定 `--report` 即写本地报告 |
| `manage download` | 无预览选项 | 下载并校验通过后直接写入目标 |

预览可能读取在线数据。`--yes` 仅用于向 CLI 确认操作，涉及外部变更、删除或覆盖时，须先取得相应授权。

## `manage init`

先查看目标根目录 `wiki_root`、逐项计划 `items` 和冲突 `conflicts`。

```powershell
researcher manage init
```

确认位置和计划后，补齐缺失项并检查基础结构。

```powershell
researcher manage init --yes
researcher manage validate --strict
```

默认目录按 `WIKI_ROOT`、用户配置 `manage.wiki_root`、包内默认值 `~/.agents/wiki` 的顺序确定。用 `--path` 为本次初始化指定本地绝对路径、`~/` 下的路径或相对当前工作目录的路径。

```powershell
researcher manage init --path "./research-wiki" --dry-run
```

确认时保留相同的 `--path` 并改用 `--yes`。**`--path` 不会更改默认目录。** 后续命令要使用新位置，请先在[用户配置](configuration.md)中设置对应的绝对路径或以 `~/` 开头的路径，再用 `researcher manage stats` 核对 `stats.wiki_root`。

- 新库包含 [`AGENTS.md` 指南](../src/researcher/wiki/wiki-guide.md)、`raw/`、`sources/`、`syntheses/`、`concepts/`、`entities/`、`reports/`。`raw/` 下另建 `articles/`、`papers/`、`books/`、`notes/` 和 `assets/`。
- `stats` 中的 `existing`、`pending`、`created`、`conflicts` 分别统计已有、待建、已建和冲突项。再次执行会保留已有指南、笔记和其他目录。
- 请选择本地卷下的子目录。卷根、网络盘、`~/.researcher/` 及其子目录均不可用。预检发现文件与目录类型冲突、符号链接或目录联接时停止。若实际创建途中失败，先核对已创建的项目，再重新预览。

## `manage write` 和 `manage query`

在已初始化的 wiki 中预览一条原始笔记。`--path` 使用相对 wiki 根目录的路径，目标应为六个内容目录内的普通 `.md` 文件。目标父目录须已存在。隐藏路径及 `AGENTS.md`、`AGENTS.override.md` 不作为笔记读写。

```powershell
researcher manage write --path "raw/notes/阅读记录.md" --content "核对文中使用的记忆测量方法。"
```

检查 `items` 返回的 `path`、`id` 和 `title` 后，加 `--yes` 新建笔记。目标已存在或页面 `id` 重复时停止，保留原文件。

```powershell
researcher manage write --path "raw/notes/阅读记录.md" --content "核对文中使用的记忆测量方法。" --yes
researcher manage query --keyword "记忆测量" --limit 5
researcher manage query --path "raw/notes/阅读记录.md"
```

- `write` 在 `raw/notes/` 可直接接收普通正文，自动生成标题、标识符、时间、`rawType: note` 和相对路径。其他目录须用 `--content` 提供含 YAML 头和正文的完整 Markdown。
- 完整笔记依次填写 `title`、`pageType`、`id`、`createdAt`、`updatedAt` 和[对应目录的必填字段](../src/researcher/wiki/wiki-guide.md)。例如来源页的 `pageType` 为 `source`，`id` 可用 `source.example`。时间使用 `YYYY-MM-DDTHH:MM:SS+08:00`。本地来源页可省略 Zotero 字段，启用同步时同时填写 `zotero_item_key` 和 `zotero_type`。
- 若内容以 `---` 开头，用 `--content=` 传值。在 PowerShell 中可先用 `$page = Get-Content -Raw -Encoding utf8 ./draft.md` 读取已核对的草稿，再用 `researcher manage write --path sources/example.md "--content=$page"` 预览。
- `query` 必须在 `--keyword` 和 `--path` 中选择一种。关键词查询递归扫描六个目录，按字面查找标题和正文，忽略大小写。每页只返回第一条命中，含 `path`、`title`、`snippet`。默认返回全部命中页，`--limit` 可限定为正整数。
- 路径查询将该页的 Markdown 放在 `items[0].content`，不接受 `--limit`。两种查询都在 `stats.count` 返回页数。输出经过脱敏，保存原件时请使用本地文件。

## 本地检查与统计

```powershell
researcher manage validate --strict
researcher manage validate --source-wiki "./archive-wiki"
researcher manage lint --strict
researcher manage lint --path sources/example.md --path "raw/notes/阅读记录.md"
researcher manage list
researcher manage get --source-id source.example
researcher manage filter --has-zotero-key true --has-doi false --page-type source
researcher manage stats
```

| 命令 | 核查范围与结果 |
|---|---|
| `validate` | 核对六个核心目录、根目录的 `AGENTS.md` 及配置禁用的根目录项。`--source-wiki` 另按相对路径检查源库文件是否存在于当前库，列出 `source_file_missing`。跳过源库根目录的 `WIKI.md`、`inbox.md` 与 `.openclaw-wiki/`，不比较文件内容。 |
| `lint` | 默认检查六个目录中 Markdown 的必要 YAML 字段、格式、重复键、wikilink 和本地 Markdown 链接的语法与断链。可重复传 `--path` 选择相对目录或文件。结果含 `pages_scanned`、`issue_count` 和 `issues`。 |
| `list` | 列出 `sources/` 直属且有 `id` 的 Markdown 页面，跳过 `index.md` 和文件名以 `_` 开头的页面。`count` 为数量，`sources` 与 `items` 为页面摘要。 |
| `get` | 在上述清单中按 `--source-id` 查找，返回 `source.frontmatter`、最多 500 个字符的 `source.body_preview` 及文件信息。需要整页时用 `query --path`。 |
| `filter` | 在同一清单中按条件取交集。`--has-zotero-key` 和 `--has-doi` 分别检查 `zotero_item_key` 和 `zotero_doi` 是否有值，参数写 `true` 或 `false`。`--page-type` 匹配 `pageType`，不扩展扫描目录。 |
| `stats` | 统计来源页及其绑定和 DOI 数量、综合页等目录的直属 Markdown 数量、`raw/papers/` 直属 PDF 数量。 |

`validate` 和 `lint` 检查通过只说明上述项目符合要求。题录、原文与结论需逐项核实。自动化检查可使用 [`--strict`](#返回格式与退出码)。

## `config`

```powershell
researcher config status
researcher config init
researcher config migrate
```

- `status` 只检查配置来源和字段状态，不连接服务验证账号。
- `init` 预览创建 `~/.researcher/` 和缺少的 `config.json`。核对后加 `--yes` 执行，保留已有文件。创建 wiki 另用 `manage init`。
- `migrate` 预览把旧文件中允许迁移的应用凭据复制到 `~/.researcher/.env`。核对来源、字段、目标和冲突后才加 `--yes`。原文件保留。

进程变量优先。显式指定 `RESEARCHER_ENV` 时只读取该环境文件，缺失或无效会报错。未指定时优先读取 `~/.researcher/.env`，仅在它不存在时兼容旧凭据。用户 `config.json` 只存非敏感设置。配置项、权限和八项迁移清单见[配置与迁移](configuration.md)。

## `search`

文献检索将 `--keyword` 指定的检索词发给所选服务，返回题录或命中句，不读写 wiki。只想查本地笔记时使用 `manage query`。

```powershell
researcher search --source arxiv --keyword "quantum optics" --limit 10
researcher search --source semantic_scholar --keyword "working memory" --year-min 2020 --year-max 2025
researcher search --sources "wanfang,semantic_scholar" --keyword "认知负荷"
researcher search --keyword "working memory"
```

| `--source` | 凭据 | 单次请求上限 |
|---|---|---|
| `arxiv` | 无需 API key | 50 条 |
| `semantic_scholar` | `SEMANTIC_SCHOLAR_API_KEY` | 100 条 |
| `wanfang` | `WFDATA_APP_KEY` | 50 条 |

- `--source` 指定单一来源，`--sources` 指定逗号分隔的多来源，两者互斥。多来源按列出的顺序检索，重复来源只查一次。
- 不指定来源时，含汉字的检索词先查万方，含 `quantum`、`theorem`、`preprint` 等特征词的英文检索先查 arXiv。主来源成功但条数不足时，会向 Semantic Scholar 请求差额，需具备该来源的密钥。其余情况只查 Semantic Scholar。请求出错时返回失败。
- `--limit` 以正整数指定每个来源的请求条数，包内默认 20，万方可用 `search.wanfang.rows` 调整。多来源合计可能超过此值。`--year-min` 和 `--year-max` 设定含边界的起止年份，可只传一端。arXiv 在取回结果后按已知年份筛选。
- `items` 与 `papers` 返回相同的文献列表，`primary_engine` 和 `fallback_used` 标明来源与补查情况。程序优先用 DOI 去重，缺失时依次使用来源内的文献标识和规范化题名，保留首次结果。`stats.papers_count` 是返回条数，`stats.deduplicated_count` 是去除的重复条数。

### 万方关键词、语义和详情

以下专用参数均须指定 `--source wanfang`。

```powershell
researcher search --source wanfang --keyword "工作记忆" --collections "OpenPeriodical,OpenThesis" --start 0 --year-min 2020 --limit 10
researcher search --source wanfang --keyword "工作记忆与学习成绩有什么关系" --vector --collections OpenPeriodicalFulltext --limit 5
researcher search --source wanfang --collection OpenPeriodical --doc-id DEMO0001
```

| 方式 | 输入与返回 |
|---|---|
| 关键词 | `--keyword` 可用关键词或 PQ 表达式。`--collections` 接受逗号分隔的资源库名，默认 `OpenPeriodical`。`--start` 为从 0 开始的偏移量。 |
| 语义 | `--vector` 配合 `--keyword` 和全文库，默认 `OpenPeriodicalFulltext`。不支持偏移量和年份筛选。`matchedSentence` 和 `sentenceId` 记录首条命中句及编号，去重后可能少于请求条数。 |
| 详情 | 取上一步同一结果的 `externalIds.WanfangCollection` 和 `paperId`，分别传入 `--collection` 与 `--doc-id`。勿传 `sentenceId`。详情与 `--keyword`、`--collections`、`--vector`、`--start` 和年份参数互斥。语义检索不会自动请求详情。 |

## Zotero 扩展

以下命令使用 Zotero Web API。先按[配置说明](configuration.md)设置 `ZOTERO_USER_ID`、`ZOTERO_API_KEY` 和对应的个人库或群组库，确认权限与目标。无需启动 Zotero Desktop。用 `--item-key` 指定顶层书目条目，用 `--attachment-key` 指定附件。它们都是 8 位字母或数字，与本地页面 `id` 不同。

### `manage add`

从已有 Zotero 条目创建初始来源页。**务必先加 `--dry-run` 预览。** 确认后去掉该参数即写入，本命令不接受 `--yes`。

```powershell
researcher manage add --item-key ABCD1234 --dry-run
researcher manage add --item-key ABCD1234 --slug example --no-fulltext --dry-run
```

- `--slug` 指定不含目录和扩展名的页面短名。`--title` 指定正式题名，`--note-title` 可补充别名，题名缺失时也可作为后备标题。
- 默认查找 PDF 附件，若有可用的 Zotero 全文索引，可将文本保存为 `raw/example-zotero-fulltext.txt` 一类的文件。`--no-fulltext` 跳过索引提取。需要原始 PDF 时使用 [`manage download`](#manage-download)。
- 预览时核对 `file`、`source_id`、`raw_path` 和 `fulltext_chars`。命令在 `sources/` 直属来源清单中发现重复绑定或目标页已存在时默认拒绝。`--overwrite` 会跳过这两项保护，先核对路径、已有正文和绑定。索引文本也可能覆盖同名文件。
- 初始页面仍需根据原文核验题录、摘要和证据链接。通用本地来源笔记可直接用 `manage write` 创建。

### `manage summarize`

```powershell
researcher manage summarize --item-key ABCD1234
```

需要 Zotero 和 `SUMMARIZE_API_KEY`。命令读取条目与 PDF 附件信息，将选定的摘要文本发给配置的摘要服务，默认使用 DeepSeek。发送前确认资料允许提交。命令只返回候选内容，不创建来源页或修改 Zotero。

1. 命令始终核对 Zotero 条目。返回的键与请求不符或条目不是有效的顶层书目时，命令停止。`--abstract` 规范化后非空时，命令直接采用这段文本，视为使用者已核验的完整摘要，不对它做损坏筛查。
2. 未指定 `--abstract` 或规范化后为空时，命令自动取材，优先读取 Zotero 的 `abstractNote`。若摘要缺失、疑似截断、识别损坏、内容不足或明显过短，命令会尝试从本地提取摘要。它递归检查 `sources/` 及其子目录，只使用唯一绑定来源页的 `raw_path`。支持 PDF 前 12 页、TXT 和明确标出摘要的 BioC/JATS XML。扫描件 OCR 还需 Tesseract 和对应语言数据。自动取材时跳过空值标记、纯链接列表（含编号或项目符号）、章节目录、截断或损坏的候选。找不到合格替代时保留可用的 Zotero 短摘要。没有可用摘要时返回失败，不请求模型。
3. `abstract`、`abstract_source` 和 `abstract_evidence_path` 说明实际证据及路径。`yaml`、`bibliography`、`one_sentence_summary`、`key_points` 对应来源页的 YAML、题录、一句话总结和关键内容。`zotero_attachment` 与 `deepseek` 提供附件和模型状态。
4. 一句话总结至多 80 字。关键内容以 3–7 条为目标，最多保留 7 条。核对术语、数量、研究设计和结论强度，避免把相关性写成因果关系。若条目已唯一绑定来源页，候选 YAML 沿用已有标识符、创建时间、别名、合法的 `raw_path` 和兼容的细分类别。新推断的 `zotero_type` 仍需查证。摘要提取和生成校验规则见[摘要工具参考](../plugins/researcher/skills/researcher/references/summarize-tool-reference.md)。

### `manage audit`

审计 Zotero 顶层书目与来源页的一一绑定、无效键、重复绑定、缺页和现有反向标签冲突。缺少可选的反向标签本身不影响一致性。审计不检查题录内容、综合页或学术结论。

```powershell
researcher manage audit --scope all --strict
researcher manage audit --collection-key MNOP3456 --details
researcher manage audit --path sources/example.md --item-key ABCD1234
```

- 默认范围为 `all`。`--scope` 标记范围，实际筛选使用 `--collection-key`、`--path` 或 `--item-key`。集合审计只反映该集合。可重复指定 `--path` 或 `--item-key`，按并集选择子集，同时扫描本地来源页检查绑定唯一性。子集的 `stats.coverage` 为 `subset`。
- `--details` 展开逐页 `bindings`、缺页清单和可选的标签提示。子集会自动展开。`--json` 为兼容参数，默认已输出 JSON。服务访问受阻时查看 `errors`。
- 本地未绑定的学术笔记可以正常使用。执行 Zotero 绑定审计时，未绑定页会列为待核对项。仅当 `zotero_item_key` 和 `zotero_type` 均为空，且 `## 题录` 中明确列出 `- 来源性质：非学术文献` 时，才豁免绑定。

需要保存完整的本次审计明细时，先核对输出路径。**`--report` 直接写入或覆盖 `reports/` 下的 Markdown 文件**，无 `--dry-run` 或 `--yes`。成功输出的 `report_path` 指向报告。

```powershell
researcher manage audit --scope all --report reports/zotero-audit.md
```

### `manage bind`、`refresh`、`backfill` 和 `tag`

以下命令默认预览。先检查 `items`、`conflicts` 和 `errors`，逐项确认后再将 `--dry-run` 换成 `--yes`。

```powershell
researcher manage bind --source-file sources/example.md --item-key ABCD1234 --dry-run
researcher manage refresh --source-file sources/example.md --dry-run
researcher manage backfill --collection-key MNOP3456 --dry-run
researcher manage tag --from-report reports/zotero-audit.md --dry-run
```

| 命令 | 目标与写入行为 |
|---|---|
| `bind` | 必须同时提供 `--source-file` 和 `--item-key`。核对题名与标识符后，将已有来源页绑定到已核实的顶层条目。先确认该条目没有绑定其他来源页。 |
| `refresh` | 按 `--from-report`、`--source-file`、`--item-key` 的优先顺序选择来源页。指定的报告不存在、没有可识别的键或未匹配到页面时，返回 `source-not-found`，不刷新任何页。**不加筛选会遍历全部来源页。** 与 `bind` 一样，仅更新可用的题名、条目键、类型、citekey、DOI 和更新时间，保留人工正文。 |
| `backfill` | 先按 `--scope all` 或指定的 `--collection-key` 审计，再逐项调用导入逻辑补建缺页。`--from-report` 提取的键与本次缺页键取**并集**，可能扩大范围。核对 `stats.planned` 和每个条目的 `file`、`raw_path`。 |
| `tag` | 未指定报告时，为全库审计中缺少反向标签的条目补加 `wiki:source.example` 一类标签。指定 `--from-report` 后，只处理报告列出且审计确认缺标签的条目。报告不存在或没有可识别的键时，不执行审计或补标签。写入保留已有标签，必须取得有效的条目版本并按该版本提交。 |

`--from-report` 读取 `reports/` 下的 `.md` 或 `.json`。Markdown 按八位字母数字串提取候选键，JSON 读取 `items` 和 `conflicts` 各行的 `key`。使用前核对文件内容和实际预览范围。批量操作可能部分完成，失败时先查逐条结果。

### `manage publish`

根据来源页和经核验的单条 RIS 或 BibTeX 文件创建 Zotero 顶层书目，再将返回的条目绑定到本地来源页。

```powershell
researcher manage publish --source-file sources/example.md --ris "./metadata.ris" --dry-run
researcher manage publish --source-file sources/example.md --bibtex "./metadata.bib" --dry-run
```

- 提供 `--source-file` 和一种交换文件。来源页或交换文件须提供 DOI、arXiv、PMID、ISBN 中至少一种强标识符。若已有有效绑定、检出重复条目，或强标识符、ISSN、题名、年份核对不符，命令会阻止创建。
- 核查已有绑定时，只有 Zotero 对该键的查询返回 HTTP 404 才继续按标识符查重。若返回空对象、附件、笔记、批注、键不符的条目、已删除条目或带有父项的书目，命令会停止。认证或服务失败也会中止创建。
- 在 `items` 中核对 `payload` 的类型、题名、作者顺序、年份、识别码及其他字段。图书的 BibTeX `pages` 或 `pagetotal` 映射到 `numPages`，章节和期刊的页码范围使用 `pages`。
- 获准后将 `--dry-run` 改为 `--yes`。若创建结果不明或本地回写失败，按强标识符核对 Zotero 和错误中可能返回的 `created_item_key`。远端条目可能已经建立，避免重复提交。

### `manage pull` 和 `manage push`

对齐唯一绑定的 `sources/` 来源页 YAML 与 Zotero 顶层书目属性。至少传一个 `--source-file` 或 `--item-key`。两者同时提供时，必须指向同一条目。同步不传输笔记正文、子笔记、标签或附件。

联网前，命令递归检查 `sources/`。即使只选一个文件，子目录中的重复绑定也会阻止同步。目标页的 YAML 分隔行不明确、页面类型或标识符不符合要求时，请先修正来源页。写入前会再次核对绑定和 YAML 属性，若读取期间发生变化，须重新预览。

```powershell
researcher manage pull --source-file sources/example.md
researcher manage push --item-key ABCD1234
researcher manage push --source-file sources/example.md --clear-field zotero_volume --dry-run
researcher manage push --source-file sources/example.md --replace-issn --dry-run
```

- `pull` 从 Zotero 更新本地 YAML。Zotero 字段为空时保留来源页已有值并报告冲突。预览有待处理差异时也可能返回 `consistent: false`。确认后加 `--yes` 可写入其他无冲突字段，检查 `stats.written` 和剩余冲突。
- `push` 从本地 YAML 更新 Zotero。依据原件核实并获准后，核对 `items` 中的 `changes`、`clear_fields` 和 `unsupported_fields`。实际提交要求条目版本为正整数。响应外层与 `data` 同时给出版本时，两者必须一致。加 `--yes` 后按版本条件提交局部更新并回读。
- 两个命令读取时都核对条目键和顶层书目身份。`push` 写后还会回读核对身份和已改字段。若版本冲突或回读不符，先检查远端状态。

| 同步范围 | 来源页字段 |
|---|---|
| 常规题录 | `title`、`zotero_publication_title`、`zotero_volume`、`zotero_issue`、`zotero_pages`、`zotero_publisher`、`zotero_place`、`zotero_edition`、`zotero_series`、`zotero_num_pages` |
| 识别码与链接 | `zotero_doi`、`zotero_pmid`、`zotero_issn`、`zotero_isbn`、`zotero_url` |
| 来源页显式声明后参与拉取的可选字段 | `zotero_abstract`、`zotero_date`、`zotero_creators`、`zotero_item_type`、`zotero_proceedings_title`、`zotero_conference_name`、`zotero_event_place`、`zotero_university`、`zotero_thesis_type` |
| 仅从 Zotero 对齐 | `zotero_item_key`、`zotero_type` 和可用的 `zotero_citekey` |

`zotero_publication_title` 对期刊文章、书籍章节和会议论文分别对应 `publicationTitle`、`bookTitle` 和 `proceedingsTitle`。`zotero_type` 表示来源内容分类，`zotero_item_type` 指 Zotero 原生类型。切换类型时检查字段是否受支持及是否会丢失原值。`zotero_date` 按日期原值同步。`zotero_creators` 可更新作者等责任者列表，须核对角色与顺序。`zotero_abstract` 只放依据原文核实的完整摘要。

`push` 默认跳过空值。要清除远端属性，可重复传 `--clear-field`，参数使用对应的来源页字段名，要求来源端为空且属于支持的映射字段。清除 `zotero_creators` 时提交空列表，并回读核对 `creators` 是否为空列表。不能清除 `zotero_item_type`。来源页 ISSN 是远端多值集合的子集时，默认保留远端值。涉及丢失其他编号的冲突会阻止写入，只有核实完整编号集合并明确授权后，才可用 `--replace-issn` 进行整组替换。

### `manage reparent` 和 `manage detach`

```powershell
researcher manage reparent --attachment-key IJKL9012 --from-parent-item-key EFGH5678 --parent-item-key ABCD1234 --dry-run
researcher manage detach --attachment-key IJKL9012 --from-parent-item-key EFGH5678 --dry-run
```

两者均核对附件与当前父项 `--from-parent-item-key`。`reparent` 用 `--parent-item-key` 指定另一个有效的顶层书目。`detach` 将附件变为顶层附件，支持导入文件、链接文件或 PDF 导入快照。核对附件、当前父项、目标和版本后，将 `--dry-run` 改为 `--yes`，只更新 `parentItem` 并回读。写入前和回读时均核对返回的键、附件类型、删除状态和父项。回读不符时先人工核查，不要重复提交。附件文件内容保持不变。

### `manage merge` 和 `manage remove`

**确认执行后，两个命令都会删除指定的 Zotero 条目。** 先分别核实 `--keep-item-key` 保留项和 `--remove-item-key` 待移除项。两者必须为不同的顶层书目，至少共享一种强标识符，其他强标识符不得矛盾。待移除项必须没有附件、笔记等子项，也没有绑定的来源页。命令不迁移子项或改写 wiki。

```powershell
researcher manage merge --keep-item-key ABCD1234 --remove-item-key EFGH5678 --dry-run
researcher manage remove --keep-item-key ABCD1234 --remove-item-key EFGH5678 --dry-run
```

- `merge` 要求书目类型相同。若有待裁定字段，按预览列出的 Zotero 字段名逐个加 `--prefer-keep-field` 或 `--prefer-remove-field`，可重复指定。只能裁定实际冲突字段，每个字段只选一方。重新预览并核对 `patch`。
- `remove` 只删除完全重复项。除 `key`、`version`、`dateAdded`、`dateModified` 外，两条记录的所有字段都必须相同。
- 明确获准后，只对选定的操作将 `--dry-run` 改为 `--yes`。合并时先按版本条件更新有变化的保留项并回读，再按版本条件删除重复项。两种操作都核对活动列表和删除记录。中途失败时保留项可能已更新，请先复查两条记录。

## 文件传输

公开 HTTPS 文件下载无需 WebDAV。使用 WebDAV 时须在同一配置来源中提供 `RESEARCHER_WEBDAV_URL`、`RESEARCHER_WEBDAV_USER` 和 `RESEARCHER_WEBDAV_PASSWORD`。按附件键传输还需要 Zotero 个人库及其已有的存储型附件，使用该库对应的 WebDAV 目录。

单个文件和附件压缩包上限均为 512 MiB。普通文件模式不可直接读写 WebDAV 根目录中按八位附件键命名的 `.zip` 和 `.prop` 文件。目录、链接与认证范围见[业务服务和文件边界](service-safety.md)。

### `manage upload`

`--file-path` 指定已存在的本地普通文件。可从 wiki 之外选取。两种上传方式的确认规则不同。

**普通 WebDAV 文件**使用 `--dry-run` 预览本地文件和目标路径。`--remote-path` 相对于配置的 WebDAV 目录，省略时使用本地文件名。预览不验证远端权限或同名文件。核对后去掉 `--dry-run` 即直接上传，可能覆盖远端同名文件。

```powershell
researcher manage upload --file-path "./paper.pdf" --remote-path "incoming/paper.pdf" --dry-run
```

**替换 Zotero 附件包**使用 `--attachment-key`，不能同时指定 `--remote-path`。预览必须同时传入 `--dry-run --yes`。缺少 `--yes` 会被拒绝，单独传 `--yes` 则会直接写入。预览会访问 Zotero 和 WebDAV，返回 `filename` 及 `remote_paths`。

```powershell
researcher manage upload --file-path "./paper.pdf" --attachment-key IJKL9012 --dry-run --yes
researcher manage upload --file-path "./paper.pdf" --attachment-key IJKL9012 --attachment-filename "Verified title.pdf" --dry-run --yes
```

默认用 Zotero 附件文件名，缺失时用本地文件名。`--attachment-filename` 只能指定文件名，不能包含目录。确认替换后保留 `--yes`、去掉 `--dry-run`。命令写入附件包，回读并核对归档、文件名和校验和，再按版本条件更新附件元数据。中途失败时，会尝试恢复 `.zip` 和 `.prop`，分别回读核对原始内容或原本缺失的状态。请检查 `recovered` 并另行核对 Zotero 条目。

### `manage download`

**直接写入本地文件，已有同名文件可能被覆盖。** `--target-path` 必须指向 wiki 的 `raw/` 下的文件。命令会补建目标父目录。请先核对下载权限和保存路径，选择尚未使用的文件名。

```powershell
researcher manage download --remote-url "https://publisher.example/paper.pdf" --target-path raw/papers/example.pdf
researcher manage download --remote-url "https://publisher.example/article.pdf" --referer "https://publisher.example/article" --expected-title "Example Article Title" --target-path raw/papers/article.pdf
researcher manage download --attachment-key IJKL9012 --target-path raw/papers/attachment.pdf
```

- `--remote-url` 和 `--attachment-key` 必选其一。普通 URL 须为不含登录信息的 HTTPS 地址，可用 `--referer` 指定同源 HTTPS 来源页。公开下载不带 WebDAV 凭据，跨源跳转时移除来源页，禁止跳转到受保护的目录。普通 URL 遇到部分连接或传输错误时最多重试两次。
- URL 与 WebDAV 同源且位于配置目录内时，命令要求完整的 WebDAV 凭据，认证请求不跟随重定向。同源路径含上级目录段、编码斜杠等歧义时，请先修正地址。
- 附件模式先核对 Zotero 元数据，再读取 WebDAV 的 `.zip` 与 `.prop`，校验单个归档成员、文件名和校验和。缺包只能说明远端文件包不可用，命令不访问 Zotero Desktop 或本机附件目录。
- PDF 在写入前检查 `%PDF-` 文件头和至少一页可读结构。`--expected-title` 可进一步核对 PDF 前两页提取的题名。`.xml` 目标须通过 XML 解析检查。校验失败时保留原目标，成功时返回 `downloaded_path`。

## 返回格式与退出码

除帮助和版本文本外，`config`、`search` 和 `manage` 均向标准输出写入 UTF-8 JSON。参数解析错误也返回 JSON。

| 字段 | 读取方式 |
|---|---|
| `schema_version`、`action`、`scope`、`snapshot_at` | 格式版本、操作、范围与快照时间。当前格式为 `1.0`，未提供时间时为 `null`。 |
| `success`、`dry_run` | 命令是否执行成功、是否处于预览。只读查询也可能返回 `dry_run: false`。 |
| `consistent` | 一致性结论。`false` 表示发现差异，`null` 表示未给出结论。 |
| `stats`、`items`、`conflicts`、`errors` | 统计、结果或计划、冲突和错误。错误项可能是字符串或含 `code`、`message` 等字段的对象。部分失败另有 `error` 或 `code`。 |
| `report_path` | 生成报告时的路径，通常为 `null`。 |

结果还可包含命令专属字段。例如 `manage get` 读取 `source`，`manage summarize` 读取 `yaml` 和 `key_points`。分享日志前检查笔记正文、来源记录、路径等私有信息。

| 退出码 | 含义 |
|---|---|
| `0` | 成功，包括帮助、版本和成功预览。默认模式下，检查完成并发现不一致仍可返回 0。 |
| `1` | 配置、参数值校验、文件、服务或业务操作失败。任何 `manage` 子命令加 `--strict` 后，`consistent: false` 也返回 1，此时 `success` 仍可能为 `true`。 |
| `2` | 参数解析失败，例如缺少必填参数、指定未知选项或混用解析器互斥参数。此时 `action` 为 `parse`。 |

例如 `manage query` 的 `--limit` 传入 `0` 会通过整数解析，但因条数必须为正数，命令返回 1。`--strict` 只用于 `manage` 子命令，写在子命令之后。
