# Researcher 命令手册

本文档说明 `researcher` 技能对外可用的命令、参数和行为约定。  
迁移与发布说明见 [`researcher-distribution.md`](researcher-distribution.md)。

## 总览

`researcher` 目前提供两个一级入口：

- `search`
- `manage`

其中 `manage summarize` 负责读取单个 Zotero 条目并生成结构化摘要；`manage` 还负责 wiki、Zotero 和 WebDAV 相关操作。

顶层 `search` 与所有 `manage` 命令均返回标准 JSON，包含 `schema_version`、`success`、`action`、`dry_run`、`snapshot_at`、`scope`、`consistent`、`stats`、`items`、`conflicts`、`errors` 与 `report_path`。参数错误也返回 JSON；`--help` 保持人类可读。`success` 仅表示命令是否执行完成；只有 `--strict` 会因 `consistent: false` 返回非零退出码。

## 配置与备份

`scripts/config.json` 默认从技能脚本目录加载，与当前工作目录无关。真实凭据不写入配置文件：可用 `RESEARCHER_ENV` 指向本地 `.env`，未设置时依次尝试技能目录 `.env` 与 `~/.codex/.env`。环境变量已经存在时不会被本地文件覆盖。

写入前的 ZIP 备份由 `backup.enabled` 控制，默认为 `true`；设为 `false` 时，`bind`、`refresh`、`backfill`、`publish` 等互通写入不创建 ZIP 备份，返回结果中的 `backup_path` 为 `null`。启用备份时，`backup.path` 指定路径（相对路径以 wiki 根目录为基准），`backup.exclude` 可排除大型目录，默认排除 `raw/assets`。备份文件必须通过压缩包内容校验后才会用于后续写入。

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
| `--topic` | 字符串 | 否 | `general` | 生成报告时使用的主题名。 |
| `--dry-run` | 布尔开关 | 否 | 关闭 | 仅检索，不写入 wiki 报告。 |

### 行为

- 未指定 `--source` 或 `--sources` 时，系统会根据关键词自动判断主来源和备用来源。
- 中文关键词通常优先 `cnki`。
- 带明显 arXiv 特征的英文关键词会优先 `arxiv`。
- 结果可能写入稳定路径 `reports/检索报告：<主题>.md`，并在 YAML 中记录本次快照时间；启用 `--dry-run` 时不写入。

### 示例

```powershell
python src/scripts/main.py search --keyword "working memory" --limit 10
python src/scripts/main.py search --keyword "working memory" --source semantic_scholar --dry-run
python src/scripts/main.py search --keyword "认知负荷" --sources cnki,semantic_scholar --topic cognition
```

## `manage summarize`

只读单篇来源摘要入口。输入 Zotero 顶层条目的 item key，读取题录、`abstractNote` 和 PDF 附件元数据；两处均无摘要时，尝试从唯一绑定 source 的 `raw_path` PDF 提取摘要，并在文本提取失败时 OCR 前三页。再使用 DeepSeek 仅根据已取得的摘要生成结构化 JSON；不会创建或改写 source 页面。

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
| `one_sentence_summary` | `## 一句话总结` | DeepSeek 根据摘要生成的 1-2 句核心结论。 |
| `key_points` | `## 关键内容` | DeepSeek 根据摘要生成的 3-7 条关键发现、方法或结论。 |

另外返回 `abstract`（原始可核验摘要）、`zotero_attachment`、`abstract_source` 与 `deepseek`。若 Zotero 不可用、条目不存在、摘要缺失或 DeepSeek 调用失败，仍返回已取得的字段，并通过 `success: false`、`error` 与 `errors` 说明原因。

扫描版 PDF 的 OCR 需要 `pypdfium2`、Tesseract 与对应语言训练数据（支持 `chi_sim`、`eng`）；OCR 仅作为补充提取，不能保证识别正确。缺少依赖、语言数据或摘要边界无法识别时，命令返回结构化失败，不会根据题录猜写摘要；调用者应回到原文核验或显式传入已核验的 `--abstract`。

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

检查必要 YAML 字段及其格式、wikilink 和本地 Markdown 链接的语法与断链。不判断目标目录、正文事实、字段顺序或综合论断是否正确。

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

## `manage search`

按标题关键词搜索 wiki 中的 `source` 页面。

### 参数

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|---|---|---:|---|---|
| `--keyword` | 字符串 | 是 | 无 | 标题模糊搜索关键词。 |

### 示例

```powershell
python src/scripts/main.py manage search --keyword memory
```

## `manage add`

将 Zotero 项目导入为 wiki `source` 页面。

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

### 参数

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|---|---|---:|---|---|
| `--source-file` | 路径 | 条件必填 | 无 | `sources/` 下已有的页面；与 `--item-key` 至少提供一个。 |
| `--item-key` | 字符串 | 条件必填 | 无 | 已唯一绑定的 Zotero 顶层 item key。 |
| `--clear-field` | 字段名，可重复 | 否 | 无 | 显式清除 source YAML 对应字段为空的映射属性；先预览，再与 `--yes` 一起写入。 |
| `--yes` | 布尔开关 | 否 | 关闭 | 确认写入操作。 |
| `--dry-run` | 布尔开关 | 否 | 默认预览 | 强制只预览，不写入 Zotero。 |

映射字段为 `title`、`zotero_publication_title`、`zotero_doi`、`zotero_issn`、`zotero_isbn`、`zotero_url`、`zotero_volume`、`zotero_issue`、`zotero_pages`、`zotero_publisher`、`zotero_place`、`zotero_edition`、`zotero_series`、`zotero_num_pages`。其中 `zotero_publication_title` 对齐 Zotero `publicationTitle`（期刊或出版载体名称），与文章题名 `title` 分开同步。`pull` 另对齐 `zotero_item_key`、`zotero_type` 与可用的 `zotero_citekey`；`push` 不改变 Zotero item key、条目类型、citekey、作者和年份。空值默认不清除另一端已有内容；如需清除某个映射属性，可用 `--clear-field <source YAML 字段>` 显式提出请求，source 中对应字段必须为空，且默认预览、只有 `--yes` 才写入。`push` 使用带版本条件的局部 `PATCH`，只发送变更字段，显式清除时发送空字符串，不会覆盖其他未修改属性。重复绑定、无效 DOI、不支持的字段或 source 对应字段非空会阻止写入。Zotero 的 `ISSN` 可能含纸本和在线两个编号：source 的 `zotero_issn` 若已是其中之一，视为已对齐，不覆盖另一编号；若与多值 Zotero `ISSN` 冲突，`push` 拒绝写入。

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

`publish` 必须提供正式 RIS 或 BibTeX，并且 source 或交换文件需具备 DOI、ISBN、arXiv、PMID 等强标识符；创建时会保留交换文件中的作者、期刊、卷期页、摘要与 URL。source 与交换文件的强标识符、标题或年份冲突时会拒绝创建。标题或作者年份近似匹配不会触发创建。`refresh` 只更新允许的 Zotero 元数据字段，保留 source 的人工正文。`backfill`、`bind`、`refresh` 与 `publish` 在实际写入 source 前按 `backup.enabled` 配置创建并验证 wiki ZIP 备份；设为 `false` 时跳过备份。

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
