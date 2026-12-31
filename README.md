# <img src="plugins/researcher/assets/researcher.svg" width="38" alt=""> Researcher

**面向研究者的 Codex 插件。** 以论文笔记为中心，串起文献检索、原文阅读、笔记整理和论文写作。笔记是本机的 Markdown 文件，可用任意编辑器打开。

[安装与更新](docs/installation.md) · [配置检索源](docs/configuration.md) · [命令手册](docs/cli.md) · [MCP 工具](docs/mcp.md) · [下载发布包](https://github.com/yangquan0310/researcher/releases) · [MIT 许可证](LICENSE)

## 从 GitHub 安装到 Codex

先准备 Git、[Codex CLI](https://developers.openai.com/codex/cli/) 和 [uv](https://docs.astral.sh/uv/getting-started/installation/)。把下面三行粘贴到终端，或[直接把安装请求交给 Codex](docs/installation.md#让-codex-帮你安装)。无需手动克隆仓库或解压 ZIP。

```sh
uv tool install --python 3.11 "researcher-workbench[mcp] @ git+https://github.com/yangquan0310/researcher.git@beta"
codex plugin marketplace add yangquan0310/researcher
codex plugin add researcher@researcher-plugins
```

第一行安装独立的 Python 3.11 环境、CLI 和本地 MCP 服务。后两行让 Codex 直接从 GitHub 添加市场并安装插件。已装好配套运行环境时，只需执行后两行。

如果先装了插件，可在 Codex 的技能列表中选择 **Researcher 首次设置**，检查并补齐运行环境。也可以[用 Python 和 pip 安装](docs/installation.md#使用-python-和-pip)。运行时无需 uv。旧版 `researcher-local` 用户请先看[迁移步骤](docs/installation.md#从本地市场迁移)。

**检查安装**　运行 `researcher --version` 和 `codex plugin list --marketplace researcher-plugins`。如果第一条命令找不到，按终端提示运行 `uv tool update-shell`，重新打开终端。完全退出并重启 Codex，在新对话中试试下面这句话。

> 使用 Researcher 检查本机 CLI 和 MCP 是否可用，调用 wiki_stats 统计来源页。若还没有知识库，先给我看初始化预览，不要写文件。

[找不到插件或工具？](docs/installation.md#排查安装问题) 第一次使用无需配置 Zotero、Obsidian、gbrain 或 WebDAV。

## 用一篇论文走完科研流程

| 阶段 | 可以直接发给 Codex 的请求 | 得到什么 |
| --- | --- | --- |
| 检索 | 用 Researcher 只查 arXiv，找 5 篇关于检索增强生成的论文，附题名、年份和原文链接。 | 可回查的候选文献 |
| 阅读 | 阅读我提供的论文，找出数据集、基线、主要结果和局限，标注页码。 | 对应原文位置的阅读记录 |
| 整理 | 把核对过的结论整理成单篇来源页，先预览保存位置和内容。 | 本地 Markdown 笔记 |
| 写作 | 根据选定的三篇来源笔记起草相关工作，区分共识、分歧和证据空白。 | 可追溯到单篇来源的草稿 |

arXiv 无需密钥。万方和 Semantic Scholar 需要[各自的凭据](docs/configuration.md)。摘要服务和 Zotero 同步按需配置。检索会把关键词发送给所选服务，部分服务可能计费。

## 建立本地笔记库

默认目录为 `~/.agents/wiki/`，配置保存在 `~/.researcher/`。已有笔记库可先[指定位置](docs/configuration.md)。先运行 `researcher manage init` 预览，确认目标后执行以下命令。

```sh
researcher manage init --yes
researcher manage write --path "raw/notes/阅读记录.md" --content "核对论文中的基线模型与评价指标。" --yes
researcher manage query --keyword "评价指标"
```

初始化按[包内指南](src/researcher/wiki/wiki-guide.md)补齐缺失的 `AGENTS.md` 和目录。原始材料进入 `raw/`，单篇笔记进入 `sources/`，综合论证进入 `syntheses/`。概念、实体与检查报告分别保存在 `concepts/`、`entities/` 和 `reports/`。新建笔记不会覆盖已有文件。

## 组件与文档

- [插件与 Skill](plugins/researcher/skills/researcher/SKILL.md) 负责研究流程、证据核验和写作指南。[GitHub 市场清单](.agents/plugins/marketplace.json) 指向 `plugins/researcher/`。
- [本地 MCP](docs/mcp.md) 提供 11 个只读工具。[独立 CLI](docs/cli.md) 支持检索、初始化、笔记读写和同步，可[单独安装](docs/installation.md#只安装-cli)。两者共用 [Python 实现](src/researcher/)。
- [基础模块](docs/roadmap.md#源码分工与依赖方向)负责检索、文献解析、本地笔记和公开下载。需要同步书目、传输附件或生成在线摘要时，再配置相应的[扩展](src/researcher/extensions/)。
- [配置与迁移](docs/configuration.md) · [服务与文件安全](docs/service-safety.md) · [安全政策](SECURITY.md)
- [架构与展望](docs/roadmap.md) · [工程规则](AGENTS.md) · [构建与验收](docs/researcher-distribution.md)

## 许可证

Researcher 的源码、插件和随附文档采用 [MIT 许可证](LICENSE)。分发副本时请保留版权声明和许可全文。
