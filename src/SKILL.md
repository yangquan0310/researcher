---
name: researcher
description: 科研检索、阅读、写作 SOP 与审计技能。用于文献搜索、Zotero 条目与来源页属性对齐、wiki 来源页维护、综述/实证/元分析写作流程指导、APA 7 与 Quarto 排版，以及知识库校验与归档。
metadata:
  dependencies:
    environment:
      - name: JINA_API_KEY
        required: true
        used_by: Jina MCP 的网页阅读、搜索与内容提取
        value_from: 环境变量或 MCP 服务配置
      - name: EXA_API_KEY
        required: true
        used_by: Exa MCP 的语义网页检索与研究型发现
        value_from: 环境变量或 MCP 服务配置
      - name: TAVILY_API_KEY
        required: true
        used_by: Tavily MCP 的联网检索与结果补充
        value_from: 环境变量或 MCP 服务配置
      - name: SEMANTIC_SCHOLAR_API_KEY
        required: true
        used_by: "scripts/main.py search --source semantic_scholar"
        value_from: 环境变量或技能根目录 .env
      - name: ZOTERO_USER_ID
        required: true
        used_by: "scripts/main.py manage push --yes"
        value_from: 环境变量或技能根目录 .env
      - name: ZOTERO_API_KEY
        required: true
        used_by: Zotero Web API 的条目、笔记、全文索引与标签同步
        value_from: 环境变量或技能根目录 .env
      - name: SUMMARIZE_API_KEY
        required: false
        used_by: manage summarize 的摘要结构化处理；默认调用 DeepSeek
        value_from: 环境变量或技能根目录 .env
      - name: RESEARCHER_WEBDAV_URL
        required: false
        used_by: Zotero 远端文件夹完整 HTTPS 地址；与 user/password 同时设置
        value_from: 环境变量或技能根目录 .env
      - name: RESEARCHER_WEBDAV_USER
        required: false
        used_by: WebDAV 登录用户名；与 url/password 同时设置
        value_from: 环境变量或技能根目录 .env
      - name: RESEARCHER_WEBDAV_PASSWORD
        required: false
        used_by: WebDAV 密码或应用密码；与 url/user 同时设置
        value_from: 环境变量或技能根目录 .env
      - name: RESEARCHER_ENV
        required: false
        used_by: 指定本地配置文件；未指定时依次读取技能根目录 .env 与 ~/.codex/.env
        value_from: 环境变量
    local_paths:
      - name: wiki_root
        path: "${WIKI_ROOT}（未配置时默认 ~/.agents/wiki）"
        used_by: wiki 管理、校验、同步与写入
      - name: researcher_config
        path: config.json
        used_by: 检索、汇总与管理模块的非敏感默认参数
      - name: researcher_secrets
        path: .env
        used_by: 本机密钥、个人路径及私有覆盖值；不随技能分发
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

顶层 `search` 与 `manage` 命令均输出标准 JSON 信封，公共字段包括 `schema_version`、`success`、`action`、`dry_run`、`snapshot_at`、`scope`、`consistent`、`stats`、`items`、`conflicts`、`errors` 和 `report_path`。参数错误也返回 JSON 信封；`--help` 保留人类可读用法文本。检索结果还保留 `papers`、`primary_engine` 等兼容字段；检索器诊断信息写入 stderr，stdout 只输出 JSON。

### 写作 SOP

`references/` 中的综述、实验、观察研究、元分析、APA 7、PRISMA 与终稿核查指南，以及 `assets/` 中的结构模板，是写作流程和人工核查依据。`researcher` CLI 不生成论文、综述或其他正文；内容撰写由使用者在核验来源后按 SOP 完成。

### 单篇摘要 JSON

`manage summarize --item-key <key>` 返回结构化 JSON，包含 `yaml`、`bibliography`、`abstract`、`one_sentence_summary` 与 `key_points`。对 Zotero `thesis`，`university` 映射为 `bibliography.venue`，`thesisType` 映射为 `bibliography.thesis_type`。

Zotero `abstractNote` 末尾若有省略号，会被标记为疑似截断并优先从唯一绑定 source 的 PDF 提取；找不到完整摘要时返回结构化错误，不将截断文本交给模型。JSON 保留原始 `zotero_abstract` 与 `zotero_abstract_truncated`，供人工核验。

从 source 绑定 PDF 提取摘要时，会比较 `pypdf` 与 `pdfplumber` 的文本候选；`pdfplumber` 使用较小的水平容差以避免相邻英文单词粘连，再优先采用词界更完整的候选交由模型生成 JSON。词界质量检查仍需以原文抽查确认。

`manage summarize --item-key <key>` 先读取 Zotero 顶层条目的题录、`abstractNote` 与 PDF 附件元数据；若 Zotero 摘要缺失，则从唯一绑定 source 的 `raw_path` PDF 前 12 页或全文 TXT 中尝试提取摘要。PDF 解析支持独立或与正文同行的 `Abstract`/`摘要` 标签、摘要末尾的 `Key points`/`Keywords`/`关键词`/`关键字` 分隔线（中文关键词标记即使与摘要正文位于同一物理行也会截断摘要），也支持独立的竖线分隔关键词行；可有多级编号的 `Introduction/Method/Results/Discussion` 等结构化摘要标签，以及无标签摘要。全文 TXT 仅在能识别摘要边界时提取，不把开头段落直接当作摘要。中文摘要标签支持“摘要”“摘 要”等空白变体；同一行标签与摘要正文之间可用一个或多个空格或冒号分隔。无标签摘要既可根据版面边界识别，也可在 PDF 纯文本首页或 TXT 中按题名之后至关键词行或首个正文一级章节标题之间的文本识别；两种方式均要求候选满足摘要长度、句数和内容线索校验。定位题名时会尝试 source YAML 的 `title`、`aliases` 与来源记录标题，避免显示标题遮蔽原文题名。PDF 版面解析还支持题名跨行、夹空行以及摘要后正文首字母拆行，并清理学位论文摘要中的独立页眉与罗马数字页码；摘要末尾的出版方版权行（如 Elsevier 的 `All rights reserved`）也作为终止边界，避免将版权说明和后续正文并入摘要。PDF 文本层提取失败或未识别出摘要时，才可选用 Tesseract OCR；扫描版识别需要 `pypdfium2`、Tesseract 及对应语言训练数据（`chi_sim` 和/或 `eng`），缺少 Tesseract 时返回明确的依赖提示。再由 DeepSeek 仅根据已取得的摘要生成 JSON；总结和关键内容要求使用中文，允许保留必要的专名、缩写与标识符。翻译领域构念时应使用符合原文语境的常用译名并保持一致；例如社会评价语境中的 `assertiveness` 应译为“主张性”，不得误译为“自信”。输出检测到普通英文行文时会进行一次只修正语言、不增删事实的重试；仍不符合语言要求则返回结构化错误。`one_sentence_summary` 应突出摘要中最重要的结论或发现：实证研究优先概括主要结果及其含义，不应只重述研究主题、目的或比较设计；理论或方法论文则概括其核心主张或贡献。摘要未提供结果时，不得推断或补造。返回中的 `yaml`、`bibliography`、`one_sentence_summary` 与 `key_points` 分别对应 source 页的 YAML 头、`## 题录`、`## 一句话总结` 与 `## 关键内容`；YAML 候选按 wiki 公共字段顺序输出。若 item key 唯一绑定既有 source，候选保留该页的稳定 `id`、`createdAt`、别名、有效 `raw_path` 及其他扩展属性（弃用的 `sourceIds` 除外）；若没有唯一绑定，则生成新 source 候选，不猜选重复绑定中的某一页。同时保留原始 `abstract` 以便核验。此命令只读，不创建或覆盖 `sources/*.md`。

新建 source 的 `zotero_type` 是候选分类：唯一绑定的既有 source 若含与 Zotero 原生类型兼容的类别，则优先保留；对 `journalArticle`，只有题名或摘要明确出现元分析标记时才推断为 `meta-analysis`，题名明确标为综述或摘要明确写明系统/范围/叙述性综述时才推断为 `review`，其余回退为 `paper`。Zotero `manuscript` 是宽泛原生类型，已有 source 中经核实的 `thesis`、`preprint`、`report` 等细分类型应在 `pull`、`refresh` 和 `summarize` 中保留；新建或未分类条目返回的候选类型仍须依据题名页或出版记录核验。该规则不替代出版方文类或原文核验。

如需以已核验文本覆盖 Zotero 摘要，可显式提供 `--abstract`；缺少两者之一时命令会返回结构化错误，不会编造摘要内容。

一句话总结应突出摘要中的核心结论或发现；实证研究优先总结主要结果及其含义，而不是只复述主题、目的或设计。理论或方法论文概括核心主张或贡献；摘要未给出的结果不得推断。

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
python skills/scripts/main.py manage download --attachment-key ABCD1234 --target-path raw/<filename>.pdf
python skills/scripts/main.py manage audit --scope all
python skills/scripts/main.py manage backfill --scope all --dry-run
python skills/scripts/main.py manage bind --source-file sources/example.md --item-key ABCD1234 --dry-run
python skills/scripts/main.py manage remove --keep-item-key ABCD1234 --remove-item-key EFGH5678 --dry-run
python skills/scripts/main.py manage refresh --source-file sources/example.md --dry-run
python skills/scripts/main.py manage publish --source-file sources/example.md --ris metadata.ris --dry-run
python skills/scripts/main.py manage tag --dry-run
```

`manage pull` 从 Zotero 顶层 item 拉取属性到唯一绑定的 source YAML；`manage push` 从该 source YAML 更新 Zotero item 的对应字段。两者默认只预览，`--yes` 才写入；不传输笔记正文、Zotero 子笔记或附件。映射包含可选的 `zotero_pmid` ↔ Zotero `PMID`，其值须为纯数字；需要明确对齐作者、编者、译者等角色时，可在 source 中显式声明 `zotero_creators`，按 Zotero creator 对象格式保留 `creatorType` 与姓名字段。需要对齐原生类型或会议论文元数据时，可在 source 中显式声明 `zotero_item_type`、`zotero_proceedings_title`、`zotero_conference_name` 和 `zotero_event_place`；`zotero_type` 仍仅表示 source 内容分类。新增的可选字段只对已声明它们的 source 执行 pull。push 对原生类型变更先校验目标类型字段兼容性，对 creators 按当前 Zotero item 类型校验角色；随后使用带版本条件的局部更新，只发送变更字段并回读。空字段默认跳过，确需清除 Zotero 映射属性时，必须显式指定 `manage push --clear-field <source YAML 字段>`，且 source 对应字段为空，先检查预览再加 `--yes`。Zotero 多值 ISSN 默认冲突阻断；只有核实 source 保存完整权威 ISSN 列表后，才可用 `--replace-issn` 显式替换整组值，并先预览再与 `--yes` 一起执行。

`audit` 只读核对 Zotero 条目与 `sources/` 的双向绑定；`syntheses/` 是本地 source 的整合，其 wikilink 由 `lint` 检查。Zotero 不可访问时返回 `blocked`，不得视为一致。所有 `manage` 命令均返回标准 JSON 信封；`success` 只表示命令执行状态，`consistent` 表示一致性。`lint` 与 `validate` 的问题记录在 `consistent`，仅 `--strict` 会因一致性问题返回非零退出码。`backfill`、`bind`、`refresh`、`publish` 和 `tag` 默认不写入，必须先 `--dry-run` 预览，再用 `--yes` 确认。

`manage remove` 仅用于强身份匹配的重复 Zotero 顶层条目，待删除项必须没有子项、source 绑定或待保全标签/集合；默认仅预览，实际删除必须显式加 `--yes`。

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
