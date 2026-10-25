# Researcher 通用发布说明

本文档说明如何从 `src/` 生成唯一的通用安装包 `dist/skills/researcher/`，以及本地安装副本的同步规则。它是发布维护说明，不是运行手册。

## 发布目标

`src/` 是基本功能源头，`dist/skills/researcher/` 是唯一发布包。发布包不再按 Codex、OpenClaw、Hermes 或 Claude Code 拆分；不同宿主共享同一份技能内容，并自行负责发现和加载。

## 发布原则

- `src/` 保持为事实源。
- `dist/skills/researcher/` 只保留安装所需的 `SKILL.md`、`config.json`、`references/`、`assets/` 与 `scripts/`，不包含缓存字节码或平台专属内容。
- 建议本地安装副本为 `~/.agents/skills/researcher/`，与 `dist/skills/researcher/` 同步。
- 技能根目录的 `config.json` 保存 `search`、`summarize`、`manage` 的非敏感默认值；本机 `.env` 保存密钥和私有覆盖值，始终不随发布包分发。同步时保留既有 `.env`；可用 `RESEARCHER_ENV` 显式指定配置文件。
- 公开文档不写真实密钥和机器绑定绝对路径。
- `manage.wiki_root` 是管理模块的知识库路径，进程中的 `WIKI_ROOT` 可覆盖；检索模块不读取或写入 wiki。
- WebDAV 连接只使用 `RESEARCHER_WEBDAV_URL`、`RESEARCHER_WEBDAV_USER`、`RESEARCHER_WEBDAV_PASSWORD`。三项同时填写；URL 指向 Zotero 远端文件夹本身，必须是完整 HTTPS 地址。未配置时使用默认坚果云地址及 `zotero` 子目录，不读取服务商专用旧变量。

## Zotero 与来源页互通

发布包保留 `manage audit`、`backfill`、`publish`、`bind`、`remove`、`refresh` 与 `tag`，用于 Zotero 顶层书目与 wiki `sources/` 的绑定审计及受控修复。`manage remove` 仅删除强证据确认的重复顶层条目，并阻止删除带有子项、source 绑定或未保全标签/集合的条目。`syntheses/` 的本地来源链接由 `lint` 检查。`manage pull/push` 仅对齐已唯一绑定的顶层 Zotero item 与 source 的 YAML 属性，不再作为 Zotero 子笔记正文同步入口。

日期是可选的显式映射：source YAML 只有声明 `zotero_date` 时，`pull/push` 才与 Zotero `date` 对齐；值按原字符串传递，不推断年份。修正前必须核验题名页或正式出版记录。

摘要同样为显式映射：source YAML 只有声明 `zotero_abstract` 时，`pull/push` 才与 Zotero `abstractNote` 对齐，且仅同步已核验的完整摘要。`manage summarize` 会把末尾省略号标记为疑似截断，优先回退到唯一绑定 PDF；无完整摘要时返回结构化错误，不基于截断文本生成结果。

学位论文的 `zotero_university` 与 `zotero_thesis_type` 也是显式映射，分别对应 Zotero `university`、`thesisType`；summarize JSON 将学校和学位类型分别置于 `bibliography.venue` 与 `bibliography.thesis_type`。

- 顶层 `search` 与所有 `manage` 命令返回统一 JSON；`success` 表示执行状态，`consistent` 表示结构或绑定一致性，只有 `--strict` 会因一致性问题返回非零。
- Zotero 全库读取、条目、笔记、全文索引和写入统一使用 Web API；不可访问时返回 `blocked`。
- 写入类命令先用 `--dry-run` 预览，再用 `--yes` 确认；不覆盖 source 的人工正文。
- 坚果云附件通过 HTTPS WebDAV 传递；已有 Zotero 存储型附件按 `.zip/.prop` 包处理。

## 发布范围

### 保留

- `search`
- `manage summarize`
- `manage stats`、`validate`、`lint`、`list`、`get`、`filter`
- `manage add`、`pull`、`push`
- `manage upload`、`download`
- `manage audit`、`backfill`、`publish`、`bind`、`refresh`、`tag`
- `manage remove`（强身份重复项的受保护删除）

### 移除

- `manage query`
- `manage index`
- 平台专属发布目录与运行时依赖

## 目录关系

- `src/`：基本功能
- `dist/skills/researcher/`：由基本功能生成的唯一安装包
- `~/.agents/skills/researcher/`：建议的本地安装副本

## 同步要求

每次调整以下内容时，必须同步检查 `src/`、`dist/skills/researcher/` 和本地安装副本：

- 命令入口
- 命令说明
- 配置字段名
- 默认路径
- WebDAV 传输规则
- Zotero 传递规则
- `SKILL.md` 的外部服务与 MCP 依赖声明
- gbrain 与 Office CLI 的 MCP、CLI 可用入口声明

## Beta 打包检查

将 `dist/skills/researcher/` 作为压缩包内唯一的 `researcher/` 目录。压缩包包含根目录 `config.json`，必须排除 `.env`、`__pycache__/`、`*.pyc`、测试缓存及本机凭据。打包后检查文件清单和关键文件哈希，并验证 `scripts/main.py manage --help` 可运行。压缩包是发布产物，不提交到源码分支。

安装到 `~/.agents/skills/researcher/` 时，仅同步发布文件；保留目标目录已有的 `.env`。安装后比较发布包与本地安装文件的哈希，并运行只读命令验证配置与 wiki 路径。

## 维护顺序

1. 先更新 `docs/` 中的发布说明。
2. 再修改 `src/` 的基本实现或技能声明。
3. 再生成或同步 `dist/skills/researcher/`。
4. 最后按需要同步本地安装副本，并保留本地配置。

## 相关文档

- [`docs/manule.md`](manule.md)：命令手册
- [`src/references/distribution.md`](../src/references/distribution.md)：源头发布说明
