"""Qt facade: no raw sessions, no dependence on Academic selection or widgets."""
from datetime import date
from threading import Event
from uuid import uuid4
from PySide6.QtCore import QObject, QThread, QTimer, Signal
from academic import sources
from academic.matching import binding_presentation
from companion.calendar_api import CalendarReader
from .models import MaterialTarget, LectureBundle, MESSAGES
from .artifacts import ArtifactStore, bundle_key, lecture_key
from .timeline import (RangeStore, SemesterRange, SemesterReader, Timeline, weeks, occurrences,
                       lecture_number_dates)
from .range_reader import ExportIntervalReader
from .lecture_notes import LectureNoteController


class _Reader(QThread):
    def __init__(self, parent, operation, stamp):
        super().__init__(parent)
        self.operation, self.stamp = operation, stamp
        self.cancelled = Event()
        self.result = None
        self.failed = False

    def run(self):
        try:
            self.result = self.operation(self.cancelled)
        except Exception:
            self.failed = True


class MaterialsService(QObject):
    changed = Signal()
    closed = Signal()

    def __init__(self, neptun, moodle, bindings, parent=None, root=None, binding_source=None,
                 ai_availability=None):
        super().__init__(parent)
        self._neptun, self._moodle, self._bindings = neptun, moodle, bindings
        self._binding_source = binding_source
        self._resolving_bindings = False
        self.subject_status = 'idle'
        self.root, self.ranges = root, RangeStore(root)
        self.lecture_notes = LectureNoteController(root, self, ai_availability=ai_availability)
        self.terms, self.subjects = (), ()
        self.term = self.selected_id = ''
        self.interval = None
        self.timeline = Timeline()
        self.week = None
        self.occurrence_id = ''
        self.undated = False
        self.search_result = self.bundle = None
        self.message = 'Load registered subjects to begin.'
        self.progress = ''
        self._active = self._closed = False
        self._worker = self._calendar = None
        self._range_reader = None
        self.range_status = 'idle'
        self._kind = ''
        self._pending = None
        self._ticket = None
        self._requested_target = None
        self._revision = 0
        self._cache = {}
        self._moodle_generation = moodle._generation
        self._moodle_connected = moodle.authenticated
        self._pump_timer = QTimer(self)
        self._pump_timer.setInterval(200)
        self._pump_timer.timeout.connect(self._pump)
        moodle.read_completed.connect(self._moodle_done)
        moodle.changed.connect(self._moodle_changed)
        moodle.materials_progress.connect(self._progress)
        neptun.session_invalidated.connect(self._reset)
        neptun.login_finished.connect(self._login)
        if binding_source is not None:
            binding_source.changed.connect(self._binding_source_changed)

    @property
    def busy(self):
        return self._worker is not None or self._ticket is not None or self._pending is not None

    @property
    def selected(self):
        return next((s for s in self.subjects if s.neptun_subject_id == self.selected_id), None)

    @property
    def binding(self):
        return self._bindings.get(self.term, self.selected_id) if self._bindings else None

    @property
    def binding_courses(self):
        return self._binding_source.courses if self._binding_source is not None else ()

    @property
    def binding_course_status(self):
        return self._binding_source.course_status.status if self._binding_source is not None else 'idle'

    def binding_display(self):
        source = self._binding_source
        return binding_presentation(self._bindings, self.selected, self.subject_status, self.binding_courses,
            self.binding_course_status, self._neptun.state.training_name,
            (source._store_error or source._binding_save_error) if source is not None else '')

    def refresh_binding_courses(self):
        if self._binding_source is not None:
            self._binding_source.refresh_courses()

    def set_binding(self, course_id):
        if not self.busy and self.selected is not None and self._binding_source is not None:
            self._binding_source.set_binding_for(self.selected, course_id)

    def _binding_source_changed(self):
        if self._closed or self._resolving_bindings:
            return
        self._resolving_bindings = True
        try:
            if self.subject_status == 'complete':
                self._binding_source.resolve_bindings(self.subjects)
            self.bindings_changed()
            self.changed.emit()
        finally:
            self._resolving_bindings = False

    @property
    def range_scope(self):
        return (dict(self.terms).get(self.term, ''), self._neptun.state.training_name)

    @property
    def week_choices(self):
        return weeks(self.interval) if self.interval else ()

    @property
    def lecture_choices(self):
        return occurrences(self.timeline, self.selected_id, *self.week) if self.week and not self.undated else ()

    def _stamp(self):
        return self._neptun._generation, self._revision

    def activate(self):
        if self._binding_source is not None and self._binding_source.course_status.status in ('idle', 'error'):
            self.refresh_binding_courses()
        if not self._active:
            self._active = True
            self.refresh()
        else:
            # BindingStore is the shared Academic instance; re-check its current revision.
            self.changed.emit()

    def _launch(self, kind, operation):
        if self._worker is not None or self._closed:
            return False
        self._kind = kind
        self._worker = _Reader(self, operation, self._stamp())
        self._worker.finished.connect(self._done)
        self._worker.start()
        self.changed.emit()
        return True

    def refresh(self):
        if self.busy:
            return
        if not self._neptun.authenticated:
            self.subject_status = 'error'
            self.message = 'Sign in to Neptun to load registered subjects.'
            self.changed.emit()
            return
        self.message = 'Loading registered terms…'
        self.subject_status = 'loading'
        access = self._neptun.session_access
        self._launch('terms', lambda cancel: sources.list_terms(access, cancel))

    def choose_term(self, term):
        if self.busy or term not in dict(self.terms):
            return
        self.term = term
        self.subjects = ()
        self.selected_id = ''
        self._clear_selection()
        self.timeline = Timeline()
        self.interval = None
        self.week = None
        self.range_status = 'loading'
        access, term_id = self._neptun.session_access, dict(self.terms)[term]
        self.message = 'Loading registered subjects…'
        self.subject_status = 'loading'
        self._launch('subjects', lambda cancel: sources.list_subjects(access, term, term_id, cancel))

    def _done(self):
        worker, kind = self._worker, self._kind
        self._worker = None
        if worker is None:
            return
        current = not self._closed and not worker.cancelled.is_set() and worker.stamp == self._stamp()
        if worker.cancelled.is_set() and not self._closed:
            self.message = MESSAGES['cancelled']
            if kind == 'range':
                self.range_status = 'unavailable'
            if kind in ('terms', 'subjects'):
                self.subject_status = 'error'
        if current:
            if worker.failed:
                if kind == 'range':
                    self.interval = self.ranges.load(self.range_scope)
                    self.range_status = 'fallback' if self.interval else 'unavailable'
                    self.message = ('Automatic browsing range unavailable; using the previously confirmed teaching range.'
                                    if self.interval else 'Browsing range unavailable. Retry Load date ranges, or use Undated / topic materials.')
                    if self.interval:
                        self._choose_week()
                        self.load_timeline()
                elif kind in ('terms', 'subjects'):
                    self.subject_status = 'error'
                    self.message = 'Neptun read failed. Check sign-in and retry; the range is not treated as empty.'
                else:
                    self.message = 'Calendar unavailable; browsing dates remain available.'
            elif kind == 'terms':
                self.terms = worker.result
                labels = [x[0] for x in self.terms]
                self.message = 'No registered terms returned.'
                self.subject_status = 'empty'
                if labels:
                    self.choose_term(self.term if self.term in labels else labels[0])
            elif kind == 'subjects':
                self.subjects = worker.result.subjects
                self.subject_status = worker.result.status
                self.selected_id = self.subjects[0].neptun_subject_id if self.subjects else ''
                if self._binding_source is not None:
                    self._binding_source_changed()
                self.load_range()
            elif kind == 'range':
                self.interval = worker.result
                self.range_status = 'complete'
                self._choose_week()
                self.load_timeline()
            elif kind == 'timeline':
                self.timeline = worker.result
                self.message = ('Semester Calendar loaded.' if all(c.status == 'complete' for c in self.timeline.coverage)
                                else 'Some Calendar ranges are failed, partial or unloaded; Moodle search remains available.')
        worker.deleteLater()
        self.changed.emit()
        if self._closed:
            self.closed.emit()

    def _choose_week(self):
        self.week = next(((a, b) for _, a, b in self.week_choices if a <= date.today() <= b),
                         self.week_choices[0][1:] if self.week_choices else None)

    def load_range(self, refresh=False):
        if self.busy or not self.term or not self._neptun.authenticated:
            return
        self._clear_selection()
        self.interval = None
        self.week = None
        self.timeline = Timeline()
        self.range_status = 'loading'
        if self._range_reader is None:
            self._range_reader = ExportIntervalReader(self._neptun.session_access, self._neptun._generation)
        reader, term_id, label = self._range_reader, dict(self.terms)[self.term], self.term
        self.message = 'Loading Calendar export browsing bounds…'
        self._launch('range', lambda cancel: reader.read(term_id, label, cancel, refresh=refresh))

    def confirm_range(self, start, end, numbered=False):
        if self.busy or not self.term:
            return
        try:
            interval = SemesterRange(start, end, numbered)
            self.ranges.save(self.range_scope, interval)
            self.interval = interval
            self.week = next(((a, b) for _, a, b in self.week_choices if a <= date.today() <= b), self.week_choices[0][1:])
            self._clear_selection()
            self.load_timeline()
        except (ValueError, OSError):
            self.message = 'Could not save this teaching period. Use 1–240 days and check local storage.'
            self.changed.emit()

    def load_timeline(self):
        if not self.interval or self.busy or not self._neptun.authenticated:
            return
        self._calendar = CalendarReader(self._neptun.session_access, self._neptun._generation)
        reader = SemesterReader(self._calendar, self._neptun._generation, dict(self.terms)[self.term], self._cache)
        interval = self.interval
        self.message = 'Loading semester Calendar in bounded windows…'
        self._launch('timeline', lambda cancel: reader.read(interval, cancel))

    def _clear_selection(self):
        self._revision += 1
        self.search_result = self.bundle = None
        self.occurrence_id = ''
        self.progress = ''
        self._sync_lecture_notes()

    def _lecture_context(self):
        target = self.target()
        return ('lecture:' + lecture_key(target)) if target else (
            self.term, self.selected_id, self.week, self.occurrence_id, self.undated)

    def _sync_lecture_notes(self):
        self.lecture_notes.sync_bundle(self._lecture_context(), self.bundle, self.target())

    def select(self, subject=None, week=None, occurrence=None, undated=None):
        if self.busy:
            return
        if subject is not None:
            self.selected_id = subject
        if week is not None:
            self.week = week
        if undated is not None:
            self.undated = undated
        self._clear_selection()
        if occurrence is not None:
            self.occurrence_id = occurrence
            self._sync_lecture_notes()
        self.changed.emit()

    def target(self):
        if not self.selected or not self.binding or not (self.undated or self.week):
            return None
        if self.binding_display()[0] != 'linked':
            return None
        occurrence = next((e for e in self.lecture_choices if e.source_event_id == self.occurrence_id), None)
        count = sum(e.start_local.date() == occurrence.start_local.date() for e in self.lecture_choices) if occurrence else 0
        number_dates = lecture_number_dates(self.timeline, self.selected_id, self.interval, occurrence)
        b = self.binding
        return MaterialTarget(self.selected_id, self.selected.display_name, dict(self.terms)[self.term], self.term,
            b.binding_id + ':' + b.updated_at, b.moodle_course_id, *(self.week if not self.undated else (None, None)),
            self.occurrence_id, occurrence.start_local.date() if occurrence else None, count, self.undated,
            occurrence_start_local=occurrence.start_local if occurrence else None,
            occurrence_end_local=occurrence.end_local if occurrence else None,
            neptun_course_id=occurrence.course_source_id if occurrence else '',
            course_code=occurrence.course_code if occurrence else '', course_type=occurrence.course_type if occurrence else '',
            local_subject_id=b.binding_id, number_dates=number_dates)

    def _selected_candidates(self, slide_id='', recording_id=''):
        if self.search_result is None:
            return {}
        selected = {}
        for kind, key, result in (('slides', slide_id, self.search_result.slides),
                                  ('recording', recording_id, self.search_result.recording)):
            candidate = next((c for c in result.candidates
                              if c.candidate_id == key and c.supported), None)
            if candidate:
                selected[kind] = candidate
        return selected

    def _restore_local(self, slide_id='', recording_id='', emit=False):
        target = self.target()
        selected = self._selected_candidates(slide_id, recording_id)
        if target is None or not selected:
            restored = None
        else:
            store = ArtifactStore(self.root)
            values = {'target': target, 'status': 'complete'}
            found = False
            for kind, candidate in selected.items():
                files = store.cached(bundle_key(target, candidate.stable_source_identity, kind))
                if kind == 'slides':
                    values.update(slide_candidate_id=candidate.candidate_id,
                                  slide_artifact=files[0] if files else None,
                                  slide_status='ready' if files else 'not_downloaded')
                else:
                    values.update(recording_candidate_id=candidate.candidate_id,
                                  audio_artifacts=files,
                                  recording_status='ready' if files else 'not_downloaded')
                found = found or bool(files)
            restored = LectureBundle(**values) if found else None
        if restored != self.bundle:
            self.bundle = restored
            self._sync_lecture_notes()
            if emit:
                self.changed.emit()
        return restored

    def inspect_local(self, slide_id='', recording_id=''):
        if not self.busy:
            return self._restore_local(slide_id, recording_id, emit=True)

    def downloaded_components(self, slide_id='', recording_id=''):
        target = self.target()
        if target is None:
            return ()
        store = ArtifactStore(self.root)
        return tuple(kind for kind, candidate in self._selected_candidates(slide_id, recording_id).items()
                     if store.cached(bundle_key(target, candidate.stable_source_identity, kind)))

    def search(self):
        if self.busy:
            return
        target = self.target()
        if target is None:
            self.message = 'Confirm a Moodle binding in Academic and choose a week or Undated / topic materials.'
        elif not self._moodle.authenticated:
            self.message = MESSAGES['authentication_required']
        else:
            self.search_result = self.bundle = None
            self.message = 'Inspecting Moodle metadata; no media download…'
            self._enqueue(target, None)
        self.changed.emit()

    def retrieve(self, slide_id='', recording_id='', replace_existing=False):
        if self.busy or self.search_result is None:
            return
        selected = self._selected_candidates(slide_id, recording_id)
        if selected:
            self._enqueue(self.target(), selected, replace_existing)
        self.changed.emit()

    def _enqueue(self, target, selected, replace_existing=False):
        self._requested_target = target
        self._pending = (target, selected, self._stamp(), self._moodle._generation, replace_existing)
        self._pump_timer.start()
        self._pump()

    def _pump(self):
        if self._pending is None or self._closed:
            self._pump_timer.stop()
            return
        target, selected, stamp, generation, replace_existing = self._pending
        if stamp != self._stamp() or generation != self._moodle._generation or not self._moodle.authenticated:
            self.cancel()
            return
        if self._moodle.busy:
            return
        ticket = ('materials', uuid4().hex, stamp, generation)
        self._ticket = ticket
        if self._moodle.read_materials(target, ticket, selected=selected, root=self.root,
                                       replace_existing=replace_existing):
            self._pending = None
            self._pump_timer.stop()
        else:
            self._ticket = None
            self._pending = None
            self.message = MESSAGES['stale_selection']
            self._pump_timer.stop()
        self.changed.emit()

    def _moodle_done(self, ticket, operation, result):
        if ticket != self._ticket:
            return
        self._ticket = None
        if (not self._closed and ticket[2] == self._stamp() and ticket[3] == self._moodle._generation
                and self._requested_target == self.target()):
            if result.status == 'cancelled':
                if operation == 'materials_acquire':
                    self.bundle = result  # Already published slides survive cancelled audio.
                self.message = MESSAGES['cancelled']
            else:
                if operation == 'materials_search':
                    self.search_result = result
                    defaults = {}
                    for kind in ('slides', 'recording'):
                        component = getattr(result, kind)
                        if component.status == 'found' and component.candidates:
                            defaults[kind] = component.candidates[0].candidate_id
                    restored = self._restore_local(defaults.get('slides', ''), defaults.get('recording', ''))
                    self.message = ('Search complete. Downloaded files are shown below.' if restored else
                                    'Search complete. Choose candidates, then Retrieve selected.')
                else:
                    self.bundle = result
                    self.message = 'Local artifacts ready.' if result.status == 'complete' else 'Acquisition completed with issues.'
                    self._sync_lecture_notes()
                if result.diagnostics:
                    self.message += ' ' + ' '.join(MESSAGES.get(d, 'Material operation could not complete.') for d in result.diagnostics)
        self.changed.emit()
        if self._closed:
            self.closed.emit()

    def _progress(self, ticket, stage, value):
        labels = {'audio': 'Encoding audio', 'downloading_slides': 'Downloading slides', 'downloading_recording': 'Downloading recording',
                  'resolving_recording': 'Resolving recording', 'local_snapshot': 'Using verified local snapshot'}
        if ticket == self._ticket and stage in labels:
            self.progress = labels[stage] + (f' · {value:.0f} seconds' if stage == 'audio' else f' · {value / 1_000_000:.1f} MB' if value else '')
            self.changed.emit()

    def cancel(self):
        self._pending = None
        self._pump_timer.stop()
        if self._worker:
            self._worker.cancelled.set()
        if self._calendar:
            self._calendar.invalidate()
        if self._range_reader and self._kind == 'range' and self._worker:
            self._range_reader.invalidate()
            self._range_reader = None
        if self._ticket:
            self._moodle.cancel_materials(self._ticket)
        self.message = 'Cancelling…' if self.busy else MESSAGES['cancelled']
        self.changed.emit()

    def _reset(self):
        self.cancel()
        self._ticket = None
        self._clear_selection()
        self._cache.clear()
        if self._range_reader:
            self._range_reader.invalidate()
            self._range_reader = None
        self.interval = self.week = None
        self.range_status = 'unavailable'
        self.subjects = ()
        self.subject_status = 'error'
        self.timeline = Timeline()
        self.message = 'Neptun session changed. Reload registered subjects after sign-in.'
        self.changed.emit()

    def _login(self, success, message):
        if success and self._active and not self._closed:
            QTimer.singleShot(0, self.refresh)

    def _moodle_changed(self, state):
        connected_now = self._moodle.authenticated
        became_connected = connected_now and not self._moodle_connected
        self._moodle_connected = connected_now
        if self._moodle_generation != self._moodle._generation or not state.connected:
            self._moodle_generation = self._moodle._generation
            if self._ticket:
                self._moodle.cancel_materials(self._ticket)
            self._ticket = self._pending = None
            self.search_result = None
            self.message = 'Moodle session changed. Search again after sign-in.'
            self.changed.emit()
        if became_connected and self._active and not self._closed and self._binding_source is not None:
            QTimer.singleShot(0, self.refresh_binding_courses)

    def close(self):
        self._closed = True
        self.cancel()
        self.lecture_notes.close()

    def bindings_changed(self):
        if self._requested_target is not None and self._requested_target != self.target():
            self.cancel()
            self._clear_selection()
            self._requested_target = None
            self.message = 'Moodle binding changed. Search again.'
            self.changed.emit()
