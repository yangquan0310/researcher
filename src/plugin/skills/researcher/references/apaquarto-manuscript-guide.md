# APA 7 manuscript mode（apaquarto-pdf）配置指南

使用 Quarto 和 apaquarto 编排 APA 手稿时可参考以下独立示例。Researcher 的检索、本地笔记和配置命令均无需安装这些排版工具。

## 1. 选择排版方式

目标期刊或学校要求 APA 手稿版式时，可采用 `apaquarto-pdf`。只需 APA 引用格式的常规文稿，可以使用基础 Quarto 和完整的 APA 7 CSL。图表位置、匿名要求和声明栏目按投稿说明核对。

## 2. 检查外部工具

在准备渲染的终端检查 Quarto 和所选 TeX 引擎是否可用。下例使用 XeLaTeX。仅在执行 R 代码块时需要 R、knitr 和示例涉及的 R 包。

```bash
quarto --version
xelatex --version
```

## 3. 项目初始化（每个新项目走一次）

### 3.1 目录结构

```
项目根/
└── manuscripts/
    ├── _quarto.yml                ← Quarto 项目配置（必须）
    ├── _extensions/               ← 存放安装的扩展
    ├── Manuscript.qmd             ← 正文（带 YAML 头）
    ├── references.bib             ← 参考文献库
    └── figures/                   ← 图片
        ├── image1.png
        ├── image2.png
        └── image3.png
```

本例以 `manuscripts/` 为 Quarto 项目目录。从[实验研究](../assets/experimental-study-template.md)、[观察研究](../assets/observational-study-template.md)、[叙述性综述](../assets/narrative-review-template.md)或[元分析](../assets/meta-analysis-template.md)模板中选择适用的一份，将内容复制到 `Manuscript.qmd`。按实际项目准备文献库和图片，替换作者、利益冲突、伦理审批和引用键等示例信息。

### 3.2 创建 `_quarto.yml`

```yaml
# manuscripts/_quarto.yml（只需这两行）
project:
  type: default
```

### 3.3 安装 apaquarto 扩展

```bash
cd manuscripts
quarto add wjschne/apaquarto
```

在 `manuscripts/` 目录执行安装。此步骤会从外部获取扩展，请先确认来源与版本。

如有中文字体等特殊需求，可在 YAML 中使用 `include-in-header` 指向项目自己的配置文件。

---

## 4. YAML 头模板

```yaml
---
title: "论文完整标题"
shorttitle: "Running head（≤50 字符）"

author:
  - name: "作者姓名"
    corresponding: true
    affiliations:
      - id: aff1
        name: "机构名称"
        department: "院系"
        city: "城市"
        region: "省份"
        country: "中国"

author-note:
  disclosures:
    conflict-of-interest: "作者声明无利益冲突。"

abstract: |
  摘要正文（150-250 字）。

keywords:
  - 关键词1
  - 关键词2
  - 关键词3

bibliography: references.bib

floatsintext: false    # false = 图表集中到末尾（期刊投稿常用）
numbered-lines: false
word-count: false
draft-date: false

format:
  apaquarto-pdf:
    documentmode: man
    pdf-engine: xelatex
    keep-tex: true
    # include-in-header: "header.tex"  # 仅 CJK 等特殊需求时用
---
```

---

## 5. 引用语法

引用格式严格按 [Quarto Citations 文档](https://quarto.org/docs/authoring/citations.html)。

### 5.1 基本语法

| 类型 | 写法 | 输出 |
|------|------|------|
| 括号引用 | `[@frederick2002]` | (Frederick et al., 2002) |
| 多引用 | `[@frederick2002; @seaman2022]` | (Frederick et al., 2002; Seaman et al., 2022) |
| 叙事引用 | `@frederick2002` | Frederick et al. (2002) |
| 页码 | `[@frederick2002, pp. 33-35]` | (Frederick et al., 2002, pp. 33–35) |
| 仅年份 | `[-@frederick2002]` | (2002) |

**错误示例**（不能这样写）：
- ❌ `(Frederick et al., 2002)` — 纯文本，citeproc 不处理
- ❌ `Frederick et al. (2002)` — 纯文本

### 5.2 apaquarto 扩展功能

apaquarto 在标准 Quarto 引用基础上增加了：
- **所有格引用**：`@frederick2002 ['s]` → Frederick et al.'s (2002)
- **带页码所有格**：`@frederick2002 ['s, pp. 1-2]` → Frederick et al.'s (2002, pp. 1–2)
- **匿名审稿引用**：`mask: true` + `masked-citations` 字段

详见 [apaquarto 引用文档](https://wjschne.github.io/apaquarto/writing.html#citations)。

---

## 6. References 段

在正文末尾（Conflict of Interest 之后）加：

```markdown
# References

::: {#refs}
:::
```

`::: {#refs}:::` div 让 citeproc 在该位置插入自动生成的参考文献列表。
**不要手动写参考文献列表**——citeproc 从 `references.bib` 自动生成。

---

## 7. 图表

图表**直接放在正文里**（与文字混排）。apaquarto 通过 `floatsintext` 设置自动处理位置：
- `floatsintext: true`（默认）→ 图表嵌在正文
- `floatsintext: false` → 图表集中到 References 之后末尾

### 7.1 Markdown 图片（直接引用）

```markdown
![实验流程图](figures/image1.png){#fig-exp-proc width=80%}
```

### 7.2 R 代码生成图表（推荐）

apaquarto 支持 R 代码块直接生成图表（详见 [example.qmd](https://github.com/wjschne/apaquarto/blob/main/example.qmd)）：

````markdown
```{r}
#| label: fig-myplot
#| fig-cap: "图表标题（Title Case）"
#| fig-height: 4
#| fig-width: 6

library(ggplot2)
ggplot(mtcars, aes(wt, mpg)) + geom_point()
```
````

### 7.3 表格

```markdown
| 列1 | 列2 | 列3 |
|:---|:---:|---:|
| 数据 | 数据 | 数据 |

: 表格标题 {#tbl-label}
```

---

## 8. 渲染命令

在上述 `manuscripts/` 目录内执行以下命令，核对生成的 PDF、引文、文献表和图表。

```bash
quarto render Manuscript.qmd --to apaquarto-pdf
```

---

## 9. 常见问题

| 现象 | 检查方法 |
|------|----------|
| 找不到 apaquarto 扩展 | 确认当前目录包含 `_quarto.yml` 和相应的 `_extensions/` 内容 |
| 找不到文献库 | 核对 `bibliography` 指定的相对路径、文件名和大小写 |
| 引用键原样出现在 PDF 中 | 核对引用语法、文献库中的键及渲染警告 |
| 参考文献重复出现 | 检查是否在自动生成的文献表之外再次粘贴了手写列表 |
| 图表编号或位置异常 | 检查重复的标识符、附录标题和 `floatsintext` 设置 |
| CSL 解析失败 | 检查样式文件是否完整。采用 apaquarto 时先核对是否额外指定了冲突的样式 |
