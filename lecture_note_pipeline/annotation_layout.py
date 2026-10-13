from dataclasses import asdict
from pathlib import Path
import os

from .config import AnnotationConfig
from .errors import AnnotationError
from .models import (AnnotationBox, AnnotationBullet, AnnotationEvidence, AnnotationLayoutDocument,
    AnnotationPageLayout, AnnotationRect, NotesDocument)
from .storage import file_sha256, fingerprint


POLICY_VERSION = "annotation-layout-v2-single-column"
PALETTE = {
    "ordinary_cool": {"fill": (0.90, 0.95, 1.0), "stroke": (0.10, 0.36, 0.65), "text": (0.08, 0.24, 0.42)},
    "exam_important": {"fill": (1.0, 0.91, 0.91), "stroke": (0.78, 0.12, 0.10), "text": (0.62, 0.08, 0.07)},
}


def font_files() -> tuple[Path, Path]:
    roots = [Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"]
    regular_names = ("arial.ttf", "segoeui.ttf", "calibri.ttf", "DejaVuSans.ttf")
    bold_names = ("arialbd.ttf", "segoeuib.ttf", "calibrib.ttf", "DejaVuSans-Bold.ttf")
    regular = next((root / name for root in roots for name in regular_names if (root / name).is_file()), None)
    bold = next((root / name for root in roots for name in bold_names if (root / name).is_file()), None)
    if regular is None or bold is None:
        raise AnnotationError("A Unicode font with regular and bold faces was not found.")
    return regular, bold


def _font(path):
    import pymupdf
    return pymupdf.Font(fontfile=str(path))


def wrap_text(text: str, width: float, font, size: float, *, first_prefix="• ", next_prefix="  ") -> list[str]:
    words = text.split()
    if not words:
        return []
    lines, current, prefix = [], [], first_prefix
    for word in words:
        candidate = " ".join(current + [word])
        if current and font.text_length(prefix + candidate, fontsize=size) > width:
            lines.append(prefix + " ".join(current))
            current, prefix = [word], next_prefix
        else:
            current.append(word)
    lines.append(prefix + " ".join(current))
    return lines


def _groups(slide_notes, slide_number):
    bullets = []
    for index, bullet in enumerate(slide_notes.bullets, 1):
        item = AnnotationBullet(note_id=f"slide-{slide_number}-note-{index}", text=bullet.text,
            evidence=[AnnotationEvidence(segment_id=e.segment_id, start_s=e.start_s, end_s=e.end_s)
                      for e in bullet.evidence])
        bullets.append(item)
    return [("", "ordinary", "ordinary_cool", bullets)] if bullets else []


def _box_height(group, content_width, regular_font, body_size, padding):
    _category, _importance, _palette, bullets = group
    heading_size = body_size
    height = padding
    for bullet in bullets:
        lines = wrap_text(bullet.text, content_width, regular_font, body_size)
        height += len(lines) * body_size * 1.35 + body_size * .55
    return height + padding, heading_size


def _format_time(value):
    seconds = int(round(value))
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


def _provenance(slide_number, groups):
    evidence = [item for group in groups for bullet in group[3] for item in bullet.evidence]
    if not evidence:
        return f"{slide_number}. dia"
    return f"{slide_number}. dia • {_format_time(min(x.start_s for x in evidence))}–{_format_time(max(x.end_s for x in evidence))}"


def build_layout(pdf_path: str | Path, notes: NotesDocument, config: AnnotationConfig) -> AnnotationLayoutDocument:
    import pymupdf
    pdf = Path(pdf_path)
    source_hash = file_sha256(pdf)
    regular_path, _bold_path = font_files()
    regular = _font(regular_path)
    with pymupdf.open(pdf) as document:
        if document.page_count != len(notes.slides):
            raise AnnotationError("Notes page count does not match the source PDF.")
        pages = []
        for index, (page, slide_notes) in enumerate(zip(document, notes.slides), 1):
            width, height = page.rect.width, page.rect.height
            if slide_notes.status == "no_additional_content" or not slide_notes.bullets:
                pages.append(AnnotationPageLayout(slide_number=index, modified=False,
                    original_width=width, original_height=height, output_width=width, output_height=height,
                    header=None, provenance=None, boxes=[], layout_status="unchanged"))
                continue
            groups = _groups(slide_notes, index)
            column_width = width * config.column_ratio
            output_width = width + column_width
            content_width = column_width - 2 * config.column_margin - 2 * config.box_padding
            available = height - config.header_height - config.column_margin
            body_size = config.preferred_body_font_size
            fitted = False
            dimensions = []
            while body_size + 1e-8 >= config.minimum_body_font_size:
                dimensions = [_box_height(group, content_width, regular, body_size, config.box_padding)
                              for group in groups]
                total = sum(item[0] for item in dimensions) + config.box_gap * max(0, len(groups) - 1)
                if total <= available:
                    fitted = True
                    break
                body_size -= config.font_step
            if not fitted:
                body_size = config.minimum_body_font_size
                dimensions = [_box_height(group, content_width, regular, body_size, config.box_padding)
                              for group in groups]
            y = config.header_height
            boxes = []
            for group, (box_height, heading_size) in zip(groups, dimensions):
                category, importance, palette, bullets = group
                rect = AnnotationRect(x0=width + config.column_margin, y0=y,
                    x1=output_width - config.column_margin, y1=y + box_height)
                boxes.append(AnnotationBox(category=category, importance=importance, palette_key=palette,
                    rect=rect, heading_font_size=heading_size, body_font_size=body_size, bullets=bullets))
                y += box_height + config.box_gap
            pages.append(AnnotationPageLayout(slide_number=index, modified=True,
                original_width=width, original_height=height, output_width=output_width,
                output_height=height, header="JEGYZETEK", provenance=_provenance(index, groups),
                boxes=boxes, layout_status="fit" if fitted else "layout_overflow"))
    stage_fingerprint = fingerprint({"policy": POLICY_VERSION, "pdf": source_hash,
        "notes": notes.fingerprint, "config": asdict(config)})
    return AnnotationLayoutDocument(fingerprint=stage_fingerprint, source_pdf=pdf.name,
        source_pdf_sha256=source_hash, notes_fingerprint=notes.fingerprint, pages=pages)
