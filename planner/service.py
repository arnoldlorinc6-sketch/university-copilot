"""Narrow fact tools and approval authority; neither is delegated to the model."""
import re
from planner.context import ContextQuestion, ContextStore, context_from_text, resolve_context
from planner.models import EvaluationRequest
from planner.reader import PlanningReader, COVERAGE
from planner.engine import evaluate, subject_choices


class PlanningSession:
    def __init__(self, access, cancelled, store=None):
        self.reader = PlanningReader(access, cancelled)
        self.store = store or ContextStore()
        self.context = None
        self._context_key = None
        self.draft = {}
        self.pending_context = None
        self.history = []
        self.user_messages = []
        self.mandatory = []
        self.catalogue_notices = []
        self._catalogue_loaded = False
        self.ambiguous = {}
        self.evaluation = None
        self.approved = None
        self.other_choices = {}
        self.audit = []

    def revoke(self):
        self.approved = None

    def confirm_context(self, term, semester, group):
        if not self.reader.terms:
            self.reader.list_terms()
        context = resolve_context(term, semester, group, self.reader.terms)
        if context != self._context_key:
            if self._context_key is not None:
                self.history = []  # Never reuse tool facts from another context.
            self._context_key = context
            self.context = context
            self.draft = dict(term=term, semester=semester, group=group)
            self.mandatory = []
            self.catalogue_notices = []
            self._catalogue_loaded = False
            self.reader.subjects.clear()
            self.reader.courses.clear()
            self.reader._rows_by_reference.clear()
            self.reader._keys.clear()
            self.ambiguous.clear()
            self.other_choices.clear()
            self.evaluation = self.approved = None
            self.store.save(context)
        self.context = context
        self.pending_context = None
        return self.get_mandatory_subjects(context.term_id, context.semester)

    def prepare_message(self, message):
        self.revoke()
        self.evaluation = None
        self.user_messages.append(message)
        self.draft = context_from_text(message, self.draft, self.pending_context)
        term = self.draft.get('term')
        if term and self.draft.get('group') is None:
            self.draft['group'] = self.store.groups().get(term)
        if not self.reader.terms:
            self.reader.list_terms()
        try:
            context = resolve_context(term, self.draft.get('semester'), self.draft.get('group'), self.reader.terms)
        except ContextQuestion as error:
            self.pending_context = error.field
            self.context = None
            self.evaluation = None
            return str(error)
        self.confirm_context(context.term, context.semester, context.group)
        return ''

    def gate(self, term_id=None, semester=None):
        if self.context is None:
            raise ValueError('Confirm academic term, recommended semester and term-specific student group first.')
        if term_id is not None and term_id != self.context.term_id or semester is not None and semester != self.context.semester:
            raise ValueError('Tool context differs from the user-confirmed planning context.')

    def list_terms(self):
        return {'terms': self.reader.list_terms()}

    def get_mandatory_subjects(self, term_id, recommended_semester):
        self.gate(term_id, recommended_semester)
        if not self._catalogue_loaded:
            result = self.reader.search(self.context)
            self.mandatory = [row['reference'] for row in result['subjects'] if row['mandatory']]
            self.catalogue_notices = [row['reference'] for row in result['subjects'] if not row['mandatory']]
            self._catalogue_loaded = True
            self.audit.append('Mandatory subjects: category 1, subject type Kötelező, confirmed term and semester; no course prefetch.')
        return {'subjects': [self.reader.subjects[r].model_dump(mode='json') for r in self.mandatory],
                'notices': [{'title': self.reader.subjects[r].title,
                             'requirement_type': self.reader.subjects[r].requirement_type or 'unavailable'}
                            for r in self.catalogue_notices],
                'limited': len(self.mandatory) + len(self.catalogue_notices) >= 50,
                'state': 'ok' if self.mandatory else 'no_results'}

    def _mentioned(self, value, after=0):
        return any(re.search(r'(?<![\w/-])' + re.escape(value) + r'(?![\w/-])', message, re.I)
                   for message in self.user_messages[after:]) if value else False

    def search_subjects(self, term_id, recommended_semester, query, category, curriculum=''):
        self.gate(term_id, recommended_semester)
        if category not in (1, 2):
            raise ValueError('Only the two validated catalogue categories are supported.')
        if query and not any(query.casefold() in m.casefold() for m in self.user_messages):
            raise ValueError('Ask the user for the subject name or code to search; scope cannot be widened silently.')
        if not query and not any(re.search(r'optional|elective|választható', m, re.I) for m in self.user_messages):
            raise ValueError('A broad optional search requires an explicit user request.')
        if curriculum and not any(curriculum.casefold() in m.casefold() for m in self.user_messages):
            raise ValueError('Ask the user to choose the curriculum label.')
        result = self.reader.search(self.context, query, category, curriculum)
        rows = result['subjects']
        exact = [s for s in rows if s['code'].casefold() == query.casefold()]
        if len(exact) == 1:
            result['subjects'] = exact
            result['state'] = 'exact_code'
        elif query and len(rows) > 1:
            result['state'] = 'ambiguous_choose_subject_code'
            self.ambiguous.update((s['reference'], len(self.user_messages)) for s in rows)
        return result

    def _subject(self, reference):
        self.gate()
        subject = self.reader.subjects.get(reference)
        if subject is None:
            raise ValueError('Choose a verified subject from the current live results.')
        if reference in self.ambiguous and not self._mentioned(subject.code, self.ambiguous[reference]):
            raise ValueError('This subject name is ambiguous. Ask the user to choose an exact subject code.')
        return subject

    def get_subject_courses(self, subject_reference):
        self._subject(subject_reference)
        courses = self.reader.get_courses(subject_reference)
        return {'state': 'ok' if courses else 'no_results',
                'courses': [c.model_dump(mode='json') for c in courses]}

    def get_registered_timetable_context(self, term_id, recommended_semester):
        self.gate(term_id, recommended_semester)
        self.get_mandatory_subjects(term_id, recommended_semester)
        fixed, unknown = self.reader.registered_context()
        return {'courses': [c.model_dump(mode='json') for c in fixed], 'unknowns': list(unknown),
                'coverage_complete': False, 'coverage': COVERAGE}

    def evaluate_schedule(self, request):
        self.gate()
        request = request if isinstance(request, EvaluationRequest) else EvaluationRequest.model_validate(request)
        subjects = [self._subject(ref) for ref in dict.fromkeys(request.subject_references)]
        for subject in subjects:
            if subject.category != 'Mintatantervi' or subject.mandatory:
                self.reader.get_courses(subject.reference)
        # Conversational choices only configure local evaluation. Validate the
        # whole batch before changing state; the model cannot override standard
        # types, invent courses, or select an already registered subject.
        choices = dict(self.other_choices)
        updates = []
        for choice in request.course_choices:
            subject = self._subject(choice.subject_reference)
            if subject not in subjects or subject.category == 'Mintatantervi' and not subject.mandatory:
                raise ValueError('Choose an optional course only for a subject in this planning request.')
            available = self.reader.courses.get(subject.reference, ())
            if subject.registered is not False or any(c.signed is True for c in available):
                raise ValueError('Registered subjects are fixed and cannot receive new course choices.')
            kind = choice.course_type.strip().casefold()
            if kind in ('elmélet', 'gyakorlat'):
                raise ValueError('Lecture/practice group rules cannot be overridden by a course choice.')
            matches = [c for c in available if c.kind.strip().casefold() == kind and
                       (choice.course_code == 'SKIP' or c.code == choice.course_code)]
            if not matches:
                raise ValueError('Use a course type and code from this subject’s live course results.')
            key = (subject.code, matches[0].kind)
            if any(update['key'] == key for update in updates):
                raise ValueError('Specify one choice per subject and course type.')
            choices[key] = choice.course_code
            updates.append({'key': key, 'subject': subject.title, 'course_type': matches[0].kind,
                            'course_code': choice.course_code})
        fixed, unknown = self.reader.registered_context()
        # Keep already registered subjects available as fixed context and for
        # duplicate recognition, including criterion subjects outside new selections.
        subjects.extend(s for s in self.reader.subjects.values() if s.registered is True and s not in subjects)
        self.revoke()
        result = evaluate(self.context, subjects, self.reader.courses, fixed, request,
                          coverage=COVERAGE, other_choices=choices)
        if unknown:
            result = result.model_copy(update={'explanations': result.explanations + unknown,
                'candidates': tuple(c.model_copy(update={
                'unknowns': c.unknowns + unknown, 'verified': False}) for c in result.candidates)})
        notices = tuple(f'{self.reader.subjects[r].title}: {self.reader.subjects[r].requirement_type or "subject type unavailable"}; not a mandatory selection.'
                        for r in self.catalogue_notices)
        if notices:
            result = result.model_copy(update={'explanations': tuple(dict.fromkeys((*notices, *result.explanations)))})
        self.other_choices = choices
        self.evaluation = result
        self.audit.append(f'Deterministic evaluation: {result.visited} combinations, {len(result.candidates)} candidates.')
        output = result.model_dump(mode='json')
        for label, candidate in zip('ABC', output['candidates']):
            candidate['label'] = label
        output['applied_course_choices'] = [{k: v for k, v in update.items() if k != 'key'} for update in updates]
        return output

    def approve(self, reference):
        self.gate()
        candidate = next((c for c in self.evaluation.candidates if c.reference == reference), None) if self.evaluation else None
        if candidate is None or not candidate.verified or not candidate.complete or not candidate.courses:
            raise ValueError('Select a fully verified option with no conflicts or unavailable times before approving.')
        self.approved = candidate
        return candidate

    def queue_payload(self):
        self.gate()
        if self.approved is None:
            raise ValueError('Explicit approval of the selected verified option is required.')
        if not self.approved.verified or not self.approved.complete or self.approved.unresolved:
            raise ValueError('A partial layout cannot be saved as a complete registration plan.')
        from datetime import datetime, timezone
        subjects = []
        for ref in dict.fromkeys(c.subject_reference for c in self.approved.courses):
            subject = self._subject(ref)
            if subject.category == 'Mintatantervi' and not subject.mandatory:
                raise ValueError('This subject is not a mandatory selection in the current catalogue.')
            all_courses = self.reader.courses.get(ref, ())
            if subject.registered is not False or any(c.signed is True for c in all_courses):
                raise ValueError('An already registered subject cannot enter the new registration queue.')
            selected = [c for c in self.approved.courses if c.subject_reference == ref]
            required, issues, _ = subject_choices(self.context, subject, all_courses, self.other_choices)
            if issues or not required or any(not any(c in selected for c in pool) for pool in required):
                raise ValueError('Select all required course types before saving this subject.')
            subjects.append({'title': subject.title, 'code': subject.code, 'category': subject.category,
                'courses': [{'code': c.code, 'type': c.kind, 'times': list(c.times)} for c in selected]})
        return {'term': self.context.term, 'semester': self.context.semester, 'group': self.context.group,
                'created_at': datetime.now(timezone.utc).isoformat(), 'subjects': subjects,
                'rationale': f'Gap minutes: {self.approved.gap_minutes}; early minutes: {self.approved.early_minutes}.',
                'coverage': COVERAGE}
