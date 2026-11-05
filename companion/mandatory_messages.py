"""Official Neptun acknowledgements; no authentication or automatic processing."""
from dataclasses import dataclass
from threading import Lock
from urllib.parse import quote

from neptun_session import BASE_URL


class MandatoryMessagesError(RuntimeError):
    def __init__(self, status=None):
        self.status = status
        super().__init__('Neptun session expired. Sign in again.' if status in (401, 403)
                         else 'Mandatory messages could not be updated. Try again.')


@dataclass(frozen=True)
class MandatoryMessage:
    message_id: str
    post_id: str
    subject: str = ''
    sender_name: str = ''
    send_date: str = ''

    @property
    def key(self):
        return self.message_id, self.post_id


@dataclass(frozen=True)
class SkipResult:
    succeeded: int
    failed: int
    remaining: tuple

    @property
    def complete(self):
        return not self.remaining


class MandatoryMessagesClient:
    def __init__(self, access):
        self.access = access
        self._lock = Lock()
        self._processed = set()

    def _request(self, method, path, **kwargs):
        try:
            return self.access.call(lambda session: getattr(session, method)(
                BASE_URL + path, timeout=15, allow_redirects=False, **kwargs))
        except Exception:
            raise MandatoryMessagesError() from None

    def get_mandatory_messages(self):
        response = self._request('get', '/Messages/Mandatories')
        if response.status_code != 200:
            raise MandatoryMessagesError(response.status_code)
        try:
            rows = response.json()['data']
            if not isinstance(rows, list):
                raise ValueError()
            result = {}
            for row in rows:
                ids = (row['messageId'], row['postId'])
                if not all(isinstance(x, str) and x.strip() for x in ids):
                    raise ValueError()
                text = lambda key: row.get(key) if isinstance(row.get(key), str) else ''
                result[ids] = MandatoryMessage(*ids, text('subject'), text('senderName'), text('sendDate'))
            return tuple(result.values())
        except (ValueError, KeyError, TypeError):
            raise MandatoryMessagesError() from None

    def mark_message_processed(self, message_id, post_ids):
        if not isinstance(message_id, str) or not message_id.strip() or not post_ids or not all(
                isinstance(x, str) and x.strip() for x in post_ids):
            raise ValueError('Message and post IDs are required.')
        response = self._request('post', '/Messages/' + quote(message_id, safe='') + '/Posts/Processed',
                                 json={'postIds': list(post_ids)})
        if response.status_code != 204:
            raise MandatoryMessagesError(response.status_code)

    def skip_all_mandatory_messages(self, approved, *, confirmed=False, cancelled=lambda: False):
        """Only an explicitly confirmed snapshot may be processed; no automatic retries."""
        if not confirmed:
            raise ValueError('Explicit confirmation is required.')
        if not self._lock.acquire(blocking=False):
            raise MandatoryMessagesError()
        try:
            allowed = {item.key for item in approved}
            current = self.get_mandatory_messages()
            succeeded = 0
            for item in current:
                if cancelled():
                    raise MandatoryMessagesError()
                if item.key not in allowed or item.key in self._processed:
                    continue
                try:
                    self.mark_message_processed(item.message_id, [item.post_id])
                    self._processed.add(item.key)
                    succeeded += 1
                except MandatoryMessagesError as error:
                    if error.status in (401, 403):
                        raise
                    # Includes stale 404s: the final read decides whether it remains.
            remaining = self.get_mandatory_messages() if current else ()
            return SkipResult(succeeded, sum(item.key in allowed for item in remaining), remaining)
        finally:
            self._lock.release()
