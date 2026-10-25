# 通用发布要点

`researcher` 的基本逻辑来自 `src/`，唯一发布包位于 `dist/skills/researcher/`。发布不再按宿主平台拆分，不改变证据导向的研究工作流。

## 运行约定

- 管理模块的知识库根目录使用 `manage.wiki_root`，优先读取 `WIKI_ROOT`，未设置时默认 `~/.agents/wiki`；检索模块不使用该路径。
- 文献条目由 Zotero Web API 创建和同步；写回 Zotero 前必须显式确认。
- `manage pull/push` 只对齐已唯一绑定的 Zotero 顶层书目与 `sources/` 页的属性；不导入或覆盖笔记正文，也不处理多来源综合页。
- wiki 的 embedding、精确/关键词检索与 RAG 查询使用 gbrain，可通过当前环境可用的 MCP 或 CLI 入口调用；`obsidian-cli` 仅处理笔记内容层操作，且不提供 `manage query`。
- Office 文档读取、检查与编辑可使用 Office CLI 的 MCP 或 CLI 入口；具体入口以当前宿主实际提供的能力为准。
- 不生成或维护 `index.md`；知识关联由 Obsidian 链接和图谱呈现。
- 坚果云 WebDAV 使用 HTTPS 直接上传或下载，不依赖 `rclone` 或本地挂载。
- WebDAV 只使用 `RESEARCHER_WEBDAV_URL`、`RESEARCHER_WEBDAV_USER`、`RESEARCHER_WEBDAV_PASSWORD`；三项同时填写，URL 指向 Zotero 远端文件夹本身。未配置时使用默认坚果云地址及 `zotero` 子目录。

## 配置安全

- 发布版提供根目录 `config.json` 中的非敏感默认值，不包含实际 `.env`。
- 本地安装时保留既有 `.env`，不从发布版覆盖；可用 `RESEARCHER_ENV` 显式指定不可公开的本地配置文件。
- 不在笔记、日志或命令输出中写入 API 密钥、WebDAV 密码或个人绝对路径。

完整迁移和同步规则见 [`docs/researcher-distribution.md`](../../docs/researcher-distribution.md)。
