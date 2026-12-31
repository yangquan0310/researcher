# Researcher 构建、发布与验收

从 GitHub 安装、更新和卸载请看[用户安装指南](installation.md)。以下步骤用于维护者构建、核验和离线试装。

## 发布物

同一源码生成两个版本一致的包。插件采用语义版本 `0.3.0-beta.9`，对应的 Python 预发布版本为 `0.3.0b9`。此次 beta 将相同版本配套使用。`schema_version` 只描述命令结果。

| 文件 | 内容 |
|---|---|
| `researcher_workbench-0.3.0b9-py3-none-any.whl` | CLI、共享代码、MCP 入口、默认配置、wiki 指南模板、版本和 MIT 许可证 |
| `researcher-0.3.0-beta.9.zip` | 可直接解压至插件目录，根层包含 `plugin.json`、`mcp.json`、`.codex-plugin/`、`.mcp.json`、`skills/`、`assets/` 和 `LICENSE` |
| `SHA256SUMS` | 两个文件的 SHA-256，校对时须同时核实下载来源 |

以仓库根目录的 [MIT 许可证](../LICENSE) 为准。GitHub 直接安装和插件 ZIP 均使用 `plugins/researcher/LICENSE`。wheel 在 `.dist-info/licenses/LICENSE` 中收录同一全文，元数据声明 `License-Expression: MIT`。构建和核验均检查许可文件。

## 从本地发布物安装

使用 Python 3.11 或更新版本。以下示例从仓库根目录使用本地发布物。先将两个文件的散列与本次发布的可信清单逐一核对，再安装。跨平台自行构建时，wheel 可能因 ZIP 创建系统标记不同而产生不同的散列。校验下载包时，任何散列差异都应先停止安装并确认来源。

```powershell
$release = "./dist/0.3.0-beta.9"
Get-Content "$release/SHA256SUMS"
Get-FileHash "$release/*.whl","$release/*.zip" -Algorithm SHA256
uv tool install "$release/researcher_workbench-0.3.0b9-py3-none-any.whl[mcp]"
Get-Command researcher,researcher-mcp
researcher --version
researcher config status
```

只用 CLI 可省略 `[mcp]`。已有独立虚拟环境也可用 `python -m pip install` 安装同一文件。运行阶段依赖该 Python 环境及所装依赖，CLI 和 MCP 无需调用 uv。可选的 PDF OCR 还需本机可用的 Tesseract。基础功能验证先用 `researcher manage init` 核对目录，再按 [README](../README.md) 中的示例初始化、写入及查询本地笔记。首次设置及旧配置迁移按[配置说明](configuration.md)先预览。只在确认后写入。更新包时保留 `~/.researcher/` 和原有 wiki。

## 本地市场和离线验收

确保启动宿主的环境能找到 `researcher-mcp`。首次安装先运行 `researcher config init` 核对用户目录，确认后运行 `researcher config init --yes` 创建受限的配置目录。再在与发布物对应的干净 Git 工作树中运行以下命令，对照已提交的代码、插件和依赖锁核对发布物，将 ZIP 解到新的本机目录，并在其中生成本地市场。市场路径必须保留，日常加载不依赖开发目录。

```powershell
$market = "$HOME/.researcher/releases/0.3.0-beta.9/marketplace"
python tools/stage_plugin.py --release $release --target $market
codex plugin marketplace add $market
codex plugin add researcher@researcher-local --json
codex plugin list --marketplace researcher-local --json
```

在新会话确认 Researcher 技能与 11 个工具。先用 `wiki_stats` 核查只读调用。安装列表、协议握手和会话加载要分别检查。若找不到服务，先在启动宿主的同一环境核查 `PATH` 与 MCP 依赖。未启用 MCP 时可以直接用 CLI，已发出的外部请求不可通过第二入口自动重发。

插件根目录的 `plugin.json`、`mcp.json` 供支持通用清单的宿主读取。`.codex-plugin/plugin.json` 和 `.mcp.json` 兼容本地 Codex。它们引用同一份 Skill、图标和本机命令。仓库根目录的 `.agents/plugins/marketplace.json` 将 GitHub 市场 `researcher-plugins` 指向 `./plugins/researcher`。离线验收市场 `researcher-local` 只加载核验过的 ZIP。没有插件机制的宿主可单独加载 `skills/researcher/` 并按需调用 CLI。单独分发该 Skill 时也须附上插件根目录的 `LICENSE`。不要同时启用同名的旧技能和新插件。

## 本地验收市场的更新与回退

保留已核验的前一版 wheel、插件 ZIP 和市场目录。升级与回退时保留 `~/.researcher/` 中的用户设置和原 wiki。先在隔离的宿主配置中验证新版。将脚本和操作指南中的调用改为 `researcher`。

1. 重新设置上文的 `$release` 和 `$market`，指向本次版本。用 `stage_plugin.py` 将新插件展开到全新目录。旧市场已注册时，先运行 `codex plugin marketplace list --json`，核对 `researcher-local` 的来源及已安装插件。
2. 若此前使用 uv 安装，运行上文的 `uv tool install` 命令并加 `--reinstall`。使用 pip 时，在原虚拟环境中用 `python -m pip install --upgrade` 安装新 wheel，按需保留 `[mcp]`。检查 `researcher --version`。
3. 确认该市场仅供本插件使用后，运行 `codex plugin marketplace remove researcher-local` 解除原注册。随后依次执行上文从 `codex plugin marketplace add $market` 开始的三条命令。确认插件启用、版本一致，并在新会话验证工具。
4. 若升级失败，使用保留的前一版 wheel 重新安装，解除失败的市场注册，指向前一版市场目录并安装插件。再次核对版本和只读调用。

## 开发与构建

在独立工作树使用锁定依赖。工具使用临时目录打包已提交的文件，输出到 `dist/<版本>/`。不从现有安装目录、旧归档或开发虚拟环境复制文件。示例使用与运行环境分离的开发虚拟环境。

```powershell
uv sync --locked --extra mcp --group dev --no-install-project
uv run --no-sync python -m pytest -q -p no:cacheprovider test
uv run --no-sync python tools/check_public.py
uv run --no-sync python tools/build_release.py
uv run --no-sync python tools/verify_release.py --codex
```

构建前先提交源代码，再将其提交号记录到 `src/VERSION.json` 的 `source_commit` 并提交版本变更。发布检查要求引用可解析且发布输入未偏移，当前工作树干净。重复构建只能复用字节相同的归档。首次发布前按[安全规范](../SECURITY.md)另查待推送历史、提交身份、授权和私有配置。持续集成不发布包。

## Codex 安装验收

插件清单中的 `onboardingSkill` 指向 `skills/researcher-setup/SKILL.md`。首次设置仅在用户选择时启动，检查入口和宿主状态。发布包需包含该技能与 `skills/researcher/` 的常规研究技能。

`--codex` 需要支持插件管理和 app-server 的 Codex CLI。省略该选项可单独验证基础 CLI 与 MCP。安装检查不会启动模型对话。持续集成在 Python 3.11 上加测 Windows 和 Linux 的 Codex 加载。

在独立的用户目录和空白 `CODEX_HOME` 中安装配套 Python 包及 MCP 依赖，执行首页的市场和插件安装命令。先检查 Codex 返回的来源、版本和启用状态，再开启新会话确认 Researcher Skill、11 个工具及 `wiki_stats` 的真实返回。在此阶段限制测试宿主的 Git 传输为本地文件，避免后台刷新外部市场。持续集成只用已提交的公开市场清单、已核验的插件 ZIP 和 wheel 创建临时安装源，在测试目录中安装、调用和卸载。发布后另从 GitHub 复验市场来源、版本与启用状态，检查升级、卸载和重装，确认笔记不受影响。

## 回归依据

### 基础安装和本地笔记

同一 wheel 分别在干净环境中安装基础 CLI 和带 `[mcp]` 的版本。两种安装都用正常摘要和词内插入数字的损坏摘要检查本地阅读模块，逐字节比对初始化生成的 `AGENTS.md` 与包内 `researcher/wiki/wiki-guide.md`。在无宿主、无扩展配置、无 uv 可执行文件的环境中，检查初始化预览、授权后补缺、重复执行不覆盖、笔记写入与关键词查询、结构校验和查询脱敏。基础安装须确认没有 MCP 依赖，带 `[mcp]` 的安装另检查 11 个只读工具、越权参数拒绝及 `wiki_stats` 与 CLI 的统计一致性。插件需要的指南、图标和连接声明按文件清单逐项核对。旧版审计背景见[审计修复记录](researcher-audit-remediation-2026-09-17.md)。

### Zotero 与来源页互通

DOI 规范化须保留 DOI 后缀内部的合法字符，包括旧式 DOI 中的尖括号；不得在 `pull`、`audit` 或身份匹配时截断 DOI。仅剥离明确属于 URL 参数或引文包围标点的字符。

发布包保留 `manage audit`、`backfill`、`publish`、`bind`、`refresh`、`tag`、`remove`、`merge`、`reparent` 与 `detach`，用于 Zotero 顶层书目与 wiki `sources/` 的绑定审计及受控修复。`remove` 只删除字段完全相同且无依赖的重复条目；`merge` 用于两个具有相同强标识符的顶层条目，先预览合并字段，冲突字段必须逐项指定取值，写入时以版本号保护更新保留项并删除重复项，且不迁移子条目、不修改 source。`reparent` 仅调整一个既有 Zotero 附件的父书目项；必须同时给出现有父项和目标父项 key，先核对二者身份并预览，再以附件版本条件更新并回读确认，不传输或覆盖附件文件。`detach` 将已核实的错挂文件附件设为顶层项，必须核对预期现有父项，先预览，再以附件版本条件将 `parentItem` 设为 `false` 并回读确认；不传输、覆盖或删除附件文件。`syntheses/` 的本地来源链接由 `lint` 检查。`manage pull/push` 仅对齐已唯一绑定的顶层 Zotero item 与 source 的 YAML 属性，不再作为 Zotero 子笔记正文同步入口。

日期是可选的显式映射：source YAML 只有声明 `zotero_date` 时，`pull/push` 才与 Zotero `date` 对齐；值按原字符串传递，不推断年份。修正前必须核验题名页或正式出版记录。未映射的 Zotero 原生条目类型不会回退为 `paper`；`add` 与 `summarize` 对不支持类型返回明确错误，`pull/refresh` 不据此写入 `zotero_type`。

### 摘要证据与题录字段

摘要的因果边界校验只在证据明确描述本文采用观察性设计时触发。综述或理论摘要仅提到既有文献以横断面研究为主，不足以将当前文章识别为横断面研究；仍应保留作者提出的理论关联及其不确定性。

摘要同样为显式映射：source YAML 只有声明 `zotero_abstract` 时，`pull/push` 才与 Zotero `abstractNote` 对齐，且仅同步已核验的完整摘要。`manage summarize` 将纯 URL、Markdown/HTML 单链接等无正文的 `abstractNote` 判为非实质性摘要，优先回退到唯一绑定 PDF/TXT/XML；也将末尾省略号、网页“展开全部/阅读全文”等预览残留、未闭合括号、连字符后的单字母尾片，以及“共同”“以及”“包括”“当”等明显未完的中文词组标记为疑似截断。该检测为启发式，未命中不代表摘要已证实完整。BioC/JATS XML 仅接受明确摘要节点、限制文件大小，仅剥离简单外部 DOCTYPE 引用，并拒绝实体声明与无法安全处理的 DTD；结果记录证据路径。无完整摘要时返回结构化错误，不基于疑似截断文本生成结果。

PDF 首页无标签摘要的内容校验还接受明确报告实验数量和结果的句式，例如 `The results of 6 experiments indicate ...`；这类候选仍须位于题名之后、正文标题/关键词之前，并满足长度、句数及后续正文边界，不把一般引言段落当作摘要。PDF 首页摘要边界识别须兼容标准编号章节标题，例如将 `1. Introduction` 识别为摘要后的正文起点；也须识别被 PDF 字距拆开的 `Abstract` 标签，并在摘要后的版权/开放许可页脚处停止，不能把作者单位、出版历史、许可声明或目录并入摘要。常见期刊版式可能将标题大小写的 `Abstract` 与摘要首句放在同一行且省略冒号；仅在标签为大写开头的 `Abstract`、其后紧接大写句首，且候选通过现有摘要长度、句数和结束边界校验时，才接受该格式。带冒号的 `Abstract: ...` 仍受支持；普通句子中或行首的小写词 `abstract` 不得单独充当标签，边界有歧义时应失败关闭。扫描多个 PDF 页面时，不得把分散在不同页面的正文标题拼接成结构化摘要。全文 TXT 若明确标注 `Abstract`，但无关键词、版权或章节标题边界，可在首个空行处截断；首段仍须通过长度与句数校验。PMC BioC XML 依据 `infon` 中的 abstract 类型/节名提取，JATS XML 依据 `<abstract>` 节点提取；简单外部 DOCTYPE 引用会在解析前剥离，实体声明和内部 DTD 均拒绝解析。只有确认摘要边界和长度校验通过后，才把文本摘要交给模型。

同一 PDF 多页存在多个通过边界检查的摘要候选时，优先选择页码最靠前的候选，避免后页译文或重复摘要仅因更长、文本层质量分更高而取代首页摘要。同一页存在多个提取版本时，再比较 `pypdf` 与 `pdfplumber` 的文本质量；评分不得因词内插入空格而把单词切成多个 token 后虚增，并须同时计入拉丁词与汉字。候选长度相近时，将孤立拉丁单字母数量作为文本层间距损坏信号；若一侧明显更多，优先选择单字母噪声较少的候选。若候选均明显损坏或摘要边界不可信，不得把候选作为干净摘要交给模型。

结构化摘要的已知分节标签也可在同一段中以内联形式出现，例如 `Introduction: ... Method: ... Results: ... Conclusions: ...`；内联标签仅在文本起始或完整句点后的标签位置识别，并要求上下文/方法与结果分节同时存在、候选通过长度校验，避免把正文中的普通词误判为摘要边界。

PDF 版面若先出现页眉中的题名、随后才出现正文题名，应以首页最后一个题名匹配作为无标签摘要搜索起点，避免把前一条目的参考文献或相邻栏内容识别为摘要。APA 全文导出的无标签摘要解析还须处理首页重复题名、带序号作者/单位行及摘要后的 `Public Significance Statement`、`Impact Statement` 和 `Plain Language Summary`。应从摘要后声明之前截断，并优先以首页末次题名确定摘要区域，避免前置信息或意义声明并入候选。无标签经验摘要须有结果/发现线索；综述或理论导论可由作者明确的综述、论述或框架组织动作满足内容线索，仍须通过长度、句数和正文边界验证。

PDF 页面将 `Article info` 与 `Abstract` 标签并排排版、且把 `Abstract` 拆成字母间距较大的单字母时，按字词坐标识别标签并从其所在列提取；只有摘要边界校验通过后才作为摘要候选，避免受损的文本层候选触发无标签回退并误取正文。

中文期刊 PDF 也可能在题名和作者行后直接排出无“摘要”标签的中文摘要，并以“关键词/关键字”行结束。解析器应跳过短中文作者名，优先在关键词标记前截取首段；对句号较少但至少有两个分号分句、长度足够且具备研究范围与结论信号的中文摘要，可按复合句接受，同时要求后续存在正文边界。仅清理摘要候选中的异常控制字符。

学位论文的 `zotero_university` 与 `zotero_thesis_type` 也是显式映射，分别对应 Zotero `university`、`thesisType`；summarize JSON 将学校和学位类型分别置于 `bibliography.venue` 与 `bibliography.thesis_type`。

`manage summarize` 的一句话总结以约 60 字为压缩目标，硬上限为 80 字。超长内容先常规重组三次，必要时再最终压缩三次；不得用字符截断替代摘要压缩，仍不合规时返回结构化错误。

`manage summarize` 的中文校验只拒绝普通英文行文；必要专名、缩写、方法标识符和软件包标识符可以保留。Unicode 拉丁字母参与英文词边界判断，不能把 `Eskişehir` 等含变音符号的专名切成 `ehir` 一类英文后缀；完整英文行文仍由语言校验拦截。已知统计方法术语 `bootstrapping` 与中文句中的 `logistic regression`/`logistic 回归` 会规范为“自助法”与“逻辑回归”，完整英文行文仍由语言校验拦截。标识符紧邻“算法”“模型”“包”“库”“软件包”“程序包”等中文类别词时视为名称，不触发语言修正重试；常用 R 接口包名 `rstan` 即使直接接中文动词（如“rstan链接”）也视为专名；嵌入中文句子的 `go/no-go`、`go` 和 `no-go` 实验条件标记，以及紧邻“范式/任务”的 `oddball` 方法标签，也按方法标识符处理。仅当候选句包含中文时，完整术语 `pre-potent inhibition` 及其局部中译混写 `前potent抑制` 可作为术语标签保留；单独的英文句子仍触发语言校验，其他 `potent` 用法及该术语周围的普通英文行文不会被豁免。中文句子中作为术语标签使用的必要英文词组（如 `new liberalism`、`neoliberalism`）可保留，不应单独触发英文修正；完整英文句子或解释性短语仍须翻译。语言修正依次包括两次常规修正、一次最终语言修正、一次证据约束字段修正；仍不合格时使用仅包含现有 JSON 的短上下文进行一次翻译兜底，最终候选仍不合格则返回结构化错误，不输出空摘要或未通过校验的结果。

中文句子中用于标注 5-HTTLPR 长等位基因纯合型的 `lala` 可作为基因型标签保留；仅豁免该标签本身，不豁免同句中的普通英文行文。没有中文基因型语境时，`lala` 仍按普通英文词接受校验。

### 命令结果和传输

- 顶层 `search` 与所有 `manage` 命令返回统一 JSON；`success` 表示执行状态，`consistent` 表示结构或绑定一致性，只有 `--strict` 会因一致性问题返回非零。
- Zotero 全库读取、条目、笔记、全文索引和写入统一使用 Web API；不可访问时返回 `blocked`。
- 沿用[命令手册](cli.md)中各命令的写入选项。属性同步默认预览，写入时加 `--yes`。`manage add` 和普通上传可用 `--dry-run` 预览。`manage download` 和 `audit --report` 指定路径后会写入本地文件。MCP 不提供执行写入的工具。
- Zotero 单条创建响应的 item key 位于 `success` 映射；`manage publish` 同时兼容该格式与批量响应格式，并在失败时保留逐项原因。响应不明确时先按强标识符只读核查，不盲目重试创建。
- `manage publish` 按 Zotero 原生条目类型映射页数：图书总页数写入 `numPages`，期刊/章节页码范围写入 `pages`，避免发送目标类型不支持的字段。
- 坚果云附件通过 HTTPS WebDAV 传递；已有 Zotero 存储型附件按 `.zip/.prop` 包处理。
- 传输和展开限制见[服务保护说明](service-safety.md)。普通 URL 下载对瞬时连接中断和不完整响应最多重试 2 次；目标文件只在内容校验成功后写入。
- 普通 URL 下载可显式提供同源 HTTPS `Referer`；跨源重定向时会剥离该请求头，且不向外部 URL 发送 WebDAV 凭据。

### 摘要文本损坏防护

`manage summarize` 不得将 PDF 文本层中数字插入词内的疑似损坏摘要（例如 `self2identity`、`char2acteristics`）发送给模型。若唯一绑定的来源文件摘要疑似损坏，应优先使用干净的 Zotero 摘要；没有干净回退时返回结构化错误。

PDF 的 `pypdf` 与 `pdfplumber` 摘要候选比较时，若一方含 `/H` 字体映射数字残留、另一方未命中损坏规则，优先使用未损坏候选；两者均可疑时不得将其交给模型，并尝试可用的 OCR。语言校验不把 URL/域名后缀当作英文行文；`alpha`、`beta`、`theta`、`delta` 可在包含中文 EEG 术语的要点中作为标签保留，即使与术语被标点分隔。要点中的其他英文行文仍须通过中文校验。
