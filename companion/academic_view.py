"""Native subject workspace. Reads only Academic facade models and state."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QColor, QBrush
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QSplitter, QLabel,
    QComboBox, QPushButton, QListWidget, QListWidgetItem, QLineEdit, QTableWidget,
    QTableWidgetItem, QHeaderView)
from companion.ui_components import heading, set_button_role
from moodle_acquisition.parsing import normalized


def label(text=''):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setWordWrap(True)
    return widget


class AcademicView(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.service = None
        self._edit_binding = None
        self._classes_expanded = self._tasks_expanded = True
        self._subject_rows = self._course_rows = self._class_rows = self._task_rows = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 24)
        layout.setSpacing(12)
        layout.addWidget(heading('Academic', 'Your registered subjects, classes, Moodle links and assignments.'))
        split = QSplitter()
        layout.addWidget(split)
        left = QWidget()
        left.setProperty('uiRole', 'card')
        left_layout = QVBoxLayout(left)
        self.term = QComboBox()
        self.term.setAccessibleName('Academic term')
        self.refresh_subjects = QPushButton('Refresh subjects')
        left_layout.addWidget(self.term)
        left_layout.addWidget(self.refresh_subjects)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText('Filter subjects')
        self.filter.textChanged.connect(self._filter)
        left_layout.addWidget(self.filter)
        self.subjects = QListWidget()
        self.subjects.setAccessibleName('Academic subjects')
        left_layout.addWidget(self.subjects, 1)
        self.subject_status = label('Open Academic after signing in to load subjects.')
        left_layout.addWidget(self.subject_status)
        right = QWidget()
        right.setProperty('uiRole', 'card')
        content = QVBoxLayout(right)
        self.heading = label('Select a subject')
        self.heading.setObjectName('title')
        content.addWidget(self.heading)
        self.binding_status = label()
        self.binding_status.setProperty('uiRole', 'successBanner')
        content.addWidget(self.binding_status)
        self.change_link = QAction('Change linked Moodle course…', self)
        self.change_link.triggered.connect(self._edit_link)
        self.binding_status.addAction(self.change_link)
        self.binding_status.setContextMenuPolicy(Qt.ContextMenuPolicy.ActionsContextMenu)
        self.change_link_button = QPushButton('Change linked course…')
        self.change_link_button.clicked.connect(self._edit_link)
        content.addWidget(self.change_link_button, alignment=Qt.AlignmentFlag.AlignLeft)
        row = QHBoxLayout()
        self.candidates = QComboBox()
        self.candidates.setMinimumContentsLength(20)
        self.candidates.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.candidates.setAccessibleName('Moodle course for this subject')
        self.confirm = QPushButton('Confirm binding')
        set_button_role(self.confirm, 'primary')
        self.remove = QPushButton('Remove binding')
        self.refresh_courses = QPushButton('Reload Moodle courses')
        row.addWidget(self.candidates, 1)
        row.addWidget(self.confirm)
        row.addWidget(self.remove)
        content.addLayout(row)
        content.addWidget(self.refresh_courses, alignment=Qt.AlignmentFlag.AlignLeft)
        for widget in (self.candidates, self.confirm, self.remove, self.refresh_courses, self.change_link_button):
            widget.hide()
        self.binding_message = label()
        content.addWidget(self.binding_message)
        week_row = QHBoxLayout()
        self.previous = QPushButton('Previous week')
        self.next = QPushButton('Next week')
        self.refresh_classes = QPushButton('Refresh classes')
        self.class_toggle = QPushButton('^')
        self.class_toggle.setAccessibleName('Collapse classes')
        self.class_toggle.setToolTip('Collapse classes')
        self.class_toggle.setFixedWidth(34)
        set_button_role(self.class_toggle, 'quiet')
        self.week_label = label('Classes')
        week_row.addWidget(self.week_label, 1)
        for widget in (self.previous, self.next, self.refresh_classes):
            week_row.addWidget(widget)
        week_row.addWidget(self.class_toggle)
        content.addLayout(week_row)
        self.class_status = label()
        content.addWidget(self.class_status)
        self.classes = self._table(('Date', 'Time', 'Course', 'Tutor', 'Location', 'Status'))
        self.classes.setMinimumHeight(220)
        content.addWidget(self.classes, 1)
        task_row = QHBoxLayout()
        task_row.addWidget(label('Tasks'), 1)
        self.refresh_tasks = QPushButton('Refresh tasks')
        self.task_toggle = QPushButton('^')
        self.task_toggle.setAccessibleName('Collapse tasks')
        self.task_toggle.setToolTip('Collapse tasks')
        self.task_toggle.setFixedWidth(34)
        set_button_role(self.task_toggle, 'quiet')
        task_row.addWidget(self.refresh_tasks)
        task_row.addWidget(self.task_toggle)
        content.addLayout(task_row)
        self.task_status = label()
        content.addWidget(self.task_status)
        self.tasks = self._table(('Assignment', 'Opens', 'Due', 'Completion'))
        self.tasks.setMinimumHeight(220)
        content.addWidget(self.tasks, 1)
        split.addWidget(left)
        split.addWidget(right)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 3)
        self.term.currentTextChanged.connect(self._term)
        self.subjects.currentItemChanged.connect(self._select)
        self.confirm.clicked.connect(self._confirm_binding)
        self.remove.clicked.connect(lambda: self.service.remove_binding() if self.service else None)
        self.refresh_subjects.clicked.connect(lambda: self.service.refresh_subjects() if self.service else None)
        self.refresh_courses.clicked.connect(lambda: self.service.refresh_courses() if self.service else None)
        self.previous.clicked.connect(lambda: self.service.change_week(-1) if self.service else None)
        self.next.clicked.connect(lambda: self.service.change_week(1) if self.service else None)
        self.refresh_classes.clicked.connect(self._refresh_classes)
        self.refresh_tasks.clicked.connect(self._refresh_tasks)
        self.class_toggle.clicked.connect(self._toggle_classes)
        self.task_toggle.clicked.connect(self._toggle_tasks)
        self.candidates.currentIndexChanged.connect(self._buttons)
        self._buttons()

    @staticmethod
    def _table(headers):
        table = QTableWidget(0, len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        table.verticalHeader().hide()
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        return table

    @staticmethod
    def _fill(table, rows, backgrounds=()):
        table.setRowCount(len(rows))
        for i, row in enumerate(rows):
            for j, text in enumerate(row):
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                if i < len(backgrounds) and backgrounds[i] is not None:
                    item.setBackground(QBrush(backgrounds[i]))
                table.setItem(i, j, item)

    @staticmethod
    def _class_background(course_type):
        kind = normalized(course_type).strip()
        if kind in ('gyakorlat', 'practice', 'seminar'):
            return QColor(68, 154, 214, 46)
        if kind in ('eloadas', 'lecture'):
            return QColor(61, 170, 101, 46)
        return None

    def _toggle_classes(self):
        self._classes_expanded = not self._classes_expanded
        self.class_status.setVisible(self._classes_expanded)
        self.classes.setVisible(self._classes_expanded)
        self.class_toggle.setText('^' if self._classes_expanded else 'ˇ')
        action = 'Collapse' if self._classes_expanded else 'Expand'
        self.class_toggle.setAccessibleName(action + ' classes')
        self.class_toggle.setToolTip(action + ' classes')

    def _toggle_tasks(self):
        self._tasks_expanded = not self._tasks_expanded
        self.task_status.setVisible(self._tasks_expanded)
        self.tasks.setVisible(self._tasks_expanded)
        self.task_toggle.setText('^' if self._tasks_expanded else 'ˇ')
        action = 'Collapse' if self._tasks_expanded else 'Expand'
        self.task_toggle.setAccessibleName(action + ' tasks')
        self.task_toggle.setToolTip(action + ' tasks')

    def bind(self, service):
        self.service = service
        service.changed.connect(self.render)
        self.render()

    def activate(self):
        if self.service:
            self.service.activate()

    def _term(self, value):
        if self.service and value != self.service.term:
            self.service.choose_term(value)

    def _select(self, item, previous):
        if self.service and item:
            self.service.select_subject(item.data(Qt.ItemDataRole.UserRole))

    def _filter(self):
        for i in range(self.subjects.count()):
            item = self.subjects.item(i)
            item.setHidden(self.filter.text().casefold() not in item.text().casefold())

    def _buttons(self):
        selected = self.service is not None and self.service.selected is not None
        self.confirm.setEnabled(bool(selected and self.candidates.currentData() is not None
                                     and self.service.course_status.status == 'complete'))
        self.remove.setEnabled(bool(selected and self.service.get_binding()))
        for button in (self.previous, self.next, self.refresh_classes, self.refresh_tasks):
            button.setEnabled(bool(selected))

    def _edit_link(self):
        if self.service and self.service.selected:
            self._edit_binding = (self.service.term, self.service.selected_id)
            self.render()

    def _confirm_binding(self):
        if self.service:
            self._edit_binding = None
            self.service.set_binding(self.candidates.currentData())

    def _refresh_classes(self):
        if self.service:
            self.service.read_classes(refresh=True)
            self.render()

    def _refresh_tasks(self):
        if self.service:
            self.service.read_tasks()
            self.render()

    def render(self):
        s = self.service
        if s is None:
            return
        terms = tuple(t[0] for t in s.terms)
        self.term.blockSignals(True)
        if tuple(self.term.itemText(i) for i in range(self.term.count())) != terms:
            self.term.clear()
            self.term.addItems(terms)
        self.term.setCurrentText(s.term)
        self.term.blockSignals(False)
        if self._subject_rows != s.subjects:
            self._subject_rows = s.subjects
            self.subjects.blockSignals(True)
            self.subjects.clear()
            for subject in s.subjects:
                item = QListWidgetItem(subject.display_name + ('  · Moodle linked' if subject.moodle_binding else ''))
                item.setData(Qt.ItemDataRole.UserRole, subject.neptun_subject_id)
                self.subjects.addItem(item)
            self.subjects.blockSignals(False)
            self._filter()
        self.subjects.blockSignals(True)
        for i in range(self.subjects.count()):
            if self.subjects.item(i).data(Qt.ItemDataRole.UserRole) == s.selected_id:
                self.subjects.setCurrentRow(i)
        self.subjects.blockSignals(False)
        self.subject_status.setText(s.subject_status.message)
        self.heading.setText(s.selected.display_name if s.selected else 'Select a subject')
        binding = s.get_binding()
        phase, message = s.binding_display()
        self.binding_status.setText(message)
        editing = bool(s.selected and self._edit_binding == (s.term, s.selected_id))
        manual = phase == 'manual' or editing
        for widget in (self.candidates, self.confirm):
            widget.setVisible(manual)
        self.remove.hide()  # Corrections replace a link directly; no remove/re-auto-link loop.
        self.refresh_courses.setVisible(phase in ('manual', 'error') or s.course_status.status == 'error' or editing)
        self.change_link.setEnabled(phase == 'linked')
        self.change_link_button.setVisible(phase == 'linked' and not editing)
        self.binding_message.setVisible(phase != 'linked' or editing)
        suggested = {c.course_id for c in s.suggest_bindings()}
        key = (s.selected_id, s.courses, binding, tuple(sorted(suggested)))
        if key != self._course_rows:
            self._course_rows = key
            self.candidates.blockSignals(True)
            self.candidates.clear()
            self.candidates.addItem('Choose a Moodle course…', None)
            for c in sorted(s.courses, key=lambda c: (c.course_id not in suggested, c.name, c.course_id)):
                self.candidates.addItem(('Suggested · ' if c.course_id in suggested else '') + c.name, c.course_id)
            if binding:
                self.candidates.setCurrentIndex(max(0, self.candidates.findData(binding.moodle_course_id)))
            self.candidates.blockSignals(False)
        self.confirm.setText('Change binding' if binding else 'Confirm binding')
        self.binding_message.setText(s.binding_message or s.course_status.message)
        self.week_label.setText('Classes · week of ' + s.week.isoformat())
        self.class_status.setText(s.classes.message)
        if self._class_rows != s.classes.items:
            self._class_rows = s.classes.items
            self._fill(self.classes, [(e.start_local.strftime('%a %d %b'), e.start_local.strftime('%H:%M') + '–' + e.end_local.strftime('%H:%M'),
                e.course_type + ' ' + e.course_code, e.tutor_display, e.location_display,
                ' · '.join(x for x in ('Online' if e.is_online else '', 'Waiting list' if e.waiting_list else '') if x)) for e in s.classes.items],
                [self._class_background(e.course_type) for e in s.classes.items])
        self.task_status.setText(s.tasks.message)
        if self._task_rows != s.tasks.items:
            self._task_rows = s.tasks.items
            self._fill(self.tasks, [(t.title, t.opens_at.strftime('%Y-%m-%d %H:%M') if t.opens_at else 'Not available',
                t.due_at.strftime('%Y-%m-%d %H:%M') if t.due_at else 'Not available',
                {0:'Incomplete', 1:'Complete', 2:'Complete · passed', 3:'Complete · failed'}.get(t.completion_state, 'Not available')) for t in s.tasks.items])
        self._buttons()
