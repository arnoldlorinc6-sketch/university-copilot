"""Offline automatic linking and UI-state regression checks. No real account writes."""
from dataclasses import replace
from datetime import date
import json
import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
from PySide6.QtWidgets import QApplication
from academic.bindings import BindingStore, BindingError
from academic.matching import resolve, course_identity, binding_presentation
from academic.models import subject, MoodleCandidate, Section, AcademicInventory
from academic.service import AcademicService
from companion.controller import SessionController, ConnectionState
from companion.moodle_controller import MoodleSessionController
from companion.academic_view import AcademicView
from companion.materials_view import MaterialsView
from materials.service import MaterialsService

SUBJECT = subject('subject-one', 'Orvosi kémia I.', '2026/27/1')
TRAINING = 'Orvos (osztatlan) AOK_ORVOS'
COURSE = MoodleCandidate(42, 'Orvosi kémia I. (ÁOK, 2026/27)')


class MatchingChecks(unittest.TestCase):
    def test_unique_name_year_faculty(self):
        self.assertEqual(resolve(SUBJECT, (COURSE,), TRAINING).status, 'unique')
    def test_punctuation_spacing_case(self):
        item = replace(COURSE, name='  ORVOSI  KÉMIA I (ÁOK, 2026/27/1) ')
        self.assertEqual(resolve(SUBJECT, (item,), TRAINING).status, 'unique')
    def test_year_without_faculty(self):
        item = replace(COURSE, name='Orvosi kémia I. (2026/27/1)')
        self.assertEqual(resolve(SUBJECT, (item,), '').status, 'unique')
    def test_full_year_format(self):
        self.assertEqual(resolve(SUBJECT, (replace(COURSE,name='Orvosi kémia I. (2026/2027)'),)).status,'unique')
    def test_parenthesized_year_ignored_but_duplicates_manual(self):
        old = replace(COURSE, course_id=43, name='Orvosi kémia I. (ÁOK, 2025/26)')
        self.assertEqual(resolve(SUBJECT, (old,), TRAINING).status,'unique')
        self.assertEqual(resolve(SUBJECT, (old,COURSE), TRAINING).status,'manual')
        self.assertEqual(resolve(SUBJECT, (old,COURSE), TRAINING).candidates,(old,COURSE))
    def test_parenthesized_semester_ignored(self):
        self.assertEqual(resolve(SUBJECT,(replace(COURSE,name='Orvosi kémia I. (2026/27/2)'),),TRAINING).status,'unique')
    def test_parenthesized_faculty_ignored(self):
        self.assertEqual(resolve(SUBJECT,(replace(COURSE,name='Orvosi kémia I. (FOK, 2026/27)'),),TRAINING).status,'unique')
    def test_training_faculty_not_required(self):
        self.assertEqual(resolve(SUBJECT,(COURSE,), '').status,'unique')
    def test_parenthesized_shared_faculty_ignored(self):
        self.assertEqual(resolve(SUBJECT,(replace(COURSE,name='Orvosi kémia I. (ÁOK, FOK, 2026/27)'),),TRAINING).status,'unique')
    def test_course_i_ii_distinct(self):
        for title in ('Orvosi kémia II.','Orvosi kémia I–II.'):
            self.assertEqual(resolve(SUBJECT,(replace(COURSE,name=title+' (2026/27)'),),TRAINING).status,'manual')
    def test_parenthesized_language_ignored(self):
        self.assertEqual(resolve(SUBJECT,(replace(COURSE,name='Orvosi kémia I. (English, 2026/27)'),),TRAINING).status,'unique')
    def test_group_qualifier_not_discarded(self):
        self.assertEqual(resolve(SUBJECT,(replace(COURSE,name='Orvosi kémia I. group 15 (2026/27)'),),TRAINING).status,'manual')
    def test_translations_not_guessed(self):
        self.assertEqual(resolve(SUBJECT,(replace(COURSE,name='Medical Chemistry I. (2026/27)'),),TRAINING).status,'manual')
    def test_undated_unique_name_matches(self):
        self.assertEqual(resolve(SUBJECT,(replace(COURSE,name=SUBJECT.display_name),),TRAINING).status,'unique')
    def test_dated_and_undated_duplicate_remain_ambiguous(self):
        other=replace(COURSE,course_id=43,name=SUBJECT.display_name)
        self.assertEqual(resolve(SUBJECT,(COURSE,other),TRAINING).status,'manual')
    def test_duplicate_same_name_distinct_ids(self):
        self.assertEqual(resolve(SUBJECT,(COURSE,replace(COURSE,course_id=43)),TRAINING).status,'manual')
    def test_conflicting_subject_data_no_match(self):
        self.assertEqual(resolve(replace(SUBJECT,diagnostics=('conflicting_subject_metadata',)),(COURSE,),TRAINING).status,'manual')
    def test_parenthesized_metadata_not_interpreted(self):
        self.assertEqual(resolve(SUBJECT,(replace(COURSE,name='Orvosi kémia I. (2026/28)'),),TRAINING).status,'unique')
    def test_requested_chemistry_example_case_insensitive(self):
        s=subject('chemistry','orvosi kémia','2026/27/1')
        c=MoodleCandidate(99,'ORVOSI KÉMIA (2026/27/1)')
        self.assertEqual(resolve(s,(c,)).status,'unique')
    def test_parentheses_removed_from_both_names_including_nested(self):
        s=replace(SUBJECT,display_name='Orvosi (kötelező) kémia I.')
        c=replace(COURSE,name='ORVOSI KÉMIA I. (ÁOK (magyar)) (2026/27/1)')
        self.assertEqual(resolve(s,(c,)).status,'unique')
    def test_parentheses_only_names_do_not_match(self):
        s=replace(SUBJECT,display_name='(Orvosi kémia)')
        self.assertEqual(resolve(s,(replace(COURSE,name='(Orvosi kémia)'),)).status,'manual')


class StoreChecks(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/'bindings.json'
        self.store=BindingStore(self.path)
    def test_automatic_provenance_roundtrip(self):
        added=self.store.bind_unique((SUBJECT,),(COURSE,),TRAINING)
        self.assertEqual(len(added),1)
        self.assertEqual(added[0].provenance,'automatic_name_v1')
        self.assertEqual(BindingStore(self.path).get(SUBJECT.term_label,SUBJECT.neptun_subject_id),added[0])
    def test_existing_manual_binding_never_overwritten(self):
        manual=self.store.set(SUBJECT,MoodleCandidate(77,'User-selected course'))
        data=self.path.read_bytes()
        self.assertEqual(self.store.bind_unique((SUBJECT,),(COURSE,),TRAINING),())
        self.assertEqual(self.path.read_bytes(),data)
        self.assertEqual(self.store.get(SUBJECT.term_label,SUBJECT.neptun_subject_id),manual)
    def test_existing_automatic_binding_never_remapped(self):
        self.store.bind_unique((SUBJECT,),(COURSE,),TRAINING)
        saved=self.path.read_bytes()
        self.store.bind_unique((SUBJECT,),(replace(COURSE,course_id=88),),TRAINING)
        self.assertEqual(self.path.read_bytes(),saved)
    def test_ambiguous_no_write(self):
        self.store.bind_unique((SUBJECT,),(COURSE,replace(COURSE,course_id=43)),TRAINING)
        self.assertFalse(self.path.exists())
    def test_two_subjects_contesting_one_course_no_write(self):
        other=replace(SUBJECT,neptun_subject_id='other')
        self.store.bind_unique((SUBJECT,other),(COURSE,),TRAINING)
        self.assertFalse(self.path.exists())
    def test_stale_same_subject_id_is_migrated_to_live_id(self):
        old=replace(SUBJECT,neptun_subject_id='old-subject')
        saved=self.store.set(old,COURSE)
        added=self.store.bind_unique((SUBJECT,),(COURSE,),TRAINING)
        self.assertEqual(len(added),1)
        self.assertEqual(added[0].binding_id,saved.binding_id)
        self.assertEqual(added[0].provenance,'user_confirmed')
        self.assertIsNone(self.store.get(SUBJECT.term_label,'old-subject'))
        self.assertEqual(self.store.get(SUBJECT.term_label,SUBJECT.neptun_subject_id),added[0])
    def test_existing_different_subject_destination_not_reassigned(self):
        old=replace(SUBJECT,neptun_subject_id='old-subject',neptun_subject_name='Different subject')
        self.store.set(old,COURSE)
        self.assertEqual(self.store.bind_unique((SUBJECT,),(COURSE,),TRAINING),())
        self.assertIsNotNone(self.store.get(SUBJECT.term_label,'old-subject'))
    def test_live_same_name_destination_conflict_not_reassigned(self):
        other=replace(SUBJECT,neptun_subject_id='other')
        self.store.set(other,COURSE)
        self.assertEqual(self.store.bind_unique((SUBJECT,other),(COURSE,),TRAINING),())
        self.assertIsNone(self.store.get(SUBJECT.term_label,SUBJECT.neptun_subject_id))
    def test_bound_live_id_removes_equivalent_stale_duplicate(self):
        stale=replace(SUBJECT,neptun_subject_id='old-subject')
        self.store.set(stale,COURSE)
        current=self.store.set(SUBJECT,COURSE)
        self.assertEqual(self.store.bind_unique((SUBJECT,),(COURSE,),TRAINING),())
        self.assertIsNone(self.store.get(SUBJECT.term_label,'old-subject'))
        self.assertEqual(self.store.get(SUBJECT.term_label,SUBJECT.neptun_subject_id),current)
    def test_manual_choice_overrides_auto_explicitly(self):
        self.store.bind_unique((SUBJECT,),(COURSE,),TRAINING)
        manual=self.store.set(SUBJECT,MoodleCandidate(88,'Explicit correction'))
        self.assertEqual((manual.provenance,manual.moodle_course_id),('user_confirmed',88))
    def test_save_failure_preserves_store(self):
        with patch.object(self.store,'_save',side_effect=BindingError()):
            with self.assertRaises(BindingError):
                self.store.bind_unique((SUBJECT,),(COURSE,),TRAINING)
        self.assertIsNone(self.store.get(SUBJECT.term_label,SUBJECT.neptun_subject_id))
    def test_loading_not_missing(self):
        state,msg=binding_presentation(self.store,None,'loading',(),'idle')
        self.assertEqual(state,'loading'); self.assertNotIn('binding',msg.lower())
    def test_inventory_error_not_missing(self):
        state,msg=binding_presentation(self.store,None,'error',(),'complete')
        self.assertEqual(state,'error'); self.assertIn('subjects',msg)
    def test_empty_not_missing(self):
        state,msg=binding_presentation(self.store,None,'complete',(),'complete')
        self.assertEqual(state,'idle'); self.assertIn('No registered subjects',msg)
    def test_broken_store_not_missing(self):
        state,msg=binding_presentation(None,SUBJECT,'complete',(COURSE,),'complete')
        self.assertEqual(state,'error'); self.assertIn('could not be read',msg)
    def test_moodle_error_not_missing(self):
        state,msg=binding_presentation(self.store,SUBJECT,'complete',(),'error')
        self.assertEqual(state,'error'); self.assertIn('Moodle courses could not be loaded',msg)
    def test_bound_unavailable_kept_for_manual_replacement(self):
        self.store.set(SUBJECT,COURSE)
        state,msg=binding_presentation(self.store,SUBJECT,'complete',(),'complete')
        self.assertEqual(state,'manual'); self.assertIn('preserved',msg)
        self.assertIsNotNone(self.store.get(SUBJECT.term_label,SUBJECT.neptun_subject_id))


class IntegrationChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])
    def setUp(self):
        self.addCleanup(patch.stopall)
        patch('socket.socket.connect',side_effect=AssertionError('offline')).start()
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.store=BindingStore(Path(self.temp.name)/'bindings.json')
        self.api=SessionController(); self.api._session=object(); self.api._state=ConnectionState(True,TRAINING)
        self.moodle=MoodleSessionController()
        self.moodle._client=SimpleNamespace(close=lambda:None)
        self.moodle._publish('connected')
        self.academic=AcademicService(self.api,self.moodle,store=self.store)
        self.academic.terms=(('2026/27/1','term'),)
        self.academic.term='2026/27/1'
        self.academic.subjects=(SUBJECT,)
        self.academic.selected_id=SUBJECT.neptun_subject_id
        self.academic.subject_status=Section('complete')
        self.academic.courses=(COURSE,)
        self.academic.course_status=Section('complete')
        patch.object(self.academic,'read_tasks').start()
        self.materials=MaterialsService(self.api,self.moodle,self.store,root=self.temp.name,binding_source=self.academic)
        self.materials.terms=self.academic.terms
        self.materials.term=SUBJECT.term_label
        self.materials.subjects=(SUBJECT,)
        self.materials.subject_status='complete'
        self.materials.selected_id=SUBJECT.neptun_subject_id
        self.av=AcademicView(); self.av.bind(self.academic)
        self.mv=MaterialsView(); self.mv.bind(self.materials)
        self.addCleanup(self.av.close); self.addCleanup(self.mv.close)
        self.addCleanup(self.academic.close); self.addCleanup(self.materials.close)
    def test_materials_first_resolves_without_activating_academic_tab(self):
        self.assertFalse(self.academic._active)
        self.materials._binding_source_changed()
        self.assertIsNotNone(self.materials.binding)
        self.assertTrue(self.mv.binding_candidates.isHidden())
        self.assertTrue(self.av.candidates.isHidden())
        self.assertIn('automatically linked',self.mv.binding.text())
    def test_manual_controls_only_for_unresolved_subject(self):
        self.academic.courses=(COURSE,replace(COURSE,course_id=43))
        self.academic.changed.emit()
        self.assertIsNone(self.materials.binding)
        self.assertFalse(self.mv.binding_candidates.isHidden())
        self.assertFalse(self.av.candidates.isHidden())
    def test_materials_manual_choice_shared_and_controls_hide(self):
        self.academic.courses=(COURSE,replace(COURSE,course_id=43))
        self.academic.changed.emit()
        self.materials.set_binding(43)
        self.assertEqual(self.academic.get_binding().moodle_course_id,43)
        self.assertTrue(self.mv.binding_candidates.isHidden())
        self.assertTrue(self.av.candidates.isHidden())
    def test_existing_binding_hides_controls(self):
        self.store.set(SUBJECT,COURSE)
        self.academic.changed.emit()
        self.assertTrue(self.av.confirm.isHidden())
        self.assertTrue(self.av.remove.isHidden())
        self.assertTrue(self.mv.binding_confirm.isHidden())
    def test_context_action_allows_explicit_correction(self):
        self.academic.resolve_bindings((SUBJECT,))
        self.mv._edit_link(); self.av._edit_link()
        self.assertFalse(self.mv.binding_candidates.isHidden())
        self.assertFalse(self.av.candidates.isHidden())
    def test_unavailable_binding_shows_subject_specific_picker(self):
        old=self.store.set(SUBJECT,COURSE)
        self.academic.courses=(replace(COURSE,course_id=43),)
        self.academic.changed.emit()
        self.assertEqual(self.materials.binding,old)
        self.assertFalse(self.mv.binding_candidates.isHidden())
        self.assertIn('unavailable',self.mv.binding.text())
    def test_loading_hides_manual_controls(self):
        self.materials.subjects=(); self.materials.subject_status='loading'; self.mv.render()
        self.assertIn('Loading registered',self.mv.binding.text())
        self.assertTrue(self.mv.binding_candidates.isHidden())
    def test_no_network_from_matching(self):
        with patch.object(self.moodle,'read_courses') as courses, patch.object(self.moodle,'read_assignments') as tasks:
            self.materials._binding_source_changed()
            courses.assert_not_called(); tasks.assert_not_called()
    def test_auto_save_failure_is_error_not_manual_guess(self):
        with patch.object(self.store,'_save',side_effect=BindingError()):
            self.materials._binding_source_changed()
        self.assertEqual(self.materials.binding_display()[0],'error')
        self.assertTrue(self.mv.binding_candidates.isHidden())

    def wait(self, predicate):
        deadline=time.monotonic()+3
        while not predicate() and time.monotonic()<deadline:
            self.app.processEvents(); time.sleep(.005)
        self.assertTrue(predicate())

    def test_public_materials_activation_fetches_then_links(self):
        self.academic.course_status=Section()
        self.academic.courses=()
        self.materials.subjects=()
        self.materials.subject_status='idle'
        self.moodle._client=SimpleNamespace(close=lambda:None,list_courses=lambda:[SimpleNamespace(id=COURSE.course_id,name=COURSE.name)])
        with patch('academic.sources.list_terms',return_value=(('2026/27/1','term'),)), \
             patch('academic.sources.list_subjects',return_value=AcademicInventory((SUBJECT,))):
            self.materials.activate()
            self.wait(lambda:self.materials.subject_status=='complete' and self.materials.binding is not None and not self.moodle.busy)
        self.assertFalse(self.academic._active)
        self.assertEqual(self.materials.binding.provenance,'automatic_name_v1')
        self.assertTrue(self.mv.binding_confirm.isHidden())

    def test_materials_opened_before_moodle_login_recovers(self):
        self.moodle._client=None; self.moodle._publish('disconnected')
        self.academic.course_status=Section('error')
        with patch('academic.sources.list_terms',return_value=(('2026/27/1','term'),)), \
             patch('academic.sources.list_subjects',return_value=AcademicInventory((SUBJECT,))):
            self.materials.activate()
            self.wait(lambda:self.materials.subject_status=='complete')
        self.assertIsNone(self.materials.binding)
        self.moodle._client=SimpleNamespace(close=lambda:None,list_courses=lambda:[SimpleNamespace(id=COURSE.course_id,name=COURSE.name)])
        self.moodle._publish('connected')
        self.wait(lambda:self.materials.binding is not None and not self.moodle.busy)
        self.assertTrue(self.mv.binding_candidates.isHidden())


if __name__=='__main__':
    unittest.main()
