from pathlib import Path
import os
import tempfile

from .annotation_layout import build_layout, font_files, wrap_text
from .annotation_qa import run_qa
from .config import AnnotationConfig
from .errors import AnnotationError, InputError
from .models import AnnotationLayoutDocument, AnnotationQADocument, NotesDocument
from .storage import write_json


def _draw_page(page, layout, config, regular_path, bold_path):
    import pymupdf
    page.insert_font(fontname="AnnotRegular", fontfile=str(regular_path))
    page.insert_font(fontname="AnnotBold", fontfile=str(bold_path))
    page.draw_rect(pymupdf.Rect(layout.original_width, 0, layout.output_width, layout.output_height),
                   color=(.82, .85, .88), fill=(.965, .972, .98), width=.7)
    x = layout.original_width + config.column_margin
    page.insert_text((x, 29), layout.header, fontname="AnnotRegular", fontsize=15,
                     color=(.08, .22, .36))
    page.insert_text((x, 48), layout.provenance, fontname="AnnotRegular", fontsize=7.5,
                     color=(.34, .39, .45))
    regular_font = pymupdf.Font(fontfile=str(regular_path))
    for box in layout.boxes:
        rect = pymupdf.Rect(box.rect.x0, box.rect.y0, box.rect.x1, box.rect.y1)
        text_x = rect.x0 + config.box_padding
        text_width = rect.x1 - text_x - config.box_padding
        baseline = rect.y0 + config.box_padding
        for bullet in box.bullets:
            lines = wrap_text(bullet.text, text_width, regular_font, box.body_font_size)
            for line in lines:
                baseline += box.body_font_size * 1.35
                page.insert_text((text_x, baseline), line, fontname="AnnotRegular",
                                 fontsize=box.body_font_size, color=(.08, .10, .12))
            baseline += box.body_font_size * .55


def _render_pdf(source_path, output_path, layout, config):
    import pymupdf
    regular, bold = font_files()
    temporary = None
    try:
        with pymupdf.open(source_path) as source, pymupdf.open() as output:
            for index, page_layout in enumerate(layout.pages):
                if not page_layout.modified:
                    output.insert_pdf(source, from_page=index, to_page=index)
                    continue
                page = output.new_page(width=page_layout.output_width, height=page_layout.output_height)
                page.show_pdf_page(pymupdf.Rect(0, 0, page_layout.original_width,
                    page_layout.original_height), source, index, keep_proportion=False)
                _draw_page(page, page_layout, config, regular, bold)
            output.set_metadata({"title": "Lecture-annotated slides",
                "producer": "lecture_note_pipeline annotation-v1"})
            with tempfile.NamedTemporaryFile(dir=output_path.parent, suffix=".pdf", delete=False) as stream:
                temporary = Path(stream.name)
            output.save(temporary, garbage=4, deflate=True, clean=True)
        os.replace(temporary, output_path)
    finally:
        if temporary and temporary.exists():
            temporary.unlink(missing_ok=True)


def _preview_pages(layout):
    modified = [page for page in layout.pages if page.modified]
    if not modified:
        return []
    selected = [modified[0]]
    selected.append(max(modified, key=lambda page: sum(len(b.text) for box in page.boxes for b in box.bullets)))
    slide16 = next((page for page in modified if page.slide_number == 16), None)
    if slide16:
        selected.append(slide16)
    selected.append(min(modified, key=lambda page: sum(len(box.bullets) for box in page.boxes)))
    selected.append(modified[-1])
    unchanged = next((page for page in layout.pages if not page.modified), None)
    if unchanged:
        selected.append(unchanged)
    return list(dict.fromkeys(page.slide_number for page in selected))


def _render_previews(pdf_path, output_dir, layout, config):
    import pymupdf
    preview_dir = output_dir / "annotation_previews"
    preview_dir.mkdir(parents=True, exist_ok=True)
    for old in preview_dir.glob("slide_*.png"):
        old.unlink()
    paths = []
    with pymupdf.open(pdf_path) as document:
        for slide_number in _preview_pages(layout):
            target = preview_dir / f"slide_{slide_number:04d}.png"
            pixmap = document[slide_number - 1].get_pixmap(
                matrix=pymupdf.Matrix(config.preview_scale, config.preview_scale), alpha=False)
            pixmap.save(target)
            paths.append(target)
    return paths


def review_markdown(layout: AnnotationLayoutDocument, qa: AnnotationQADocument, previews) -> str:
    modified = [page.slide_number for page in layout.pages if page.modified]
    unchanged = [page.slide_number for page in layout.pages if not page.modified]
    density = sorted((sum(len(bullet.text) for box in page.boxes for bullet in box.bullets),
                      page.slide_number) for page in layout.pages if page.modified)
    densest = list(reversed(density[-5:]))
    failures = [page for page in qa.pages if not page.passed]
    lines = ["# Annotation review", "", "## 1. RUN SUMMARY", "",
        f"- Pages: {len(layout.pages)}", f"- Modified: {len(modified)}",
        f"- Unchanged: {len(unchanged)}", f"- QA: {'PASS' if qa.passed else 'FAIL'}", "",
        "## 2. MODIFIED SLIDES", "", ", ".join(map(str, modified)) or "None", "",
        "## 3. UNCHANGED SLIDES", "", ", ".join(map(str, unchanged)) or "None", "",
        "## 4. DENSEST PAGES", ""]
    lines.extend([f"- Slide {number}: {characters} note characters" for characters, number in densest] or ["None"])
    lines.extend(["", "## 5. OVERFLOW / WARNINGS", ""])
    if failures:
        lines.extend(f"- Slide {page.slide_number}: {', '.join(page.warnings)}" for page in failures)
    else:
        lines.append("No overflow or deterministic QA warning.")
    lines.extend(["", "## 6. QA SUMMARY", "",
        f"{sum(page.passed for page in qa.pages)}/{len(qa.pages)} pages passed every required check.", "",
        "## 7. PREVIEW FILES", ""])
    lines.extend(f"- `annotation_previews/{path.name}`" for path in previews)
    lines.extend(["", "## 8. DIFFERENCES FROM REFERENCE FORMAT", "",
        "- All notes use one neutral sidebar without separate ordinary and exam-important boxes.",
        "- The runtime Unicode font and restrained palette are close structural substitutes, not exact reference font/color copies.",
        "- Provenance summarizes the minimum and maximum evidence times; it does not infer audio-part labels.",
        "- v0.1 has no arrows, free-form overlays, or note placement over the original slide.", "",
        "## 9. RECOMMENDED NEXT STEP", "",
        "Review the deterministic previews at normal reading size before integrating this renderer into Materials.", ""])
    return "\n".join(lines)


def annotate_pdf(slides_path: str | Path, notes_path: str | Path, output_dir: str | Path,
                 config: AnnotationConfig = AnnotationConfig()):
    slides, notes_file, output = Path(slides_path), Path(notes_path), Path(output_dir)
    if not slides.is_file() or slides.suffix.casefold() != ".pdf":
        raise InputError("Annotation source must be an existing PDF.")
    try:
        notes = NotesDocument.model_validate_json(notes_file.read_text(encoding="utf-8"))
    except Exception:
        raise InputError("Annotation notes are missing or invalid.") from None
    output.mkdir(parents=True, exist_ok=True)
    paths = {"pdf": output / "annotated_slides.pdf", "layout": output / "annotation_layout.json",
             "review": output / "annotation_review.md", "qa": output / "annotation_qa.json"}
    layout = build_layout(slides, notes, config)
    write_json(paths["layout"], layout)
    if any(page.layout_status == "layout_overflow" for page in layout.pages):
        raise AnnotationError("Annotation layout overflowed; no clipped PDF was produced. Review annotation_layout.json.")
    _render_pdf(slides, paths["pdf"], layout, config)
    qa = run_qa(slides, paths["pdf"], layout, notes)
    write_json(paths["qa"], qa)
    previews = _render_previews(paths["pdf"], output, layout, config)
    paths["review"].write_text(review_markdown(layout, qa, previews), encoding="utf-8")
    if not qa.passed:
        raise AnnotationError("Annotated PDF was generated but deterministic QA failed. Review annotation_qa.json.")
    return paths
