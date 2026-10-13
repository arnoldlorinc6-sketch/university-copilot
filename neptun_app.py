"""Independent API and normal embedded-browser login using one entered code."""
import sys
import argparse

from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QTimer

from companion.controller import SessionController
from companion.window import MainWindow
from companion.style import STYLE
from companion.browser_login import BrowserLoginService
from companion.login_coordinator import LoginCoordinator
from companion.browser_keepalive import BrowserKeepalive
from companion.moodle_controller import MoodleSessionController
from companion.moodle_browser_login import MoodleBrowserLoginCoordinator
from companion.moodle_connect import MoodleConnectCoordinator


def start_authentication(neptun, moodle):
    """Start independent asynchronous logins without waiting for either result."""
    neptun.prepare()
    moodle.connect_moodle()


def launch_options(argv=None):
    parser = argparse.ArgumentParser(description='University Copilot')
    parser.add_argument('--resume-registration-preset', metavar='PRESET_ID')
    return parser.parse_args(argv)


def main(argv=None):
    options = launch_options(argv)
    app = QApplication(sys.argv)
    app.setApplicationName("Copilot")
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    controller = SessionController(app)
    preset_controller = controller.enable_registration_presets()
    # The visible host and browser exist before any login preparation starts.
    window = MainWindow()
    moodle_controller = MoodleSessionController(app)
    moodle_page = window.moodle.browser.page() if window.moodle.browser is not None else None
    moodle_browser_login = MoodleBrowserLoginCoordinator(moodle_page, app)
    moodle_connection = MoodleConnectCoordinator(moodle_controller, moodle_browser_login, app)
    window.attach_moodle(moodle_controller, moodle_connection)
    page = window.neptun.browser.page() if window.neptun.browser is not None else None
    browser_login = BrowserLoginService(page, app, reset_page=window.neptun.fresh_page)
    coordinator = LoginCoordinator(controller, browser_login, app)
    browser_refresh = BrowserKeepalive(lambda: browser_login.page, controller)
    window.attach_keepalive(controller.attach_keepalive(browser_refresh))
    app.aboutToQuit.connect(coordinator.close)
    app.aboutToQuit.connect(moodle_connection.finish_shutdown)
    coordinator.login_finished.connect(window.neptun.show_login_result)
    coordinator.manual_required.connect(lambda message: window.neptun.show_login_result(False, message))
    controller.login_finished.connect(lambda success, message: window.update_connection(controller.state))
    window.attach_login(coordinator)
    preset_controller.bind_login(coordinator)
    window.attach_presets(preset_controller)
    window.show()
    def startup():
        preset_controller.restore(options.resume_registration_preset)
        start_authentication(coordinator, moodle_connection)
    QTimer.singleShot(0, startup)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
