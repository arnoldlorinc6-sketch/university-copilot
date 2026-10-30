"""Small native-Qt presentation primitives shared by the Copilot views."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QLabel, QVBoxLayout, QWidget, QScrollArea


def text_label(text='', role=None, wrap=True):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setWordWrap(wrap)
    if role:
        widget.setProperty('uiRole', role)
    return widget


def heading(title, subtitle=''):
    host = QWidget()
    host.setProperty('uiRole', 'pageHeading')
    layout = QVBoxLayout(host)
    layout.setContentsMargins(0, 0, 0, 4)
    layout.setSpacing(2)
    title_label = text_label(title, 'pageTitle', False)
    layout.addWidget(title_label)
    if subtitle:
        layout.addWidget(text_label(subtitle, 'muted'))
    return host


def card(title='', subtitle='', role='card'):
    frame = QFrame()
    frame.setProperty('uiRole', role)
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(16, 14, 16, 16)
    layout.setSpacing(10)
    if title:
        layout.addWidget(text_label(title, 'sectionTitle', False))
    if subtitle:
        layout.addWidget(text_label(subtitle, 'muted'))
    return frame, layout


def banner(role='success'):
    frame = QFrame()
    frame.setProperty('uiRole', role + 'Banner')
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(13, 10, 13, 10)
    layout.setSpacing(6)
    return frame, layout


def scroll_page(parent=None):
    scroll = QScrollArea(parent)
    scroll.setObjectName('contentScroll')
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    host = QWidget()
    host.setProperty('uiRole', 'contentPage')
    layout = QVBoxLayout(host)
    layout.setContentsMargins(24, 22, 24, 28)
    layout.setSpacing(14)
    scroll.setWidget(host)
    return scroll, host, layout


def set_button_role(button, role):
    button.setProperty('uiRole', role)
    button.style().unpolish(button)
    button.style().polish(button)
    return button
