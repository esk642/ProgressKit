"""Explicit progress ownership and lifecycle; convenience iteration uses Task."""
from contextlib import contextmanager
import copy
import logging
import os
import sys
import threading
import time
import uuid
from .errors import ClosedProgressError, InvalidProgressError, OwnershipError, PlanMismatchError, ProgressIOError
from .state import (UNSET, TERMINAL, TaskSpec, TaskState, TaskSnapshot, ProgressSnapshot,
                    number, identifier, values, error_record, utcnow, summarize, outcome)
from .style import resolve_style, Estimation, Style
from .layout import BarRow, TaskRow, SummaryRow, TextRow, rows_to_dict, rows_from_dict
from .render import Renderer
from .shared import FileStore, read_plan, read_snapshot, owner_identity, owner_alive, mark_orphans, settle_run

class Task:
    def __init__(self, progress, task_id): self._progress, self.id = progress, task_id
    def start(self): self._progress._apply(self.id, 'start')
    def update(self, *, current=UNSET, total=UNSET, fields=UNSET, metrics=UNSET, eta_seconds=UNSET):
        self._progress._apply(self.id, 'update', current=current, total=total, fields=fields, metrics=metrics, eta_seconds=eta_seconds)
    def advance(self, amount=1, *, fields=UNSET, metrics=UNSET):
        self._progress._apply(self.id, 'advance', amount=amount, fields=fields, metrics=metrics)
    def phase(self, name, *, total=None, current=0, unit=None, total_kind='exact', fields=None):
        self._progress._apply(self.id, 'phase', name=name, total=total, current=current, unit=unit, total_kind=total_kind, fields=fields)
    def restore(self, *, current, phase=None, total=UNSET, unit=UNSET, total_kind=UNSET, fields=UNSET, status='running', reused=False):
        self._progress._apply(self.id, 'restore', current=current, phase=phase, total=total, unit=unit, total_kind=total_kind, fields=fields, status=status, reused=reused)
    def complete(self, *, reason=None): self._progress._apply(self.id, 'completed', reason=reason)
    def reuse(self, *, reason='saved_result'): self._progress._apply(self.id, 'reuse', reason=reason)
    def fail(self, error): self._progress._apply(self.id, 'failed', error=error_record(error))
    def interrupt(self, *, reason='interrupted'): self._progress._apply(self.id, 'interrupted', reason=reason)
    def defer(self, *, reason): self._progress._apply(self.id, 'deferred', reason=identifier(reason, 'reason'))
    def snapshot(self): return self._progress._task_snapshot(self.id)
    @contextmanager
    def scope(self):
        self.start()
        try: yield self
        except BaseException as exc:
            try:
                if self.snapshot().status in TERMINAL: self._progress._record_exception(exc)
                elif isinstance(exc, (KeyboardInterrupt, SystemExit)): self.interrupt(reason=type(exc).__name__)
                else: self.fail(exc)
            except BaseException as cleanup: _secondary(exc, cleanup)
            raise
    def track(self, iterable, *, total=None): return TrackedIterator(iterable, self, total=total)

def _secondary(original, cleanup):
    message = f'progress cleanup also failed: {cleanup!r}'
    if hasattr(original, 'add_note'): original.add_note(message)
    try: sys.stderr.write(message + '\n')
    except Exception: pass

def _auto_backend(stream):
    return 'terminal' if getattr(stream, 'isatty', lambda: False)() and os.environ.get('TERM') != 'dumb' else 'plain'

class Progress:
    def __init__(self, *, tasks=None, rows=None, output=None, stream=None, backend='auto', mode='auto', style=None,
                 estimation=None, interval=2., run_id=None, resume=False, log_events: bool = True,
                 log_format='standard', wrap_logs=True):
        number(interval, 'interval', positive=True)
        if type(log_events) is not bool: raise InvalidProgressError('log_events must be bool')
        if log_format not in ('standard', 'compact'): raise InvalidProgressError('invalid log_format')
        if type(wrap_logs) is not bool: raise InvalidProgressError('wrap_logs must be bool')
        if backend not in ('auto', 'terminal', 'plain', 'file', 'null'): raise InvalidProgressError('invalid backend')
        if mode not in ('auto', 'line', 'panel'): raise InvalidProgressError('invalid mode')
        if output is not None and backend not in ('auto', 'file'): raise InvalidProgressError('output requires auto/file backend')
        if backend == 'file' and output is None: raise InvalidProgressError('file backend requires output')
        if backend == 'null' and stream is not None: raise InvalidProgressError('null cannot accept stream')
        if resume and output is None: raise InvalidProgressError('resume requires output')
        self.style, self.estimation = resolve_style(style), estimation or Estimation()
        if not isinstance(self.estimation, Estimation): raise InvalidProgressError('estimation must be Estimation')
        self.interval, self.output, self.stream, self.mode = interval, output, stream, mode
        self.backend = ('file' if output is not None else _auto_backend(stream or sys.stderr)) if backend == 'auto' else backend
        self.run_id = identifier(run_id, 'run_id') if run_id is not None else uuid.uuid4().hex
        self.resume = resume
        self.log_events = log_events
        self.log_format, self.wrap_logs = log_format, wrap_logs
        self._explicit_tasks, self._explicit_rows, self._explicit_run_id, self._explicit_style = tasks is not None, rows is not None, run_id is not None, style is not None
        self._sealed = tasks is not None
        self._states = {}
        self._local_claimed = set()
        for spec in tasks or ():
            if not isinstance(spec, TaskSpec): raise InvalidProgressError('tasks must contain TaskSpec')
            self._register(spec)
        self.rows = tuple(rows) if rows is not None else (TaskRow(next(iter(self._states))),) if len(self._states) == 1 and tasks is not None else (SummaryRow(),)
        self._validate_rows()
        self._lock, self._output_lock = threading.RLock(), threading.RLock()
        self._started = self._closed = False
        self._stop = threading.Event(); self._thread = None
        self._renderers = []; self._store = None; self._error = None; self._transport = None
        self._revision = 0; self._text = {}; self._logs = []
        self._shared = False; self._producer = 'root'; self._last_frame = 0.
        self._run = dict(attempt=1, status='pending', closed=False, successful=False, reason=None, error=None)
        self._producers = {'root': self._new_producer()}
    @staticmethod
    def _new_producer():
        return dict(attempt=1, status='pending', closed=False, owner=None, updated_at=utcnow(), reason=None, error=None, last_frame_at=0.)
    def _validate_rows(self):
        if not self.rows: raise InvalidProgressError('at least one row is required')
        rows_to_dict(self.rows)
        if self.mode == 'line' and len(self.rows) != 1: raise InvalidProgressError('line mode requires one row')
        ids = set()
        for row in self.rows:
            if isinstance(row, (TaskRow, BarRow)) and row.task_id not in self._states: raise InvalidProgressError(f'unknown task {row.task_id}')
            row_id = getattr(row, 'row_id', None)
            if row_id is not None:
                if row_id in ids: raise InvalidProgressError('duplicate row id')
                ids.add(row_id)
    def _register(self, spec):
        if spec.id in self._states: raise InvalidProgressError(f'duplicate task {spec.id}')
        self._states[spec.id] = TaskState(spec, len(self._states) + 1, self.estimation)
    def add_task(self, task_id, *, label=None, total=None, unit='item', current=0, total_kind='exact', producer=None):
        with self._lock:
            if self._closed: raise ClosedProgressError('progress closed')
            if self._sealed: raise InvalidProgressError('plan is sealed')
            number(current, 'current')
            spec = TaskSpec(task_id, label, total, unit, total_kind, producer)
            TaskState._counts(current, total, total_kind)
            self._register(spec); self._states[task_id].data['current'] = current
        if self._started: self._save_plan(); self.refresh()
        return self.task(task_id)
    def seal_plan(self):
        with self._lock:
            if self._closed: raise ClosedProgressError('progress closed')
            self._sealed = True
        if self._started: self._save_plan(); self.refresh()
    def task(self, task_id):
        if task_id not in self._states: raise InvalidProgressError(f'unknown task {task_id!r}')
        return Task(self, task_id)
    def _plan(self):
        return dict(schema=1, run_id=self.run_id, mode='shared' if self._shared else 'single', initialized=True,
                    plan_sealed=self._sealed, tasks=[s.spec.to_dict() for s in self._states.values()], rows=rows_to_dict(self.rows),
                    style=self.style.to_dict(), estimation=self.estimation.to_dict(), interval=self.interval,
                    expected_producers=list(self._producers), log_events=self.log_events,
                    log_format=self.log_format, wrap_logs=self.wrap_logs)
    def _save_plan(self):
        if self._store:
            import json
            with self._store.locked():
                partial = self._store.path / 'plan.partial'
                try:
                    with partial.open('w', encoding='utf-8') as stream: json.dump(self._plan(), stream, ensure_ascii=False, allow_nan=False)
                    os.replace(partial, self._store.path / 'plan.json')
                finally: partial.unlink(missing_ok=True)
    def _check(self):
        if self._closed: raise ClosedProgressError('progress closed')
        if not self._started: raise InvalidProgressError('call start or enter the context first')
        if self._error: raise self._error
    def _load(self, plan, data, *, resume=False):
        if self._explicit_tasks and [s.spec.to_dict() for s in self._states.values()] != plan['tasks']: raise PlanMismatchError('task definitions differ')
        if self._explicit_rows and rows_to_dict(self.rows) != plan['rows']: raise PlanMismatchError('rows differ')
        if self._explicit_run_id and self.run_id != plan['run_id']: raise PlanMismatchError('run_id differs')
        self.run_id, self._sealed = plan['run_id'], plan['plan_sealed']
        self.rows = tuple(rows_from_dict(plan['rows']))
        if not self._explicit_style: self.style = Style(**plan['style'])
        self.estimation = Estimation(**plan['estimation']); self.interval = plan['interval']
        if self._shared:
            self.log_events = plan.get('log_events', True)
            self.log_format = plan.get('log_format', 'standard')
            self.wrap_logs = plan.get('wrap_logs', True)
        self._states = {}
        for item in plan['tasks']:
            spec = TaskSpec(**item); self._register(spec); self._states[spec.id].load(data['tasks'][spec.id])
        self._run, self._producers, self._text, self._revision = copy.deepcopy(data['run']), copy.deepcopy(data['producers']), copy.deepcopy(data['text']), data['revision']
        if resume:
            producer = self._producers[self._producer]
            if not producer['closed'] and owner_alive(producer['owner']): raise OwnershipError('producer is still alive')
            for state in self._states.values():
                if not self._shared or state.data['producer'] == self._producer:
                    state.data.update(status='interrupted', reason='awaiting_restore', reused=False, owner=None)
            self._run.update(attempt=self._run['attempt'] + 1, status='running', closed=False, successful=False, reason=None, error=None)
            producer.update(attempt=producer.get('attempt', 1) + 1, status='running', closed=False, reason=None, error=None)
    def start(self):
        if self._closed: raise ClosedProgressError('progress closed')
        if self._started: return self
        try:
            if self.output is not None:
                self._store = FileStore(self.output, shared=self._shared, producer=self._producer); self._store.open()
                if self.resume or self._shared:
                    with self._store.locked():
                        plan, data = read_plan(self.output), mark_orphans(read_snapshot(self.output))
                        if (plan['mode'] == 'shared') != self._shared: raise PlanMismatchError('use join for a shared plan')
                        if self._shared and self._producer not in data['producers']: raise OwnershipError('producer not assigned in plan')
                        producer = data['producers'][self._producer]
                        if producer['owner'] is not None and not self.resume: raise OwnershipError('producer previously started; use resume')
                        self._load(plan, data, resume=self.resume)
                        self._producers[self._producer].update(status='running', closed=False, owner=owner_identity(self._producers[self._producer]['attempt']), updated_at=utcnow())
                        data = self._snapshot_dict(); self._store._replace(data)
                    self._store.open_streams()
                else:
                    self._producers['root'].update(status='running', owner=owner_identity())
                    self._run['status'] = 'running'
                    self._store.initialize(self._plan(), self._snapshot_dict())
                self._renderers.append(Renderer(self._store.progress, style=self.style, backend='terminal', mode=self.mode, terminal_size=False, wrap_logs=self.wrap_logs))
                if self.stream is not None: self._renderers.append(Renderer(self.stream, style=self.style, backend=_auto_backend(self.stream), mode=self.mode, wrap_logs=self.wrap_logs))
            elif self.backend != 'null':
                self._renderers.append(Renderer(self.stream or sys.stderr, style=self.style, backend=self.backend, mode=self.mode, wrap_logs=self.wrap_logs))
            self._started = True
            self._run.update(status='running', closed=False)
            self._producers[self._producer].update(status='running', owner=owner_identity(self._producers[self._producer]['attempt']))
            self._emit(force=True)
            if self.backend != 'null':
                self._thread = threading.Thread(target=self._manage, name=f'progresskit-{self.run_id[:8]}', daemon=True); self._thread.start()
            return self
        except BaseException:
            self._stop.set()
            if self._store: self._store.close()
            raise
    def _manage(self):
        try:
            while not self._stop.wait(.02 if self._transport else min(self.interval, .1)):
                if self._transport: self._transport.drain()
                if time.monotonic() - self._last_frame >= self.interval: self._emit(force=False)
        except BaseException as exc:
            self._error = exc if isinstance(exc, (ProgressIOError, InvalidProgressError)) else ProgressIOError(str(exc))
            self._error.__cause__ = exc
            self._run.update(status='failed', successful=False, error=error_record(exc))
            if self._transport: self._transport.failed(self._error)
    def _apply(self, task_id, kind, **kw):
        self._check()
        with self._lock:
            state = self._states[task_id]
            producer = state.data['producer']
            if self._shared and producer != self._producer: raise OwnershipError('task belongs to another producer')
            if self._transport and task_id in self._transport.claimed: raise OwnershipError('task belongs to child reporter')
            if state.data['owner'] is not None and state.data['owner'] != self._producers[self._producer]['owner']: raise OwnershipError('task owned by another producer')
            changed = state.apply(kind, **kw)
            state.data.update(producer=producer or self._producer, owner=self._producers[self._producer]['owner'])
            self._local_claimed.add(task_id)
            if self.log_events and changed and kind not in ('update', 'advance'):
                self._logs.append(f'{utcnow()} task={task_id} attempt={state.data["attempt"]} {kind}' + ('\n' + kw['error']['traceback'] if kw.get('error') else ''))
        if changed and kind not in ('update', 'advance'): self._emit(force=True)
    def _task_snapshot(self, task_id):
        with self._lock: return TaskSnapshot(self._states[task_id].snapshot())
    def _snapshot_dict(self):
        tasks = {key: state.snapshot() for key, state in self._states.items()}
        return dict(schema=1, run_id=self.run_id, revision=self._revision, updated_at=utcnow(), plan_sealed=self._sealed,
                    run=copy.deepcopy(self._run), summary=summarize(tasks, self._sealed, self._run['successful']), tasks=tasks,
                    producers=copy.deepcopy(self._producers), text=copy.deepcopy(self._text), interval=self.interval)
    def snapshot(self):
        with self._lock: return ProgressSnapshot(self._snapshot_dict())
    def _emit(self, *, force, final=False):
        if self.backend == 'null':
            with self._lock: self._logs.clear()
            return
        with self._output_lock:
            with self._lock: data, logs = self._snapshot_dict(), self._logs[:]; self._logs.clear()
            try:
                if self._store:
                    data = self._store.write(data, self._renderers[0], self.rows, logs=logs, final=final, force=force)
                    with self._lock:
                        self._revision = data['revision']
                        if self._shared:
                            for key, record in data['tasks'].items():
                                if record['producer'] != self._producer: self._states[key].load(record)
                            for key, record in data['producers'].items():
                                if key != self._producer: self._producers[key] = record
                            self._run = data['run']
                    renderers = self._renderers[1:]
                else: renderers = self._renderers
                for renderer in renderers: renderer.render(data, self.rows, logs=logs, final=final)
                self._last_frame = time.monotonic()
            except (OSError, ValueError) as exc:
                error = exc if isinstance(exc, ProgressIOError) else ProgressIOError(str(exc))
                self._error = error; self._run.update(status='failed', successful=False, error=error_record(exc))
                if error is exc: raise
                raise error from exc
    def refresh(self): self._check(); self._emit(force=True)
    def flush(self, timeout=5.):
        number(timeout, 'timeout', positive=True); self._check()
        if self._transport: self._transport.flush(timeout)
        self._emit(force=True)
    def log(self, message, *, level='INFO', task_id=None):
        self._check()
        if task_id is not None: self.task(task_id)
        prefix = (f'{utcnow()} {level} ' if self.log_format == 'standard' else
                  (f'{level} ' if level != 'INFO' else ''))
        with self._lock: self._logs.append(prefix + (f'task={task_id} ' if task_id else '') + str(message))
        self._emit(force=True)
    def set_text(self, row_id, **fields):
        self._check()
        row = next((r for r in self.rows if isinstance(r, TextRow) and r.row_id == row_id), None)
        if row is None: raise InvalidProgressError(f'unknown text row {row_id}')
        if set(fields) - set(row.keys): raise InvalidProgressError('unknown text field')
        checked = values(fields)
        # Validate supplied formats immediately, including on null output.
        from .layout import format_rows
        with self._lock:
            old = self._text.get(row_id, {}).copy()
            self._text.setdefault(row_id, {}).update(checked)
            try: format_rows(self._snapshot_dict(), (row,), self.style)
            except BaseException: self._text[row_id] = old; raise
    def logging_handler(self, *, level=logging.NOTSET):
        from .logging import ProgressHandler
        return ProgressHandler(self, level)
    def fail(self, error):
        self._check()
        record = error_record(error)
        self._run.update(status='failed', error=record, successful=False)
        self._producers[self._producer].update(status='failed', error=record)
        self.log(record['traceback'], level='ERROR')
    def interrupt(self, *, reason='interrupted'):
        self._check()
        if self._run['status'] != 'failed': self._run.update(status='interrupted', reason=reason, successful=False)
        self._producers[self._producer].update(status='interrupted', reason=reason)
        self._emit(force=True)
    def _record_exception(self, exc):
        if isinstance(exc, (KeyboardInterrupt, SystemExit)): self.interrupt(reason=type(exc).__name__)
        else: self.fail(exc)
    def finish(self, *, status=None, reason=None, timeout=5.):
        self._check()
        if status not in (None, 'completed', 'failed', 'interrupted', 'incomplete'): raise InvalidProgressError('invalid finish status')
        if status == 'completed' and outcome({k:s.data for k,s in self._states.items()}, self._sealed, self._run['status']) != 'completed':
            raise InvalidProgressError('run cannot finish completed')
        if status is not None and self._run['status'] != 'failed': self._run.update(status=status, reason=reason)
        self.close(timeout=timeout)
    def close(self, timeout=5.):
        number(timeout, 'timeout', positive=True)
        if self._closed: return
        if not self._started: self._closed = True; return
        self._stop.set()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout)
            if self._thread.is_alive(): raise ProgressIOError('progress manager did not stop within timeout')
        original = self._error
        try:
            if self._transport: self._transport.flush(timeout)
            with self._lock:
                for state in self._states.values():
                    if state.data['status'] == 'running' and (not self._shared or state.data['producer'] == self._producer):
                        state.apply('interrupted', reason='closed_before_completion')
                own = {k:s.data for k,s in self._states.items() if not self._shared or s.data['producer'] == self._producer}
                forced = self._producers[self._producer]['status'] if self._shared else self._run['status']
                status = outcome(own, self._sealed, 'failed' if original else forced)
                self._producers[self._producer].update(status=status, closed=True, updated_at=utcnow())
                if not self._shared: self._run.update(status=status, closed=True, successful=status == 'completed')
            if original: raise original
            self._emit(force=True, final=True)
        except BaseException as exc:
            self._run.update(status='failed', closed=True, successful=False, error=error_record(exc))
            self._producers[self._producer].update(status='failed', closed=True, error=error_record(exc))
            if self._store:
                try:
                    self._store.persist_failure(self._snapshot_dict())
                except BaseException: pass
            raise
        finally:
            self._closed = True
            if self._transport: self._transport.close()
            for index, renderer in enumerate(self._renderers):
                if self._shared and index == 0 and not self._run['closed']:
                    renderer.drawn_height = 0
                try: renderer.close()
                except BaseException: pass
            if self._store: self._store.close()
    def __enter__(self): return self.start()
    def __exit__(self, typ, exc, tb):
        if exc is not None:
            try: self._record_exception(exc)
            except BaseException as cleanup: _secondary(exc, cleanup)
            try: self.close()
            except BaseException as cleanup: _secondary(exc, cleanup)
        else: self.close()
        return False
    def sender(self, producer_id, *, task_ids=None):
        self._check()
        if self.backend == 'null' or self._shared: raise InvalidProgressError('reporters require parent output backend')
        from .transport import ParentTransport
        if self._transport is None: self._transport = ParentTransport(self)
        return self._transport.sender(producer_id, task_ids)
    @classmethod
    def create_shared(cls, output, *, tasks, rows=None, run_id, style=None, estimation=None, interval=2., log_events: bool = True, log_format='standard', wrap_logs=True):
        p = cls(tasks=tasks, rows=rows, output=output, run_id=run_id, style=style, estimation=estimation, interval=interval, log_events=log_events, log_format=log_format, wrap_logs=wrap_logs)
        if any(s.spec.producer is None for s in p._states.values()): raise InvalidProgressError('shared tasks require producer assignments')
        p._shared = True
        p._producers = {s.spec.producer: p._new_producer() for s in p._states.values()}
        store = FileStore(output, shared=True); store.open()
        try: store.initialize(p._plan(), p._snapshot_dict())
        finally: store.close()
    @classmethod
    def join(cls, output, *, producer, run_id, resume=False):
        p = cls(output=output, run_id=run_id, resume=resume)
        p._shared, p._producer = True, identifier(producer, 'producer')
        return p

class TrackedIterator:
    def __init__(self, iterable, task, *, total=None, owner=None):
        self.task, self._owner, self._iterable = task, owner, iterable
        self._iterator = iter(iterable); self._total = total
        self._entered = self._pending = self._exhausted = self._closed = False
        self._in_context = False
    def _start(self):
        if self._entered: return
        if self._owner: self._owner.start()
        p = self.task._progress
        p._check()
        with p._lock:
            state = p._states[self.task.id]
            if state.track_active: raise InvalidProgressError('nested track on same task')
            snap = self.task.snapshot()
            total = self._total
            if total is None and snap.total is None:
                try: total = snap.current + len(self._iterable)
                except (TypeError, AttributeError): pass
            state.track_active = True
        try:
            if total is not None: self.task.update(total=total)
            else: self.task.start()
        except BaseException:
            with p._lock: state.track_active = False
            raise
        self._entered = True
    def __iter__(self): self._start(); return self
    def __next__(self):
        if self._closed or self._exhausted: raise StopIteration
        self._start()
        if self._pending: self.task.advance(); self._pending = False
        try: item = next(self._iterator)
        except StopIteration:
            self._exhausted = True
            self.task._progress._states[self.task.id].track_active = False
            if self._owner: self.task.complete()
            # A context still owns its remaining body, including final saves.
            if not self._in_context:
                if self._owner: self._owner.close()
                self._closed = True
            raise
        except BaseException as exc:
            self._finish(exc); raise
        self._pending = True
        return item
    def __enter__(self):
        self._start(); self._in_context = True
        return self
    def _finish(self, exc=None):
        if self._closed: return
        self._start()
        self.task._progress._states[self.task.id].track_active = False
        try:
            status = self.task.snapshot().status
            if (not self._exhausted or exc is not None) and status not in TERMINAL:
                if exc is None or isinstance(exc, (KeyboardInterrupt, SystemExit)): self.task.interrupt(reason='iteration_stopped')
                else: self.task.fail(exc)
            if exc is not None and (self._owner is not None or status in TERMINAL):
                self.task._progress._record_exception(exc)
            if self._owner:
                self._owner.close()
        except BaseException as cleanup:
            if exc: _secondary(exc, cleanup)
            else: raise
        finally: self._closed = True
    def close(self): self._finish()
    def __exit__(self, typ, exc, tb): self._finish(exc); return False

def track(iterable, *, label='', total=None, initial=0, unit='item', output=None, stream=None, backend='auto', style=None, estimation=None, interval=2.):
    number(initial, 'initial')
    if total is None:
        try: total = initial + len(iterable)
        except (TypeError, AttributeError): pass
    p = Progress(tasks=[TaskSpec('track', label=label, total=total, unit=unit)], output=output, stream=stream, backend=backend, style=style, estimation=estimation, interval=interval)
    TaskState._counts(initial, total, 'exact'); p._states['track'].data['current'] = initial
    return TrackedIterator(iterable, p.task('track'), total=total, owner=p)
