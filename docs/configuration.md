# Researcher 用户配置

独立 CLI 和本地 MCP 共用一套配置。安装 Python 包后直接运行 `researcher` 或 `python -m researcher`。两种运行方式都不调用 uv，也不要求安装 Skill。

## 初始化

```sh
researcher --version
researcher config status
researcher config init
researcher config init --yes
```

`status` 检查本机配置来源、字段设置及配置有效性，不连接外部服务，也不测试凭据有效性。`init` 默认预览，确认后只创建缺少的 `~/.researcher/` 和空设置文件 `config.json`，保留已有内容。创建 wiki 使用 `researcher manage init`，复制凭据使用 `researcher config migrate`。命令输出为 JSON，参数错误退出码为 2，配置错误或迁移冲突为 1，成功为 0。帮助和版本以文本显示。

POSIX 系统新目录权限为 `0700`，新文件为 `0600`。Windows 要求私有目录和配置文件归当前用户所有。私有目录阻止从父目录继承权限，只允许当前用户和 SYSTEM 访问，子目录和文件继承该限制。

Windows 按安全标识符（SID）核对所有者和访问规则，兼容内置管理员等账户的系统缩写。已有目录或文件若归管理员组或其他账户所有，或权限过宽，命令会停止并保留原有权限。请使用创建配置的账户核对所有者和访问控制列表。

私有目录拒绝符号链接、目录联接和多重硬链接。初始化配置或迁移凭据时，先在同一目录排他创建临时文件。Windows 在创建时显式指定当前用户为文件所有者，文件继承私有目录的访问限制，即使系统默认所有者是管理员组也如此。核验所有者和权限后才写入内容。写入完成后原子发布，若目标已存在则保留原文件，操作失败时清理本次创建的临时文件。

## 基础功能与可选扩展

文献检索和本地笔记管理可以独立使用。无需安装 Zotero、Obsidian 或 gbrain，也无需配置 WebDAV 和摘要服务。

- `search` 使用检索来源的设置和凭据。只填了 WebDAV 地址或还没配好摘要服务时，仍可检索。万方和 Semantic Scholar 分别需要 `WFDATA_APP_KEY` 和 `SEMANTIC_SCHOLAR_API_KEY`。显式选择 `--source arxiv` 无需密钥。
- `manage init`、`write`、`query`、`list`、`get`、`filter`、`validate`、`lint` 和 `stats` 按配置的 wiki 路径在本机操作。未配置扩展时，命令不会自动切换资料库。
- 基础命令跳过未启用扩展的偏好取值检查。使用扩展命令或执行 `config status`、`config migrate` 时会完整校验服务设置，包括地址、凭据来源和 WebDAV 必填项。排查配置问题时可以先运行 `researcher config status`。

CLI 与 MCP 共用这些规则。所有命令都检查配置文件路径和访问权限。显式环境文件缺失、用户 JSON 格式错误、出现未知或重复字段、在 JSON 中填写密钥或服务地址，都会阻止执行。未启用的扩展凭据也会从输出中脱敏。

## 选择配置源

1. 进程环境变量优先。显式空值也会阻止从低优先级配置补回凭据。
2. 通过 `RESEARCHER_ENV` 选择一个绝对路径或以 `~/` 开头的私有文件。显式文件缺失或无效会报错。该文件独立使用，不读取其他环境文件。
3. 未指定文件时优先使用 `~/.researcher/.env`。该文件存在时即使为空，也不补读旧凭据。只有文件不存在时才兼容读取 `~/.agents/skills/researcher/.env` 与 `~/.codex/.env`，前者优先。
4. 非敏感设置依次读取 `~/.researcher/config.json` 和包内默认配置。源码对应 [src/config.json](../src/config.json)。配置不从当前工作目录自动发现。读取私有文件不会把其中的值写回进程环境。

私有文件采用 UTF-8，每行一个 `名称=值`，可用成对引号包围值。空行和以 `#` 起始的行会忽略，不执行脚本、不展开变量。请直接编辑受限文件或由进程注入私有值，避免将凭据写入命令行或日志。

## 非敏感设置

检索条数、请求间隔、通信超时、服务地址与默认目录以包内 `config.json` 为准。业务模块只使用这组默认值，用户配置仅可覆盖下表中允许的项目。检索服务的固定接口和凭据发送范围不接受用户配置覆盖。

宿主启动 MCP 时可能只转发部分进程变量。若使用自定义 wiki，请将 `manage.wiki_root` 写入 `~/.researcher/config.json`，再对照 CLI 的 `manage stats` 与 MCP 的 `wiki_stats` 确认目标一致。默认路径无需另设。

`config.json` 是 JSON 对象，可只填希望覆盖的项。例如将个人资料库放在主目录的 `papers` 目录下，修改摘要超时。

```json
{
  "manage": {"wiki_root": "~/papers"},
  "summarize": {"timeout": 90}
}
```

| 设置 | 允许的环境变量 |
|---|---|
| `manage.wiki_root`，绝对路径或以 `~/` 开头的路径，默认 `~/.agents/wiki` | `WIKI_ROOT` |
| `manage.validation.forbidden_root_items`，仅可填写根目录下的单个文件名或目录名 | `VALIDATION_FORBIDDEN_ROOT_ITEMS` |
| `manage.zotero.library_type`、`pull_excluded_parent_titles` | `ZOTERO_LIBRARY_TYPE`、`ZOTERO_PULL_EXCLUDED_PARENT_TITLES` |
| `search.arxiv.request_interval` | `ARXIV_REQUEST_INTERVAL` |
| `search.semantic_scholar.fields`、`request_interval` | `SEMANTIC_SCHOLAR_FIELDS`、`SEMANTIC_SCHOLAR_REQUEST_INTERVAL` |
| `search.wanfang.collections`、`vector_collections`、`timeout`、`rows` | 仅配置文件 |
| `summarize.model`、`max_tokens`、`thinking_enabled` | 仅配置文件 |
| `summarize.timeout` | `SUMMARIZE_TIMEOUT` |

环境变量中的列表以逗号分隔。摘要模型始终由配置文件决定。未知字段、重复键、密钥、密码和服务地址不能写入用户 JSON。Zotero API 仅允许 `https://api.zotero.org`。自定义摘要地址 `SUMMARIZE_API_BASE` 和 WebDAV 目录必须使用 HTTPS，不能包含登录信息、查询或片段。为防止凭据被转发到其他目的地，使用自定义摘要地址时将地址和密钥放在同一来源。WebDAV 地址、用户名和密码也要一起提供。

## 从旧安装迁移

```sh
researcher config migrate
researcher config migrate --yes
researcher config status
```

先检查预览中的来源、目标、字段名和冲突。迁移使用两个旧环境文件，设置了 `RESEARCHER_ENV` 时只检查指定文件。迁移不保存进程注入的值。只复制下面八项中已有的非空值，原文件保留。

| 服务 | 字段 |
|---|---|
| 万方 | `WFDATA_APP_KEY` |
| Semantic Scholar | `SEMANTIC_SCHOLAR_API_KEY` |
| 摘要 | `SUMMARIZE_API_KEY` |
| Zotero | `ZOTERO_USER_ID`、`ZOTERO_API_KEY` |
| WebDAV | `RESEARCHER_WEBDAV_URL`、`RESEARCHER_WEBDAV_USER`、`RESEARCHER_WEBDAV_PASSWORD` |

同名同值只迁移一次。若来源之间的值不同（包括空值与非空值并存），或已有目标文件缺少待迁移项，命令会停止并保留原有内容。确认后仅在存在可迁移字段且目标不存在时创建 `~/.researcher/.env`。

迁移会检查移除旧配置后使用的服务和写入位置。遇到以下情况，预览和写入都会停止。

- 如果旧文件的 `ZOTERO_LIBRARY_TYPE` 与新配置不同，请先在用户 `config.json` 中将 `manage.zotero.library_type` 设为对应的 `users` 或 `groups`。
- 如果旧文件的 `WIKI_ROOT` 指向自定义资料库，请先在用户 `config.json` 中设置相同的 `manage.wiki_root`。
- 如果旧文件指定自定义摘要地址和密钥，请继续通过 `RESEARCHER_ENV` 显式指定原私有文件，避免只复制密钥后更换服务。

调整后重新预览。其他非敏感偏好按上表单独设置。迁移后可通过 `RESEARCHER_ENV` 显式指定保留的旧文件回退，重新运行 `config status` 检查实际来源。
