"""Offline check for the temporary pilot connection dialog and local lifecycle."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from companion.backend_dialog import BackendConnectionDialog


class MemoryStore:
    def __init__(self):
        self.value = None
    def load(self): return self.value
    def save(self, value): self.value = value
    def delete(self): self.value = None


def main():
    app = QApplication.instance() or QApplication([])
    store = MemoryStore()
    dialog = BackendConnectionDialog(store=store)
    assert not dialog.test_button.isEnabled()
    dialog._succeeded("activate", {
        "device_token": "local-fixture-token-" + "x" * 32,
        "user": {"id": "fixture-user", "display_name": "Fixture Pilot"},
    })
    dialog._refresh_local_state(update_message=False)
    assert dialog.test_button.isEnabled()
    assert "Fixture Pilot" in dialog.status.text()
    dialog.disconnect()
    assert store.value is None
    assert not dialog.test_button.isEnabled()
    dialog.close()
    app.processEvents()
    print("Phase 3 pilot connection UI check passed.")


if __name__ == "__main__":
    main()
