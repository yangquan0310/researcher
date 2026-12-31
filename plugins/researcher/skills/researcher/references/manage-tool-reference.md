# researcher manage 工具手册

`researcher manage` 管理本地 Markdown 笔记，也可连接 Zotero 和 WebDAV。基本操作无需配置这些扩展。开始前核对 wiki 根目录及其 `AGENTS.md`，安装和私有配置见[安装与连接](distribution.md)。检索外部文献使用顶层 `researcher search`，示例见[技能向导](../SKILL.md)。

## 本地操作

### 初始化或补齐 wiki

```powershell
researcher manage init
```

核对 `wiki_root`、`items` 和 `conflicts`。默认使用 `WIKI_ROOT` 或用户设置的 `manage.wiki_root`，未设置时使用 `~/.agents/wiki`。`--path` 可指定本次初始化的目标，例如 `researcher manage init --path "./research-wiki"`。确认时保留相同的 `--path`。该选项不会改变后续命令的配置。

用户确认目标后，默认位置使用以下命令。

```powershell
researcher manage init --yes
researcher manage validate --strict
```

初始化创建下列六个内容目录，在 `raw/` 下补齐 `articles/`、`papers/`、`books/`、`notes/`、`assets/`，并从安装包生成缺失的 `AGENTS.md`。保留已有文件和自定义指南。发现冲突、符号链接或目录联接时，先检查路径再重新预览。用 `stats.pending`、`stats.created`、`stats.existing` 和 `stats.conflicts` 核对结果。

| 内容目录 | `pageType` | 说明 |
|---|---|---|
| `raw/` | `raw` | 原始资料及阅读记录。Markdown 填写 `rawType` 和相对路径 `path` |
| `sources/` | `source` | 一页整理一个来源，保留可追溯的题录和证据链接 |
| `syntheses/` | `synthesis` | 综合多篇来源，通过本地来源页支撑论述 |
| `concepts/` | `concept` | 概念、理论、变量和方法 |
| `entities/` | `entity` | 人物、机构、项目、工具等，填写 `entityType` |
| `reports/` | `report` | 检索或核查报告，填写 `scope` |

### 新建笔记

```powershell
researcher manage write --path "raw/notes/阅读记录.md" --content "核对文中使用的记忆测量方法。"
```

`manage write` 和 `manage init` 默认预览，也可显式加 `--dry-run`。用户核对后执行相同命令并加 `--yes`，两种开关互斥。笔记只允许新建，已有路径或重复 ID 会阻止写入。写后按路径回读。

```powershell
researcher manage write --path "raw/notes/阅读记录.md" --content "核对文中使用的记忆测量方法。" --yes
researcher manage query --path "raw/notes/阅读记录.md"
```

- 使用六个内容目录下的相对 `.md` 路径。父目录须存在。隐藏路径、指南文件和越界链接不作为笔记目标。
- `raw/notes/` 可直接传普通正文，自动补齐标题、ID、时间、`rawType` 和 `path`。其他目录须传入包含 YAML 和正文的完整 Markdown。
- 公共字段为 `title`、`pageType`、`id`、`createdAt`、`updatedAt`。类型与目录对应，ID 以页面类型和点号开头，时间使用带 `+08:00` 时区且精确到秒的 ISO 8601 格式。
- Markdown 以 `---` 开头时用 `--content=` 绑定整段文本。下例从当前工作目录读取已核查的草稿并预览新建来源页。命令参数可能出现在进程列表或终端记录中，请勿传入凭据。

```powershell
$page = Get-Content -LiteralPath "./draft.md" -Raw -Encoding utf8
researcher manage write --path "sources/example.md" "--content=$page"
```

未启用 Zotero 时省略绑定字段，按[来源页结构](note-structure-guide.md)整理原文链接和标识符。启用同步时，每个学术来源页只绑定一个 Zotero 顶层条目。`manage write` 不上传笔记或触发索引。

### 查询、统计和检查

```powershell
researcher manage query --keyword "记忆测量" --limit 5
researcher manage stats
researcher manage lint --path "raw/notes/阅读记录.md" --strict
```

| 命令 | 输入和范围 | 主要结果 |
|---|---|---|
| `manage query` | `--keyword` 按字面搜索六个目录的标题和正文，忽略大小写。可加正整数 `--limit` 限制返回页数 | 每页返回首条匹配的 `path`、`title`、`snippet`。数量见 `stats.count` |
| `manage query` | `--path` 读取指定 Markdown 笔记，不能同时给出 `--keyword` 或 `--limit` | `items[0].content` 提供脱敏后的页面内容 |
| `manage stats` | 本机统计 | `stats` 含来源页数量、Zotero 键和 DOI 覆盖、目录计数及计算时间 |
| `manage list` | 只列出 `sources/` 直属且有 `id` 的 Markdown 页面，跳过 `index.md` 和文件名以 `_` 开头的页面。`get`、`filter` 和 `stats` 的来源页统计使用同一份清单 | `count` 和 `sources`，含 ID、文件、标题及已填的标识符 |
| `manage get` | `--source-id source.example`，按 YAML 的 ID 查询 | `source` 含元数据、完整 frontmatter 和前 500 个字符的正文预览 |
| `manage filter` | 可组合 `--has-zotero-key`、`--has-doi` 与 `--page-type`。前两者取 `true` 或 `false` | `count`、`sources` |
| `manage validate` | 检查六个核心目录、根目录指南和禁用项。可用 `--source-wiki` 对照另一库的相对文件路径 | `consistent`、`missing_dirs`、`missing_files`、`forbidden_present`、`source_file_missing` |
| `manage lint` | 默认检查全部 Markdown，可重复指定 `--path` 选择相对目录或文件 | `pages_scanned`、`issue_count`、`issue_counts`、`issues` |

`validate` 不比较文件内容或哈希。`lint` 检查 YAML 语法、重复键、必要字段与值格式、wikilink 和本地 Markdown 链接的写法与目标。它不请求外部 URL，也不核验条目、学术事实或原文阅读状态。仅当来源页声明了 Zotero 键或内容类型时，才要求 `zotero_item_key` 和 `zotero_type` 同时存在。

## 读取执行结果

业务命令向标准输出写入一个 JSON 对象。帮助和版本以文本显示。参数错误返回 JSON 和退出码 2。操作失败通常返回 1。全部 `manage` 子命令支持 `--strict`。检查执行成功且 `consistent` 为 `false` 时，默认退出码可以为 0，启用 `--strict` 后返回非零退出码。

| 字段 | 读取方式 |
|---|---|
| `schema_version`、`action` | 格式版本为 `1.0`，操作名对应子命令。原有的细分动作可见 `operation` |
| `success`、`consistent` | 前者表示执行是否成功，后者表示检查是否一致。未做一致性判定时可为 `null` |
| `dry_run` | 表示是否预览。只读命令也可能返回 `false` |
| `snapshot_at`、`scope` | 快照时间和范围。部分操作没有快照时间 |
| `items`、`stats` | 结果和统计。具体业务字段仍可在顶层读取 |
| `conflicts`、`errors` | 需人工裁定的冲突及操作错误 |
| `report_path` | 写出报告时的路径，其他情况下为 `null` |

## 可选的 Zotero 操作

需要 Zotero Web API 的命令使用配置中的库类型、库标识和 API 密钥。先核对目标库和操作权限。只有启用 Zotero 同步后，才需要维护来源页和条目的绑定。遇到已有记录不一致时，先说明差异、证据和受影响范围，再决定是否修正。

### 绑定审计

```powershell
researcher manage audit --scope all
```

- `manage audit` 默认分页读取顶层书目，核对来源页键是否存在、是否唯一绑定以及已存在的反向标签是否一致。它不逐字段比较题录，不验证 PDF、摘要和正文。Zotero 不可用时检查 `success` 和 `errors`，不能宣称一致。
- `--scope` 是范围标签。用 `--collection-key` 限定集合，只能归入已有绑定的来源页。用可重复的 `--path` 和 `--item-key` 检查来源页或条目的并集。子集模式按键查询条目，同时扫描本地来源页以发现重复绑定。子集结果不代表全库。
- 默认返回汇总和异常。使用 `--details` 查看全部绑定明细。子集自动展开。需要完整报告且已获准写入时，使用 `--report reports/绑定核查.md`。此参数会写文件，请先核对目标和同名文件。MCP 的 `audit_bindings` 不写报告。
- `stats.sources_scanned` 是本地扫描总数，`stats.sources` 是参与比较的来源页数。`source_keys_found`、`source_keys_unique_in_zotero`、`source_bindings_unique` 和 `source_binding_exemptions` 分别统计匹配、条目唯一性、绑定唯一性和豁免。缺来源页或反向标签见 `missing_source_count` 和 `missing_wiki_source_tags`。
- Zotero 绑定审计会报告缺键的学术来源页。技术来源未声明 `zotero_item_key` 和 `zotero_type`，且在题录中明确写出 `来源性质：非学术文献` 时，可豁免绑定。缺少 `wiki:source.<id>` 标签仅提示，已有错误、多重或孤立标签需核查。

### 导入、绑定与单篇摘要

| 命令 | 参数与行为 |
|---|---|
| `manage add` | 指定 `--item-key` 从已支持的 Zotero 顶层条目新建来源页。可选 `--slug`、`--title`、`--note-title`、`--no-fulltext` 和 `--overwrite`。**默认可写入，预览必须加 `--dry-run`**。已有来源页需先核对，覆盖单独授权 |
| `manage summarize` | 指定 `--item-key`，始终核对 Zotero 条目，身份不符时停止。命令递归检查 `sources/`，只从唯一绑定的来源页取用本地证据。`--abstract` 规范化后非空时，视为使用者已核验的摘要，直接采用。自动取材时跳过空值标记、纯链接、目录、截断或损坏的候选，无可用摘要时不请求模型。提交摘要可能计费。返回候选 YAML、题录、一句话总结和关键内容，不写入页面或条目。见[摘要工具参考](summarize-tool-reference.md) |
| `manage bind` | 用 `--source-file` 和 `--item-key` 指定来源页及已核验条目，检查身份与字段冲突 |
| `manage backfill` | 依据绑定审计补建来源页。`--scope` 是范围标签，`--collection-key` 可限定审计集合。`--from-report` 将报告中的键与本次审计发现的缺页条目键取并集，即使限定了集合，也要另查报告中加入的键 |
| `manage refresh` | 从 Zotero 刷新允许的来源页字段。无筛选时遍历全部来源页。`--from-report` 优先于 `--source-file`，后者优先于 `--item-key`。指定的报告缺失、无可识别的键或未匹配到页面时，返回 `source-not-found`，不刷新任何页。 |
| `manage tag` | 省略 `--from-report` 时，按全库审计结果补齐缺少的反向标签。指定报告后，只给报告列出且审计确认缺标签的条目补标签。报告不存在或没有可识别的键时，不执行审计或补标签。写入时保留原标签，条目版本必须是正整数。响应外层和 `data` 都包含版本时，两者须一致。 |
| `manage publish` | 用 `--source-file` 与已核验的 `--ris` 或 `--bibtex` 文件预览创建 Zotero 顶层条目。确认创建成功后将唯一键写回来源页 YAML，保留正文 |

`bind`、`backfill`、`refresh`、`tag`、`publish` 和下文的属性对齐、重复项及附件关系命令均默认预览。可显式指定 `--dry-run`。逐项检查目标、版本、变更字段和冲突，经用户明确确认后保留原参数，移除 `--dry-run` 并加 `--yes`。目标、范围或数据发生变化时重新预览。

`publish` 先核查已有绑定。已绑定来源只有在查询该键时收到 HTTP 404 才继续查重。有效绑定、空对象、附件、笔记、批注、键不符的条目、已删除条目、子项或其他请求失败都会阻止创建。新条目须有可识别的类型及 DOI、arXiv、PMID 或 ISBN 等强标识符。命令按标识符逐页查重，查重失败、分页重复或身份冲突时停止。图书总页数写入 `numPages`，期刊或章节页码写入 `pages`。核对出版地、版次、译者角色以及 ISBN 与 ISSN 的区别。创建响应不明确时先按标识符只读核查远端状态，避免重复提交。

批量操作的 `--from-report` 接受 `reports/` 内的 `.md` 或 `.json` 文件。Markdown 会提取独立的八位字母数字组合，可能包含与任务无关的值。JSON 读取 `items` 和 `conflicts` 中的 `key`。若用户只授权一份报告中的目标，先确认报告存在并逐条比对预览清单。遇到范围扩张、未识别出键或其他差异时，停止写入。

### 属性对齐

示例中的 `ABCDEFGH` 须替换为已唯一绑定的顶层条目键。每次只选定一个同步方向。也可以改用 `--source-file sources/example.md` 指向已有来源页。

```powershell
researcher manage pull --item-key ABCDEFGH
researcher manage push --source-file "sources/example.md"
```

- 两个命令都在联网前递归核对 `sources/` 中的绑定。其他目录层级出现重复绑定、目标页 YAML 分隔行含义不明或来源页身份无效时，命令会停止。写入前会重查绑定和来源页属性，若有变化，须重新预览。
- `manage pull` 从 Zotero 对齐来源页 YAML。若来源页已有值而 Zotero 为空，保留原值并报告冲突。其他无冲突字段仍可在确认后写入。查看 `consistent` 和 `conflicts` 确认是否还有差异。
- `manage push` 只在已核实的证据和用户授权范围内更新 Zotero。标识符无效、字段类型不兼容或试图改为子条目时，命令会停止。提交变更须有正整数版本，外层与 `data` 都提供版本时必须一致。读取和写后回读都要核对条目键与顶层书目身份，回读时还要核对变更字段。它不改条目键、citekey、标签、正文、子笔记或附件。
- 仅需预览时也可用 MCP 的 `preview_pull` 或 `preview_push`，参数为 `item_key`。实际执行仍需在 CLI 对同一范围重新核查并确认。
- 空值默认不清除另一端的属性。只有来源页相应字段为空且用户明确批准时，才可在 `push` 中重复使用 `--clear-field` 指定待清字段。先预览清单，写后回读。清除 `zotero_creators` 时，核对同一条目的 `creators` 已变为空列表。
- 处理多值 ISSN 时保留完整集合。Zotero 已包含来源页编号时，通常视为对齐。只有确认来源页具备完整权威编号并获准替换整组时，才可用 `--replace-issn` 预览，确认后再加 `--yes`。显式替换会比较重复项数量。

#### 字段对照

| 来源页字段 | Zotero 字段 |
|---|---|
| `title` | `title` |
| `zotero_publication_title` | 通常为 `publicationTitle`，书籍章节用 `bookTitle`，会议论文用 `proceedingsTitle` |
| `zotero_doi`、`zotero_pmid`、`zotero_issn`、`zotero_isbn`、`zotero_url` | `DOI`、`PMID`、`ISSN`、`ISBN`、`url` |
| `zotero_volume`、`zotero_issue`、`zotero_pages`、`zotero_num_pages` | `volume`、`issue`、`pages`、`numPages` |
| `zotero_publisher`、`zotero_place`、`zotero_edition`、`zotero_series` | `publisher`、`place`、`edition`、`series` |
| `zotero_date`、`zotero_abstract`、`zotero_creators` | `date`、`abstractNote`、`creators` |
| `zotero_item_type`、`zotero_proceedings_title`、`zotero_conference_name`、`zotero_event_place` | `itemType`、`proceedingsTitle`、`conferenceName`、`eventPlace` |
| `zotero_university`、`zotero_thesis_type` | `university`、`thesisType` |

日期、摘要、创作者、原生条目类型、会议和学位论文的专属字段仅在来源页已经声明时参与同步。`pull` 还对齐绑定键、内容分类及可用的 `zotero_citekey`。请逐项核对以下细节。

- DOI 保留后缀中的合法字符，包括旧式 DOI 的尖括号。PMID 使用 1 至 10 位纯数字。日期保留原字符串，不能从年份补全日期。
- `zotero_abstract` 只填写依据原文核实的完整摘要。不要推送一句话总结、段落摘录或模型生成的内容。
- `zotero_creators` 保留顺序和 `creatorType`，核实作者、编者和译者等角色。单字段姓名在来源页中用 `firstName: ""` 和完整的 `lastName` 表示，与 Web API 的 `name` 形式按姓名语义比较。旧 YAML 的 `name` 和 `fieldMode` 可读。
- `zotero_type` 描述来源内容，可取 `paper`、`review`、`meta-analysis`、`preprint`、`lecture-notes`、`report`、`book-chapter`、`book`、`thesis`、`software` 或 `dataset`。`zotero_item_type` 记录 Zotero 原生类型。对已核实且兼容的细分类型予以保留。不要从宽泛的原生类型直接推断学术分类。变更原生类型时检查目标字段、容器题名和创作者角色，避免丢失元数据。

### 重复条目与附件归属

以下命令会改变远端数据。使用预览核对身份、依赖、版本和拟改动范围，得到单独授权后才可执行。删除或合并只针对指定的一组条目。

| 命令 | 输入及核查 |
|---|---|
| `manage remove` | `--keep-item-key` 与 `--remove-item-key` 指定两个不同顶层条目。要求强标识符和所有可编辑字段一致，包括标签、集合与关系。待删除项不得包含子项或来源页绑定 |
| `manage merge` | 同样指定保留项和移除项。至少一个强标识符一致，其他标识符无冲突，移除项无子项或绑定。逐字段用 `--prefer-keep-field` 或 `--prefer-remove-field` 裁定冲突，选项可重复 |
| `manage reparent` | 用 `--attachment-key`、`--from-parent-item-key`、`--parent-item-key` 核对附件、当前父项与目标顶层书目项 |
| `manage detach` | 用 `--attachment-key` 与 `--from-parent-item-key` 核对附件和当前父项，只支持可独立存在的文件附件 |

合并时补齐空字段，合并集合、标签、关系和 `extra` 中的独立行，先按版本更新并回读保留项，再按版本删除移除项。删除后核对活动清单和删除记录。遇到中途失败先检查已完成步骤，禁止盲目重试。这些命令不会迁移条目的子项或自动改写来源页。

改挂和解绑只改变附件的 `parentItem`，不传输或删除文件。写入前和按原版本更新后都要核对附件键、类型、删除状态和父项。回读无法确认同一附件及其新状态时，先核查远端，避免重复写入。

## 文件与附件传输

传输前单独确认来源、目的路径、文件身份和覆盖范围。公开 HTTPS 下载无需配置 Zotero 或 WebDAV。使用 WebDAV 或 Zotero 附件键时按[安装说明](distribution.md)配置相应扩展。

| 命令 | 预览和写入方式 |
|---|---|
| `manage upload --file-path <本地文件>` | 普通 WebDAV 上传可用 `--remote-path` 指定远端路径。先加 `--dry-run` 预览。**移除预览开关即可上传**，须先确认是否会覆盖已有文件。禁止占用 Zotero 的保留路径 |
| `manage upload --file-path <本地文件> --attachment-key <附件键>` | 已有 Zotero 存储型附件使用此模式。不能同时指定 `--remote-path`。当前 CLI 要求附件模式带 `--yes`，预览用 **`--yes --dry-run`**。核对后另行授权，移除 `--dry-run` 才会实际提交 |
| `manage download --target-path raw/<文件>` | 指定 `--remote-url` 或 `--attachment-key`，二选一。**无预览开关**。运行前先核对目标和覆盖权限。成功后在 `downloaded_path` 查看保存位置 |

- 附件上传可用 `--attachment-filename` 指定单一文件名，不能包含路径。预览会检查 Zotero 和 WebDAV 的当前状态。提交时写入 `.zip` 与 `.prop`，回读验证后更新 Zotero 附件元数据。WebDAV 地址应直接指向附件目录。中途失败时，命令会尝试还原这两个文件，逐一回读核对原始字节或原本缺失的状态。检查 `recovered` 并单独核对 Zotero 条目。
- 按键下载读取 WebDAV 上的 Zotero 附件包，不依赖 Zotero Desktop 或本机存储目录。缺包时先核查远端同步状态，不能据此推断条目或本地附件不存在。
- 普通 URL 下载只接受无用户信息的 HTTPS 地址。可选的 `--referer` 必须与目标同源，跨源重定向时移除该请求头。公开请求不带 WebDAV 凭据，也不能跳转到受保护的目录。目标与 WebDAV 同源且位于配置目录内时须认证，认证请求不跟随跳转。同源路径含上级目录段、编码斜杠等歧义时，命令会拒绝下载。不要把签名链接、认证头或密码传入命令行。
- 普通 URL 遇到连接中断、超时或响应不完整时最多重试两次。PDF 校验文件头、可解析结构及页面数量。可用 `--expected-title` 核对前两页题名，避免误收补充材料。XML 校验要求内容可解析并排除 HTML。检查失败时不写入或覆盖目标文件。通过格式检查后，仍须人工确认原件身份和实际版本。
