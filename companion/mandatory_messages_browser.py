"""Worker-to-page bridge: use Neptun's existing browser token/cookies in place."""
import json
import time
from threading import Event
from uuid import uuid4

from PySide6.QtCore import QObject, QTimer, Signal

from companion.browser_keepalive import GUARD
from companion.mandatory_messages import MandatoryMessagesError


def request_script(job_id, method, path, payload):
    """Only normalized metadata crosses the page boundary; bearer stays in JS."""
    args = json.dumps([job_id, method, path, payload], ensure_ascii=True)
    return '(([id, method, path, payload]) => {' + r"""
        if (!(GUARD)) return false;
        const token = sessionStorage.getItem('access_token');
        if (!token) return false;
        const job = {id, abort: new AbortController(), result: null};
        window.__copilotMandatoryJob = job;
        (async () => {
            const timer = setTimeout(() => job.abort.abort(), 15000);
            try {
                const options = {method, credentials: 'include', redirect: 'error',
                    headers: {Authorization: 'Bearer ' + token, Accept: 'application/json'},
                    signal: job.abort.signal};
                if (method === 'POST') {
                    options.headers['Content-Type'] = 'application/json';
                    options.body = JSON.stringify(payload);
                }
                const response = await fetch(path, options);
                const result = {status: response.status, data: null};
                if (method === 'GET' && response.status === 200) {
                    const body = await response.json();
                    if (!body || !Array.isArray(body.data)) throw new Error();
                    result.data = body.data.map(row => {
                        if (!row || typeof row.messageId !== 'string' || !row.messageId.trim() ||
                            typeof row.postId !== 'string' || !row.postId.trim()) throw new Error();
                        const text = key => typeof row[key] === 'string' ? row[key] : '';
                        return {messageId: row.messageId, postId: row.postId,
                            subject: text('subject'), senderName: text('senderName'), sendDate: text('sendDate')};
                    });
                }
                job.result = result;
            } catch (_) { job.result = {status: 0, data: null}; }
            finally { clearTimeout(timer); }
        })();
        return true;
    })(""".replace('GUARD', GUARD) + args + ')'


def result_script(job_id):
    return ('(() => { if (!(' + GUARD + ')) return null; '
            'const job = window.__copilotMandatoryJob; '
            'return job && job.id === ' + json.dumps(job_id) +
            ' ? JSON.stringify(job.result) : null; })()')


def cancel_script(job_id):
    return ('(() => { if (!(' + GUARD + ')) return; '
            'const job = window.__copilotMandatoryJob; if (job && job.id === ' +
            json.dumps(job_id) + ') { job.abort.abort(); delete window.__copilotMandatoryJob; } })()')


class _Request:
    def __init__(self, method, path, payload):
        self.id = uuid4().hex
        self.method, self.path, self.payload = method, path, payload
        self.done = Event()
        self.result = None


class _Response:
    def __init__(self, value):
        self.status_code = value['status']
        self._data = value.get('data')

    def json(self):
        return {'data': self._data}


class BrowserMandatoryAccess(QObject):
    """requests-like access called only by a worker; all WebEngine calls stay on Qt."""
    requested = Signal(object)

    def __init__(self, page_provider, parent=None):
        super().__init__(parent)
        self.page_provider = page_provider
        self.session = self
        self.active = None
        self.closed = False
        self.requested.connect(self._start)
        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self._poll)
        self.polling = False

    def call(self, operation):
        if self.closed:
            raise MandatoryMessagesError()
        return operation(self)

    def get(self, url, **kwargs):
        return self._request('GET', url, None)

    def post(self, url, **kwargs):
        return self._request('POST', url, kwargs.get('json'))

    def _request(self, method, url, payload):
        from neptun_session import BASE_URL
        if not url.startswith(BASE_URL + '/Messages/'):
            raise MandatoryMessagesError()
        request = _Request(method, '/hallgato/api' + url[len(BASE_URL):], payload)
        self.requested.emit(request)
        if not request.done.wait(18):
            # A Qt callback delayed past the worker timeout must not send a POST later.
            request.done.set()
            raise MandatoryMessagesError()
        if request.result is None:
            raise MandatoryMessagesError()
        return _Response(request.result)

    def _start(self, request):
        if self.closed or self.active or request.done.is_set():
            request.done.set()
            return
        self.active = request
        self.page = self.page_provider()
        self.deadline = time.monotonic() + 16
        self.polling = False
        self.timer.start()
        def started(ok):
            if self.active is request and ok is not True:
                self._finish(None)
        try:
            self.page.runJavaScript(request_script(request.id, request.method, request.path, request.payload), started)
        except Exception:
            self._finish(None)

    def _poll(self):
        request = self.active
        if not request:
            return
        if request.done.is_set() or time.monotonic() >= self.deadline or self.page is not self.page_provider():
            self.cancel()
            return
        if self.polling:
            return
        self.polling = True
        def received(raw):
            if self.active is not request:
                return
            self.polling = False
            try:
                value = json.loads(raw)
                if value is None:
                    return
                if not isinstance(value, dict) or type(value.get('status')) is not int:
                    raise ValueError()
                self._finish(value)
            except (ValueError, TypeError):
                self._finish(None)
        try:
            self.page.runJavaScript(result_script(request.id), received)
        except Exception:
            self._finish(None)

    def _finish(self, result):
        request, self.active = self.active, None
        self.timer.stop()
        if request:
            request.result = result
            request.done.set()

    def cancel(self):
        if self.active:
            try:
                self.page.runJavaScript(cancel_script(self.active.id))
            except Exception:
                pass
        self._finish(None)

    def close(self):
        self.closed = True
        self.cancel()
