"""Optional TOTP enrollment UI. It never participates in Neptun login."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPoint, QRect, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QDialog, QFileDialog, QFrame, QGridLayout, QHBoxLayout,
    QLabel, QMessageBox, QPushButton, QProgressBar, QStackedWidget, QVBoxLayout, QWidget)

from totp import decode_totp_from_crop, decode_totp_from_image, generate_totp_preview
from totp.storage import TotpStorageError


SAFE_FAILURE = 'The QR code could not be read as a supported TOTP enrollment code.'


class DecodeWorker(QThread):
    completed = Signal(object)
    failed = Signal()

    def __init__(self, source, crop_rect=None, parent=None):
        super().__init__(parent)
        self.source = source
        self.crop_rect = crop_rect

    def run(self):
        try:
            decoder = decode_totp_from_image if self.crop_rect is None else decode_totp_from_crop
            result = decoder(self.source) if self.crop_rect is None else decoder(self.source, self.crop_rect)
            self.completed.emit(result)
        except Exception:
            self.failed.emit()
        finally:
            self.source = None
            self.crop_rect = None


class CropCanvas(QWidget):
    """A bounded rectangular selector mapped back to original image pixels."""
    selection_changed = Signal(bool)

    def __init__(self):
        super().__init__()
        self.setMinimumSize(480, 320)
        self._pixmap = QPixmap()
        self._start = self._end = None

    def set_image(self, path):
        self._pixmap = QPixmap(str(path))
        self.reset_selection()
        self.update()
        return not self._pixmap.isNull()

    def reset_selection(self):
        self._start = self._end = None
        self.selection_changed.emit(False)
        self.update()

    def _image_rect(self):
        if self._pixmap.isNull():
            return QRect()
        size = self._pixmap.size()
        size.scale(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
        return QRect((self.width() - size.width()) // 2, (self.height() - size.height()) // 2,
                     size.width(), size.height())

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), Qt.GlobalColor.white)
        target = self._image_rect()
        if not target.isNull():
            painter.drawPixmap(target, self._pixmap)
        if self._start is not None and self._end is not None:
            painter.setPen(QPen(Qt.GlobalColor.cyan, 3))
            painter.drawRect(QRect(self._start, self._end).normalized())

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._image_rect().contains(event.position().toPoint()):
            self._start = self._end = event.position().toPoint()
            self.selection_changed.emit(False)
            self.update()

    def mouseMoveEvent(self, event):
        if self._start is not None:
            point = event.position().toPoint()
            bounds = self._image_rect()
            self._end = QPoint(min(max(point.x(), bounds.left()), bounds.right()),
                               min(max(point.y(), bounds.top()), bounds.bottom()))
            self.update()

    def mouseReleaseEvent(self, event):
        if self._start is not None:
            self.mouseMoveEvent(event)
            rect = QRect(self._start, self._end).normalized()
            self.selection_changed.emit(rect.width() >= 8 and rect.height() >= 8)

    def crop_rect(self):
        chosen, shown = QRect(self._start, self._end).normalized(), self._image_rect()
        if chosen.width() < 8 or chosen.height() < 8 or shown.isNull():
            return None
        chosen = chosen.intersected(shown)
        sx, sy = self._pixmap.width() / shown.width(), self._pixmap.height() / shown.height()
        return (round((chosen.left() - shown.left()) * sx), round((chosen.top() - shown.top()) * sy),
                max(8, round(chosen.width() * sx)), max(8, round(chosen.height() * sy)))


class TotpEnrollmentDialog(QDialog):
    saved = Signal()

    def __init__(self, store, replacing=False, parent=None):
        super().__init__(parent)
        self.store = store
        self.replacing = replacing
        self._source = None
        self._config = None
        self._worker = None
        self._active = True
        self.setWindowTitle('Replace automatic TOTP' if replacing else 'Set up automatic TOTP')
        self.setModal(True)
        self.resize(680, 560)
        root = QVBoxLayout(self)
        title = QLabel(self.windowTitle())
        title.setProperty('uiRole', 'pageTitle')
        root.addWidget(title)
        self.pages = QStackedWidget()
        root.addWidget(self.pages, 1)

        select = QWidget()
        select_layout = QVBoxLayout(select)
        select_layout.addWidget(QLabel('Choose a screenshot or a photo of the QR code shown by Neptun.'))
        self.select_button = QPushButton('Select screenshot / photo')
        self.select_button.setProperty('uiRole', 'primary')
        self.select_button.clicked.connect(self.select_image)
        select_layout.addWidget(self.select_button)
        select_layout.addStretch()
        self.pages.addWidget(select)

        retry = QWidget()
        retry_layout = QVBoxLayout(retry)
        self.failure = QLabel(SAFE_FAILURE)
        self.failure.setWordWrap(True)
        retry_layout.addWidget(self.failure)
        retry_buttons = QHBoxLayout()
        self.another_button = QPushButton('Select another image')
        self.crop_button = QPushButton('Crop QR manually')
        self.another_button.clicked.connect(self.select_image)
        self.crop_button.clicked.connect(self.show_crop)
        retry_buttons.addWidget(self.another_button)
        retry_buttons.addWidget(self.crop_button)
        retry_layout.addLayout(retry_buttons)
        retry_layout.addStretch()
        self.pages.addWidget(retry)

        crop = QWidget()
        crop_layout = QVBoxLayout(crop)
        crop_layout.addWidget(QLabel('Drag a rectangle around the QR code, then try the selected area.'))
        self.crop_canvas = CropCanvas()
        crop_layout.addWidget(self.crop_canvas, 1)
        crop_actions = QHBoxLayout()
        self.reset_crop = QPushButton('Reset selection')
        self.try_crop = QPushButton('Try selected area')
        self.try_crop.setEnabled(False)
        self.reset_crop.clicked.connect(self.crop_canvas.reset_selection)
        self.crop_canvas.selection_changed.connect(self.try_crop.setEnabled)
        self.try_crop.clicked.connect(self.decode_crop)
        crop_actions.addWidget(self.reset_crop)
        crop_actions.addStretch()
        crop_actions.addWidget(self.try_crop)
        crop_layout.addLayout(crop_actions)
        self.pages.addWidget(crop)

        verify = QWidget()
        verify_layout = QVBoxLayout(verify)
        verify_layout.addWidget(QLabel('Compare this code with Microsoft Authenticator.'))
        metadata = QFrame()
        metadata.setProperty('uiRole', 'subtleCard')
        grid = QGridLayout(metadata)
        self.metadata_values = {}
        for row, key in enumerate(('Issuer', 'Account / label', 'Digits', 'Period', 'Algorithm')):
            grid.addWidget(QLabel(key), row, 0)
            value = QLabel('')
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            grid.addWidget(value, row, 1)
            self.metadata_values[key] = value
        verify_layout.addWidget(metadata)
        self.preview_code = QLabel('------')
        self.preview_code.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_code.setStyleSheet('font-size: 26pt; font-weight: 650; letter-spacing: 5px;')
        self.preview_code.setAccessibleName('Current verification code')
        verify_layout.addWidget(self.preview_code)
        self.countdown = QLabel('')
        self.countdown.setAlignment(Qt.AlignmentFlag.AlignCenter)
        verify_layout.addWidget(self.countdown)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        verify_layout.addWidget(self.progress)
        self.save_button = QPushButton('Codes match — save')
        self.save_button.setProperty('uiRole', 'primary')
        self.save_button.clicked.connect(self.save)
        verify_layout.addWidget(self.save_button)
        self.pages.addWidget(verify)

        self.busy = QLabel('Reading QR code…')
        self.busy.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.pages.addWidget(self.busy)
        cancel = QPushButton('Cancel')
        cancel.clicked.connect(self.reject)
        root.addWidget(cancel)
        self.timer = QTimer(self)
        self.timer.setInterval(500)
        self.timer.timeout.connect(self.refresh_preview)

    def select_image(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Select Neptun enrollment QR', '',
                                              'Images (*.png *.jpg *.jpeg)')
        if path:
            self._source = Path(path)
            self._start_decode()

    def _start_decode(self, crop_rect=None):
        if self._worker is not None and self._worker.isRunning():
            return
        self.pages.setCurrentWidget(self.busy)
        self._worker = DecodeWorker(self._source, crop_rect, self)
        self._worker.completed.connect(self._decode_finished)
        self._worker.failed.connect(self._decode_failed)
        self._worker.finished.connect(self._worker_finished)
        self._worker.start()

    def _worker_finished(self):
        if self._worker is not None:
            self._worker.deleteLater()
            self._worker = None

    def _decode_finished(self, result):
        if not self._active:
            return
        if not result.success:
            self._decode_failed()
            return
        self._config = result.config
        values = (self._config.issuer or 'Not provided', self._config.account or 'Not provided',
                  str(self._config.digits), f'{self._config.period} seconds', self._config.algorithm)
        for label, value in zip(self.metadata_values.values(), values):
            label.setText(value)
        self.pages.setCurrentIndex(3)
        self.refresh_preview()
        self.timer.start()

    def _decode_failed(self):
        if not self._active:
            return
        self.timer.stop()
        self._config = None
        self.pages.setCurrentIndex(1)

    def show_crop(self):
        if self._source is None or not self.crop_canvas.set_image(self._source):
            self._decode_failed()
            return
        self.pages.setCurrentIndex(2)

    def decode_crop(self):
        crop = self.crop_canvas.crop_rect()
        if crop is not None:
            self._start_decode(crop)

    def refresh_preview(self):
        if self._config is None:
            return
        try:
            preview = generate_totp_preview(self._config)
        except Exception:
            self._decode_failed()
            return
        self.preview_code.setText(preview.code)
        self.countdown.setText(f'{preview.seconds_remaining} seconds remaining')
        self.progress.setRange(0, self._config.period)
        self.progress.setValue(preview.seconds_remaining)
        safe = preview.seconds_remaining > 5
        self.save_button.setEnabled(safe)
        self.save_button.setToolTip('Wait for the next code before comparing.' if not safe else '')

    def save(self):
        if self._config is None or not self.save_button.isEnabled():
            return
        self.save_button.setEnabled(False)
        try:
            self.store.save(self._config)
        except TotpStorageError as error:
            QMessageBox.warning(self, 'Automatic TOTP', str(error))
            self.refresh_preview()
            return
        self.saved.emit()
        self.accept()

    def done(self, result):
        self._active = False
        self.timer.stop()
        self._source = None
        self._config = None
        self.crop_canvas.set_image('')
        super().done(result)
