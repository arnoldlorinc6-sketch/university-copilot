"""Optional diagnostic launcher. Run instead of neptun_app.py for one diagnostic.

Records only catalogue endpoint/status and allowlisted subject/course facts.
Never records authentication calls, headers, cookies, query IDs or raw responses.
The normal app and its planning rules are unchanged.
"""
import json
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock

from companion.subject_api import SubjectApi, CatalogueError
from planner.engine import normalize_meetings

OUTPUT = Path(__file__).resolve().parent / 'debug' / 'planning_api_diagnostic.json'


def install_probe():
    original = SubjectApi._rows
    events, names, lock = [], {}, Lock()

    def capture(self, session, endpoint, params=None):
        event = {'utc': datetime.now(timezone.utc).isoformat(), 'endpoint': endpoint}

        class ObservedSession:
            def get(self, *args, **kwargs):
                response = session.get(*args, **kwargs)
                event['http_status'] = response.status_code
                return response

        try:
            rows = original(self, ObservedSession(), endpoint, params)
            event['row_count'] = len(rows)
            if endpoint == 'SchedulableSubjects':
                with lock:
                    for row in rows:
                        names[row.get('id')] = row.get('title', '')
                event['subjects'] = [{key: row.get(key) for key in
                    ('title', 'code', 'type', 'isRegistered', 'suggestedTermNumber')} for row in rows]
            elif endpoint == 'GetSubjectsCourses':
                with lock:
                    event['subject_name'] = names.get((params or {}).get('subjectId'), 'Unknown subject')
                event['courses'] = []
                for row in rows:
                    infos = row.get('classInstanceInfos')
                    meetings, unknown = normalize_meetings(infos)
                    event['courses'].append({
                        'code': row.get('code'), 'type': row.get('type'), 'isSigned': row.get('isSigned'),
                        'classInstanceInfos_kind': type(infos).__name__,
                        'classInstanceInfos': [{key: info.get(key) for key in
                            ('dayOfWeek', 'dayOfWeekText', 'startTime', 'endTime')}
                            if isinstance(info, dict) else {'invalid_entry_type': type(info).__name__}
                            for info in infos] if isinstance(infos, list) else None,
                        'normalized_meetings': [meeting.model_dump() for meeting in meetings],
                        'time_unknown': unknown})
            return rows
        except CatalogueError as error:
            event['error'] = str(error)  # SubjectApi's fixed, user-safe messages only.
            raise
        finally:
            with lock:
                events.append(event)
                OUTPUT.parent.mkdir(parents=True, exist_ok=True)
                try:
                    OUTPUT.write_text(json.dumps({'events': events}, ensure_ascii=False, indent=2), encoding='utf-8')
                except OSError:
                    pass  # A diagnostic-file failure must not affect the app.

    SubjectApi._rows = capture


if __name__ == '__main__':
    install_probe()
    from neptun_app import main
    raise SystemExit(main())
