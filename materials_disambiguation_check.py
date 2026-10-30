"""Offline correction fixtures: ordering, linked-source scope, occurrence and ranges."""
from dataclasses import replace
from datetime import date, datetime
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch
import unittest
import time
from PySide6.QtWidgets import QApplication, QDateEdit
from companion.controller import SessionController
from companion.moodle_controller import MoodleSessionController
from companion.materials_view import MaterialsView
from materials.service import MaterialsService
from academic.bindings import BindingStore
from academic.models import subject, MoodleCandidate

from materials_check import Base, Fixture, Response, cm, AUTH, CONFIG, TARGET
from moodle_acquisition.auth import BASE
from moodle_acquisition.client import MoodleClient
from moodle_acquisition.parsing import resource
from moodle_acquisition.dates import evidence
from materials.discovery import Discovery, component
from materials.evidence import academic_years, enrich
from materials.timeline import BrowsingRange, SemesterRange, Timeline, weeks
from materials.range_reader import ExportIntervalReader, parse_interval
from companion.calendar_api import CalendarError


class BioFixture(Fixture):
    def __init__(self):
        super().__init__()
        self.sections = [dict(id='900', title='Előadások', visible=True)]
        self.modules = []
        self.page = '<h1>Orvosi biofizika I. (ÁOK, 2026/27)</h1>'
        for number, day in enumerate(('20260908', '20260915', '20260922'), 1):
            mid = number * 10 + 100
            name = f'{number}. előadás'
            video = f'{number}. előadás videója' + (' (2024 recording)' if number == 2 else '')
            self.modules += [cm(mid, name, 'subsection'), cm(mid+1, 'Slides'), cm(mid+2, video, 'url')]
            self.page += (f'<li class="activity modtype_subsection" id="module-{mid}"><h3>{name}</h3>'
                f'<li class="activity" id="module-{mid+1}"><a href="{BASE}mod/resource/view.php?id={mid+1}">Slides</a></li>'
                f'<li class="activity" id="module-{mid+2}"><a href="{BASE}mod/url/view.php?id={mid+2}">{video}</a></li></li>')
            self.responses[BASE+f'mod/resource/view.php?id={mid+1}'] = Response(status=303,
                headers={'Location':BASE+f'pluginfile.php/123/mod_resource/content/1/slides_{day}.pdf'})
            self.responses[BASE+f'mod/url/view.php?id={mid+2}'] = Response(status=303,
                headers={'Location':f'https://kaltura.semmelweis.hu/media/Lecture/1_video{number}'})


class LinkedFixture(Fixture):
    def __init__(self):
        super().__init__()
        self.sections[0]['title'] = 'Előadások'
        self.modules = [cm(11, 'Előadások: LINK', 'url')]
        self.page = '<h1>Enrolled Anatomy (2026/27)</h1>'
        self.destination_modules = [cm(99, 'ÁOK Makro1 előadások', 'folder', sid=700), cm(888, 'Unrelated', sid=700)]
        self.destination_sections = [dict(id='700', title='Lecture repository', visible=True)]
        self.responses[BASE+'mod/url/view.php?id=11'] = Response(status=303,
            headers={'Location':BASE+'mod/folder/view.php?id=99'})
        self.responses[BASE+'course/view.php?id=77'] = Response(text=AUTH+CONFIG+'<h1>ANA: Lectures (2026/27)</h1>')
        files = ('01_B_260907_1205.mp3', '02_B_260907_1301.mp3', '03_B_260914_1159.mp3',
                 '05_A_260921_0957.mp3', '01_B_Introduction.pdf')
        self.responses[BASE+'mod/folder/view.php?id=99'] = Response(text='<body class="course-77">'+AUTH+
            '<div class="foldertree">'+''.join(f'<a href="{BASE}pluginfile.php/123/mod_folder/content/0/{f}">{f}</a>' for f in files)+
            f'<div hidden><a href="{BASE}pluginfile.php/123/mod_folder/content/0/private_260907.mp3">Private</a></div></div></body>')

    def request(self, method, url, **kw):
        if method == 'POST' and kw['json'][0]['args'].get('courseid') == 77:
            self.calls.append((method, url, kw))
            return Response(data=[dict(error=False, data=dict(course={'id':77}, cm=self.destination_modules,
                                                              section=self.destination_sections))])
        return super().request(method, url, **kw)


class MatchingChecks(Base):
    def test_biophysics_both_targets_and_old_recording(self):
        for day, mid in ((15,120),(22,130)):
            with self.subTest(day=day):
                fixture = BioFixture()
                reader = Discovery(MoodleClient(fixture))
                result = reader.search(replace(TARGET, start=date(2026,9,day), end=date(2026,9,day),
                    occurrence_date=date(2026,9,day), same_day_count=1))
                self.assertEqual((result.slides.status,result.recording.status),('found','found'),result)
                recording = result.recording.candidates[0]
                self.assertEqual(recording.module_id, mid)
                self.assertEqual(recording.child_module_id,mid+2)
                self.assertEqual(recording.inherited_date,f'2026-09-{day}')
                self.assertEqual(recording.association,'inherited_container')
                self.assertEqual(len(reader.sources),2)
                self.assertFalse(any('pluginfile.php/' in u or 'kaltura.' in u for _,u,_ in fixture.calls))
                if day==15:
                    self.assertIn('2024',recording.title)

    def test_chemistry_dated_label_both(self):
        f=Fixture(); f.format='tiles'; f.sections[0]['title']='Előadások'
        f.modules=[cm(20,'2026.09.15. Redox','label')]
        f.fragment=(f'<li class="activity modtype_label" id="module-20"><strong>2026.09.15. Redox</strong>'
            f'<a href="{BASE}pluginfile.php/100/slides.pdf">Slides</a>'
            '<a href="https://kaltura.semmelweis.hu/media/Redox/1_chem">Recording</a></li>')
        result=Discovery(MoodleClient(f)).search(TARGET)
        self.assertEqual((result.slides.status,result.recording.status),('found','found'))

    def test_conflicting_siblings_do_not_inherit(self):
        f=Fixture(); f.sections[0]['title']='2. előadás'
        f.modules += [cm(12,'Other slides')]
        for mid,day in ((10,15),(12,16)):
            f.responses[BASE+f'mod/resource/view.php?id={mid}']=Response(status=303,
                headers={'Location':BASE+f'pluginfile.php/123/slides_202609{day}.pdf'})
        result=Discovery(MoodleClient(f)).search(TARGET)
        self.assertEqual(result.recording.candidates[0].association,'direct')
        self.assertEqual(result.recording.candidates[0].match_status,'manual')

    def test_broad_section_not_a_lecture_container(self):
        f=Fixture(); f.sections[0]['title']='Előadások'
        f.responses[BASE+'mod/resource/view.php?id=10']=Response(status=303,
            headers={'Location':BASE+'pluginfile.php/123/slides_20260915.pdf'})
        result=Discovery(MoodleClient(f)).search(TARGET)
        self.assertEqual(result.slides.status,'found')
        self.assertEqual(result.recording.candidates[0].match_status,'manual')

    def test_broad_subsection_not_a_single_lecture(self):
        f=BioFixture()
        f.page=f.page.replace('1. előadás','All lectures')
        f.modules[0]['name']='All lectures'
        result=Discovery(MoodleClient(f)).search(replace(TARGET,start=date(2026,9,8),end=date(2026,9,8)))
        first=next(c for c in result.recording.candidates if c.module_id==110)
        self.assertEqual(first.match_status,'manual')

    def test_clear_date_match_suppresses_manual_noise(self):
        r=Discovery(MoodleClient(Fixture())).search(TARGET)
        c=r.recording.candidates[0]
        reduced=component((c,replace(c,candidate_id='other',match_status='manual')))
        self.assertEqual(reduced.status,'found')
        self.assertEqual(reduced.candidates,(c,))

    def test_date_and_number_candidates_remain_an_explicit_conflict(self):
        r=Discovery(MoodleClient(Fixture())).search(TARGET)
        dated=r.recording.candidates[0]
        numbered=replace(dated,candidate_id='other',match_status='numbered',association='lecture_number')
        reduced=component((dated,numbered,replace(dated,candidate_id='manual',match_status='manual')))
        self.assertEqual(reduced.status,'ambiguous')
        self.assertEqual(reduced.candidates,(dated,numbered))

    def test_single_number_candidate_is_found(self):
        r=Discovery(MoodleClient(Fixture())).search(TARGET)
        numbered=replace(r.recording.candidates[0],match_status='numbered',association='lecture_number')
        reduced=component((numbered,))
        self.assertEqual((reduced.status,reduced.candidates),('found',(numbered,)))

    def test_full_old_file_date_remains_conflict(self):
        f=Fixture()
        f.responses[BASE+'mod/resource/view.php?id=10']=Response(status=303,
            headers={'Location':BASE+'pluginfile.php/123/slides_20240915.pdf'})
        self.assertEqual(Discovery(MoodleClient(f)).search(TARGET).slides.candidates[0].match_status,'manual')


class EnrichmentChecks(Base):
    def test_full_formats(self):
        for value in ('2026-09-07','2026.09.07.','2026/09/07','20260907'):
            with self.subTest(value=value):
                self.assertEqual({e.date for e in evidence(value,'activity_title')},{'2026-09-07'})

    def test_six_digit_explicit_only(self):
        item=resource('Audio',BASE+'pluginfile.php/123/mod_folder/content/0/01_B_260907_1205.mp3')
        for title,expected in [('Anatomy (2026/27)',{'2026-09-07'}),('Anatomy',set()),
                               ('Anatomy (2024/25)',set()),('Anatomy (2026/28)',set()),
                               ('Anatomy (2026/27), (2025/26)',set())]:
            with self.subTest(title=title):
                self.assertEqual({e.date for e in enrich(item,academic_years(title)).date_evidence},expected)

    def test_year_month_ids_never_dates(self):
        for value in ('slides_2026.pdf','slides_202609.pdf','slides.pdf'):
            item=resource('2024 recording',BASE+'pluginfile.php/20260907/mod_resource/content/20260907/'+value+'?id=20260907')
            self.assertEqual(enrich(item,academic_years('Course 2026/27')).date_evidence,[])
        self.assertEqual(enrich(resource('Slides',BASE+'mod/resource/view.php?id=20260907'),{2026,2027}).date_evidence,[])


class LinkedChecks(Base):
    def setUp(self):
        super().setUp()
        self.fixture=LinkedFixture()
        self.target=replace(TARGET,start=date(2026,9,7),end=date(2026,9,13),occurrence_date=date(2026,9,7),same_day_count=2)
    def search(self):
        return Discovery(MoodleClient(self.fixture)).search(self.target)
    def test_valid_edge_scoped_files_and_provenance(self):
        r=self.search()
        self.assertEqual(r.status,'complete',r)
        self.assertEqual(r.recording.status,'ambiguous')
        self.assertEqual(len(r.recording.candidates),2)
        self.assertEqual(r.slides.status,'unresolved')
        for c in r.recording.candidates:
            self.assertEqual(c.match_status,'manual')
            self.assertEqual(c.source_course_id,77)
            self.assertEqual(c.moodle_course_id,42)
            self.assertEqual((c.source_edge.enrolled_course_id,c.source_edge.source_link_module_id,
                c.source_edge.destination_course_id,c.source_edge.destination_module_id),(42,11,77,99))
            self.assertEqual(c.inherited_date,'')
            self.assertEqual({d for d,_ in c.date_evidence},{'2026-09-07'})
            self.assertNotIn('http',str(c))
        self.assertFalse(any('id=888' in url or 'pluginfile.php/' in url for _,url,_ in self.fixture.calls))
        self.assertEqual(self.target.moodle_course_id,42)

    def test_folder_never_inherits_one_file_date(self):
        r=self.search()
        self.assertEqual(r.slides.candidates[0].date_evidence,())
        self.assertEqual(r.slides.candidates[0].association,'direct')

    def test_source_course_year_not_bound_course_year(self):
        self.fixture.responses[BASE+'course/view.php?id=77']=Response(text=AUTH+CONFIG+'<h1>ANA Lectures</h1>')
        r=self.search()
        self.assertEqual(len(r.recording.candidates),4)
        self.assertTrue(all(not c.date_evidence for c in r.recording.candidates))

    def test_hidden_source_not_followed(self):
        self.fixture.modules[0]['uservisible']=False
        self.search()
        self.assertFalse(any('id=99' in u for _,u,_ in self.fixture.calls))

    def test_hidden_destination_rejected(self):
        self.fixture.destination_modules[0]['uservisible']=False
        r=self.search()
        self.assertEqual(r.status,'partial')
        self.assertFalse(any(c.source_edge for c in r.slides.candidates))

    def test_hidden_destination_ancestor_rejected(self):
        self.fixture.destination_sections[0]['visible']=False
        self.assertEqual(self.search().status,'partial')

    def test_missing_membership_rejected(self):
        self.fixture.destination_modules=self.fixture.destination_modules[1:]
        self.assertEqual(self.search().status,'partial')

    def test_conflicting_owner_identity_rejected(self):
        old=self.fixture.responses[BASE+'mod/folder/view.php?id=99'].text
        self.fixture.responses[BASE+'mod/folder/view.php?id=99']=Response(text=old+f'<nav><a href="{BASE}course/view.php?id=88">Course</a></nav>')
        self.assertEqual(self.search().status,'partial')
        self.assertFalse(any('id=88' in u for _,u,_ in self.fixture.calls))

    def test_unvalidated_redirect_not_followed(self):
        self.fixture.modules[0]['module']='resource'
        self.fixture.modules[0]['url']=BASE+'mod/resource/view.php?id=11'
        self.fixture.responses[BASE+'mod/resource/view.php?id=11']=Response(status=303,
            headers={'Location':BASE+'mod/folder/view.php?id=99'})
        self.assertEqual(self.search().status,'partial')
        self.assertFalse(any('id=99' in u for _,u,_ in self.fixture.calls))

    def test_external_or_signed_destination_rejected(self):
        for url in ('https://elsewhere.invalid/mod/folder/view.php?id=99',BASE+'mod/folder/view.php?id=99&token=secret'):
            with self.subTest(url=url):
                self.fixture.calls=[]
                self.fixture.responses[BASE+'mod/url/view.php?id=11']=Response(status=303,headers={'Location':url})
                r=self.search()
                self.assertEqual(r.status,'partial')
                self.assertFalse(any('id=99' in u for _,u,_ in self.fixture.calls))
                self.assertNotIn('secret',str(r))


class RangeSession:
    def __init__(self):
        self.calls=[]; self.training='training'; self.status=200
        self.data={'startingDate':'2026-09-01T00:00:00','endingDate':'2027-01-31T23:59:59'}
    def get(self,url,**kw):
        self.calls.append((url,kw))
        data=([dict(studentTrainingId=self.training,studentTrainingName='Training',actualStudentTraining=True)]
              if url.endswith('GetStudentTrainings') else self.data)
        r=Response(url,data={'notification':[],'data':data},status=self.status)
        r.history=[]
        return r


class RangeChecks(Base):
    def setUp(self):
        super().setUp()
        patch.dict('sys.modules', {'neptun_session':SimpleNamespace(BASE_URL='https://neptun.test/api')}).start()
        self.session=RangeSession()
        self.access=SimpleNamespace(call=lambda operation,cancelled=None:operation(self.session))
        self.reader=ExportIntervalReader(self.access,7)
    def read(self,**kw):
        return self.reader.read('dynamic-term','2026/27/1',Event(),**kw)
    def test_success_bounds_not_teaching_weeks(self):
        interval=self.read()
        self.assertEqual(interval.provenance,'export_term_interval')
        rows=weeks(interval)
        self.assertEqual(rows[0][1:],(date(2026,9,1),date(2026,9,6)))
        self.assertEqual(rows[-1][1:],(date(2027,1,25),date(2027,1,31)))
        self.assertTrue(all('Week' not in label for label,_,_ in rows))
        self.assertTrue(all(kw['allow_redirects'] is False for _,kw in self.session.calls))

    def test_partial_last_week(self):
        interval=parse_interval(dict(startingDate='2026-09-01',endingDate='2026-09-17'),date(2026,9,1))
        self.assertEqual(weeks(interval)[-1][1:],(date(2026,9,14),date(2026,9,17)))

    def test_cross_year_range_labels_both_years(self):
        rows=weeks(BrowsingRange(date(2026,12,28),date(2027,1,3)))
        self.assertIn('2026',rows[0][0]); self.assertIn('2027',rows[0][0])

    def test_malformed_missing_reversed_outside_dates(self):
        for data in ({}, {'startingDate':'secret','endingDate':'2027-01-31'},
                     {'startingDate':'2027-01-31','endingDate':'2026-09-01'},
                     {'startingDate':'2025-09-01','endingDate':'2026-01-31'},
                     {'startingDate':'2026-02-30','endingDate':'2027-01-31'}):
            with self.subTest(data=data):
                self.session.data=data
                with self.assertRaises(CalendarError): self.read(refresh=True)

    def test_auth_failure_sanitized(self):
        self.session.status=401
        with self.assertRaises(CalendarError) as error: self.read()
        self.assertEqual(error.exception.code,'auth_required')

    def test_scope_cache_and_invalidation(self):
        self.read(); self.read()
        count=lambda:sum(u.endswith('GetExportTermInterval') for u,_ in self.session.calls)
        self.assertEqual(count(),1)
        self.session.training='another-training'; self.read()
        self.assertEqual(count(),2)
        self.reader.read('another-term-id','2026/27/1',Event())
        self.assertEqual(count(),3)
        self.reader.invalidate()
        with self.assertRaises(CalendarError): self.read()
        self.reader=ExportIntervalReader(self.access,8); self.read()
        self.assertEqual(count(),4)

    def test_failed_refresh_evicts_interval(self):
        self.read()
        self.session.data={}
        with self.assertRaises(CalendarError): self.read(refresh=True)
        with self.assertRaises(CalendarError): self.read()

    def test_singleton_list_response(self):
        self.session.data=[self.session.data]
        self.assertEqual(self.read().start,date(2026,9,1))

    def test_cancelled_and_invalid_term(self):
        cancelled=Event(); cancelled.set()
        with self.assertRaises(CalendarError): self.reader.read('term','2026/27/1',cancelled)
        with self.assertRaises(CalendarError): self.reader.read('term','unknown',Event())
        self.assertEqual(self.session.calls,[])


class ServiceChecks(Base):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        super().setUp()
        self.api=SessionController(); self.api._session=RangeSession()
        self.moodle=MoodleSessionController()
        self.store=BindingStore(self.root/'bindings.json')
        self.service=MaterialsService(self.api,self.moodle,self.store,root=self.root)
        self.service.term='2026/27/1'; self.service.terms=(('2026/27/1','dynamic-term'),)
        self.service.subjects=(subject('subject','Anatomy','2026/27/1'),)
        self.service.selected_id='subject'
        self.store.set(self.service.selected,MoodleCandidate(42,'Anatomy Moodle'))
        self.view=MaterialsView(); self.view.bind(self.service)
        self.addCleanup(self.view.close); self.addCleanup(self.service.close)
        self.interval=BrowsingRange(date(2026,9,1),date(2027,1,31))

    def pump(self):
        deadline=time.monotonic()+3
        while self.service.busy and time.monotonic()<deadline:
            self.app.processEvents(); time.sleep(.005)
        self.assertFalse(self.service.busy)
        self.app.processEvents()

    def event(self,hour=12):
        return SimpleNamespace(source_event_id=f'event-{hour}',subject_source_id='subject',
            course_source_id='course-002',course_code='002',course_type='Elmélet',
            start_local=datetime(2026,9,7,hour),end_local=datetime(2026,9,7,hour,45))

    def test_target_preserves_occurrence_context(self):
        one,two=self.event(),self.event(13)
        self.service.timeline=Timeline((one,two))
        self.service.week=(date(2026,9,7),date(2026,9,13))
        self.service.select(occurrence=one.source_event_id)
        t=self.service.target()
        self.assertEqual((t.occurrence_id,t.occurrence_date,t.occurrence_start_local,t.occurrence_end_local,
            t.neptun_course_id,t.course_code,t.course_type,t.same_day_count),
            (one.source_event_id,date(2026,9,7),one.start_local,one.end_local,'course-002','002','Elmélet',2))

    def test_all_week_and_topic_fabricate_no_occurrence(self):
        self.service.week=(date(2026,9,7),date(2026,9,13)); self.service.timeline=Timeline((self.event(),))
        for undated in (False,True):
            self.service.select(undated=undated)
            t=self.service.target()
            self.assertIsNone(t.occurrence_start_local); self.assertIsNone(t.occurrence_end_local)
            self.assertIsNone(t.occurrence_date); self.assertEqual(t.neptun_course_id,'')
            self.assertEqual(t.course_code,''); self.assertEqual(t.course_type,''); self.assertEqual(t.same_day_count,0)

    def test_automatic_range_load_ui_no_manual_entry(self):
        with patch('materials.service.ExportIntervalReader.read',return_value=self.interval) as read, \
             patch('materials.service.SemesterReader.read',return_value=Timeline()), \
             patch.object(self.moodle,'read_materials') as media:
            self.service.load_range(); self.pump()
            self.assertEqual(self.service.interval,self.interval)
            self.assertEqual(self.service.range_status,'complete')
            self.assertGreater(self.view.weeks.count(),20)
            self.assertTrue(all('Week ' not in self.view.weeks.itemText(i) for i in range(self.view.weeks.count())))
            self.assertEqual(self.view.findChildren(QDateEdit),[])
            self.assertIn('Browsing dates',self.view.binding.text())
            read.assert_called_once(); media.assert_not_called()

    def test_subject_load_starts_automatic_range(self):
        with patch('materials.service.sources.list_subjects',return_value=SimpleNamespace(subjects=self.service.subjects,status='complete')), \
             patch('materials.service.ExportIntervalReader.read',return_value=self.interval) as read, \
             patch('materials.service.SemesterReader.read',return_value=Timeline()):
            self.service.choose_term('2026/27/1'); self.pump()
            read.assert_called_once()
            self.assertEqual(self.service.interval,self.interval)

    def test_failure_does_not_invent_range(self):
        with patch('materials.service.ExportIntervalReader.read',side_effect=CalendarError('auth_required')):
            self.service.load_range(); self.pump()
        self.assertIsNone(self.service.interval); self.assertEqual(self.service.week_choices,())
        self.assertEqual(self.service.range_status,'unavailable')
        self.assertIn('unavailable',self.service.message)

    def test_saved_range_only_as_labeled_fallback(self):
        saved=SemesterRange(date(2026,9,7),date(2026,12,11))
        self.service.ranges.save(self.service.range_scope,saved)
        with patch('materials.service.ExportIntervalReader.read',side_effect=CalendarError('network')), \
             patch('materials.service.SemesterReader.read',return_value=Timeline()):
            self.service.load_range(); self.pump()
        self.assertEqual(self.service.interval,saved)
        self.assertEqual(self.service.range_status,'fallback')
        self.assertIn('fallback',self.view.binding.text())

    def test_logout_clears_bounds_and_reader(self):
        reader=ExportIntervalReader(self.api.session_access,0)
        self.service._range_reader=reader; self.service.interval=self.interval
        self.service._reset()
        self.assertIsNone(self.service.interval); self.assertIsNone(self.service._range_reader)
        with self.assertRaises(CalendarError): reader._check()

    def test_cancel_range_keeps_no_usable_result(self):
        def slow_read(reader,term_id,label,cancelled,**kwargs):
            cancelled.wait(1)
            return self.interval
        with patch('materials.service.ExportIntervalReader.read',slow_read):
            self.service.load_range()
            self.service.cancel(); self.pump()
        self.assertIsNone(self.service.interval)
        self.assertEqual(self.service.range_status,'unavailable')


if __name__=='__main__':
    unittest.main()
