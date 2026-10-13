import ast
from pathlib import Path
import subprocess
import sys
import unittest


FORBIDDEN = {"companion", "academic", "materials", "moodle_acquisition", "neptun_api", "neptun_session", "PySide6"}


class BoundaryTest(unittest.TestCase):
    def test_package_has_no_application_imports(self):
        root = Path(__file__).resolve().parents[1]
        violations = []
        for path in root.glob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                names = []
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module:
                    names = [node.module]
                for name in names:
                    if name.split(".")[0] in FORBIDDEN:
                        violations.append((path.name, name))
        self.assertEqual(violations, [])

    def test_cli_help_runs_without_desktop_application(self):
        result = subprocess.run([sys.executable, "-m", "lecture_note_pipeline", "--help"],
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("lecture notes", result.stdout.lower())


if __name__ == "__main__":
    unittest.main()
