"""读取本地 PDF 的文本层与版面，按需识别图像。"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
import re
from shutil import which
from subprocess import run as run_process
from tempfile import TemporaryDirectory

from researcher.reading import layout

PDF_ABSTRACT_SCAN_PAGES = 12
_MISSING_TESSERACT = "未找到 Tesseract OCR 可执行文件；请安装 Tesseract，或传入已核验的 --abstract。"


def has_readable_text_layer(extracted: dict) -> bool:
    """有任一可读文本层时，缺少摘要本身不足以触发 OCR。"""
    return any(
        len(re.findall(r"[A-Za-z0-9]", str(page))) >= 40
        or len(re.findall(r"[\u4e00-\u9fff]", str(page))) >= 20
        for key in ("page_texts", "pdfplumber_page_texts", "layout_page_texts")
        for page in extracted.get(key) or []
    )


def _layout_pages(path: Path, max_pages: int | None) -> dict:
    import pdfplumber

    with path.open("rb") as stream, pdfplumber.open(stream) as document:
        pages = document.pages[:max_pages] if max_pages is not None else document.pages
        return {
            "pdfplumber_page_texts": [page.extract_text(x_tolerance=1.5) or "" for page in pages],
            "layout_page_texts": [page.extract_text(layout=True) or "" for page in pages],
            "column_page_abstracts": [layout.pdf_column_abstract(page) for page in pages],
        }


def _ocr_language(executable: str) -> str:
    result = run_process(
        [executable, "--list-langs"], capture_output=True, text=True, timeout=10
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "无法读取 Tesseract 语言包")
    available = {
        line.strip()
        for line in result.stdout.splitlines()
        if re.fullmatch(r"[A-Za-z0-9_]+", line.strip())
    }
    languages = [language for language in ("chi_sim", "eng") if language in available]
    if not languages:
        raise RuntimeError("Tesseract 未安装 chi_sim 或 eng 语言数据")
    return "+".join(languages)


def _ocr_pages(path: Path, max_pages: int | None) -> Iterator[dict]:
    executable = which("tesseract")
    if not executable:
        raise FileNotFoundError(_MISSING_TESSERACT)

    import pypdfium2 as pdfium

    language = _ocr_language(executable)
    with closing(pdfium.PdfDocument(str(path))) as document:
        limit = min(len(document), max_pages) if max_pages is not None else len(document)
        for index in range(limit):
            with TemporaryDirectory() as temp_dir:
                image_path = Path(temp_dir) / "page.png"
                # PIL 可能共享位图缓冲区，先关图像，再释放位图和页面。
                with (
                    closing(document[index]) as page,
                    closing(page.render(scale=1.5)) as bitmap,
                    closing(bitmap.to_pil()) as image,
                ):
                    image.save(image_path)
                result = run_process(
                    [executable, str(image_path), "stdout", "-l", language],
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                if result.returncode != 0:
                    raise RuntimeError(result.stderr.strip() or "Tesseract OCR 失败")
            if result.stdout.strip():
                yield {"page": index + 1, "text": result.stdout.strip()[:2000]}


def extract_pdf(pdf_path: str, ocr: bool = False, max_pages: int | None = None) -> dict:
    path = Path(pdf_path)
    if not path.exists():
        return {"success": False, "error": f"PDF not found: {pdf_path}"}
    try:
        from pypdf import PdfReader

        with PdfReader(str(path)) as reader:
            pages = reader.pages[:max_pages] if max_pages is not None else reader.pages
            page_texts = [page.extract_text() or "" for page in pages]
        result = {
            "success": True,
            "page_count": len(page_texts),
            "file_size_kb": path.stat().st_size / 1024,
            "page_texts": page_texts,
            "image_ocr": [],
        }
    except Exception as exc:
        return {"success": False, "error": str(exc)}

    try:
        result.update(_layout_pages(path, max_pages))
    except Exception:
        # 版面解析失败仍可按页使用主文本层。
        result["pdfplumber_page_texts"] = []
        result["layout_page_texts"] = []
        result["column_page_abstracts"] = []
    if ocr and page_texts:
        try:
            for page in _ocr_pages(path, max_pages):
                result["image_ocr"].append(page)
        except FileNotFoundError as exc:
            missing = Path(str(exc.filename or "")).name.lower()
            result["image_ocr_error"] = (
                _MISSING_TESSERACT if missing in {"tesseract", "tesseract.exe"} else str(exc)
            )
        except Exception as exc:
            result["image_ocr_error"] = str(exc)
    return result
