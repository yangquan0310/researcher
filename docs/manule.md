# Researcher 命令手册

本文档说明 `researcher` CLI 对外可用的命令、参数和行为约定。

迁移与发布说明见 [`researcher-distribution.md`](researcher-distribution.md)。

## 总览

`researcher` 提供三组命令。

- `config` 管理本机配置
- `search` 检索论文
- `manage` 管理 wiki 与 Zotero

其中 `manage summarize` 负责读取单个 Zotero 条目并生成结构化摘要；`manage` 还负责 wiki、Zotero 和 WebDAV 相关操作。

顶层 `search` 与所有 `manage` 命令均返回标准 JSON，包含 `schema_version`、`success`、`action`、`dry_run`、`snapshot_at`、`scope`、`consistent`、`stats`、`items`、`conflicts`、`errors` 与 `report_path`。参数错误也返回 JSON；`--help` 保持人类可读。`success` 仅表示命令是否执行完成；只有 `--strict` 会因 `consistent: false` 返回非零退出码。

## 配置

`researcher --version` 显示版本。`researcher config status` 检查配置，`researcher config init` 预览初始化，`researcher config migrate` 预览旧凭据迁移。核对范围后才加 `--yes`。用户配置存放在 `~/.researcher/`。详见[配置与迁移](configuration.md)与[MCP 手册](mcp.md)。

## `search`

### 选取来源

不指定来源时，含汉字的关键词先查万方，含数学、物理或预印本特征词的英文检索先查 arXiv。这两类检索成功但结果不足时，由 Semantic Scholar 补足。其他英文关键词只查 Semantic Scholar。指定单一来源可避免自动补查。

| 参数 | 用法 |
|---|---|
| `--keyword` | 检索词或问题。查单条详情时改用 `--doc-id`。 |
| `--source` | 单一来源，可选 `wanfang`、`semantic_scholar`、`arxiv`。 |
| `--sources` | 多来源按逗号分隔，各自检索后合并去重。与 `--source` 互斥。 |
| `--limit` | 正整数，默认每源 20 条。万方默认条数由 `config.json` 的 `search.wanfang.rows` 设置，每次最多取 50 条。 |
| `--year-min`、`--year-max` | 关键词检索的起止年份，含边界，可只给一端。 |

### 万方

使用万方须在私有环境配置 `WFDATA_APP_KEY`。以下参数需指定 `--source wanfang`。三个接口均经 HTTPS 请求，命令只返回 JSON，不写入 wiki。密钥缺失、接口拒绝或数据格式异常时，查看 `errors`。

| 查询方式 | 参数与结果 |
|---|---|
| 关键词 | `--keyword` 接受普通关键词或 PQ 表达式。`--collections` 接受逗号分隔的资源库名，默认 `OpenPeriodical`，也可选 `OpenThesis`、`OpenConference` 等。`--start` 为从 0 开始的偏移量。 |
| 语义 | `--vector` 配合 `--keyword` 提交自然语言问题。`--collections` 使用全文库名，默认 `OpenPeriodicalFulltext`。同一文献保留首个命中，`matchedSentence` 存放命中句，`sentenceId` 保留句子编号。结果数可能少于请求数。 |
| 详情 | 将上一步的 `externalIds.WanfangCollection` 和 `paperId` 分别传给 `--collection` 和 `--doc-id`。语义检索不会自动请求详情。 |

### 示例

```powershell
researcher search --keyword "working memory" --source semantic_scholar
researcher search --keyword "quantum optics" --source arxiv
researcher search --keyword "认知负荷" --sources wanfang,semantic_scholar
researcher search --keyword "工作记忆" --source wanfang --collections OpenPeriodical,OpenThesis --year-min 2020 --limit 10
researcher search --keyword "工作记忆与学习成绩有什么关系" --source wanfang --vector --limit 5
researcher search --source wanfang --collection OpenPeriodical --doc-id dbch202004054
```

## `manage summarize`

摘要中文化须核对领域术语。精神分析结构模型中的 `id`、`ego`、`superego` 分别译为“本我”“自我”“超我”；原文明确并列 `ego and superego` 时应译为“自我与超我”，不得将 `superego` 混译为“本我”。

当 Zotero 摘要不可用时，命令先解析唯一绑定 source 的 `raw_path`：PDF 提取失败后检查配套全文 TXT，最后才尝试 PDF OCR；若路径指向 TXT，则直接解析。BioC/JATS XML 仅从明确标记的摘要节点提取，不以正文段落代替摘要；受大小上限约束，仅剥离简单外部 DOCTYPE 引用，并拒绝实体声明和无法安全处理的 DTD。TXT/XML 候选须通过摘要边界、长度和句数校验，返回中记录实际证据路径。JSTOR 等全文导出若将摘要排在分页符后的作者行之后、重复题名之前，TXT 提取器仅在确认分页边界、作者行、摘要内容线索及题名后的正文时接受该摘要，其他无标签段落继续失败关闭。

PDF 首页面的编辑、审稿与通讯作者信息会在识别摘要前剔除。无标签段落若仅表达未来写作计划（如 “In this paper we shall present/develop”），且无关键词边界或研究结果线索，不作为摘要输入模型，避免把引言首段误当摘要。

Zotero 中仅含“书名 published on by 出版社”式自动书目说明的文本不视为实质摘要；若唯一绑定的本地原文也没有可核验摘要，命令必须结构化失败，不能根据题录生成泛化内容。

从 source 绑定 PDF 提取摘要时，会比较 `pypdf` 与 `pdfplumber` 的文本候选；若英文词界粘连，优先采用词界更完整的候选。

两种候选质量评分接近时优先采用 `pdfplumber` 版面提取结果，避免把 PDF 字距造成的词内误插空格误判为更多有效 token；只有 `pypdf` 候选明显更优时才优先采用。该启发式仍须对照原文核验。

Annual Reviews 等期刊的 PDF 可能在摘要后附有 “Review in Advance first posted on” 页脚和独立文章页码。解析器将该页脚作为摘要终止边界，并清除其前的独立页码，避免把出版信息、页眉或目录标题交给摘要模型。

只读单篇来源摘要入口。输入 Zotero 顶层条目的 item key，读取题录、`abstractNote` 和 PDF 附件元数据；摘要缺失时从唯一绑定 source 的 `raw_path` PDF 前 12 页、全文 TXT 或明确摘要节点的 BioC/JATS XML 提取。PDF 解析兼容标题大小写的 `Abstract`、连字符/破折号连接首词的 `Abstract—First`，以及大写句首同一行且无冒号的期刊摘要版式；双栏版面可按同一栏的行距和段落间隔识别摘要结束位置，避免相邻栏正文混入。候选仍须通过摘要长度、句数和结束边界校验；小写正文词 `abstract` 不会单独被当作标签。XML 不使用正文开头作为摘要回退，限制大小，仅剥离简单外部 DOCTYPE 引用，并拒绝实体声明和无法安全处理的 DTD。PDF/TXT/XML 摘要候选按各自边界规则通过长度与句数校验后，才交给 DeepSeek 生成结构化 JSON；返回 `abstract_evidence_path` 标明实际使用的文件。此命令不会创建或改写 source 页面。若 item key 唯一绑定既有 source，返回的 YAML 候选保留该页稳定 `id`、`createdAt`、别名、有效 `raw_path` 和其他扩展字段（弃用的 `sourceIds` 除外）；未唯一绑定时不得从重复页面中任意选择。

### 用法

```powershell
researcher manage summarize --item-key RM4V9XK8 [--abstract "已核验摘要"]
```

### 参数

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|---|---|---:|---|---|
| `--item-key` | 字符串 | 是 | 无 | Zotero 顶层文献条目的 item key。 |
| `--abstract` | 字符串 | 否 | 无 | 显式提供并覆盖 Zotero `abstractNote` 的已核验摘要。 |

### 返回格式

返回 JSON 中的下列字段与 source 页面格式一一对应：

| JSON 字段 | source 页面位置 | 说明 |
|---|---|---|
| `yaml` | YAML 头 | 包含 `pageType`、`id`、`title`、时间戳、Zotero 绑定和类型；不生成已废弃的 `sourceIds`。 |
| `bibliography` | `## 题录` | 标题、作者、年份、出处、卷期页、强标识符、URL 与 Zotero 信息；URL 输出会移除认证凭据，签名链接会移除查询串。 |
| `one_sentence_summary` | `## 一句话总结` | DeepSeek 根据摘要生成的 1–2 句核心结论；摘要含有发现时优先写主要结果及其含义，不应只复述研究主题或设计。控制在 30–80 字，生成目标不超过 60 字；超长时先进行 3 次压缩，仍超长再进行最多 3 次更严格的最终压缩，仍超过 80 字则返回结构化失败，不截断文本。 |
| `key_points` | `## 关键内容` | DeepSeek 根据摘要生成的 3-7 条关键发现、方法或结论。 |

摘要和关键内容必须保留原文的类别边界及数量所修饰的对象；例如原文说“20种研究工具”时，不得改写成“20种量表”，除非原文明确限定为量表。

时间量值校验区分日历日期与持续时长；英文 `April 2022` 与中文“2022年4月”表示同一日历年月，不视为“4个月”。明确的持续时长仍须与原摘要一致。

涉及中介分析时，摘要须保留原文实际检验的独立或链式路径；链式路径中的变量不能被扩写为独立中介，明确不显著的路径不得写成显著。对观察性、相关性、问卷调查或横断面证据，默认只表述关联或预测；统计中介不自动代表因果机制。研究设计必须明确指向本文自身；综述仅提到既有研究以横断面设计为主，不视为本文采用该设计。即使摘要作者使用因果词，若研究设计不足以支持因果解释，也必须保守表述；校验修正后仍不合规时返回结构化错误。

另外返回 `abstract`（原始可核验摘要）、`zotero_attachment`、`abstract_source` 与 `deepseek`。作者简介、生平资料、目录式章节说明和仅含 URL/Markdown/HTML 链接的 `abstractNote` 不作为论文摘要；如果 Zotero 的 `abstractNote` 不符合来源摘要特征，命令应拒绝将其交给模型，改从已绑定原文提取，提取不到时返回结构化失败。若 Zotero 不可用、条目不存在、摘要缺失或 DeepSeek 调用失败，仍返回已取得的字段，并通过 `success: false`、`error` 与 `errors` 说明原因。

摘要末尾的省略号、未闭合括号、连字符后的单字母残片、较长且无句末标点并以孤立小写单字母结束（如 `various d`），以及“共同”“以及”“包括”等明显未完的中文词组会被标记为疑似截断；若绑定原文中也找不到合格摘要，命令返回结构化失败，不把可疑片段当作完整摘要交给模型。

新建 source 的 `zotero_type` 是候选分类：唯一绑定的既有 source 若含兼容的已核实类别则优先保留；对 `journalArticle`，题名或摘要明确标为元分析时推断为 `meta-analysis`，题名明确标为综述或摘要明确标为系统、范围或叙述性综述时推断为 `review`，其余仍为 `paper`。该规则不替代出版方文类或原文核验。

扫描版 PDF 的 OCR 需要 `pypdfium2`、Tesseract 与对应语言训练数据（支持 `chi_sim`、`eng`）；OCR 仅作为补充提取，不能保证识别正确。找不到 Tesseract 时，错误会明确提示缺少可执行文件，并建议安装依赖或显式传入已核验的 `--abstract`。其他依赖缺失、语言数据缺失或摘要边界无法识别时，命令也返回结构化失败，不会根据题录猜写摘要。

### 示例

```powershell
researcher manage summarize --item-key RM4V9XK8
researcher manage summarize --item-key RM4V9XK8 --abstract "已核验摘要文本"
```

## `manage`

wiki 工作台入口。用于检查、查询、整理、同步和维护 wiki 数据。

### 用法

```powershell
researcher manage <subcommand> [options]
```

## `manage init`

创建 wiki，或补齐一个已有 wiki 的目录和操作指南。此命令只操作本地文件，无需 Zotero、检索服务或 MCP。

```powershell
researcher manage init
researcher manage init --yes
researcher manage validate --strict
```

默认使用配置中的 wiki 根目录，依次查看 `WIKI_ROOT`、`manage.wiki_root` 和包内默认值 `~/.agents/wiki/`。先核对预览中的 `wiki_root` 和 `items`，确认后执行第二条命令。`--dry-run` 显式预览，与 `--yes` 互斥。

可以用 `--path` 为这一次初始化指定本地目录，例如 `researcher manage init --path "./research-wiki"`。确认时保留相同的 `--path` 并加 `--yes`。该参数不修改配置。后续命令要使用这个位置，请将 `WIKI_ROOT` 或 `manage.wiki_root` 设为对应绝对路径。

初始化生成 `AGENTS.md`，创建 `raw/`、`sources/`、`syntheses/`、`concepts/`、`entities/`、`reports/`，并在 `raw/` 下建立 `articles/`、`papers/`、`books/`、`notes/`、`assets/`。只补缺失项，保留自定义指南、笔记和其他目录。遇到文件和目录类型冲突、符号链接或目录联接时，停止并报告问题。`config init` 单独负责用户配置。

## `manage write` 和 `manage query`

在本地新建 Markdown 笔记和查询已有页面。只需要可访问的 wiki，命令不启动 Obsidian、gbrain 或 Zotero，也不把笔记交给外部服务。

```powershell
researcher manage write --path "raw/notes/阅读记录.md" --content "核对文中使用的记忆测量方法。"
researcher manage write --path "raw/notes/阅读记录.md" --content "核对文中使用的记忆测量方法。" --yes
researcher manage query --keyword "记忆测量"
researcher manage query --path "raw/notes/阅读记录.md"
```

- `write` 只新建笔记。先预览写入位置，确认后加 `--yes`。`--dry-run` 与 `--yes` 互斥。已有文件会保留。普通文本放在 `raw/notes/`，工具根据文件名补齐标题、标识符、时间与原始笔记字段。其他目录传入带完整 YAML 的 Markdown，按页面类型校验字段。对于以 `---` 开头的内容，使用 `--content=` 形式传值。例如在 PowerShell 中先执行 `$page = Get-Content -Raw -Encoding utf8 ./draft.md`，再执行 `researcher manage write --path sources/paper.md "--content=$page"` 预览。
- `query --keyword` 在六个目录的 Markdown 文件中按字面匹配标题和正文，忽略大小写，返回相对路径和命中片段。每页返回一条，使用 `--limit` 可指定最多返回的页数。`query --path` 读取一页的完整 Markdown。结果位于 `items` 中。两种查询方式互斥。
- 路径以配置的 wiki 为根。使用已经存在的目录，文件扩展名为 `.md`。同一标识符只能对应一页。执行上述命令不会写入 Zotero、触发同步或建立索引。`manage add` 仍用于从 Zotero 条目导入来源页。

## `manage validate`

检查 wiki 结构与数据完整性。

### 参数

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|---|---|---:|---|---|
| `--source-wiki` | 路径 | 否 | 无 | 可选的源 wiki 路径。 |

### 行为

- 适合在发布前或批量同步后执行。
- 主要用于确认目录结构、frontmatter、索引和来源关系是否符合约定。

### 示例

```powershell
researcher manage validate
researcher manage validate --source-wiki <wiki-path>
```

## `manage lint`

检查必要 YAML 字段及其格式、重复 YAML 键、wikilink 和本地 Markdown 链接的语法与断链。重复 frontmatter 键作为不合规 YAML 报告，避免解析器静默采用其中一个值。不判断目标目录、正文事实、字段顺序或综合论断是否正确。

### 参数

可重复指定 `--path <wiki 相对目录或 Markdown 文件>` 检查子集；不指定时检查全部核心目录。

### 示例

```powershell
researcher manage lint
researcher manage lint --path sources/example.md
```

## `manage list`

列出所有 wiki `source` 页面。

### 参数

无额外参数。

### 示例

```powershell
researcher manage list
```

## `manage get`

获取指定 `source` 页面详情。

### 参数

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|---|---|---:|---|---|
| `--source-id` | 字符串 | 是 | 无 | 要获取的 `source` 页面 ID。 |

### 示例

```powershell
researcher manage get --source-id source.smith-2024-memory
```

## `manage filter`

按条件筛选 `source` 页面。

### 参数

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|---|---|---:|---|---|
| `--has-zotero-key` | 布尔值字符串 | 否 | 无 | 仅保留含 Zotero item key 的页面。 |
| `--has-doi` | 布尔值字符串 | 否 | 无 | 仅保留含 DOI 的页面。 |
| `--page-type` | 字符串 | 否 | 无 | 按 `pageType` 过滤，例如 `source`、`synthesis`、`report`。 |

### 示例

```powershell
researcher manage filter --has-zotero-key true
researcher manage filter --has-doi false --page-type source
```

## `manage stats`

输出 wiki 统计信息。

### 参数

无额外参数。

### 示例

```powershell
researcher manage stats
```

## `manage add`

将 Zotero 项目导入为 wiki `source` 页面。

新建页面的 YAML 按 `title`、`pageType`、`id`、`createdAt`、`updatedAt` 排列；正文区块按 `题录`、`一句话总结`、`关键内容`、`待确认`、`相关链接` 排列。Zotero item key、citekey 和附件 key 属于 YAML 元数据，不重复写入题录。`manage add` 只创建初始页面，不代表来源内容已核验；摘要或原文不足时应在 `待确认` 中保留明确任务，不能将初始文本视为完整 source summary。

### 参数

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|---|---|---:|---|---|
| `--item-key` | 字符串 | 是 | 无 | Zotero item key。 |
| `--slug` | 字符串 | 否 | 自动生成 | 自定义页面 slug。 |
| `--title` | 字符串 | 否 | 自动生成 | 自定义论文标题。 |
| `--note-title` | 字符串 | 否 | 自动生成 | 自定义页面标题。 |
| `--no-fulltext` | 布尔开关 | 否 | 关闭 | 禁止抓取全文。 |
| `--overwrite` | 布尔开关 | 否 | 关闭 | 覆盖已存在页面。 |
| `--dry-run` | 布尔开关 | 否 | 关闭 | 仅模拟，不写文件。 |

### 示例

```powershell
researcher manage add --item-key TSGZHJMK
researcher manage add --item-key TSGZHJMK --dry-run
researcher manage add --item-key TSGZHJMK --overwrite --no-fulltext
```

## `manage pull`

从 Zotero 顶层书目条目拉取已映射属性，更新唯一绑定的 `sources/` 页 YAML。默认只预览；指定 `--yes` 才写入。不会覆盖 source 正文、Zotero 子笔记或附件。

Zotero 对应字段为空而 source 已有值时，pull 保留 source 原值并报告该字段冲突；`--yes` 仍可写入其他无冲突字段。该次结果保留冲突并返回 `consistent: false`，供后续逐字段核对。

### 参数

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|---|---|---:|---|---|
| `--source-file` | 路径 | 条件必填 | 无 | `sources/` 下已有的页面；与 `--item-key` 至少提供一个。 |
| `--item-key` | 字符串 | 条件必填 | 无 | 已唯一绑定的 Zotero 顶层 item key。 |
| `--dry-run` | 布尔开关 | 否 | 默认预览 | 强制只预览，不写文件。 |
| `--yes` | 布尔开关 | 否 | 关闭 | 确认将预览字段写入 source YAML。 |

### 示例

```powershell
researcher manage pull --source-file sources/example.md
researcher manage pull --item-key ABCD1234 --yes
```

## `manage push`

从唯一绑定的 `sources/` 页 YAML 更新 Zotero 顶层 item 的对应字段。默认只预览；指定 `--yes` 才以带版本条件的局部更新写入并回读。不会推送正文、子笔记、标签或附件。

如需对齐日期，可在 source YAML 声明 `zotero_date`；它双向映射 Zotero `date`，按原字符串同步，不推断年份。先依据题名页或正式出版记录核验，再预览写入。

### 参数

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|---|---|---:|---|---|
| `--source-file` | 路径 | 条件必填 | 无 | `sources/` 下已有的页面；与 `--item-key` 至少提供一个。 |
| `--item-key` | 字符串 | 条件必填 | 无 | 已唯一绑定的 Zotero 顶层 item key。 |
| `--clear-field` | 字段名，可重复 | 否 | 无 | 显式清除 source YAML 对应字段为空的映射属性；先预览，再与 `--yes` 一起写入。 |
| `--replace-issn` | 布尔开关 | 否 | 关闭 | 明确授权以 source 中完整 ISSN 列表替换 Zotero 多值 ISSN；须先核验列表并预览。 |
| `--yes` | 布尔开关 | 否 | 关闭 | 确认写入操作。 |
| `--dry-run` | 布尔开关 | 否 | 默认预览 | 强制只预览，不写入 Zotero。 |

映射字段为 `title`、`zotero_publication_title`、`zotero_doi`、`zotero_pmid`、`zotero_issn`、`zotero_isbn`、`zotero_url`、`zotero_volume`、`zotero_issue`、`zotero_pages`、`zotero_publisher`、`zotero_place`、`zotero_edition`、`zotero_series`、`zotero_num_pages`。其中 `zotero_publication_title` 按 Zotero 原生条目类型映射到容器题名：期刊文章为 `publicationTitle`、书籍章节为 `bookTitle`、会议论文为 `proceedingsTitle`；它与文章题名 `title` 分开同步。对确需原生类型与会议论文同步的 source，可显式添加 `zotero_item_type`、`zotero_proceedings_title`、`zotero_conference_name`、`zotero_event_place`；`zotero_type` 仍指 source 内容分类，二者不可混用。新增可选字段只对 source 已声明的字段执行 pull；类型变更先校验目标类型支持字段。`pull` 另对齐 `zotero_item_key`、`zotero_type` 与可用的 `zotero_citekey`；`push` 不改变 Zotero item key、citekey、作者和年份。空值默认不清除另一端已有内容；如需清除某个映射属性，可用 `--clear-field <source YAML 字段>` 显式提出请求，source 中对应字段必须为空，且默认预览、只有 `--yes` 才写入。`push` 使用带版本条件的局部 `PATCH`，只发送变更字段，显式清除时发送空字符串，不会覆盖其他未修改属性。重复绑定、无效 DOI、不支持的字段或 source 对应字段非空会阻止写入。Zotero 的 `ISSN` 可能含纸本和在线两个编号：source 的 `zotero_issn` 若已是其中之一，默认视为已对齐，不覆盖另一编号；多值冲突默认阻止写入。只有核实 source 含完整权威 ISSN 列表时，才可用 `--replace-issn` 明确替换整组值。

### 示例

```powershell
researcher manage push --source-file sources/example.md
researcher manage push --item-key ABCD1234 --yes
researcher manage push --source-file sources/example.md --clear-field zotero_volume
researcher manage push --source-file sources/example.md --clear-field zotero_volume --yes
```

## `manage upload`

上传普通 WebDAV 文件，或更新已有 Zotero 存储型附件的文件包。

### 参数

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|---|---|---:|---|---|
| `--file-path` | 路径 | 是 | 无 | 本地文件路径。 |
| `--remote-path` | 字符串 | 否 | 自动生成 | 普通文件模式的 WebDAV 目标相对路径。不能与 `--attachment-key` 同用，也不能指向 `zotero/`。 |
| `--attachment-key` | 字符串 | 否 | 无 | 已有 Zotero 个人库的存储型附件 key。与 `--remote-path` 二选一。 |
  | `--attachment-filename` | 文件名 | 否 | Zotero 当前文件名 | 附件 key 模式使用的 Zotero 附件文件名；只能是文件名，不能包含路径；预览会显示最终值。 |
| `--yes` | 开关 | 附件 key 模式是 | 否 | 明确确认覆盖已有 Zotero 附件文件包。 |
| `--dry-run` | 开关 | 否 | 否 | 仅校验 Zotero 元数据、文件与目标，不写入 WebDAV。 |

### 行为

- 普通文件模式适合 PDF、补充材料和扫描件；使用 HTTPS 直连坚果云 WebDAV，且不得读写 Zotero 管理的 `zotero/` 文件包目录。
- 附件 key 模式仅适用于个人库中已存在的存储型附件。程序先通过 Zotero Web API 核对附件 key、文件名和版本，再更新 Zotero WebDAV 文件夹根部的 `<key>.zip` 与 `<key>.prop`；可用 `--attachment-filename` 显式纠正附件文件名，并同步更新 Zotero 元数据。
- 附件 key 模式写入后会回读校验归档、文件名和校验和，并以版本条件更新 Zotero 附件元数据；发生部分失败时会尝试恢复原有文件包。

### 示例

```powershell
researcher manage upload --file-path C:\papers\paper.pdf --remote-path raw/paper.pdf
researcher manage upload --file-path C:\papers\paper.pdf --attachment-key ABCD1234 --yes
  researcher manage upload --file-path C:\papers\paper.pdf --attachment-key ABCD1234 --attachment-filename "Verified title.pdf" --dry-run --yes
researcher manage upload --file-path C:\papers\paper.pdf --attachment-key ABCD1234 --dry-run --yes
```

## `manage reparent`

将一个已存在的 Zotero 附件改挂到另一个顶层书目项。该命令只更新附件的 `parentItem`，不修改、上传或删除附件文件。

### 参数

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|---|---|---:|---|---|
| `--attachment-key` | Zotero key | 是 | 无 | 要改挂的附件 key。 |
| `--from-parent-item-key` | Zotero key | 是 | 无 | 预期的当前父书目 key；不匹配时阻止写入。 |
| `--parent-item-key` | Zotero key | 是 | 无 | 目标顶层书目 key；子项、附件和删除项均不允许作为目标。 |
| `--dry-run` | 开关 | 否 | 默认预览 | 仅检查并显示附件、当前父项和目标父项，不写入。 |
| `--yes` | 开关 | 写入时 | 否 | 确认以附件当前版本为条件更新，并回读验证父项关系。 |

### 行为

- 默认只读预览；若同时提供 `--dry-run` 与 `--yes`，仍只预览。
- 仅接受 Zotero 中真实存在的附件及两个不同的顶层书目项。附件的当前父项必须与 `--from-parent-item-key` 一致，避免误改挂。
- 写入只 PATCH `parentItem`，使用 Zotero item version 条件；随后回读附件，只有父项 key 确认变更才报告成功。
- 若 API 拒绝变更、版本冲突或回读不符，返回失败信封，不尝试删除附件或通过上传覆盖附件内容。

### 示例

```powershell
researcher manage reparent --attachment-key ABCD1234 --from-parent-item-key EFGH5678 --parent-item-key IJKL9012
researcher manage reparent --attachment-key ABCD1234 --from-parent-item-key EFGH5678 --parent-item-key IJKL9012 --yes
```

## `manage detach`

将一个已核实的文件附件从当前书目项解除父子关系，改为 Zotero 顶层附件。该命令只更新附件的 `parentItem`，不修改、上传或删除附件文件。

### 参数

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|---|---|---:|---|---|
| `--attachment-key` | Zotero key | 是 | 无 | 要解绑父项的附件 key。 |
| `--from-parent-item-key` | Zotero key | 是 | 无 | 预期的当前父书目 key；不匹配时阻止写入。 |
| `--dry-run` | 开关 | 否 | 默认预览 | 仅核验并显示附件及当前父项，不写入。 |
| `--yes` | 开关 | 写入时 | 否 | 确认将 `parentItem` 设为 `false`，以附件当前版本为条件更新并回读验证。 |

### 行为

- 默认只读预览；若同时提供 `--dry-run` 与 `--yes`，仍只预览。
- 仅接受当前父项与 `--from-parent-item-key` 一致、且 Zotero 支持作为顶层附件的存储型文件附件；拒绝网页快照和 URL 附件。
- 写入只 PATCH `parentItem: false`，使用 Zotero item version 条件；随后回读附件，只有确认其不再具有父项才报告成功。
- 若 API 拒绝变更、版本冲突或回读不符，返回失败信封；不删除附件、不改变文件内容，也不尝试替换文件。

### 示例

```powershell
researcher manage detach --attachment-key ABCD1234 --from-parent-item-key EFGH5678
researcher manage detach --attachment-key ABCD1234 --from-parent-item-key EFGH5678 --yes
```

## `manage download`

从 WebDAV 下载普通文件，或解包已有 Zotero 存储型附件。

### 参数

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|---|---|---:|---|---|
| `--remote-url` | 字符串 | 二选一 | 无 | 普通文件的远程 HTTPS URL。不能与 `--attachment-key` 同用。 |
| `--referer` | URL | 否 | 无 | 可选 HTTP Referer，仅用于 `--remote-url`；必须是与下载 URL 同源的 HTTPS URL。跨源重定向时会移除该请求头。 |
| `--attachment-key` | 字符串 | 二选一 | 无 | 已有 Zotero 个人库的存储型附件 key。 |
| `--target-path` | 路径 | 是 | 无 | 本地保存路径。 |

### 行为

- `--target-path` 必须位于 wiki 的 `raw/` 目录，例如 `raw/paper.pdf`；会自动创建目标目录。
- 当目标扩展名为 `.pdf` 时，命令验证下载字节以 `%PDF-` 开头；无效内容返回 `invalid-download-content`，不会创建或覆盖目标文件。该验证同时适用于远程 URL 和 Zotero WebDAV 附件包，不依赖响应的 MIME 类型。
- 普通文件模式不能访问 `zotero/` 附件包目录。
- 部分出版方要求来源页请求头；可用 `--referer` 提供同源 HTTPS 页面 URL。该值只随同源请求发送，跨源重定向会剥离，且不会附带 WebDAV 凭据。
- 普通远程 URL 遇到连接超时、连接中断或不完整响应时最多自动重试 2 次；重试期间不创建或覆盖目标文件。
- 附件 key 模式会先核对 Zotero Web API 中的附件元数据，再读取 `.zip/.prop` 文件包，验证归档结构、文件名和校验和后解包保存到 `wiki/raw/`。
- 附件 key 模式只使用 WebDAV，不访问 Zotero Desktop 或本机 storage。若返回 WebDAV 包缺失，只能说明远端包不可用，不能据此判断 Zotero 条目或本机附件不存在；请检查附件包同步状态，或另行核验并归档可用的原文副本。

### 示例

```powershell
researcher manage download --remote-url https://example.com/paper.pdf --target-path raw\paper.pdf
researcher manage download --remote-url https://publisher.example/download/paper.pdf --referer https://publisher.example/article/123 --target-path raw\paper.pdf
researcher manage download --attachment-key ABCD1234 --target-path raw\paper.pdf
```

## `manage audit`

只读审计 Zotero 顶层书目与 `sources/` 的唯一绑定、失效 key、重复绑定及现有反向 tag 冲突；不核查题录内容或 `syntheses/`。全库审计通过 Zotero Web API 分页遍历顶层条目，排除附件、笔记、批注和删除项；带 `--path` 或 `--item-key` 的子集审计只按目标 item key 请求 Zotero 条目，同时扫描本地 source 以确认绑定唯一。只有未声明 Zotero item key 和 `zotero_type`，且 `题录` 中明确有 `来源性质：……非学术文献` 的 source 才豁免绑定，其他无 key source 仍报告问题。Zotero API 不可用时返回阻塞错误，绝不据此给出一致结论。

```powershell
researcher manage audit --scope all --report reports/researcher-zotero-audit.md
researcher manage audit --collection-key ABCD1234 --strict
researcher manage audit --path sources/example.md --item-key ABCD1234
```

支持 `--scope`、`--collection-key`、可重复的 `--path` 与 `--item-key`、`--report`、`--json`、`--strict`。子集检查的 `stats.coverage` 为 `subset`，不能据此推断全库一致。审计报告会单独记录操作错误，Zotero 不可访问不视为一致。

## `manage merge`、`remove`、`backfill`、`bind`、`refresh`、`publish` 与 `tag`

这些命令涉及 wiki 或 Zotero 写入，均采用两阶段操作：先以 `--dry-run` 检查完整预览，再使用 `--yes` 执行。没有 `--yes` 时不会写入。

```powershell
researcher manage backfill --scope all --dry-run
researcher manage backfill --from-report reports/researcher-zotero-audit.md --yes
researcher manage merge --keep-item-key ABCD1234 --remove-item-key EFGH5678 --dry-run
researcher manage merge --keep-item-key ABCD1234 --remove-item-key EFGH5678 --prefer-keep-field url --yes
researcher manage bind --source-file sources/example.md --item-key ABCD1234 --dry-run
researcher manage refresh --source-file sources/example.md --dry-run
researcher manage publish --source-file sources/example.md --ris metadata.ris --dry-run
researcher manage tag --from-report reports/researcher-zotero-audit.md --dry-run
```

`publish` 必须提供正式 RIS 或 BibTeX，并且 source 或交换文件需具备 DOI、ISBN、arXiv、PMID 等强标识符；创建时会保留交换文件中的作者、期刊、卷期页、摘要与 URL。source 与交换文件的强标识符、标题或年份冲突时会拒绝创建。标题或作者年份近似匹配不会触发创建。`refresh` 只更新允许的 Zotero 元数据字段，保留 source 的人工正文。

Zotero 单条创建的成功响应通过 `success` 映射返回 item key；`publish` 兼容该响应及批量接口的 `successful` 格式。若 Zotero 返回逐项失败信息，命令会保留错误原因；若写入响应无法确认，不应直接重试，应先按强标识符只读检查 Zotero，避免重复建项。

`publish` 按条目类型区分页码与图书总页数：图书的 BibTeX `pages`/`pagetotal` 写入 Zotero `numPages`，期刊或章节页码范围仍写入 `pages`。

`remove` 是独立的破坏性 Zotero 操作，必须先预览。只有两条记录除 key、version 和系统时间字段外的所有可编辑元数据、强标识符完全相同，待移除条目没有 child items 且没有 source 绑定时，才允许使用 `--yes` 按 item version 删除，并以活动列表与 `/deleted` 记录回读验证。该命令不转移子项、不修改 wiki、不批量按 DOI 删除；先将重复 source 与链接合并处理。

`merge` 用于明确指定的两条强标识符相同的顶层记录。先 dry-run 查看合并差异；如有非空冲突字段，必须逐项用 `--prefer-keep-field` 或 `--prefer-remove-field` 裁定。待移除项存在附件、笔记、批注等子项或绑定 source 时会失败关闭。确认后先按版本条件更新保留项并回读，再按版本条件删除重复项并核验删除记录；不迁移子项、不修改 source，也不按题名相似度自动合并。

## 返回格式

大多数命令会输出 JSON，通常包含：

- `success`：操作是否完成；`lint`、`validate` 的发现不使其失败。
- `consistent`：知识库是否符合规则；结合 `--strict` 决定是否以非零退出。
- `error`
- 以及命令专属字段，例如 `papers`、`stats`、`file`、`output_path`、`remote_path`

## 约定

- `source-id` 指 wiki 中的唯一页面 ID，例如 `source.xxx`
- `pageType` 常见值包括 `source`、`synthesis`、`concept`、`entity`、`report`
- 文件路径参数通常接受 Windows 本地路径，也可接受相对路径
