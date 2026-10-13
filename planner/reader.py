"""Purpose-specific adapter over SubjectApi and the controller-owned session lock.

Private rows/IDs stay here. Only validated fact models cross to planning tools.
Register keeps its own driver and catalogue selection state.
"""
from companion.subject_api import SubjectApi, CatalogueError, text, number, course_times
from planner.engine import normalize_meetings
from planner.models import SubjectFact, CourseFact

COVERAGE = ('Partial registered timetable: only subjects returned by the selected term/semester '
            'catalogue searches (at most 50 per query). Other categories, semesters, completed '
            'subjects and results beyond that limit may be absent. Conflicts are checked only '
            'against the verified loaded scope; this is not a complete timetable guarantee.')


class PlanningReader:
    def __init__(self, access, cancelled):
        self._access, self._cancelled = access, cancelled
        self._driver = SubjectApi()
        self._rows_by_reference, self._keys = {}, {}
        self.subjects, self.courses = {}, {}
        self.terms = []

    def _call(self, operation):
        if self._cancelled.is_set():
            raise CatalogueError('Planning cancelled.')
        return self._access.call(operation, self._cancelled)

    def list_terms(self):
        rows = self._call(lambda s: self._driver._rows(s, 'Terms'))
        self.terms = [dict(label=text(r.get('text')), term_id=r['value']) for r in rows
                      if text(r.get('text')) and type(r.get('value')) is int]
        return self.terms

    def search(self, context, query='', category=1, curriculum=''):
        def read(session):
            params = {'request.hasCompletedSubjects': 'false', 'request.subjectType': category,
                      'request.termId': context.term_id, 'request.hasRegisteredSubjects': 'true',
                      'request.hasScheduledSubjects': 'false', 'sortAndPage.firstRow': 0,
                      'sortAndPage.lastRow': 50, 'sortAndPage.title': 'asc',
                      'request.suggestedTermNumber': context.semester}
            if query.strip():
                params['request.title'] = query.strip()
            if category == 2:
                curricula = self._driver._rows(session, 'Curriculum',
                    {'subjectType': 2, 'termId': context.term_id})
                choices = [r for r in curricula if type(r.get('value')) is int and text(r.get('text'))]
                if not curriculum and len(choices) == 1:
                    curriculum_id = choices[0]['value']
                else:
                    matches = [r for r in choices if text(r['text']) == curriculum]
                    if len(matches) != 1:
                        return None, [text(r['text']) for r in choices]
                    curriculum_id = matches[0]['value']
                params['request.curriculumTemplateId'] = curriculum_id
            return self._driver._rows(session, 'SchedulableSubjects', params), []
        rows, curricula = self._call(read)
        if rows is None:
            return {'state': 'choose_curriculum', 'curricula': curricula, 'subjects': [], 'limited': False}
        result = []
        for row in rows:
            key = tuple(str(row.get(k)) for k in ('id', 'termId', 'curriculumTemplateId', 'curriculumTemplateLineId'))
            reference = self._keys.setdefault(key, f'subject-{len(self._keys) + 1}')
            self._rows_by_reference[reference] = row
            fact = SubjectFact(reference=reference, title=text(row.get('title')), code=text(row.get('code')),
                category='Mintatantervi' if category == 1 else 'Egyéb szabadon választható',
                semester=str(row.get('suggestedTermNumber') or ''),
                requirement_type=text(row.get('type')),
                mandatory=category == 1 and text(row.get('type')).casefold() == 'kötelező',
                registered=row.get('isRegistered') if type(row.get('isRegistered')) is bool else None)
            self.subjects[reference] = fact
            result.append(fact.model_dump(mode='json'))
        return {'state': 'ok' if result else 'no_results', 'subjects': result, 'limited': len(rows) >= 50}

    def get_courses(self, reference, refresh=False):
        if reference not in self._rows_by_reference:
            raise CatalogueError('Choose a subject from live search results first.')
        if not refresh and reference in self.courses:
            return self.courses[reference]
        row = self._rows_by_reference[reference]
        self._driver._subjects = [row]
        def read(session):
            params = {k: row.get(k) for k in ('termId', 'curriculumTemplateId', 'curriculumTemplateLineId')}
            params['subjectId'] = row.get('id')
            if not params['subjectId'] or not params['termId']:
                raise CatalogueError('Course lookup information is unavailable for this subject.')
            return self._driver._rows(session, 'GetSubjectsCourses', {k: v for k, v in params.items() if v is not None})
        rows = self._call(read)
        result = []
        for index, course in enumerate(rows):
            if course.get('subjectId') not in (None, row.get('id')):
                raise CatalogueError('Neptun returned courses for a different subject.')
            meetings, unknown = normalize_meetings(course.get('classInstanceInfos'))
            capacity, enrolled = number(course.get('maxLimit')), number(course.get('registeredStudentsCount'))
            result.append(CourseFact(reference=f'{reference}/course-{index + 1}', subject_reference=reference,
                code=text(course.get('code')), kind=text(course.get('type')), times=course_times(course.get('classInstanceInfos')),
                meetings=meetings, time_unknown=unknown, lecturer=text(course.get('tutorName')),
                capacity=capacity, enrolled=enrolled,
                free=max(0, capacity - enrolled) if capacity is not None and enrolled is not None else None,
                signed=course.get('isSigned') if type(course.get('isSigned')) is bool else None))
        self.courses[reference] = tuple(result)
        return self.courses[reference]

    def registered_context(self):
        fixed, unknown = [], []
        # Fetch courses only for subjects that report registration. Other selected
        # subjects are checked by evaluate_schedule when their courses are needed.
        for ref, subject in list(self.subjects.items()):
            if subject.registered is True:
                courses = self.get_courses(ref)
                signed = [c for c in courses if c.signed is True]
                fixed.extend(signed)
                if not signed:
                    unknown.append(f'{subject.code}: Felvéve, but signed courses unavailable.')
        for courses in self.courses.values():
            fixed.extend(c for c in courses if c.signed is True and c not in fixed)
        return tuple(fixed), tuple(unknown)
