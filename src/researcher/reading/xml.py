"""从本地 BioC 与 JATS 文档的明确摘要节点提取文本。"""

from __future__ import annotations

from pathlib import Path
import re
import xml.etree.ElementTree as ET

from researcher.reading.quality import abstract_meets_minimum, preferred_abstract_candidate

XML_ABSTRACT_MAX_BYTES = 10 * 1024 * 1024


def _xml_local_name(tag: object) -> str:
    return str(tag or "").rsplit("}", 1)[-1].casefold()


def xml_file_abstract(xml_path: Path, raw_path: str) -> dict[str, str | None]:
    try:
        with xml_path.open("rb") as source_file:
            raw_xml = source_file.read(XML_ABSTRACT_MAX_BYTES + 1)
    except OSError as exc:
        return {
            "abstract": None,
            "path": raw_path,
            "error": str(exc),
            "error_code": "source-xml-extraction-failed",
        }

    if len(raw_xml) > XML_ABSTRACT_MAX_BYTES:
        return {
            "abstract": None,
            "path": raw_path,
            "error": f"XML 超过摘要解析大小上限（{XML_ABSTRACT_MAX_BYTES} 字节）",
            "error_code": "source-xml-too-large",
        }
    try:
        xml_text = raw_xml.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        return {
            "abstract": None,
            "path": raw_path,
            "error": f"XML 仅接受有效 UTF-8 编码：{exc}",
            "error_code": "source-xml-encoding-unsupported",
        }
    if re.search(r"<!\s*ENTITY\b", xml_text, re.IGNORECASE):
        return {
            "abstract": None,
            "path": raw_path,
            "error": "XML 含实体声明，已拒绝解析",
            "error_code": "source-xml-unsafe-declaration",
        }
    safe_doctype = re.compile(
        r"<!DOCTYPE\s+[\w:.-]+(?:\s+SYSTEM\s+(?:'[^']*'|\"[^\"]*\")"
        r"|\s+PUBLIC\s+(?:'[^']*'|\"[^\"]*\")\s+(?:'[^']*'|\"[^\"]*\"))?\s*>",
        re.IGNORECASE,
    )
    xml_text = safe_doctype.sub("", xml_text)
    if re.search(r"<!\s*DOCTYPE\b", xml_text, re.IGNORECASE):
        return {
            "abstract": None,
            "path": raw_path,
            "error": "XML 含无法安全处理的 DTD 声明，已拒绝解析",
            "error_code": "source-xml-unsafe-declaration",
        }
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        return {
            "abstract": None,
            "path": raw_path,
            "error": f"XML 格式无效：{exc}",
            "error_code": "source-xml-parse-failed",
        }

    candidates: list[str] = []
    bioc_passages = []
    for element in root.iter():
        if _xml_local_name(element.tag) != "passage":
            continue
        infons = {
            child.attrib.get("key", "").casefold(): " ".join("".join(child.itertext()).split())
            for child in element
            if _xml_local_name(child.tag) == "infon"
        }
        if (
            infons.get("type", "").casefold() == "abstract"
            or infons.get("section_type", "").casefold() == "abstract"
        ):
            passage_text = next(
                (" ".join("".join(child.itertext()).split()) for child in element
                 if _xml_local_name(child.tag) == "text"),
                "",
            )
            if passage_text:
                bioc_passages.append(passage_text)
    if bioc_passages:
        candidates.append(" ".join(bioc_passages))

    for element in root.iter():
        if _xml_local_name(element.tag) != "abstract":
            continue
        abstract_type = str(element.attrib.get("abstract-type") or "").casefold()
        if abstract_type in {"graphical", "toc", "teaser"}:
            continue
        paragraphs = [
            " ".join("".join(child.itertext()).split())
            for child in element.iter()
            if _xml_local_name(child.tag) in {"title", "p"}
        ]
        abstract = " ".join(part for part in paragraphs if part)
        if abstract:
            candidates.append(abstract)

    abstract = preferred_abstract_candidate(text for text in candidates if abstract_meets_minimum(text))
    if abstract:
        return {
            "abstract": abstract,
            "path": Path(raw_path).as_posix(),
            "error": None,
            "source_type": "xml",
        }
    return {
        "abstract": None,
        "path": Path(raw_path).as_posix(),
        "error": "XML 中没有找到通过长度和句数校验的明确摘要节点",
        "error_code": "source-xml-abstract-not-found",
    }
