from PySide6.QtWidgets import QWidget, QMainWindow, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QStackedWidget, QTabWidget, QButtonGroup, QMessageBox, QApplication
from PySide6.QtCore import QTimer, QEvent, Qt
from PySide6.QtGui import QAction

from companion.session_view import SessionView
from companion.plan_view import PlanView
from companion.register_view import RegisterView
from companion.browser_view import NeptunBrowser
from companion.moodle_view import MoodleBrowser
from companion.login import LoginOverlay


class MainWindow(QMainWindow):
    def __init__(self, connection_state=None):
        super().__init__()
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
        self.moodle_backend_status = QLabel('Moodle backend: disconnected')
        self.statusBar().addPermanentWidget(self.moodle_backend_status)
        self.setWindowTitle("Copilot · Neptun Companion")
        self.resize(1180, 780)
        self.setMinimumSize(700, 640)
        shell = QWidget()
        shell_layout = QVBoxLayout(shell)
        shell_layout.setContentsMargins(0, 0, 0, 0)
        # A compact sibling overlay: the surfaces keep the entire content area.
        self.navigation = QWidget(shell)
        self.navigation.setObjectName('surfaceNavigation')
        self.navigation.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.navigation.setStyleSheet('#surfaceNavigation { background: rgba(245, 248, 249, 240); border-radius: 8px; }')
        navigation = QHBoxLayout(self.navigation)
        navigation.setContentsMargins(6, 4, 6, 4)
        self.surface_buttons = {}
        self._surface_group = QButtonGroup(self)
        for name in ('Neptun', 'Moodle', 'Copilot'):
            button = QPushButton(name)
            button.setAccessibleName('Show ' + name + ' surface')
            button.setCheckable(True)
            button.setStyleSheet('QPushButton:checked { background: #276d80; color: white; }')
            self._surface_group.addButton(button)
            self.surface_buttons[name] = button
            navigation.addWidget(button)
        self.pages = QStackedWidget()
        shell_layout.addWidget(self.pages, 1)
        self.setCentralWidget(shell)
        self.neptun = NeptunBrowser()
        self.surface_buttons['Copilot'].setEnabled(False)
        self.pages.addWidget(self.neptun)
        self.moodle = MoodleBrowser()
        self.pages.addWidget(self.moodle)
        self.workspace = workspace = QWidget()
        layout = QVBoxLayout(workspace)
        layout.setContentsMargins(20, 16, 20, 20)
        header = QHBoxLayout()
        title = QLabel("Copilot")
        title.setObjectName("title")
        header.addWidget(title)
        header.addStretch()
        self.return_button = QPushButton("Return to Neptun")
        self.return_button.clicked.connect(lambda: self.pages.setCurrentWidget(self.neptun))
        header.addWidget(self.return_button)
        layout.addLayout(header)
        self.tabs = QTabWidget()
        self.tabs.addTab(SessionView(connection_state), "Keepalive")
        self.tabs.addTab(PlanView(), "Plan")
        self.tabs.addTab(RegisterView(), "Register")
        from companion.academic_view import AcademicView
        self.academic = AcademicView()
        self.tabs.addTab(self.academic, 'Academic')
        self.tabs.currentChanged.connect(lambda index: self.academic.activate() if index == 3 else None)
        from companion.materials_view import MaterialsView
        self.materials = MaterialsView()
        self.tabs.addTab(self.materials, 'Materials')
        self.tabs.currentChanged.connect(lambda index: self.materials.activate()
                                        if self.tabs.widget(index) is self.materials else None)
        layout.addWidget(self.tabs)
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
        shell.installEventFilter(self)

    def eventFilter(self, watched, event):
        if watched is self.centralWidget() and event.type() == QEvent.Type.Resize:
            self._position_navigation()
        return super().eventFilter(watched, event)

    def _position_navigation(self):
        self.navigation.adjustSize()
        self.navigation.move(max(0, (self.centralWidget().width() - self.navigation.width()) // 2), 6)
        self.navigation.raise_()

    def _surface_changed(self, index):
        name = ('Neptun', 'Moodle', 'Copilot')[index]
        self.surface_buttons[name].setChecked(True)
        self._position_navigation()

    def attach_login(self, coordinator):
        from companion.controller import SessionController
        if isinstance(coordinator.api, SessionController):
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
        coordinator.statuses_changed.connect(lambda neptun, api: self.statusBar().showMessage(f"Neptun: {neptun}    |    API agent: {api}"))

    def set_login_complete(self, success, message=""):
        self.surface_buttons['Copilot'].setEnabled(success or self._presets is not None and self._presets.preset is not None)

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
                                                       binding_source=self._academic_service)
            self.materials.bind(self._materials_service)
            self._materials_service.closed.connect(self.close)

    def _moodle_changed(self, state):
        label = 'connected' if state.connected else 'connecting' if state.busy else 'disconnected'
        self.moodle_backend_status.setText('Moodle backend: ' + label)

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
