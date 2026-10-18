# researcher manage 工具手册

本手册以 `scripts/main.py` 当前公开的 `manage` 子命令为准。以下命令从配置的 wiki 根目录运行，默认 `~/.agents/wiki`；`manage` 只负责 wiki 与 Zotero 的结构化操作，不生成论文或综述正文。

## 统一返回

所有命令向 stdout 输出一个 JSON 对象。通用信封字段如下；命令自己的结果字段仍保留在顶层。

| 字段 | 含义 |
|---|---|
| `schema_version` | 当前为 `1.0` |
| `success` | 命令是否成功执行，不等于内容一致 |
| `action` | 子命令名；若 `push` 另有创建或更新动作，旧值保留在 `operation` |
| `dry_run` | 是否只预览；只读命令通常为 `false` |
| `snapshot_at` | 审计快照时间；并非每个命令都填充 |
| `scope` | 命令处理范围 |
| `consistent` | 检查结果是否一致；非检查命令通常为 `null` |
| `stats` | 统计数据；字段依命令而异 |
| `items` | 结果或问题列表；部分命令还提供旧字段，如 `issues`、`sources` |
| `conflicts` | 需要人工裁定的冲突 |
| `errors` | 操作错误对象列表，通常含 `code` 和 `message` |
| `report_path` | 仅在确实写出报告时返回路径，否则为 `null` |

所有 `manage` 子命令接受 `--strict`。对 `validate`、`lint` 和 `audit`，`success: true` 表示检查运行完毕；`consistent: false` 表示发现问题。默认进程退出码仍可为 0，加 `--strict` 才会因 `consistent: false` 返回非零退出码。参数错误也返回 JSON 信封；`--help` 返回人类可读的帮助文本。

## 核查命令

| 命令 | 输入 | 实际核查 | 主要输出 |
|---|---|---|---|
| `manage validate` | 可选 `--source-wiki <目录>` | 六个核心目录、根目录 `AGENTS.md` 是否存在，配置列出的禁止根项目是否出现；给出 `--source-wiki` 时只比较文件相对路径是否缺失 | `consistent`、`wiki_root`、`missing_dirs`、`missing_files`、`forbidden_present`、`source_file_missing_count`、`source_file_missing` |
| `manage lint` | 可重复 `--path <wiki 相对目录或 Markdown 文件>`，默认全量 | 扫描六个核心目录的 Markdown；检查 YAML 语法、必要字段与字段值格式，以及 wikilink/Markdown 链接的写法和目标是否存在 | `consistent`、`scope`、`pages_scanned`、`issue_count`、`issue_counts`、`issues` |
| `manage audit` | `--scope all`（默认）、可选 `--collection-key <key>`、可重复 `--path sources/<文件或目录>` / `--item-key <key>`、`--report <路径>` | 全库模式分页读取 Zotero 顶层书目；子集模式按目标 item key 定向读取 Zotero，同时扫描本地全部 source 以核对重复绑定。检查 item key 是否存在、是否被多个 source 绑定，以及现有反向 tag 是否一致；不比较题录内容 | `bindings`（逐篇匹配数和状态）、`consistent`、`stats`、`items`、`conflicts`、`errors`、可选 `report_path` |

`validate` 不检查页面内容或文件哈希；`lint` 不连接 Zotero。`lint` 检查公共字段 `title/pageType/id/createdAt/updatedAt`、`rawType/path`、`entityType`、`scope` 等必要字段的存在和格式；source 只在已声明 Zotero 信息时要求 `zotero_item_key` 与 `zotero_type` 同时存在。未声明 Zotero 信息的 source 可能是非学术来源，单靠 lint 无法判定。可选字段如 `raw_path`、`status` 不检查，字段顺序、目录匹配、重复 ID、交叉引用区块位置也不检查。链接检查包括语法与断链：wikilink 和 Markdown 本地目标必须存在；外部 URL 不请求；不判断目标位于哪个知识目录才合理，也不核验目标正文。原文是否已核读而必须设置 `raw_path` 仍需人工核验。`lint --path` 可以重复指定目录或文件。

`audit` 从 source 页面只使用文件路径、`id`、`zotero_item_key`，从 Zotero item 只使用 item key 和反向 tag 做关联判定。`bindings` 对每篇参与审计的 source 返回 `zotero_item_key`、`zotero_match_count`、`source_binding_count`、`exists_in_zotero`、`unique_in_zotero`、`unique_source_binding` 和 `status`。匹配时先将 source key 去空白并转为大写，但原始值也会显示；格式不规范单独报冲突。Zotero 匹配数为 0 是 `not-found`，超过 1 是 `duplicate-zotero-item`；同一 key 绑定多个 source 是 `duplicate-source-binding`。缺少 `wiki:source.<id>` tag 是可选反向链接提示，不使 `consistent` 变为 `false`；现有 tag 指错、多重或孤立才是冲突。题名、DOI、作者、年份、PDF、摘要与正文事实不属于 audit。`bind`、`publish` 仍检查其写入前的元数据冲突；上传下载只检查各自处理的附件和传输条件，不自动证明学术内容正确。Zotero 不可访问时返回 `success: false` 和 `errors.code: blocked`，不可据此宣称一致。`--report` 才写入 Markdown 报告。`--scope` 当前作为结果范围标签；全库审计分页读取完整 Zotero 清单，`--collection-key` 只审计所选 Zotero 集合及已绑定这些 item 的 source，无法把缺 key 的 source 归属到某个集合。`--path` 与 `--item-key` 取并集；子集审计只按相关 key 请求 Zotero item，但仍扫描全部本地 source，以判断 item key 与 source id 是否重复。`stats.coverage: subset` 及 `scope: subset` 表示不能据此推断全库一致。`stats.sources_scanned` 是本地扫描的 source 总数，`stats.sources` 是本次参与绑定比较的 source 数。

## 查询命令

| 命令 | 输入 | 主要输出 |
|---|---|---|
| `manage stats` | 无 | `stats`：source 数量、Zotero key/DOI 覆盖、目录计数、计算时间 |
| `manage list` | 无 | `count`、`sources`；每项含 source `id`、文件、标题、Zotero key、DOI、pageType |
| `manage get` | `--source-id <source.id>` | `source`：单页元数据、完整 frontmatter、正文前 500 字、绝对文件路径；找不到时返回错误 |
| `manage filter` | 可选 `--has-zotero-key true|false`、`--has-doi true|false`、`--page-type <类型>` | `count`、`sources`；仅按已扫描到的 source 字段过滤 |
| `manage search` | `--keyword <词>` | `count`、`sources`；搜索本地 source 标题，不是外部学术检索 |

## 来源与 Zotero 操作

除下列映射字段外，source YAML 的 `zotero_publication_title` 与 Zotero 的 `publicationTitle` 双向对齐，用于期刊名或其他出版载体名称；它与文章题名 `title` 是不同字段。

| 命令 | 输入 | 主要输出和写入边界 |
|---|---|---|
| `manage summarize` | `--item-key <key>`，可选 `--abstract <已核验摘要>` | 优先使用显式摘要或 Zotero 摘要；两者缺失时先从唯一绑定 source 的 `raw_path` PDF 提取文本，未找到摘要再尝试 OCR 前三页；返回元数据、摘要、候选 YAML、题录、一句话总结与关键内容 JSON；只读，不直接改 source |
| `manage add` | `--item-key <key>`，可选 `--slug`、`--title`、`--note-title`、`--no-fulltext`、`--overwrite`、`--dry-run` | 返回拟创建或已创建 source 的路径/状态；不带 `--dry-run` 可写入 source |
| `manage pull` | `--source-file sources/<文件>.md` 或 `--item-key <key>`，可选 `--dry-run`、`--yes` | 从唯一绑定的 Zotero 顶层 item 拉取属性到 source YAML；默认预览，`--yes` 才写入；不修改正文、子笔记或附件 |
| `manage push` | `--source-file sources/<文件>.md` 或 `--item-key <key>`，可选重复 `--clear-field <source YAML 字段>`、`--dry-run`、`--yes` | 将 source YAML 中明确映射的非空属性更新到对应 Zotero item；指定 `--clear-field` 可请求清除映射属性，但 source 对应字段必须为空；默认预览，`--yes` 才以带版本条件的局部更新写入并回读；不推送正文、子笔记或附件 |
| `manage backfill` | 可选 `--scope`、`--collection-key`、`--from-report`、`--dry-run`、`--yes` | 从 audit 的缺 source 项预览或补建 source；返回 `items` 与 `stats.planned` |
| `manage bind` | `--source-file <路径>`、`--item-key <key>`、可选 `--dry-run`、`--yes` | 比对身份后预览或写入绑定；返回 `items[].changes` 或 `conflicts` |
| `manage refresh` | 可选 `--source-file`、`--item-key` 或 `--from-report`、`--dry-run`、`--yes`；三种目标都不指定时处理全部 source | 从 Zotero 刷新 source 的允许字段；返回逐页 `items[].changes` 与失败信息 |
| `manage publish` | `--source-file <路径>`，`--ris <文件>` 或 `--bibtex <文件>`，可选 `--dry-run`、`--yes` | 核验强标识符和重复条目后预览或新建 Zotero item；返回候选 payload、冲突或新 item key |
| `manage tag` | 可选 `--from-report`、`--dry-run`、`--yes` | 对 audit 发现的缺失反向 tag 预览或补写；返回 item key 与 tag |

`manage summarize` 对扫描版 PDF 的 OCR 是尽力尝试：需要 `pypdfium2`、Tesseract 可执行文件及匹配文献语言的训练数据；可用 `chi_sim` 和/或 `eng`。无法 OCR 或无法从前几页识别摘要时，返回结构化失败，不会根据题录猜写摘要。

`pull/push` 的属性映射为：`title` ↔ `title`，`zotero_doi` ↔ `DOI`，`zotero_issn` ↔ `ISSN`，`zotero_isbn` ↔ `ISBN`，`zotero_url` ↔ `url`，`zotero_volume` ↔ `volume`，`zotero_issue` ↔ `issue`，`zotero_pages` ↔ `pages`，`zotero_publisher` ↔ `publisher`，`zotero_place` ↔ `place`，`zotero_edition` ↔ `edition`，`zotero_series` ↔ `series`，`zotero_num_pages` ↔ `numPages`。`pull` 还对齐 `zotero_item_key`、`zotero_type` 和 Zotero 可提供的 `zotero_citekey`；`push` 不改 item key、类型、citekey、作者、年份、标签或附件。空值默认不清除另一端已有属性；如需清除，只能对映射字段显式重复指定 `--clear-field <source YAML 字段>`，并且 source 中对应属性必须为空。清除请求会在预览中显示，只有 `--yes` 才执行；`push` 使用带版本条件的局部 `PATCH`，普通字段只发送变更值，显式清除字段发送空字符串，随后回读验证，不重传未修改属性。缺失绑定、重复绑定、字段不支持或 source 字段非空均阻止写入。Zotero 多值 `ISSN` 中已包含 source 的 `zotero_issn` 时视为对齐，不用单个编号覆盖其他编号；多值冲突则阻止 `push` 写入。

`pull`、`push`、`backfill`、`bind`、`refresh`、`publish`、`tag` 的默认行为是预览，实际写入要求 `--yes`；`add` 默认可写入，需主动加 `--dry-run` 预览。互通写入默认按 `backup.enabled: true` 创建并校验 wiki ZIP 备份；显式设为 `false` 时跳过备份，结果中的 `stats.backup_path` 为 `null`。启用时备份路径可能出现在 `stats` 中。

## 附件命令

| 命令 | 输入 | 主要输出 |
|---|---|---|
| `manage upload` | `--file-path <本地文件>`，可选 `--remote-path` 或 `--attachment-key`、`--dry-run`、`--yes` | 普通 WebDAV 文件返回远端路径；Zotero 附件返回附件 key、文件名、远端包路径及校验信息 |
| `manage download` | `--target-path raw/<文件>`，二选一 `--remote-url` 或 `--attachment-key` | 返回 `downloaded_path`，附件模式另返回 key、文件名和包路径；失败返回结构化错误 |

本手册描述已实现的 CLI 行为。外部检索是顶层 `search` 命令，写作指南是 SOP，二者都不属于 `manage` 的正文生成能力。
