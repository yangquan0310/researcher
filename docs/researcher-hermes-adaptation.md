# Researcher Hermes 适配说明

本文档说明 `researcher` 技能如何从 `src/` 迁移并适配到 `dist/hermes/skills/researcher/`，以及本地安装副本 `~/.hermes/skills/research/researcher/` 的同步规则。它是维护 `src` 与 `dist/hermes` 一致性的主说明，不是运行手册。

## 迁移目标

`src/` 是基本功能源头，`dist/hermes/` 是基于基本功能生成的 Hermes 适配版。

适配时只改平台入口、SKILL.md frontmatter、默认路径和宿主侧约定，不改变核心研究逻辑。

## 迁移原则

- `src/` 保持为事实源。
- `dist/hermes/` 只保留 Hermes 运行所需的适配结果。
- 本地安装副本 `~/.hermes/skills/research/researcher/` 与 `dist/hermes/` 同步，且安装目录与 `dist/hermes/` 必须 byte-for-byte 一致。
- 文档优先，先写清楚迁移目标和差异，再改实现。
- 公开文档不写真实密钥和机器绑定绝对路径。
- `WIKI_ROOT` 是统一根配置名，不再使用平台专属前缀。

## 适配范围

### SKILL.md frontmatter（Hermes 专属）

- `name: researcher`
- `author: Hermes`（固定值，不从环境读取）
- `metadata.hermes.tags` 用 Capitalized, Relevant, Tags 形式
- `platforms` 仅在依赖 OS 绑定的原语时声明
- `description` 长度 ≤60 字符

### 保留

- `scripts/main.py` 入口
- `scripts/utils.py` 路径常量与 frontmatter 工具
- `scripts/config.json` 占位符配置
- `scripts/search/` 四个检索源（`semantic_scholar`、`google_scholar`、`cnki`、`arxiv`）
- `scripts/summarize/` 保留为未公开的内部实现，不提供 CLI 子命令
- `scripts/manage/` 多数子命令：`validate`、`lint`、`list`、`get`、`filter`、`stats`、`search`、`add`、`pull`、`push`、`upload`、`download`
- `references/` 下全部规范、指南与审计标准
- `assets/` 下全部模板与样式

### 移除

- `manage query` 子命令入口
- `manage index` 子命令入口
- 旧版 `rclone` 依赖（`scripts/config.json` 的 `webdav.rclone_config` 字段、`scripts/manage/attachments.py` 的 `subprocess.run(["rclone", ...])` 调用）
- 旧版 `CODEX_WIKI_ROOT` 环境变量名（保留 `WIKI_ROOT` 一个入口）
- 旧版 Codex 专属 `AGENTS.md` 中要求 `required_skills: [zotero:Zotero, obsidian-markdown, obsidian-cli]` 的依赖声明（这部分在 Hermes frontmatter 中由 `metadata.hermes.related_skills` 表达）

### 替换

- wiki 的 embedding、精确/关键词检索与 RAG 查询使用 gbrain MCP；`obsidian-cli` 仅处理笔记内容层操作（`manage query` 入口已删除）
- WebDAV 附件传递改为 HTTPS 直连（`webdav.rclone_config` 字段删除，`attachments.py` 改用 `urllib` 发 WebDAV `PUT` + HTTP Basic Auth）
- 本地 wiki 默认路径改为 `~/.agents/wiki`（`utils.py` 的 `WIKI_ROOT` fallback）
- `~/.hermes/.env` 作为环境变量加载源（替代 `~/.openclaw/.env`）

### 半删除状态（入口已删，方法保留）

`scripts/manage/manager.py` 中仍保留以下方法，但 CLI 入口已被删除，仅在 `src` 重启或显式调用时可达：

- `def index()`、`def catalog()`、`def files()`
- `def query()`、`def report()`、`def score()`
- `def source()` 模板末尾的 `"- [[sources/index]]"` 死链接

这一状态与 `src/` 当前形态一致。任何时候恢复入口前，先评估是否需要保留这些死方法。

## 目录关系

- `src/`：基本功能
- `dist/codex/`：基于基本功能的 Codex 适配版
- `dist/hermes/`：基于基本功能的 Hermes 适配版
- `~/.hermes/skills/research/researcher/`：本地安装副本

## 同步要求

每次调整以下内容时，必须同步检查 `src/`、`dist/hermes/` 和本地安装副本：

- 命令入口（`scripts/main.py` argparse 与 `cmd_manage` 分支）
- 命令说明（`SKILL.md` Quick Reference / Procedure 段）
- 配置字段名（`scripts/config.json` 与 `utils.py` 占位符）
- 默认路径（`utils.py` 中 `WIKI_ROOT` fallback）
- WebDAV 传输规则（`scripts/manage/attachments.py` 与 `scripts/config.json` 的 `webdav` 段）
- Zotero 传递规则（`scripts/manage/manager.py` 中 `add/pull/push` 与 `zotero.*` 字段）

## 维护顺序

1. 先更新 `docs/` 中的适配说明（本文件）。
2. 再修改 `src/` 的基本实现。
3. 再生成或同步 `dist/hermes/`。
4. 最后同步本地安装副本。

## 本地安装与发布版一致性检查

Hermes 本地与 `dist/hermes/` 之间必须 byte-for-byte 一致。运行以下命令验证：

```bash
diff -rq ~/.hermes/skills/research/researcher/ <仓库根>/dist/hermes/skills/research/researcher/
```

任何输出都意味着两边漂移，需要重新同步。

## 相关文档

- [`docs/researcher-codex-adaptation.md`](researcher-codex-adaptation.md)：Codex 适配说明（参考风格）
- [`src/references/codex-adaptation.md`](../src/references/codex-adaptation.md)：源头适配说明
