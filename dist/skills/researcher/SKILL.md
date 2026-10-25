---
name: researcher
description: 科研检索、阅读、写作 SOP 与审计技能。用于文献搜索、Zotero 条目与来源页属性对齐、wiki 来源页维护、综述/实证/元分析写作流程指导、APA 7 与 Quarto 排版，以及知识库校验与归档。
metadata:
  dependencies:
    environment:
      - name: JINA_API_KEY
        required: true
        used_by: Jina MCP 的网页阅读、搜索与内容提取
        value_from: Jina MCP 宿主进程环境变量
      - name: EXA_API_KEY
        required: true
        used_by: Exa MCP 的语义网页检索与研究型发现
        value_from: Exa MCP 宿主进程环境变量
      - name: TAVILY_API_KEY
        required: true
        used_by: Tavily MCP 的联网检索与结果补充
        value_from: Tavily MCP 宿主进程环境变量
      - name: SEMANTIC_SCHOLAR_API_KEY
        required: true
        used_by: "scripts/main.py search --source semantic_scholar"
        value_from: researcher 宿主进程环境变量
      - name: ZOTERO_USER_ID
        required: true
        used_by: "scripts/main.py manage push --yes"
        value_from: researcher 宿主进程环境变量
      - name: ZOTERO_API_KEY
        required: true
        used_by: Zotero Web API 的条目、笔记、全文索引与标签同步
        value_from: researcher 宿主进程环境变量
      - name: SUMMARIZE_API_KEY
        required: true
        used_by: "scripts/main.py manage summarize"
        value_from: 私有 .env 或 researcher 宿主进程环境变量
      - name: RESEARCHER_WEBDAV_URL
        required: true
        used_by: Zotero WebDAV 文件夹地址
        value_from: 私有 .env 或 researcher 宿主进程环境变量
      - name: RESEARCHER_WEBDAV_USER
        required: true
        used_by: WebDAV 文件传输用户名
        value_from: 私有 .env 或 researcher 宿主进程环境变量
      - name: RESEARCHER_WEBDAV_PASSWORD
        required: true
        used_by: WebDAV 文件传输凭据
        value_from: 私有 .env 或 researcher 宿主进程环境变量
    local_paths:
      - name: wiki_root
        path: "${WIKI_ROOT}（未配置时默认 ~/.agents/wiki）"
        used_by: wiki 管理、校验、同步与写入
    local_applications:
      - name: Obsidian
        command: obsidian
        used_by: wiki Markdown 笔记的读取、创建、编辑、属性与关系维护
      - name: Quarto
        command: quarto
        used_by: Quarto 文稿渲染、APA 7 排版与编译前引用核验
      - name: gbrain
        command: gbrain
        used_by: 知识库向量化、精确检索、混合 RAG 查询与结构提取
      - name: Office CLI
        command: officecli
        used_by: Word、Excel、PowerPoint 文件的读取、检查与编辑
    mcp_services:
      - name: Jina MCP
        service: jina
        used_by: 网页阅读、网页搜索与内容提取
      - name: Exa MCP
        service: exa
        used_by: 语义网页检索与研究型发现
      - name: Tavily MCP
        service: tavily
        used_by: 联网检索与结果补充
      - name: gbrain MCP
        service: gbrain
        used_by: 知识库向量化、精确检索、混合 RAG 查询与结构提取
      - name: Office CLI MCP
        service: officecli
        used_by: Word、Excel、PowerPoint 文件的读取、检查与编辑
    external_services:
      - name: 坚果云 WebDAV
        url: https://dav.jianguoyun.com/dav/
        used_by: 普通文件与 Zotero 存储型附件的 HTTPS WebDAV 传输
      - name: Zotero Web API
        url: https://api.zotero.org
        used_by: 条目、子笔记、全文索引、标签与元数据同步
      - name: Semantic Scholar API
        url: https://api.semanticscholar.org
        used_by: 论文与引用元数据检索、核验
    required_skills:
      - name: zotero:Zotero
      - name: obsidian-markdown
      - name: obsidian-cli
---
# Researcher

`researcher` 是科研工作台入口，用来支持文献检索、阅读、来源页属性对齐、写作流程指导和审计检查。所有 CLI 命令的执行结果使用标准 JSON 信封；帮助文本属于命令用法说明。

## 适用场景

- 使用 Jina、Exa、Tavily 与 Semantic Scholar 发现、筛选和核验候选文献。
- Zotero Web API 负责条目、子笔记、全文索引、标签和元数据同步。
- 从 Zotero 创建一对一 `sources/` 页面，并对齐已绑定的 Zotero item 与来源页属性；多来源 `syntheses/` 由本地 source 链接组成。
- 维护 wiki 的 `sources/`、`syntheses/`、`concepts/`、`entities/`、`reports/` 与 `raw/` 结构，检查本地链接、YAML 及 Zotero 与 source 的绑定。
- 坚果云通过 HTTPS WebDAV 传递普通附件，并保存 Zotero 存储型附件的 `.zip/.prop` 包；下载必须指定并落入 `raw/`。
- 下载目标为 PDF 时，Researcher 会校验 `%PDF-` 文件头；遇到 HTML 防护页或其他非 PDF 响应会失败关闭，不写入或覆盖目标文件。
- 普通 URL 下载遇到连接中断或不完整响应时，最多自动重试 2 次；验证内容前不会写入目标文件。
- 使用 Obsidian CLI 读取、编辑、追加笔记内容，维护属性、标签、任务和反向链接。
- 通过 gbrain 的 MCP 或 CLI 入口生成 embedding，执行精确/关键词检索、混合 RAG 查询及链接/时间线提取。
- 通过 Office CLI 的 MCP 或 CLI 入口读取、检查和编辑 Word、Excel、PowerPoint 文件。
- 为综述、实证研究、元分析、APA 7、Quarto、数据可得性和终稿审计提供 SOP、模板与核查标准；写作部分不提供正文生成命令。

## 工作原则

1. 先理解研究问题、对象、变量、场景和产出形式。
2. 再检索，优先使用可追溯的学术来源。
3. 先分层证据，再写叙述，不把工具输出直接当结论。
4. 只写有来源支撑的内容，不虚构 DOI、作者、年份、样本量或统计结果。
5. 遇到 Zotero 与 wiki 不一致时，先报告 drift，再建议修复。

## 目录约定

- `scripts/`：Python 入口和业务逻辑
- `assets/`：模板、样式与静态资源
- `references/`：流程、规范、标准和写作指南
- `docs/`：技能说明和结构说明

## 知识库操作

`researcher` 使用 wiki 作为科研知识库。外部文献发现、wiki 结构与 Zotero 同步、笔记内容编辑、RAG 检索分别由不同工具负责，不能相互替代。

### 外部检索

- Jina MCP：网页阅读、网页搜索与内容提取。
- Exa MCP：语义网页检索与研究型发现。
- Tavily MCP：联网检索与结果补充。
- Semantic Scholar：论文与引用元数据检索、核验；通过 Python 编排入口调用：

```powershell
python skills/scripts/main.py search --keyword "working memory" --limit 10
python skills/scripts/main.py search --keyword "working memory" --source semantic_scholar --limit 10
python skills/scripts/main.py manage summarize --item-key RM4V9XK8
```

外部检索结果是候选来源，写入结论前仍需核对原始文献、DOI 与 Zotero 元数据。

顶层 `search` 与 `manage` 命令均输出标准 JSON 信封，公共字段包括 `schema_version`、`success`、`action`、`dry_run`、`snapshot_at`、`scope`、`consistent`、`stats`、`items`、`conflicts`、`errors` 和 `report_path`。参数错误也返回 JSON 信封；`--help` 保留人类可读用法文本。检索结果还保留 `papers`、`primary_engine` 等兼容字段；检索服务失败须通过 `success: false` 与 `errors` 表达，不得只记录 stderr 或把故障伪装为成功的空结果；stdout 只输出 JSON。

### 写作 SOP

`references/` 中的综述、实验、观察研究、元分析、APA 7、PRISMA 与终稿核查指南，以及 `assets/` 中的结构模板，是写作流程和人工核查依据。`researcher` CLI 不生成论文、综述或其他正文；内容撰写由使用者在核验来源后按 SOP 完成。

### 单篇摘要 JSON

PDF 首页无标签摘要的内容校验接受明确报告实验数量和结果的句式（如 `The results of 6 experiments indicate ...`）；候选仍须位于题名之后、正文标题/关键词之前并通过长度、句数、内容及结束边界校验，不将一般引言段落当作摘要。

无标签的 PDF/TXT 若在题名和作者/单位信息之后立即出现独立摘要段，解析器可评估该首段，但仅在其满足更严格的长度、句数、研究内容与内容线索，且后面存在独立正文段落时采纳；经验研究须有结果/发现线索，综述或理论导论须有明确的作者综述、论述或框架组织动作，不会仅因段落位于文件开头就将它视为摘要。APA 全文导出即使在题名前出现 `INTRODUCTION` 版头，也会在前页限定范围内继续定位题名；题名后的独立作者姓名行与单位行会作为前置信息跳过，不并入摘要候选。若 PDF 首页在前一条目末尾参考文献之前先出现重复页眉题名、后出现正文题名，无标签摘要解析以首页最后一个题名匹配作为搜索起点，避免将前一条目或相邻栏文本识别成摘要。

中文期刊 PDF 可能在题名和作者行后直接排出无“摘要”标签的中文摘要，并以“关键词/关键字”行结束。解析器跳过短中文作者名，并在该标记前截取首段；对于句号较少但含至少两个分号分句、长度充足且有明确研究范围与结论信号的中文摘要，可按复合句处理，仍要求后续存在正文内容。仅用于摘要段的 PDF 文本清理会将异常控制字符归为空格。

摘要标题归一化支持 PDF/TXT 文本层将“摘”和“要”拆到相邻两行的情况，两行之间最多允许一个空行；只清理该短标题行上的有限版面残留，不把正文中的普通“要”字合并成标签。长篇 TXT 的无标签前页回退只扫描识别出的前页范围，并以增量统计候选前缀，避免对全文反复重扫。

结构化摘要的已知分节标签可在同一段中以内联形式出现，例如 `Introduction: ... Method: ... Results: ... Conclusions: ...`；只在文本起始或完整句点后的标签位置识别，并要求上下文/方法与结果分节齐备和长度校验通过。

翻译精神分析结构模型时须区分 `id`、`ego`、`superego`，依次译为“本我”“自我”“超我”；原文的 `ego and superego` 应译为“自我与超我”，不得误作“自我与本我”。

当 Zotero 摘要不可用时，`summarize` 从唯一绑定 source 的 `raw_path` 解析 PDF、TXT 或 BioC/JATS XML；TXT 兼容配套全文文件。XML 只从明确标记的摘要节点提取，不将正文段落当作摘要；文件有大小上限，简单外部 DOCTYPE 引用会被剥离，实体声明和无法安全处理的 DTD 会被拒绝。候选必须通过摘要边界、长度和句数校验；返回中记录实际证据路径。PDF 文本层提取失败或未识别摘要时才尝试 OCR。

`manage summarize --item-key <key>` 返回结构化 JSON，包含 `yaml`、`bibliography`、`abstract`、`one_sentence_summary` 与 `key_points`。不支持的 Zotero 原生条目类型返回 `unsupported-zotero-item-type`，不生成错误的 `paper` 分类。对 Zotero `thesis`，`university` 映射为 `bibliography.venue`，`thesisType` 映射为 `bibliography.thesis_type`。

Zotero `abstractNote` 末尾若有省略号、未闭合括号、以连字符连接的单字母残片（如 `college-a`），或明显未完的中文连接词/词组（如“以及”“包括”“当”），会被标记为疑似截断并优先从唯一绑定 source 的 PDF/TXT/XML 提取；找不到完整摘要时返回结构化错误，不将疑似截断文本交给模型。摘要若含明显的长小写词内部数字插入（例如 `findin7gs`），会标记为疑似 OCR 乱码，并按同样的来源回退策略处理；无可信回退时返回 `zotero-abstract-ocr-corrupted`，不调用模型。该检测是保守启发式，不能证明未命中的摘要必然完整。JSON 保留原始 `zotero_abstract`、`zotero_abstract_truncated` 与 `zotero_abstract_ocr_corrupted`，供人工核验。

Zotero 摘要语法完整但很短（不超过 180 字符且至多 2 句）时，若唯一绑定 source 的 `raw_path` 指向可解析 PDF/TXT/XML，也会尝试提取原文摘要。PDF 前若有前一篇文章的致谢、目录或版权页，解析器会在前 12 页中寻找与 source 标题相匹配的无标签摘要，并识别摘要后被拆开的正文首字母；不能只凭页面较长或含元数据就认定为摘要。仅当原文候选已通过摘要边界与内容校验，且至少 160 字符、长度不少于 Zotero 摘要的 2 倍、并至少多 2 句时，才将其作为更完整证据；否则继续使用 Zotero 摘要。此比较不把短摘要直接判为截断，JSON 通过 `zotero_abstract_incomplete_vs_source` 标明是否因原文候选明显更完整而切换。合法短摘要在没有更完整原文候选时仍可正常使用。

从 source 绑定 PDF 提取摘要时，会比较 `pypdf` 与 `pdfplumber` 的文本候选；`pdfplumber` 使用较小的水平容差以避免相邻英文单词粘连。跨页存在多个合格摘要候选时，优先选择页码最靠前者，避免后页译文或重复摘要仅因文本更长、质量分更高而替代首页摘要。同一页的候选质量评分不得因词内插入空格造成的 token 数增加而虚增，并同时计入拉丁词与汉字；候选长度相近时比较孤立拉丁单字母数量，优先采用间距损坏较少的候选。候选均明显损坏或边界不可信时不得将其作为干净摘要交给模型。文本质量仍需以原文抽查确认。

若两种候选的质量评分接近，优先采用 `pdfplumber` 版面提取结果，避免把 PDF 字距造成的词内误插空格误判为更多有效 token；只有 `pypdf` 候选明显更优时才优先采用。该启发式仍须对照原文抽查。

Annual Reviews 等期刊 PDF 的 `Review in Advance first posted on` 页脚会作为摘要终止边界处理，并清除紧邻页脚前的独立文章页码，避免把出版页脚、后续页眉或目录标题拼入摘要。

`manage summarize --item-key <key>` 先读取 Zotero 顶层条目的题录、`abstractNote` 与 PDF 附件元数据；若 Zotero 摘要缺失，则从唯一绑定 source 的 `raw_path` PDF 前 12 页或全文 TXT 中尝试提取摘要。PDF 解析支持独立或与正文同行的 `Abstract`/`摘要` 标签、摘要末尾的 `Key points`/`Keywords`/`关键词`/`关键字` 分隔线（中文关键词标记即使与正文在同一物理行、紧接句末标点，或带“【关键词】”“［关键词］”等括号时也会截断摘要），也支持独立的竖线分隔关键词行；可有多级编号的 `Introduction/Method/Results/Discussion` 等结构化摘要标签，以及无标签摘要。全文 TXT 仅在能识别摘要边界时提取，不把开头段落直接当作摘要；若 TXT 明确标注 `Abstract`，但没有关键词、版权或章节标题边界，可在首个空行处截断，且首段仍须满足摘要长度与句数门槛。中文摘要标签支持“摘要”“摘 要”等空白变体；同一行标签与摘要正文之间可用一个或多个空格或冒号分隔。对 PDF 中字距拆开的英文标签（如 `a b s t r a c t`），先恢复标签再按其边界提取，避免将作者、单位及出版历史信息纳入摘要。无标签摘要既可根据版面边界识别，也可在 PDF 纯文本首页或 TXT 中按题名之后至关键词行或首个正文一级章节标题（包括 `1. Introduction`）之间的文本识别；两种方式均要求候选满足摘要长度、句数和内容线索校验。定位题名时会尝试 source YAML 的 `title`、`aliases` 与来源记录标题，避免显示标题遮蔽原文题名。PDF 版面解析还支持题名跨行、夹空行以及摘要后正文首字母拆行，并清理学位论文摘要中的独立页眉与罗马数字页码；摘要末尾的出版方版权或许可声明（包括版权符号与出版年份分行、Elsevier 开放许可文本）也作为终止边界，避免将权利说明和目录并入摘要。对于 PDF 字体映射中可由英文所有格上下文确认的 `/C...`、`(cid:...)` 和控制字符标记，会恢复撇号；无法根据上下文确认的字形不猜测替换。PDF 文本层提取失败或未识别出摘要时，才可选用 Tesseract OCR；扫描版识别需要 `pypdfium2`、Tesseract 及对应语言训练数据（`chi_sim` 和/或 `eng`），缺少 Tesseract 时返回明确的依赖提示。再由 DeepSeek 仅根据已取得的摘要生成 JSON；总结和关键内容要求使用中文，允许保留必要的专名、缩写与标识符。翻译领域构念时应使用符合原文语境的常用译名并保持一致；例如社会评价语境中的 `assertiveness` 应译为“主张性”，不得误译为“自信”。输出检测到普通英文行文时最多进行两次只修正语言、不增删事实的重试；重试仍不符合要求则返回结构化错误。`one_sentence_summary` 应突出摘要中最重要的结论或发现：实证研究优先概括主要结果及其含义，不应只重述研究主题、目的或比较设计；理论或方法论文则概括其核心主张或贡献。摘要未提供结果时，不得推断或补造。返回中的 `yaml`、`bibliography`、`one_sentence_summary` 与 `key_points` 分别对应 source 页的 YAML 头、`## 题录`、`## 一句话总结` 与 `## 关键内容`；YAML 候选按 wiki 公共字段顺序输出。若 item key 唯一绑定既有 source，候选保留该页的稳定 `id`、`createdAt`、别名、有效 `raw_path` 及其他扩展属性（弃用的 `sourceIds` 除外）；若没有唯一绑定，则生成新 source 候选，不猜选重复绑定中的某一页。同时保留原始 `abstract` 以便核验。此命令只读，不创建或覆盖 `sources/*.md`。

新建 source 的 `zotero_type` 是候选分类：唯一绑定的既有 source 若含与 Zotero 原生类型兼容的类别，则优先保留；对 `journalArticle`，只有题名或摘要明确出现元分析标记时才推断为 `meta-analysis`，题名明确标为综述或摘要明确写明系统/范围/叙述性综述时才推断为 `review`，其余回退为 `paper`。Zotero `manuscript` 是宽泛原生类型，已有 source 中经核实的 `thesis`、`preprint`、`report` 等细分类型应在 `pull`、`refresh` 和 `summarize` 中保留；Zotero `computerProgram` 等软件项目可在 source 中分类为 `software`，但 `summarize` 不把它当作学术论文生成摘要。新建或未分类条目返回的候选类型仍须依据题名页或权威记录核验。该规则不替代出版方文类或原文核验。

如需以已核验文本覆盖 Zotero 摘要，可显式提供 `--abstract`；缺少两者之一时命令会返回结构化错误，不会编造摘要内容。

若 Zotero `abstractNote` 明确只是章节目录（例如以 `This chapter contains sections titled:` 开头），或仅为 `null`、`none`、`undefined`、`n/a` 等空值标记，不把它当作内容摘要；无用户显式提供的核实摘要时，目录仅接受唯一绑定 source 的 PDF/TXT 中带明确摘要边界的内容，XML 仅使用明确的 BioC/JATS 摘要节点，不使用首页正文段落启发式代替摘要。空值标记视为缺失并尝试绑定原文；仍无实质摘要时返回结构化错误，不向模型发送空值标记、目录或正文片段生成摘要。

一句话总结应突出摘要中的核心结论或发现；实证研究优先总结主要结果及其含义，而不是只复述主题、目的或设计。理论或方法论文概括核心主张或贡献；摘要未给出的结果不得推断。总结控制在 30–80 字且不得超过 80 字，生成时以不超过 60 字为压缩目标，不得堆叠背景、方法、工具、全部变量和一般倡议；超长时基于同一摘要重新组织并重新校验，最多进行三次内容压缩重试，不得直接截断，仍不合规则返回结构化错误。必须保留原文判断强度、范围、限定条件和不确定性，不得夸大“关注不足”等表述；普通中文术语不得缩成非通用简称。语言校验只拒绝普通英文行文；必要专名、缩写、方法标识符及软件包标识符可以保留，尤其是标识符紧邻“算法”“模型”“包”“库”“软件包”“程序包”等中文类别词时，不应触发英文行文重试；常用 R 接口包名 `rstan` 即使直接接中文动词（如“rstan链接”）也视为专名；嵌入中文句子的 `go/no-go`、`go` 和 `no-go` 实验条件标记也按方法标识符处理。中文句子中作为术语标签使用的必要英文词组（如 `new liberalism`、`neoliberalism`）可保留，不应单独触发语言修正；完整英文解释句仍须翻译。

对于重复刊载题名的 APA 全文导出，无标签摘要提取会从末次题名定位摘要区，跳过带序号的作者/单位行，并在 `Public Significance Statement`、`Impact Statement` 或 `Plain Language Summary` 之前截断。

对首页明确标注 `Abstract`、但摘要后立即进入无标题引文或双栏正文的 PDF，解析器可依据首页版面文本中的双栏转换点截取摘要；候选须通过摘要长度、句数和内容线索校验，不满足时仍按无可用摘要处理。

同一行的英文摘要标签通常使用明确冒号（如 `Abstract: ...`）；兼容标题大小写的 `Abstract` 与摘要首句同一行且省略冒号的期刊版式，但仅接受紧随大写句首且通过摘要长度、句数和结束边界校验的候选。普通句中的 `abstract` 或小写行首不视为摘要标签。PDF 多页提取不得拼接不同页面的正文标题来伪造结构化摘要；摘要边界不明确时返回结构化失败，不将候选交给模型。

### manager 与 Zotero 同步

source YAML 可显式声明 `zotero_abstract`，与 Zotero `abstractNote` 双向对齐；只写入从原文核验过的完整摘要，`push` 先预览并在 `--yes` 后执行回读验证。

需要同步 Zotero 日期时，可在 source YAML 显式声明 `zotero_date`；它与 Zotero `date` 字段双向对齐，原样传递日期字符串，不推断年份。更改前须依据题名页或正式出版记录核验，并先预览 push。

`manager` 负责 wiki 结构检查、source 管理、Zotero item 属性对齐与 WebDAV 附件传递。各命令的输入、输出字段和检查边界见 [`references/manage-tool-reference.md`](references/manage-tool-reference.md)：

```powershell
python skills/scripts/main.py manage stats
python skills/scripts/main.py manage validate
python skills/scripts/main.py manage lint
python skills/scripts/main.py manage list
python skills/scripts/main.py manage get --source-id source.example
python skills/scripts/main.py manage filter --has-zotero-key true
python skills/scripts/main.py manage add --item-key TSGZHJMK --dry-run
python skills/scripts/main.py manage pull --source-file sources/example.md
python skills/scripts/main.py manage pull --source-file sources/example.md --yes
python skills/scripts/main.py manage push --item-key TSGZHJMK
python skills/scripts/main.py manage push --item-key TSGZHJMK --yes
python skills/scripts/main.py manage upload --file-path <pdf-path>
python skills/scripts/main.py manage upload --file-path <pdf-path> --remote-path raw/<filename>.pdf
python skills/scripts/main.py manage upload --file-path <pdf-path> --attachment-key ABCD1234 --yes
python skills/scripts/main.py manage download --remote-url <webdav-url> --target-path raw/<filename>.pdf
python skills/scripts/main.py manage download --remote-url <publisher-download-url> --referer <same-origin-article-url> --target-path raw/<filename>.pdf
python skills/scripts/main.py manage download --attachment-key ABCD1234 --target-path raw/<filename>.pdf
python skills/scripts/main.py manage audit --scope all
python skills/scripts/main.py manage remove --keep-item-key ABCD2345 --remove-item-key EFGH6789 --dry-run
python skills/scripts/main.py manage merge --keep-item-key ABCD2345 --remove-item-key EFGH6789 --dry-run
python skills/scripts/main.py manage reparent --attachment-key ABCD1234 --from-parent-item-key EFGH5678 --parent-item-key IJKL9012 --dry-run
python skills/scripts/main.py manage detach --attachment-key ABCD1234 --from-parent-item-key EFGH5678 --dry-run
python skills/scripts/main.py manage backfill --scope all --dry-run
python skills/scripts/main.py manage bind --source-file sources/example.md --item-key ABCD1234 --dry-run
python skills/scripts/main.py manage refresh --source-file sources/example.md --dry-run
python skills/scripts/main.py manage publish --source-file sources/example.md --ris metadata.ris --dry-run
python skills/scripts/main.py manage tag --dry-run
```

`manage pull` 从 Zotero 顶层 item 拉取属性到唯一绑定的 source YAML；`manage push` 从该 source YAML 更新 Zotero item 的对应字段。两者默认只预览，`--yes` 才写入；不传输笔记正文、Zotero 子笔记或附件。映射包含可选的 `zotero_pmid` ↔ Zotero `PMID`，其值须为纯数字；需要明确对齐作者、编者、译者等角色时，可在 source 中显式声明 `zotero_creators`，按 Zotero creator 对象格式保留 `creatorType`、姓名字段、角色与顺序。source YAML 的单字段姓名使用 `firstName: ""` 与完整 `lastName`；pull/push 会分别与 Web API 的 `name` 形式转换，并按姓名语义比较，避免等价值反复产生差异。旧 YAML 中的 `name` 和 `fieldMode` 可读入兼容。需要对齐原生类型或会议论文元数据时，可在 source 中显式声明 `zotero_item_type`、`zotero_proceedings_title`、`zotero_conference_name` 和 `zotero_event_place`；`zotero_type` 仍仅表示 source 内容分类。新增的可选字段只对已声明它们的 source 执行 pull。push 对原生类型变更先校验目标类型字段兼容性，对 creators 按当前 Zotero item 类型校验角色；随后使用带版本条件的局部更新，只发送变更字段并回读。空字段默认跳过，确需清除 Zotero 映射属性时，必须显式指定 `manage push --clear-field <source YAML 字段>`，且 source 对应字段为空，先检查预览再加 `--yes`。Zotero 多值 ISSN 默认冲突阻断；只有核实 source 保存完整权威 ISSN 列表后，才可用 `--replace-issn` 显式替换整组值，并先预览再与 `--yes` 一起执行。

`audit` 只读核对 Zotero 条目与 `sources/` 的双向绑定；`syntheses/` 是本地 source 的整合，其 wikilink 由 `lint` 检查。Zotero 不可访问时返回 `blocked`，不得视为一致。所有 `manage` 命令均返回标准 JSON 信封；`success` 只表示命令执行状态，`consistent` 表示一致性。`lint` 与 `validate` 的问题记录在 `consistent`，仅 `--strict` 会因一致性问题返回非零退出码。`backfill`、`bind`、`refresh`、`publish` 和 `tag` 默认不写入，必须先 `--dry-run` 预览，再用 `--yes` 确认。

`manage remove` 是显式、单条的 Zotero 去重删除操作，不属于 `audit`。只有两条记录除 key、version 和系统创建/修改时间外的全部字段相同、强标识符一致、待移除条目无子项且未绑定 source 时，才能通过 `--yes` 按版本条件删除；随后核对活动列表与 Zotero 删除记录。它不自动合并字段、不迁移附件/子笔记、不修改 wiki 页面，也不提供按 DOI 批量删除。

`manage merge` 用于处理强标识符确认相同、但元数据不完全相同的两条顶层记录。先 dry-run 查看字段合并预览；未显式选择保留方的非空冲突字段会阻止写入。待移除项有附件/子项或绑定 source 时失败关闭。确认后以 `--yes` 先合并字段并回读，再按版本条件删除重复项并回读验证；不迁移子项、不修改 source、不批量按 DOI 合并。

`manage reparent` 只更改单个 Zotero 附件的父书目项。必须精确提供当前父项和目标父项 key；默认预览，使用 `--yes` 后只按附件版本条件更新 `parentItem` 并回读。它不覆盖、传输或删除附件文件。

`manage detach` 用于把错挂在书目项下的存储型文件附件解除父子关系，使其成为 Zotero 顶层附件。必须精确提供附件 key 和预期当前父项 key；仅接受 Zotero 支持作为顶层项的文件附件类型。默认预览，使用 `--yes` 后按附件版本条件将 `parentItem` 设为 `false` 并回读验证；不传输、覆盖或删除附件文件。只有确认附件身份和当前父项后才执行。

### Obsidian 笔记操作

`obsidian-cli` 负责 wiki Markdown 笔记的读取、创建、编辑、属性与关系维护。

- `obsidian help`：查看当前版本的完整帮助
- `obsidian read file="笔记名"`：读取笔记
- `obsidian create name="笔记名" content="内容"`：创建笔记
- `obsidian append file="笔记名" content="追加内容"`：追加内容
- `obsidian backlinks file="笔记名"`：查看反向链接
- `obsidian tasks daily todo`：查看待办任务
- `obsidian tags sort=count counts`：按数量查看标签
- `obsidian property:set name="status" value="done" file="笔记名"`：设置属性
- `obsidian daily:read`：读取日记
- `obsidian daily:append content="内容"`：追加日记

### gbrain 检索与 RAG

gbrain 负责知识库 embedding、精确/关键词检索与 RAG 查询。先检查当前环境提供的 MCP 工具或 CLI 命令，使用可用入口执行对应操作；以下命令名为 CLI 示例，MCP 工具名称以当前服务实际提供的接口为准。

- `gbrain embed`：生成或刷新指定页面、全部页面或过期页面的 embedding。
- `gbrain search`：精确/关键词检索，适合已知术语、标题或文件线索。
- `gbrain query`：混合 RAG 查询，结合向量、关键词与查询扩展；可使用 `limit`、`detail`、`adaptive_return` 等参数控制返回范围。
- `gbrain extract`：提取链接、时间线或全部结构信息，保持与 Markdown 知识库的关系同步。

RAG 命中只提供知识库线索；涉及学术结论时必须回到 source 页面、原始文献或 Zotero 条目核验。

### Office 文档操作

Office CLI 可通过 MCP 或 CLI 入口处理 Word、Excel、PowerPoint 文件。根据当前环境提供的工具或命令，读取文档结构、修改内容并验证结果；不要将 Office 文档操作当作 Zotero 元数据或 Quarto 引用排版的替代入口。
