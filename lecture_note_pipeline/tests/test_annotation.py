import json
from pathlib import Path
import tempfile
import unittest

import pymupdf

from lecture_note_pipeline.annotation import annotate_pdf
from lecture_note_pipeline.annotation_layout import build_layout
from lecture_note_pipeline.cli import main as cli_main
from lecture_note_pipeline.config import AnnotationConfig
from lecture_note_pipeline.models import NoteBullet, NoteEvidence, NotesDocument, SlideNotes


class AnnotationTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.pdf = self.root / "slides.pdf"
        document = pymupdf.open()
        for number in range(1, 4):
            page = document.new_page(width=960, height=540)
            page.insert_text((60, 80), f"Original slide {number}", fontsize=30)
            page.draw_rect((60, 120, 500, 400), color=(0, 0, 0), fill=(.8, .9, 1))
        document.save(self.pdf)
        document.close()
        evidence = [NoteEvidence(segment_id="seg_0001", start_s=12, end_s=34)]
        self.notes = NotesDocument(fingerprint="notes-fixture", notes_model="fixture", slides=[
            SlideNotes(slide_number=1, status="no_additional_content", bullets=[]),
            SlideNotes(slide_number=2, status="notes_added", bullets=[NoteBullet(
                text="Árvíztűrő tükörfúrógép és ΔG magyarázat.", evidence=evidence,
                exam_critical=False)]),
            SlideNotes(slide_number=3, status="notes_added", bullets=[
                NoteBullet(text="Közönséges kiegészítés.", evidence=evidence, exam_critical=False),
                NoteBullet(text="Ezt vizsgán tudni kell.", evidence=evidence, exam_critical=True)])])
        self.notes_path = self.root / "notes.json"
        self.notes_path.write_text(self.notes.model_dump_json(indent=2), encoding="utf-8")

    def layout(self, notes=None, config=AnnotationConfig()):
        return build_layout(self.pdf, notes or self.notes, config)

    def render(self, directory="out"):
        return annotate_pdf(self.pdf, self.notes_path, self.root / directory)

    def test_no_content_slide_remains_original_geometry(self):
        page = self.layout().pages[0]
        self.assertFalse(page.modified)
        self.assertEqual((page.output_width, page.output_height), (960, 540))

    def test_notes_added_slide_gets_widened_geometry(self):
        page = self.layout().pages[1]
        self.assertTrue(page.modified)
        self.assertEqual(page.output_width, 1340)

    def test_header_and_provenance_rendered(self):
        paths = self.render()
        with pymupdf.open(paths["pdf"]) as document:
            text = document[1].get_text("text")
        self.assertIn("JEGYZETEK", text)
        self.assertNotIn("HANGANYAGBÓL", text)
        self.assertNotIn("VIZSGÁRA FONTOS", text)
        self.assertIn("2. dia", text.replace("\xa0", " "))
        self.assertIn("00:12", text)

    def test_one_ordinary_box(self):
        boxes = self.layout().pages[1].boxes
        self.assertEqual(len(boxes), 1)
        self.assertEqual((boxes[0].category, boxes[0].importance), ("", "ordinary"))
        self.assertEqual(boxes[0].body_font_size, 11.0)

    def test_all_bullets_share_one_column_without_importance_groups(self):
        boxes = self.layout().pages[2].boxes
        self.assertEqual(len(boxes), 1)
        self.assertEqual(len(boxes[0].bullets), 2)

    def test_category_color_mapping_is_deterministic(self):
        first, second = self.layout(), self.layout()
        self.assertEqual(first.pages[2].boxes[0].palette_key, second.pages[2].boxes[0].palette_key)

    def test_text_fit_shrinks_within_bounds(self):
        evidence = [NoteEvidence(segment_id="s", start_s=0, end_s=10)]
        long = " ".join(["magyarázat"] * 180)
        notes = self.notes.model_copy(update={"slides": [self.notes.slides[0],
            SlideNotes(slide_number=2, status="notes_added", bullets=[
                NoteBullet(text=long, evidence=evidence, exam_critical=False)]), self.notes.slides[2]]})
        page = self.layout(notes).pages[1]
        self.assertEqual(page.layout_status, "fit")
        self.assertLess(page.boxes[0].body_font_size, AnnotationConfig().preferred_body_font_size)
        self.assertGreaterEqual(page.boxes[0].body_font_size, AnnotationConfig().minimum_body_font_size)

    def test_overflow_detected_without_rendering_clipped_pdf(self):
        evidence = [NoteEvidence(segment_id="s", start_s=0, end_s=10)]
        huge = " ".join(["hosszú"] * 1600)
        notes = self.notes.model_copy(update={"slides": [self.notes.slides[0],
            SlideNotes(slide_number=2, status="notes_added", bullets=[
                NoteBullet(text=huge, evidence=evidence, exam_critical=False)]), self.notes.slides[2]]})
        page = self.layout(notes).pages[1]
        self.assertEqual(page.layout_status, "layout_overflow")

    def test_no_box_overlap(self):
        boxes = self.layout().pages[2].boxes
        self.assertEqual(len(boxes), 1)

    def test_unicode_hungarian_accents_are_extractable(self):
        paths = self.render()
        with pymupdf.open(paths["pdf"]) as document:
            text = document[1].get_text("text")
        self.assertIn("Árvíztűrő", text)
        self.assertIn("ΔG", text)

    def test_provenance_mapping(self):
        bullet = self.layout().pages[1].boxes[0].bullets[0]
        self.assertEqual(bullet.note_id, "slide-2-note-1")
        self.assertEqual(bullet.evidence[0].segment_id, "seg_0001")

    def test_page_count_preserved(self):
        paths = self.render()
        with pymupdf.open(paths["pdf"]) as document:
            self.assertEqual(document.page_count, 3)

    def test_original_slide_region_preserved(self):
        paths = self.render()
        qa = json.loads(paths["qa"].read_text(encoding="utf-8"))
        self.assertTrue(all(page["checks"]["original_region_preserved"] for page in qa["pages"]))

    def test_repeated_run_has_deterministic_layout_metadata(self):
        first, second = self.render("one"), self.render("two")
        self.assertEqual(first["layout"].read_bytes(), second["layout"].read_bytes())
        with pymupdf.open(first["pdf"]) as left, pymupdf.open(second["pdf"]) as right:
            self.assertEqual(left.page_count, right.page_count)
            for left_page, right_page in zip(left, right):
                self.assertEqual(left_page.rect, right_page.rect)
                self.assertEqual(left_page.get_text("text"), right_page.get_text("text"))
                self.assertEqual(left_page.get_pixmap(matrix=pymupdf.Matrix(.25, .25), alpha=False).samples,
                                 right_page.get_pixmap(matrix=pymupdf.Matrix(.25, .25), alpha=False).samples)

    def test_cli_annotation_command(self):
        target = self.root / "cli"
        result = cli_main(["annotate", "--slides", str(self.pdf), "--notes", str(self.notes_path),
                           "--out", str(target)])
        self.assertEqual(result, 0)
        self.assertTrue((target / "annotated_slides.pdf").is_file())

    def test_import_boundary_independent(self):
        source = (Path(__file__).parents[1] / "annotation.py").read_text(encoding="utf-8")
        for forbidden in ("companion", "materials", "moodle", "neptun", "PySide"):
            self.assertNotIn(forbidden, source)

    def test_annotation_stage_has_no_llm_or_api_call(self):
        package = Path(__file__).parents[1]
        source = "\n".join((package / name).read_text(encoding="utf-8") for name in
                           ("annotation.py", "annotation_layout.py", "annotation_qa.py"))
        self.assertNotIn("OpenAI", source)
        self.assertNotIn("request_visual", source)
        self.render()


if __name__ == "__main__":
    unittest.main()
