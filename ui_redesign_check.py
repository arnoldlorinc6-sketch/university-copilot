"""Focused offline structure checks for the approved native Qt redesign."""
import os
import unittest
from unittest.mock import patch

os.environ['QT_QPA_PLATFORM'] = 'offscreen'

from PySide6.QtWidgets import QApplication, QScrollArea
from companion.browser_view import QWebEngineView
from companion.window import MainWindow


class RedesignCheck(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def window(self):
        with patch.object(QWebEngineView, 'load'):
            window = MainWindow()
        self.addCleanup(window.close)
        window.set_login_complete(True)
        window.surface_buttons['Copilot'].click()
        window.show()
        self.app.processEvents()
        return window

    def test_navigation_and_compact_sidebar(self):
        window = self.window()
        window.tabs.setCurrentIndex(4)
        window.sidebar_toggle.click()
        self.assertEqual(window.sidebar.width(), 64)
        self.assertEqual(window.tabs.currentIndex(), 4)
        self.assertEqual([button.text() for button in window.sidebar_buttons], list('KPRAM'))
        window.sidebar_buttons[1].click()
        self.assertEqual(window.tabs.currentIndex(), 1)
        window.sidebar_toggle.click()
        self.assertEqual(window.sidebar.width(), 200)

    def test_dense_views_have_one_outer_scroll_area(self):
        window = self.window()
        window.tabs.setCurrentIndex(2)
        self.app.processEvents()
        register = window.tabs.widget(2)
        materials = window.tabs.widget(4)
        self.assertIsInstance(register.scroll, QScrollArea)
        self.assertTrue(register.scroll.widgetResizable())
        self.assertIs(register.scroll.widget(), register.scroll_content)
        self.assertIsInstance(materials.scroll, QScrollArea)
        self.assertTrue(materials.scroll.widgetResizable())

    def test_register_order_and_materials_selectors(self):
        window = self.window()
        window.tabs.setCurrentIndex(2)
        self.app.processEvents()
        register = window.tabs.widget(2)
        self.assertGreater(register.registration_panel.geometry().top(), register.splitter.geometry().top())
        materials = window.tabs.widget(4)
        self.assertEqual(materials.subjects.accessibleName(), 'Materials subject')
        self.assertEqual(materials.weeks.accessibleName(), 'Materials week')
        self.assertEqual(materials.occurrences.accessibleName(), 'Materials exact lecture')
        self.assertFalse(materials.occurrences.isEnabled())

    def test_plan_calendar_is_monday_to_friday(self):
        window = self.window()
        calendar = window.tabs.widget(1).calendar
        self.assertEqual(calendar.visible_days, ('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday'))
        self.assertIn('Monday through Friday', calendar.canvas.accessibleName())


if __name__ == '__main__':
    unittest.main()
