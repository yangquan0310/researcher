# Researcher 审计修复规范（2026-09-17）

本规范落实 `wiki/reports/researcher-完整审计报告-2026-09-17.md` 的修复要求。`src/` 为实现源头；修复后必须同步 `dist/skills/researcher/` 和本地安装副本。

## 结构约束

- 不自动生成任何 `index.md`。
- `manage pull` 不得调用索引生成逻辑。
- 单篇 Zotero note 默认落入其父文献对应的 `sources/` 页面；只有明确标记为多来源综合的笔记才可写入 `syntheses/`。
- `sources/` 中不生成 `Related` 标题或任何指向 `index.md` 的链接。

## 写入安全

- `manage summarize` 是公开的只读入口：它读取 Zotero 题录与摘要，并返回结构化 JSON，不创建或改写 source 页面。
- 检索报告必须含 `pageType`、`id`、`title`、`createdAt`、`updatedAt`、`scope`；同主题写入稳定路径并以更新时间记录快照。

## 校验约束

- `manage validate` 的根目录允许项由配置控制；默认允许 `.openclaw-wiki`、`inbox.md` 和 `WIKI.md`。
- `manage lint` 必须报告重复 ID、断开的 wikilink、`index.md`、缺失的最小字段和不支持的 frontmatter 结构。
- frontmatter 解析使用安全 YAML 解析器；不因嵌套列表丢失字段。

## 兼容与证据

- `gbrain` 与 `obsidian-cli` 只负责知识库操作，不替代原始文献核查。
- 文献类型、重要性和结论不得由机械规则伪装为人工判断。
- Zotero 写入保持默认预览和显式确认；对不保真的 Markdown 必须告警。
