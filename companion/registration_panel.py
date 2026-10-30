"""Human-only review and arm controls. No HTTP or payload construction here."""
from PySide6.QtCore import QDateTime, Qt
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QDateTimeEdit, QTextEdit, QDialog, QDialogButtonBox, QSpinBox)
from companion.ui_components import text_label, set_button_role


class RegistrationPanel(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.controller = None
        self._last_phase = None
        self._notice = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 16)
        layout.setSpacing(10)
        layout.addWidget(text_label('3 · Review & schedule', 'sectionTitle', False))
        self.note = note = QLabel('Local trigger time: final validation begins then. Keep this app open and signed in. Timing is not sub-second.')
        note.setWordWrap(True)
        layout.addWidget(note)
        self.datetime = QDateTimeEdit(QDateTime.currentDateTime().addSecs(180))
        self.datetime.setDisplayFormat('yyyy-MM-dd HH:mm:ss')
        self.datetime.setCalendarPopup(True)
        self.datetime.setAccessibleName('Local registration trigger datetime')
        layout.addWidget(self.datetime)
        self.wake_options = QWidget()
        wake_layout = QHBoxLayout(self.wake_options)
        wake_layout.setContentsMargins(0, 0, 0, 0)
        wake_layout.addWidget(QLabel('Wake lead (minutes)'))
        self.wake_lead = QSpinBox()
        self.wake_lead.setRange(1, 30)
        self.wake_lead.setValue(10)
        self.wake_lead.setAccessibleName('Wake preparation lead in minutes')
        self.wake_time = QLabel()
        self.wake_time.setWordWrap(True)
        wake_layout.addWidget(self.wake_lead)
        wake_layout.addWidget(self.wake_time, 1)
        layout.addWidget(self.wake_options)
        self.wake_options.hide()
        self.wake_lead.valueChanged.connect(self._wake_changed)
        buttons = QHBoxLayout()
        self.preflight = QPushButton('Preflight / review')
        self.arm = QPushButton('Confirm registration · arm schedule')
        self.cancel = QPushButton('Disarm')
        set_button_role(self.preflight, 'primary')
        set_button_role(self.arm, 'danger')
        for button in (self.preflight, self.arm, self.cancel):
            buttons.addWidget(button)
        layout.addLayout(buttons)
        self.status = QLabel('Sign in and build a registration queue to review.')
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.preflight.clicked.connect(self._preflight)
        self.arm.clicked.connect(self._arm)
        self.cancel.clicked.connect(self._cancel)
        self.datetime.dateTimeChanged.connect(self._time_changed)
        self.render()

    def bind(self, controller):
        self.controller = controller
        controller.changed.connect(self.render)
        if getattr(controller, 'persistent_presets', False):
            self.note.setText('Registration time below. Windows relaunches Copilot at the wake time; remain logged in to Windows and enter Neptun TOTP if requested.')
            self.datetime.setDateTime(QDateTime.currentDateTime().addSecs(15 * 60))
            self.wake_options.show()
            self.arm.setText('Arm preset')
            self.cancel.setText('Cancel preset')
        self._time_changed()

    def restore_preset(self):
        c = self.controller
        self.datetime.blockSignals(True)
        self.wake_lead.blockSignals(True)
        self.datetime.setDateTime(QDateTime.fromMSecsSinceEpoch(int(c.target * 1000)))
        self.wake_lead.setValue(c.wake_lead)
        self.datetime.blockSignals(False)
        self.wake_lead.blockSignals(False)
        self.render()

    def _wake_changed(self, minutes):
        if self.controller and getattr(self.controller, 'persistent_presets', False):
            try:
                self.controller.set_wake_lead(minutes)
            except ValueError as error:
                self.status.setText(str(error))

    def _time_changed(self, *unused):
        if self.controller:
            try:
                self.controller.set_target(self.datetime.dateTime().toMSecsSinceEpoch() / 1000)
            except ValueError as error:
                self.status.setText(str(error))

    def _preflight(self):
        if self.controller:
            try:
                self.controller.request_review()
            except ValueError as error:
                self.status.setText(str(error))

    def review_text(self):
        c = self.controller
        if not c:
            return ''
        target = (QDateTime.fromMSecsSinceEpoch(int(c.target * 1000)).toLocalTime().toString('yyyy-MM-dd HH:mm:ss ttt')
                  if c.target is not None else 'Not set')
        lines = ['Scheduled local trigger: ' + target, 'Final validation begins at the trigger; writes follow in queue order.',
                 'Scope: conflicts within this queue only; other registered subjects are not checked.', '']
        if getattr(c, 'persistent_presets', False) and c.wake is not None:
            wake = QDateTime.fromMSecsSinceEpoch(int(c.wake * 1000)).toLocalTime().toString('yyyy-MM-dd HH:mm:ss ttt')
            lines += [f'Windows wake / relaunch: {wake} ({c.wake_lead} minutes before registration).',
                      'Arming persists this exact plan. Closing the app does not cancel it. Remain logged in to Windows.',
                      'After relaunch: normal login/TOTP, automatic fresh preflight, then execution without another approval.',
                      'Fresh non-blocking warnings are allowed; blocking changes abort. Late grace: 30 seconds.', '']
        for n, intent in enumerate(c.plan, 1):
            lines.extend([f'{n}. {intent.title} · {intent.code}', f'{intent.term} · {intent.category} · {intent.curriculum}',
                          ', '.join(f'{x.kind} {x.code}' for x in intent.courses)])
            if c.review and n <= len(c.review.items):
                item = c.review.items[n - 1]
                lines += ['BLOCK: ' + issue for issue in item.issues]
                lines += ['Warning: ' + warning for warning in item.warnings]
            lines.append('')
        if c.review:
            lines += ['BLOCK: ' + issue for issue in c.review.issues]
            if c.review.valid:
                lines.append('Fresh preflight passed. Existing preset authorization applies; no further approval is needed.'
                             if getattr(c, 'persistent_presets', False) and c.active else
                             'Preflight passed. Warnings above will be acknowledged by arming.')
        for n, result in enumerate(c.results, 1):
            sent = 'request attempted' if result.request_sent else 'no request sent'
            lines.append(f'{n}. {result.intent.title}: {result.stage} · {sent}' +
                         (f' · HTTP {result.http_status}' if result.http_status is not None else ''))
            lines.extend(result.messages)
            lines += ['Warning: ' + warning for warning in result.warnings]
        if getattr(c, 'persistent_presets', False) and not c.results and c.details:
            lines += ['', c.details]
        return '\n'.join(lines)

    def _arm(self):
        c = self.controller
        if not c or c.phase != 'reviewed' or not c.review or not c.review.valid:
            return
        reviewed, plan, target, lead = c.review, c.plan, c.target, getattr(c, 'wake_lead', None)
        dialog = QDialog(self)
        dialog.setWindowTitle('Authorize scheduled Neptun registration')
        dialog.resize(650, 550)
        layout = QVBoxLayout(dialog)
        text = QTextEdit()
        text.setReadOnly(True)
        text.setPlainText(self.review_text() + '\n\nArming authorizes real registration writes at this time without another click. '
                          'Execution stops on the first error, with no automatic retry or rollback.')
        layout.addWidget(text)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        confirm = buttons.addButton('Arm preset' if getattr(c, 'persistent_presets', False) else 'Arm scheduled registration', QDialogButtonBox.ButtonRole.AcceptRole)
        confirm.clicked.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        dialog.deleteLater()
        if accepted:
            try:
                if c.review is not reviewed or c.plan != plan or c.target != target or getattr(c, 'wake_lead', None) != lead:
                    raise ValueError('The reviewed plan changed. Review and confirm again.')
                c.arm()
            except ValueError as error:
                self.status.setText(str(error))

    def _cancel(self):
        if self.controller:
            self.controller.disarm()

    def _show_notice(self, title, message):
        # Modeless so notifications never pause a worker or the Qt event loop.
        if self._notice is not None:
            self._notice.close()
        dialog = QDialog(self)
        self._notice = dialog
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.setWindowTitle(title)
        dialog.resize(650, 480)
        layout = QVBoxLayout(dialog)
        text = QTextEdit()
        text.setReadOnly(True)
        text.setAccessibleName('Registration review and per-subject results')
        text.setPlainText(message)
        layout.addWidget(text)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.finished.connect(self._notice_finished)
        dialog.show()

    def _notice_finished(self):
        if self.sender() is self._notice:
            self._notice = None

    def render(self):
        c = self.controller
        usable = c is not None and c.phase != 'closed'
        self.datetime.setEnabled(usable and not c.locked)
        self.preflight.setEnabled(usable and not c.busy and not c.locked and bool(c.plan))
        self.arm.setEnabled(usable and c.phase == 'reviewed' and not c.busy and c.review is not None and c.review.valid)
        self.cancel.setEnabled(usable and (c.can_cancel if getattr(c, 'persistent_presets', False) else c.phase == 'armed'))
        self.wake_lead.setEnabled(usable and not c.locked)
        if c:
            state = c.state
            message = ('Preflight passed. Review the confirmation dialog before arming.'
                       if state.phase == 'reviewed' else state.message)
            self.status.setText(message + (f' Starts in {state.remaining} seconds.' if state.phase in ('armed', 'ready') else ''))
            if getattr(c, 'persistent_presets', False) and c.wake is not None:
                self.wake_time.setText('Wake / relaunch: ' + QDateTime.fromMSecsSinceEpoch(int(c.wake * 1000)).toLocalTime().toString('yyyy-MM-dd HH:mm:ss ttt'))
            changed = state.phase != self._last_phase
            self._last_phase = state.phase
            titles = {'reviewed': 'Registration preflight review', 'blocked': 'Registration preflight blocked',
                      'completed': 'Registration succeeded', 'stopped': 'Registration stopped'}
            if getattr(c, 'persistent_presets', False):
                # One human review, in the explicit Arm dialog. Resumed validation is automatic.
                titles.pop('reviewed')
                titles.update(failed='Registration preset failed', missed='Registration preset missed', cancelled='Registration preset cancelled')
                if c.review and any(item.warnings for item in c.review.items):
                    titles['ready'] = 'Preset ready — refreshed warnings (no approval needed)'
            if changed and state.phase in titles:
                self._show_notice(titles[state.phase], message + '\n\n' + self.review_text())
            elif state.phase == 'closed' and self._notice is not None:
                self._notice.close()
