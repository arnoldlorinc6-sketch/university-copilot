"""Materials is a sibling tab. This view handles sanitized DTOs and local files only."""
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QAction
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QComboBox,
                               QGroupBox, QListWidget, QListWidgetItem, QMessageBox, QLineEdit,
                               QFileDialog, QProgressBar, QScrollArea, QSizePolicy)


class MaterialsView(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.service = None
        self._edit_binding = None
        self._result = self._bundle = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.scroll_content = QWidget()
        self.scroll_content.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        layout = QVBoxLayout(self.scroll_content)
        self.scroll.setWidget(self.scroll_content)
        outer.addWidget(self.scroll)
        top = QHBoxLayout()
        self.terms, self.subjects, self.weeks, self.occurrences = (QComboBox() for _ in range(4))
        for combo in (self.terms, self.subjects, self.weeks, self.occurrences):
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(12)
        self.refresh = QPushButton('Load registered subjects')
        for label, widget in (('Term', self.terms), ('Subject', self.subjects)):
            top.addWidget(QLabel(label))
            top.addWidget(widget, 1)
        top.addWidget(self.refresh)
        layout.addLayout(top)
        row = QHBoxLayout()
        self.range_button = QPushButton('Load date ranges')
        row.addWidget(QLabel('Dates / topic'))
        row.addWidget(self.weeks, 1)
        row.addWidget(self.occurrences, 1)
        row.addWidget(self.range_button)
        layout.addLayout(row)
        self.binding = QLabel('Confirm Moodle bindings in Academic.')
        self.binding.setWordWrap(True)
        layout.addWidget(self.binding)
        self.change_link = QAction('Change linked Moodle course…', self)
        self.change_link.triggered.connect(self._edit_link)
        self.binding.addAction(self.change_link)
        self.binding.setContextMenuPolicy(Qt.ContextMenuPolicy.ActionsContextMenu)
        binding_row = QHBoxLayout()
        self.binding_candidates = QComboBox()
        self.binding_candidates.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.binding_candidates.setMinimumContentsLength(20)
        self.binding_confirm = QPushButton('Use this Moodle course')
        self.binding_reload = QPushButton('Reload Moodle courses')
        binding_row.addWidget(self.binding_candidates, 1)
        binding_row.addWidget(self.binding_confirm)
        binding_row.addWidget(self.binding_reload)
        layout.addLayout(binding_row)
        self.binding_confirm.clicked.connect(self._confirm_binding)
        self.binding_reload.clicked.connect(lambda: self.service.refresh_binding_courses() if self.service else None)
        self.binding_candidates.currentIndexChanged.connect(self._binding_buttons)
        for widget in (self.binding_candidates, self.binding_confirm, self.binding_reload):
            widget.hide()
        self.search_button = QPushButton('Search / refresh metadata')
        layout.addWidget(self.search_button)
        self.cards = {}
        cards = QHBoxLayout()
        for name in ('Slides', 'Recording'):
            box = QGroupBox(name)
            inner = QVBoxLayout(box)
            status, choice, evidence = QLabel('Not searched'), QComboBox(), QLabel()
            choice.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            choice.setMinimumContentsLength(16)
            evidence.setWordWrap(True)
            inner.addWidget(status)
            inner.addWidget(choice)
            inner.addWidget(evidence)
            self.cards[name.lower()] = status, choice, evidence
            choice.currentIndexChanged.connect(self._candidate_changed)
            cards.addWidget(box)
        layout.addLayout(cards)
        actions = QHBoxLayout()
        self.retrieve = QPushButton('Retrieve selected')
        self.cancel = QPushButton('Cancel')
        actions.addWidget(self.retrieve)
        actions.addWidget(self.cancel)
        layout.addLayout(actions)
        self.message = QLabel('Load registered subjects to begin.')
        self.message.setWordWrap(True)
        self.progress = QLabel()
        layout.addWidget(self.message)
        layout.addWidget(self.progress)
        self.outputs = QListWidget()
        layout.addWidget(self.outputs, 1)
        files = QHBoxLayout()
        self.open_button = QPushButton('Open')
        self.reveal_button = QPushButton('Reveal in folder')
        files.addWidget(self.open_button)
        files.addWidget(self.reveal_button)
        layout.addLayout(files)

        notes = QGroupBox('Lecture transcription / notes')
        notes_layout = QVBoxLayout(notes)
        pdf_row = QHBoxLayout()
        pdf_row.addWidget(QLabel('Slide PDF'))
        self.note_pdf = QLineEdit()
        self.note_pdf.setReadOnly(True)
        self.note_pdf_browse = QPushButton('Choose PDF...')
        pdf_row.addWidget(self.note_pdf, 1)
        pdf_row.addWidget(self.note_pdf_browse)
        notes_layout.addLayout(pdf_row)
        audio_row = QHBoxLayout()
        audio_row.addWidget(QLabel('Recordings'))
        self.note_audio = QListWidget()
        self.note_audio.setMaximumHeight(76)
        self.note_audio_browse = QPushButton('Choose audio...')
        audio_row.addWidget(self.note_audio, 1)
        audio_row.addWidget(self.note_audio_browse)
        notes_layout.addLayout(audio_row)
        note_actions = QHBoxLayout()
        self.note_reset = QPushButton('Reset to downloaded files')
        self.note_connect = QPushButton('Connect ChatGPT')
        self.note_run = QPushButton('Transcribe')
        self.note_open = QPushButton('Open annotated PDF')
        for widget in (self.note_reset, self.note_connect, self.note_run, self.note_open):
            note_actions.addWidget(widget)
        notes_layout.addLayout(note_actions)
        self.note_status = QLabel('Choose a PDF and one or more recordings.')
        self.note_status.setWordWrap(True)
        self.note_progress = QProgressBar()
        self.note_progress.setRange(0, 0)
        self.note_progress.hide()
        notes_layout.addWidget(self.note_status)
        notes_layout.addWidget(self.note_progress)
        layout.addWidget(notes)
        self.refresh.clicked.connect(lambda: self.service.refresh() if self.service else None)
        self.terms.currentIndexChanged.connect(self._term)
        self.subjects.currentIndexChanged.connect(self._subject)
        self.weeks.currentIndexChanged.connect(self._week)
        self.occurrences.currentIndexChanged.connect(self._occurrence)
        self.search_button.clicked.connect(lambda: self.service.search() if self.service else None)
        self.retrieve.clicked.connect(self._retrieve)
        self.cancel.clicked.connect(lambda: self.service.cancel() if self.service else None)
        self.range_button.clicked.connect(lambda: self.service.load_range(refresh=True) if self.service else None)
        self.open_button.clicked.connect(lambda: self._open(False))
        self.reveal_button.clicked.connect(lambda: self._open(True))
        self.outputs.currentRowChanged.connect(self._candidate_changed)
        self.note_pdf_browse.clicked.connect(self._choose_note_pdf)
        self.note_audio_browse.clicked.connect(self._choose_note_audio)
        self.note_reset.clicked.connect(lambda: self.service.lecture_notes.reset() if self.service else None)
        self.note_run.clicked.connect(lambda: self.service.lecture_notes.start() if self.service else None)
        self.note_connect.clicked.connect(lambda: self.service.lecture_notes.connect_chatgpt() if self.service else None)
        self.note_open.clicked.connect(self._open_note)
        self.render()

    def bind(self, service):
        self.service = service
        service.changed.connect(self.render)
        service.lecture_notes.changed.connect(self._render_notes)
        self.render()

    def activate(self):
        if self.service:
            self.service.activate()

    @staticmethod
    def _choices(combo, rows, selected):
        combo.blockSignals(True)
        combo.clear()
        for label, value in rows:
            combo.addItem(label, value)
        index = next((i for i in range(combo.count()) if combo.itemData(i) == selected), -1)
        combo.setCurrentIndex(index)
        combo.blockSignals(False)

    def render(self):
        s = self.service
        if s:
            self._choices(self.terms, [(label, label) for label, _ in s.terms], s.term)
            self._choices(self.subjects, [(x.display_name, x.neptun_subject_id) for x in s.subjects], s.selected_id)
            self._choices(self.weeks, [('Undated / topic materials', 'topic')] + [(label, (a, b)) for label, a, b in s.week_choices],
                          'topic' if s.undated else s.week)
            events = s.lecture_choices
            self._choices(self.occurrences, [('All lectures this week', '')] + [(
                f'{e.start_local:%a %b %d, %H:%M}–{e.end_local:%H:%M} · {e.course_type} {e.course_code}', e.source_event_id) for e in events], s.occurrence_id)
            self.occurrences.setVisible(bool(events) and not s.undated)
            phase, message = s.binding_display()
            self.binding.setText(message)
            editing = bool(s.selected and self._edit_binding == (s.term, s.selected_id))
            manual = phase == 'manual' or editing
            previous = self.binding_candidates.currentData()
            self._choices(self.binding_candidates, [('Choose a Moodle course…', None)] +
                          [(c.name, c.course_id) for c in s.binding_courses], previous)
            self.binding_candidates.setVisible(manual)
            self.binding_confirm.setVisible(manual)
            course_error = s.binding_course_status == 'error'
            self.binding_reload.setVisible(phase in ('error', 'manual') or course_error or editing)
            self.change_link.setEnabled(phase == 'linked')
            if s.interval:
                label = ('Browsing dates (Neptun export interval)' if s.interval.provenance == 'export_term_interval'
                         else 'Saved user-confirmed teaching range (fallback)')
                self.binding.setText(self.binding.text() + f' · {label}: {s.interval.start}–{s.interval.end}.')
            self.message.setText(s.message)
            self.progress.setText(s.progress)
            if self._result is not s.search_result:
                self._result = s.search_result
                for kind, (status, choice, evidence) in self.cards.items():
                    result = getattr(s.search_result, kind) if s.search_result else None
                    status.setText(result.status.replace('_', ' ').capitalize() if result else 'Not searched')
                    rows = [('Do not retrieve / choose a candidate', '')]
                    if result:
                        rows += [(c.title + ('' if c.supported else ' (unsupported)'), c.candidate_id) for c in result.candidates]
                    selected = result.candidates[0].candidate_id if result and result.status == 'found' else ''
                    self._choices(choice, rows, selected)
            if self._bundle is not s.bundle:
                self._bundle = s.bundle
                self.outputs.clear()
                if s.bundle:
                    artifacts = ([s.bundle.slide_artifact] if s.bundle.slide_artifact else []) + list(s.bundle.audio_artifacts)
                    for artifact in artifacts:
                        name = artifact.root_relative_path.rsplit('/', 1)[-1]
                        text = name + (f' · {artifact.duration / 60:.1f} min' if artifact.duration else '')
                        item = QListWidgetItem(text)
                        item.setData(Qt.ItemDataRole.UserRole, artifact)
                        self.outputs.addItem(item)
        busy = bool(s and s.busy)
        for widget in (self.terms, self.subjects, self.weeks, self.occurrences, self.refresh, self.range_button):
            widget.setEnabled(s is not None and not busy)
        self.search_button.setEnabled(bool(s and s.target() and not busy))
        self.cancel.setEnabled(busy)
        for _, choice, _ in self.cards.values():
            choice.setEnabled(not busy)
        self._candidate_changed()
        self._binding_buttons()
        self._render_notes()

    def _render_notes(self):
        controller = self.service.lecture_notes if self.service else None
        if controller is None:
            return
        selected = controller.inputs.selected
        self.note_pdf.setText(str(selected.pdf or ''))
        self.note_pdf.setToolTip(str(selected.pdf or ''))
        current = tuple(self.note_audio.item(i).toolTip() for i in range(self.note_audio.count()))
        wanted = tuple(str(path) for path in selected.audio)
        if current != wanted:
            self.note_audio.clear()
            for path in selected.audio:
                item = QListWidgetItem(path.name)
                item.setToolTip(str(path))
                self.note_audio.addItem(item)
        self.note_status.setText(controller.status +
            (f'\n{controller.output_path}' if controller.output_path else ''))
        self.note_progress.setVisible(controller.busy)
        for widget in (self.note_pdf_browse, self.note_audio_browse, self.note_reset, self.note_run):
            widget.setEnabled(not controller.busy)
        self.note_reset.setEnabled(not controller.busy and bool(
            controller.inputs.defaults.pdf or controller.inputs.defaults.audio))
        self.note_connect.setVisible(controller.auth_required)
        self.note_connect.setEnabled(not controller.busy)
        self.note_open.setEnabled(bool(controller.output_path and controller.output_path.is_file()))

    def _binding_buttons(self):
        s = self.service
        ready = bool(s and s.binding_course_status == 'complete')
        self.binding_confirm.setEnabled(bool(ready and not s.busy and s.selected and self.binding_candidates.currentData() is not None))
        self.binding_candidates.setEnabled(bool(s and not s.busy))
        self.binding_reload.setEnabled(bool(s and not s.busy))

    def _edit_link(self):
        if self.service and self.service.selected:
            self._edit_binding = (self.service.term, self.service.selected_id)
            self.render()

    def _confirm_binding(self):
        if self.service:
            self._edit_binding = None
            self.service.set_binding(self.binding_candidates.currentData())

    def _candidate_changed(self, *args):
        s = self.service
        any_selected = False
        for kind, (status, choice, evidence) in self.cards.items():
            result = getattr(s.search_result, kind) if s and s.search_result else None
            candidate = next((c for c in result.candidates if c.candidate_id == choice.currentData()), None) if result else None
            evidence.setText((candidate.owning_container + '\n' + candidate.match_reason + '\n' +
                              ', '.join(sorted({d for d, _ in candidate.date_evidence}))) if candidate else '')
            downloaded = bool(s and s.bundle and candidate and (
                (kind == 'slides' and s.bundle.slide_candidate_id == candidate.candidate_id and s.bundle.slide_artifact) or
                (kind == 'recording' and s.bundle.recording_candidate_id == candidate.candidate_id and s.bundle.audio_artifacts)))
            base = result.status.replace('_', ' ').capitalize() if result else 'Not searched'
            status.setText(base + (' · Already downloaded' if downloaded else ''))
            any_selected = any_selected or bool(candidate and candidate.supported)
        if s and not s.busy and s.search_result:
            s.inspect_local(self.cards['slides'][1].currentData() or '',
                            self.cards['recording'][1].currentData() or '')
        self.retrieve.setEnabled(bool(s and not s.busy and any_selected))
        self.open_button.setEnabled(self.outputs.currentItem() is not None)
        self.reveal_button.setEnabled(self.outputs.currentItem() is not None)

    def _term(self):
        if self.service:
            self.service.choose_term(self.terms.currentData())

    def _subject(self):
        if self.service:
            self.service.select(subject=self.subjects.currentData() or '')

    def _week(self):
        if self.service:
            value = self.weeks.currentData()
            self.service.select(week=None if value == 'topic' else value, undated=value == 'topic')

    def _occurrence(self):
        if self.service:
            self.service.select(occurrence=self.occurrences.currentData() or '')

    def _retrieve(self):
        if self.service:
            slide_id = self.cards['slides'][1].currentData() or ''
            recording_id = self.cards['recording'][1].currentData() or ''
            existing = self.service.downloaded_components(slide_id, recording_id)
            replace_existing = False
            if existing:
                names = ' and '.join('audio' if item == 'recording' else item for item in existing)
                answer = QMessageBox.question(
                    self, 'Materials already downloaded',
                    f'The selected {names} already exist locally. Download again and replace the existing files?',
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No |
                    QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.No)
                if answer == QMessageBox.StandardButton.Cancel:
                    return
                replace_existing = answer == QMessageBox.StandardButton.Yes
            self.service.retrieve(slide_id, recording_id, replace_existing=replace_existing)

    def _open(self, reveal):
        from materials.artifacts import ArtifactStore
        item = self.outputs.currentItem()
        if not item or not self.service:
            return
        artifact = item.data(Qt.ItemDataRole.UserRole)
        store = ArtifactStore(self.service.root)
        if not store.valid(artifact):
            QMessageBox.warning(self, 'Local material unavailable', 'The file is missing or changed. It has not been opened.')
            return
        path = store.owned(artifact.root_relative_path)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent if reveal else path)))

    def _choose_note_pdf(self):
        if not self.service:
            return
        path, _ = QFileDialog.getOpenFileName(self, 'Choose slide PDF', '', 'PDF files (*.pdf)')
        self.service.lecture_notes.choose_pdf(path)

    def _choose_note_audio(self):
        if not self.service:
            return
        paths, _ = QFileDialog.getOpenFileNames(
            self, 'Choose recording files', '',
            'Audio files (*.mp3 *.m4a *.wav *.flac *.ogg *.aac *.mp4)')
        self.service.lecture_notes.choose_audio(paths)

    def _open_note(self):
        if not self.service:
            return
        path = self.service.lecture_notes.output_path
        if path and path.is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
