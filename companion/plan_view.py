"""Planning conversation, weekly alternatives and explicit local approval."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QLineEdit, QPushButton, QComboBox, QSplitter)
from companion.week_calendar import WeekCalendar
from companion.planning_chat import PlanningChat
from companion.ui_components import heading, card, set_button_role
from companion.ai_availability import AIAvailability
from companion.ai import FeatureCapability


class PlanView(QWidget):
    def __init__(self, ai_availability=None):
        super().__init__()
        self.ai_availability = ai_availability or AIAvailability.detect()
        self.controller = None
        self._evaluation = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 18)
        layout.setSpacing(12)
        layout.addWidget(heading('Plan', 'Compare schedule options and save an approved plan to Register.'))
        self.ai_required, required_layout = card(
            'AI connection required',
            'Planning uses AI. Connect an AI service to use this feature.',
            role='subtleCard')
        self.ai_setup = QPushButton('Set up AI')
        set_button_role(self.ai_setup, 'primary')
        required_layout.addWidget(self.ai_setup, 0, Qt.AlignmentFlag.AlignLeft)
        self.ai_setup.clicked.connect(self._setup_ai)
        layout.addWidget(self.ai_required)
        self.plan_content = QWidget()
        content_layout = QVBoxLayout(self.plan_content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(12)
        context_card, context_layout = card('Planning context', 'Confirm the exact term, recommended semester and group before generating options.')
        self.context_label = QLabel('Term · Semester · Group — not confirmed')
        self.context_label.setTextFormat(Qt.TextFormat.PlainText)
        context_layout.addWidget(self.context_label)
        fields = QHBoxLayout()
        self.term = QComboBox()
        self.term.setAccessibleName('Planning academic term')
        self.semester, self.group = QLineEdit(), QLineEdit()
        self.semester.setPlaceholderText('Recommended semester 1–12')
        self.group.setPlaceholderText('Group 1–24')
        self.load_terms = QPushButton('Load terms')
        self.confirm = QPushButton('Confirm context')
        set_button_role(self.confirm, 'primary')
        for widget in (self.term, self.semester, self.group, self.load_terms, self.confirm):
            fields.addWidget(widget)
        context_layout.addLayout(fields)
        content_layout.addWidget(context_card)
        split = QSplitter()
        assistant, assistant_layout = card('Planning assistant', 'Tell the planner what matters this week.')
        self.chat, self.calendar = PlanningChat(), WeekCalendar()
        self.chat.setProperty('uiRole', 'card')
        self.calendar.setProperty('uiRole', 'card')
        self.chat.setAccessibleName('Planning conversation')
        self.chat.setPlainText('Planning Assistant\nSpecify an academic term, recommended semester and group. '
            'For example: 2026/27/1, semester 1, group 15. Planning reads live Neptun facts; saving only changes the local Register queue.')
        assistant_layout.addWidget(self.chat, 1)
        split.addWidget(assistant)
        split.addWidget(self.calendar)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 2)
        split.setSizes([360, 760])
        content_layout.addWidget(split, 1)
        row = QHBoxLayout()
        self.instruction = QLineEdit()
        self.instruction.setAccessibleName('Planning instruction')
        self.instruction.setMaxLength(4000)
        self.instruction.setPlaceholderText('Describe your ideal weekly schedule…')
        self.send = QPushButton('Send')
        set_button_role(self.send, 'primary')
        self.cancel = QPushButton('Cancel')
        for widget in (self.instruction, self.send, self.cancel):
            row.addWidget(widget)
        assistant_layout.addLayout(row)
        actions = QHBoxLayout()
        self.approve = QPushButton('Approve selected option')
        self.save = QPushButton('Save plan to Register')
        set_button_role(self.save, 'primary')
        self.settings = QPushButton('AI settings…')
        for widget in (self.approve, self.save, self.settings):
            actions.addWidget(widget)
        content_layout.addLayout(actions)
        layout.addWidget(self.plan_content, 1)
        self.send.clicked.connect(self.send_message)
        self.instruction.returnPressed.connect(self.send_message)
        self.cancel.clicked.connect(lambda: self.controller.cancel() if self.controller else None)
        self.load_terms.clicked.connect(lambda: self.controller.request('terms') if self.controller else None)
        self.confirm.clicked.connect(self.confirm_context)
        self.approve.clicked.connect(self.approve_selected)
        self.save.clicked.connect(self.save_selected)
        self.calendar.selection_changed.connect(self.option_changed)
        self.settings.clicked.connect(self.choose_settings)
        self.term.activated.connect(self.option_changed)
        self.semester.textEdited.connect(self.option_changed)
        self.group.textEdited.connect(self.option_changed)
        self.refresh()

    def bind(self, controller, queue_sink):
        self.controller = controller
        controller.ai_availability = self.ai_availability
        controller.queue_sink = queue_sink
        controller.replied.connect(lambda text: self.append('Companion', text))
        controller.changed.connect(self.refresh)
        controller.reset_view.connect(self.reset)
        self.refresh()

    def _setup_ai(self):
        window = self.window()
        if hasattr(window, '_show_backend_connection'):
            window._show_backend_connection()
        else:
            from companion.ai_dialog import AISettingsDialog
            dialog = AISettingsDialog(self)
            dialog.exec()
            self.ai_availability.refresh()
            self.refresh_controls()

    def append(self, who, message):
        self.chat.append_message(who, message)

    def send_message(self):
        message = self.instruction.text().strip()
        if not message or self.controller and self.controller.busy:
            return
        self.append('You', message)
        self.instruction.clear()
        if self.controller:
            self.controller.request('chat', message)
        else:
            self.append('Companion', 'Sign in through Copilot before planning.')

    def confirm_context(self):
        if not self.controller:
            return
        try:
            semester, group = int(self.semester.text()), int(self.group.text())
        except ValueError:
            self.append('Companion', 'Enter integer values for recommended semester and group.')
            return
        self.controller.request('context', self.term.currentText(), semester, group)

    def option_changed(self):
        if self.controller and self.controller.session and not self.controller.busy:
            self.controller.session.revoke()
        self.refresh_controls()

    def approve_selected(self):
        try:
            self.controller.approve(self.calendar.current_reference)
            self.append('You', 'I approve the selected option, within the displayed timetable coverage.')
        except ValueError as error:
            self.append('Companion', str(error))

    def save_selected(self):
        try:
            self.controller.save()
        except ValueError as error:
            self.append('Companion', str(error))

    def choose_settings(self):
        self._setup_ai()

    def reset(self):
        self._evaluation = None
        self.calendar.set_evaluation(None, {})
        self.term.clear()
        self.semester.clear()
        self.group.clear()
        self.context_label.setText('Term · Semester · Group — not confirmed')
        self.append('Companion', 'Neptun session changed; live planning facts and approvals were cleared.')
        self.refresh_controls()

    def refresh(self):
        self.refresh_controls()
        if not self.controller or self.controller.busy or not self.controller.session:
            return
        session = self.controller.session
        labels = [t['label'] for t in session.reader.terms]
        if labels != [self.term.itemText(i) for i in range(self.term.count())]:
            previous = self.term.currentText()
            self.term.clear()
            self.term.addItems(labels)
            self.term.setCurrentIndex(self.term.findText(previous))
        if session.context:
            context = session.context
            self.context_label.setText(f'{context.term} · Semester {context.semester} · Group {context.group}')
            self.term.setCurrentIndex(self.term.findText(context.term))
            self.semester.setText(str(context.semester))
            self.group.setText(str(context.group))
        else:
            self.context_label.setText('Term · Semester · Group — not confirmed')
        if session.evaluation is not self._evaluation:
            self._evaluation = session.evaluation
            self.calendar.set_evaluation(session.evaluation, session.reader.subjects)
        self.refresh_controls()

    def refresh_controls(self):
        available = self.ai_availability.feature_available(FeatureCapability.PLAN_ASSISTANT)
        self.ai_required.setVisible(not available)
        if self.ai_availability.settings.mode == 'api_only':
            self.ai_required.findChildren(QLabel)[1].setText('Copilot API planning is not supported yet. Connect ChatGPT and choose '
                                     'ChatGPT + Copilot API in AI settings to use Plan. Lecture AI works with Copilot API.')
        else:
            self.ai_required.findChildren(QLabel)[1].setText('Planning uses AI. Connect ChatGPT in AI settings to use this feature.')
        self.plan_content.setVisible(available)
        if not available:
            for widget in (self.send, self.load_terms, self.confirm, self.term, self.semester,
                           self.group, self.settings, self.approve, self.save, self.cancel):
                widget.setEnabled(False)
            return
        busy = bool(self.controller and self.controller.busy)
        for widget in (self.send, self.load_terms, self.confirm, self.term, self.semester,
                       self.group, self.settings):
            widget.setEnabled(not busy)
        self.calendar.refresh_buttons(busy)
        self.cancel.setEnabled(busy)
        session = self.controller.session if self.controller and not busy else None
        candidate = next((c for c in session.evaluation.candidates if c.reference == self.calendar.current_reference), None) if session and session.evaluation else None
        matches = bool(session and session.context and self.term.currentText() == session.context.term
                       and self.semester.text() == str(session.context.semester) and self.group.text() == str(session.context.group))
        self.approve.setEnabled(bool(matches and candidate and candidate.verified and candidate.complete and candidate.courses))
        self.save.setEnabled(bool(matches and candidate and session.approved is candidate))
