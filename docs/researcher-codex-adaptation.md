# Researcher Codex 适配说明

本文档说明 `researcher` 技能如何从 `src/` 迁移并适配到 `dist/codex/skills/researcher/`，以及本地安装副本的同步规则。它是维护 `src` 与 `dist/codex` 一致性的主说明，不是运行手册。

## 迁移目标

`src/` 是基本功能源头，`dist/codex/` 是基于基本功能生成的 Codex 适配版。

适配时只改平台入口、默认路径、发布目录和宿主侧约定，不改变核心研究逻辑。

## 迁移原则

- `src/` 保持为事实源。
- `dist/codex/` 只保留 Codex 运行所需的适配结果。
- 本地安装副本 `$CODEX_HOME/skills/researcher` 与 `dist/codex/` 同步。
- 文档优先，先写清楚迁移目标和差异，再改实现。
- 公开文档不写真实密钥和机器绑定绝对路径。
- `wiki_root` 是统一根配置名，不再使用平台专属前缀。

## Zotero 三方互通

Codex 版提供 `manage audit`、`backfill`、`publish`、`bind`、`refresh` 与 `tag`，用于 Zotero 顶层书目、wiki `sources/` 和 `syntheses/` 的三方审计与受控修复。

- 所有 `manage` 命令返回统一 JSON；`success` 表示执行状态，`consistent` 表示知识库一致性，只有 `--strict` 会因一致性问题返回非零。
- Zotero 全库读取、条目、笔记、全文索引和写入统一使用 Web API；不可访问时返回 `blocked`。
- 写入类命令先用 `--dry-run` 预览，再用 `--yes` 确认；不覆盖 source 的人工正文。
- 同步发布包时必须排除本机 `scripts/config.json`，密钥仅由环境变量或 MCP 配置提供。

## 适配范围

### 保留

- `search`
- `manage summarize`
- `manage stats`
- `manage validate`
- `manage lint`
- `manage add`
- `manage pull`
- `manage push`
- `manage upload`
- `manage download`
- `manage audit`
- `manage backfill`
- `manage publish`
- `manage bind`
- `manage refresh`
- `manage tag`

### 移除

- `manage query`
- `manage index`
- 旧版本地挂载前提

### 替换

- wiki 的 embedding、精确/关键词检索与 RAG 查询改由 gbrain MCP 负责；`obsidian-cli` 只处理笔记内容层操作
- `manage summarize` 使用 `--item-key` 读取 Zotero 条目并输出 DeepSeek 结构化 JSON，不默认写入 source 页面
- 坚果云附件通过 HTTPS WebDAV 传递；已有 Zotero 存储型附件按 `.zip/.prop` 包处理
- 本地 wiki 默认路径改为 `~/.agents/wiki`
- 附件下载默认落到 `wiki/raw/`

## 目录关系

- `src/`：基本功能
- `dist/codex/`：基于基本功能的 Codex 适配版
- `dist/Hermes/`：基于基本功能的 Hermes 适配版
- `$CODEX_HOME/skills/researcher`：本地安装副本

## 同步要求

每次调整以下内容时，必须同步检查 `src/`、`dist/codex/` 和本地安装副本：

- 命令入口
- 命令说明
- 配置字段名
- 默认路径
- WebDAV 传输规则
- Zotero 传递规则

## 维护顺序

1. 先更新 `docs/` 中的适配说明。
2. 再修改 `src/` 的基本实现。
3. 再生成或同步 `dist/codex/`。
4. 最后同步本地安装副本。

## 相关文档

- [`docs/manule.md`](manule.md)：命令手册
- [`src/references/codex-adaptation.md`](../src/references/codex-adaptation.md)：源头适配说明
