# 终稿检查清单

> 来源：吸收 PaperSpine（WUBING2023/PaperSpine）paper-spine-audit + 综合 ARS / Nature-skills 思路  
> 投稿前按稿件类型和目标期刊要求选择适用条目，逐项记录核验依据。`researcher manage audit` 仅核对 Zotero 与来源页的绑定，需配置 Zotero Web API。稿件检查按本文人工完成。

---

## 🎯 5 大审计维度

| # | 维度 | 检查什么 | 来源 |
|---|------|---------|------|
| 1 | **完整性** | 章节齐 + 数据齐 + 图表齐 | PaperSpine audit |
| 2 | **rationale 深度** | 论证链是否严密 + overclaim | PaperSpine audit |
| 3 | **引用库质量** | 数量 + 时效 + 平衡 + DOI | PaperSpine citation |
| 4 | **翻译覆盖** | 中英对照 + 术语统一 | PaperSpine translate |
| 5 | **artifact 健康** | 文件齐全 + 命名规范 + 可复现 | PaperSpine audit |

---

## 📋 60 项 Checklist

### A. 完整性（15 项）

#### 章节结构（5 项）

| # | 检查项 | ✓ |
|---|--------|---|
| 1 | Abstract / 摘要 ≤ 250 字 | |
| 2 | Introduction 含 3 段：背景 / 缺口 / 目的 | |
| 3 | Methods 含 PICO / 数据源 / 分析方法 | |
| 4 | Results 按 sub-question 顺序呈现 | |
| 5 | Discussion 含 主要发现 / 与既有理论对话 / 局限 / 未来 | |

#### 数据 + 图表（5 项）

| # | 检查项 | ✓ |
|---|--------|---|
| 6 | 每个 claim 有数据支撑（图/表/统计）| |
| 7 | 图表都有 caption + 编号 | |
| 8 | 图表在正文被引用（"Figure 1 shows..."）| |
| 9 | 已说明复现所需的数据、代码及其共享条件，核实公开权限与限制 | |
| 10 | Data Availability Statement 在文末 | |

#### 必备小节（5 项）

| # | 检查项 | ✓ |
|---|--------|---|
| 11 | Acknowledgments（含基金 + 协助者）| |
| 12 | Author Contributions（CRediT taxonomy）| |
| 13 | Conflict of Interest | |
| 14 | Ethics / IRB（如涉及人体/动物）| |
| 15 | Funding | |

### B. Rationale 深度（12 项）

| # | 检查项 | ✓ |
|---|--------|---|
| 16 | 每段有明确 purpose（hook / evidence / synthesis / bridge）| |
| 17 | 没有 "相关≠因果" 的 overclaim | |
| 18 | 没有 "显著≠重要" 的混淆 | |
| 19 | effect size + CI 都有（不只是 p-value）| |
| 20 | 异质性有解释（不是只报 I²）| |
| 21 | 局限性诚实讨论（不止"样本小"）| |
| 22 | future direction 具体（不是"未来可研究"）| |
| 23 | 与既有理论显式对话（不只是描述）| |
| 24 | 反驳性证据有讨论（不只是选择性引用）| |
| 25 | alternative explanation 有考虑 | |
| 26 | 没有遗漏关键反对意见 | |
| 27 | abstract 数字与正文一致 | |

### C. 引用库质量（15 项）

| # | 检查项 | ✓ |
|---|--------|---|
| 28 | 引用数量合理（综述 ≥ 50，原研 ≥ 25）| |
| 29 | 引用近 3-5 年 ≥ 30% | |
| 30 | 引用经典文献（领域开山 / 高被引）| |
| 31 | 没有"全部是英文"或"全部是中文" | |
| 32 | 关键观点有 ≥ 2 个独立来源支撑 | |
| 33 | 引用平衡（不只支持自己观点的）| |
| 34 | 引用 DOI 100%（无 DOI 用 URL）| |
| 35 | 引用格式符合目标期刊要求，适用时参见 [APA 7 引用检查清单](apa7-standards.md) | |
| 36 | in-text 与 reference list 一一对应 | |
| 37 | 没有 "et al." 在 reference list | |
| 38 | 自引 < 10%（除非领域惯例）| |
| 39 | 引用预印本明确标 "preprint" | |
| 40 | 数据集 / 软件引用按 APA 7 格式 | |
| 41 | 自我引用 cross-reference 到自己已发表论文（如有）| |
| 42 | 引用非英语文献有英文翻译标题 | |

### D. 翻译覆盖（8 项）

> 仅当产出有双语（中英对照 / 翻译）需求时跑

| # | 检查项 | ✓ |
|---|--------|---|
| 43 | 关键术语首次出现给中英对照 | |
| 44 | 缩写首次给全称 + 缩写 | |
| 45 | 翻译标题 / 摘要专业 | |
| 46 | 没有机翻痕迹（如 "进行了一个研究" → "conducted a study"）| |
| 47 | 翻译论文段不是直译（paraphrased）| |
| 48 | 翻译后引用格式与原文一致 | |
| 49 | 中英数字 / 标点规范统一 | |
| 50 | 记录翻译过程及术语核查结果 | |

### E. Artifact 健康（10 项）

| # | 检查项 | ✓ |
|---|--------|---|
| 51 | 主文档（.md / .docx / .tex）齐全 | |
| 52 | 引用文件（references.bib）齐全 | |
| 53 | 图表文件（PNG/PDF/SVG）齐全 | |
| 54 | 数据文件（CSV/JSON）齐全 + 命名规范 | |
| 55 | 代码（如有）有 README + 依赖说明 | |
| 56 | 命名规范（snake_case 或 kebab-case，无中文）| |
| 57 | 文件大小合理（< 50MB 单元）| |
| 58 | Git history 整洁（commit 信息规范）| |
| 59 | 没有遗留 TODO / FIXME / XXX | |
| 60 | 使用 Quarto 时，已执行 `quarto render` 并核对最终文件 | |

---

## 终稿核查顺序

1. 对照[原创性检查清单](originality-standards.md)核验引用、改写和内容复用。
2. 使用 APA 格式时，按 [APA 7 引用检查清单](apa7-standards.md)核对正文与文献表。使用 Quarto 的项目可按 [apaquarto 排版指南](apaquarto-manuscript-guide.md)渲染并检查警告。
3. 逐项完成本文检查，标明通过、待修改或不适用。记录稿件位置、证据、问题和复核结果。数据共享声明可参考[数据可用性声明模板](../assets/data-availability-template.md)。

### 项目自检阈值

以下等级和通过比例仅供项目内部自检。投稿时以目标期刊的实际要求为准。

| 阶段 | 自检通过线 |
|------|--------|
| Originality | 30/30 全过 |
| APA 7 | P0 = 0 + P1 ≥ 90% |
| Manuscript Audit | P0 = 0 + P1 ≥ 80% + P2 ≥ 60% |

**P0 = 必改** / **P1 = 应改** / **P2 = 建议改**

---

## ⚠️ 边界条件

| 不要做 | 原因 |
|--------|------|
| ❌ 不要跳过 P0 直接投 | 提交前先解决项目标记的必改问题，并逐项核对期刊要求 |
| ❌ 不要把 checklist 当成 LLM 单次提问 | 必须**结构化**每项独立核验 |
| ❌ 不要把审计输出当终稿 | 审计是诊断，不是修改 |

---

## 📚 参考

- PaperSpine paper-spine-audit：https://github.com/WUBING2023/PaperSpine
- ARS Academic Pipeline integrity verification
- Nature-skills 多 skill 整合
- COPE / ICMJE 投稿前 checklist

---

*来源借鉴：PaperSpine paper-spine-audit + ARS + Nature-skills*
