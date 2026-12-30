# Researcher

Researcher 用来检索论文、建立本地科研知识库和查询 Markdown 笔记。基础 CLI 可以独立使用。Zotero、Obsidian、gbrain 和 WebDAV 按需接入。

| 我想做什么 | 使用方式 | 需要什么 |
|---|---|---|
| 建立 wiki、写入或查找笔记 | `researcher manage init`、`write`、`query` | 基础 CLI 和本地目录，可离线运行 |
| 检索文献 | `researcher search` | 网络。arXiv 无需密钥，万方和 Semantic Scholar 使用各自的密钥 |
| 在对话中检索或校验资料 | Researcher Skill 与本地 MCP | 支持插件的宿主和带 `[mcp]` 的 Python 包 |
| 导入条目、预览属性同步 | `manage add`、`pull`、`push` | Zotero Web API。只在用到相应功能时配置 |
| 生成单篇摘要、传输附件 | `manage summarize`、`upload`、`download` | 摘要需要 Zotero 与摘要服务，附件按模式使用 HTTPS、WebDAV 或 Zotero |

## 安装

使用 Python 3.11 或更高版本。在仓库根目录打开终端，创建独立环境。以下命令适用于从源码安装。

**Windows PowerShell**

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install .
researcher --version
```

**Linux 或 macOS**

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
researcher --version
```

以后使用时激活这个环境，或将它的命令目录加入 `PATH`。运行 CLI 需要安装它的 Python 环境及依赖，无需 `uv`。安装已构建的 wheel、接入 MCP 或安装本地插件见[发布与安装](docs/researcher-distribution.md)。

## 用本地文件开始

### 1. 选择位置并初始化

用户配置默认保存在 `~/.researcher/`，wiki 默认位于 `~/.agents/wiki/`。首次试用可在当前 PowerShell 会话指定另一个根目录。

```powershell
$env:WIKI_ROOT = Join-Path $HOME "research-wiki"
researcher manage init
```

查看返回的 `wiki_root` 和 `items`。位置无误后再执行下列命令。

```powershell
researcher manage init --yes
researcher manage validate --strict
```

初始化会创建[操作指南](src/researcher/manage/wiki-guide.md)和以下目录。重复运行只补齐缺失项，保留已有 `AGENTS.md` 和笔记。

```text
AGENTS.md
raw/
  articles/  papers/  books/  notes/  assets/
sources/
syntheses/
concepts/
entities/
reports/
```

`manage init --path` 只指定本次初始化的位置。若需长期使用自定义目录，请将 `manage.wiki_root` 写入用户配置。`researcher config init` 单独预览用户配置的创建，详见[配置与迁移](docs/configuration.md)。

### 2. 写入和查询笔记

```powershell
researcher manage write --path "raw/notes/阅读记录.md" --content "核对文中使用的记忆测量方法。"
```

检查预览中的相对路径与页面标识符，确认后再创建。查询可按关键词或相对路径进行，无需数据库和索引。

```powershell
researcher manage write --path "raw/notes/阅读记录.md" --content "核对文中使用的记忆测量方法。" --yes
researcher manage query --keyword "记忆测量" --limit 10
researcher manage query --path "raw/notes/阅读记录.md"
researcher manage stats
researcher manage lint --strict
```

`write` 只新建文件。`raw/notes/` 中的普通文本会自动补齐 YAML。其他目录使用具备相应字段的完整 Markdown。修改已有内容时可以使用任意文本编辑器或 Obsidian。

## 检索论文

下面的命令只向 arXiv 发送查询。

```sh
researcher search --source arxiv --keyword "quantum optics" --limit 5
```

万方使用 `WFDATA_APP_KEY`，Semantic Scholar 使用 `SEMANTIC_SCHOLAR_API_KEY`。通过进程环境或受限的 `~/.researcher/.env` 提供凭据。配置后可按需运行以下示例。

```sh
researcher search --source wanfang --keyword "工作记忆" --limit 5
researcher search --source semantic_scholar --keyword "working memory" --limit 5
```

省略 `--source` 时，中文先查万方，包含数理或预印本特征的英文先查 arXiv，结果不足时可能补查 Semantic Scholar。其他英文使用 Semantic Scholar。外部请求可能计费。检索命中仅提供线索，关键结论须回到原文。

## 插件和扩展

- [Skill](src/plugin/skills/researcher/SKILL.md) 提供检索、核验和科研写作流程。[本地 MCP](docs/mcp.md) 提供 11 个只读工具，包括检索、统计、来源页读取和同步预览。初始化、写入和完整笔记查询由 CLI 处理。
- 只有启用 Zotero 同步时才需要条目绑定。已绑定的来源页按一页一个条目管理。gbrain 可提供向量检索和 RAG，Obsidian 可提供图谱浏览。缺少这些扩展时，基础功能仍可用。
- 写入规则因命令而异。`manage add` 和普通上传可用 `--dry-run` 预览。下载和 `audit --report` 指定目标后会写入文件。运行前核对[命令手册](docs/manule.md)与[服务和文件边界](docs/service-safety.md)。

## 开发与安全

`src/researcher/` 存放 CLI、MCP 和业务代码，`src/plugin/` 存放插件资源。`test/` 和 `tools/` 用于隔离回归与构建。`dist/` 仅存放本地生成的 wheel、插件 ZIP 和校验清单。不要将个人凭据、wiki、论文或报告提交到仓库。

开发前阅读[工程规则](AGENTS.md)、[架构与展望](docs/roadmap.md)、[开发与验收记录](PLANS.md)和[安全与发布边界](SECURITY.md)。构建、离线验证与安装步骤见[发布说明](docs/researcher-distribution.md)。
