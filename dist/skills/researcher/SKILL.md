---
name: researcher
description: 科研检索、阅读、写作 SOP 与审计技能。用于文献搜索、Zotero 条目与来源页属性对齐、wiki 来源页维护、综述/实证/元分析写作流程指导、APA 7 与 Quarto 排版，以及知识库校验与归档。
metadata:
  dependencies:
    environment:
      - name: JINA_API_KEY
        required: false
        used_by: Jina MCP 的网页阅读、搜索与内容提取
        value_from: Jina MCP 宿主进程环境变量
      - name: EXA_API_KEY
        required: false
        used_by: Exa MCP 的语义网页检索与研究型发现
        value_from: Exa MCP 宿主进程环境变量
      - name: TAVILY_API_KEY
        required: false
        used_by: Tavily MCP 的联网检索与结果补充
        value_from: Tavily MCP 宿主进程环境变量
      - name: WFDATA_APP_KEY
        required: false
        used_by: "scripts/main.py search --source wanfang"
        value_from: 私有 .env 或 researcher 宿主进程环境变量
      - name: SEMANTIC_SCHOLAR_API_KEY
        required: false
        used_by: "scripts/main.py search --source semantic_scholar"
        value_from: 私有 .env 或 researcher 宿主进程环境变量
      - name: ZOTERO_USER_ID
        required: false
        used_by: "scripts/main.py manage push --yes"
        value_from: 私有 .env 或 researcher 宿主进程环境变量
      - name: ZOTERO_API_KEY
        required: false
        used_by: Zotero Web API 的条目、笔记、全文索引与标签同步
        value_from: 私有 .env 或 researcher 宿主进程环境变量
      - name: SUMMARIZE_API_KEY
        required: false
        used_by: "scripts/main.py manage summarize"
        value_from: 私有 .env 或 researcher 宿主进程环境变量
      - name: RESEARCHER_WEBDAV_URL
        required: false
        used_by: Zotero WebDAV 文件夹地址
        value_from: 私有 .env 或 researcher 宿主进程环境变量
      - name: RESEARCHER_WEBDAV_USER
        required: false
        used_by: WebDAV 文件传输用户名
        value_from: 私有 .env 或 researcher 宿主进程环境变量
      - name: RESEARCHER_WEBDAV_PASSWORD
        required: false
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
      - name: 万方数据 API
        url: https://api.wfdata.com
        used_by: 关键词检索、全文语义检索和文献详情
      - name: arXiv API
        url: https://export.arxiv.org/api/query
        used_by: 预印本检索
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

- 使用 Jina、Exa、Tavily、万方、arXiv 与 Semantic Scholar 发现、筛选和核验候选文献。
- Zotero Web API 负责条目、子笔记、全文索引、标签和元数据同步。
- 从 Zotero 创建一对一 `sources/` 页面，并对齐已绑定的 Zotero item 与来源页属性；多来源 `syntheses/` 由本地 source 链接组成。
- 维护 wiki 的 `sources/`、`syntheses/`、`concepts/`、`entities/`、`reports/` 与 `raw/` 结构，检查本地链接、YAML 及 Zotero 与 source 的绑定。
- 通过 HTTPS WebDAV 传递普通附件，并保存 Zotero 存储型附件的 `.zip/.prop` 包；下载必须指定并落入 `raw/`。
- 下载目标或内容类型为 PDF 时，Researcher 会校验 `%PDF-` 文件头及 PDF 页面结构；遇到 HTML 防护页、损坏 PDF 或其他非 PDF 响应会失败关闭，不写入或覆盖目标文件。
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
- Semantic Scholar 用于论文与引用元数据检索，arXiv 用于预印本检索。
- 万方使用 `WFDATA_APP_KEY`。含汉字的关键词默认优先查询万方，明确限定来源时使用 `--source wanfang`。关键词查询可按 `--start` 翻页，每次最多取 50 条。
- 万方语义检索使用全文库，默认 `OpenPeriodicalFulltext`，命中句存入 `matchedSentence`。需要详情时，另用结果的 `externalIds.WanfangCollection` 和 `paperId` 查询。

在技能根目录运行以下命令。

```powershell
python scripts/main.py search --keyword "工作记忆" --source wanfang --collections OpenPeriodical,OpenThesis --year-min 2020 --limit 10
python scripts/main.py search --keyword "工作记忆与学习成绩有什么关系" --source wanfang --vector --limit 5
python scripts/main.py search --source wanfang --collection OpenPeriodical --doc-id dbch202004054
python scripts/main.py search --keyword "working memory" --source semantic_scholar --limit 10
python scripts/main.py search --keyword "quantum optics" --source arxiv
python scripts/main.py manage summarize --item-key RM4V9XK8
```

外部检索结果是候选来源，写入结论前仍需核对原始文献、DOI 与 Zotero 元数据。

顶层 `search` 与 `manage` 命令均输出标准 JSON 信封，公共字段包括 `schema_version`、`success`、`action`、`dry_run`、`snapshot_at`、`scope`、`consistent`、`stats`、`items`、`conflicts`、`errors` 和 `report_path`。参数错误也返回 JSON 信封；`--help` 保留人类可读用法文本。检索结果还保留 `papers`、`primary_engine` 等兼容字段；检索服务失败须通过 `success: false` 与 `errors` 表达，不得只记录 stderr 或把故障伪装为成功的空结果；stdout 只输出 JSON。

### 写作 SOP

`references/` 中的综述、实验、观察研究、元分析、APA 7、PRISMA 与终稿核查指南，以及 `assets/` 中的结构模板，是写作流程和人工核查依据。`researcher` CLI 不生成论文、综述或其他正文；内容撰写由使用者在核验来源后按 SOP 完成。

### 单篇摘要 JSON

- 中文“分”只有在时间语境中才按分钟校验；同一句明确讨论量表、评分或分数区间（如 HRSD 14–19 分、20–23 分）时按量表分值处理。明确时长单位“分钟”仍须照常校验。英语 “a second or two” 与中文“一两秒”等约数表达按两个候选时长值提取，避免把量词拼接成一个数值。

- 运行 `manage summarize --item-key <key>`；可用 `--abstract` 提供已核验摘要。命令只读，不创建或覆盖 source 页面。
- 返回 JSON 信封及 `yaml`、`bibliography`、`abstract`、`one_sentence_summary`、`key_points`；分别用于 source 的 YAML、题录、一句话总结和关键内容。
- `bibliography.url` 会脱敏认证凭据；签名链接会移除查询串。
- 摘要证据优先取已核验的输入或 Zotero `abstractNote`；缺失、疑似截断或乱码时，从唯一绑定 source 的 `raw_path` 提取 PDF、TXT 或 BioC/JATS XML，并记录证据路径。必要时才尝试 PDF OCR。
- 只接受边界清楚、内容充分的摘要；不把引言、页眉、版权文字或正文片段当作摘要。无法核验时返回结构化错误，不调用模型猜补。
- 一句话总结用中文概括核心发现或主张，控制在 30–80 字；关键内容列 3–7 条。必要的软件名（如 MNE-Python、NumPy、SciPy、matplotlib、Mayavi、Nibabel）可保留；普通英文行文仍须翻译。不得超出摘要证据或夸大判断。超长时先常规压缩、再最终压缩，仍不合格则报错，不直接截断。
- 中介结果须区分独立与链式路径，不得将链式中的变量写成独立显著中介；明确不显著结果须保留。观察性、相关性、问卷调查或横断面证据默认只表述关联或预测；统计中介比例中的“间接影响”规范为“间接关联”，名词性“预防方案”不作为因果动词。以上不放宽一般因果表述校验；“X影响Y”或“X预防Y”仍须保守改写。校验仍不通过则返回结构化错误。
- 领域术语按学科语境翻译并保持对照关系；例如 EEG 摘要中的 `tonic`/`phasic` 功率变化应表达为“持续性/事件相关”，不得误译为“紧张性”。
- EEG 中文要点中的 `alpha`、`beta`、`theta`、`delta` 在该要点明确讨论脑电波段、频率、功率、振荡或节律时可保留，即使标签与中文术语被标点分隔；要点中的其他英文行文仍须翻译。网址和域名后缀（如 `.org`）不作为正文英文判定。
- 摘要出现 PDF 字符映射残留（如 `/H` 后接异常长数字串）时，不得把该文本交给模型推断或生成样本量；应尝试可用的原文 OCR 回退，仍无法得到干净摘要时返回结构化错误。
- 保持摘要中的明确时间量值；输出若把 30 分钟改成 4 小时等不受原摘要支持的时间，先修正，仍不一致则返回结构化错误。日历年月（如 `April 2022` 与“2022年4月”）和括号内的作者引文年份（如 `Gray (1976, 1982)` 与“Gray 于 1976 年、1982 年提出”）不作为持续时长；引文年份仅豁免原文明确列出的年份。数值区间后接“分别”等词也不应误判为时间单位。中文翻译修正失败后还会携带原摘要上下文作一次字段级重试。
- 保留已核验且与 Zotero 原生类型兼容的 `zotero_type`；新建候选类型只作线索。不支持的条目类型返回 `unsupported-zotero-item-type`。
- 输入输出、证据选择、文件提取和错误边界见 [`references/summarize-tool-reference.md`](references/summarize-tool-reference.md)。


### manager 与 Zotero 同步

- `manage validate` 查核心结构，`manage lint` 查 YAML 和链接，`manage audit --scope all` 查 Zotero item 与 source 的绑定；`success` 不等于 `consistent`。
- `manage pull` 从已唯一绑定的 Zotero item 对齐 source YAML，`manage push` 反向更新已核实字段；默认预览，写入须 `--yes`。两者不传输正文、Zotero 子笔记或附件。
- `manage add/backfill/bind/refresh/publish/tag` 处理来源页和 Zotero 互通；先按各命令的预览选项核查，再确认写入。
- `manage remove/merge/reparent/detach` 只对明确指定的 Zotero 条目或附件执行受控操作；核对身份、依赖和版本后再 `--yes`，不做模糊匹配或批量删除。
- `manage upload/download` 处理 WebDAV 文件与附件；下载到 wiki 的 `raw/`。完整参数、返回字段和安全限制见 [`references/manage-tool-reference.md`](references/manage-tool-reference.md)。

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
