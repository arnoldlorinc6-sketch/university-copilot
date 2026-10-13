"""RegisteredCourses inventory and its own authenticated term discovery."""
from dataclasses import replace
from companion.registered_courses_api import RegisteredCoursesReader
from .models import subject, AcademicInventory


def list_terms(access, cancelled):
    return RegisteredCoursesReader(access).read_terms(cancelled)


def inventory(result, term_label):
    groups, subjects = {}, []
    diagnostics = set(result.diagnostics)
    for course in result.courses:
        groups.setdefault(course.subject_id, []).append(course)
    for identifier, courses in groups.items():
        names = {c.subject_name for c in courses}
        codes = {c.subject_code for c in courses}
        local = {d for c in courses for d in c.diagnostics}
        if len(names) != 1 or len(codes) != 1:
            local.add('conflicting_subject_metadata')
        diagnostics.update(local)
        name = next(iter(names)) if len(names) == 1 else 'Registered subject — conflicting names'
        code = next(iter(codes)) if len(codes) == 1 else ''
        subjects.append(replace(subject(identifier, name, term_label), neptun_subject_code=code,
                                registered_courses=tuple(courses), diagnostics=tuple(sorted(local))))
    return AcademicInventory(tuple(sorted(subjects, key=lambda s: (s.display_name.casefold(), s.neptun_subject_id))),
                             tuple(sorted(diagnostics)), 'partial' if diagnostics else result.status)


def list_subjects(access, term_label, term_id, cancelled):
    return inventory(RegisteredCoursesReader(access).read_registered_courses(term_id, cancelled), term_label)
