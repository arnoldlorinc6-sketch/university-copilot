STYLE = """
* { font-family: 'Segoe UI'; font-size: 10pt; color: #23313a; }
QMainWindow, QDialog, QWidget[uiRole="contentPage"] { background: #edf4f6; }
QToolTip { background: #263942; color: white; border: 0; padding: 5px; }
QLabel[uiRole="pageTitle"] { font-size: 20pt; font-weight: 650; color: #1e2c34; }
QLabel[uiRole="sectionTitle"] { font-size: 13pt; font-weight: 650; color: #22313a; }
QLabel[uiRole="muted"], QLabel#muted { color: #667985; font-size: 9pt; }
QLabel#title { font-size: 20pt; font-weight: 650; }

QFrame[uiRole="card"], QWidget[uiRole="card"], QFrame[uiRole="subtleCard"] {
    background: #ffffff; border: 1px solid #abc3cc; border-radius: 11px;
}
QFrame[uiRole="subtleCard"] { background: #f7fafb; }
QFrame[uiRole="successBanner"] { background: #e4f7eb; border: 1px solid #168648; border-radius: 10px; }
QLabel[uiRole="successBanner"] { background: #e4f7eb; color: #16733d; border: 1px solid #168648; border-radius: 8px; padding: 9px 12px; }
QLabel[uiRole="warningPill"] { background: #fff4dc; color: #9a6200; border: 1px solid #d29a34; border-radius: 10px; padding: 4px 9px; }
QFrame[uiRole="warningBanner"] { background: #fff4dc; border: 1px solid #b97708; border-radius: 10px; }
QFrame[uiRole="errorBanner"] { background: #fdebea; border: 1px solid #b73835; border-radius: 10px; }

QPushButton { background: #f7fafb; border: 1px solid #aac2cc; border-radius: 8px; padding: 8px 14px; min-height: 18px; }
QPushButton:hover { background: #e9f3f5; border-color: #6198a4; }
QPushButton:focus { border: 2px solid #258b96; padding: 7px 13px; }
QPushButton:disabled { color: #7b878d; background: #f0f3f4; border-color: #cbd6da; }
QPushButton[uiRole="primary"], QPushButton:checked { background: #268b95; color: white; border-color: #176d76; font-weight: 600; }
QPushButton[uiRole="primary"]:hover { background: #207c85; }
QPushButton[uiRole="danger"] { background: #fff0ef; color: #ad2f2c; border-color: #c43e3a; font-weight: 600; }
QPushButton[uiRole="quiet"] { background: transparent; border-color: transparent; }
QPushButton[uiRole="sidebar"] { text-align: left; background: transparent; border-color: transparent; padding: 9px 10px; }
QPushButton[uiRole="sidebar"]:checked { background: #dff1f2; color: #176b74; border: 1px solid #178a94; font-weight: 600; }

QLineEdit, QComboBox, QAbstractSpinBox, QDateTimeEdit, QTextBrowser, QListWidget, QTableWidget {
    background: white; border: 1px solid #90aeb9; border-radius: 8px; padding: 7px 9px; selection-background-color: #cce8eb;
}
QLineEdit:focus, QComboBox:focus, QAbstractSpinBox:focus, QDateTimeEdit:focus, QListWidget:focus, QTableWidget:focus { border: 2px solid #258b96; }
QComboBox::drop-down { border: 0; width: 26px; }
QListWidget::item { padding: 7px; border-radius: 7px; }
QListWidget::item:selected { background: #dff1f2; color: #23313a; }
QHeaderView::section { background: #edf4f6; padding: 7px; border: 0; border-bottom: 1px solid #b8cbd2; font-weight: 600; }
QTableWidget { gridline-color: #d5e0e4; }
QGroupBox { background: white; border: 1px solid #abc3cc; border-radius: 10px; margin-top: 12px; padding: 14px; font-weight: 600; }
QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 4px; }
QScrollArea#contentScroll { background: #edf4f6; border: 0; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: #7d9ca5; border-radius: 5px; min-height: 28px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QProgressBar { border: 1px solid #aac2cc; border-radius: 6px; background: white; text-align: center; }
QProgressBar::chunk { background: #268b95; border-radius: 5px; }
"""
