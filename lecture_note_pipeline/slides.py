from pathlib import Path
import re
import unicodedata

from .config import SlidesConfig
from .errors import InputError, PDFError
from .models import Slide, SlidesDocument
from .storage import file_sha256, fingerprint, read_cached, write_json


POLICY_VERSION = "slides-v1"


def normalize_text(value: str) -> str:
    value = unicodedata.normalize("NFKC", value).replace("\x00", " ")
    return " ".join(value.split())


def slide_fingerprint(pdf: Path, config: SlidesConfig) -> tuple[str, str]:
    source_hash = file_sha256(pdf)
    return fingerprint({"policy": POLICY_VERSION, "pdf": source_hash,
                        "sparse_text_threshold": config.sparse_text_threshold}), source_hash


def extract_slides(pdf_path: str | Path, output_path: str | Path, config: SlidesConfig,
                   *, force: bool = False) -> tuple[SlidesDocument, bool]:
    pdf, output = Path(pdf_path), Path(output_path)
    if not pdf.is_file():
        raise InputError("Slides PDF was not found.")
    if pdf.suffix.casefold() != ".pdf":
        raise InputError("Slides input must be a PDF file.")
    stage_fingerprint, source_hash = slide_fingerprint(pdf, config)
    if not force and (cached := read_cached(output, SlidesDocument, stage_fingerprint)) is not None:
        return cached, True
    try:
        import pymupdf
    except ImportError:
        raise PDFError(
            "The PDF reader is missing or could not be loaded. Install PyMuPDF in the app's Python environment."
        ) from None
    try:
        pages = []
        with pymupdf.open(pdf) as document:
            if document.needs_pass:
                raise PDFError("Slides PDF is password-protected. Choose an unlocked copy.")
            if document.page_count < 1:
                raise PDFError("Slides PDF contains no pages.")
            for index, page in enumerate(document):
                text = page.get_text("text") or ""
                normalized = normalize_text(text)
                count = len(normalized)
                pages.append(Slide(slide_number=index + 1, text=text.strip(), normalized_text=normalized,
                                   char_count=count, extraction_status="sparse_text"
                                   if count < config.sparse_text_threshold else "ok"))
    except PDFError:
        raise
    except Exception:
        raise PDFError("Slides PDF could not be read.") from None
    result = SlidesDocument(fingerprint=stage_fingerprint, source_pdf=pdf.name, source_sha256=source_hash,
                            sparse_text_threshold=config.sparse_text_threshold, slides=pages)
    write_json(output, result)
    return result, False


def glossary(slides: SlidesDocument, limit: int) -> list[str]:
    if limit <= 0:
        return []
    found = {}
    for slide in slides.slides:
        for token in re.findall(r"[\wÁÉÍÓÖŐÚÜŰáéíóöőúüű-]{4,}", slide.normalized_text, re.UNICODE):
            key = token.casefold()
            if key not in found and (any(c.isupper() for c in token[1:]) or len(token) >= 7):
                found[key] = token
                if len(found) >= limit:
                    return list(found.values())
    return list(found.values())
