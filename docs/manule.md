# Researcher 命令手册

本文档说明 `researcher` 技能对外可用的命令、参数和行为约定。  
迁移与发布说明见 [`researcher-distribution.md`](researcher-distribution.md)。

## 总览

`researcher` 目前提供两个一级入口：

- `search`
- `manage`

其中 `manage summarize` 负责读取单个 Zotero 条目并生成结构化摘要；`manage` 还负责 wiki、Zotero 和 WebDAV 相关操作。

顶层 `search` 与所有 `manage` 命令均返回标准 JSON，包含 `schema_version`、`success`、`action`、`dry_run`、`snapshot_at`、`scope`、`consistent`、`stats`、`items`、`conflicts`、`errors` 与 `report_path`。参数错误也返回 JSON；`--help` 保持人类可读。`success` 仅表示命令是否执行完成；只有 `--strict` 会因 `consistent: false` 返回非零退出码。

## 配置

技能根目录的 `config.json` 按 `search`、`summarize`、`manage` 保存非敏感默认值；本地未跟踪的 `.env` 保存密钥和私有覆盖值。`RESEARCHER_ENV` 可指定其他私有文件；未指定时依次尝试技能根目录 `.env` 与既有 `~/.codex/.env`。进程环境变量优先。环境变量清单见根目录 `README.md`。

`manage.validation.forbidden_root_items` 只供 `manage validate` 检查 wiki 根目录中列明的禁用文件或目录；它不会删除内容，也不检查 YAML、链接或文献事实。可用 `VALIDATION_FORBIDDEN_ROOT_ITEMS` 提供逗号分隔的私有覆盖值；默认列表为空。

## `search`

文献检索入口。根据关键词自动路由到合适的检索器，也可以手动指定单一来源或多来源。

### 用法

```powershell
python src/scripts/main.py search --keyword "working memory" [options]
```

### 参数

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|---|---|---:|---|---|
| `--keyword` | 字符串 | 是 | 无 | 检索关键词。 |
| `--source` | 字符串 | 否 | 无 | 强制指定单一来源，如 `cnki`、`semantic_scholar`、`google_scholar`、`arxiv`。 |
| `--sources` | 字符串 | 否 | 无 | 多来源检索，逗号分隔，如 `cnki,semantic_scholar`。 |
| `--limit` | 整数 | 否 | `20` | 返回结果上限。 |
| `--year-min` | 整数 | 否 | 无 | 最小年份过滤。 |
| `--year-max` | 整数 | 否 | 无 | 最大年份过滤。 |

### 行为

- 未指定 `--source` 或 `--sources` 时，系统会根据关键词自动判断主来源和备用来源。
- 中文关键词通常优先 `cnki`。
- 带明显 arXiv 特征的英文关键词会优先 `arxiv`。
- 检索只访问外部文献服务并返回 JSON；不读取或写入本地 wiki。

### 示例

```powershell
python src/scripts/main.py search --keyword "working memory" --limit 10
python src/scripts/main.py search --keyword "working memory" --source semantic_scholar
python src/scripts/main.py search --keyword "认知负荷" --sources cnki,semantic_scholar
```

## `manage summarize`

从 source 绑定 PDF 提取摘要时，会比较 `pypdf` 与 `pdfplumber` 的文本候选；若英文词界粘连，优先采用词界更完整的候选。

只读单篇来源摘要入口。输入 Zotero 顶层条目的 item key，读取题录、`abstractNote` 和 PDF 附件元数据；Zotero 原生 `manuscript` 等顶层类型不因条目类型被拒绝，摘要来源与 source 绑定仍须满足下述证据要求。摘要字段缺失时，尝试从唯一绑定 source 的 `raw_path` PDF 前 12 页或全文 TXT 提取摘要，以覆盖封面页较多的学位论文及已有全文文本；支持独立或与正文同行的 `Abstract`/`摘要` 标签、摘要末尾的 `Key points`/`Keywords`/`关键词`/`关键字` 分隔线、独立竖线分隔关键词行、可有多级编号的 `Introduction/Method/Results/Discussion` 等结构化摘要标签，以及无标签摘要。TXT 仅在发现摘要标题或通过题名至关键词行/正文标题的区块校验时接受，不将任意开头段落当作摘要。无标签摘要可依据清晰版面边界识别，也可在 PDF 纯文本首页或 TXT 中按题名之后至关键词行或首个正文一级章节标题之间的文本识别；候选须通过长度、句数和内容线索校验。清理学位论文摘要中的独立页眉与罗马数字页码；PDF 文本层提取失败或未识别摘要时才 OCR。再使用 DeepSeek 仅根据已取得的摘要生成结构化 JSON；不会创建或改写 source 页面。若 item key 唯一绑定既有 source，返回的 YAML 候选保留该页稳定 `id`、`createdAt`、别名、有效 `raw_path` 和其他扩展字段（弃用的 `sourceIds` 除外）；未唯一绑定时不得从重复页面中任意选择。

### 用法

```powershell
python src/scripts/main.py manage summarize --item-key RM4V9XK8 [--abstract "已核验摘要"]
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
| `bibliography` | `## 题录` | 标题、作者、年份、出处、卷期页、强标识符、URL 与 Zotero 信息。 |
| `one_sentence_summary` | `## 一句话总结` | DeepSeek 根据摘要生成的 1–2 句核心结论；摘要含有发现时优先写主要结果及其含义，不应只复述研究主题或设计。控制在 30–80 字，生成目标不超过 60 字；超长时先进行 3 次压缩，仍超长再进行最多 3 次更严格的最终压缩，仍超过 80 字则返回结构化失败，不截断文本。 |
| `key_points` | `## 关键内容` | DeepSeek 根据摘要生成的 3-7 条关键发现、方法或结论。 |

另外返回 `abstract`（原始可核验摘要）、`zotero_attachment`、`abstract_source` 与 `deepseek`。若 Zotero 不可用、条目不存在、摘要缺失或 DeepSeek 调用失败，仍返回已取得的字段，并通过 `success: false`、`error` 与 `errors` 说明原因。

新建 source 的 `zotero_type` 是候选分类：唯一绑定的既有 source 若含兼容的已核实类别则优先保留；对 `journalArticle`，题名或摘要明确标为元分析时推断为 `meta-analysis`，题名明确标为综述或摘要明确标为系统、范围或叙述性综述时推断为 `review`，其余仍为 `paper`。该规则不替代出版方文类或原文核验。

扫描版 PDF 的 OCR 需要 `pypdfium2`、Tesseract 与对应语言训练数据（支持 `chi_sim`、`eng`）；OCR 仅作为补充提取，不能保证识别正确。找不到 Tesseract 时，错误会明确提示缺少可执行文件，并建议安装依赖或显式传入已核验的 `--abstract`。其他依赖缺失、语言数据缺失或摘要边界无法识别时，命令也返回结构化失败，不会根据题录猜写摘要。

### 示例

```powershell
python src/scripts/main.py manage summarize --item-key RM4V9XK8
python src/scripts/main.py manage summarize --item-key RM4V9XK8 --abstract "已核验摘要文本"
```

## `manage`

wiki 工作台入口。用于检查、查询、整理、同步和维护 wiki 数据。

### 用法

```powershell
python src/scripts/main.py manage <subcommand> [options]
```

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
python src/scripts/main.py manage validate
python src/scripts/main.py manage validate --source-wiki <wiki-path>
```

## `manage lint`

检查必要 YAML 字段及其格式、重复 YAML 键、wikilink 和本地 Markdown 链接的语法与断链。source 的 `zotero_type` 按技能 schema 校验，合法值包括 `paper`、`review`、`meta-analysis`、`preprint`、`lecture-notes`、`report`、`book-chapter`、`book`、`thesis`、`software` 和 `dataset`。重复 frontmatter 键作为不合规 YAML 报告，避免解析器静默采用其中一个值。不判断目标目录、正文事实、字段顺序或综合论断是否正确。

### 参数

可重复指定 `--path <wiki 相对目录或 Markdown 文件>` 检查子集；不指定时检查全部核心目录。

### 示例

```powershell
python src/scripts/main.py manage lint
python src/scripts/main.py manage lint --path sources/example.md
```

## `manage list`

列出所有 wiki `source` 页面。

### 参数

无额外参数。

### 示例

```powershell
python src/scripts/main.py manage list
```

## `manage get`

获取指定 `source` 页面详情。

### 参数

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|---|---|---:|---|---|
| `--source-id` | 字符串 | 是 | 无 | 要获取的 `source` 页面 ID。 |

### 示例

```powershell
python src/scripts/main.py manage get --source-id source.smith-2024-memory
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
python src/scripts/main.py manage filter --has-zotero-key true
python src/scripts/main.py manage filter --has-doi false --page-type source
```

## `manage stats`

输出 wiki 统计信息。

### 参数

无额外参数。

### 示例

```powershell
python src/scripts/main.py manage stats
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
python src/scripts/main.py manage add --item-key TSGZHJMK
python src/scripts/main.py manage add --item-key TSGZHJMK --dry-run
python src/scripts/main.py manage add --item-key TSGZHJMK --overwrite --no-fulltext
```

## `manage pull`

从 Zotero 顶层书目条目拉取已映射属性，更新唯一绑定的 `sources/` 页 YAML。默认只预览；指定 `--yes` 才写入。不会覆盖 source 正文、Zotero 子笔记或附件。

### 参数

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|---|---|---:|---|---|
| `--source-file` | 路径 | 条件必填 | 无 | `sources/` 下已有的页面；与 `--item-key` 至少提供一个。 |
| `--item-key` | 字符串 | 条件必填 | 无 | 已唯一绑定的 Zotero 顶层 item key。 |
| `--dry-run` | 布尔开关 | 否 | 默认预览 | 强制只预览，不写文件。 |
| `--yes` | 布尔开关 | 否 | 关闭 | 确认将预览字段写入 source YAML。 |

### 示例

```powershell
python src/scripts/main.py manage pull --source-file sources/example.md
python src/scripts/main.py manage pull --item-key ABCD1234 --yes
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
python src/scripts/main.py manage push --source-file sources/example.md
python src/scripts/main.py manage push --item-key ABCD1234 --yes
python src/scripts/main.py manage push --source-file sources/example.md --clear-field zotero_volume
python src/scripts/main.py manage push --source-file sources/example.md --clear-field zotero_volume --yes
```

## `manage upload`

上传普通 WebDAV 文件，或更新已有 Zotero 存储型附件的文件包。

### 参数

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|---|---|---:|---|---|
| `--file-path` | 路径 | 是 | 无 | 本地文件路径。 |
| `--remote-path` | 字符串 | 否 | 自动生成 | 普通文件模式的 WebDAV 目标相对路径。不能与 `--attachment-key` 同用，也不能指向 `zotero/`。 |
| `--attachment-key` | 字符串 | 否 | 无 | 已有 Zotero 个人库的存储型附件 key。与 `--remote-path` 二选一。 |
| `--yes` | 开关 | 附件 key 模式是 | 否 | 明确确认覆盖已有 Zotero 附件文件包。 |
| `--dry-run` | 开关 | 否 | 否 | 仅校验 Zotero 元数据、文件与目标，不写入 WebDAV。 |

### 行为

- 普通文件模式适合 PDF、补充材料和扫描件；使用 HTTPS 直连坚果云 WebDAV，且不得读写 Zotero 管理的 `zotero/` 文件包目录。
- 附件 key 模式仅适用于个人库中已存在的存储型附件。程序先通过 Zotero Web API 核对附件 key、文件名和版本，再更新 WebDAV 的 `zotero/<key>.zip` 与 `zotero/<key>.prop`。
- 附件 key 模式写入后会回读校验归档、文件名和校验和，并以版本条件更新 Zotero 附件元数据；发生部分失败时会尝试恢复原有文件包。

### 示例

```powershell
python src/scripts/main.py manage upload --file-path C:\papers\paper.pdf --remote-path raw/paper.pdf
python src/scripts/main.py manage upload --file-path C:\papers\paper.pdf --attachment-key ABCD1234 --yes
python src/scripts/main.py manage upload --file-path C:\papers\paper.pdf --attachment-key ABCD1234 --dry-run --yes
```

## `manage download`

从 WebDAV 下载普通文件，或解包已有 Zotero 存储型附件。

### 参数

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|---|---|---:|---|---|
| `--remote-url` | 字符串 | 二选一 | 无 | 普通文件的远程 HTTPS URL。不能与 `--attachment-key` 同用。 |
| `--attachment-key` | 字符串 | 二选一 | 无 | 已有 Zotero 个人库的存储型附件 key。 |
| `--target-path` | 路径 | 是 | 无 | 本地保存路径。 |

### 行为

- `--target-path` 必须位于 wiki 的 `raw/` 目录，例如 `raw/paper.pdf`；会自动创建目标目录。
- 普通文件模式不能访问 `zotero/` 附件包目录。
- 附件 key 模式会先核对 Zotero Web API 中的附件元数据，再读取 `.zip/.prop` 文件包，验证归档结构、文件名和校验和后解包保存到 `wiki/raw/`。
- 附件 key 模式只使用 WebDAV，不访问 Zotero Desktop 或本机 storage。若返回 WebDAV 包缺失，只能说明远端包不可用，不能据此判断 Zotero 条目或本机附件不存在；请检查附件包同步状态，或另行核验并归档可用的原文副本。

### 示例

```powershell
python src/scripts/main.py manage download --remote-url https://example.com/paper.pdf --target-path raw\paper.pdf
python src/scripts/main.py manage download --attachment-key ABCD1234 --target-path raw\paper.pdf
```

## `manage audit`

只读审计 Zotero 顶层书目与 `sources/` 的唯一绑定、失效 key、重复绑定及现有反向 tag 冲突；不核查题录内容或 `syntheses/`。全库审计通过 Zotero Web API 分页遍历顶层条目，排除附件、笔记、批注和删除项；带 `--path` 或 `--item-key` 的子集审计只按目标 item key 请求 Zotero 条目，同时扫描本地 source 以确认绑定唯一。Zotero API 不可用时返回阻塞错误，绝不据此给出一致结论。

```powershell
python src/scripts/main.py manage audit --scope all --report reports/researcher-zotero-audit.md
python src/scripts/main.py manage audit --collection-key ABCD1234 --strict
python src/scripts/main.py manage audit --path sources/example.md --item-key ABCD1234
```

支持 `--scope`、`--collection-key`、可重复的 `--path` 与 `--item-key`、`--report`、`--json`、`--strict`。子集检查的 `stats.coverage` 为 `subset`，不能据此推断全库一致。审计报告会单独记录操作错误，Zotero 不可访问不视为一致。

## `manage backfill`、`bind`、`refresh`、`publish` 与 `tag`

这些命令涉及 wiki 或 Zotero 写入，均采用两阶段操作：先以 `--dry-run` 检查完整预览，再使用 `--yes` 执行。没有 `--yes` 时不会写入。

```powershell
python src/scripts/main.py manage backfill --scope all --dry-run
python src/scripts/main.py manage backfill --from-report reports/researcher-zotero-audit.md --yes
python src/scripts/main.py manage bind --source-file sources/example.md --item-key ABCD1234 --dry-run
python src/scripts/main.py manage refresh --source-file sources/example.md --dry-run
python src/scripts/main.py manage publish --source-file sources/example.md --ris metadata.ris --dry-run
python src/scripts/main.py manage tag --from-report reports/researcher-zotero-audit.md --dry-run
```

`publish` 必须提供正式 RIS 或 BibTeX，并且 source 或交换文件需具备 DOI、ISBN、arXiv、PMID 等强标识符；创建时会保留交换文件中的作者、期刊、卷期页、摘要与 URL。source 与交换文件的强标识符、标题或年份冲突时会拒绝创建。标题或作者年份近似匹配不会触发创建。`refresh` 只更新允许的 Zotero 元数据字段，保留 source 的人工正文。

## `manage remove`

只用于清理身份明确的重复 Zotero 顶层书目，不删除 wiki source，也不自动合并字段。命令要求删除项与保留项的 DOI、规范化题名、年份、原生条目类型及作者身份匹配；待删除项必须没有 attachment/note/annotation 子项、没有 source 绑定，且不得含有保留项中不存在的标签或集合。任一条件不满足即阻止删除。先执行预览，再确认删除：

```powershell
python src/scripts/main.py manage remove --keep-item-key ABCDEFGH --remove-item-key IJKLMNOP --dry-run
python src/scripts/main.py manage remove --keep-item-key ABCDEFGH --remove-item-key IJKLMNOP --yes
```

实际删除使用 Zotero Web API `DELETE /items/<key>` 与当前 item version 的 `If-Unmodified-Since-Version` 条件；删除后回读保留项，并确认删除 key 已不可读取。版本冲突、API 错误或回读异常均返回失败，不报告删除成功。删除前若有需要保留的元数据，应先人工核验并更新保留项，再重新预览。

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
