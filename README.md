# researcher

`researcher` 是一个面向科研检索、阅读、笔记同步与审计的本地技能仓库。
它把“查找文献、整理来源、生成综述、同步 Zotero 笔记、维护 wiki 结构”收敛到一套可脚本化的工作流里。

## 仓库内容

- `src/`：基本功能目录
- `dist/`：基于基本功能生成的适配版发布目录
- `docs/`：开发说明与维护文档

## 适用场景

- 文献检索与筛选
- Zotero 条目、笔记与 wiki 的同步维护
- Narrative review、meta-analysis、observational study、experimental study 的结构化写作支持
- APA 7、Quarto、数据可得性说明、原创性与终稿审计

## 目录说明

- `src/scripts/`：Python 入口与业务逻辑
- `src/assets/`：模板、样式和静态资源
- `src/references/`：流程、规范、标准与写作指南
- `docs/`：技能使用、开发说明与仓库维护文档

## 快速开始

1. 将仓库放到 Codex 工作区中。
2. 按宿主平台使用 `dist/` 中对应的发布版，或在开发时直接运行 `src/`。
3. 准备好 Python 运行环境，以及 Zotero 本地 API / Web API 所需配置。
4. 设置 `src/scripts/config.json` 所引用的环境变量；不要把真实密钥写回公开配置。

## 安装方式

如果要安装到本地 `skills` 目录，按平台把 `dist/<platform>/skills/researcher/` 整个文件夹复制到对应宿主的本地 `skills` 目录即可。

例如：

- Codex: `dist/codex/skills/researcher/` -> 本地 `skills/researcher/`
- OpenClaw: `dist/openclaw/skills/researcher/` -> 本地 `skills/researcher/`

## 配置项

`src/scripts/config.json` 由 `src/scripts/utils.py` 加载，并支持 `${VAR}` 占位符。

需要的环境变量：

- `SEMANTIC_SCHOLAR_API_KEY`
- `ZOTERO_USER_ID`
- `ZOTERO_API_KEY`

常见本地路径：

- `wiki/`
- `skills/researcher/scripts/config.json`

常见本地服务：

- Zotero Desktop local API: `http://127.0.0.1:23119`
- Zotero Web API: `https://api.zotero.org`

## 主要命令

```powershell
python src/scripts/main.py search --keyword "working memory" --limit 10 --dry-run
python src/scripts/main.py manage validate
python src/scripts/main.py manage lint
python src/scripts/main.py manage upload --file-path <pdf-path>
python src/scripts/main.py manage download --remote-url <webdav-url> --target-path wiki/raw/<filename>.pdf
gbrain query "agent memory" --limit 10
```

## 开发文档

- [命令手册](docs/manule.md)
- [Codex 适配说明](docs/researcher-codex-adaptation.md)
- [审计整改说明](docs/researcher-audit-remediation-2026-09-17.md)
