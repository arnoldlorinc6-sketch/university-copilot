"""Live future-term catalogue and a strictly local, human-readable plan."""
from dataclasses import dataclass, field, replace
import re
from PySide6.QtCore import Qt, QPoint, QTimer
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QFormLayout,
    QComboBox, QLineEdit, QLabel, QPushButton, QListWidget, QListWidgetItem,
    QSplitter, QScrollArea, QFrame, QCheckBox, QSizePolicy)
from companion.ui_components import heading, banner, set_button_role


def label(value):
    widget = QLabel(value)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setWordWrap(True)
    widget.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
    return widget


def card_heading(layout, title, registered):
    if not registered:
        layout.addWidget(title)
        return
    heading = QHBoxLayout()
    heading.addWidget(title, 1)
    badge = label("Felvéve")
    badge.setObjectName("registeredBadge")
    badge.setWordWrap(False)
    badge.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
    badge.setStyleSheet("QLabel#registeredBadge { background: #d7efdc; color: #18582d; "
                       "border-radius: 5px; padding: 3px 8px; font-weight: 600; }")
    heading.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight)
    layout.addLayout(heading)


@dataclass(frozen=True)
class PlanChoice:
    term: str
    category: str
    curriculum: str
    subject_title: str
    subject_code: str
    course_type: str
    course_code: str
    times: tuple[str, ...]
    is_subject_registered: bool = field(default=False, compare=False)

    @property
    def subject_key(self):
        return (self.term, self.category, self.curriculum, self.subject_title, self.subject_code)


@dataclass(frozen=True)
class SubjectPlan:
    courses: tuple[PlanChoice, ...]
    blocked_reason: str = ""
    planning_metadata: dict | None = field(default=None, compare=False)

    @property
    def subject_key(self):
        return self.courses[0].subject_key


def course_code_order(code):
    """Natural numeric order also handles codes such as 002 and 14/10."""
    return tuple((0, int(part)) if part.isascii() and part.isdigit() else (1, part.casefold())
                 for part in re.split(r"([0-9]+)", code) if part)


class RegisterView(QWidget):
    def __init__(self):
        super().__init__()
        self.controller = None
        self.registration_controller = None
        self._updating_controls = False
        self._syncing_registration = False
        self._loaded = self._busy = self._needs_curriculum = self._context_ready = False
        self._pending_card = None
        self._cards, self._checks = [], []
        self._course_panels = {}
        self._pending_scroll = None
        self._drafts = {}
        self._required_types = {}
        self._registered_subjects = {}
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scroll = QScrollArea()
        self.scroll.setObjectName('contentScroll')
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_content = QWidget()
        layout = QVBoxLayout(self.scroll_content)
        layout.setContentsMargins(24, 22, 24, 28)
        layout.setSpacing(14)
        self.scroll.setWidget(self.scroll_content)
        outer.addWidget(self.scroll)
        layout.addWidget(heading('Register', 'Search courses, build the exact queue, then review and authorize the scheduled action.'))
        warning, warning_layout = banner('warning')
        warning_layout.addWidget(label("Human confirmation required · Registration never executes until the exact queue and time pass fresh preflight and you authorize it."))
        layout.addWidget(warning)
        self.splitter = QSplitter()
        left, right = QWidget(), QWidget()
        left.setProperty('uiRole', 'card')
        right.setProperty('uiRole', 'card')
        ll, rl = QVBoxLayout(left), QVBoxLayout(right)
        ll.addWidget(label('1 · Search courses'))
        self.filters = QWidget()
        form = QFormLayout(self.filters)
        self.term, self.kind, self.curriculum = QComboBox(), QComboBox(), QComboBox()
        self.semester, self.query = QLineEdit(), QLineEdit()
        self.semester.setPlaceholderText("Optional recommended semester")
        self.query.setPlaceholderText("Subject name or code")
        self.curriculum_label = label("Curriculum")
        for title, field in (("Term", self.term), ("Neptun category", self.kind),
                             (self.curriculum_label, self.curriculum), ("Recommended semester", self.semester),
                             ("Subject name / code", self.query)):
            form.addRow(title, field)
        self.curriculum.hide()
        self.curriculum_label.hide()
        ll.addWidget(self.filters)
        ll.addWidget(label("Mintatantervi: kötelező. Egyéb szabadon választható: one shared elective pool. Recommended semester is only a hint for electives."))
        buttons = QHBoxLayout()
        self.load_button = QPushButton("Load catalogue")
        self.search_button = QPushButton("Search subjects")
        set_button_role(self.search_button, 'primary')
        buttons.addWidget(self.load_button)
        buttons.addWidget(self.search_button)
        ll.addLayout(buttons)
        self.status = label("Sign in through Copilot to load live subjects.")
        ll.addWidget(self.status)
        self.results = QScrollArea()
        self.results.setWidgetResizable(True)
        self.results.setAccessibleName("Live subject and course cards")
        self.result_host = QWidget()
        self.result_layout = QVBoxLayout(self.result_host)
        self.result_layout.addStretch()
        self.results.setWidget(self.result_host)
        ll.addWidget(self.results, 1)
        rl.addWidget(label("2 · Queue"))
        self.empty = label("No complete subjects selected. Expand a subject and finish its course selection to add it here.")
        rl.addWidget(self.empty)
        self.plan = QListWidget()
        self.plan.setAccessibleName("Ordered registration plan")
        rl.addWidget(self.plan, 1)
        controls = QHBoxLayout()
        self.remove_button = QPushButton("Remove")
        self.up_button, self.down_button = QPushButton("Move up"), QPushButton("Move down")
        for button in (self.remove_button, self.up_button, self.down_button):
            controls.addWidget(button)
        rl.addLayout(controls)
        from companion.registration_panel import RegistrationPanel
        self.registration_panel = RegistrationPanel()
        self.splitter.addWidget(left)
        self.splitter.addWidget(right)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setSizes([720, 380])
        self.splitter.setMinimumHeight(430)
        layout.addWidget(self.splitter)
        self.registration_panel.setProperty('uiRole', 'card')
        layout.addWidget(self.registration_panel)
        layout.addStretch()
        self.load_button.clicked.connect(self.load_catalogue)
        self.search_button.clicked.connect(self.search)
        self.query.returnPressed.connect(self.search)
        self.term.currentIndexChanged.connect(self.context_changed)
        self.kind.currentIndexChanged.connect(self.context_changed)
        self.curriculum.currentIndexChanged.connect(self._curriculum_changed)
        self.remove_button.clicked.connect(self.remove_course)
        self.up_button.clicked.connect(lambda: self.move_course(-1))
        self.down_button.clicked.connect(lambda: self.move_course(1))
        self.plan.currentRowChanged.connect(self.update_controls)
        for signal in (self.plan.model().rowsInserted, self.plan.model().rowsRemoved, self.plan.model().dataChanged):
            signal.connect(self._sync_registration_plan)
        self.update_controls()

    def bind_registration(self, controller):
        self.registration_controller = controller
        self.registration_panel.bind(controller)
        controller.changed.connect(self.update_controls)
        if getattr(controller, 'persistent_presets', False):
            controller.plan_restored.connect(self.restore_preset_queue)
        self._sync_registration_plan()

    def restore_preset_queue(self, plan):
        self._syncing_registration = True
        try:
            self.plan.clear()
            self._drafts.clear()
            for subject in plan:
                choices = tuple(PlanChoice(subject.term, subject.category, subject.curriculum,
                    subject.title, subject.code, course.kind, course.code, ()) for course in subject.courses)
                entry = SubjectPlan(choices)
                item = QListWidgetItem()
                item.setData(Qt.ItemDataRole.UserRole, entry)
                self.plan.addItem(item)
                self._drafts[entry.subject_key] = list(choices)
                self._required_types[entry.subject_key] = frozenset(c.course_type for c in choices)
            self.registration_panel.restore_preset()
            self.update_controls()
        finally:
            self._syncing_registration = False

    def _sync_registration_plan(self, *unused):
        if self._updating_controls or self._syncing_registration or not self.registration_controller:
            return
        if getattr(self.registration_controller, 'persistent_presets', False) and self.registration_controller.active:
            return  # The sealed snapshot owns the active queue, never mutable widget metadata.
        from companion.registration import queue_intent
        self._syncing_registration = True
        try:
            entries = tuple(self.plan.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.plan.count()))
            self.registration_controller.set_plan(queue_intent(entries))
        except (ValueError, AttributeError):
            if not (self.registration_controller.busy and self.registration_controller.locked):
                self.registration_controller.set_plan(())
            self.registration_controller.invalidate('Registration queue changed or is incomplete. Review again.')
        finally:
            self._syncing_registration = False

    def _registration_locked(self):
        return self.registration_controller is not None and self.registration_controller.locked

    def bind(self, controller):
        self.controller = controller
        controller.completed.connect(self.completed)
        controller.busy_changed.connect(self.busy_changed)
        controller.invalidated.connect(self.invalidate)

    def showEvent(self, event):
        super().showEvent(event)
        if not self._loaded:
            self.load_catalogue()

    def load_catalogue(self):
        if self.controller and not self._busy:
            self.status.setText("Loading live terms and categories…")
            self.controller.request("open")

    def busy_changed(self, busy):
        self._busy = busy
        self.update_controls()

    def invalidate(self):
        self._loaded = self._context_ready = False
        self._clear_results()
        for combo in (self.term, self.kind, self.curriculum):
            combo.blockSignals(True)
            combo.clear()
            combo.blockSignals(False)
        self.status.setText("API session changed. Sign in and load the catalogue again.")
        self.update_controls()

    def _clear_results(self):
        self._cards.clear()
        self._course_panels.clear()
        self._pending_scroll = None
        self._checks.clear()
        self._pending_card = None
        while self.result_layout.count() > 1:
            widget = self.result_layout.takeAt(0).widget()
            widget.hide()
            widget.deleteLater()

    def context_changed(self):
        self._clear_results()
        self._context_ready = False
        self.curriculum.blockSignals(True)
        self.curriculum.clear()
        self.curriculum.blockSignals(False)
        self.curriculum.hide()
        self.curriculum_label.hide()
        if self._loaded and self.term.currentIndex() >= 0 and self.kind.currentIndex() >= 0:
            self.status.setText("Loading search options…")
            self.controller.request("curricula", self.term.currentText(), self.kind.currentText())
        self.update_controls()

    def _curriculum_changed(self):
        self._clear_results()
        self.update_controls()

    def search(self):
        if not self.search_button.isEnabled():
            return
        self._clear_results()
        self._search_context = (self.term.currentText(), self.kind.currentText(), self.curriculum.currentText())
        self.status.setText("Searching live subjects…")
        self.controller.request("search", *self._search_context, self.query.text(), self.semester.text().strip())

    def completed(self, operation, result, error):
        if error:
            self.status.setText(error)
            if operation == "courses" and self._pending_card is not None:
                button, content, content_layout, subject = self._pending_card
                content_layout.addWidget(label(error))
                content.show()
                button.setChecked(False)
                self._pending_card = None
            self.update_controls()
            self._restore_pending_scroll()
            return
        if operation == "open":
            terms, categories = result
            for combo, values in ((self.term, terms), (self.kind, categories)):
                previous = combo.currentText()
                combo.blockSignals(True)
                combo.clear()
                combo.addItems(values)
                combo.setCurrentIndex(combo.findText(previous))
                combo.blockSignals(False)
            self._loaded = True
            self.status.setText("Choose the future term and category, then search." if terms and categories else "No terms or categories are available.")
            self.context_changed()
        elif operation == "curricula":
            self._needs_curriculum, options = result
            self.curriculum.blockSignals(True)
            self.curriculum.clear()
            self.curriculum.addItems(options)
            self.curriculum.setCurrentIndex(0 if len(options) == 1 else -1)
            self.curriculum.blockSignals(False)
            self.curriculum.setVisible(self._needs_curriculum)
            self.curriculum_label.setVisible(self._needs_curriculum)
            self._context_ready = True
            self.status.setText("Choose a curriculum." if len(options) > 1 else
                                "No curricula are available for this term." if self._needs_curriculum and not options else "Ready to search.")
        elif operation == "search":
            self.status.setText((f"{len(result)} subjects returned." + (" First 50 results; narrow your search for more." if len(result) >= 50 else "")) if result else "No subjects match these filters.")
            registrations = {}
            for subject in result:
                identity = self._registration_key((*self._search_context, subject.title, subject.code))
                registrations[identity] = registrations.get(identity, False) or subject.is_registered
            self._registered_subjects.update(registrations)
            for index, subject in enumerate(result):
                self._subject_card(index, subject)
        elif operation == "courses" and self._pending_card is not None:
            button, content, content_layout, subject = self._pending_card
            self._pending_card = None
            button.setProperty("loaded", True)
            while content_layout.count():
                item = content_layout.takeAt(0)
                if item.widget():
                    item.widget().deleteLater()
            if not result:
                content_layout.addWidget(label("No courses are available for this subject."))
            kinds = sorted(dict.fromkeys(c.kind for c in result), key=lambda kind: kind.casefold() != "elmélet")
            key = (*self._search_context, subject.title, subject.code)
            # User-selected local completion rule, not inferred server validation.
            self._required_types[key] = frozenset(kind for kind in kinds
                                                  if kind.strip().casefold() in ("elmélet", "gyakorlat"))
            available = {PlanChoice(*key, c.kind, c.code, c.times) for c in result}
            if not self._registered_subjects.get(self._registration_key(key), False):
                self._drafts[key] = [c for c in self._drafts.get(key, []) if c in available]
            for kind in kinds:
                content_layout.addWidget(label(kind or "Course type not available"))
                for course in sorted((c for c in result if c.kind == kind), key=lambda c: course_code_order(c.code)):
                    self._course_card(content_layout, subject, course)
            content.show()
            self.status.setText("Select a course from each available Elmélet and Gyakorlat type. Vizsgakurzus is optional.")
            self._sync_subject(key)
        self.update_controls()
        if operation == "courses":
            self._restore_pending_scroll()

    def _restore_scroll(self, button, offset):
        # Restore the clicked subject's viewport position after Qt recalculates
        # content height, scrollbar range and focus following an expansion.
        def restore():
            if button not in self._course_panels:
                return
            self.result_layout.activate()
            bar = self.results.verticalScrollBar()
            current = button.mapTo(self.results.viewport(), QPoint()).y()
            bar.setValue(bar.value() + current - offset)
        QTimer.singleShot(0, restore)

    def _restore_pending_scroll(self):
        if self._pending_scroll is not None:
            self._restore_scroll(*self._pending_scroll)
            self._pending_scroll = None

    def _subject_card(self, index, subject):
        card = QFrame()
        card.setObjectName("subjectCard")
        card.setStyleSheet("QFrame#subjectCard { background: #eef5fa; border-radius: 6px; }")
        layout = QVBoxLayout(card)
        card_heading(layout, label(subject.title), subject.is_registered)
        layout.addWidget(label(" · ".join(filter(None, (subject.code, subject.category,
                                                       f"Recommended semester {subject.semester}" if subject.semester else "")))))
        button = QPushButton("Show courses")
        button.setCheckable(True)
        layout.addWidget(button)
        content = QWidget()
        content_layout = QVBoxLayout(content)
        layout.addWidget(content)
        content.hide()
        def expand(checked):
            offset = button.mapTo(self.results.viewport(), QPoint()).y()
            if checked:
                for other, panel in self._course_panels.items():
                    if other is not button:
                        other.setChecked(False)
                        panel.hide()
            if button.property("loaded"):
                content.setVisible(checked)
            elif checked:
                self._pending_card = (button, content, content_layout, subject)
                self._pending_scroll = (button, offset)
                self.status.setText("Loading courses…")
                self.controller.request("courses", index)
            else:
                content.hide()
            self._restore_scroll(button, offset)
        button.clicked.connect(expand)
        self._cards.append(button)
        self._course_panels[button] = content
        self.result_layout.insertWidget(self.result_layout.count() - 1, card)

    def _course_card(self, layout, subject, course):
        card = QFrame()
        card.setObjectName("courseCard")
        card.setStyleSheet("QFrame#courseCard { background: #e1eff9; border: 1px solid #c5dce9; border-radius: 5px; }")
        cl = QVBoxLayout(card)
        choice = PlanChoice(*self._search_context, subject.title, subject.code, course.kind, course.code, course.times,
                            subject.is_registered)
        check = QCheckBox(f"{course.kind} · {course.code}")
        check.setChecked(choice in self._drafts.get(choice.subject_key, ()))
        check.toggled.connect(lambda selected: self.select_course(choice, selected))
        self._checks.append((check, choice))
        card_heading(cl, check, course.is_signed)
        if self._is_registered(choice):
            check.setEnabled(False)
            cl.addWidget(label("A tárgy már fel van véve."))
        cl.addWidget(label("\n".join(course.times)))
        cl.addWidget(label(" · ".join(filter(None, (course.kind, course.instructor, course.language)))))
        display = lambda n: str(n) if n is not None else "Unavailable"
        cl.addWidget(label(f"Capacity: {display(course.capacity)} · Enrolled: {display(course.enrolled)} · Free places: {display(course.free)}"))
        if course.warnings:
            cl.addWidget(label("\n".join(course.warnings)))
        layout.addWidget(card)

    def _find_subject(self, key):
        return next((i for i in range(self.plan.count())
                     if self.plan.item(i).data(Qt.ItemDataRole.UserRole).subject_key == key), -1)

    @staticmethod
    def _registration_key(key):
        # Registration belongs to the subject/term, across search categories or curricula.
        return (key[0], key[4], key[3] if not key[4] else "")

    def _is_registered(self, choice):
        return choice.is_subject_registered or self._registered_subjects.get(self._registration_key(choice.subject_key), False)

    def select_course(self, choice, selected):
        if self._registration_locked():
            return
        if self._is_registered(choice):
            self.status.setText("A tárgy már fel van véve.")
            self.update_controls()
            return
        key = choice.subject_key
        draft = self._drafts.setdefault(key, [])
        if selected and choice not in draft:
            draft.append(choice)
        elif not selected and choice in draft:
            draft.remove(choice)
        self._sync_subject(key)
        self.update_controls()

    def _sync_subject(self, key):
        if self._registration_locked():
            return
        if self._registered_subjects.get(self._registration_key(key), False):
            self.status.setText("A tárgy már fel van véve.")
            return  # Retain any existing plan entry; update_controls marks it blocked.
        draft = self._drafts.get(key, [])
        required = self._required_types.get(key)
        missing = required - {c.course_type for c in draft} if required is not None else None
        index = self._find_subject(key)
        if draft and missing == set():
            courses = tuple(sorted(draft, key=lambda c: (c.course_type.casefold() != "elmélet",
                                                       c.course_type.casefold(), course_code_order(c.course_code))))
            entry = SubjectPlan(courses)
            if index < 0:
                item = QListWidgetItem()
                item.setData(Qt.ItemDataRole.UserRole, entry)
                self.plan.addItem(item)
                self.plan.setCurrentItem(item)
            else:
                self.plan.item(index).setData(Qt.ItemDataRole.UserRole, entry)
            self.status.setText("Subject added to the local plan with its selected courses.")
        else:
            if index >= 0:
                self.plan.takeItem(index)
            if draft and missing:
                self.status.setText("Selection incomplete. Still select: " + ", ".join(kind or "Course type not available" for kind in sorted(missing)))

    def remove_course(self):
        if self._registration_locked():
            return
        if self.plan.currentRow() >= 0:
            entry = self.plan.currentItem().data(Qt.ItemDataRole.UserRole)
            self._drafts.pop(entry.subject_key, None)
            self.plan.takeItem(self.plan.currentRow())
        self.update_controls()

    def move_course(self, offset):
        if self._registration_locked():
            return
        row = self.plan.currentRow()
        if row >= 0 and 0 <= row + offset < self.plan.count():
            item = self.plan.takeItem(row)
            self.plan.insertItem(row + offset, item)
            self.plan.setCurrentRow(row + offset)
        self.update_controls()

    def add_planned_subjects(self, payload):
        """Accept the planner's explicitly approved local payload; no I/O."""
        if self._registration_locked():
            raise ValueError('Disarm the registration schedule before changing its queue.')
        entries = []
        for subject in payload['subjects']:
            choices = tuple(PlanChoice(payload['term'], subject['category'], '', subject['title'], subject['code'],
                                       c['type'], c['code'], tuple(c['times'])) for c in subject['courses'])
            if not choices or any(self._is_registered(c) for c in choices):
                raise ValueError('A selected subject is already registered or has no new courses.')
            for i in range(self.plan.count()):
                existing = self.plan.item(i).data(Qt.ItemDataRole.UserRole)
                if existing.courses[0].term == payload['term'] and existing.courses[0].subject_code == subject['code']:
                    raise ValueError('A subject from this option is already in Register. Remove its existing queue entry before saving this option.')
            metadata = {k: payload[k] for k in ('term', 'semester', 'group', 'created_at', 'rationale', 'coverage')}
            entries.append(SubjectPlan(choices, planning_metadata=metadata))
        for entry in entries:
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, entry)
            self.plan.addItem(item)
            self._drafts[entry.subject_key] = list(entry.courses)
            self._required_types[entry.subject_key] = frozenset(c.course_type for c in entry.courses)
        self.status.setText('Approved planning option added locally. No Neptun registration request was made.')
        self.update_controls()

    def update_controls(self):
        if self._updating_controls:
            return
        self._updating_controls = True
        self.filters.setEnabled(self._loaded and not self._busy)
        self.load_button.setEnabled(not self._busy)
        self.search_button.setEnabled(self._context_ready and not self._busy and
                                      (not self._needs_curriculum or self.curriculum.currentIndex() >= 0))
        for button in self._cards:
            button.setEnabled(not self._busy)
        count, row = self.plan.count(), self.plan.currentRow()
        self.empty.setVisible(count == 0)
        self.remove_button.setEnabled(row >= 0)
        self.up_button.setEnabled(row > 0)
        self.down_button.setEnabled(0 <= row < count - 1)
        for i in range(count):
            item = self.plan.item(i)
            entry = item.data(Qt.ItemDataRole.UserRole)
            c = entry.courses[0]
            reason = "No longer eligible for execution: A tárgy már fel van véve." if self._is_registered(c) else ""
            if entry.blocked_reason != reason:
                entry = replace(entry, blocked_reason=reason)
                item.setData(Qt.ItemDataRole.UserRole, entry)
            context = " · ".join(filter(None, (c.term, c.category, c.curriculum)))
            courses = "\n".join(f"{course.course_type} {course.course_code} · {'; '.join(course.times)}" for course in entry.courses)
            item.setText(f"{i + 1}. {c.subject_title} · {c.subject_code}\n{context}\n{courses}" +
                         (f"\n{entry.blocked_reason}" if entry.blocked_reason else ""))
        for check, choice in self._checks:
            check.blockSignals(True)
            check.setChecked(choice in self._drafts.get(choice.subject_key, ()))
            check.blockSignals(False)
            check.setEnabled(not self._is_registered(choice))
        if self._registration_locked():
            for widget in (self.filters, self.load_button, self.search_button, self.remove_button,
                           self.up_button, self.down_button, *self._cards):
                widget.setEnabled(False)
            for check, _ in self._checks:
                check.setEnabled(False)
        self._updating_controls = False
        self._sync_registration_plan()

    def resizeEvent(self, event):
        self.splitter.setOrientation(Qt.Orientation.Vertical if self.width() < 900 else Qt.Orientation.Horizontal)
        super().resizeEvent(event)
