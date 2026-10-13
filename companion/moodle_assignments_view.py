"""Small explicit read-only inspection dialog; no automatic network activity."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QPlainTextEdit, QWidget, QComboBox


class MoodleAssignmentsDialog(QDialog):
    def __init__(self, controller, parent=None):
        super().__init__(parent)
        self.controller = controller
        self.setWindowTitle('Moodle assignments · read-only inspection')
        self.resize(850, 570)
        layout = QVBoxLayout(self)
        note = QLabel('Enter 1–5 Moodle course names, separated by semicolons. Full names or unique parts work; '
                      'capitalization and accents do not matter. You can choose a course if several match. '
                      'All times use Budapest time (CET/CEST).')
        note.setWordWrap(True)
        layout.addWidget(note)
        row = QHBoxLayout()
        self.selection = QLineEdit()
        self.selection.setPlaceholderText('e.g. Orvosi biofizika; Orvosi kémia')
        self.read_button = QPushButton('Read assignments')
        self.cancel_button = QPushButton('Cancel read')
        row.addWidget(self.selection, 1)
        row.addWidget(self.read_button)
        row.addWidget(self.cancel_button)
        layout.addLayout(row)
        self.matches = QWidget()
        self.matches_layout = QVBoxLayout(self.matches)
        self.matches_layout.setContentsMargins(0, 0, 0, 0)
        self.match_boxes = []
        self.use_matches = QPushButton('Read selected courses')
        self.use_matches.clicked.connect(self.read_matches)
        layout.addWidget(self.matches)
        layout.addWidget(self.use_matches)
        self.clear_matches()
        self.status = QLabel('Ready')
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.status)
        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        layout.addWidget(self.output, 1)
        self.read_button.clicked.connect(self.read)
        self.selection.textChanged.connect(self.clear_matches)
        self.cancel_button.clicked.connect(controller.cancel_assignment_read)
        controller.changed.connect(self.changed)
        controller.assignments_status.connect(self.status_changed)
        controller.assignments_ready.connect(self.show_result)
        self.changed(controller.state)

    def read(self):
        self.output.clear()
        self.clear_matches()
        self.controller.read_assignments_by_name(tuple(x.strip() for x in self.selection.text().split(';')))

    def clear_matches(self):
        self.match_boxes.clear()
        while self.matches_layout.count():
            widget = self.matches_layout.takeAt(0).widget()
            widget.hide()
            widget.deleteLater()
        self.matches.hide()
        self.use_matches.hide()

    def update_matches(self):
        self.use_matches.setEnabled(self.controller.authenticated and not self.controller.busy and
                                    bool(self.match_boxes) and all(b.currentData() is not None for b in self.match_boxes))

    def read_matches(self):
        ids = tuple(b.currentData() for b in self.match_boxes)
        if ids and all(value is not None for value in ids):
            self.clear_matches()
            self.output.clear()
            self.controller.read_assignments(tuple(dict.fromkeys(ids)))

    def changed(self, state):
        self.read_button.setEnabled(state.connected and not state.busy)
        self.cancel_button.setEnabled(state.busy)
        self.selection.setEnabled(not state.busy)
        self.matches.setEnabled(not state.busy)
        self.update_matches()
        if not state.connected:
            self.clear_matches()
            self.output.clear()
            self.status.setText('Moodle backend sign-in required.')

    def status_changed(self, code):
        self.status.setText({'reading': 'Reading assignments…', 'complete': 'Read complete (calendar coverage is bounded).',
                             'partial': 'Partial read — see diagnostics.', 'cancelled': 'Read cancelled.',
                             'authentication_required': 'Moodle backend sign-in required.', 'busy': 'Moodle is busy.',
                             'invalid_selection': 'Select 1–5 courses.',
                             'invalid_course_names': 'Enter 1–5 course names, separated by semicolons.',
                             'selection_required': 'Choose among matching courses below. If none match, edit the course name.'}.get(code, 'Read unavailable.'))

    def show_result(self, result):
        self.clear_matches()
        if result.status == 'selection_required':
            self.output.clear()
            for match in result.course_matches:
                label = QLabel(match.query)
                label.setTextFormat(Qt.TextFormat.PlainText)
                self.matches_layout.addWidget(label)
                box = QComboBox()
                if len(match.choices) != 1:
                    box.addItem('Choose a course…' if match.choices else 'No matching course — edit the name above', None)
                for choice in match.choices:
                    # IDs only disambiguate identical titles; users select by course name.
                    duplicate = sum(c.name == choice.name for c in match.choices) > 1
                    box.addItem(choice.name + (f' (course {choice.course_id})' if duplicate else ''), choice.course_id)
                box.currentIndexChanged.connect(self.update_matches)
                self.match_boxes.append(box)
                self.matches_layout.addWidget(box)
            self.matches.show()
            self.use_matches.show()
            self.update_matches()
            return
        lines = ['Status: ' + result.status, 'Diagnostics: ' + (', '.join(result.diagnostics) or 'none'),
                 f'Assignments: {len(result.assignments)}', '']
        for item in result.assignments:
            lines.extend([f'{item.course_name} ({item.course_id}) · {item.title}',
                          f'cmid={item.cmid} · visible={item.visible} · user_visible={item.user_visible} · completion={item.completion_state}',
                          'Due: ' + (item.due_at.isoformat() if item.due_at else 'unresolved / not exposed'),
                          'Opens: ' + (item.opens_at.isoformat() if item.opens_at else 'unresolved / not exposed'), item.url])
            for p in item.field_provenance:
                value = p.instant.isoformat() if p.instant else p.local_value
                lines.append(f'  {p.field}: {value} · {p.source_type} · {p.semantic} · timezone={p.timezone_basis}')
            lines.extend(['Diagnostics: ' + ', '.join(item.diagnostics), ''])
        self.output.setPlainText('\n'.join(lines))

    def closeEvent(self, event):
        self.controller.cancel_assignment_read()
        super().closeEvent(event)
