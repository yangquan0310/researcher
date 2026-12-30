# 系统综述与 PRISMA 记录流程

> 来源：吸收 Academic Research Skills（ARS）Deep Research 的 13-agent + Socratic + PRISMA 思路  
> 本页是系统综述的工作指南。Researcher 可检索候选文献、查询与管理本地笔记。筛选、证据评级和综合判断由研究者完成。Zotero、PDF 提取工具与可视化工具按需使用。
>
> 使用 wiki 时，把检索记录放入 `reports/`，单篇研究放入 `sources/`，多来源证据综合放入 `syntheses/`。

---

## 🎯 触发条件

| 触发短语 | 中文 |
|---|---|
| "systematic review" | "系统综述" |
| "PRISMA" | "系统筛选" |
| "meta-analysis" | "元分析" |
| "需要严格筛选证据" | "用 PRISMA 流程跑一下" |

**不触发**：单纯 narrative review、scoping review、rapid review（使用叙事综述流程即可）。

---

## 📋 9 阶段流程（ARS Deep Research 思路）

### Stage 1：PICO 拆解

把研究问题拆为：
- **P**opulation（人群/对象）
- **I**ntervention（干预/暴露）
- **C**omparator（对照）
- **O**utcome（结局）

**输出**：`concepts/<主题>-PICO.md`（PICO 表）

### Stage 2：数据库检索（多源）

| 数据源 | 工具 | 输出 |
|---|---|---|
| 万方 | `researcher search --keyword "<检索词>" --source wanfang`，需配置 `WFDATA_APP_KEY` | 中文候选文献 |
| Semantic Scholar | `researcher search --keyword "<query>" --source semantic_scholar`，需配置 `SEMANTIC_SCHOLAR_API_KEY` | 候选文献 |
| arXiv | `researcher search --keyword "<query>" --source arxiv` | 预印本候选 |
| 其他数据库 | 按研究方案通过各自的检索入口查询 | 另行核验题录 |
| Zotero 库（可选） | 已配置 Zotero Web API 时可核对已有文献 | 在库条目 |

将示例中的检索词替换为实际查询。逐源记录检索式、日期、限制条件、返回数量与去重过程。`search` 将结果输出为 JSON，不自动写入 wiki。保存脱敏的检索记录，并区分实际返回条数和数据库总命中数。

### Stage 3：去重 + 标题/摘要筛选

- **去重**：Researcher 按 DOI、来源内文献标识或规范化题名依次选用去重依据。跨批次记录和相似题名仍需人工比对。
- **筛选标准**：标题/摘要是否符合 PICO
- **记录**：每个排除的 paper 必须有**排除理由**

**输出**：项目工作区中的筛选表（含 include/exclude 标签与理由）。

### Stage 4：全文筛选

- 核读取得的全文，必要时借助外部工具提取文本，并回到原件核对
- 二次筛选：研究设计/样本量/方法学质量
- 排除理由：非原始研究/无对照组/数据不全/语言不符

**输出**：项目工作区中的全文筛选表。

### Stage 5：数据抽取

为每项研究记录以下信息。
- 作者/年份/国家
- 研究设计（RCT/队列/横断面…）
- 样本量
- 干预/暴露细节
- 结局指标（含 effect size + CI）
- 偏倚评估（Cochrane RoB 2.0 / ROBINS-I）

**输出**：`reports/<主题>-PRISMA-数据提取.md`（每个 study 一节）

### Stage 6：偏倚评估

- RCT：Cochrane Risk of Bias 2.0
- 非 RCT：ROBINS-I
- 观察性：Newcastle-Ottawa Scale

**输出**：每研究一份人工偏倚评估记录。

### Stage 7：PRISMA 流程图（必出）

```
Identification → Screening → Eligibility → Included
   ↓             ↓             ↓            ↓
Records from   Records after  Full-text   Studies in
 databases     deduplication  assessed    synthesis
 (n=X)         (n=Y)          (n=Z)       (n=N)
                               Excluded
                               with reasons
                               (n=Z-N)
```

**输出**：`reports/<主题>-PRISMA-流程图.md`（含 mermaid 图 + 数字）

### Stage 8：证据综合

二选一：
- **Meta-analysis**：fixed/random effects model + forest plot + I² 异质性
- **Narrative synthesis**：按主题/方法学分组对比

**输出**：`syntheses/<主题>系统综述.md`

### Stage 9：GRADE 评级（可选）

- 证据质量：High / Moderate / Low / Very Low
- 5 因素降级：偏倚/不一致/间接性/不精确/发表偏倚
- 3 因素升级（观察性）：大效应/剂量反应/残余混杂

**输出**：合成文档末尾 GRADE Summary of Findings 表

---

## 🛠️ 工作流（与 researcher 实际能力对应）

| 阶段 | 用什么模块 |
|---|---|
| 1 PICO | 在 `concepts/` 记录研究问题及各要素 |
| 2 检索 | 按第 2 阶段的单源命令检索，逐次保存查询与结果 |
| 3 筛选 | 人工核对纳排标准。可用 `researcher manage list` 查看本地来源页 |
| 4 全文 | 核对 `raw/` 中的原件。启用 Zotero 时也可从已绑定的条目定位附件 |
| 5–6 提取与评价 | 按[来源页结构](note-structure-guide.md)记录单篇证据，汇总提取表和偏倚判断 |
| 7 流程图 | 对照各阶段记录填写流程图中的实际计数 |
| 8 综合 | 整理证据，适用时按 [APA 7 清单](apa7-standards.md)核验引用 |
| 9 GRADE | 按结局人工评级并记录依据 |

---

## ⚠️ 边界条件

| 不要做 | 原因 |
|---|---|
| ❌ 不要替用户拍 PICO | 用户的研究问题由用户决定 |
| ❌ 不要自动排除文献 | 每个排除必须有理由 + 留痕 |
| ❌ 不要省略 PRISMA 流程图 | PRISMA 强制要求 |
| ❌ 不要 1 轮跑完 9 阶段 | 每阶段结果用户核验后再进下一阶段 |
| ❌ 不要把 PRISMA 当 narrative review 跑 | PRISMA 严格筛选 ≠ 快速综述 |

---

## 📤 产出物清单（最终交付）

```
wiki/
├── concepts/<主题>-PICO.md                     # Stage 1
├── reports/<主题>-PRISMA-流程图.md              # Stage 7（必出）
├── reports/<主题>-PRISMA-数据提取.md            # Stage 5-6
└── syntheses/<主题>系统综述.md                  # Stage 8-9
```

---

## 📚 参考

- PRISMA 2020 Statement：https://www.prisma-statement.org/
- Cochrane Handbook for Systematic Reviews of Interventions
- GRADE Handbook：https://gdt.gradepro.org/app/handbook/handbook.html
- 来源 ARS Deep Research skill：https://github.com/Imbad0202/academic-research-skills

---

*来源借鉴：ARS Deep Research（Imbad0202/academic-research-skills）*
