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
| `manage lint` | 可重复 `--path <wiki 相对目录或 Markdown 文件>`，默认全量 | 扫描六个核心目录的 Markdown；检查 YAML 语法、重复 frontmatter 键、必要字段与字段值格式，以及 wikilink/Markdown 链接的写法和目标是否存在 | `consistent`、`scope`、`pages_scanned`、`issue_count`、`issue_counts`、`issues` |
| `manage audit` | `--scope all`（默认）、可选 `--collection-key <key>`、可重复 `--path sources/<文件或目录>` / `--item-key <key>`、`--report <路径>` | 全库模式分页读取 Zotero 顶层书目；子集模式按目标 item key 定向读取 Zotero，同时扫描本地全部 source 以核对重复绑定。检查 item key 是否存在、是否被多个 source 绑定，以及现有反向 tag 是否一致；不比较题录内容 | `bindings`（逐篇匹配数和状态）、`consistent`、`stats`、`items`、`conflicts`、`errors`、可选 `report_path` |

`validate` 不检查页面内容或文件哈希；`lint` 不连接 Zotero。`lint` 检查公共字段 `title/pageType/id/createdAt/updatedAt`、`rawType/path`、`entityType`、`scope` 等必要字段的存在和格式；source 只在已声明 Zotero 信息时要求 `zotero_item_key` 与 `zotero_type` 同时存在。`zotero_type` 按 source schema 校验，合法值为 `paper`、`review`、`meta-analysis`、`preprint`、`lecture-notes`、`report`、`book-chapter`、`book`、`thesis`、`software` 和 `dataset`。未声明 Zotero 信息的 source 可能是非学术来源，单靠 lint 无法判定。可选字段如 `raw_path`、`status` 不检查，字段顺序、目录匹配、重复 ID、交叉引用区块位置也不检查。链接检查包括语法与断链：wikilink 和 Markdown 本地目标必须存在；外部 URL 不请求；不判断目标位于哪个知识目录才合理，也不核验目标正文。原文是否已核读而必须设置 `raw_path` 仍需人工核验。`lint --path` 可以重复指定目录或文件。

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

可选 source 字段 `zotero_date` 与 Zotero `date` 双向映射，只对 YAML 已声明该字段的页面执行 pull；保留日期原字符串，不从日期推断或重写年份。核验题名页或出版记录后，可先预览再 push 更正。

可选 source 字段 `zotero_creators` 用于需要明确同步作者、编者、译者等责任角色的页面。值为 Zotero creator 对象列表，至少包含 `creatorType` 和姓名字段；人名使用 `firstName`/`lastName`，机构或单字段姓名使用 `name` 与 `fieldMode: 1`。仅在 source YAML 显式声明时参与 pull/push；push 会按 Zotero item 类型校验创作者角色，先预览，再以版本条件写入并回读验证，不推断或扁平化角色。

source YAML 的 `zotero_publication_title` 与 Zotero 容器题名双向对齐，和文章题名 `title` 分开；普通期刊文章使用 `publicationTitle`，书籍章节使用原生字段 `bookTitle`，会议论文使用 `proceedingsTitle`。其他明确映射字段见下表。

可选 source 字段 `zotero_abstract` 与 Zotero `abstractNote` 双向对齐，仅在 source 显式声明时参与 pull/push；用于将已核验的完整摘要同步到对应书目项。推送前检查预览，写入需显式 `--yes` 并由命令回读验证。

学位论文可选字段 `zotero_university` 与 `zotero_thesis_type` 分别和 Zotero `university`、`thesisType` 双向对齐；仅 source 显式声明时参与 pull/push。`manage summarize` 会将其分别返回为 `bibliography.venue` 和 `bibliography.thesis_type`。

`manage summarize` 不按 Zotero 原生书目类型限制摘要提取；包括 `manuscript` 在内的顶层条目，只要能取得完整摘要，或有唯一绑定 source 的可读 `raw_path` PDF/TXT，就可以生成结构化摘要。处理既有 source 时保留其唯一绑定、有效 `raw_path` 和经核实的 `zotero_type`，原生类型本身不作为 source 内容分类。读取已绑定 PDF 时会比较 `pypdf` 与 `pdfplumber` 文本候选；`pdfplumber` 使用较小的水平容差减少英文词界粘连，再按词界质量选择候选。全文 TXT 中的中文摘要标签支持“摘要”“摘 要”等空白变体；标签与同行摘要正文可由一个或多个空格或冒号分隔，摘要后的“关键词/关键字”即使与正文处在同一物理行也作为摘要终止标记，独立的竖线分隔关键词行也可作为终止边界。无标签摘要既可按清晰版面边界识别，也可在纯文本首页按题名之后至关键词行或首个正文一级章节标题之间的文本识别；定位题名会依次尝试 source YAML 的 `title`、`aliases` 与来源记录标题，避免显示标题和原文题名不同而漏检。候选仍须通过摘要长度、句数和内容线索校验。版面解析支持标题跨行、夹空行和摘要后正文首字母拆行。Zotero 摘要末尾若为省略号，则视为疑似截断并优先尝试绑定 PDF；找不到完整 PDF 摘要时返回结构化错误，同时在 JSON 中保留原始 Zotero 摘要及截断标记，不将残缺文本交给模型。摘要候选应对照原文核查后使用。

PDF 摘要解析也将出版方版权/保留权利行（例如 Elsevier `All rights reserved`）识别为摘要终止边界；版权行及其后的正文不得混入摘要候选。

| 命令 | 输入 | 主要输出和写入边界 |
|---|---|---|
| `manage summarize` | `--item-key <key>`，可选 `--abstract <已核验摘要>` | 所有顶层书目类型均可进入摘要提取；优先使用显式摘要或完整 Zotero 摘要，缺失或疑似截断时尝试唯一绑定 source 的 `raw_path` PDF/TXT。若无可用完整摘要则返回结构化错误，不根据题录猜写。返回元数据、摘要、候选 YAML、题录、一句话总结与关键内容。若 item key 唯一绑定已有 source，候选保留稳定 `id`、`createdAt`、别名、有效 `raw_path`、经核实的 `zotero_type` 及其他扩展字段（弃用的 `sourceIds` 除外）；没有唯一绑定时不从重复 source 中任意选择。命令只读，不直接改 source |
| `manage add` | `--item-key <key>`，可选 `--slug`、`--title`、`--note-title`、`--no-fulltext`、`--overwrite`、`--dry-run` | 返回拟创建或已创建 source 的路径/状态；新页面使用公共 YAML 字段顺序及 `题录 → 一句话总结 → 关键内容 → 待确认 → 相关链接` 区块顺序，Zotero 内部 key 只保留在 YAML；不带 `--dry-run` 可写入 source |
| `manage pull` | `--source-file sources/<文件>.md` 或 `--item-key <key>`，可选 `--dry-run`、`--yes` | 从唯一绑定的 Zotero 顶层 item 拉取属性到 source YAML；可选 `zotero_creators` 仅在 source 已声明时拉取；默认预览，`--yes` 才写入；不修改正文、子笔记或附件 |
| `manage push` | `--source-file sources/<文件>.md` 或 `--item-key <key>`，可选重复 `--clear-field <source YAML 字段>`、`--replace-issn`、`--dry-run`、`--yes` | 将 source YAML 中明确映射的非空属性更新到对应 Zotero item；可选 `zotero_abstract` 对齐经核验的完整 `abstractNote`，可选 `zotero_creators` 对齐作者/编者等创作者角色；指定 `--clear-field` 可请求清除映射属性，但 source 对应字段必须为空；多值 ISSN 冲突时，只有显式指定 `--replace-issn` 才允许按 source 中完整 ISSN 列表替换；默认预览，`--yes` 才以带版本条件的局部更新写入并回读；不推送正文、子笔记或附件 |
| `manage backfill` | 可选 `--scope`、`--collection-key`、`--from-report`、`--dry-run`、`--yes` | 从 audit 的缺 source 项预览或补建 source；返回 `items` 与 `stats.planned` |
| `manage bind` | `--source-file <路径>`、`--item-key <key>`、可选 `--dry-run`、`--yes` | 比对身份后预览或写入绑定；返回 `items[].changes` 或 `conflicts` |
| `manage refresh` | 可选 `--source-file`、`--item-key` 或 `--from-report`、`--dry-run`、`--yes`；三种目标都不指定时处理全部 source | 从 Zotero 刷新 source 的允许字段；返回逐页 `items[].changes` 与失败信息 |
| `manage publish` | `--source-file <路径>`，`--ris <文件>` 或 `--bibtex <文件>`，可选 `--dry-run`、`--yes` | 按 DOI、arXiv、PMID、ISBN 向 Zotero 定向查询并核验重复项后预览或新建 item；搜索失败或分页重复时阻止创建；RIS 页码合并起止页，标准号按 ISBN/ISSN 类型识别；返回候选 payload、冲突或新 item key |
| `manage tag` | 可选 `--from-report`、`--dry-run`、`--yes` | 对 audit 发现的缺失反向 tag 预览或补写；返回 item key 与 tag |

`manage summarize` 对扫描版 PDF 的 OCR 是尽力尝试：需要 `pypdfium2`、Tesseract 可执行文件及匹配文献语言的训练数据；可用 `chi_sim` 和/或 `eng`。文本层提取失败或未识别出摘要时才进入 OCR；找不到 Tesseract 时，结构化错误会明确提示缺少可执行文件及回退方式；其他 OCR 失败或无法从前 12 页识别摘要时，也返回结构化失败，不会根据题录猜写摘要。

`manage summarize` 生成的 `one_sentence_summary` 与 `key_points` 应为中文，可保留必要的专名、缩写和标识符。领域构念应依原文语境使用准确、统一的中文译名；例如社会评价语境中的 `assertiveness` 应译为“主张性”，不能误译为“自信”。若发现普通英文行文，命令会尝试一次只修正语言、不改变事实的重试；若仍不符合要求，则返回结构化错误，不输出未经校正的混合语言摘要。

一句话总结应突出摘要中最重要的结论或发现：实证研究优先概括主要结果及其含义，不应只重述研究主题、目的或比较设计；理论或方法论文则概括其核心主张或贡献。摘要未提供结果时，不得推断或补造。

总结控制在 30–80 字且不得超过 80 字，生成时以不超过 60 字为压缩目标，不得堆叠背景、方法、工具、全部变量和一般倡议。超长时须基于同一摘要重新组织并校验，不能直接截断；先进行最多三次常规压缩，仍超长时再进行最多三次最终压缩，最终阶段目标不超过 35 字并要求模型返回前自检字数。六次重试后仍超长则以结构化错误返回，并报告末次候选字数；不得放宽上限或截断文本。

`manage publish` 通过 Zotero `qmode=everything` 对每个强标识符定向查询，并逐页做规范化后的精确相等比较；搜索请求失败或分页重复时按失败关闭处理，不创建条目。解析 RIS/BibTeX 时按记录类型映射 Zotero 原生 `itemType`（例如 RIS `TY - BOOK` / BibTeX `@book` 映射为 `book`，RIS `TY - JOUR` / BibTeX `@article` 映射为 `journalArticle`）；无法识别的类型必须阻止创建，不能默认伪装成期刊论文。解析 RIS 时将 `PB`、`CY`、`ET` 映射为 Zotero 出版社、出版地和版次，将 `SP` 与可选 `EP` 合并为 `pages`；BibTeX 支持对应的 `publisher`、`address` 和 `edition` 字段。BibTeX 的 `translator` 单独映射为 Zotero `translator` 创作者，不并入作者。`SN` 依 ISBN/ISSN 格式校验后分别映射至 `ISBN` 或 `ISSN`，不得将期刊 ISSN 当作 ISBN 写入。BibTeX 页码范围保留原字段值。

`pull/push` 的属性映射为：`title` ↔ `title`，`zotero_doi` ↔ `DOI`，`zotero_pmid` ↔ `PMID`，`zotero_issn` ↔ `ISSN`，`zotero_isbn` ↔ `ISBN`，`zotero_url` ↔ `url`，`zotero_volume` ↔ `volume`，`zotero_issue` ↔ `issue`，`zotero_pages` ↔ `pages`，`zotero_publisher` ↔ `publisher`，`zotero_place` ↔ `place`，`zotero_edition` ↔ `edition`，`zotero_series` ↔ `series`，`zotero_num_pages` ↔ `numPages`。`zotero_creators` 与 Zotero `creators` 列表双向对齐，保留 creatorType 与姓名字段；只对显式声明该字段的 source 生效。针对确需对齐原生条目结构的页面，可显式使用 `zotero_item_type` ↔ `itemType`、`zotero_proceedings_title` ↔ `proceedingsTitle`、`zotero_conference_name` ↔ `conferenceName`、`zotero_event_place` ↔ `eventPlace`；这些可选字段只在 source YAML 已声明时参与 pull，避免全库新增字段。`zotero_type` 是 source 的内容分类，不是 Zotero 原生类型。`zotero_item_type` 变更须按目标原生类型验证字段兼容性；`push` 先预览，再用版本条件局部 `PATCH`，并回读验证。PMID 只接受纯数字值。`pull` 还对齐 `zotero_item_key`、`zotero_type` 和 Zotero 可提供的 `zotero_citekey`；`push` 不改 item key、citekey、年份、标签或附件；作者/编者等角色只通过显式声明的 `zotero_creators` 对齐。空值默认不清除另一端已有属性；如需清除，只能对映射字段显式重复指定 `--clear-field <source YAML 字段>`，并且 source 中对应属性必须为空。清除请求会在预览中显示，只有 `--yes` 才执行；普通字段只发送变更值，显式清除字段发送空字符串，随后回读验证，不重传未修改属性。缺失绑定、重复绑定、字段不支持或 source 字段非空均阻止写入。Zotero 多值 `ISSN` 中已包含 source 的 `zotero_issn` 时视为已对齐；默认禁止覆盖冲突的多值字段。只有确认 source 持有完整且权威的 ISSN 列表时，才可先预览再指定 `--replace-issn`，并与 `--yes` 一起显式替换整个列表。

另有可选映射 `zotero_abstract` ↔ Zotero `abstractNote`，仅对 YAML 显式声明的 source 生效；只同步已核验的完整摘要，push 仍须先预览、显式确认并回读。

`pull` 与 `refresh` 对 Zotero 原生 `journalArticle`、`report` 和宽泛的 `manuscript` 类型保留 source 中已核实且兼容的内容细分类型；其中 `manuscript` 可保留 `paper`、`review`、`meta-analysis`、`preprint`、`lecture-notes`、`report` 或 `thesis`。Zotero 原生类型不提供这些细分信息时，新建 source 的候选仍需按原文题名页或出版记录人工核验，不能把候选类型当作已核实分类。对原生类型转换，调用者必须同时核对目标类型的字段集合；不兼容旧类型的属性不得静默丢弃。

`pull`、`push`、`backfill`、`bind`、`refresh`、`publish`、`tag` 的默认行为是预览，实际写入要求 `--yes`；`add` 默认可写入，需主动加 `--dry-run` 预览。

## 附件命令

| 命令 | 输入 | 主要输出 |
|---|---|---|
| `manage upload` | `--file-path <本地文件>`，可选 `--remote-path` 或 `--attachment-key`、`--dry-run`、`--yes` | 普通 WebDAV 文件返回远端路径；Zotero 附件返回附件 key、文件名、远端包路径及校验信息 |
| `manage download` | `--target-path raw/<文件>`，二选一 `--remote-url` 或 `--attachment-key`；远程 URL 可选 `--referer`、`--expected-title` | 返回 `downloaded_path`，附件模式另返回 key、文件名和包路径；WebDAV 包缺失时返回结构化 `error` 和 `hint` |

`manage download --attachment-key` 只读取 Zotero WebDAV 的 `.zip/.prop` 附件包，不访问 Zotero Desktop 或其本机 storage。缺包错误仅表示 WebDAV 未找到完整附件包，不代表 Zotero 条目或本机附件不存在；请检查附件包是否已同步至 WebDAV，或另行核验并归档可用的原文副本。

`manage download --remote-url` 对普通 HTTPS 地址发送通用 User-Agent，不附加坚果云凭据；只有 URL 与配置的 WebDAV 服务同源且位于 WebDAV 根路径下时，才按服务端质询发送凭据。可选 `--referer` 必须是与下载地址同源的 HTTPS URL，跨源重定向时会剥离 Referer。PDF 下载校验 `%PDF-` 文件头；可选 `--expected-title` 会用 pypdf 与 pdfplumber 检查 PDF 前两页是否含指定题名，无法提取或不匹配时拒绝写入。XML 下载校验可解析性并拒绝 HTML；连接中断或不完整响应最多重试两次，内容验证通过后才写入目标路径。

本手册描述已实现的 CLI 行为。外部检索是顶层 `search` 命令，写作指南是 SOP，二者都不属于 `manage` 的正文生成能力。
