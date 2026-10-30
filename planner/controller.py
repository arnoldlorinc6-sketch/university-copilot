"""Qt owner of planning; model calls and Neptun reads run on a worker thread."""
import asyncio
from threading import Event
from PySide6.QtCore import QObject, QThread, Signal
from companion.subject_api import CatalogueError
from companion.ai import FeatureCapability
from planner.service import PlanningSession
from lecture_note_pipeline.errors import ReasoningProviderError, APIRateLimitError, StructuredOutputError
from companion.ai.execution import AIExecutionError


class PlanningWorker(QThread):
    def __init__(self, parent, session, operation, args, generation, cancelled):
        super().__init__(parent)
        self.session, self.operation, self.args = session, operation, args
        self.generation, self.cancelled = generation, cancelled
        self.answer = self.error = ''

    def run(self):
        try:
            if self.operation == 'terms':
                self.session.list_terms()
                self.answer = 'Choose the academic term, recommended semester and group.'
            elif self.operation == 'context':
                result = self.session.confirm_context(*self.args)
                self.answer = f"Context confirmed. {len(result['subjects'])} live mandatory subjects returned. Course details load when needed."
                if result.get('notices'):
                    self.answer += '\n' + '\n'.join(f"{n['title']}: {n['requirement_type']} (not a mandatory selection)."
                                                    for n in result['notices'])
            else:
                message = self.args[0]
                self.answer = self.session.prepare_message(message)
                if self.answer:
                    self.session.history.extend([{'role': 'user', 'content': message},
                        {'role': 'assistant', 'content': self.answer}])
                else:
                    from planner.runtime import run_chat
                    self.answer = asyncio.run(run_chat(self.session, message, self.cancelled))
        except asyncio.CancelledError:
            self.error = 'Planning cancelled.'
        except CatalogueError as error:
            self.error = str(error)
        except AIExecutionError as error:
            self.error = str(error)
        except (ReasoningProviderError, APIRateLimitError, StructuredOutputError) as error:
            from lecture_note_pipeline.providers import classify_failure
            self.error = 'ChatGPT planning unavailable (' + classify_failure(error).value + '). No plan was saved.'
        except ValueError as error:
            self.error = str(error) if self.operation == 'context' else 'Planning could not complete. Check confirmed context and AI settings, then try again.'
        except ImportError:
            self.error = 'Planning dependencies are missing. Install this project’s requirements.txt.'
        except Exception:
            self.error = 'Planning service unavailable. Check OpenAI configuration/network and Neptun login; no plan was saved.'


class PlanningController(QObject):
    changed = Signal()
    replied = Signal(str)
    reset_view = Signal()

    def __init__(self, owner, ai_availability=None):
        super().__init__(owner)
        if ai_availability is None:
            from companion.ai_availability import AIAvailability
            ai_availability = AIAvailability.detect()
        self.owner = owner
        self.ai_availability = ai_availability
        self.session = None
        self._worker = None
        self._generation = 0
        self._cancelled = Event()
        self.queue_sink = None

    @property
    def busy(self):
        return self._worker is not None

    def request(self, operation, *args):
        if self.busy or operation not in ('terms', 'context', 'chat'):
            return
        if (operation == 'chat' and not
                self.ai_availability.feature_available(FeatureCapability.PLAN_ASSISTANT)):
            self.replied.emit('AI connection required. Connect ChatGPT in AI settings to use Plan. '
                              'Copilot API planning is not supported yet.')
            self.changed.emit()
            return
        if not self.owner.authenticated:
            self.replied.emit('Sign in through Copilot before planning with live subjects.')
            return
        self._cancelled = Event()
        if self.session is None:
            self.session = PlanningSession(self.owner.session_access, self._cancelled)
        else:
            self.session.reader._cancelled = self._cancelled
        self.session.revoke()
        self._worker = PlanningWorker(self, self.session, operation, args, self._generation, self._cancelled)
        self._worker.finished.connect(self._finished)
        self._worker.start()
        self.changed.emit()

    def _finished(self):
        if self._worker is None:
            return
        worker, self._worker = self._worker, None
        worker.deleteLater()
        if worker.generation == self._generation:
            if worker.cancelled.is_set() or worker.error:
                self.session.evaluation = None
                self.session.revoke()
            self.replied.emit('Planning cancelled.' if worker.cancelled.is_set() else worker.error or worker.answer)
        self.changed.emit()

    def cancel(self):
        self._cancelled.set()
        if self.session:
            self.session.revoke()
        self.changed.emit()

    def invalidate(self):
        self._generation += 1
        self.cancel()
        self.session = None
        self.reset_view.emit()

    def approve(self, reference):
        if self.busy or not self.owner.authenticated or not self.session:
            raise ValueError('Wait for planning to finish with an authenticated session.')
        self.session.approve(reference)
        self.changed.emit()

    def save(self):
        if self.busy or not self.owner.authenticated or not self.session or self.queue_sink is None:
            raise ValueError('The local Register queue is unavailable.')
        payload = self.session.queue_payload()
        self.queue_sink(payload)
        self.session.revoke()
        self.changed.emit()
        self.replied.emit('Approved new courses saved to the local Register queue. Nothing was submitted to Neptun.')

    def close(self):
        self.invalidate()
        if self._worker:
            self._worker.wait()
            self._worker.finished.disconnect(self._finished)
            self._finished()
