"""Offline Materials fixtures and synthetic media. No credentials or live endpoints."""
from contextlib import contextmanager
from dataclasses import replace, asdict
from datetime import date, datetime, timedelta
import hashlib
import json
import os
from pathlib import Path
import tempfile
from threading import Event
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch, Mock

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
from PySide6.QtWidgets import QApplication, QMessageBox
from PySide6.QtCore import QTimer
from materials.models import *
from materials.discovery import Discovery, component, match, prune
from materials.timeline import (SemesterRange, SemesterReader, RangeStore, weeks, windows, occurrences,
                                lecture_number_dates, Coverage, Timeline)
from materials.artifacts import ArtifactStore, bundle_key, prefix, folder_name, lecture_key
from materials.acquisition import acquire, segment, preflight, executable, recording_files, run_process
from materials.service import MaterialsService
from materials.storage_migration import migrate_notes, clear_legacy_downloads
from companion.materials_view import MaterialsView
from companion.moodle_controller import MoodleSessionController, MoodleAuthState
from companion.controller import SessionController
from academic.models import subject, MoodleCandidate
from academic.bindings import BindingStore
from moodle_acquisition.client import MoodleClient
from moodle_acquisition.parsing import resource
from moodle_acquisition.dates import evidence
from moodle_acquisition.auth import BASE
from moodle_acquisition.download import download_file, safe_filename

TARGET = MaterialTarget('subject', 'Árvíztűrő előadás', 'term', '2026/27/1', 'binding:revision', 42,
                        date(2026, 9, 14), date(2026, 9, 20))
AUTH = '<a href="/moodle/login/logout.php">Logout</a>'
CONFIG = '<script>M.cfg={"sesskey":"SYNTHETIC_SECRET","courseContextId":600};</script>'


class Response:
    def __init__(self, url='', text='', data=None, status=200, headers=None, content=None):
        self.url, self.text, self.data, self.status_code = url, text, data, status
        self.headers = headers or {}
        self.content = text.encode() if content is None else content
        self.encoding = 'utf-8'
        self.closed = False
    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError('SYNTHETIC_SECRET')
    def json(self):
        return self.data
    def iter_content(self, chunk_size):
        for i in range(0, len(self.content), chunk_size):
            yield self.content[i:i+chunk_size]
    def close(self):
        self.closed = True
    def __enter__(self):
        return self
    def __exit__(self, *args):
        self.close()


def cm(mid, title, kind='resource', sid=900, **kw):
    return dict(id=str(mid), name=title, module=kind, sectionid=str(sid), visible=True, uservisible=True,
                url=BASE + f'mod/{kind}/view.php?id={mid}') | kw


class Fixture:
    def __init__(self):
        self.sections = [dict(id='900', title='Előadások 2026-09-15', visible=True)]
        self.modules = [cm(10, 'Diák'), cm(11, '2024 recording', 'url')]
        self.format = 'topics'
        self.page = self.fragment = ''
        self.responses = {}
        self.calls = []
        self.closed = False
    def close(self):
        self.closed = True
    def request(self, method, url, **kw):
        self.calls.append((method, url, kw))
        assert kw.get('allow_redirects') is False
        if url in self.responses:
            value = self.responses[url]
            if isinstance(value, Exception):
                raise value
            return value
        if method == 'POST':
            call = kw['json'][0]
            if call['methodname'] == 'core_courseformat_get_state':
                data = dict(course={'id': '42'}, section=self.sections, cm=self.modules)
            elif call['methodname'] == 'core_get_fragment':
                data = dict(html=self.fragment)
            else:
                raise AssertionError('Write or unexpected endpoint')
            return Response(url, data=[dict(error=False, data=data)])
        if url == BASE + 'course/view.php?id=42':
            return Response(url, f'<body class="format-{self.format}">{AUTH}{CONFIG}{self.page}</body>')
        if url == BASE + 'mod/resource/view.php?id=10':
            return Response(url, status=303, headers={'Location': BASE + 'pluginfile.php/123/mod_resource/content/1/slides.pdf'})
        if url == BASE + 'mod/url/view.php?id=11':
            return Response(url, status=303, headers={'Location': 'https://kaltura.semmelweis.hu/media/Lecture/1_abc123'})
        if 'pluginfile.php/' in url:
            return Response(url, content=b'%PDF-1.7 synthetic fixture', headers={'Content-Type': 'application/pdf'})
        raise AssertionError('Unexpected read')


class Base(unittest.TestCase):
    def setUp(self):
        self.addCleanup(patch.stopall)
        patch('socket.socket.connect', side_effect=AssertionError('Offline')).start()
        patch('dotenv.load_dotenv', side_effect=AssertionError('No credentials')).start()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)


class DiscoveryChecks(Base):
    def setUp(self):
        super().setUp()
        self.fixture = Fixture()
        self.reader = Discovery(MoodleClient(self.fixture))
    def search(self, target=TARGET):
        return self.reader.search(target)
    def test_topics_independent_both_and_no_media_reads(self):
        result = self.search()
        self.assertEqual((result.slides.status, result.recording.status), ('found', 'found'), result)
        self.assertFalse(any('pluginfile.php/' in url or 'kaltura.' in url for _, url, _ in self.fixture.calls))
    def test_neither_valid(self):
        self.fixture.modules = []
        r = self.search()
        self.assertEqual((r.slides.status, r.recording.status), ('not_found', 'not_found'))
    def test_slides_only(self):
        self.fixture.modules = self.fixture.modules[:1]
        r = self.search()
        self.assertEqual((r.slides.status, r.recording.status), ('found', 'not_found'))
    def test_recording_only(self):
        self.fixture.modules = self.fixture.modules[1:]
        r = self.search()
        self.assertEqual((r.slides.status, r.recording.status), ('not_found', 'found'))
    def test_hidden_module_not_traversed(self):
        self.fixture.modules[0]['uservisible'] = False
        self.assertEqual(self.search().slides.status, 'not_found')
        self.assertFalse(any(url.endswith('id=10') for _, url, _ in self.fixture.calls))
    def test_hidden_parent_not_traversed(self):
        self.fixture.sections[0]['visible'] = False
        self.assertEqual(self.search().slides.status, 'not_found')
    def test_hidden_embedded_activity_pruned(self):
        self.fixture.modules.append(cm(12, 'private', visible=False))
        self.fixture.page = '<li class="activity modtype_label" id="module-10"><a href="' + BASE + 'mod/resource/view.php?id=12">private</a></li>'
        self.search()
        self.assertFalse(any(url.endswith('id=12') for _, url, _ in self.fixture.calls))
    def test_nested_collapsed_section(self):
        self.fixture.sections.append(dict(id='901', title='1. előadás', parentsectionid=900, visible=True))
        for m in self.fixture.modules:
            m['sectionid'] = '901'
        result = self.search()
        self.assertEqual(result.slides.status, 'found')
        self.assertEqual(result.slides.candidates[0].section_id, 901)
    def test_tiles_fragment_groups_dated_label(self):
        self.fixture.format = 'tiles'
        self.fixture.sections[0]['title'] = 'Előadások'
        self.fixture.modules = [cm(20, 'Lecture', 'label')]
        self.fixture.fragment = '<li class="activity modtype_label" id="module-20"><strong>2026-09-15 előadás</strong><a href="' + BASE + 'pluginfile.php/100/a.pdf">Diák</a></li>'
        result = self.search()
        self.assertEqual(result.slides.status, 'found', result)
        self.assertEqual(result.slides.candidates[0].section_id, 900)
    def test_arbitrary_pdf_requires_manual(self):
        self.fixture.sections[0]['title'] = 'Reference 2026-09-15'
        self.assertEqual(self.search().slides.status, 'unresolved')
    def test_undated_topic_manual(self):
        self.fixture.sections[0]['title'] = 'Data Security'
        r = self.search(replace(TARGET, undated=True, start=None, end=None))
        self.assertEqual(r.slides.candidates[0].match_status, 'manual')
        self.assertEqual(r.slides.candidates[0].date_evidence, ())
    def test_number_without_anchor_unresolved(self):
        self.fixture.sections[0]['title'] = '4. előadás'
        self.assertEqual(self.search().slides.status, 'unresolved')
    def test_explicit_number_anchor(self):
        item = resource('slides', BASE + 'pluginfile.php/1/a.pdf')
        result = match(TARGET, [], item, True, title='Lecture 4', number_dates={4: date(2026,9,15)})
        self.assertEqual(result[0], 'numbered')
        self.assertIn(('2026-09-15', 'lecture_number_calendar'), result[2])

    def test_discovery_consumes_target_number_map(self):
        self.fixture.sections[0]['title'] = '4. előadás'
        result = self.search(replace(TARGET, number_dates=((4, date(2026,9,15)),)))
        self.assertEqual(result.slides.status, 'found')
        self.assertEqual(result.slides.candidates[0].match_status, 'numbered')

    def test_number_anchor_for_other_occurrence_is_excluded(self):
        item = resource('slides', BASE + 'pluginfile.php/1/a.pdf')
        target = replace(TARGET, occurrence_date=date(2026, 9, 15))
        result = match(target, [], item, True, title='6. előadás',
                       number_dates={6: date(2026, 10, 13)})
        self.assertEqual(result[0], 'excluded')
    def test_strict_resource_title_date(self):
        self.fixture.sections[0]['title'] = 'Előadások'
        self.fixture.modules[0]['name'] = '2026-09-15 Diák'
        self.assertEqual(self.search().slides.status, 'found')
    def test_same_day_occurrences_manual(self):
        r = self.search(replace(TARGET, occurrence_id='one', occurrence_date=date(2026,9,15), same_day_count=2))
        self.assertEqual(r.slides.candidates[0].match_status, 'manual')
    def test_old_recording_current_context(self):
        r = self.search()
        self.assertEqual(r.recording.status, 'found')
    def test_date_conflict_preserved(self):
        self.fixture.modules[0]['name'] = '2026-09-16 Diák'
        self.assertEqual(self.search().slides.candidates[0].match_status, 'manual')
    def test_other_week_not_downloaded(self):
        r = self.search(replace(TARGET, start=date(2026,10,1), end=date(2026,10,7)))
        self.assertEqual(r.slides.status, 'not_found')
        # Metadata wrappers must resolve before target filtering. No media GETs.
        self.assertFalse(any('pluginfile.php/' in url or 'kaltura.' in url for _, url, _ in self.fixture.calls))
    def test_unsupported_kalvidres_unresolved(self):
        self.fixture.modules = [cm(22, 'Lecture video', 'kalvidres')]
        self.assertEqual(self.search().recording.status, 'unresolved')

    def test_unsupported_page_not_empty(self):
        self.fixture.modules=[cm(22,'Lecture page','page')]
        self.assertEqual(self.search().slides.status,'unresolved')

    def test_zoom_link_is_not_an_acquired_recording(self):
        self.fixture.modules=self.fixture.modules[1:]
        self.fixture.responses[BASE+'mod/url/view.php?id=11']=Response(status=303,headers={'Location':'https://zoom.us/rec/share/example'})
        result=self.search()
        self.assertEqual(result.recording.status,'unresolved')
        self.assertFalse(result.recording.candidates[0].supported)
    def test_read_failure_never_empty(self):
        self.fixture.responses[BASE + 'course/view.php?id=42'] = RuntimeError('secret password')
        r = self.search()
        self.assertEqual(r.status, 'failed')
        self.assertNotEqual(r.slides.status, 'not_found')
        self.assertNotIn('password', str(r))
    def test_secret_title_sanitized(self):
        self.fixture.modules[0]['name'] = 'password SYNTHETIC_SECRET'
        self.assertNotIn('SYNTHETIC_SECRET', str(self.search()))
    def test_cancelled_before_read(self):
        self.reader.transport.cancelled = lambda: True
        self.assertEqual(self.search().status, 'cancelled')
        self.assertEqual(self.fixture.calls, [])
    def test_ambiguity_independent(self):
        r = self.search()
        c = r.slides.candidates[0]
        self.assertEqual(component([c, replace(c, candidate_id='other')]).status, 'ambiguous')
        self.assertEqual(component([r.recording.candidates[0], r.recording.candidates[0]]).status, 'ambiguous')
    def test_search_refresh_reinspect(self):
        self.search()
        before = len(self.fixture.calls)
        self.reader = Discovery(MoodleClient(self.fixture))
        self.search()
        self.assertGreater(len(self.fixture.calls), before)

    def test_practice_noise_excluded_when_lecture_area_exists(self):
        self.fixture.sections.append(dict(id='901',title='Gyakorlatok',visible=True))
        self.fixture.modules.append(cm(22,'Private practical video','kalvidres',sid=901))
        result=self.search()
        self.assertEqual(result.slides.status,'found')
        self.assertEqual(len(result.recording.candidates),1)

    def test_same_leaf_container_recording_inherits_slide_date(self):
        self.fixture.sections[0]['title']='2. előadás'
        self.fixture.modules[0]['name']='Diák 2026-09-15'
        result=self.search()
        self.assertEqual(result.recording.status,'found',result)
        self.assertIn('Same evidenced',result.recording.candidates[0].match_reason)

    def test_no_cross_section_date_inheritance(self):
        self.fixture.sections[0]['title']='1. előadás'
        self.fixture.modules[0]['name']='Diák 2026-09-15'
        self.fixture.sections.append(dict(id='901',title='2. előadás',visible=True))
        self.fixture.modules[1]['sectionid']='901'
        self.assertEqual(self.search().recording.candidates[0].match_status,'manual')

    def test_hidden_ancestor_section(self):
        self.fixture.sections[0]['parentsectionid']=901
        self.fixture.sections.append(dict(id='901',title='Előadások',visible=False))
        self.assertEqual(self.search().slides.status,'not_found')

    def test_linked_course_requires_explicit_binding(self):
        self.fixture.responses[BASE+'mod/url/view.php?id=11']=Response(status=303,headers={'Location':BASE+'course/view.php?id=999'})
        result=self.search()
        self.assertNotEqual(result.recording.status,'not_found')
        self.assertFalse(any('id=999' in u for _,u,_ in self.fixture.calls))

    def test_read_budget_is_not_empty(self):
        self.reader.transport.remaining=1
        result=self.search()
        self.assertIn('read_limit',result.diagnostics)
        self.assertNotEqual(result.slides.status,'not_found')

    def test_title_context_numbers_not_dates(self):
        self.fixture.sections[0]['title']='Előadások'
        self.fixture.responses[BASE+'mod/resource/view.php?id=10']=Response(status=303,headers={
            'Location':BASE+'pluginfile.php/20260915/mod_resource/content/1/slides.pdf'})
        self.assertEqual(self.search().slides.candidates[0].match_status,'manual')


class TimelineChecks(Base):
    def test_full_range_past_future_numbering(self):
        interval = SemesterRange(date(2026,9,7), date(2026,12,11), True)
        rows = weeks(interval)
        self.assertEqual(len(rows),14)
        self.assertEqual(rows[0][1], interval.start)
        self.assertEqual(rows[-1][2], interval.end)
        self.assertIn('Week 4', rows[3][0])
        self.assertNotIn('Week', weeks(replace(interval, numbered=False))[0][0])
    def test_windows_bounded(self):
        rows = list(windows(date(2026,9,7), date(2026,12,11)))
        self.assertEqual(len(rows),4)
        self.assertTrue(all((b-a).days < 28 for a,b in rows))
        with self.assertRaises(ValueError):
            list(windows(date.today(),date.today(),36))
    def test_explicit_range_persist_and_scope(self):
        store = RangeStore(self.root)
        interval = SemesterRange(date(2026,9,7),date(2026,12,11))
        store.save(('term','training'),interval)
        self.assertEqual(RangeStore(self.root).load(('term','training')), interval)
        self.assertIsNone(store.load(('other','training')))
        with self.assertRaises(ValueError):
            SemesterRange(date(2026,12,11),date(2026,9,7))
    def test_composition_failure_dedup_cache(self):
        event = SimpleNamespace(training_source_id='training',source_event_id='event',start_local=datetime(2026,9,7))
        reader = Mock()
        reader.list_trainings.return_value = [SimpleNamespace(source_id='training',active=True)]
        result = SimpleNamespace(events=(event,),status='complete')
        reader.read_classes.side_effect = [result, RuntimeError(), result, result]
        cache = {}
        fetch = SemesterReader(reader,1,'term',cache)
        cancel = Mock()
        cancel.is_set.return_value = cancel.wait.return_value = False
        r = fetch.read(SemesterRange(date(2026,9,7), date(2026,12,11)),cancel)
        self.assertEqual(len(r.events),1)
        self.assertEqual([w.status for w in r.coverage],['complete','failed','complete','complete'])
        self.assertEqual(len(cache),3)
        self.assertTrue(all(key[:3]==(1,('training',),'term') for key in cache))
    def test_occurrences_filter_subject_type_and_same_day(self):
        def ev(id, **kw):
            return SimpleNamespace(subject_source_id='subject', course_type='Elmélet', start_local=datetime(2026,9,15,12),source_event_id=id, **kw)
        one,two,other = ev('one'),ev('two'),ev('other')
        other.subject_source_id='other'
        rows=occurrences(Timeline((one,two,other)), 'subject', TARGET.start,TARGET.end)
        self.assertEqual(len(rows),2)

    def test_number_dates_use_selected_live_course_series(self):
        def ev(identifier, day, course='lecture-a', code='001', kind='Elmélet'):
            return SimpleNamespace(subject_source_id='subject', course_type=kind,
                course_source_id=course, course_code=code, start_local=datetime(2026,9,day,10),
                source_event_id=identifier)
        chosen = ev('a1', 8)
        timeline = Timeline((chosen, ev('practice', 9, 'practice', '101', 'Gyakorlat'),
                             ev('other-lecture', 10, 'lecture-b', '002'), ev('a2', 15)))
        interval = SemesterRange(date(2026,9,1), date(2026,9,30))
        self.assertEqual(lecture_number_dates(timeline, 'subject', interval, chosen),
                         ((1, date(2026,9,8)), (2, date(2026,9,15))))
        partial = replace(timeline, coverage=(Coverage(date(2026,9,1), date(2026,9,30), 'partial'),))
        self.assertEqual(lecture_number_dates(partial, 'subject', interval, chosen), ())

    def test_partial_first_last_week(self):
        rows=weeks(SemesterRange(date(2026,9,9),date(2026,9,16)))
        self.assertEqual([(a,b) for _,a,b in rows],[(date(2026,9,9),date(2026,9,13)),(date(2026,9,14),date(2026,9,16))])

    def test_cancelled_windows_unloaded(self):
        reader=Mock(); reader.list_trainings.return_value=[SimpleNamespace(source_id='x',active=True)]
        cancel=Event(); cancel.set()
        result=SemesterReader(reader,1,'term').read(SemesterRange(TARGET.start,TARGET.end),cancel)
        self.assertEqual(result.coverage[0].status,'unloaded')
        reader.read_classes.assert_not_called()


class ArtifactChecks(Base):
    def publish(self):
        store=ArtifactStore(self.root)
        with store.staging() as stage:
            path=stage/'slides.pdf'
            path.write_bytes(b'%PDF synthetic')
            result=store.publish(stage,'abc','source',[(path,'application/pdf',{})],TARGET,lambda:False)
        return store,result
    def test_persistent_hash_validated_cache(self):
        store,rows=self.publish()
        self.assertEqual(ArtifactStore(self.root).cached('abc'),rows)
        self.assertTrue(store.valid(rows[0]))
        store.owned(rows[0].root_relative_path).write_bytes(b'bad')
        self.assertEqual(store.cached('abc'),())
    def test_missing_file_not_valid(self):
        store,rows=self.publish()
        store.owned(rows[0].root_relative_path).unlink()
        self.assertEqual(store.cached('abc'),())
    def test_cancel_publication_cleanup(self):
        store=ArtifactStore(self.root)
        with self.assertRaises(MaterialError), store.staging() as stage:
            p=stage/'a.pdf'; p.write_bytes(b'pdf')
            store.publish(stage,'cancel','source',[(p,'pdf',{})],TARGET,lambda:True)
        self.assertFalse((self.root/'cancel').exists())
        self.assertEqual(list((self.root/'.staging').iterdir()),[])
    def test_path_containment(self):
        with self.assertRaises(MaterialError):
            ArtifactStore(self.root).owned('../outside')
    def test_deterministic_identity_target_binding_policy(self):
        self.assertEqual(bundle_key(TARGET,'source','slides'),bundle_key(TARGET,'source','slides'))
        self.assertNotEqual(bundle_key(TARGET,'source','slides'),bundle_key(replace(TARGET,binding_revision='new'),'source','slides'))
        stable=replace(TARGET,local_subject_id='local-subject')
        changed=replace(stable,subject_id='new-live-session-id',binding_revision='local-subject:new-time')
        self.assertEqual(bundle_key(stable,'source','slides'),bundle_key(changed,'source','slides'))
        self.assertEqual(lecture_key(stable),lecture_key(changed))
    def test_unicode_and_windows_reserved_names(self):
        self.assertIn('Árvíztűrő',prefix(TARGET,'abcdef123456'))
        self.assertEqual(safe_filename('https://local/CON.pdf'),'_CON.pdf')
        self.assertNotIn('/',prefix(replace(TARGET,subject_name='A/B'), 'abcdef123456'))
    def test_cleanup_preserves_published_and_active(self):
        store,rows=self.publish()
        old=self.root/'.staging'/'old'; old.mkdir()
        (old/'partial').write_bytes(b'partial')
        os.utime(old,(time.time()-90000,time.time()-90000))
        current=self.root/'.staging'/'current'; current.mkdir()
        store.cleanup()
        self.assertFalse(old.exists())
        self.assertTrue(current.exists())
        self.assertTrue(store.valid(rows[0]))
    def test_manifest_no_urls_or_source_secrets(self):
        store,_=self.publish()
        text=(self.root/'abc/manifest.json').read_text(encoding='utf-8')
        for secret in ('https://','sesskey','SAMLResponse','SYNTHETIC_SECRET','m3u8'):
            self.assertNotIn(secret,text)

    def test_corrupt_snapshot_not_overwritten(self):
        store,rows=self.publish()
        store.owned(rows[0].root_relative_path).write_bytes(b'corrupt')
        with store.staging() as stage:
            p=stage/'slides.pdf'; p.write_bytes(b'new')
            with self.assertRaises(MaterialError):
                store.publish(stage,'abc','source',[(p,'pdf',{})],TARGET,lambda:False)
        self.assertEqual(store.owned(rows[0].root_relative_path).read_bytes(),b'corrupt')

    def test_readable_component_folder_and_catalog(self):
        target=replace(TARGET,subject_name='Orvosi kémia',occurrence_date=date(2026,9,10),
                       local_subject_id='local-subject')
        key=bundle_key(target,'stable-source','recording')
        store=ArtifactStore(self.root)
        with store.staging() as stage:
            path=stage/'audio_001.mp3'; path.write_bytes(b'audio')
            rows=store.publish(stage,key,'stable-source',[(path,'audio/mpeg',{'chunk_index':1})],
                               target,lambda:False,component='recording')
        self.assertEqual(Path(rows[0].root_relative_path).parts[0],
                         'Orvosi kémia-2026.09.10-audio')
        self.assertEqual(store.cached(key),rows)

    def test_confirmed_replacement_is_atomic_and_updates_hash(self):
        target=replace(TARGET,subject_name='Chemistry',local_subject_id='local-subject')
        key=bundle_key(target,'stable-source','slides')
        store=ArtifactStore(self.root)
        with store.staging() as stage:
            path=stage/'slides.pdf'; path.write_bytes(b'old')
            old=store.publish(stage,key,'stable-source',[(path,'application/pdf',{})],target,
                              lambda:False,component='slides')
        with store.staging() as stage:
            path=stage/'slides.pdf'; path.write_bytes(b'new')
            new=store.publish(stage,key,'stable-source',[(path,'application/pdf',{})],target,
                              lambda:False,component='slides',replace=True)
        self.assertEqual(old[0].root_relative_path,new[0].root_relative_path)
        self.assertNotEqual(old[0].sha256,new[0].sha256)
        self.assertEqual(store.owned(new[0].root_relative_path).read_bytes(),b'new')

    def test_failed_replacement_restores_original(self):
        target=replace(TARGET,subject_name='Chemistry',local_subject_id='local-subject')
        key=bundle_key(target,'stable-source','slides')
        store=ArtifactStore(self.root)
        with store.staging() as stage:
            path=stage/'slides.pdf'; path.write_bytes(b'old')
            old=store.publish(stage,key,'stable-source',[(path,'application/pdf',{})],target,
                              lambda:False,component='slides')
        with store.staging() as stage:
            path=stage/'slides.pdf'; path.write_bytes(b'new')
            with patch.object(store,'_save_catalog',side_effect=OSError('synthetic')):
                with self.assertRaises(MaterialError):
                    store.publish(stage,key,'stable-source',[(path,'application/pdf',{})],target,
                                  lambda:False,component='slides',replace=True)
        self.assertEqual(store.owned(old[0].root_relative_path).read_bytes(),b'old')
        self.assertEqual(store.cached(key),old)

    def test_legacy_cleanup_preserves_and_rekeys_notes_and_settings(self):
        store=ArtifactStore(self.root)
        paths=[]
        for key,name,media,body in (('1'*64,'slides.pdf','application/pdf',b'pdf'),
                                    ('2'*64,'audio_001.mp3','audio/mpeg',b'audio')):
            directory=self.root/key; directory.mkdir()
            path=directory/name; path.write_bytes(body); paths.append(path)
            artifact=LocalArtifact(f'{key}/{name}',media,len(body),hashlib.sha256(body).hexdigest(),'source','now')
            (directory/'manifest.json').write_text(json.dumps({'version':1,'key':key,'policy':POLICY,
                'target':asdict(TARGET),'source_identity':'source','artifacts':[asdict(artifact)]},default=str),encoding='utf-8')
        old_key=hashlib.sha256(json.dumps([(str(p.resolve()),p.stat().st_size,p.stat().st_mtime_ns)
                                           for p in paths],ensure_ascii=True).encode()).hexdigest()
        note=self.root/'lecture_notes'/old_key/'annotated_slides.pdf'; note.parent.mkdir(parents=True)
        note.write_bytes(b'notes')
        (self.root/'teaching_ranges.json').write_text('{}',encoding='utf-8')
        report=migrate_notes(self.root,self.root/'notes-backup')
        stable=self.root/'lecture_notes'/lecture_key(TARGET)/'annotated_slides.pdf'
        self.assertTrue(stable.is_file())
        self.assertTrue((self.root/'notes-backup'/old_key/'annotated_slides.pdf').is_file())
        self.assertEqual(report['migrated'],1)
        self.assertEqual(len(clear_legacy_downloads(self.root)),2)
        self.assertTrue(stable.is_file())
        self.assertTrue((self.root/'teaching_ranges.json').is_file())


class AcquisitionChecks(Base):
    def setUp(self):
        super().setUp()
        self.fixture=Fixture()
        self.client=MoodleClient(self.fixture)
        reader=Discovery(self.client)
        result=reader.search(TARGET)
        self.sources=reader.sources
        self.selected={'slides':result.slides.candidates[0],'recording':result.recording.candidates[0]}
    def test_slide_independent_missing_recording_dependency(self):
        with patch('materials.acquisition.preflight',side_effect=MaterialError('dependencies_playwright')):
            result=acquire(self.client,TARGET,self.selected,self.sources,lambda:False,root=self.root)
        self.assertEqual((result.slide_status,result.recording_status,result.status),('ready','failed','partial'))
        self.assertTrue(ArtifactStore(self.root).valid(result.slide_artifact))
    def test_slide_cache_avoids_download(self):
        selected={'slides':self.selected['slides']}
        first=acquire(self.client,TARGET,selected,self.sources,lambda:False,root=self.root)
        self.fixture.calls.clear()
        second=acquire(self.client,TARGET,selected,self.sources,lambda:False,root=self.root)
        self.assertEqual(first.slide_artifact,second.slide_artifact)
        self.assertEqual(self.fixture.calls,[])
    def test_slide_failure_audio_still_runs(self):
        def audio(item,client,stage,name,cancelled,progress):
            p=stage/'audio.mp3'; p.write_bytes(b'audio')
            return [(p,'audio/mpeg',{'duration':1.0,'chunk_index':1})]
        with patch('materials.acquisition.download_file',side_effect=RuntimeError('secret')),patch('materials.acquisition.recording_files',side_effect=audio):
            result=acquire(self.client,TARGET,self.selected,self.sources,lambda:False,root=self.root)
        self.assertEqual((result.slide_status,result.recording_status),('failed','ready'))
    def test_dependency_preflight_sanitized(self):
        with patch('materials.acquisition.executable',return_value=None):
            with self.assertRaisesRegex(MaterialError,'dependencies_ffmpeg'):
                preflight(True)
    def test_strict_download_redirect_rejects_external(self):
        url=BASE+'pluginfile.php/1/a.pdf'
        self.fixture.responses[url]=Response(url,status=302,headers={'Location':'https://evil.test/a.pdf'})
        with self.assertRaises(Exception):
            download_file(self.fixture,url,self.root,strict_redirects=True)
        self.assertFalse(any('evil.test' in url for _,url,_ in self.fixture.calls))
    def test_download_cancel_cleanup(self):
        count=[0]
        def cancelled():
            count[0]+=1
            return count[0]>2
        with self.assertRaises(Exception):
            download_file(self.fixture,BASE+'pluginfile.php/1/a.pdf',self.root,cancelled=cancelled,strict_redirects=True)
        self.assertEqual(list(self.root.iterdir()),[])
    def test_manifest_retry_clears_private_chunks(self):
        calls=[]
        @contextmanager
        def capture(*args,**kwargs):
            calls.append('capture')
            yield 'https://host/playManifest/SYNTHETIC_SECRET/a.m3u8'
        def encoder(source,stage,name,*args):
            self.assertEqual(source,'https://host/low/audio.m3u8')
            if len(calls)==1:
                (stage/(name+'_audio_001.mp3')).write_bytes(b'partial')
                raise MaterialError('manifest_expired')
            self.assertEqual(list(stage.iterdir()),[])
            return ['done']
        with patch('materials.acquisition.preflight',return_value=('ffmpeg','ffprobe')),patch('materials.acquisition.capture_manifest',side_effect=capture),patch('materials.acquisition.lowest_bandwidth_manifest',return_value='https://host/low/audio.m3u8'),patch('materials.acquisition.segment',side_effect=encoder):
            item=self.sources[self.selected['recording'].candidate_id]
            self.assertEqual(recording_files(item,self.client,self.root,'safe',lambda:False,lambda *a:None),['done'])
        self.assertEqual(len(calls),2)
    def test_real_synthetic_consecutive_chunks(self):
        tools=(executable('ffmpeg'),executable('ffprobe'))
        if not all(tools):
            self.skipTest('Local FFmpeg not installed')
        files=segment('anullsrc=r=44100:cl=mono',self.root,'Árvíztűrő',tools,lambda:False,lambda *a:None,
                      input_args=('-f','lavfi'),limit=902)
        self.assertEqual(len(files),2)
        self.assertAlmostEqual(files[0][2]['duration'],900,delta=.1)
        self.assertAlmostEqual(files[1][2]['duration'],2,delta=.1)
        self.assertEqual(files[0][2]['chunk_end'],files[1][2]['chunk_start'])
    def test_process_cancellation(self):
        import sys
        start=time.monotonic()
        with self.assertRaisesRegex(MaterialError,'cancelled'):
            run_process([sys.executable,'-c','import time; time.sleep(30)'], lambda:time.monotonic()-start>.2)
        self.assertLess(time.monotonic()-start,5)

    def test_process_stderr_secret_not_forwarded(self):
        import sys
        with self.assertRaises(MaterialError) as error:
            run_process([sys.executable,'-c',"import sys; sys.stderr.write('SYNTHETIC_SECRET'); sys.exit(1)"],lambda:False)
        self.assertEqual(str(error.exception),'audio_failed')

    def test_download_size_budget_cleans_file(self):
        with self.assertRaises(Exception):
            download_file(self.fixture,BASE+'pluginfile.php/1/a.pdf',self.root,max_bytes=1,strict_redirects=True)
        self.assertEqual(list(self.root.iterdir()),[])

    def test_missing_source_cannot_acquire(self):
        result=acquire(self.client,TARGET,{'slides':self.selected['slides']},{},lambda:False,root=self.root)
        self.assertIn('stale_selection',result.diagnostics)
        self.assertIsNone(result.slide_artifact)


class QtChecks(Base):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
    def setUp(self):
        super().setUp()
        self.api=SessionController()
        self.moodle=MoodleSessionController()
        self.store=BindingStore(self.root/'bindings.json')
        self.service=MaterialsService(self.api,self.moodle,self.store,root=self.root)
        self.service.terms=(('2026/27/1','term'),)
        self.service.term='2026/27/1'
        self.service.subjects=(subject('subject','Anatomy','2026/27/1'),subject('second','Chemistry','2026/27/1'))
        self.service.selected_id='subject'
        self.service.interval=SemesterRange(date(2026,9,7),date(2026,12,11),True)
        self.service.week=(TARGET.start,TARGET.end)
        self.view=MaterialsView(); self.view.bind(self.service)
        self.addCleanup(self.view.close)
        self.addCleanup(self.service.close)
    def pump(self, predicate, timeout=3):
        end=time.monotonic()+timeout
        while not predicate() and time.monotonic()<end:
            self.app.processEvents(); time.sleep(.01)
        self.assertTrue(predicate())
    def test_missing_binding_setup_and_registered_inventory(self):
        self.assertEqual(self.view.subjects.count(),2)
        self.assertIn('Loading Moodle courses',self.view.binding.text())
        self.assertFalse(self.view.search_button.isEnabled())
    def test_full_week_choices_and_topic_no_download(self):
        self.assertEqual(self.view.weeks.count(),15)
        with patch.object(self.moodle,'read_materials') as read:
            self.view.weeks.setCurrentIndex(1)
            self.view.weeks.setCurrentIndex(0)
            self.assertTrue(self.service.undated)
            read.assert_not_called()
    def test_same_day_choices_distinct(self):
        a=SimpleNamespace(subject_source_id='subject',course_type='Elmélet',course_code='002',
                          start_local=datetime(2026,9,15,12),end_local=datetime(2026,9,15,12,45),source_event_id='a')
        b=SimpleNamespace(**(vars(a)|dict(start_local=datetime(2026,9,15,13),end_local=datetime(2026,9,15,13,45),source_event_id='b')))
        self.service.timeline=Timeline((a,b)); self.view.render()
        self.assertEqual(self.view.occurrences.count(),3)
        self.assertNotEqual(self.view.occurrences.itemText(1),self.view.occurrences.itemText(2))
    def test_binding_shared_no_remap(self):
        binding=self.store.set(self.service.selected,MoodleCandidate(42,'Anatomy Moodle'))
        self.assertEqual(self.service.binding,binding)
        self.assertIs(self.service._bindings,self.store)
        self.assertIsNone(self.moodle._client)
    def test_owner_session_isolation_and_search_worker(self):
        self.moodle._client=MoodleClient(Fixture()); self.moodle._publish('connected')
        self.store.set(self.service.selected,MoodleCandidate(42,'Anatomy Moodle'))
        neptun_session=object(); self.api._session=neptun_session
        self.service.search()
        self.pump(lambda:self.service.search_result is not None)
        self.assertIs(self.api._session,neptun_session)
        self.assertIsNot(self.moodle._client.session,neptun_session)
        self.assertEqual(self.service.search_result.slides.status,'found')

    def test_search_selection_restores_downloaded_files(self):
        self.store.set(self.service.selected,MoodleCandidate(42,'Anatomy Moodle'))
        target=self.service.target()
        candidate=MaterialCandidate('slide-choice',42,1,2,'Slides','pdf','Lecture',
                                    'stable-slide',match_status='matched')
        self.service.search_result=SearchResult(ComponentResult('found',(candidate,)),ComponentResult())
        store=ArtifactStore(self.root)
        key=bundle_key(target,candidate.stable_source_identity,'slides')
        with store.staging() as stage:
            path=stage/'slides.pdf'; path.write_bytes(b'pdf')
            store.publish(stage,key,candidate.stable_source_identity,[(path,'application/pdf',{})],target,
                          lambda:False,component='slides')
        self.service.inspect_local(candidate.candidate_id,'')
        self.view.render()
        self.assertIsNotNone(self.service.bundle.slide_artifact)
        self.assertEqual(self.view.outputs.count(),1)
        self.assertIn('Already downloaded',self.view.cards['slides'][0].text())

    def test_number_based_match_shows_warning_tag(self):
        candidate=MaterialCandidate('numbered',42,1,2,'Lecture 6 slides','pdf','Lecture 6',
                                    'stable-numbered',match_status='numbered',association='lecture_number')
        self.service.search_result=SearchResult(ComponentResult('found',(candidate,)),ComponentResult())
        self.view.render()
        self.assertFalse(self.view.match_tags['slides'].isHidden())
        self.assertEqual(self.view.match_tags['slides'].text(),'Based on lecture number')

    def test_date_number_conflict_shows_both_and_warning(self):
        dated=MaterialCandidate('dated',42,1,2,'Dated slides','pdf','Dated lecture',
                                'stable-dated',match_status='matched')
        numbered=replace(dated,candidate_id='numbered',title='Numbered slides',
                         stable_source_identity='stable-numbered',match_status='numbered',association='lecture_number')
        result=component((dated,numbered))
        self.service.search_result=SearchResult(result,ComponentResult())
        self.view.render()
        self.assertEqual(self.view.cards['slides'][1].count(),3)
        self.assertIn('date and lecture number',self.view.match_tags['slides'].text())
        self.assertFalse(self.view.match_tags['slides'].isHidden())

    def test_retrieve_confirmation_forwards_replace_choice(self):
        self.store.set(self.service.selected,MoodleCandidate(42,'Anatomy Moodle'))
        candidate=MaterialCandidate('slide-choice',42,1,2,'Slides','pdf','Lecture',
                                    'stable-slide',match_status='matched')
        self.service.search_result=SearchResult(ComponentResult('found',(candidate,)),ComponentResult())
        self.view.render()
        with patch.object(self.service,'downloaded_components',return_value=('slides',)), \
             patch.object(self.service,'retrieve') as retrieve, \
             patch('companion.materials_view.QMessageBox.question',return_value=QMessageBox.StandardButton.Yes):
            self.view._retrieve()
        retrieve.assert_called_once_with('slide-choice','',replace_existing=True)
    def test_stale_result_rejected(self):
        ticket=('materials','id',self.service._stamp(),self.moodle._generation)
        self.service._ticket=ticket
        self.service._revision+=1
        self.service._moodle_done(ticket,'materials_search',SearchResult())
        self.assertIsNone(self.service.search_result)

    def test_binding_change_cancels_pending(self):
        self.store.set(self.service.selected,MoodleCandidate(42,'Moodle'))
        self.service._requested_target=self.service.target()
        self.service.search_result=SearchResult()
        self.store.set(self.service.selected,MoodleCandidate(43,'Other Moodle'))
        self.service.bindings_changed()
        self.assertIsNone(self.service.search_result)
        self.assertIn('binding changed',self.service.message)

    def test_owned_worker_reset_rejects_and_disposes(self):
        fixture=Fixture(); self.moodle._client=MoodleClient(fixture); self.moodle._publish('connected')
        result=[]; self.moodle.read_completed.connect(lambda *args:result.append(args))
        self.moodle.read_materials(TARGET,('test',1))
        self.moodle.reset()
        self.pump(lambda:not self.moodle.busy)
        self.assertEqual(result,[])
        self.assertTrue(fixture.closed)
        self.assertEqual(self.moodle._material_sources,{})

    def test_moodle_failure_preserves_neptun(self):
        fixture=Fixture(); fixture.responses[BASE+'course/view.php?id=42']=RuntimeError('SYNTHETIC_SECRET')
        self.moodle._client=MoodleClient(fixture); self.moodle._publish('connected')
        self.store.set(self.service.selected,MoodleCandidate(42,'Moodle'))
        saved=object(); self.api._session=saved
        self.service.search(); self.pump(lambda:self.service.search_result is not None)
        self.assertIs(self.api._session,saved)
        self.assertNotIn('SYNTHETIC_SECRET',self.service.message)

    def test_cancel_does_not_cancel_unrelated_moodle_read(self):
        unrelated=SimpleNamespace(request_id='academic',cancelled=Event())
        self.moodle._read_worker=unrelated
        self.service._ticket=('materials','different')
        self.service.cancel()
        self.assertFalse(unrelated.cancelled.is_set())
        self.moodle._read_worker=None
        self.service._ticket=None
    def test_fifth_tab_preserves_existing(self):
        from companion.window import MainWindow
        from companion.browser_view import QWebEngineView
        with patch.object(QWebEngineView,'load'):
            window=MainWindow()
        self.assertEqual([window.tabs.tabText(i) for i in range(window.tabs.count())],['Keepalive','Plan','Register','Academic','Materials'])
        self.assertIs(window.tabs.widget(4),window.materials)
        self.assertIs(window.pages.currentWidget(),window.neptun)
        window.close()


if __name__=='__main__':
    unittest.main()
