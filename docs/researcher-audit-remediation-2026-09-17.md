# Researcher 审计修复规范（2026-09-17）

本页保留 2026 年 9 月的审计背景和仍适用的核查项。发行方式已更新，构建与安装按[发布说明](researcher-distribution.md)执行。

## 结构约束

- 不自动生成任何 `index.md`。
- `manage pull` 不得调用索引生成逻辑。
- 单一来源的摘要归入 `sources/`，跨来源综合归入 `syntheses/`。当前 `manage pull` 和 `manage push` 只处理已绑定条目的映射属性。
- `sources/` 中不生成 `Related` 标题或任何指向 `index.md` 的链接。

## 写入安全

- `manage summarize` 是公开的只读入口：它读取 Zotero 题录与摘要，并返回结构化 JSON，不创建或改写 source 页面。
- 顶层 `search` 只返回 JSON，不自动写入 wiki；如另行撰写检索报告，应按 wiki 的报告规范记录元数据与快照时间。

## 校验约束

- `manage validate` 检查六个核心目录、根目录的 `AGENTS.md` 和配置中明确禁止的根项目。
- `manage lint` 检查 YAML 必填字段、值格式、重复键和本地链接。`manage write` 新建笔记时检查页面 ID 是否已存在。
- frontmatter 解析使用安全 YAML 解析器；不因嵌套列表丢失字段。

## 兼容与证据

- gbrain 和 Obsidian 为可选扩展。学术结论须回到来源页和原始文献核查。
- 文献类型、重要性和结论不得由机械规则伪装为人工判断。
- Zotero 属性同步默认预览，确认写入时使用 `--yes`。新建本地笔记可直接使用 `manage write`，无需 Zotero。
