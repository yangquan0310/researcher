# AGENTS.md

你正在维护 Researcher 的独立 CLI、本地 MCP 和通用科研 Skill。请始终用中文进行回答、解释、思考和注释。

## 项目目标

本项目维护一套科研工作流技能，覆盖文献检索、Zotero 与 wiki 管理、资料归档和科研写作流程。

`src/` 维护运行代码，`plugins/researcher/` 维护可直接安装的插件。方案 C 由 Skill、独立 CLI 和本地 MCP 组成。Python 包与插件分别构建，同一套发布物供不同宿主使用。仓库根目录的 `LICENSE` 是 MIT 许可的权威文本。直接安装的插件须保留与它完全相同的 `plugins/researcher/LICENSE`，构建时检查插件 ZIP、wheel 与根文件一致。发布前须遵守 [安全与发布边界](SECURITY.md)。

## 核心原则

1. 文献检索、wiki 初始化、本地笔记写入与查询独立运行。Zotero、WebDAV、gbrain、Obsidian 等属于可选扩展，使用对应功能时才检查服务条件。优先保持证据导向，不要把未核实内容写成结论。
2. 不要虚构 DOI、作者、年份、样本量、统计结果或来源。
3. 传输层要支持多态，至少覆盖：
   - Zotero Web API 的条目、笔记和全文索引
   - HTTPS WebDAV 的普通文件与 Zotero 附件包传递
   - API 上传与下载
   - 不依赖 Zotero Desktop、本地 API 或 rclone
4. 同一内容只保留一个权威来源，避免复制出多个不一致副本。
5. 公开仓库里不要保留真实密钥、个人绝对路径或本机专属配置。
6. `manage pull/push` 只对齐唯一绑定的 Zotero 顶层 item 与 `sources/` 页 YAML 中明确映射的属性；默认预览，写入须显式确认。不得借此覆盖 wiki 正文、Zotero 子笔记或附件。
7. `manage audit` 只核对 Zotero item 与 source 的绑定；`manage lint` 只核对必要 YAML 字段及本地链接的格式、断链。综合页的学术判断仍需单独核验，不得将合规结果解释为内容正确。

## 模块与依赖规则

- CLI 与 MCP 共用 `researcher.main.execute`。入口负责解析参数和输出结果，保持命令、退出码、JSON 字段及 11 个只读工具的映射。
- 在 `src/researcher/` 下，`search/` 负责检索，`reading/` 负责文献解析，`wiki/` 负责本地笔记，`download.py` 负责公开下载和文件校验。这些基础模块不得导入 `extensions`。
- `extensions/zotero/` 负责条目、绑定、属性同步、笔记与附件。`extensions/webdav.py` 负责认证与远程文件传输。`extensions/summarize.py` 选择摘要证据，`extensions/deepseek.py` 调用模型。扩展可以调用基础模块。两层均不得反向导入 `main`、`mcp_server` 或 `mcp_tools`。
- 增删或移动模块时，同步更新调用方与[发布清单](tools/release-files.json)中的 `python` 和 `data`，为新包增加真实导入测试，并核对[入口与依赖测试](test/test_architecture.py)。目录约定随实现更新。
- Git 索引检查只按同一索引中的清单放行 `src/researcher/wiki/` 直属 Python 模块和指南。核验 wheel 时按清单中的包内路径检查，插件 ZIP 不接受 `wiki/` 目录。

## 目录约定

- `src/researcher/` 维护共享业务逻辑、CLI 和 MCP。命令示例统一使用 `researcher`。`manage init` 复用校验器的目录定义，按包内 `wiki/wiki-guide.md` 生成新 wiki 的 `AGENTS.md`，保留已有文件。
- `plugins/researcher/` 维护插件清单、通用 Skill、指南和静态资源。禁止在插件中嵌入第二套 Python 业务代码。
- `.agents/plugins/marketplace.json` 提供 GitHub 市场 `researcher-plugins`，指向 `./plugins/researcher`。`researcher-local` 只用于隔离验收。修改安装步骤后，用空白宿主验证插件发现、工具加载和只读调用。
- `src/config.json` 保存非敏感默认值，`src/VERSION.json` 记录包版本和源码基线。
- `docs/` 维护开发、运行及发布说明。`test/` 是自动化测试，`tools/` 是维护与验收工具。
- `dist/` 只放可重新构建的本地产物，禁止提交到 Git 和手工改包。用户数据位于工作区外，测试、构建和安装分别隔离。

## 开发要求

- 新增功能优先写进文档，再落代码。
- 涉及宿主发现、加载或依赖差异时，先更新相关说明文档；保持同一套跨宿主发布物。

## 路径规则

- 文档中优先使用相对路径。
- 工程文件使用相对仓库根目录的路径，如 `src/researcher/` 和 `plugins/researcher/`。用户数据使用相对 wiki 根目录的路径。
- 公开文档不包含机器绑定路径、真实账户或个人资料。

## 环境变量规则

- 非敏感默认值放在 `src/config.json`，按 `search`、`summarize`、`manage` 分组；脚本不得另设重复的硬编码默认值。私有凭据放在不提交的 `.env` 或由宿主进程注入，进程变量优先。缺少 API key、Zotero library ID 或其他必需凭据时必须明确失败，不得静默改用匿名/旧凭据或错误目标。
- 已声明支持的环境变量可覆盖对应公开配置；例外是摘要模型 `summarize.model`，它只由 `config.json` 决定，不读取 `SUMMARIZE_MODEL`。缺失的可选配置默认值应由 `config.json` 提供；关键配置缺失或无效时应明确失败，不得由模块内部的第二套默认值掩盖。
- Researcher 以 `~/.researcher/` 为用户配置目录。私有凭据由进程环境、显式指定的 `RESEARCHER_ENV` 或私有 `.env` 提供。显式文件缺失时直接报错。旧技能目录与用户 Codex 的 `.env` 只用于兼容读取与受控迁移。不得读取宿主程序的配置文件作为凭据源。
- MCP 凭据由对应 MCP 服务管理，不写进 Researcher 的公开配置。
- 文档和测试只能使用虚构凭据，不得输出真实环境变量值。

## 版本管理

### 发布版本号

- 开发阶段使用 `0.x.y` 版本号；预发布版本使用 `0.x.y-alpha.n` 或 `0.x.y-beta.n`。首次记录的 beta 版本为 `0.1.0-beta.1`。
- `src/VERSION.json` 记录 `version`、`channel` 和 `source_commit`；后者指生成发布包所依据的源码提交，不指向包含该版本文件的发布提交本身。
- 每次准备发布时，根据变更确定并递增版本号：兼容性功能增加递增次版本，修复递增补丁版本，同一预发布序列递增末尾编号。版本号不得重复用于不同发布内容。
- 从同一源码提交生成 wheel 和插件，检查包版本与预发布标识的对应关系。发布前核对源码版本、插件清单、发布文件哈希和隔离安装结果。
- `schema_version` 表示命令输出格式版本，不作为 researcher 发布版本号。只有确认实际发布时间时才记录 `released_at`。


本项目新增或迁移的附属 Git worktree 统一放在主仓库根目录的 `.worktree/<用途>/`，该目录不参与版本跟踪；不要在主仓库外另建 researcher worktree。主工作区仍保留在仓库根目录。每项任务使用一次性 worktree：任务分支合入 `alpha` 并完成清理后，不保留该 worktree 供后续任务复用。

采用分层分支管理，保持仓库可持续演进：

- `main`：稳定可用版本，任何时刻都应保持可安装、可运行
- `beta`：候选发布版本，用于对外测试和协作验证
- `alpha`：内部开发版本，用于集成功能和预发布检查
- `feature/*`：新功能开发分支
- `fix/*`：缺陷修复分支
- `docs/*`：文档专用分支
- `hotfix/*`：紧急修复分支

基本流程：

1. 确认主工作区及现有 worktree 的 Git 状态，保留用户改动；从 `alpha` 创建本任务专用的 `feature/*`、`fix/*` 或 `docs/*` 分支，并在 `.worktree/<用途>/` 中建立一次性 worktree。
2. 在一次性 worktree 中修改代码和文档，完成测试与差异检查；提交任务分支，不直接改动 `alpha`、`beta` 或 `main`。
3. 切换主工作区到 `alpha`，将任务分支合入 `alpha`。所有合并冲突必须在 `alpha` 集成阶段处理；不得在功能分支中预先改写目标分支内容来绕过冲突。冲突解决后检查最终差异并运行适用测试。
4. 只有任务分支已完整合入 `alpha`、工作区干净且确认无未保留改动时，才删除该任务的一次性 worktree，并按仓库策略删除已合并的任务分支。不得清理仍含未提交改动、未合并提交或用户内容的 worktree。
5. 在清理任务 worktree 后，对 `alpha` 的合并结果执行完整验证。验证失败则留在 `alpha` 修复并重新验证，不得推进到 `beta`。
6. `alpha` 验证通过后，才将 `alpha` 推进到 `beta`；在 `beta` 再运行发布前检查与测试。`beta` 验证通过后方可进入 `main`。

流程顺序不可省略或调换：

```text
alpha 创建一次性 worktree/任务分支
  -> 分支开发、测试、提交
  -> 回到 alpha 集成并在 alpha 解决冲突
  -> 验证 alpha 合并结果
  -> 清理已合并且干净的一次性 worktree
  -> 再次确认 alpha 验证通过
  -> 推进到 beta 并验证
  -> beta 验证通过后才可推进 main
```

约束：

- 不直接把 `feature/*` 合到 `main`
- 不绕过评审直接改稳定分支
- 涉及目录结构、职责或发布方式变化时，必须同步更新 `README.md`、`AGENTS.md` 和相关 `docs/`

## 并行协作

- 任务分工、基线、写入范围、核查人、验收与交接记入 [开发与验收记录](docs/PLANS.md)。各执行者只能写入分配的任务工作树，禁止操作主工作区、其他工作树、真实用户配置或外部账户。
- 协调人在 `alpha` 按依赖顺序逐一合入，负责解决冲突和核验整体行为。完成主工作区验证后，清理已合并且没有任何遗留文件的任务工作树，再重新全量验证。
- 按用户批准的仓库、分支和范围交付。向 GitHub、插件账户或其他发布渠道上传须获得明确授权。

## 文档维护

优先维护这些文档：

- `README.md`

如果代码行为发生变化，先改文档，再改实现，最后再复核文档是否仍然准确。

## 修改范围

- 不要随意重构与当前任务无关的历史文件。
- 不要删除用户已有内容，除非明确需要替换。
- 不要把临时试验内容写进主文档或发布目录。
