"""Resolve subject labels for display without changing planning facts or IDs."""
import re


def subject_names(message, subjects, courses=()):
    labels = {}
    for reference, subject in subjects.items():
        name = subject.title or subject.code
        labels[reference] = name
        if subject.code and subject.title:
            labels[subject.code] = name
            labels[subject.code.replace('_', r'\_')] = name
    for course in courses:
        subject = subjects.get(course.subject_reference)
        if subject:
            labels[course.reference] = f'{subject.title or subject.code} {course.kind} {course.code}'
    labels = {key: value for key, value in labels.items() if key}
    if not labels:
        return message
    # One pass prevents substitutions inside newly inserted names. Boundaries
    # keep a subject code from replacing a prefix of a different subject code.
    pattern = r'(?<![\w-])(?:' + '|'.join(re.escape(key) for key in sorted(labels, key=len, reverse=True)) + r')(?![\w-])'
    return re.sub(pattern, lambda match: labels[match[0]], message)
