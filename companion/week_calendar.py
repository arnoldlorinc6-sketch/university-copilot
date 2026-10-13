"""Weekly projections of evaluated candidates; no catalogue or network access."""
from html import escape

from PySide6.QtCore import Qt, QRectF, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea


DAYS = ('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday')
COLORS = ('#dceef5', '#e4e8fa', '#e2f0e0', '#fbe9d8', '#f5e0ec', '#e3eeee')


def clock_time(minutes):
    return f'{minutes // 60:02d}:{minutes % 60:02d}'


class WeekCanvas(QWidget):
    LEFT, TOP = 56, 38

    def __init__(self):
        super().__init__()
        self.entries = []
        self.start, self.end = 7 * 60, 20 * 60
        self.setMinimumWidth(560)
        self.setMouseTracking(True)
        self.setAccessibleName('Weekly schedule, Monday through Sunday')
        self.set_schedule(None, {}, ())

    def set_schedule(self, candidate, subjects, candidates):
        all_meetings = [m for c in candidates for course in (*c.fixed, *c.courses) for m in course.meetings]
        self.start = min(7 * 60, min((m.start // 60 * 60 for m in all_meetings), default=7 * 60))
        self.end = max(20 * 60, max(((m.end + 59) // 60 * 60 for m in all_meetings), default=20 * 60))
        self.entries = []
        palette = {ref: COLORS[i % len(COLORS)] for i, ref in enumerate(sorted(subjects))}
        if candidate:
            for course in (*candidate.fixed, *candidate.courses):
                subject = subjects.get(course.subject_reference)
                title = (subject.title or subject.code) if subject else course.subject_reference
                fixed = course in candidate.fixed
                for meeting in course.meetings:
                    time = f'{clock_time(meeting.start)}–{clock_time(meeting.end)}'
                    details = f'{course.kind} {course.code}'
                    description = f'{DAYS[meeting.day - 1]} {time}\n{title}\n{details}'
                    if fixed:
                        description += '\nFelvéve · already registered'
                    self.entries.append(dict(meeting=meeting, title=title, details=details, time=time,
                        description=description, fixed=fixed, color=palette.get(course.subject_reference, COLORS[0])))
        self.entries.sort(key=lambda e: (e['meeting'].day, e['meeting'].start, e['title']))
        self.setMinimumHeight(self.TOP + int((self.end - self.start) / 60 * 32) + 12)
        self.setAccessibleDescription('\n\n'.join(e['description'] for e in self.entries) or 'No proposed classes to display.')
        self.update()

    @property
    def hour_height(self):
        return (self.height() - self.TOP - 12) / ((self.end - self.start) / 60)

    def meeting_rect(self, meeting):
        width = (self.width() - self.LEFT) / 7
        return QRectF(self.LEFT + (meeting.day - 1) * width + 3,
                      self.TOP + (meeting.start - self.start) / 60 * self.hour_height,
                      width - 6, max(1, (meeting.end - meeting.start) / 60 * self.hour_height - 1))

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor('white'))
        width = (self.width() - self.LEFT) / 7
        painter.fillRect(QRectF(self.LEFT + 5 * width, 0, 2 * width, self.height()), QColor('#f7f9fb'))
        for day, name in enumerate(DAYS):
            x = self.LEFT + day * width
            painter.setPen(QColor('#243744'))
            painter.drawText(QRectF(x, 0, width, self.TOP), Qt.AlignmentFlag.AlignCenter, name if width >= 100 else name[:3])
            painter.setPen(QColor('#e2e8ed'))
            painter.drawLine(int(x), self.TOP, int(x), self.height())
        for minute in range(self.start, self.end + 1, 60):
            y = self.TOP + (minute - self.start) / 60 * self.hour_height
            painter.setPen(QColor('#526875'))
            painter.drawText(QRectF(0, y - 9, self.LEFT - 7, 18), Qt.AlignmentFlag.AlignRight, clock_time(minute))
            painter.setPen(QColor('#e2e8ed'))
            painter.drawLine(self.LEFT, int(y), self.width(), int(y))
        for entry in self.entries:
            rect = self.meeting_rect(entry['meeting'])
            painter.setBrush(QColor(entry['color']))
            pen = QPen(QColor('#526875') if entry['fixed'] else QColor('#9cb7c5'))
            if entry['fixed']:
                pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.drawRoundedRect(rect, 4, 4)
            painter.save()
            painter.setClipRect(rect.adjusted(3, 1, -3, -1))
            painter.setPen(QColor('#203747'))
            font = painter.font()
            font.setPointSize(9)
            painter.setFont(font)
            label = f"{entry['time']}\n{entry['title']}\n{entry['details']}"
            if entry['fixed']:
                label += '\nFelvéve'
            painter.drawText(rect.adjusted(5, 3, -5, -3), Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap, label)
            painter.restore()
        painter.end()

    def mouseMoveEvent(self, event):
        entry = next((e for e in self.entries if self.meeting_rect(e['meeting']).contains(event.position())), None)
        self.setToolTip('<qt>' + escape(entry['description']).replace('\n', '<br>') + '</qt>' if entry else '')
        super().mouseMoveEvent(event)


class WeekCalendar(QWidget):
    selection_changed = Signal()

    def __init__(self):
        super().__init__()
        self.evaluation = None
        self.subjects = {}
        self.selected_index = 0
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        header = QHBoxLayout()
        title = QLabel('Weekly schedule')
        header.addWidget(title)
        header.addStretch()
        self.buttons = []
        for index, label in enumerate('ABC'):
            button = QPushButton(label)
            button.setAccessibleName(f'Schedule {label}')
            button.setCheckable(True)
            button.setStyleSheet('QPushButton:checked { background: #276d80; color: white; }')
            button.clicked.connect(lambda checked=False, i=index: self.select(i))
            self.buttons.append(button)
            header.addWidget(button)
        layout.addLayout(header)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.summary)
        self.canvas = WeekCanvas()
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setWidget(self.canvas)
        layout.addWidget(self.scroll, 1)
        self.set_evaluation(None, {})

    @property
    def candidates(self):
        return self.evaluation.candidates[:3] if self.evaluation else ()

    @property
    def current_reference(self):
        return self.candidates[self.selected_index].reference if self.candidates else None

    def set_evaluation(self, evaluation, subjects):
        self.evaluation, self.subjects = evaluation, dict(subjects)
        self.selected_index = 0
        self.render()

    def select(self, index):
        if 0 <= index < len(self.candidates) and index != self.selected_index:
            self.selected_index = index
            self.render()
            self.selection_changed.emit()
        else:
            self.refresh_buttons()

    def refresh_buttons(self, busy=False):
        for index, button in enumerate(self.buttons):
            button.setEnabled(not busy and index < len(self.candidates))
            button.setChecked(bool(self.candidates) and index == self.selected_index)
            button.setToolTip('' if index < len(self.candidates) else 'No alternative available')

    def render(self):
        self.refresh_buttons()
        candidate = self.candidates[self.selected_index] if self.candidates else None
        self.canvas.set_schedule(candidate, self.subjects, self.candidates)
        if candidate:
            state = ' · Incomplete layout' if not candidate.verified or not candidate.complete else ''
            self.summary.setText(f"Plan {'ABC'[self.selected_index]} · Gaps {candidate.gap_minutes} min · "
                                 f'Early-start penalty {candidate.early_minutes} min{state}')
        elif self.evaluation:
            self.summary.setText('No feasible schedule found. See the conversation for next steps.')
        else:
            self.summary.setText('Ask for a schedule. Your proposed week will appear here.')
