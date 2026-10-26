# manage summarize 工具参考

使用要点见 [`SKILL.md`](../SKILL.md)；本页记录已实现的输入、输出与证据边界。

## 输入与输出

- 调用：`python scripts/main.py manage summarize --item-key <Zotero key>`；`--abstract` 可提供已核验的摘要。
- 只读返回 JSON 信封；业务字段包括 `yaml`、`bibliography`、`abstract`、`abstract_source`、`abstract_evidence_path`、`one_sentence_summary`、`key_points` 和 `errors`。命令不创建或覆盖 source 页面，也不修改 Zotero。
- `yaml`、`bibliography`、`one_sentence_summary`、`key_points` 分别对应 source 的 YAML、题录、一句话总结和关键内容；这些是待核验的候选内容，不是已完成的笔记。

## 摘要证据

1. 已核验的 `--abstract` 优先；否则使用可用的 Zotero `abstractNote`。
2. Zotero 摘要缺失、疑似截断、OCR 损坏、只有目录或明显过短时，尝试唯一绑定 source 的 `raw_path` PDF、TXT 或 BioC/JATS XML。无唯一绑定时不猜选页面。
3. 短 Zotero 摘要不会自动判为错误；只有原文候选通过边界检查，且至少 160 字符、长度不少于 Zotero 摘要的两倍、句数至少多 2 句，才切换为更完整的证据。
4. 返回 `abstract_source`、原文路径与 Zotero 原摘要状态供人工回查。无可信摘要时返回错误，不调用生成模型。

## 文件提取边界

- PDF 仅扫描前 12 页，逐页比较 PyPDF、pdfplumber 页面文本与双栏裁切摘要候选；若明确的 `Abstract` 标题下摘要跨相邻页，则合并相邻页文本，并仍按摘要标题、关键词/引言边界校验；双栏候选不再无条件优先，按摘要完整度选择。文本层缺少可读内容，或文本疑似词内间距损坏时才尝试 OCR；可读文本层已有正文但未识别到摘要时直接报告未找到摘要，不做 OCR。扫描版 OCR 需要 `pypdfium2`、Tesseract 和相应语言数据。
- PDF/TXT 支持明确的 `Abstract`、`摘要` 标签、结构化摘要分节及经过更严格校验的无标签摘要。通常候选位于题名后、正文/关键词前；JSTOR 等 TXT 导出版若将摘要置于分页符后的作者行之后、重复题名之前，仅在页断、作者行、摘要内容线索及题名后正文均得到确认时接受。PDF 前置编辑/审稿/通讯信息会在摘要判断前跳过。候选还须通过长度和句数检查；无关键词边界的未来写作计划句若缺少结果/发现线索，不作摘要。仅剔除以 DOI、Received、Keywords 等标签开头的元数据行，正文中提及卷期不作为元数据边界；不能把引言、页眉、版权、目录或双栏正文当作摘要。
- Zotero 中仅包含“书名 published on by 出版社”一类书目说明、没有研究问题或内容信息的短文本属于非实质摘要；应回退到唯一绑定的原文证据，找不到合格原文摘要时返回结构化失败，不得据题录生成泛化内容。
- XML 只接受明确的 BioC/JATS 摘要节点；限制文件大小，拒绝实体声明和无法安全处理的 DTD。不从普通正文段落推断摘要。
- 疑似截断、无实质内容或词内数字插入等文本层损坏会触发来源回退；无法取得干净证据时失败关闭。启发式未报错不等于原文已核验。

## 生成与类型

- 摘要服务由 `config.json` 的 `summarize` 组配置，密钥使用 `SUMMARIZE_API_KEY`；不使用旧式专属变量名。`summarize.max_tokens` 配置单次摘要请求的最大生成 token 数，默认 `100000`；`summarize.thinking_enabled` 控制是否开启模型思考模式，默认 `false`。
- 提示模型将一句话总结控制在约 60 字，代码硬性检查不超过 80 字；提示模型列出 3–7 条关键内容，代码最多保留 7 条，但不强制最少 3 条。保留范围、数量修饰和不确定性，不补造原摘要未给出的结果。
- 超长内容最多常规压缩 3 次、最终压缩 3 次；未翻译的普通英文行文最多修正 2 次并追加 1 次最终修正。紧邻中文“范式/任务”的 `oddball` 等方法标签，以及中文中规范写作的放射性示踪剂名 `[18F]fallypride` 可保留；普通英文行文仍需修正，仍不合格则返回结构化错误，不截断或静默接受。
- 模型响应为空、JSON 语法无效、缺少必需字段或 `finish_reason=length` 时，最多重试 2 次；每次重试均附加对应的格式/结构校正要求，并沿用同一模型与原摘要证据。连续 3 次仍无效则返回明确错误，不切换模型、不猜补或生成替代内容。
- 已绑定 source 的兼容 `zotero_type` 优先保留；新候选分类仍需按原文核实。不支持的 Zotero 原生类型返回 `unsupported-zotero-item-type`。

细粒度 PDF 版式与异常案例以当前代码和回归测试为准；本页不把启发式识别表述为全文核读。
