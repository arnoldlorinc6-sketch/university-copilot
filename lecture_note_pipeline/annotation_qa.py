from pathlib import Path

from .annotation_layout import font_files
from .models import (AnnotationLayoutDocument, AnnotationPageQA, AnnotationQADocument,
                     NotesDocument)


def _overlap(first, second):
    return not (first.x1 <= second.x0 or second.x1 <= first.x0
                or first.y1 <= second.y0 or second.y1 <= first.y0)


def _visual_match(source_page, output_page, layout):
    import pymupdf
    matrix = pymupdf.Matrix(.5, .5)
    clip = pymupdf.Rect(0, 0, layout.original_width, layout.original_height)
    source = source_page.get_pixmap(matrix=matrix, alpha=False)
    output = output_page.get_pixmap(matrix=matrix, alpha=False, clip=clip)
    if source.width != output.width or source.height != output.height or len(source.samples) != len(output.samples):
        return False, False
    samples_a, samples_b = source.samples, output.samples
    difference = sum(abs(a - b) for a, b in zip(samples_a, samples_b)) / max(1, len(samples_a))
    nonwhite = sum(value < 245 for value in samples_b) / max(1, len(samples_b))
    return difference <= 1.5, nonwhite > .002


def run_qa(source_path: str | Path, output_path: str | Path, layout: AnnotationLayoutDocument,
           notes: NotesDocument) -> AnnotationQADocument:
    import pymupdf
    regular, bold = font_files()
    fonts = (pymupdf.Font(fontfile=str(regular)), pymupdf.Font(fontfile=str(bold)))
    hungarian = "ÁÉÍÓÖŐÚÜŰáéíóöőúüűΔ"
    glyphs_ok = all(any(font.has_glyph(ord(char)) for font in fonts) for char in hungarian)
    pages, overflow = [], []
    with pymupdf.open(source_path) as source, pymupdf.open(output_path) as output:
        count_ok = source.page_count == output.page_count == len(layout.pages)
        for index, page_layout in enumerate(layout.pages):
            source_page, output_page = source[index], output[index]
            boxes = page_layout.boxes
            no_overlap = all(not _overlap(first.rect, second.rect)
                             for position, first in enumerate(boxes) for second in boxes[position + 1:])
            in_bounds = all(box.rect.x0 >= page_layout.original_width
                and box.rect.x1 <= page_layout.output_width and box.rect.y0 >= 0
                and box.rect.y1 <= page_layout.output_height for box in boxes)
            expected_ids = {f"slide-{index + 1}-note-{number}"
                for number, _bullet in enumerate(notes.slides[index].bullets, 1)}
            rendered_ids = {bullet.note_id for box in boxes for bullet in box.bullets}
            preserved, nonblank = _visual_match(source_page, output_page, page_layout)
            extracted = output_page.get_text("text")
            checks = {
                "page_count_preserved": count_ok,
                "geometry_correct": (abs(output_page.rect.width - page_layout.output_width) < .01
                    and abs(output_page.rect.height - page_layout.output_height) < .01),
                "unchanged_page_original_size": (page_layout.modified
                    or (abs(output_page.rect.width - source_page.rect.width) < .01
                        and abs(output_page.rect.height - source_page.rect.height) < .01)),
                "modified_page_widened": (not page_layout.modified
                    or output_page.rect.width > source_page.rect.width),
                "original_region_preserved": preserved,
                "original_region_nonblank": nonblank,
                "text_inside_column": in_bounds,
                "boxes_do_not_overlap": no_overlap,
                "boxes_inside_page": in_bounds,
                "text_not_clipped": page_layout.layout_status != "layout_overflow",
                "no_empty_box": all(box.bullets for box in boxes),
                "bullet_provenance_complete": rendered_ids == expected_ids,
                "header_present": (not page_layout.modified or page_layout.header in extracted),
                "hungarian_unicode_font_supported": glyphs_ok,
            }
            if page_layout.layout_status == "layout_overflow":
                overflow.append(index + 1)
            warnings = [name for name, passed in checks.items() if not passed]
            pages.append(AnnotationPageQA(slide_number=index + 1, modified=page_layout.modified,
                passed=all(checks.values()), checks=checks, warnings=warnings))
    return AnnotationQADocument(passed=all(page.passed for page in pages), page_count=len(pages),
        modified_pages=sum(page.modified for page in pages), overflow_pages=overflow, pages=pages)
