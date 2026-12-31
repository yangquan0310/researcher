# Researcher 基础功能与扩展解耦 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让本地笔记、文献解析和独立检索在缺少可选服务时照常工作，拆开管理与摘要大文件，保持用户可见行为。

**Architecture:** CLI 与 MCP 复用 `main.execute`。`search`、`reading`、`wiki` 负责基础工作，`extensions` 在需要时组合本地能力与外部服务。各步骤使用同一份代码、测试与发布清单，按依赖顺序迁移。

**Tech Stack:** Python 3.11 / 3.12、PyYAML、pypdf、pdfplumber、pypdfium2、可选 Tesseract、MCP stdio、pytest、Hatchling、uv。

**Spec:** [已确认的架构与验收边界](../specs/2026-12-31-researcher-refactor.md) · [任务登记与签收](../../PLANS.md) · [工程规则](../../../AGENTS.md) · [安全要求](../../../SECURITY.md)

## Global Constraints

- 行为基线 `8d90789`，Python `>=3.11`。保持 `researcher-workbench`、可选 `[mcp]` 和两个控制台入口，不增加运行依赖。
- 保留 `search`、`manage`、`config` 的全部参数、退出码、JSON `schema_version` 和 11 个只读 MCP 工具。各命令沿用各自的预览、确认和落盘条件。
- 基础模块不得导入扩展。检索按所选服务授权，指定 arXiv 无需密钥。保留 `~/.researcher/`、配置优先级、权限校验和脱敏。
- 只在隔离测试环境使用虚构数据。禁止外网业务请求、真实写入、读取个人配置或将用户内容放入包。不要将 API 拒绝或计费错误变成重发。
- 同一仓库分别构建 Python wheel、插件 ZIP。无新命令、角色、注册框架、空壳、旧导入转发层或写作模块。写作、Obsidian 和 gbrain 保持现有 Skill 方式。
- 用户指定多代理执行。每个任务从已验收的 `alpha` 建独立分支和工作树，按任务做需求核查、代码核查与签收。仅本地 `beta`，禁止推送、发布、修改 `main` 或覆盖用户安装。

## Review Focus

1. 选区外的嵌套来源页重复绑定同一条目时，属性同步必须在联网前拒绝，见 T6。
2. 未配置扩展或扩展配置不完整时，本地工作与显式 arXiv 检索仍能运行，见 T1、T4。
3. PDF 含损坏字形或可用伴随文本时，不得错选摘要、提前 OCR 或发送损坏内容，见 T2、T3、T8。
4. 跨源重定向、下载内容不合格或附件包上传中断时，不泄露认证信息、不损坏原件，见 T7。
5. 源码和个人库都可能包含 `wiki` 路径段。只允许清单中的代码和模板通过，在安装后可初始化，见 T4、T9。

---

## 文件分工与执行约定

路径相对仓库根。下文 `R/` 代表 `src/researcher/`，命令使用真实路径。文件的最终归属见[设计表](../specs/2026-12-31-researcher-refactor.md#代码归属)。新包同时创建 `__init__.py`，包入口不主动加载子模块。每项任务随增删的 `.py` 文件同步 `tools/release-files.json` 的 `python` 清单。遇到历史私有方法，迁移调用者和测试补丁，不复制代码或保留空转发。

| 批次 | 写入范围 | 输入与顺序 |
|---|---|---|
| T1 | 契约测试、架构约束、说明 | 用户审定计划，P0 合入 `alpha` |
| T2、T3 | `R/reading/`、原摘要模块、文档解析测试 | 先提取纯函数，再迁移版面和文件访问 |
| T4 | `R/wiki/`、本地路由、模板、公开检查及打包工具 | 避免与 Zotero 同改原 `manager.py` |
| T5、T6 | `R/extensions/zotero/`、原管理模块及关联调用者 | 先建立客户端与条目读写，再迁移绑定及属性对齐 |
| T7 | `R/download.py`、WebDAV、附件、相关路由 | 复用 T5 的客户端，移除旧 `manage/` |
| T8 | `R/extensions/summarize.py`、`deepseek.py`、旧摘要导入 | 复用 T2–T6，移除旧 `summarize/` |
| T9 | 分发版本、文档、安装验收 | 全部前置通过，协调人完成独立复核和本地 beta 验收 |

相邻步骤共享源码或清单，写入串行，下一项只读准备可并行。完整的调用方清单由 `git grep -nE 'researcher[.](manage|summarize|utils)|from researcher import .*utils' -- src test tools` 给出。每一步同步迁移该步移出的符号、模拟对象和断言，修改范围限命中该符号的文件及任务所列文件。协调人先读取 [PLANS.md](../../PLANS.md) 登记的分支，检查 `git status --short --branch`、`git worktree list --porcelain`、`git check-ignore .worktree/` 和 `git rev-parse alpha`，指定 `git worktree add -b <分支> .worktree/<目录名> alpha`。执行者核对新树 `git rev-parse HEAD` 等于签收的完整提交。输入变化时重验受影响任务。

每棵工作树使用独立环境。以下 PowerShell 在该树根目录执行，先确认环境路径未绑定其他工作树。使用已有锁定依赖缓存。

```powershell
$env:UV_NO_ENV_FILE = "1"
$env:PYTHONUTF8 = "1"
$env:PYTHONDONTWRITEBYTECODE = "1"
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = "1"
$env:RESEARCHER_PACKAGE_ROOT = $null
$env:UV_PROJECT_ENVIRONMENT = Join-Path $env:TEMP ("researcher-" + [guid]::NewGuid().ToString("N"))
uv --no-config --offline sync --locked --extra mcp --group dev --no-install-project --python 3.12
```

**每项任务的提交步骤**。每个测试先单独运行，核实预期失败点，修复后运行该任务列出的测试。为便于复制，例子省略常规 import，已指明所需模块和夹具。提交前用 `git diff --check` 验证，检查 `git status --short` 仅含本任务文件。仅在无其他改动的独立树中暂存分配给本项的文件。下列命令逐条成功后才提交。每次新增或移除模块都要在同一提交更新清单。

```powershell
git add -- src/researcher test tools/release-files.json
git diff --cached --check
git diff --cached --stat
uv --no-config --offline run --no-sync python tools/check_public.py
uv --no-config --offline run --no-sync python -m pytest -q -p no:cacheprovider test
```

初始实测为 898 项、36 个子测试通过。后续要求全量通过、无意外跳过、不降低原断言覆盖。每步的额外暂存命令放在上述公共步骤之前。双重核查通过后，由协调人在主工作区切换至 `alpha` 并用 `git merge --no-ff <分支>` 合并，冲突仅在集成阶段处理。复验、登记、归档后，确认 `git merge-base --is-ancestor <分支> alpha` 成功且该工作树干净，仅回收本轮对应工作树和已合并分支，清理后在 `alpha` 再跑上述两条验证命令。

### Task 1: 固定入口、依赖方向和已有行为

**Files:**
- Create: `test/test_architecture.py`。
- Modify: `AGENTS.md`、`docs/roadmap.md`、`README.md`。先说明分层与迁移目标，真实路径随对应实现更新。
- Test: `test/test_cli_configuration.py`、`test/test_cli_envelopes.py`、`test/test_mcp_server.py`、`test/test_mcp_stdio.py`、`test/test_wanfang_search.py`。

**Interfaces:**
- Consumes: `researcher.main.build_parser() -> argparse.ArgumentParser`、`execute(argv: list[str], cfg=None) -> tuple[int, dict]`、`researcher.mcp_tools.TOOLS`。
- Produces: 测试辅助函数 `forbidden_imports(source: str, package: str) -> set[str]`，返回相对导入解析后的禁用依赖根名。

- [ ] **Step 1** 在新测试模块先写以下用例。`from . import local` 等本包导入必须通过。另用 `argparse` 的子命令集合核对 `search`、`config` 的 `status/init/migrate` 以及 T4 至 T8 覆盖的 25 条 `manage` 命令，逐名比对 `TOOLS` 和现有 MCP 测试的预期映射。

```python
def test_dependency_guard_resolves_relative_imports():
    assert forbidden_imports("from ..extensions import webdav", "researcher.wiki") == {"researcher.extensions"}
    assert forbidden_imports("import researcher.mcp_server", "researcher.reading") == {"researcher.mcp_server"}
    assert forbidden_imports("from . import local", "researcher.search") == set()
```

- [ ] **Step 2** 运行 `uv run --no-sync python -m pytest -q test/test_architecture.py`，预期缺少 `forbidden_imports`。
- [ ] **Step 3** 用标准库 `ast.walk` 与 `importlib.util.resolve_name` 检查 `Import`、`ImportFrom`，含函数内导入。对已存在的 `search/`、`reading/`、`wiki/` 逐文件检查禁用根 `researcher.extensions`、`researcher.manage`、`researcher.summarize`、`researcher.main`、`researcher.mcp_server`、`researcher.mcp_tools`。扩展同样禁止反向导入三个入口。每个新目录由所属任务增加真实导入测试，不能靠空遍历过关。
- [ ] **Step 4** 运行 `uv run --no-sync python -m pytest -q test/test_architecture.py test/test_cli_configuration.py test/test_cli_envelopes.py test/test_mcp_server.py test/test_mcp_stdio.py test/test_wanfang_search.py`。预期全部通过，显式 arXiv 仅请求一次、不发认证头，万方缺凭据不发送请求。
- [ ] **Step 5** 额外暂存 `git add -- AGENTS.md docs/roadmap.md README.md`。完成公共检查，`git commit -m "固定基础模块依赖方向与 CLI 和 MCP 契约"`。

### Task 2: 先分离摘要质量、文本和 XML

**Files:**
- Create: `R/reading/{__init__,quality,abstract,text,xml}.py`、`test/test_reading.py`。
- Modify: `R/summarize/summarizer.py`，以及 `test/test_summarizer_ocr_corruption.py`、`test/test_summarizer_xml_abstract.py`、`test/test_deprecated_source_ids.py` 和 `test/test_summarizer_pdf_abstract.py` 中对应的私有调用。
- Test: 上述用例和 `test/test_summarizer_abstract_ui_truncation.py`。

**Interfaces:**
- Consumes: 既有摘要样本和已校验的本地 `Path`，不依赖 `Summarizer` 或用户配置。
- Produces: `quality.abstract_appears_ocr_corrupted(text: str) -> bool`、`abstract.abstract_section(text: str) -> str | None`、`abstract.select_pdf_abstract_candidate_pair(text_candidate: str | None, layout_candidate: str | None) -> str | None`。
- Produces: `text.text_file_abstract(text_path: Path, raw_path: str, titles: list[str], allow_unlabelled: bool = True)` 和 `xml.xml_file_abstract(xml_path: Path, raw_path: str)` 均返回 `dict[str, str | None]`。

- [ ] **Step 1** 在 `test/test_reading.py` 写入候选比较，直接从 T2 模块导入函数。在原 XML 用例中令 `_parse` 直接调 `xml_file_abstract`，保留 BioC、JATS、DTD 与大小限制断言。

```python
def test_clean_layout_wins():
    dirty = "Across 2 studies (N/H1100523 and N/H1100556), findings consistently showed that future time perspective was associated with impatience."
    clean = dirty.replace("/H11005", "=")
    assert abstract_appears_ocr_corrupted(dirty)
    assert not abstract_appears_ocr_corrupted(clean)
    assert select_pdf_abstract_candidate_pair(dirty, clean) == clean
```

- [ ] **Step 2** 运行 `uv run --no-sync python -m pytest -q test/test_reading.py`，预期找不到 `researcher.reading`。
- [ ] **Step 3** 从原摘要类提取截断、占位、OCR 损坏、孤立字母、字形修复和评分至 `quality.py`。标题和结构化段落边界、候选选择移至 `abstract.py`。公共姓名粒子表只定义一次，供版面识别及模型语言检查使用。
- [ ] **Step 4** 迁移 TXT 和 XML 解析，TXT 最多读取 1,000,000 字节，XML 以 10 MiB 加 1 字节探测超限。保留外部 DTD 不加载、危险实体拒绝和成功时 `abstract/path/source_type/error`、失败时 `error_code`。将旧摘要类及测试切到真实定义与查找点。
- [ ] **Step 5** 运行 `uv run --no-sync python -m pytest -q test/test_reading.py test/test_summarizer_xml_abstract.py test/test_summarizer_ocr_corruption.py test/test_summarizer_abstract_ui_truncation.py test/test_deprecated_source_ids.py`，预期通过，独立提取不构造摘要服务对象。
- [ ] **Step 6** 完成公共检查，`git commit -m "分离摘要质量判定与本地文本和 XML 解析"`。

### Task 3: 分离 PDF 提取与版面判断

**Files:**
- Create: `R/reading/pdf.py`、`R/reading/layout.py`。
- Modify: `R/reading/abstract.py`、`R/summarize/summarizer.py`、`test/test_reading.py`、`test/test_summarizer_pdf_abstract.py`、`test/test_summarizer_ocr_corruption.py`、`test/test_deprecated_source_ids.py`。
- Test: 上述测试和 `test/test_service_safety.py`。

**Interfaces:**
- Consumes: T2 的候选比较、质量检查和文本函数。
- Produces: `pdf.extract_pdf(pdf_path: str, ocr: bool = False, max_pages: int | None = None) -> dict`、`layout.pdf_column_abstract(page) -> str | None`、`abstract.select_pdf_page_abstract(text_pages: list[str], layout_pages: list[str], column_abstracts: list[str | None]) -> str | None`。

- [ ] **Step 1** 在 `test/test_reading.py` 增加缺失文件断言，原 `test_bound_pdf_falls_back_to_source_fulltext_txt_before_ocr` 保留 `source_type == "text"`、`path == "raw/test-zotero-fulltext.txt"`、PDF 提取恰好一次。

```python
def test_missing_pdf_is_a_local_error(tmp_path):
    from researcher.reading.pdf import extract_pdf
    path = str(tmp_path / "未下载.pdf")
    assert extract_pdf(path) == {"success": False, "error": f"PDF not found: {path}"}
```

- [ ] **Step 2** 运行 `uv run --no-sync python -m pytest -q test/test_reading.py::test_missing_pdf_is_a_local_error`，预期缺少 `reading.pdf`。
- [ ] **Step 3** 将页面文本、列裁切、页码限制、OCR 资源释放分别迁入 `pdf.py`、`layout.py`。无标签首段函数拆出标题候选、作者行剔除、正文截止三步。保留 `pdfplumber_page_texts` 为页选择的第二实参，禁止交换成 `layout_page_texts`。
- [ ] **Step 4** 绑定查找和伴随文件定位留在摘要编排。先查页面候选、无标签及续页，再按需查伴随 TXT，最后才按已有条件 OCR。PDF 打开失败时只试伴随 TXT。将 `re.findall`、PDF 读取等替身移到实际调用处。
- [ ] **Step 5** 运行 `uv run --no-sync python -m pytest -q test/test_reading.py test/test_summarizer_pdf_abstract.py test/test_summarizer_ocr_corruption.py test/test_deprecated_source_ids.py test/test_service_safety.py`。预期跨页、双栏、中英文、跳过不必要 OCR、损坏回退和路径拒绝均通过。
- [ ] **Step 6** 完成公共检查，`git commit -m "将 PDF 和版面解析独立于 Zotero 与模型服务"`。

### Task 4: 本地 Wiki、指南与发布安全

**Files:**
- Create: `R/wiki/{__init__,initialize,notes,query,validation,frontmatter}.py`、`test/test_wiki_isolation.py`。
- Move: `R/manage/wiki-guide.md` → `R/wiki/wiki-guide.md`，内容逐字节保持一致。
- Modify: `R/main.py`、`R/manage/manager.py`、`R/paths.py`、`tools/check_public.py`、`tools/release_common.py`、`tools/smoke_installed.py`、`pyproject.toml`、`docs/cli.md`、`AGENTS.md`、`README.md`、`docs/roadmap.md`。
- Test: `test/test_release.py`、`test/test_wiki_init.py`、`test/test_local_notes.py`、`test/test_lint_schema_subset.py`、`test/test_cli_configuration.py`、`test/test_cli_envelopes.py`、`test/test_service_safety.py`。

**Interfaces:**
- Consumes: `main.execute`、`paths.checked_wiki_root`、`wiki_path`、`create_new_file`、`wiki_files` 和 `_redaction.redact_note_blocks`。
- Produces: `initialize.init(root: Path, *, yes: bool = False, forbidden: tuple[str, ...] = ()) -> dict`、`notes.write(root: Path, name: str, content: str, *, yes: bool = False) -> dict`、`query.query_notes(root: Path, *, path: str | None, keyword: str | None, limit: int | None) -> dict`。
- Produces: `query.list_sources(root: Path) -> list[dict]`、`query.get(root: Path, source_id: str) -> dict`、`query.filter_sources(root: Path, conditions: dict) -> list[dict]`、`query.stats(root: Path) -> dict`、`validation.lint(root: Path, paths: list[str] | None = None) -> dict`、`validation.validate(root: Path, source_wiki: str | None = None, *, forbidden: tuple[str, ...] = ()) -> dict`、`frontmatter.frontmatter(content: str) -> tuple[dict, str]`。
- Produces: `notes.atomic_write(root: Path, path: Path, content: str) -> None` 只用于已获准的来源页替换。`paths.wiki_root(cfg: dict) -> Path` 沿用已有解析规则。

- [ ] **Step 1** 在 `test/test_release.py` 写以下测试，`check_bytes` 新签名 `check_bytes(name: str, data: bytes, *, wiki_files: frozenset[str] = frozenset()) -> list[str]` 限定可例外的精确成员。对 `src/researcher/wiki`、`researcher/wiki` 两种前缀分别执行。

```python
@pytest.mark.parametrize("prefix", ["src/researcher/wiki", "researcher/wiki"])
def test_wiki_package_only(prefix):
    src = f"{prefix}/notes.py"
    allowed = frozenset({src, f"{prefix}/wiki-guide.md"})
    assert not check_bytes(src, b"pass", wiki_files=allowed)
    assert not check_bytes(f"{prefix}/wiki-guide.md", b"# Guide", wiki_files=allowed)
    assert check_bytes(src, b"pass")
    for name in ("wiki/sources/x.md", f"{prefix}/note.md", f"{prefix}/private.py", f"{prefix}/.env"):
        assert check_bytes(name, b"x", wiki_files=allowed)
    assert check_bytes(src, b"\0", wiki_files=allowed)
```

- [ ] **Step 2** 在 `test/test_wiki_isolation.py` 的 `test_local_commands_never_import_extensions` 中，用全新 Python 子进程阻断 `researcher.extensions`、旧 `researcher.manage`、旧 `researcher.summarize` 和网络连接。使用临时 HOME、USERPROFILE、空 RESEARCHER_ENV、WIKI_ROOT，显式从当前树的 `src` 导入。在原 `test_local_notes.py` 的 `wiki` 夹具下再测保留绑定。

```python
def test_bound_note_stays_local(wiki):
    src = page(zotero_item_key="ABCD1234", zotero_type="paper")
    run("write", "--path", "sources/a.md", "--content", src, "--yes")
    assert run("get", "--source-id", "source.local")["source"]["frontmatter"]["zotero_item_key"] == "ABCD1234"
    assert (wiki / "sources/a.md").read_text(encoding="utf-8") == src
```

- [ ] **Step 3** 运行 `uv run --no-sync python -m pytest -q test/test_wiki_isolation.py test/test_release.py::test_wiki_package_only`，预期旧管理器导入被阻断及新参数未定义。
- [ ] **Step 4** 先更新指南引用和源码归属。由 Git 索引内 `tools/release-files.json` 的 `python` 条目和包数据映射导出精确许可路径。将原 `PACKAGE_DATA` 映射放入同一清单的 `data`，两处复用。索引限定 `src/researcher/wiki/`，仅 `check_wheel` 经 `read_files(archive: bytes, expected: set[str] | frozenset[str], *, wiki_files: frozenset[str] = frozenset()) -> dict[str, bytes]` 传入 `researcher/wiki/` 的对应路径。只允许直属登记的 `.py` 和唯一指南，路径、链接、内容和密钥检查照常执行。插件 ZIP 和普通调用保持默认拒绝。用 `tools.build_release.archive` 创建内存归档，分别断言 `read_files` 在未给许可时拒绝、仅给 wheel 清单时允许对应成员。更新 sdist、安装测试、指南定位和测试替身。
- [ ] **Step 5** 拆出 Wiki 函数，`main.cmd_manage` 的 `init/write/query/validate/lint/list/get/filter/stats` 直接调用本地模块。预览、排他写入、严格 YAML、重复 ID、脱敏和 `--strict` 保持原行为。闲置扩展配置不得进入本地对象。旧扩展在迁移中直接调用这些函数，`query` 命令使用 `query_notes`。`PAGE_TYPES` 仅由 `wiki/validation.py` 定义。保持空配置的默认禁用目录取自 `src/config.json`。将 `utils.py` 中路径与 YAML 实现迁到上述归属，配置调用改从 `configuration.py` 导入，逐个更新 `test/test_env_config.py`、`test/test_cli_configuration.py`、`test/test_wanfang_search.py` 及清点出的其他导入后移除 `R/utils.py`。将原 `WikiSourceManager` 的配置拦截测试改为在 `cmd_manage` 检查过滤后的配置，在 `wiki.query.stats` 检查收到的唯一参数为本地根路径，保留结果脱敏断言。
- [ ] **Step 6** 用临时库逐条调用上述九条命令，空库断言 `pending == 12`，确认后 `created == 12`，复跑 `created == 0`。加入一篇来源后 `total_sources == 1`。断言 `wiki_stats/validate_wiki/lint_wiki/get_source` 都返回 `success == True`，在子进程退出时断言没有加载扩展。运行 `uv run --no-sync python -m pytest -q test/test_wiki_isolation.py test/test_local_notes.py test/test_wiki_init.py test/test_lint_schema_subset.py test/test_release.py test/test_cli_configuration.py test/test_service_safety.py`，预期通过。
- [ ] **Step 7** 额外暂存 `git add -- AGENTS.md README.md docs/cli.md docs/roadmap.md pyproject.toml tools/check_public.py tools/release_common.py tools/smoke_installed.py`。完成公共检查，`git commit -m "隔离本地 Wiki 操作并精确验证包内指南与源码"`。

### Task 5: 分离 Zotero 客户端、条目读取与笔记转换

**Files:**
- Create: `R/extensions/__init__.py`、`R/extensions/zotero/{__init__,client,items,notes}.py`、`test/test_zotero_client.py`。
- Modify: `R/manage/manager.py`、`R/manage/interoperability.py`、`R/manage/property_sync.py`、`R/main.py`、`R/summarize/summarizer.py`，把 Zotero 专用的 URL 校验从 `R/transport.py` 一并迁走，更新 `R/manage/attachments.py` 的引用。
- Test: `test/test_zotero_inventory_top.py`、`test/test_zotero_create_response.py`、`test/test_item_property_sync.py`、`test/test_service_safety.py`、`test/test_researcher_audit_regressions.py`、`test/test_deprecated_source_ids.py`。

**Interfaces:**
- Consumes: T4 的本地路径、查询与写入函数，`transport.open_service` 与 `ServiceConfigurationError`。
- Produces: `client.ZoteroClient(zotero_cfg: dict)`，`request(method: str, path: str, payload=None, *, version=None, root: bool = False, raw: bool = False)` 维持 JSON 或原始响应类型。保留客户端 `zotero_web_get` 等原 Web 方法签名，全部归属该客户端。
- Produces: `items.ZoteroItems(root: Path, client: ZoteroClient)`，方法 `zotero_item(item_key: str, strict: bool = False) -> dict | None`、`zotero_inventory(collection_key: str | None = None) -> tuple[list[dict], dict]`、`pdf(item_key: str) -> dict | None`、`add(item_key: str, slug: str | None = None, title: str | None = None, note_title: str | None = None, fulltext: bool = True, overwrite: bool = False, dry_run: bool = False) -> dict`。

- [ ] **Step 1** 新测试使用 `unittest.mock.Mock`，区分条目确实不存在与远端失败。

```python
def test_strict_lookup_only_treats_404_as_absent(tmp_path):
    from researcher.extensions.zotero.items import ZoteroItems
    client = Mock()
    items = ZoteroItems(tmp_path, client)
    client.zotero_web_get.side_effect = RuntimeError("Zotero Web API GET failed: HTTP 404: missing")
    assert items.zotero_item("ABCD1234", strict=True) is None
    client.zotero_web_get.side_effect = RuntimeError("unavailable")
    with pytest.raises(RuntimeError, match="unavailable"):
        items.zotero_item("ABCD1234", strict=True)
```

- [ ] **Step 2** 运行 `uv run --no-sync python -m pytest -q test/test_zotero_client.py`，预期缺少 `extensions.zotero`。
- [ ] **Step 3** 抽取认证、请求、版本头与分页。保留官方目标地址校验、严格读取错误、分页顶层过滤和现有创建响应解析。`items.py` 负责题录与来源页生成，`notes.py` 负责 HTML 和 Markdown 转换、已有内部 `pull_note/push_note` 行为。
- [ ] **Step 4** `add` 直接调用条目服务。摘要类同步改用 `ZoteroItems` 获取题录与 PDF、用 T4 查询来源，移除对旧管理器的实例化。同步调整测试调用点，保留 `add`、普通笔记与属性同步各自的写入语义。
- [ ] **Step 5** 运行 `uv run --no-sync python -m pytest -q test/test_zotero_client.py test/test_zotero_inventory_top.py test/test_zotero_create_response.py test/test_item_property_sync.py test/test_service_safety.py test/test_researcher_audit_regressions.py test/test_deprecated_source_ids.py`。预期全部通过。
- [ ] **Step 6** 完成公共检查，`git commit -m "独立 Zotero 客户端并迁移条目和笔记操作"`。

### Task 6: 绑定审计、条目操作和属性同步

**Files:**
- Create: `R/extensions/zotero/{bindings,property_sync}.py`。修改同目录 `items.py`、`R/main.py`。
- Retire: `R/manage/{interoperability,property_sync,manager}.py`，同步移除旧 `R/manage/__init__.py` 的失效导入，T7 移除剩余包。
- Test: `test/test_item_property_sync.py`、`test/test_audit_scope.py`、`test/test_manage_remove.py`、`test/test_publish_frontmatter_order.py`、`test/test_zotero_{duplicate,merge,publish_pages,attachment_detach,attachment_reparent}.py`、`test/test_researcher_audit_regressions.py`。

**Interfaces:**
- Consumes: `ZoteroItems(root, client)` 和 T4 的本地读取、路径及原子更新。
- Produces: `bindings.Bindings(items: ZoteroItems).binding_sources() -> list[dict]`、`property_sync.ItemPropertySync(bindings: Bindings)`，`pull(source_file: str | None = None, item_key: str | None = None, dry_run: bool = True, yes: bool = False) -> dict`，`push` 在同一参数表后追加 `clear_fields: list[str] | None = None, replace_issn: bool = False`，返回 `dict`。

- [ ] **Step 1** 在 `ItemPropertySyncTests` 使用现有 `self.source`。令 `self.sync` 为新同步对象，`self.client` 为其实际使用的模拟客户端。

```python
def test_nested_duplicate_blocks_both_directions(self):
    duplicate = self.source.parent / "nested" / "copy.md"
    duplicate.parent.mkdir()
    original = self.source.read_bytes()
    duplicate.write_bytes(original)
    for operation in (self.sync.pull, self.sync.push):
        result = operation(source_file="sources/example.md", yes=True, dry_run=False)
        self.assertEqual(result["errors"][0]["code"], "source-binding-not-unique")
    self.client.zotero_web_get.assert_not_called()
    self.client.zotero_web_patch.assert_not_called()
    self.assertEqual(self.source.read_bytes(), original)
```

- [ ] **Step 2** 运行 `uv run --no-sync python -m pytest -q test/test_item_property_sync.py -k nested_duplicate`，预期新绑定接口未就绪。
- [ ] **Step 3** 迁移 `audit/backfill/bind/refresh/tag` 到绑定服务，`remove/merge/publish/reparent/detach` 的条目操作由 `items.py` 执行，绑定查找和本地标签核对由 `bindings.py` 提供。保留递归绑定扫描与普通来源列表的差异、不同清洗函数对空值的语义、标识符冲突和审计范围。
- [ ] **Step 4** 接入 `pull/push`，只写唯一绑定对象的映射字段。保留正文、类型、多 ISSN、作者和未声明字段保护。PATCH 带原版本并 GET 回读。删除旧管理器前按实际使用者迁移所有剩余导入与模拟对象。
- [ ] **Step 5** 运行 `uv run --no-sync python -m pytest -q test -k "zotero or audit or property_sync or manage_remove or publish or mcp"`。预期重复绑定零请求，强制覆盖未授权时拒绝，成功同步正文不变，MCP 预览无写入。
- [ ] **Step 6** 完成公共检查，`git commit -m "分离条目绑定与属性同步并保护递归唯一性"`。

### Task 7: 普通下载、WebDAV 和 Zotero 附件

**Files:**
- Create: `R/download.py`、`R/extensions/webdav.py`、`R/extensions/zotero/attachments.py`、`test/test_download_boundary.py`。
- Modify: `R/main.py`、`R/_settings.py`、`R/configuration.py`。迁完后移除 `R/manage/{attachments,__init__}.py`。
- Test: `test/test_service_safety.py`、`test/test_download_expected_title.py`、`test/test_researcher_audit_regressions.py`、`test/test_cli_configuration.py`。

**Interfaces:**
- Consumes: T5 客户端、`paths.local_input`、`wiki_path`、`transport.public_url`。
- Produces: `download.validated_referer(remote_url: str, referer: str | None) -> tuple[str | None, str | None]`、`download.download_url(root: Path, remote_url: str, target_path: str, *, timeout: int, opener=None, referer: str | None = None, expected_title: str | None = None) -> dict`。
- Produces: `webdav.WebDAV(webdav_cfg: dict)` 的 `get(remote_path: str) -> bytes | None`、`put(remote_path: str, content: bytes) -> None`。`attachments.ZoteroAttachments(root: Path, client: ZoteroClient, webdav: WebDAV)` 承接原附件键模式。

- [ ] **Step 1** 先测无凭据下载的同源策略。原恢复测试继续模拟写入 `.prop` 中断，断言 `success` 为假、`recovered` 为真且两个原始对象完全恢复。

```python
def test_referer_rejected_before_request():
    from researcher.download import validated_referer
    url = "https://paper.example.test/a.pdf"
    ref = "https://paper.example.test/source"
    assert validated_referer(url, ref) == (ref, None)
    value, error = validated_referer(url, "https://other.example.test/source")
    assert value is None and error
```

- [ ] **Step 2** 运行 `uv run --no-sync python -m pytest -q test/test_download_boundary.py`，预期缺少 `researcher.download`。
- [ ] **Step 3** 普通下载与附件共用限长、`raw/` 路径复检、PDF 结构与题名、XML 校验和安全保存。公开请求跨源剥离 Referer，瞬时网络失败最多重试两次。拒绝保留附件路径，失败时原文件不变。
- [ ] **Step 4** 按 `--attachment-key` 和已配置的 WebDAV 同源同目录判定是否使用专用客户端。认证请求禁重定向。保留普通上传的 `--dry-run`、附件上传即使预览也需 `--yes`、解包检查、上传回读、更新和失败恢复。只在相应任务检查服务，保留显式配置文件错误与全量 `config status` 验证。
- [ ] **Step 5** 运行 `uv run --no-sync python -m pytest -q test/test_download_boundary.py test/test_service_safety.py test/test_download_expected_title.py test/test_researcher_audit_regressions.py test/test_cli_configuration.py`，预期外部主机不接收 WebDAV 凭据，失败回滚和超限保护均通过。
- [ ] **Step 6** 完成公共检查，`git commit -m "拆分普通下载与 WebDAV 和 Zotero 附件传输"`。

### Task 8: 摘要编排、模型输出和旧导入清理

**Files:**
- Create: `R/extensions/{summarize,deepseek}.py`、`test/test_summary_boundary.py`。
- Modify: `R/main.py`、`test/test_architecture.py`。迁完后移除 `R/summarize/{__init__,summarizer}.py`。
- Test: `test/test_summarize_core_conclusion_prompt.py`、`test/test_summarize_length_retries.py`、`test/test_summarizer_{abstract_ui_truncation,content_fidelity,empty_json_retries,language_validation,ocr_corruption,pdf_abstract,terminology,xml_abstract}.py`、`test/test_deprecated_source_ids.py`、`test/test_service_safety.py`、`test/test_researcher_audit_regressions.py`。按下面的导入清点同步所有调用方。

**Interfaces:**
- Consumes: T2、T3 解析函数，T4 的本地查询，T5 的 `ZoteroItems`。
- Produces: `deepseek.parse_summary(raw: dict) -> tuple[str, list[str]]`、`deepseek.generate(abstract: str, settings: dict) -> dict` 和 `summarize.Summarizer(cfg: dict).summarize(item_key: str, abstract: str | None = None) -> dict`。

- [ ] **Step 1** 增加直接模型响应测试并接回现有损坏样本。`test_rejects_corrupted_source_abstract_without_clean_fallback` 必须断言 `abstract is None`、错误码 `source-abstract-ocr-corrupted` 和 `model.assert_not_called()`。

```python
def test_model_json_boundary():
    from researcher.extensions.deepseek import parse_summary
    response = {"choices": [{"message": {"content": '{"one_sentence_summary":" 摘要 ","key_points":[" 证据 "]}'}}]}
    assert parse_summary(response) == ("摘要", ["证据"])
    with pytest.raises(RuntimeError, match="empty JSON"):
        parse_summary({"choices": []})
```

- [ ] **Step 2** 运行 `uv run --no-sync python -m pytest -q test/test_summary_boundary.py`，预期缺少 `extensions.deepseek`。
- [ ] **Step 3** 提取模型请求、空响应重试、压缩、语言和证据校验。在 `deepseek.py` 用独立函数区分请求、解析、事实检查、修正，保留 80 个非空白字符硬上限和原重试次数。禁止截断伪造合格摘要。
- [ ] **Step 4** `summarize.py` 只组织题录、唯一绑定、证据来源和结果。显式摘要优先。有效 Zotero 摘要不超过 180 字且不超过 2 句时，仅在绑定来源至少 160 字、长度至少翻倍并多出至少两句时替换。保留截断、乱码及无实质内容判定。原有 XML 用例继续断言 `abstract_source == "source_xml_abstract"` 与 `abstract_evidence_path == "raw/papers/article.xml"`。
- [ ] **Step 5** 用 `git grep -n -E 'researcher[.](manage|summarize|utils)|from researcher import .*utils' -- src test tools` 清点调用、字符串补丁和测试替身。更新后只允许针对旧名称的禁止性测试。不得为保留旧测试入口引入转发。架构测试显式要求三个基础目录存在，且两个退役目录不再含源码。
- [ ] **Step 6** 运行 `uv run --no-sync python -m pytest -q test -k "summary or summariz or abstract or architecture or service_safety or deprecated_source_ids"`。预期全部通过，隔离进程能在禁止扩展导入的情况下解析 T2、T3 的文档样本。
- [ ] **Step 7** 完成公共检查，`git commit -m "分离模型输出检查与摘要证据编排并移除旧模块"`。

### Task 9: 安装、版本和交付

**Files:**
- Modify: `test/test_release.py`、`tools/smoke_installed.py`、`docs/installation.md`、`docs/researcher-distribution.md`、`plugins/researcher/plugin.json`、`plugins/researcher/.codex-plugin/plugin.json`、`plugins/researcher/skills/researcher/references/distribution.md`、`src/VERSION.json`。
- Verify: `tools/build_release.py`、`tools/verify_release.py`、`tools/smoke_codex.py`、`.github/workflows/check.yml`、`docs/PLANS.md`。不改安装机制或 CI 矩阵。

**Interfaces:**
- Consumes: 已验收的 T1–T8、Git 跟踪清单、`tools.release_common.PACKAGE_DATA`、`tools.release_common.PY_FILES`。
- Produces: 本地 `dist/0.3.0-beta.5/` 下的 `researcher_workbench-0.3.0b5-py3-none-any.whl`、`researcher-0.3.0-beta.5.zip`、`SHA256SUMS` 与可复核的验收登记。该号按当前基线顺延，若已被其他发布占用，重新登记下一可用序号，禁止覆盖。

- [ ] **Step 1** 在 `test/test_release.py` 基于现有 `release` 和 `files` 夹具检查版本来源、新结构与安装探针。保留旧版本格式测试样本。

```python
def test_refactor_delivery(files):
    version = (release.ROOT / "src/VERSION.json").read_bytes()
    from tools.smoke_installed import check_reading
    check_reading()
    assert json.loads(files["plugin.json"])["version"] == release.versions(version)[0]
    assert release.PACKAGE_DATA["src/researcher/wiki/wiki-guide.md"] == "researcher/wiki/wiki-guide.md"
    assert not any(p.startswith(("src/researcher/manage/", "src/researcher/summarize/")) for p in release.PY_FILES)
    assert not any(p.endswith((".py", ".whl", ".env")) for p in files)
```

- [ ] **Step 2** 运行 `uv run --no-sync python -m pytest -q test/test_release.py::test_refactor_delivery`，预期尚无 `check_reading`。版本和 wheel 文件名从 `src/VERSION.json` 推导并与现有双清单和安装文档测试共同验证。
- [ ] **Step 3** 在 `tools/smoke_installed.py` 定义 `check_reading() -> None` 并在两种安装的 `main` 中执行。用 `"The self2identity and char2acteristics of stu2dents were examined in this study. Results indicate meaningful differences."` 断言 T2 损坏检查为真，对 `"A valid abstract."` 为假。核对指南字节及本地笔记往返。基础安装不含 MCP。带 MCP 的安装继续核对工具发现、只读拒绝及 `wiki_stats`。
- [ ] **Step 4** 先同步版本、插件清单、插件安装指南和版本文档，`src/VERSION.json` 设为 `0.3.0-beta.5`、`beta`。检查可发现版本一致。额外暂存 `git add -- src/VERSION.json tools/smoke_installed.py docs/installation.md docs/researcher-distribution.md plugins/researcher`，执行公共检查并 `git commit -m "对齐重构后 beta 版本与隔离安装验收"`，得到源码提交 A。
- [ ] **Step 5** 将 `git rev-parse HEAD` 得到的 A 的 40 位提交号写入 `src/VERSION.json` 的 `source_commit`。只暂存此文件，执行 `git diff --cached --name-only` 和公开检查，`git commit -m "登记 beta 构建源码基线"` 得到 B。两次提交之间不运行正式构建。
- [ ] **Step 6** 在 B、合并后的 `alpha` 和清理复验后的本地 `beta` 分别执行下列验证。工作树须干净，`git diff --name-only A HEAD -- src plugins pyproject.toml tools .agents uv.lock` 只输出 `src/VERSION.json`，A 用实际提交号替换。每行均须成功。

```powershell
uv --no-config --offline run --no-sync python tools/check_public.py
uv --no-config --offline run --no-sync python -m pytest -q -p no:cacheprovider test
uv --no-config --offline run --no-sync python tools/build_release.py
uv --no-config --offline run --no-sync python tools/build_release.py
uv --no-config --offline run --no-sync python tools/verify_release.py --offline --codex
```

预期两次构建校验值相同，ZIP 仅插件内容，wheel 对应源码与指南。空白宿主识别两个 Skill、11 个只读工具，`wiki_stats` 与 CLI 得到同一篇临时来源。使用 Python 3.11、3.12 各自的隔离环境重复测试和试装，3.11 跑 `--codex`，3.12 可省略该参数。需要的第三方包若未缓存，只补齐锁文件依赖后重试。Linux 和 Windows 的实际运行证据分别登记，不能从本地一端推断另一端结果。

- [ ] **Step 7** 协调人完成分支差异与完整回归复核。先检查 B 已包含于 `alpha`，再按公共规则回收任务树。复验 `alpha` 后，仅当 `git merge-base --is-ancestor beta alpha` 成功且主工作区干净，才执行 `git switch beta` 和 `git merge --ff-only alpha`。记录实际提交、测试数量、安装结果、两份归档 SHA256 与未验证范围。若前置验收失败，冻结下游，回到对应任务修复重验。
