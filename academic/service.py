"""Academic facade: immutable view data, independent source loading and bindings."""
from dataclasses import replace
from datetime import date, timedelta
from threading import Event
from uuid import uuid4

from PySide6.QtCore import QObject, QThread, QTimer, Signal

from companion.calendar_api import CalendarReader
from companion.registered_courses_api import RegisteredCoursesError
from . import sources
from .bindings import BindingStore, BindingError, suggestions, clean_text
from .matching import binding_presentation
from .models import AcademicClass, AcademicTask, MoodleCandidate, Section


def classes_for(subject, result):
    rows = tuple(AcademicClass(e.source_event_id, subject.academic_subject_id, e.start_local, e.end_local,
        e.course_type, e.course_code, e.tutor_display, e.location_display, e.is_online,
        e.waiting_list, e.training_source_id, e.course_source_id)
        for e in result.events if e.subject_source_id == subject.neptun_subject_id)
    return Section(result.status, rows, 'Some Calendar records could not be used.' if result.status == 'partial'
        else '' if rows else 'No classes in this date window.')


def tasks_for(subject, binding, result):
    from moodle_acquisition.assignment_transport import assignment_id
    from moodle_acquisition.auth import BASE
    if result.status not in ('complete', 'partial'):
        return Section('error', (), 'Moodle tasks are unavailable. Check Moodle sign-in and retry.')
    found, conflicts, partial = {}, set(), result.status == 'partial'
    for item in result.assignments:
        if item.course_id != binding.moodle_course_id:
            partial = True
            continue
        try:
            title = clean_text(item.title)
            safe_url = BASE + f'mod/assign/view.php?id={item.cmid}' if assignment_id(item.url) == item.cmid else ''
        except Exception:
            partial = True
            continue
        task = AcademicTask(item.cmid, subject.academic_subject_id, title, item.opens_at, item.due_at,
            item.completion_state, safe_url, item.course_id,
            ('source_partial',) if item.diagnostics else ())
        if item.cmid in found and found[item.cmid] != task:
            conflicts.add(item.cmid)
            partial = True
        found[item.cmid] = task
    rows = tuple(sorted((v for k,v in found.items() if k not in conflicts),
                        key=lambda t: (t.due_at is None, t.due_at.isoformat() if t.due_at else '', t.title, t.source_task_id)))
    return Section('partial' if partial else 'complete', rows,
        'Moodle coverage is incomplete; more tasks or dates may be unavailable.' if partial
        else '' if rows else 'No assignments returned by Moodle.')


class _ReadWorker(QThread):
    def __init__(self, parent, kind, operation, stamp):
        super().__init__(parent)
        self.kind, self.operation, self.stamp = kind, operation, stamp
        self.cancelled = Event()
        self.result = None
        self.error = False
        self.error_message = ''

    def run(self):
        try:
            if not self.cancelled.is_set():
                self.result = self.operation(self.cancelled)
        except RegisteredCoursesError as error:
            self.error = True
            self.error_message = str(error)  # Adapter's allowlisted messages only.
        except Exception:
            self.error = True  # Never forward exceptions, raw rows or session data.
        finally:
            self.operation = None


class AcademicService(QObject):
    changed = Signal()

    def __init__(self, neptun, moodle, parent=None, *, store=None):
        super().__init__(parent)
        self._neptun, self._moodle = neptun, moodle
        self._store_error = ''
        try:
            self._store = store if store is not None else BindingStore()
        except BindingError as error:
            self._store = None
            self._store_error = str(error)
        self.terms, self.subjects, self.courses = (), (), ()
        self.unavailable_bindings = ()
        self.term = ''
        self.selected_id = ''
        self.week = date.today() - timedelta(days=date.today().weekday())
        self.classes = Section()
        self.tasks = Section()
        self.subject_status = Section()
        self.course_status = Section()
        self.binding_message = self._store_error
        self._binding_save_error = ''
        self._active = self._closed = False
        self._revision = 0
        self._workers, self._queue = {}, {}
        self._reader = self._reader_scope = None
        self._moodle_pending = None
        self._moodle_queue = {}
        self._moodle_generation = moodle._generation
        self._moodle_connected = moodle.authenticated
        neptun.session_invalidated.connect(self._neptun_reset)
        neptun.login_finished.connect(self._neptun_login)
        moodle.changed.connect(self._moodle_changed)
        moodle.read_completed.connect(self._moodle_result)

    @property
    def selected(self):
        return next((s for s in self.subjects if s.neptun_subject_id == self.selected_id), None)

    def activate(self):
        if self._closed:
            return
        if not self._active:
            self._active = True
            self.refresh_subjects()
            self.refresh_courses()

    def _stamp(self, kind):
        return (self._neptun._generation, self.term, self._revision if kind == 'classes' else 0)

    def _queue_read(self, kind, operation):
        self._queue[kind] = (operation, self._stamp(kind))
        if kind in self._workers:
            self._workers[kind].cancelled.set()
        self._pump_neptun()

    def _pump_neptun(self):
        if self._closed:
            return
        for kind in tuple(self._queue):
            if kind in self._workers:
                continue
            operation, stamp = self._queue.pop(kind)
            worker = _ReadWorker(self, kind, operation, stamp)
            self._workers[kind] = worker
            worker.finished.connect(self._read_finished)
            worker.start()

    def _read_finished(self):
        worker = self.sender()
        if worker is None or self._workers.get(worker.kind) is not worker:
            return
        del self._workers[worker.kind]
        current = not self._closed and not worker.cancelled.is_set() and worker.stamp == self._stamp(worker.kind)
        if current:
            if worker.kind == 'terms':
                if worker.error:
                    self.subject_status = Section('error', (), worker.error_message or 'Neptun subjects unavailable. Check sign-in and retry.')
                else:
                    self.terms = worker.result
                    labels = [t[0] for t in self.terms]
                    today = date.today()
                    year = today.year if today.month >= 9 else today.year - 1
                    current_term = f'{year}/{str(year + 1)[2:]}/{1 if today.month >= 9 or today.month == 1 else 2}'
                    chosen = self.term if self.term in labels else current_term if current_term in labels else next(iter(labels), '')
                    if chosen:
                        self.choose_term(chosen)
                    else:
                        self.subject_status = Section('error', (), 'Neptun returned no available terms. Refresh subjects to retry.')
            elif worker.kind == 'subjects':
                if worker.error:
                    self.subject_status = Section('error', (), worker.error_message or 'Neptun registered courses unavailable. Check sign-in and retry.')
                else:
                    self.subjects = worker.result.subjects
                    self._apply_bindings()
                    ids = {s.neptun_subject_id for s in self.subjects}
                    self.unavailable_bindings = tuple(replace(b, binding_status='unavailable'
                        if worker.result.status == 'complete' else 'unverified')
                        for b in self._store.for_term(self.term) if b.neptun_subject_id not in ids) if self._store else ()
                    message = ('Registered Courses contains incomplete or conflicting records; some details could not be used.'
                        if worker.result.status == 'partial' else 'Registered subjects for this term.' if self.subjects
                        else 'No registered subjects returned for this term.')
                    if self.unavailable_bindings:
                        message += f' {len(self.unavailable_bindings)} saved Moodle binding(s) have no subject in this inventory; preserved for later verification.'
                    self.subject_status = Section(worker.result.status, (), message)
                    if worker.result.status == 'complete':
                        self.resolve_bindings(self.subjects)
                    self.select_subject(self.selected_id if any(s.neptun_subject_id == self.selected_id for s in self.subjects)
                                        else self.subjects[0].neptun_subject_id if self.subjects else '')
            elif worker.kind == 'classes':
                self.classes = Section('error', (), 'Neptun Calendar unavailable. Check sign-in and retry.') if worker.error else classes_for(self.selected, worker.result)
            self.changed.emit()
        worker.result = None
        worker.deleteLater()
        self._pump_neptun()

    def refresh_subjects(self):
        if not self._neptun.authenticated:
            self.subject_status = Section('error', (), 'Sign in to Neptun to discover subjects.')
            self.changed.emit()
            return
        self.subject_status = Section('loading', (), 'Loading Neptun subjects…')
        access = self._neptun.session_access
        self._queue_read('terms', lambda cancelled: sources.list_terms(access, cancelled))
        self.changed.emit()

    def choose_term(self, term):
        term_id = dict(self.terms).get(term)
        if term_id is None:
            return
        if term != self.term:
            self.subjects = ()
            self.unavailable_bindings = ()
            self.select_subject('')
        self.term = term
        if not self._neptun.authenticated:
            return
        self.subject_status = Section('loading', (), 'Loading registered subjects…')
        access = self._neptun.session_access
        self._queue_read('subjects', lambda cancelled: sources.list_subjects(access, term, term_id, cancelled))
        self.changed.emit()

    def _apply_bindings(self):
        self.subjects = tuple(replace(s, moodle_binding=self._store.get(s.term_label, s.neptun_subject_id)
                                      if self._store else None) for s in self.subjects)

    def get_binding(self, subject_id=None):
        return self._store.get(self.term, subject_id or self.selected_id) if self._store else None

    def binding_status(self):
        binding = self.get_binding()
        if not binding:
            return 'unbound'
        if self.course_status.status != 'complete':
            return 'unverified'
        return 'confirmed' if any(c.course_id == binding.moodle_course_id for c in self.courses) else 'unavailable'

    def suggest_bindings(self):
        return suggestions(self.selected.display_name, self.courses) if self.selected else ()

    def binding_display(self, selected=None, subject_status=None):
        return binding_presentation(self._store, selected or self.selected, subject_status or self.subject_status.status,
            self.courses, self.course_status.status, self._neptun.state.training_name,
            self._store_error or self._binding_save_error)

    def resolve_bindings(self, subjects):
        if (self._closed or not self._store or not self._neptun.authenticated
                or not self._moodle.authenticated or self.course_status.status != 'complete'):
            return
        try:
            terms = {subject.term_label for subject in subjects}
            before = {term: self._store.for_term(term) for term in terms}
            added = self._store.bind_unique(subjects, self.courses, self._neptun.state.training_name)
            self._binding_save_error = ''
            changed = before != {term: self._store.for_term(term) for term in terms}
            if changed:
                self._apply_bindings()
                ids = {s.neptun_subject_id for s in self.subjects}
                status = 'unavailable' if self.subject_status.status == 'complete' else 'unverified'
                self.unavailable_bindings = tuple(replace(b, binding_status=status)
                    for b in self._store.for_term(self.term) if b.neptun_subject_id not in ids)
                if any(b.term_label == self.term and b.neptun_subject_id == self.selected_id for b in added):
                    self.read_tasks()
                self.changed.emit()
        except BindingError as error:
            self._binding_save_error = str(error)
            self.binding_message = str(error)

    def set_binding(self, course_id):
        self.set_binding_for(self.selected, course_id)

    def set_binding_for(self, selected, course_id):
        course = next((c for c in self.courses if c.course_id == course_id), None)
        if not self._store or selected is None or course is None or self.course_status.status != 'complete':
            self.binding_message = self._store_error or 'Choose a course from the current Moodle list.'
        else:
            try:
                self._store.set(selected, course)
                self._binding_save_error = ''
                self.binding_message = 'Moodle binding saved.'
                self._apply_bindings()
                self._revision += 1
                self.read_tasks()
                # A binding revision must not strand an in-flight Classes section.
                if self.classes.status == 'loading':
                    self.read_classes()
            except BindingError as error:
                self.binding_message = str(error)
        self.changed.emit()

    def remove_binding(self):
        if not self._store or not self.selected:
            return
        try:
            self._store.remove(self.term, self.selected_id)
            self._apply_bindings()
            self._revision += 1
            self.binding_message = 'Moodle binding removed.'
            self.read_tasks()
            if self.classes.status == 'loading':
                self.read_classes()
        except BindingError as error:
            self.binding_message = str(error)
        self.changed.emit()

    def select_subject(self, identifier):
        self._revision += 1
        self.selected_id = identifier
        self.binding_message = self._store_error
        self.classes, self.tasks = Section(), Section()
        self.read_classes()
        self.read_tasks()
        self.changed.emit()

    def change_week(self, offset):
        self.week += timedelta(days=7 * offset)
        self._revision += 1
        self.read_classes()
        # Tasks remain visible, but a pending task read must be rescheduled.
        if self.tasks.status == 'loading':
            self.read_tasks()
        self.changed.emit()

    def read_classes(self, *, refresh=False):
        if not self.selected:
            return
        if not self._neptun.authenticated:
            self.classes = Section('error', (), 'Sign in to Neptun to load classes.')
            return
        scope = (self._neptun._generation, self._neptun.session_access)
        if scope != self._reader_scope:
            if self._reader:
                self._reader.invalidate()
            self._reader = CalendarReader(scope[1], scope[0])
            self._reader_scope = scope
        reader, week = self._reader, self.week
        self.classes = Section('loading', (), 'Loading classes…')
        self._queue_read('classes', lambda cancelled: reader.read_classes(week, week + timedelta(days=6), refresh=refresh))

    def refresh_courses(self):
        self.course_status = Section('loading', (), 'Loading Moodle courses…')
        self._moodle_queue['courses'] = (self._revision, None)
        self._pump_moodle()
        self.changed.emit()

    def read_tasks(self):
        self._moodle_queue.pop('assignments', None)
        binding = self.get_binding()
        if not self.selected:
            return
        if not binding:
            self.tasks = Section('unbound', (), 'Connect a Moodle course to see tasks.')
        elif not self._moodle.authenticated:
            self.tasks = Section('error', (), 'Sign in to Moodle to load tasks.')
        elif self.binding_status() == 'unavailable':
            self.tasks = Section('unavailable', (), 'Bound Moodle course is unavailable. Change or remove the binding.')
        elif self.course_status.status != 'complete':
            self.tasks = Section('error', (), 'Load the Moodle course list to verify this binding.')
        else:
            self.tasks = Section('loading', (), 'Loading Moodle tasks…')
            self._moodle_queue['assignments'] = (self._revision, binding)
            self._pump_moodle()

    def _pump_moodle(self):
        if self._closed or self._moodle_pending or self._moodle.busy:
            return
        if not self._moodle.authenticated:
            self._moodle_queue.clear()
            self.course_status = Section('error', (), 'Sign in to Moodle to load courses.')
            return
        kind = next(iter(self._moodle_queue), None)
        if kind is None:
            return
        revision, binding = self._moodle_queue.pop(kind)
        ticket = uuid4().hex
        self._moodle_pending = (ticket, kind, revision, binding, self._moodle._generation)
        accepted = self._moodle.read_courses(ticket) if kind == 'courses' else self._moodle.read_assignments(
            (binding.moodle_course_id,), request_id=ticket)
        if not accepted:
            self._moodle_pending = None
            failure = Section('error', (), 'Moodle read unavailable. Retry when Moodle is ready.')
            if kind == 'courses':
                self.course_status = failure
            else:
                self.tasks = failure
        self.changed.emit()

    def _moodle_result(self, ticket, kind, result):
        pending = self._moodle_pending
        if not pending or pending[0] != ticket:
            return
        self._moodle_pending = None
        if not self._closed and pending[4] == self._moodle._generation:
            if kind == 'courses':
                if result.status == 'complete':
                    self.courses = tuple(MoodleCandidate(c.course_id, c.name) for c in result.courses)
                    self.course_status = Section('complete', self.courses)
                    if self.subject_status.status == 'complete':
                        self.resolve_bindings(self.subjects)
                else:
                    self.courses = ()
                    self.course_status = Section('error', (), 'Moodle courses unavailable. Check sign-in and retry.')
                self.read_tasks()
            elif pending[2] == self._revision and self.selected and pending[3] == self.get_binding():
                self.tasks = tasks_for(self.selected, pending[3], result)
            self.changed.emit()
        QTimer.singleShot(0, self._pump_moodle)

    def _neptun_reset(self):
        if self._closed:
            return
        self._queue.clear()
        for worker in self._workers.values():
            worker.cancelled.set()
        if self._reader:
            self._reader.invalidate()
        self._reader = self._reader_scope = None
        self.classes = Section('error', (), 'Neptun session changed. Sign in to load classes.')
        self.subject_status = Section('error', (), 'Neptun session changed. Refresh subjects after sign-in.')
        self.changed.emit()

    def _neptun_login(self, success, message):
        if success and self._active and not self._closed:
            self.refresh_subjects()

    def _moodle_changed(self, state):
        if self._closed:
            return
        changed = self._moodle_generation != self._moodle._generation or self._moodle_connected != self._moodle.authenticated
        self._moodle_generation, self._moodle_connected = self._moodle._generation, self._moodle.authenticated
        if changed:
            self._moodle_pending = None
            self._moodle_queue.clear()
            self.courses = ()
            self.course_status = Section('error', (), 'Moodle session changed. Reload courses after sign-in.')
            if self.selected:
                self.tasks = Section('error', (), 'Moodle session changed. Sign in to load tasks.')
            if self._active and self._moodle.authenticated:
                self.refresh_courses()
            self.changed.emit()
        QTimer.singleShot(0, self._pump_moodle)

    def close(self):
        self._closed = True
        self._queue.clear()
        self._moodle_queue.clear()
        for worker in tuple(self._workers.values()):
            worker.cancelled.set()
            worker.wait()
            worker.finished.disconnect(self._read_finished)
            worker.result = None
            worker.deleteLater()
        self._workers.clear()
