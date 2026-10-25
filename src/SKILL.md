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

- 运行 `manage summarize --item-key <key>`；可用 `--abstract` 提供已核验摘要。命令只读，不创建或覆盖 source 页面。
- 返回 JSON 信封及 `yaml`、`bibliography`、`abstract`、`one_sentence_summary`、`key_points`；分别用于 source 的 YAML、题录、一句话总结和关键内容。
- 摘要证据优先取已核验的输入或 Zotero `abstractNote`；缺失、疑似截断或乱码时，从唯一绑定 source 的 `raw_path` 提取 PDF、TXT 或 BioC/JATS XML，并记录证据路径。必要时才尝试 PDF OCR。
- 只接受边界清楚、内容充分的摘要；不把引言、页眉、版权文字或正文片段当作摘要。无法核验时返回结构化错误，不调用模型猜补。
- 一句话总结用中文概括核心发现或主张，控制在 30–80 字；关键内容列 3–7 条。不得超出摘要证据或夸大判断。超长时先常规压缩、再最终压缩，仍不合格则报错，不直接截断。
- 保留已核验且与 Zotero 原生类型兼容的 `zotero_type`；新建候选类型只作线索。不支持的条目类型返回 `unsupported-zotero-item-type`。
- PDF/TXT/XML 提取细则和异常案例见 `references/distribution.md` 与命令手册；本节只列使用边界。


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
