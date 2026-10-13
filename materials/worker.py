"""Worker lifetime belongs to MoodleSessionController, like its other readers."""
from threading import Event
from PySide6.QtCore import QThread, Signal
from .models import SearchResult, LectureBundle


class MaterialsWorker(QThread):
    progress = Signal(str, float)

    def __init__(self, owner, generation, client, ticket, target, selected, sources, root, replace_existing=False):
        super().__init__(owner)
        self.generation, self.client, self.request_id = generation, client, ticket
        self.target, self.selected, self.sources, self.root = target, selected, dict(sources), root
        self.replace_existing = replace_existing
        self.cancelled = Event()
        self.operation = 'materials_search' if selected is None else 'materials_acquire'
        self.result = SearchResult(status='failed', diagnostics=('read_failed',))

    def run(self):
        try:
            if self.selected is None:
                from .discovery import Discovery
                reader = Discovery(self.client, self.cancelled.is_set)
                self.result = reader.search(self.target)
                self.sources = reader.sources
            else:
                from .acquisition import acquire
                self.result = acquire(self.client, self.target, self.selected, self.sources,
                                      self.cancelled.is_set, self.progress.emit, self.root,
                                      self.replace_existing)
        except Exception:
            self.result = (SearchResult(status='failed', diagnostics=('read_failed',)) if self.selected is None else
                           LectureBundle(self.target, status='failed', diagnostics=('filesystem_failed',)))
