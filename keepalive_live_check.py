"""Opt-in live acceptance launcher; normal login and Start remain user actions.

Stops the first user-started run at 27 minutes and observes another 310 seconds.
Only scalar status evidence is written. No credentials or page content are read.
"""
import json
import time
from datetime import datetime, timezone
from pathlib import Path

from PySide6.QtCore import QTimer
import neptun_app


ROOT = Path(__file__).resolve().parent
REPORT = ROOT / 'debug' / 'keepalive_acceptance.json'


class AcceptanceMonitor:
    def __init__(self, window, controller):
        self.window, self.controller = window, controller
        self.started = self.stopped = None
        self.last_key = None
        self.events = []
        self.configured_view = None
        self.timer = QTimer(window)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.tick)
        self.timer.start()
        self.record('awaiting_normal_login_and_user_start')

    def record(self, event):
        controller = self.controller
        self.events.append(dict(event=event, utc=datetime.now(timezone.utc).isoformat(),
            elapsed_seconds=round(time.monotonic() - self.started, 2) if self.started else 0,
            running=controller.running, attempts=controller.attempts, cycles=controller.cycles,
            api_successes=controller.api_successes, browser_successes=controller.browser_successes,
            failed_cycles=controller.failed_cycles, browser_available=controller.browser.available,
            sleep_request_active=controller.sleep_inhibitor.active,
            sleep_status=controller.sleep_inhibitor.status,
            message=controller.message))
        REPORT.parent.mkdir(exist_ok=True)
        temporary = REPORT.with_suffix('.json.tmp')
        temporary.write_text(json.dumps(self.events, indent=2) + '\n', encoding='utf-8')
        temporary.replace(REPORT)

    def tick(self):
        c = self.controller
        if self.started is None:
            view = self.window.tabs.widget(0)
            if view is not self.configured_view:
                view.keep_duration.setValue(30)
                self.configured_view = view
            if not c.running:
                return
            self.started = c._started_at
            self.record('user_started')
        key = (c.running, c.attempts, c.cycles, c.api_successes, c.browser_successes,
               c.failed_cycles, c.browser.available, c.sleep_inhibitor.active)
        if key != self.last_key:
            self.last_key = key
            self.record('status_changed')
        if c.running and time.monotonic() - self.started >= 27 * 60:
            c.stop('27-minute acceptance run stopped; observing for further keepalive work.')
        if not c.running and self.stopped is None:
            self.stopped = time.monotonic()
            self.stop_counts = (c.attempts, c.cycles)
            self.record('stopped')
        if self.stopped is not None and time.monotonic() - self.stopped >= 310:
            quiet = (c.attempts, c.cycles) == self.stop_counts and c._worker is None and not c.browser.busy
            self.record('no_further_keepalive_work' if quiet else 'unexpected_work_after_stop')
            self.timer.stop()


if __name__ == '__main__':
    stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    for path in (ROOT / 'debug' / 'keepalive_diagnostic.json', REPORT):
        if path.exists():
            path.with_name(path.stem + '_before_calendar_' + stamp + path.suffix).write_bytes(path.read_bytes())
    original_attach = neptun_app.MainWindow.attach_keepalive

    def attach(window, controller):
        original_attach(window, controller)
        window.keepalive_acceptance_monitor = AcceptanceMonitor(window, controller)

    neptun_app.MainWindow.attach_keepalive = attach
    raise SystemExit(neptun_app.main())
