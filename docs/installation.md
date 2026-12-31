# 安装 Researcher

[返回首页](../README.md) · [配置检索源](configuration.md) · [命令手册](cli.md) · [MCP 工具](mcp.md)

## 从 GitHub 安装到 Codex

Researcher 由两部分组成。GitHub 插件市场提供 Skill、工作流和 MCP 连接声明。本机 Python 包提供 `researcher` 命令和 `researcher-mcp` 服务。两者装在同一台运行 Codex 的电脑上。使用 WSL 或远程开发环境时，先确认实际启动插件的是哪个环境。

### 让 Codex 帮你安装

可将下面这段话复制到有终端权限的本地 Codex 对话中。如果希望手动安装，从第 1 步开始。

> 请从 GitHub 的 `yangquan0310/researcher` 安装 Researcher。先检查本机已安装的版本、市场来源和 `codex plugin --help`。按仓库首页准备带 MCP 依赖的运行环境，使用 Codex 的 `plugin marketplace add` 和 `plugin add` 命令从 GitHub 安装。已有旧版时先核对迁移步骤，保留个人设置和笔记。安装后核对两边版本与启用状态，告诉我是否需要重启。不要自动建库、迁移凭据或发送检索请求。

### 1. 准备运行环境

在终端检查 `git --version` 和 `codex plugin --help`。需要支持 `plugin marketplace` 和 `plugin add` 的 [Codex CLI](https://developers.openai.com/codex/cli/)。如果电脑已有 Python 3.11 或更高版本，可选用下方的 [pip 方案](#使用-python-和-pip)。使用 [uv](https://docs.astral.sh/uv/getting-started/installation/) 时，它可以一并准备 Python 环境。

```sh
uv tool install --python 3.11 "researcher-workbench[mcp] @ git+https://github.com/yangquan0310/researcher.git@beta"
researcher --version
```

安装目标是公开的 `beta` 分支。uv 将 Researcher 安装在独立工具环境中，CLI 和 MCP 运行时不调用 uv。若终端找不到命令，先执行 `uv tool update-shell` 并重新打开终端。用 `uv tool dir --bin` 查看需要加入用户 `PATH` 的目录。

### 2. 直接添加 GitHub 仓库

```sh
codex plugin marketplace add yangquan0310/researcher
codex plugin add researcher@researcher-plugins
codex plugin list --marketplace researcher-plugins
```

第一条命令添加仓库提供的市场。第二条安装其中的 Researcher。列表应显示 `researcher@researcher-plugins`、`installed, enabled` 和与 `researcher --version` 相同的版本号。无需另用 `codex mcp add`，也无需手工复制 Skill 或编辑 Codex 配置。

使用插件目录界面时，也可在添加市场后打开插件目录，选择 **Researcher** 市场中的 **Researcher** 并安装。支持安装后设置的客户端可运行插件的配置向导，或在技能列表中明确选择 **Researcher 首次设置**（`researcher:researcher-setup`）检查本地环境。

### 3. 验证首次使用

1. 在启动 Codex 的环境运行 `researcher manage init`，查看目标目录和冲突。未指定目录时使用 `~/.agents/wiki/`。已有资料库时，先将 `manage.wiki_root` 写到 `~/.researcher/config.json`，示例见[配置说明](configuration.md)。Codex 启动的 MCP 可能收不到终端临时设置的 `WIKI_ROOT`。
2. 需要建库时，确认路径后运行 `researcher manage init --yes`，再运行 `researcher manage validate --strict`。已有指南和笔记会保留。仅检索论文可跳过建库。
3. 完全退出并重新打开 Codex，开启新对话。请它“用 Researcher 调用 wiki_stats，告诉我本地有几篇来源笔记”。对照终端的 `researcher manage stats`，两边的来源页数量应相同。新库的来源页数量为 0。首次检查只访问本地文件。

只想试一次联网检索，可以在终端运行下面的命令。它只向 arXiv 发送检索词，无需密钥。

```sh
researcher search --source arxiv --keyword "retrieval augmented generation" --limit 3
```

## 使用 Python 和 pip

在[发布页](https://github.com/yangquan0310/researcher/releases)选择与插件同版的预发布版本，下载 `.whl` 和 `SHA256SUMS`。在下载目录中用 PowerShell 的 `Get-FileHash *.whl -Algorithm SHA256` 或 macOS、Linux 的 `shasum -a 256 *.whl` 核对对应的 SHA-256。也可直接用以下命令从 GitHub 安装，使用 Git 地址时需要 Git。

**Windows PowerShell**

```powershell
python -m venv "$HOME\.venvs\researcher"
& "$HOME\.venvs\researcher\Scripts\python.exe" -m pip install "researcher-workbench[mcp] @ git+https://github.com/yangquan0310/researcher.git@beta"
$env:Path = "$HOME\.venvs\researcher\Scripts;$env:Path"
Get-Command researcher,researcher-mcp
```

**macOS 和 Linux**

```sh
python3 -m venv "$HOME/.venvs/researcher"
"$HOME/.venvs/researcher/bin/python" -m pip install "researcher-workbench[mcp] @ git+https://github.com/yangquan0310/researcher.git@beta"
export PATH="$HOME/.venvs/researcher/bin:$PATH"
command -v researcher && command -v researcher-mcp
```

可在 [GitHub Releases](https://github.com/yangquan0310/researcher/releases) 下载同版 wheel、插件 ZIP 和 `SHA256SUMS`，按[发布包校验步骤](researcher-distribution.md#从本地发布物安装)核对散列。使用已核验的 wheel 时，将上面 `pip install` 后的整个引号参数替换为 `"./researcher_workbench-0.3.0b9-py3-none-any.whl[mcp]"`。在本地源码根目录可使用 `".[mcp]"`。只需选择一种来源。

以上 `PATH` 只对当前终端和它启动的程序生效。长期使用时将同一目录加入用户 `PATH`，让桌面端也能找到服务。检查 `researcher --version`，然后继续[添加 GitHub 仓库](#2-直接添加-github-仓库)。

## 只安装 CLI

独立使用 CLI 时，省略 MCP 依赖和 Codex 步骤。在独立 Python 3.11 或更高版本的虚拟环境中执行下列命令。

```sh
python -m pip install "git+https://github.com/yangquan0310/researcher.git@beta"
researcher --version
researcher manage init
```

也可用 `python -m pip install "./researcher_workbench-0.3.0b9-py3-none-any.whl"` 安装下载的 wheel。需要可选的 PDF OCR 时另装 Tesseract。笔记读写和查询无需 Zotero、Obsidian、WebDAV 或 gbrain。

## 更新

先检查 `codex plugin marketplace list`。若来源是 GitHub 的 `yangquan0310/researcher`、名称为 `researcher-plugins`，在原安装环境中更新两部分。

```sh
uv tool install --reinstall --refresh --python 3.11 "researcher-workbench[mcp] @ git+https://github.com/yangquan0310/researcher.git@beta"
codex plugin marketplace upgrade researcher-plugins
codex plugin add researcher@researcher-plugins
researcher --version
codex plugin list --marketplace researcher-plugins
```

使用 pip 时，在原虚拟环境运行 `python -m pip install --upgrade "researcher-workbench[mcp] @ git+https://github.com/yangquan0310/researcher.git@beta"` 替代第一行。核对两个版本后重启 Codex。若插件仍是旧版，先用 `codex plugin remove researcher@researcher-plugins` 卸载该插件，再运行上面的 `plugin add` 命令。

## 从本地市场迁移

旧安装使用 `researcher-local`。先执行 `codex plugin marketplace list` 和 `codex plugin list --marketplace researcher-local` 核实来源及已安装项，保留原有设置、凭据和笔记。先按[更新](#更新)第一步装好配套运行环境。

- 若旧市场已安装 Researcher，用 `codex plugin remove researcher@researcher-local` 卸载旧插件。
- 确认该市场只供旧版 Researcher 使用后，运行 `codex plugin marketplace remove researcher-local`。若还有其他插件，保留旧市场。
- 继续[添加 GitHub 仓库](#2-直接添加-github-仓库)。若之前独立启用了同名 Skill，先在宿主中停用旧副本，避免出现两个检索入口。

## 卸载

```sh
codex plugin remove researcher@researcher-plugins
codex plugin marketplace remove researcher-plugins
```

若也停用独立 CLI，根据原安装方式执行 `uv tool uninstall researcher-workbench` 或在原虚拟环境中执行 `python -m pip uninstall researcher-workbench`。卸载保留 `~/.researcher/` 与 wiki。

## 排查安装问题

| 现象 | 检查和处理 |
| --- | --- |
| `codex` 不识别 `plugin` 或 `marketplace` | 更新 Codex CLI，用 `codex plugin --help` 确认子命令。 |
| 添加仓库失败 | 用 `git ls-remote https://github.com/yangquan0310/researcher.git HEAD` 检查 Git 能否访问公开仓库。 |
| 市场已存在或看不到新插件 | 用 `codex plugin marketplace list` 确认市场名和来源。GitHub 版按[更新](#更新)操作，本地版按[迁移](#从本地市场迁移)操作。 |
| 列表显示已安装，工具仍未出现 | 在宿主环境检查 `researcher-mcp` 的路径及 `[mcp]` 依赖。PowerShell 用 `Get-Command researcher,researcher-mcp`，macOS 和 Linux 用 `command -v researcher-mcp`。完全退出宿主再打开。 |
| 终端能用，桌面端找不到服务 | 桌面端可能未继承终端的临时 `PATH`。将可执行目录加入启动宿主的环境，重启后重新验证。 |
| 检索要求密钥 | 显式指定 `--source arxiv` 试用，或按[配置说明](configuration.md)配置所选服务。请勿将密钥贴到对话或提交到 Git。 |
| 只想从 ZIP 验收插件 | [本地市场和离线验收](researcher-distribution.md)面向维护者，常规 GitHub 安装无需这一步。 |
