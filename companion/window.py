from PySide6.QtWidgets import (QWidget, QMainWindow, QVBoxLayout, QHBoxLayout, QLabel,
    QPushButton, QStackedWidget, QTabWidget, QButtonGroup, QMessageBox, QApplication,
    QFrame)
from PySide6.QtCore import QTimer, QEvent, Qt
from PySide6.QtGui import QAction

from companion.session_view import SessionView
from companion.plan_view import PlanView
from companion.register_view import RegisterView
from companion.browser_view import NeptunBrowser
from companion.moodle_view import MoodleBrowser
from companion.login import LoginOverlay
from companion.ui_components import set_button_role
from companion.ai_availability import AIAvailability


class MainWindow(QMainWindow):
    def __init__(self, connection_state=None, ai_availability=None):
        super().__init__()
        self.ai_availability = ai_availability or AIAvailability.detect()
        self._keepalive = None
        self._moodle_controller = None
        self._assignment_dialog = None
        self._moodle_connection = None
        self._waiting_for_moodle_close = False
        self._presets = None
        self._academic_api = None
        self._academic_service = None
        self._materials_service = None
        self._preset_close_notified = False
        self._backend_dialog = None
        self._waiting_for_backend_close = False
        self.moodle_backend_status = QLabel('Moodle backend: disconnected')
        self.statusBar().addPermanentWidget(self.moodle_backend_status)
        self.setWindowTitle("Copilot · Neptun Companion")
        self.setWindowTitle("University Copilot")
        self.resize(1180, 780)
        self.setMinimumSize(700, 640)
        shell = QWidget()
        shell_layout = QVBoxLayout(shell)
        shell_layout.setContentsMargins(0, 0, 0, 0)
        shell_layout.setSpacing(0)
        self.header = QFrame()
        self.header.setObjectName('globalHeader')
        self.header.setStyleSheet('#globalHeader { background: #f9fbfc; border-bottom: 1px solid #abc3cc; }')
        header_layout = QHBoxLayout(self.header)
        header_layout.setContentsMargins(20, 10, 20, 10)
        brand = QLabel('University Copilot')
        brand.setStyleSheet('font-size: 14pt; font-weight: 650;')
        header_layout.addWidget(brand)
        header_layout.addStretch(1)
        self.navigation = QWidget(self.header)
        navigation = QHBoxLayout(self.navigation)
        navigation.setContentsMargins(0, 0, 0, 0)
        navigation.setSpacing(8)
        self.surface_buttons = {}
        self._surface_group = QButtonGroup(self)
        for name in ('Neptun', 'Moodle', 'Copilot'):
            button = QPushButton(name)
            button.setAccessibleName('Show ' + name + ' surface')
            button.setCheckable(True)
            self._surface_group.addButton(button)
            self.surface_buttons[name] = button
            navigation.addWidget(button)
        header_layout.addWidget(self.navigation)
        header_layout.addSpacing(12)
        self.neptun_ready = QLabel('Neptun offline')
        self.moodle_ready = QLabel('Moodle offline')
        for badge in (self.neptun_ready, self.moodle_ready):
            badge.setStyleSheet('background:#eef2f3;color:#526875;border:1px solid #b9cbd1;border-radius:12px;padding:5px 10px;')
            header_layout.addWidget(badge)
        self.backend_button = QPushButton('AI settings')
        self.backend_button.setToolTip('Optional ChatGPT and Copilot API connections, credits and paid fallback')
        self.backend_button.clicked.connect(self._show_backend_connection)
        header_layout.addWidget(self.backend_button)
        shell_layout.addWidget(self.header)
        self.pages = QStackedWidget()
        shell_layout.addWidget(self.pages, 1)
        self.setCentralWidget(shell)
        self.neptun = NeptunBrowser()
        self.surface_buttons['Copilot'].setEnabled(False)
        self.pages.addWidget(self.neptun)
        self.moodle = MoodleBrowser()
        self.pages.addWidget(self.moodle)
        self.workspace = workspace = QWidget()
        layout = QHBoxLayout(workspace)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.sidebar = QFrame()
        self.sidebar.setObjectName('copilotSidebar')
        self.sidebar.setStyleSheet('#copilotSidebar { background:#f8fafb; border-right:1px solid #abc3cc; }')
        self.sidebar.setFixedWidth(200)
        side = QVBoxLayout(self.sidebar)
        side.setContentsMargins(16, 16, 16, 16)
        side.setSpacing(6)
        self.sidebar_toggle = QPushButton('‹  Collapse sidebar')
        self.sidebar_toggle.setAccessibleName('Collapse Copilot sidebar')
        side.addWidget(self.sidebar_toggle)
        self.sidebar_caption = QLabel('COPILOT')
        self.sidebar_caption.setStyleSheet('color:#667985;font-size:8pt;font-weight:650;')
        side.addWidget(self.sidebar_caption)
        self.sidebar_buttons = []
        self._sidebar_group = QButtonGroup(self)
        self._sidebar_group.setExclusive(True)
        names = ('Keepalive', 'Plan', 'Register', 'Academic', 'Materials')
        for name in names:
            button = QPushButton(name)
            button.setCheckable(True)
            button.setAccessibleName('Open ' + name)
            button.setToolTip(name)
            set_button_role(button, 'sidebar')
            self._sidebar_group.addButton(button)
            self.sidebar_buttons.append(button)
            side.addWidget(button)
        side.addStretch(1)
        self.return_button = QPushButton("Return to Neptun")
        self.return_button.clicked.connect(lambda: self.pages.setCurrentWidget(self.neptun))
        side.addWidget(self.return_button)
        layout.addWidget(self.sidebar)
        self.tabs = QTabWidget()
        self.tabs.addTab(SessionView(connection_state), "Keepalive")
        self.tabs.addTab(PlanView(self.ai_availability), "Plan")
        self.tabs.addTab(RegisterView(), "Register")
        from companion.academic_view import AcademicView
        self.academic = AcademicView()
        self.tabs.addTab(self.academic, 'Academic')
        self.tabs.currentChanged.connect(lambda index: self.academic.activate() if index == 3 else None)
        from companion.materials_view import MaterialsView
        self.materials = MaterialsView(ai_availability=self.ai_availability)
        self.tabs.addTab(self.materials, 'Materials')
        self.tabs.currentChanged.connect(lambda index: self.materials.activate()
                                        if self.tabs.widget(index) is self.materials else None)
        self.tabs.tabBar().hide()
        self.tabs.setDocumentMode(True)
        self.tabs.setStyleSheet('QTabWidget::pane { border:0; }')
        layout.addWidget(self.tabs, 1)
        for index, button in enumerate(self.sidebar_buttons):
            button.clicked.connect(lambda checked=False, i=index: self.tabs.setCurrentIndex(i))
        self.tabs.currentChanged.connect(self._copilot_tab_changed)
        self.sidebar_toggle.clicked.connect(self._toggle_sidebar)
        self._sidebar_collapsed = False
        self._copilot_tab_changed(0)
        self.pages.addWidget(workspace)
        for name, surface in (('Neptun', self.neptun), ('Moodle', self.moodle), ('Copilot', workspace)):
            self.surface_buttons[name].clicked.connect(
                lambda checked=False, target=surface: self.pages.setCurrentWidget(target))
        self.pages.currentChanged.connect(self._surface_changed)
        self.assignment_action = QAction('Inspect Moodle assignments (read only)', self)
        self.assignment_action.setShortcut('Ctrl+Shift+M')
        self.assignment_action.triggered.connect(self._inspect_assignments)
        self.addAction(self.assignment_action)
        self.surface_buttons['Moodle'].addAction(self.assignment_action)
        self.surface_buttons['Moodle'].setContextMenuPolicy(Qt.ContextMenuPolicy.ActionsContextMenu)
        self.pages.setCurrentWidget(self.neptun)
        self._surface_changed(self.pages.currentIndex())

    def _toggle_sidebar(self):
        self._sidebar_collapsed = not self._sidebar_collapsed
        collapsed = self._sidebar_collapsed
        self.sidebar.setFixedWidth(64 if collapsed else 200)
        self.sidebar_toggle.setText('›' if collapsed else '‹  Collapse sidebar')
        self.sidebar_toggle.setAccessibleName(('Expand' if collapsed else 'Collapse') + ' Copilot sidebar')
        self.sidebar_caption.setVisible(not collapsed)
        self.return_button.setText('↩' if collapsed else 'Return to Neptun')
        self.return_button.setToolTip('Return to Neptun')
        short = ('K', 'P', 'R', 'A', 'M')
        names = ('Keepalive', 'Plan', 'Register', 'Academic', 'Materials')
        for index, button in enumerate(self.sidebar_buttons):
            button.setText(short[index] if collapsed else names[index])

    def _show_backend_connection(self):
        if self._backend_dialog is None:
            from companion.ai_dialog import AISettingsDialog
            self._backend_dialog = AISettingsDialog(self)
            self._backend_dialog.status_changed.connect(self._backend_status_changed)
            self._backend_status_changed('stored' if self._backend_dialog.test_button.isEnabled()
                                         else 'disconnected')
        self._backend_dialog.show()
        self._backend_dialog.raise_()
        self._backend_dialog.activateWindow()

    def _backend_status_changed(self, status):
        self.backend_button.setText('AI settings')
        self.ai_availability.refresh()
        self.tabs.widget(1).refresh_controls()
        if self._materials_service is not None:
            self._materials_service.lecture_notes.changed.emit()

    def _backend_operation_closed(self):
        if self._waiting_for_backend_close:
            self._waiting_for_backend_close = False
            QTimer.singleShot(0, self.close)

    def _copilot_tab_changed(self, index):
        if 0 <= index < len(self.sidebar_buttons):
            self.sidebar_buttons[index].setChecked(True)

    def _surface_changed(self, index):
        name = ('Neptun', 'Moodle', 'Copilot')[index]
        self.surface_buttons[name].setChecked(True)

    def attach_login(self, coordinator):
        from companion.controller import SessionController
        if isinstance(coordinator.api, SessionController):
            if self.neptun.browser is not None:
                from companion.mandatory_messages_ui import MandatoryMessagesUI
                self.neptun.mandatory_messages = MandatoryMessagesUI(
                    self.neptun, coordinator.api, coordinator.browser)
            self._academic_api = coordinator.api
            self._attach_academic()
        if hasattr(coordinator.api, "catalogue"):
            self.tabs.widget(2).bind(coordinator.api.catalogue)
        if hasattr(coordinator.api, 'registration'):
            self.tabs.widget(2).bind_registration(coordinator.api.registration)
        if hasattr(coordinator.api, 'planner'):
            self.tabs.widget(1).bind(coordinator.api.planner, self.tabs.widget(2).add_planned_subjects)
        self.login_overlay = LoginOverlay(coordinator, self.neptun)
        self.neptun.attach_login_overlay(self.login_overlay)
        coordinator.login_finished.connect(self.set_login_complete)
        coordinator.statuses_changed.connect(self._neptun_statuses_changed)

    def _neptun_statuses_changed(self, neptun, api):
        ready = neptun == 'authenticated' and api == 'authenticated'
        self.neptun_ready.setText('Neptun ready' if ready else 'Neptun ' + str(neptun))
        if ready:
            self.neptun_ready.setStyleSheet('background:#e4f7eb;color:#16733d;border:1px solid #69b283;border-radius:12px;padding:5px 10px;')
        self.statusBar().showMessage(f"Neptun: {neptun}    |    API agent: {api}")

    def set_login_complete(self, success, message=""):
        self.surface_buttons['Copilot'].setEnabled(success or self._presets is not None and self._presets.preset is not None)
        if success:
            self.neptun_ready.setText('Neptun ready')
            self.neptun_ready.setStyleSheet('background:#e4f7eb;color:#16733d;border:1px solid #69b283;border-radius:12px;padding:5px 10px;')

    def attach_presets(self, controller):
        self._presets = controller
        controller.attention_required.connect(self._preset_attention)
        controller.exit_requested.connect(self.close)
        controller.changed.connect(self._preset_status)

    def _preset_status(self):
        if self._presets.preset is not None or self._presets.phase == 'failed':
            # Status/cancellation remains accessible even before login succeeds.
            self.surface_buttons['Copilot'].setEnabled(True)

    def _preset_attention(self):
        self.pages.setCurrentWidget(self.neptun)
        if self.isMinimized():
            self.showNormal()
        self.raise_()
        self.activateWindow()
        QApplication.alert(self, 0)

    def attach_keepalive(self, controller):
        self._keepalive = controller
        self.tabs.widget(0).bind_keepalive(controller)

    def _inspect_assignments(self):
        if self._moodle_controller is None:
            return
        if self._assignment_dialog is None:
            from companion.moodle_assignments_view import MoodleAssignmentsDialog
            self._assignment_dialog = MoodleAssignmentsDialog(self._moodle_controller, self)
        self._assignment_dialog.show()
        self._assignment_dialog.raise_()
        self._assignment_dialog.activateWindow()

    def attach_moodle(self, controller, connection=None):
        self._moodle_controller = controller
        self._attach_academic()
        self._moodle_connection = connection
        if connection is None:
            self.moodle.bind_backend(controller)
            controller.changed.connect(self._moodle_changed)
            controller.closed.connect(self._moodle_closed)
            self._moodle_changed(controller.state)
        else:
            self.moodle.bind_connection(connection)
            connection.changed.connect(self._moodle_connection_changed)
            connection.closed.connect(self._moodle_closed)
            # Report manual action in the existing status indicators without
            # hiding Neptun's TOTP entry or changing the user's chosen surface.
            self._moodle_connection_changed(connection.state)

    def _moodle_connection_changed(self, state):
        self._set_moodle_badge(state.connected, 'connecting' if state.busy else 'attention')
        if state.connected:
            self.moodle_backend_status.setText('Moodle: connected')
        else:
            labels = {'connected': 'connected', 'signing_in': 'signing in', 'verifying': 'verifying',
                      'checking': 'checking', 'manual_required': 'manual action required',
                      'authentication_failed': 'failed', 'verification_failed': 'failed', 'failed': 'failed'}
            self.moodle_backend_status.setText('Moodle — Browser: ' + labels.get(state.browser, 'disconnected') +
                                               ' | Backend: ' + labels.get(state.backend, 'disconnected'))

    def _attach_academic(self):
        from companion.moodle_controller import MoodleSessionController
        if (self._academic_service is None and self._academic_api is not None
                and isinstance(self._moodle_controller, MoodleSessionController)):
            from academic.service import AcademicService
            self._academic_service = AcademicService(self._academic_api, self._moodle_controller, self)
            self.academic.bind(self._academic_service)
            from materials.service import MaterialsService
            self._materials_service = MaterialsService(self._academic_api, self._moodle_controller,
                                                       self._academic_service._store, self,
                                                       binding_source=self._academic_service,
                                                       ai_availability=self.ai_availability)
            self.materials.bind(self._materials_service)
            self._materials_service.closed.connect(self.close)

    def _moodle_changed(self, state):
        label = 'connected' if state.connected else 'connecting' if state.busy else 'disconnected'
        self.moodle_backend_status.setText('Moodle backend: ' + label)
        self._set_moodle_badge(state.connected, label)

    def _set_moodle_badge(self, connected, state='offline'):
        self.moodle_ready.setText('Moodle ready' if connected else 'Moodle ' + state)
        style = ('background:#e4f7eb;color:#16733d;border:1px solid #69b283;'
                 if connected else 'background:#eef2f3;color:#526875;border:1px solid #b9cbd1;')
        self.moodle_ready.setStyleSheet(style + 'border-radius:12px;padding:5px 10px;')

    def _moodle_closed(self):
        if self._waiting_for_moodle_close:
            self._waiting_for_moodle_close = False
            QTimer.singleShot(0, self.close)

    def update_connection(self, state):
        old = self.tabs.widget(0)
        current = self.tabs.currentIndex()
        self.tabs.removeTab(0)
        self.tabs.insertTab(0, SessionView(state, self._keepalive), "Keepalive")
        self.tabs.setCurrentIndex(current)
        old.deleteLater()

    def closeEvent(self, event):
        if self._backend_dialog is not None and self._backend_dialog.busy:
            if not self._waiting_for_backend_close:
                self._waiting_for_backend_close = True
                self._backend_dialog.operation_finished.connect(self._backend_operation_closed)
            event.ignore()
            return
        if self._materials_service is not None:
            self._materials_service.close()
            if self._materials_service._worker is not None:
                event.ignore()
                return
        if self._academic_service is not None:
            self._academic_service.close()
        registration = self.tabs.widget(2).registration_controller
        if self._presets is not None and self._presets.close_message and not self._preset_close_notified:
            self._preset_close_notified = True
            QMessageBox.information(self, 'Preset remains scheduled', self._presets.close_message)
        if registration is not None:
            registration.close()
        if self._presets is not None and self._presets.close_message and not self._preset_close_notified:
            # Closing while the task was being installed waits for its result.
            self._preset_close_notified = True
            QMessageBox.information(self, 'Preset remains scheduled', self._presets.close_message)
        moodle_shutdown = self._moodle_connection or self._moodle_controller
        if moodle_shutdown is not None:
            if moodle_shutdown.busy:
                # App-close must still stop Neptun keepalive while Moodle drains.
                if self._keepalive is not None:
                    self._keepalive.close()
                self._waiting_for_moodle_close = True
                moodle_shutdown.close()
                event.ignore()
                return
            moodle_shutdown.close()
        if self.tabs.widget(1).controller is not None:
            self.tabs.widget(1).controller.close()
        if self._keepalive is not None:
            self._keepalive.close()
        self.neptun.shutdown()
        self.moodle.shutdown()
        super().closeEvent(event)
