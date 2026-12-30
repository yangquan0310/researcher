# researcher manage 工具手册

本手册以 `scripts/main.py` 当前公开的 `manage` 子命令为准。以下命令从配置的 wiki 根目录运行，默认 `~/.agents/wiki`；`manage` 只负责 wiki 与 Zotero 的结构化操作，不生成论文或综述正文。

无标签全文 PDF/TXT 若在题名和作者/单位元数据之后紧接独立摘要段，可将该段作为候选；候选须通过更严格的长度、句数、研究内容及结果/主张线索校验，并由后续独立正文段提供边界。解析器不把任意首段直接当摘要。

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
| `consistent` | 检查或属性对齐结果是否一致；不提供该判定的非检查命令可为 `null` 或省略 |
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
| `manage lint` | 可重复 `--path <wiki 相对目录或 Markdown 文件>`，默认全量 | 扫描六个核心目录的 Markdown；检查 YAML 语法及重复键、必要字段与字段值格式，以及 wikilink/Markdown 链接的写法和目标是否存在 | `consistent`、`scope`、`pages_scanned`、`issue_count`、`issue_counts`、`issues` |
| `manage audit` | `--scope all`（默认）、可选 `--collection-key <key>`、可重复 `--path sources/<文件或目录>` / `--item-key <key>`、`--details`、`--report <路径>` | 全库模式通过 Zotero `/items/top` 分页读取顶层书目；集合模式通过 `/collections/<key>/items/top` 读取所选集合中的顶层书目，避免分页读取附件、笔记和批注。子集模式按目标 item key 定向读取 Zotero，同时扫描本地全部 source 以核对重复绑定。检查应绑定的学术 source 的 item key 是否存在、是否被多个 source 绑定，以及现有反向 tag 是否一致；显式标注非学术性质且未声明 Zotero 类型/key 的来源不要求绑定；不比较题录内容 | 默认全库返回绑定统计及 source 绑定异常，不展开未绑定 Zotero 条目的逐条列表；子集返回逐篇结果；`--details` 展开全库逐篇结果；`--report` 写入含完整逐篇表格的 Markdown。均返回 `consistent`、`stats`、`items`、`conflicts`、`errors`、`report_path` |

`validate` 不检查页面内容或文件哈希；`lint` 不连接 Zotero。`lint` 检查公共字段 `title/pageType/id/createdAt/updatedAt`、`rawType/path`、`entityType`、`scope` 等必要字段的存在和格式；source 只在已声明 Zotero 信息时要求 `zotero_item_key` 与 `zotero_type` 同时存在。`zotero_type` 支持 `paper`、`review`、`meta-analysis`、`preprint`、`lecture-notes`、`report`、`book-chapter`、`book`、`thesis`、`software` 和 `dataset`。软件 source 可配合 `zotero_item_type: computerProgram` 等原生类型使用；该字段不意味着 `summarize` 会将软件条目当作学术论文摘要。未声明 Zotero 信息的 source 可能是非学术来源，单靠 lint 无法判定。可选字段如 `raw_path`、`status` 不检查，字段顺序、目录匹配、重复 ID、交叉引用区块位置也不检查。链接检查包括语法与断链：wikilink 和 Markdown 本地目标必须存在；外部 URL 不请求；不判断目标位于哪个知识目录才合理，也不核验目标正文。原文是否已核读而必须设置 `raw_path` 仍需人工核验。`lint --path` 可以重复指定目录或文件。

`audit` 从 source 页面读取文件路径、`id`、`zotero_item_key`，以及仅用于区分绑定豁免的 `zotero_type` 和明确的来源性质行；从 Zotero item 只使用 item key 和反向 tag 做关联判定。只有同时未声明 `zotero_item_key`、`zotero_type`，且正文 `题录` 中明确写出 `来源性质：……非学术文献` 的 source 才豁免 Zotero 绑定；缺少该明确声明仍报告 `source-missing-item-key`。每条绑定的完整结果包含 `binding_required`、`zotero_item_key`、`zotero_match_count`、`source_binding_count`、`exists_in_zotero`、`unique_in_zotero`、`unique_source_binding` 和 `status`。为避免全库响应重复携带数千条成功或缺 source 明细，全库默认只返回 source 绑定异常行；子集模式自动返回所选页面明细，`--details` 可显式展开全库明细。统计中的 `source_keys_found`、`source_keys_unique_in_zotero`、`source_bindings_unique`、`source_binding_exemptions`、`missing_source_count` 和 `missing_wiki_source_tags` 汇总全量结果；缺 source 条目的逐条明细只在子集、`--details` 或完整 Markdown 报告中展开。缺少 `wiki:source.<id>` tag 是可选反向链接提示，不影响 `consistent`；全库默认仅以计数报告，子集或 `--details` 才在 `items` 中列出逐条提示。需要完整 Markdown 明细时用 `--report`，报告保留全部绑定行及异常明细，但命令 JSON 响应仍保持紧凑。`backfill` 会在内部请求完整审计明细以保持原行为。现有 tag 指错、多重或孤立才是冲突。题名、DOI、作者、年份、PDF、摘要与正文事实不属于 audit。`bind`、`publish` 仍检查其写入前的元数据冲突；上传下载只检查各自处理的附件和传输条件，不自动证明学术内容正确。Zotero 不可访问时返回 `success: false` 和 `errors.code: blocked`，不可据此宣称一致。`--scope` 当前作为结果范围标签；全库审计分页读取完整 Zotero 清单，`--collection-key` 只审计所选 Zotero 集合及已绑定这些 item 的 source，无法把缺 key 的 source 归属到某个集合。`--path` 与 `--item-key` 取并集；子集审计只按相关 key 请求 Zotero item，但仍扫描全部本地 source，以判断 item key 与 source id 是否重复。`stats.coverage: subset` 及 `scope: subset` 表示不能据此推断全库一致。`stats.sources_scanned` 是本地扫描的 source 总数，`stats.sources` 是本次参与绑定比较的 source 数。

## 查询命令

| 命令 | 输入 | 主要输出 |
|---|---|---|
| `manage stats` | 无 | `stats`：source 数量、Zotero key/DOI 覆盖、目录计数、计算时间 |
| `manage list` | 无 | `count`、`sources`；每项含 source `id`、文件、标题、Zotero key、DOI、pageType |
| `manage get` | `--source-id <source.id>` | `source`：单页元数据、完整 frontmatter、正文前 500 字、绝对文件路径；找不到时返回错误 |
| `manage filter` | 可选 `--has-zotero-key true|false`、`--has-doi true|false`、`--page-type <类型>` | `count`、`sources`；仅按已扫描到的 source 字段过滤 |

## 来源与 Zotero 操作

DOI 规范化必须完整保留 DOI 后缀内部合法字符，包括旧式 DOI 中的 `<`、`>`；只剥离 URL 参数及明确处于末尾的引文标点，避免 `pull` 将 Zotero DOI 截断后误报字段差异。

当 Zotero 摘要缺失或疑似截断时，`summarize` 先解析唯一绑定 source 的 `raw_path` PDF；未得到合格摘要后，再依次检查按 source ID slug 命名的 `raw/<slug>-zotero-fulltext.txt` 与 `raw/papers/<slug>-zotero-fulltext.txt`，只有 PDF 与全文 TXT 均未提供可用摘要时才进入 PDF OCR。若 `raw_path` 直接指向 TXT，则直接解析该文件。全文 TXT 候选仍须通过摘要边界、长度和句数校验。除末尾省略号及网页“展开全部/阅读全文”等预览残留外，未闭合括号、以连字符连接的单字母残片结尾（如 `college-a`）、较长且无句末标点并以孤立小写单字母结尾（如 `various d`），以及以常见中文连接词或未完词组结尾（如“共同”“以及”“包括”“当”）也标记为疑似截断；这是启发式检测，未命中不等于摘要已确认完整。若 Zotero 摘要语法完整但不超过 180 字符且至多 2 句，命令也会尝试解析已绑定原文；PDF 会在前 12 页中按 source 标题定位无标签摘要，并在必要时处理前页的其他文章信息和摘要后的拆行正文首字母。只有通过边界与内容校验、至少 160 字符、长度不少于 Zotero 摘要 2 倍且至少多 2 句的原文候选，才替代 Zotero 摘要。未达到该标准时仍使用 Zotero 值，避免误拒合法短摘要；结果字段 `zotero_abstract_incomplete_vs_source` 表明是否因原文更完整而切换。

若 Zotero `abstractNote` 明确只是章节目录（如 `This chapter contains sections titled:`）、题名/章节名/页码等短目录残片，或仅为 `null`、`none`、`undefined`、`n/a` 等空值标记，则将其视为缺失/非实质摘要，并允许绑定 PDF/TXT/XML 使用明确摘要边界或经过严格题名、摘要内容和正文边界校验的无标签摘要回退。无论 Zotero 摘要为何种非实质内容，均不得因此关闭合格的原文回退；仍无实质摘要时返回结构化错误，不将目录、题名或正文片段交给模型。

可选 source 字段 `zotero_date` 与 Zotero `date` 双向映射，只对 YAML 已声明该字段的页面执行 pull；保留日期原字符串，不从日期推断或重写年份。核验题名页或出版记录后，可先预览再 push 更正。

可选 source 字段 `zotero_creators` 用于需要明确同步作者、编者、译者等责任角色的页面。值为 Zotero creator 对象列表，至少包含 `creatorType` 和姓名字段；双字段姓名使用 `firstName`/`lastName`，单字段姓名（包括中文姓名）在 source YAML 中使用 `firstName: ""` 与完整 `lastName`。Zotero Web API 返回的 `name` 单字段对象在 pull 时规范化为该 source 形式；push 再将空 `firstName` 与完整 `lastName` 转成 API 的 `name` 对象。旧 YAML 中的 `name` 与 `fieldMode` 仍可读取。比较时按姓名语义而非对象键形状判断，避免 pull/push 因等价表示不同而反复产生差异。仅在 source YAML 显式声明时参与 pull/push；push 会按 Zotero item 类型校验创作者角色，先预览，再以版本条件写入并回读验证，不推断或扁平化不同作者角色。

source YAML 的 `zotero_publication_title` 与 Zotero 容器题名双向对齐，和文章题名 `title` 分开；普通期刊文章使用 `publicationTitle`，书籍章节使用原生字段 `bookTitle`，会议论文使用 `proceedingsTitle`。其他明确映射字段见下表。

可选 source 字段 `zotero_abstract` 与 Zotero `abstractNote` 双向对齐，仅在 source 显式声明时参与 pull/push；用于将已核验的完整摘要同步到对应书目项。推送前检查预览，写入需显式 `--yes` 并由命令回读验证。

学位论文可选字段 `zotero_university` 与 `zotero_thesis_type` 分别和 Zotero `university`、`thesisType` 双向对齐；仅 source 显式声明时参与 pull/push。`manage summarize` 会将其分别返回为 `bibliography.venue` 和 `bibliography.thesis_type`。

`manage summarize` 从已绑定 PDF 提取摘要时会比较 `pypdf` 与 `pdfplumber` 文本候选；`pdfplumber` 使用较小的水平容差减少英文词界粘连，再按词界质量选择候选。全文 TXT 中的中文摘要标签支持“摘要”“摘 要”等空白变体；标签与同行摘要正文可由一个或多个空格或冒号分隔，摘要后的“关键词/关键字”标记即使与正文处在同一物理行、紧接句末标点或带“【关键词】”“［关键词］”等括号时也作为摘要终止边界，独立的竖线分隔关键词行也可作为终止边界。PDF 中被字距拆开的 `Abstract` 标签（如 `a b s t r a c t`）会先恢复为摘要标题，避免无标签回退把作者及出版信息当作摘要。同一行的英文摘要标签必须有明确冒号（如 `Abstract: ...`）；普通句子中或行首的小写词 `abstract` 不得单独充当标签，边界有歧义时失败关闭。扫描多个 PDF 页面时，不会把分散在不同页面的正文标题拼接成结构化摘要。无标签摘要既可按清晰版面边界识别，也可在纯文本首页按题名之后至关键词行或首个正文一级章节标题之间的文本识别；若全文 TXT 明确标注 `Abstract`，但没有关键词、版权或章节标题边界，可在首个空行处截断，不过首段仍须通过长度与句数校验。定位题名会依次尝试 source YAML 的 `title`、`aliases` 与来源记录标题，避免显示标题和原文题名不同而漏检。候选仍须通过摘要长度、句数和内容线索校验。版面解析支持标题跨行、夹空行和摘要后正文首字母拆行；摘要位于期刊关键词列表之后时仍需定位其标签，跨行出版版权信息也作为摘要边界。候选包含可识别的拆字页首词时，仅在前文已形成足够长度且具备研究范围、结果信号时才据此截断，避免把后续正文并入摘要。摘要候选若含有相邻作者姓名、出版说明或其他可识别的题录噪声，应拒绝或从候选中剥离，而不是把作者/出版信息并入摘要。Zotero creator 作者通常按独立 creator 项解析；若单个 author 的 `firstName` 确实以逗号分隔成“名字+姓氏”和第二位作者名，且 `lastName` 可明确作为第二位作者姓氏，则拆分为两个作者；其他含逗号姓名保持原样，避免猜拆。时间事实校验接受证据支持的年份上下文和完整或缩写的相邻年份范围（如 `1995–96`），但继续拒绝范围外年份和证据未支持的数量。Zotero 摘要末尾若有省略号、未闭合括号或连字符后仅余单字母残片，会视为疑似截断并优先尝试绑定 PDF/TXT；找不到完整摘要时返回结构化错误，同时在 JSON 中保留原始 Zotero 摘要及截断标记，不将疑似残缺文本交给模型。此启发式未命中不证明摘要完整；摘要候选仍应对照原文核查后使用。

无标签 PDF 首页摘要的内容校验接受明确报告实验数量和结果的句式（例如 `The results of 6 experiments indicate ...`）；该线索不能单独决定摘要边界，候选还须通过题名位置、长度、句数及正文边界校验。

两种 PDF 摘要候选质量接近时优先采用 `pdfplumber` 版面提取结果，避免把 PDF 字距造成的词内误插空格误判为更多有效 token；候选质量评分同时计入拉丁词数与汉字数，避免双语 PDF 中首页中文摘要因拉丁词数为零而输给后页英文摘要。只有 `pypdf` 候选明显更优时才优先采用。该启发式仍须对照原文核查。

PDF 摘要解析也将出版方版权/保留权利行（例如 Elsevier `All rights reserved` 或 `© 2016 The Authors. Published by Elsevier Ltd.` 开放许可页脚）识别为摘要终止边界；版权/许可行及其后的目录不得混入摘要候选。对 PDF 字体映射中可由英文所有格上下文确认的 `/C...`、`(cid:...)` 和控制字符标记会恢复撇号；无法根据上下文确认的字形不猜测替换。

Annual Reviews 等期刊可能在摘要后出现 `Review in Advance first posted on` 页脚，并在页脚前放置独立文章页码。该页脚作为摘要终止边界，独立页码会一并剔除，避免后续页眉或目录标题进入摘要。

APA 全文导出可能在首页重复题名，并在摘要后直接附有 `Public Significance Statement`。无标签摘要解析会以末次题名定位正文摘要，并在该声明前截断，避免摘要与意义声明拼接后因长度超限而被拒。

JSTOR 等 TXT 导出也可能把摘要排在分页符后的作者行之后、重复论文题名之前。提取器仅在同时识别到分页边界和作者行、候选通过严格长度/句数/内容校验且题名后仍有正文时接受此版式；不满足条件时保持失败关闭。

部分 PDF 首页会在摘要前列出编辑、审稿人与通讯作者信息；解析器跳过这些有标签的前置元数据后再验证无标签摘要。若候选只是无关键词边界的未来写作计划句（如 “In this paper we shall present/develop”），且不含结果/发现线索，则失败关闭，避免将引言首段误当摘要。

APA 全文导出也可能在题名之前出现 `INTRODUCTION` 版头，且作者姓名逐行排列。无标签摘要解析在前页限定范围内寻找题名，并跳过题名后的作者姓名与单位行，再评估其后的首个独立摘要段；候选仍须通过长度、句数、研究内容和内容线索校验。经验研究须有结果/发现线索；综述或理论导论可由作者明确的综述、论述或框架组织动作满足该内容线索。

中文期刊 PDF 可能在题名和作者行后直接排出无“摘要”标签的中文摘要，并以“关键词/关键字”行结束。解析器跳过短中文作者名并在该标记前截取首段；句号较少但含至少两个分号分句、长度充足且有明确研究范围与结论信号的中文摘要可按复合句处理，仍要求后续正文边界。异常控制字符只在摘要候选文本中清理。

PDF 首页若先出现运行页眉中的重复题名，后出现正文题名，则以首页最后一个题名匹配作为无标签摘要搜索起点；这可避免把上一条目末尾的参考文献或相邻栏内容误判为摘要。候选仍须通过现有长度、句数、内容线索和正文边界校验。

| 命令 | 输入 | 主要输出和写入边界 |
|---|---|---|
| `manage summarize` | `--item-key <key>`，可选 `--abstract <已核验摘要>` | 仅处理已支持的 Zotero 原生类型；不支持的类型返回 `unsupported-zotero-item-type`，不会伪分类为 `paper`。优先使用显式摘要或完整 Zotero 摘要；目录式章节说明、作者简介/生平资料不得作为摘要交给模型。末尾省略号、未闭合括号、或以连字符连接的单字母尾片均视为疑似截断，长小写词中插入数字（如 `findin7gs`）视为疑似 OCR 乱码；两类情况均优先尝试唯一绑定 source 的 `raw_path` PDF 前 12 页或全文 TXT/XML 提取完整摘要；PDF 文本层未找到时再尝试 OCR。该检测为启发式，未命中不证明摘要完整。TXT 只接受可识别的摘要标题/结构化边界，或题名至首个正文标题之间通过长度、句数和内容校验的摘要块，不将任意开头段落交给模型。若无完整摘要，不把疑似截断或乱码文本交给模型，而返回结构化错误；JSON 保留原始 Zotero 摘要及 `zotero_abstract_truncated`、`zotero_abstract_ocr_corrupted` 标记。支持摘要标签、结构化摘要、无标签摘要和学位论文版面清理；返回元数据、摘要、候选 YAML、题录、一句话总结与关键内容。若 item key 唯一绑定已有 source，候选保留稳定 `id`、`createdAt`、别名、有效 `raw_path` 及其他扩展字段（弃用的 `sourceIds` 除外）；没有唯一绑定时不从重复 source 中任意选择。命令只读，不直接改 source |
| `manage add` | `--item-key <key>`，可选 `--slug`、`--title`、`--note-title`、`--no-fulltext`、`--overwrite`、`--dry-run` | 返回拟创建或已创建 source 的路径/状态；仅接受已支持的 Zotero 原生类型，未知类型返回 `unsupported-zotero-item-type` 而不回退为 `paper`。新页面使用公共 YAML 字段顺序及 `题录 → 一句话总结 → 关键内容 → 待确认 → 相关链接` 区块顺序，Zotero 内部 key 只保留在 YAML；不带 `--dry-run` 可写入 source |
| `manage pull` | `--source-file sources/<文件>.md` 或 `--item-key <key>`，可选 `--dry-run`、`--yes` | 从唯一绑定的 Zotero 顶层 item 拉取属性到 source YAML；新增字段保持公共基础字段、source 目录字段（包括 `zotero_*` 与 `raw_path`）、扩展字段的顺序，不把题录字段追加到扩展字段之后；可选 `zotero_creators` 仅在 source 已声明时拉取；默认预览，`--yes` 写入无冲突字段，遇到 Zotero 空字段时保留 source 原值并报告冲突，不阻断其他字段；`consistent: false` 表示仍有未对齐字段；`success` 表示命令完成；不修改正文、子笔记或附件 |
| `manage push` | `--source-file sources/<文件>.md` 或 `--item-key <key>`，可选重复 `--clear-field <source YAML 字段>`、`--replace-issn`、`--dry-run`、`--yes` | 将 source YAML 中明确映射的非空属性更新到对应 Zotero item；可选 `zotero_abstract` 对齐经核验的完整 `abstractNote`，可选 `zotero_creators` 对齐作者/编者等创作者角色；指定 `--clear-field` 可请求清除映射属性，但 source 对应字段必须为空；多值 ISSN 冲突时，只有显式指定 `--replace-issn` 才允许按 source 中完整 ISSN 列表替换；默认预览，`--yes` 才以带版本条件的局部更新写入并回读；不推送正文、子笔记或附件 |
| `manage backfill` | 可选 `--scope`、`--collection-key`、`--from-report`、`--dry-run`、`--yes` | 从 audit 的缺 source 项预览或补建 source；返回 `items` 与 `stats.planned` |
| `manage remove` | 必填 `--keep-item-key <key>`、`--remove-item-key <key>`；可选 `--dry-run`、`--yes` | 比较两条 Zotero 记录的全部可编辑元数据、强标识符、重复项子项及本地 source 绑定；默认只预览。仅在记录字段完全相同、待移除项没有附件/笔记/批注且没有 source 绑定时，显式 `--yes` 才按 item version 条件删除，并以活动列表和删除记录回读验证 |
| `manage merge` | 必填 `--keep-item-key <key>`、`--remove-item-key <key>`；可重复指定 `--prefer-keep-field <字段>` / `--prefer-remove-field <字段>`；可选 `--dry-run`、`--yes` | 对强标识符相同的两个顶层条目预览安全字段合并；补齐保留项空字段、合并 tags/collections/relations 与 `extra` 的唯一行。两个非空冲突字段必须逐项指定采用方；标识符冲突、待移除项含子项或被 source 绑定时阻止操作。写入时先版本条件 PATCH 保留项并回读，再版本条件 DELETE 重复项并核验活动/删除记录 |
| `manage reparent` | 必填 `--attachment-key <key>`、`--from-parent-item-key <key>`、`--parent-item-key <key>`；可选 `--dry-run`、`--yes` | 核验附件、当前父项和目标顶层书目项；默认预览。写入只 PATCH 附件的 `parentItem`，用附件版本条件保护并回读验证，不传输或覆盖附件文件 |
| `manage detach` | 必填 `--attachment-key <key>`、`--from-parent-item-key <key>`；可选 `--dry-run`、`--yes` | 核验附件及预期当前顶层父项；仅支持可作为顶层附件的文件类型。默认预览；写入以附件版本条件将 `parentItem` 设为 `false` 并回读确认，不传输、覆盖或删除附件文件 |
| `manage bind` | `--source-file <路径>`、`--item-key <key>`、可选 `--dry-run`、`--yes` | 比对身份后预览或写入绑定；返回 `items[].changes` 或 `conflicts` |
| `manage refresh` | 可选 `--source-file`、`--item-key` 或 `--from-report`、`--dry-run`、`--yes`；三种目标都不指定时处理全部 source | 从 Zotero 刷新 source 的允许字段；返回逐页 `items[].changes` 与失败信息 |
| `manage publish` | `--source-file <路径>`，`--ris <文件>` 或 `--bibtex <文件>`，可选 `--dry-run`、`--yes` | 按 DOI、arXiv、PMID、ISBN 向 Zotero 定向查询并核验重复项后预览或新建 item；搜索失败或分页重复时阻止创建；RIS 页码合并起止页，标准号按 ISBN/ISSN 类型识别；成功创建后将唯一 item key 写入 source YAML，并按“公共基础字段 → Zotero key/type 与 raw_path → 扩展字段”顺序序列化，正文保持不变；返回候选 payload、冲突或新 item key |
| `manage tag` | 可选 `--from-report`、`--dry-run`、`--yes` | 对 audit 发现的缺失反向 tag 预览或补写；返回 item key 与 tag |

`manage summarize` 的摘要证据、PDF/TXT/XML 提取、质量限制与输出字段见 [`summarize-tool-reference.md`](summarize-tool-reference.md)。

`manage publish` 通过 Zotero `qmode=everything` 对每个强标识符定向查询，并逐页做规范化后的精确相等比较；搜索请求失败或分页重复时按失败关闭处理，不创建条目。解析 RIS/BibTeX 时按记录类型映射 Zotero 原生 `itemType`（例如 RIS `TY - BOOK` / BibTeX `@book` 映射为 `book`，RIS `TY - JOUR` / BibTeX `@article` 映射为 `journalArticle`）；无法识别的类型必须阻止创建，不能默认伪装成期刊论文。解析 RIS 时将 `PB`、`CY`、`ET` 映射为 Zotero 出版社、出版地和版次，将 `SP` 与可选 `EP` 合并为 `pages`；BibTeX 支持对应的 `publisher`、`address` 和 `edition` 字段。图书的 BibTeX `pages`/`pagetotal` 映射为 Zotero `numPages`，不写入不适用的 `pages` 字段；其他条目保留 `pages`/`SP`-`EP` 页码范围。BibTeX 的 `translator` 单独映射为 Zotero `translator` 创作者，不并入作者。`SN` 依 ISBN/ISSN 格式校验后分别映射至 `ISBN` 或 `ISSN`，不得将期刊 ISSN 当作 ISBN 写入。BibTeX 页码范围保留原字段值。

`manage publish` 接受 Zotero 单条创建响应的 `success: {"0": "<itemKey>"}`，也接受批量写入响应中的 `successful` key/object 形式。遇到逐项 `failed` 响应时，错误信封保留 Zotero 返回的失败原因；若响应含糊，不得自动重试，须先按强标识符只读核查服务端状态。

`publish` 写回 source 时，YAML 顺序为公共基础字段 `title`、`pageType`、`id`、`createdAt`、`updatedAt`，随后是 source 目录字段 `zotero_item_key`、`zotero_type`、`raw_path`，再保留其余扩展字段的原有相对顺序；只更新 frontmatter 与 `updatedAt`，正文内容不改写。

`pull/push` 的属性映射为：`title` ↔ `title`，`zotero_doi` ↔ `DOI`，`zotero_pmid` ↔ `PMID`，`zotero_issn` ↔ `ISSN`，`zotero_isbn` ↔ `ISBN`，`zotero_url` ↔ `url`，`zotero_volume` ↔ `volume`，`zotero_issue` ↔ `issue`，`zotero_pages` ↔ `pages`，`zotero_publisher` ↔ `publisher`，`zotero_place` ↔ `place`，`zotero_edition` ↔ `edition`，`zotero_series` ↔ `series`，`zotero_num_pages` ↔ `numPages`。`zotero_publication_title` 按原生 item 类型映射到期刊 `publicationTitle`、书章 `bookTitle` 或会议论文 `proceedingsTitle`；类型转换时只有 source 中对应题名与旧容器字段完全一致，才视为已显式迁移，不一致则阻断并要求裁定。显式声明的 `zotero_date` 与 Zotero `date` 双向对齐，原样传递日期字符串，不推断或重写年份。`zotero_creators` 与 Zotero `creators` 列表双向对齐，保留 creatorType、角色与作者顺序；单字段姓名在 source 中规范为 `firstName: ""`/`lastName`，与 Web API 的 `name` 形式转换但按语义比较，避免等价值产生往返差异。只对显式声明该字段的 source 生效，原生类型转换时按目标类型校验创作者角色。针对确需对齐原生条目结构的页面，可显式使用 `zotero_item_type` ↔ `itemType`、`zotero_proceedings_title` ↔ `proceedingsTitle`、`zotero_conference_name` ↔ `conferenceName`、`zotero_event_place` ↔ `eventPlace`；这些可选字段只在 source YAML 已声明时参与 pull，避免全库新增字段。`zotero_type` 是 source 的内容分类，不是 Zotero 原生类型。`zotero_item_type` 变更须按目标原生类型验证字段兼容性；`push` 先预览，再用版本条件局部 `PATCH`，并回读验证。PMID 必须是 1–10 位纯数字，包含早期短编号。`pull` 还对齐 `zotero_item_key`、`zotero_type` 和 Zotero 可提供的 `zotero_citekey`；`push` 不改 item key、citekey、标签或附件；日期只在显式声明 `zotero_date` 并核实原始日期字符串后更新，作者/编者等角色只通过显式声明的 `zotero_creators` 对齐。空值默认不清除另一端已有属性；如需清除，只能对映射字段显式重复指定 `--clear-field <source YAML 字段>`，并且 source 中对应属性必须为空。清除请求会在预览中显示，只有 `--yes` 才执行；普通字段只发送变更值，显式清除字段发送空字符串，随后回读验证，不重传未修改属性。缺失绑定、重复绑定、字段不支持或 source 字段非空均阻止写入。Zotero 多值 `ISSN` 中已包含 source 的 `zotero_issn` 时视为已对齐；默认禁止覆盖冲突的多值字段。只有确认 source 持有完整且权威的 ISSN 列表时，才可先预览再指定 `--replace-issn`，并与 `--yes` 一起显式替换整个列表；显式替换会保留重复项数量进行比较，因此可清除 Zotero 中重复的相同 ISSN。

`pull` 遇到 source 已有值而 Zotero 对应字段为空时，保留 source 值并将该字段列入 `conflicts`；这类字段级冲突不阻断其他无冲突字段写入。预览和写入结果都保留冲突明细，且 `consistent: false` 表示仍有字段待核对。无效绑定、无效标识符、类型不兼容等影响身份或安全性的错误仍会阻断整次操作。

另有可选映射 `zotero_abstract` ↔ Zotero `abstractNote`，仅对 YAML 显式声明的 source 生效；只同步已核验的完整摘要，push 仍须先预览、显式确认并回读。

`pull` 与 `refresh` 对 Zotero 原生 `journalArticle`、`report` 和宽泛的 `manuscript` 类型保留 source 中已核实且兼容的内容细分类型；其中 `manuscript` 可保留 `paper`、`review`、`meta-analysis`、`preprint`、`lecture-notes`、`report` 或 `thesis`。未列入 Researcher 映射表的 Zotero 原生类型不会被默认归为 `paper`，`pull/refresh` 不会据此写入 `zotero_type`。Zotero 原生类型不提供这些细分信息时，新建 source 的候选仍需按原文题名页或出版记录人工核验，不能把候选类型当作已核实分类。对原生类型转换，调用者必须同时核对目标类型的字段集合；不兼容旧类型的属性不得静默丢弃。

`pull`、`push`、`backfill`、`bind`、`refresh`、`publish`、`tag` 的默认行为是预览，实际写入要求 `--yes`；`add` 默认可写入，需主动加 `--dry-run` 预览。

`remove` 是独立的破坏性 Zotero 操作，不属于 `audit`。它要求两个不同 item key 均有效、具有完全相同的强标识符与题录字段；除 `key`、`version`、`dateAdded` 和 `dateModified` 外，所有可编辑字段（包括 `tags`、`collections`、`relations`）必须相同。待移除 item 必须没有 child items，也不能仍被任何 source 页绑定；发现任一差异、子项、绑定或 API 读取失败都会失败关闭，不自动合并或转移数据。先预览，只有使用 `--yes` 才发出带 item version 的 DELETE 请求；随后确认 item 已不在活动列表且出现在 `/deleted` 删除记录中。该操作不修改 source 页面，调用者须先安全处理对应的重复 source 与 wikilinks。没有批量删除、恢复或按 DOI 自动删除模式。

`merge` 是单组 Zotero 顶层条目的显式合并与删除操作，不属于 `audit`。两条记录必须具有一致的至少一个强标识符，且不得存在 DOI/arXiv/PMID/ISBN 冲突；待移除项必须没有附件、笔记、批注或 source 绑定。它先把移除项的保留数据合入指定主项：主项空字段自动补齐；非空集合类字段去重并集；`extra` 按行去重合并；作者身份相同的 creator 采用信息更完整的姓名。其他两个非空值不相同的字段必须分别用 `--prefer-keep-field` 或 `--prefer-remove-field` 显式裁定，未裁定时只返回冲突、不写入。预览确认后加 `--yes`，先对主项作版本条件局部 PATCH 并回读核验，再以移除项版本条件 DELETE；若中间步骤失败，返回已完成阶段和剩余状态，不自动重试。它不迁移子项、不改 source 页面、不批量处理，也不根据题名相似度自动合并。

摘要标题归一化支持 PDF/TXT 文本层将中文“摘”和“要”拆到相邻两行的情况，两行之间最多允许一个空行；只清理该短标题行上的有限版面残留，不泛化替换正文。无标签摘要回退只检查识别出的前页范围，候选前缀通过增量统计避免重复扫描长篇全文。

结构化摘要的常见分节标签可以在一个文本段落中以内联形式出现；只识别文本起始或句点后的已知标签，并验证结果分节、上下文/方法分节及最小长度，边界不充分时失败关闭。

## 附件命令

| 命令 | 输入 | 主要输出 |
|---|---|---|
| `manage upload` | `--file-path <本地文件>`，可选 `--remote-path` 或 `--attachment-key`；附件 key 模式可用 `--attachment-filename <文件名>` 指定 Zotero 附件文件名；另有 `--dry-run`、`--yes` | 普通 WebDAV 文件返回远端路径；Zotero 附件返回附件 key、最终文件名、远端包路径及校验信息 |
| `manage download` | `--target-path raw/<文件>`，二选一 `--remote-url` 或 `--attachment-key`；可选 `--expected-title <题名>`，远程 URL 还可用 `--referer <同源 HTTPS URL>` | 返回 `downloaded_path`，附件模式另返回 key、文件名和包路径；WebDAV 包缺失时返回结构化 `error` 和 `hint` |

`manage download --attachment-key` 只读取 Zotero WebDAV 的 `.zip/.prop` 附件包，不访问 Zotero Desktop 或其本机 storage。缺包错误仅表示 WebDAV 未找到完整附件包，不代表 Zotero 条目或本机附件不存在；请检查附件包是否已同步至 WebDAV，或另行核验并归档可用的原文副本。

`manage upload --attachment-key` 可选 `--attachment-filename` 用于纠正现有存储型附件的错误文件名；该值必须是单一文件名，不能包含路径。`RESEARCHER_WEBDAV_URL` 已指向 Zotero 文件夹，附件包直接写入该目录根部，不再拼接额外子路径。预览和写入回读均使用同一名称，同时更新 WebDAV 包内文件名及 Zotero 附件 `filename` 元数据。未指定时沿用现有 Zotero 文件名，保持旧行为。

当下载目标、附件文件名或响应类型表明内容为 PDF 时，下载内容必须先通过 `%PDF-` 文件头校验，再由 PDF 解析器验证结构及至少一个页面；仅有文件头但无法读取页面树的损坏文件不得作为成功下载。结构校验或文件头校验失败均返回 `invalid-download-content`，不得创建或覆盖目标文件。PDF 检查不依赖服务器是否正确返回 `Content-Type`，可拦截 HTTP 200 的 HTML 登录页、反爬页、错误页及结构损坏的伪 PDF。以 `.xml` 结尾时，内容必须为可解析 XML 且不能被标记为 HTML；XML 校验失败同样返回 `invalid-download-content`，不写入或覆盖目标文件。

提供 `--expected-title` 时，还要在 PDF 前两页提取到相应题名才写入目标。题名连续匹配优先；若 PDF 版面导致抽取文本词序局部错乱，则要求题名实词充分覆盖且整体顺序相似后才接受。若 PDF 将该题名仅作为“Supplement to”等补充材料说明中的被引来源，而文档自身题名不同，不得据此通过校验；无法可靠匹配文档题名或题名不符时返回错误，不覆盖已有文件。此校验只能识别可提取文字中的明确补充材料关系，不能代替对版本身份的人工核对。

`manage download --remote-url` 访问普通 HTTPS 地址时发送 `User-Agent: Mozilla/5.0`，且不附加 WebDAV 凭据。只有 URL 与配置的 WebDAV 服务同源且路径位于配置的 WebDAV 根路径下时，才通过按该 URL 范围匹配的 HTTP Basic 认证处理器响应服务端质询；凭据不得预先写入请求头，也不得随跨源重定向转发。部分出版方可通过 `--referer` 提供来源页；该值必须为下载 URL 同源的 HTTPS URL，不接受用户信息或控制字符，并只发送到原始同源及其同源重定向目标。跨源重定向时剥离 Referer，附件 key 模式不接受该参数。

普通 URL 下载遇到连接超时、连接中断或不完整响应时，最多自动重试 2 次；每次重试都会重新发起请求，内容校验通过前不会创建或覆盖目标文件。

本手册描述已实现的 CLI 行为。外部检索是顶层 `search` 命令，写作指南是 SOP，二者都不属于 `manage` 的正文生成能力。
