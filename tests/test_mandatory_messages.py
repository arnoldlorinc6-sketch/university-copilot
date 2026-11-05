from unittest.mock import Mock

import pytest

from companion.mandatory_messages import MandatoryMessagesClient, MandatoryMessagesError
from companion.session_access import SessionAccess


def row(n):
    return {'messageId': f'm{n}', 'postId': f'p{n}', 'subject': 'Notice'}


def response(status=200, rows=()):
    return Mock(status_code=status, json=Mock(return_value={'data': list(rows)}))


def setup(rows, final=(), statuses=None):
    session = Mock()
    session.get.side_effect = [response(rows=rows), response(rows=rows), response(rows=final)]
    session.post.side_effect = [response(s) for s in (statuses or [204] * len(rows))]
    client = MandatoryMessagesClient(SessionAccess(session))
    return client, session, client.get_mandatory_messages()


@pytest.mark.parametrize('count', [0, 1, 2])
def test_official_operations_and_final_read(count):
    client, session, approved = setup([row(n) for n in range(count)])
    result = client.skip_all_mandatory_messages(approved, confirmed=True)
    assert result.complete
    assert result.succeeded == count
    assert session.post.call_count == count
    for n, call in enumerate(session.post.call_args_list):
        assert call.args[0].endswith(f'/Messages/m{n}/Posts/Processed')
        assert call.kwargs == dict(json={'postIds': [f'p{n}']}, timeout=15, allow_redirects=False)
    assert session.get.call_count == (3 if count else 2)


def test_partial_and_retry_does_not_repeat_success():
    client, session, approved = setup([row(1), row(2)], [row(2)], [204, 500])
    result = client.skip_all_mandatory_messages(approved, confirmed=True)
    assert (result.succeeded, result.failed, result.complete) == (1, 1, False)
    session.get.side_effect = [response(rows=[row(1), row(2)]), response()]
    session.post.side_effect = [response(204)]
    assert client.skip_all_mandatory_messages(approved, confirmed=True).complete
    assert session.post.call_count == 3
    assert session.post.call_args.args[0].endswith('/Messages/m2/Posts/Processed')


@pytest.mark.parametrize('status', [401, 403])
def test_auth_stops_further_posts(status):
    client, session, approved = setup([row(1), row(2)], statuses=[status])
    with pytest.raises(MandatoryMessagesError, match='Sign in again'):
        client.skip_all_mandatory_messages(approved, confirmed=True)
    assert session.post.call_count == 1


def test_confirmation_required():
    client, session, approved = setup([row(1)])
    with pytest.raises(ValueError, match='confirmation'):
        client.skip_all_mandatory_messages(approved)
    session.post.assert_not_called()


def test_new_message_not_covered_by_confirmation():
    client, session, approved = setup([row(1)], [row(2)])
    session.get.side_effect = [response(rows=[row(1), row(2)]), response(rows=[row(2)])]
    result = client.skip_all_mandatory_messages(approved, confirmed=True)
    assert not result.complete
    assert session.post.call_count == 1


def test_stale_404_and_duplicate_invocation():
    client, session, approved = setup([row(1)], statuses=[404])
    assert client.skip_all_mandatory_messages(approved, confirmed=True).complete
    session.get.side_effect = [response()]
    assert client.skip_all_mandatory_messages(approved, confirmed=True).complete
    assert session.post.call_count == 1


@pytest.mark.parametrize('body', [None, {}, {'data': {}}, {'data': [{}]}, {'data': ['bad']}])
def test_malformed(body):
    session = Mock()
    session.get.return_value = Mock(status_code=200, json=Mock(return_value=body))
    with pytest.raises(MandatoryMessagesError):
        MandatoryMessagesClient(SessionAccess(session)).get_mandatory_messages()


def test_network_failure_and_concurrent_invocation_safe():
    client, session, approved = setup([row(1)])
    session.get.side_effect = OSError('sensitive detail')
    with pytest.raises(MandatoryMessagesError) as error:
        client.get_mandatory_messages()
    assert 'sensitive' not in str(error.value)
    client._lock.acquire()
    try:
        with pytest.raises(MandatoryMessagesError):
            client.skip_all_mandatory_messages(approved, confirmed=True)
    finally:
        client._lock.release()
    session.post.assert_not_called()


def test_ui_confirmation_cancel_navigation_and_visibility(monkeypatch):
    import os
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    from PySide6.QtCore import QObject, Signal
    from PySide6.QtWidgets import QApplication, QWidget, QVBoxLayout, QMessageBox
    from companion.mandatory_messages_ui import MandatoryMessagesUI, MandatoryState
    app = QApplication.instance() or QApplication([])

    class Browser(QObject):
        loadStarted = Signal()
        urlChanged = Signal()
        loadFinished = Signal(bool)

    class Api(QObject):
        session_invalidated = Signal()
        login_finished = Signal(bool, str)
        authenticated = True
        session_access = Mock()

    view = QWidget()
    QVBoxLayout(view)
    view.browser = Browser()
    ui = MandatoryMessagesUI(view, Api())
    ui.timer.stop()
    client, _, approved = setup([row(1)])
    ui.client = client
    ui.items, ui.state = approved, MandatoryState.BLOCKED
    ui.start = Mock()
    monkeypatch.setattr(QMessageBox, 'exec', lambda self: 0)
    ui.confirm()
    ui.start.assert_not_called()
    ui.button.show()
    ui.invalidate()
    assert ui.button.isHidden() and not ui.items and not ui.blocked
    ui.confirm()
    ui.start.assert_not_called()
    ui.close()
    view.deleteLater()
    app.processEvents()
