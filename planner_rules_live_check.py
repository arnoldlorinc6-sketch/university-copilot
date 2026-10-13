"""One-shot live acceptance launcher; normal dual login, read-only planning.

The normal neptun_app.py launcher does not import this file. After login this
submits the user's original planning request and records the resulting layout.
"""
import json
from pathlib import Path
from PySide6.QtCore import QTimer
import planning_diagnostic_app as diagnostic
from companion.subject_api import SubjectApi
from companion.login_coordinator import LoginCoordinator

ROOT = Path(__file__).resolve().parent
PROMPT = 'Give me a layout of my mandatory courses for 2026/27/1, semester 1, group 15.'


def install_validation():
    original_rows = SubjectApi._rows
    diagnostic.OUTPUT = ROOT / 'debug' / 'planner_rules_live_reads.json'
    diagnostic.install_probe()
    original_init = LoginCoordinator.__init__

    def initialize(self, *args, **kwargs):
        original_init(self, *args, **kwargs)
        started = False

        def begin(success, message=''):
            nonlocal started
            if not success or started:
                return
            started = True
            planner = self.api.planner

            def record(answer):
                session = planner.session
                if planner.busy or session is None:
                    return
                output = {'prompt': PROMPT, 'answer': answer,
                          'subject_types': [{'name': s.title, 'type': s.requirement_type, 'mandatory': s.mandatory}
                                            for s in session.reader.subjects.values()],
                          'evaluation': session.evaluation.model_dump(mode='json') if session.evaluation else None}
                (ROOT / 'debug' / 'planner_rules_live_result.json').write_text(
                    json.dumps(output, ensure_ascii=False, indent=2), encoding='utf-8')
                SubjectApi._rows = original_rows  # End diagnostic recording after this request.
                planner.replied.disconnect(record)

            planner.replied.connect(record)
            QTimer.singleShot(500, lambda: planner.request('chat', PROMPT))

        self.login_finished.connect(begin)

    LoginCoordinator.__init__ = initialize


if __name__ == '__main__':
    install_validation()
    from neptun_app import main
    raise SystemExit(main())
