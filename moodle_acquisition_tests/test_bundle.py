import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from moodle_acquisition.audio import segment_plan, segment_audio
from moodle_acquisition.auth import BASE, MoodleError
from moodle_acquisition.bundle import create_bundle
from moodle_acquisition.dates import annotate, evidence, resolve_date, resource_evidence, course_years
from moodle_acquisition.errors import ErrorCode as E, ResolutionError
from moodle_acquisition.lecture_resolver import (date_range, dated_candidates, resolve_lecture,
    select_course, select_lecture, select_resources, ResolvedLecture)
from moodle_acquisition.models import Course, Lecture, LectureArea
from moodle_acquisition.parsing import lectures, resource

COURSE = Course(42, 'Example course', BASE + 'course/view.php?id=42')


def lecture(day='2026-09-17', recording='kaltura'):
    slides = resource('Slides', BASE + 'pluginfile.php/1/slides.pdf')
    url = ('https://kaltura.semmelweis.hu/media/example/1_example' if recording == 'kaltura'
           else BASE + 'pluginfile.php/1/recording.' + recording)
    result = Lecture('Lecture', resources=[slides, resource('Recording', url)],
                     date_evidence=evidence(day, 'lecture_container_text'))
    return annotate(result)


class DateTests(unittest.TestCase):
    def test_required_formats(self):
        for text in ('2026.09.17.', '2026.09.17', '2026-09-17', '2026/09/17', 'slides_20260917.pdf'):
            with self.subTest(text=text):
                self.assertEqual(evidence(text, 'filename')[0].date, '2026-09-17')

    def test_invalid_dates_and_arbitrary_numbers(self):
        for text in ('20260230', '20261301', '1202609179', '12345678', '2026-02-29', '2026/09-17'):
            self.assertEqual(evidence(text, 'filename'), [])

    def test_leap_year(self):
        self.assertEqual(evidence('20240229', 'filename')[0].date, '2024-02-29')

    def test_label_container_inheritance(self):
        found = lectures('''<li class="activity modtype_label" data-title="Lecture">
        <p>2026.09.17.</p><a href="/moodle/pluginfile.php/1/a.pdf">Slides</a>
        <a href="https://kaltura.semmelweis.hu/media/example/1_example">Recording</a></li>''', BASE)
        self.assertEqual(found[0].date, '2026-09-17')
        self.assertEqual(resolve_date(found[0].resources[1].date_evidence)[0], '2026-09-17')

    def test_data_title_date_inherited_by_children(self):
        found = lectures('''<li class="activity modtype_label" data-title="Lecture 2026-09-17">
        <a href="https://kaltura.semmelweis.hu/media/example/1_example">Recording</a></li>''', BASE)
        self.assertEqual(resolve_date(found[0].resources[0].date_evidence)[0], '2026-09-17')

    def test_nearest_ancestor(self):
        found = lectures('''<li class="section"><h3>2026.09.01.</h3><ul>
        <li class="section"><h3>2026.09.17.</h3><ul>
        <li class="activity modtype_resource"><a href="/moodle/pluginfile.php/1/a.pdf">Slides</a></li>
        </ul></li></ul></li>''', BASE)
        self.assertEqual(found[0].date, '2026-09-17')
        self.assertTrue(any(e.source_type == 'ancestor_container_text' for e in found[0].date_evidence))

    def test_biophysics_subsection_context(self):
        found = lectures('''<li class="activity modtype_subsection" data-title="Lecture one">
        <div class="summary">2026-09-15</div><ul><li class="activity modtype_url">
        <a href="/moodle/mod/url/view.php?id=10">Recording</a></li></ul></li>''', BASE)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].date, '2026-09-15')

    def test_filename_and_path_evidence(self):
        items = resource_evidence('', BASE + 'pluginfile.php/1/2026-09-17/slides_20260917.pdf')
        self.assertEqual({e.source_type for e in items}, {'filename', 'stable_url_path'})
        self.assertEqual(resolve_date(items), ('2026-09-17', None))

    def test_short_filename_requires_explicit_matching_year(self):
        url = BASE + 'pluginfile.php/1/01_A_260907_0958.mp3'
        self.assertEqual(resource_evidence('', url), [])
        items = resource_evidence('', url, course_years('Anatomy 2026/27/1'))
        self.assertEqual(resolve_date(items), ('2026-09-07', None))
        self.assertEqual(items[0].origin, 'course_year:2026')
        self.assertEqual(resource_evidence('', url, {2025}), [])

    def test_moodle_numeric_context_id_not_a_date(self):
        self.assertEqual(resource_evidence('', BASE + 'pluginfile.php/20260917/a.pdf'), [])

    def test_not_found(self):
        self.assertEqual(resolve_date([]), (None, 'DATE_NOT_FOUND'))

    def test_ambiguous(self):
        self.assertEqual(resolve_date(evidence('2026-09-17 or 2026-09-18', 'lecture_container_text')),
                         (None, 'DATE_AMBIGUOUS'))

    def test_conflict(self):
        items = evidence('2026-09-17', 'lecture_container_text') + evidence('20260918', 'filename')
        self.assertEqual(resolve_date(items), (None, 'DATE_CONFLICT'))

    def test_wrapper_context_conflicts_with_filename(self):
        items = evidence('2026-09-17', 'ancestor_container_text', distance=1) + evidence('20260918', 'filename')
        self.assertEqual(resolve_date(items), (None, 'DATE_CONFLICT'))

    def test_provenance_only_keeps_date_token(self):
        items = evidence('private synthetic text 2026-09-17 private', 'lecture_container_text')
        self.assertEqual(items[0].source_text, '2026-09-17')

    def test_anatomy_folder_date_projection(self):
        folder = Lecture('Curriculum', metadata={'data-modtype': 'folder'}, resources=[
            resource('Slides', BASE + 'pluginfile.php/1/slides_20260917.pdf', 'folder'),
            resource('Recording', BASE + 'pluginfile.php/1/audio_20260917.mp3', 'folder'),
            resource('Other slides', BASE + 'pluginfile.php/1/slides_20260918.pdf', 'folder')])
        found = select_lecture([folder], '2026-09-17', '2026-09-17')
        self.assertEqual([r.kind for r in found.resources], ['pdf', 'mp3'])


class SelectionTests(unittest.TestCase):
    def assert_code(self, code, function, *args, **kwargs):
        with self.assertRaises(ResolutionError) as error:
            function(*args, **kwargs)
        self.assertEqual(error.exception.code, code)
        return error.exception

    def test_one_exact_date(self):
        result = select_lecture([lecture()], '2026-09-17', '2026-09-17')
        self.assertEqual(result.date, '2026-09-17')

    def test_absent_lecture(self):
        self.assert_code(E.LECTURE_NOT_FOUND, select_lecture, [lecture()], '2026-10-01', '2026-10-01')

    def test_multiple_same_date(self):
        error = self.assert_code(E.LECTURE_AMBIGUOUS, select_lecture, [lecture(), lecture()], '2026-09-17', '2026-09-17')
        self.assertEqual(len(error.candidates), 2)

    def test_range_single(self):
        self.assertEqual(select_lecture([lecture()], '2026-09-14', '2026-09-20').date, '2026-09-17')

    def test_range_multiple(self):
        self.assert_code(E.LECTURE_AMBIGUOUS, select_lecture, [lecture(), lecture('2026-09-18')], '2026-09-14', '2026-09-20')

    def test_course_not_found(self):
        self.assert_code(E.COURSE_NOT_FOUND, select_course, [COURSE], query='missing')

    def test_course_ambiguous(self):
        self.assert_code(E.COURSE_AMBIGUOUS, select_course, [COURSE, Course(43, 'Example two', '')], query='Example')

    def test_course_id(self):
        self.assertEqual(select_course([COURSE], course_id=42), COURSE)

    def test_missing_date(self):
        self.assert_code(E.DATE_NOT_FOUND, select_lecture, [Lecture('Undated')], '2026-09-17', '2026-09-17')

    def test_conflicting_candidate_blocks_unique_match(self):
        bad = lecture()
        bad.date_evidence += evidence('20260918', 'filename')
        self.assert_code(E.DATE_CONFLICT, select_lecture, [lecture(), bad], '2026-09-17', '2026-09-17')

    def test_slides_not_found(self):
        item = lecture()
        item.resources = item.resources[1:]
        self.assert_code(E.SLIDES_NOT_FOUND, select_resources, COURSE, item)

    def test_slides_ambiguous(self):
        item = lecture()
        item.resources.append(resource('Another', BASE + 'pluginfile.php/1/other.pptx'))
        self.assert_code(E.SLIDES_AMBIGUOUS, select_resources, COURSE, item)

    def test_recording_not_found(self):
        item = lecture()
        item.resources = item.resources[:1]
        self.assert_code(E.RECORDING_NOT_FOUND, select_resources, COURSE, item)

    def test_recording_ambiguous(self):
        item = lecture()
        item.resources.append(resource('Another', BASE + 'pluginfile.php/1/other.mp3'))
        self.assert_code(E.RECORDING_AMBIGUOUS, select_resources, COURSE, item)

    def test_pdf_kaltura_and_mp3(self):
        for kind in ('kaltura', 'mp3'):
            result = select_resources(COURSE, lecture(recording=kind))
            self.assertEqual((result.slides.kind, result.recording.kind), ('pdf', kind))

    def test_invalid_date_request(self):
        for args in ({}, {'exact': 'today'}, {'start': '2026-09-20', 'end': '2026-09-14'}, {'exact': '20260917'}):
            self.assert_code(E.INVALID_REQUEST, date_range, **args)

    def test_area_outcomes(self):
        client = Mock()
        client.list_courses.return_value = [COURSE]
        client.inspect.return_value = (COURSE, [])
        self.assert_code(E.LECTURE_AREA_NOT_FOUND, resolve_lecture, client, course_id=42, exact='2026-09-17')
        client.inspect.return_value = (COURSE, [LectureArea('Lectures', 'section', ''), LectureArea('Past lectures', 'section', '')])
        self.assert_code(E.LECTURE_AREA_AMBIGUOUS, resolve_lecture, client, course_id=42, exact='2026-09-17')

    def test_resource_discovery_failure(self):
        client = Mock()
        client.list_courses.side_effect = MoodleError('synthetic')
        self.assert_code(E.RESOURCE_RESOLUTION_FAILED, resolve_lecture, client, course_id=42, exact='2026-09-17')

    def test_programmatic_resolution_success(self):
        client = Mock()
        client.list_courses.return_value = [COURSE]
        client.inspect.return_value = COURSE, [LectureArea('Lectures', 'section', COURSE.url)]
        client.list_lectures.return_value = [lecture()]
        found = resolve_lecture(client, query='example', start='2026-09-14', end='2026-09-20')
        self.assertEqual(found.lecture.date, '2026-09-17')

    def test_cli_structured_error_before_authentication(self):
        from moodle_acquisition.__main__ import main
        import io
        with patch('sys.argv', ['moodle_session.py', 'bundle', '--course-id', '42', '--date', 'today']), \
                patch('sys.stderr', new_callable=io.StringIO) as output, \
                patch('moodle_acquisition.__main__.MoodleClient.connect') as connect:
            with self.assertRaises(SystemExit):
                main()
        self.assertEqual(json.loads(output.getvalue())['error']['code'], 'INVALID_REQUEST')
        connect.assert_not_called()


class SegmentationTests(unittest.TestCase):
    def test_short(self):
        self.assertEqual(segment_plan(400), [(0., 400.)])

    def test_thirty_minutes(self):
        self.assertEqual(segment_plan(1800), [(0., 905.), (900., 1800.)])

    def test_overlap(self):
        parts = segment_plan(2800)
        self.assertTrue(all(a[1] - b[0] == 5 for a, b in zip(parts, parts[1:])))

    def test_rounding_tail(self):
        self.assertEqual(len(segment_plan(1805.01)), 2)
        self.assertEqual(segment_plan(900), [(0., 900.)])

    def test_metadata_matches_files(self):
        with tempfile.TemporaryDirectory() as directory:
            def encode(source, target, start, length):
                Path(target).write_bytes(b'audio')
                return target
            with patch('moodle_acquisition.audio.duration', side_effect=[1800, 905.02, 900.02]), \
                    patch('moodle_acquisition.audio.encode', side_effect=encode):
                segments = segment_audio('synthetic.mp3', directory)
            self.assertEqual([s['filename'] for s in segments], ['audio_part_01.mp3', 'audio_part_02.mp3'])
            self.assertTrue(all((Path(directory) / s['filename']).is_file() for s in segments))

    def test_failure_explicit(self):
        with patch('moodle_acquisition.audio.shutil.which', return_value=None):
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / 'input.mp3'
                path.write_bytes(b'synthetic')
                with self.assertRaises(ResolutionError) as error:
                    segment_audio(path, directory)
                self.assertEqual(error.exception.code, E.AUDIO_SEGMENTATION_FAILED)


class BundleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.client = Mock(base=BASE)
        self.resolved = select_resources(COURSE, lecture())
        self.patches = []
        def start(name, **kwargs):
            p = patch('moodle_acquisition.bundle.' + name, **kwargs)
            self.patches.append(p)
            return p.start()
        self.addCleanup(lambda: [p.stop() for p in reversed(self.patches)])
        start('tool', return_value='synthetic-tool')
        def download(session, url, directory, **kwargs):
            path = Path(directory) / url.rsplit('/', 1)[-1]
            path.write_bytes(b'file')
            return path
        def acquire(item, destination, **kwargs):
            Path(destination).write_bytes(b'audio')
            return Path(destination)
        def segment(source, directory):
            (Path(directory) / 'audio_part_01.mp3').write_bytes(b'audio')
            return [{'filename': 'audio_part_01.mp3', 'start_seconds': 0., 'end_seconds': 400., 'encoded_duration_seconds': 400.}]
        self.download = start('download_file', side_effect=download)
        self.acquire = start('acquire_kaltura_audio', side_effect=acquire)
        self.segment = start('segment_audio', side_effect=segment)

    def test_metadata_bundle_security(self):
        self.resolved.recording.metadata['unapproved'] = 'synthetic-private-value'
        directory = create_bundle(self.client, self.resolved, self.root)
        metadata = json.loads((directory / 'metadata.json').read_text(encoding='utf-8'))
        self.assertEqual(metadata['lecture']['date'], '2026-09-17')
        self.assertTrue(metadata['lecture']['date_evidence'])
        self.assertEqual(metadata['recording']['entry_id'], '1_example')
        self.assertNotIn('synthetic-private-value', json.dumps(metadata))
        self.assertEqual({p.name for p in directory.iterdir()}, {'slides.pdf', 'metadata.json', 'audio_part_01.mp3'})

    def test_failure_not_published(self):
        keep = self.root / 'existing.txt'
        keep.write_text('keep')
        self.segment.side_effect = ResolutionError(E.AUDIO_SEGMENTATION_FAILED, 'synthetic')
        with self.assertRaises(ResolutionError):
            create_bundle(self.client, self.resolved, self.root)
        self.assertEqual(list(self.root.iterdir()), [keep])

    def test_existing_bundle_preserved(self):
        first = create_bundle(self.client, self.resolved, self.root)
        second = create_bundle(self.client, self.resolved, self.root)
        self.assertNotEqual(first, second)
        self.assertTrue((first / 'metadata.json').is_file())

    def test_direct_mp3(self):
        resolved = select_resources(COURSE, lecture(recording='mp3'))
        create_bundle(self.client, resolved, self.root)
        self.acquire.assert_not_called()
        self.assertEqual(self.download.call_count, 2)

    def test_direct_video_audio_normalization(self):
        resolved = select_resources(COURSE, lecture(recording='mp4'))
        def encode(source, target):
            Path(target).write_bytes(b'audio')
            return target
        with patch('moodle_acquisition.bundle.encode', side_effect=encode) as converter:
            directory = create_bundle(self.client, resolved, self.root)
        converter.assert_called_once()
        self.assertFalse(list(directory.rglob('*.mp4')))

    def test_download_failure(self):
        self.download.side_effect = MoodleError('synthetic')
        with self.assertRaises(ResolutionError) as error:
            create_bundle(self.client, self.resolved, self.root)
        self.assertEqual(error.exception.code, E.DOWNLOAD_FAILED)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_kaltura_failure(self):
        self.acquire.side_effect = MoodleError('synthetic')
        with self.assertRaises(ResolutionError) as error:
            create_bundle(self.client, self.resolved, self.root)
        self.assertEqual(error.exception.code, E.KALTURA_ACQUISITION_FAILED)
        self.assertEqual(list(self.root.iterdir()), [])


if __name__ == '__main__':
    unittest.main()
