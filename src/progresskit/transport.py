"""Bounded spawn-safe scalar transport with terminal/output acknowledgements."""
import copy
import multiprocessing as mp
import os
import queue
import threading
import time
import uuid
from .api import Task, _secondary
from .errors import (ClosedProgressError, InvalidProgressError, OwnershipError,
                     ProgressUnavailableError)
from .state import TaskState, TaskSpec, TaskSnapshot, TERMINAL, number, identifier, error_record, utcnow
from .shared import owner_identity, owner_alive

class TaskReporter(Task):
    """Task API whose state and counters are local to its sending process."""

class Reporter:
    def __init__(self, channel, ack, *, token, run_id, producer, specs, states, estimation, parent_owner, available):
        self._queue, self._ack = channel, ack
        self._token, self.run_id, self._producer = token, run_id, producer
        self._specs, self._initial, self.estimation = specs, states, estimation
        self._parent_owner, self._available = parent_owner, available
        self._setup()
    def _setup(self):
        self._lock = threading.RLock()
        self._states = {}
        for ordinal, spec in enumerate(self._specs, 1):
            state = TaskState(TaskSpec(**spec), ordinal, self.estimation)
            state.load(self._initial[spec['id']]); self._states[spec['id']] = state
        self._latest = {}; self._closed = False; self._active = False; self._request = 0; self._error = None; self._pid = None; self._last_parent_check = 0.
    def __getstate__(self):
        return {k:v for k,v in self.__dict__.items() if k not in ('_lock', '_states', '_latest', '_closed', '_active', '_request', '_error', '_pid', '_last_parent_check')}
    def __setstate__(self, state): self.__dict__.update(state); self._setup()
    def _check(self):
        if self._closed: raise ClosedProgressError('reporter closed')
        if self._pid is not None and self._pid != os.getpid(): raise OwnershipError('reporter cannot be inherited by an active process')
        if self._error: raise self._error
        if not self._available.is_set(): raise ProgressUnavailableError('progress parent unavailable')
        if time.monotonic() - self._last_parent_check >= .25:
            if not owner_alive(self._parent_owner): raise ProgressUnavailableError('progress parent unavailable')
            self._last_parent_check = time.monotonic()
        # Error ACKs can arrive for asynchronous updates.
        while self._ack.poll():
            message = self._ack.recv()
            if message.get('error'): self._raise_error(message['error'])
    def _raise_error(self, record):
        cls = OwnershipError if record['type'] == 'OwnershipError' else InvalidProgressError if record['type'] == 'InvalidProgressError' else ProgressUnavailableError
        self._error = cls(record['message']); raise self._error
    def _activate(self):
        if self._active: return
        self._check(); self._pid = os.getpid()
        self._queue.cancel_join_thread()
        self._control('activate')
        self._active = True
    def task(self, task_id):
        if task_id not in self._states: raise OwnershipError(f'task {task_id!r} is outside sender scope')
        return TaskReporter(self, task_id)
    def _event(self, kind, **fields):
        return dict(schema=1, run_id=self.run_id, producer=self._producer, token=self._token,
                    owner=owner_identity(), kind=kind, **fields)
    def _put(self, event, end):
        while True:
            if not self._available.is_set() or not owner_alive(self._parent_owner): raise ProgressUnavailableError('progress parent unavailable')
            remaining = end - time.monotonic()
            if remaining <= 0: raise ProgressUnavailableError('progress queue timed out')
            try: self._queue.put(event, timeout=min(.05, remaining)); return
            except queue.Full: continue
    def _pending(self, end):
        for key in list(self._latest):
            self._put(self._latest[key], end); del self._latest[key]
    def _control(self, kind, timeout=5., **fields):
        number(timeout, 'timeout', positive=True)
        end = time.monotonic() + timeout
        self._pending(end)
        self._request += 1; request = self._request
        self._put(self._event(kind, request=request, **fields), end)
        while True:
            remaining = end - time.monotonic()
            if remaining <= 0: raise ProgressUnavailableError(f'progress {kind} acknowledgement timed out')
            if not self._available.is_set() or not owner_alive(self._parent_owner): raise ProgressUnavailableError('progress parent unavailable')
            if self._ack.poll(min(.05, remaining)):
                try: message = self._ack.recv()
                except EOFError as exc: raise ProgressUnavailableError('progress parent disconnected') from exc
                if message.get('error'): self._raise_error(message['error'])
                if message['request'] == request: return
    def _apply(self, task_id, kind, **kw):
        with self._lock:
            self._check(); self._activate()
            state = self._states[task_id]
            changed = state.apply(kind, **kw)
            if not changed: return
            state.data.update(producer=self._producer, owner=owner_identity())
            record = state.snapshot()
            fields = dict(task_id=task_id, attempt=record['attempt'], phase_generation=record['phase_generation'], sequence=record['sequence'], state=record, operation=kind)
            if kind in ('advance', 'update'):
                event = self._event('state', **fields)
                try:
                    self._queue.put_nowait(event)
                    self._latest.pop(task_id, None)
                except queue.Full: self._latest[task_id] = event
            else: self._control('state', **fields)
    def _task_snapshot(self, task_id):
        with self._lock: return TaskSnapshot(self._states[task_id].snapshot())
    def _record_exception(self, exc):
        with self._lock:
            self._activate()
            self._control('run_error', error=error_record(exc), interrupted=isinstance(exc, (KeyboardInterrupt, SystemExit)))
    def flush(self, timeout=5.):
        with self._lock:
            self._check(); self._activate(); self._control('flush', timeout=timeout)
    def close(self):
        if self._closed: return
        try:
            with self._lock:
                self._check(); self._activate()
                for key, state in self._states.items():
                    if state.data['status'] == 'running': self._apply(key, 'interrupted', reason='reporter_closed')
                self._control('close')
        finally:
            self._closed = True
            self._ack.close()
    def __enter__(self): self._activate(); return self
    def __exit__(self, typ, exc, tb):
        if exc:
            try: self._record_exception(exc)
            except BaseException as cleanup: _secondary(exc, cleanup)
            try: self.close()
            except BaseException as cleanup: _secondary(exc, cleanup)
        else: self.close()
        return False

class ParentTransport:
    def __init__(self, progress):
        self.progress = progress
        context = mp.get_context('spawn')
        self.queue = context.Queue(maxsize=1024)
        self.available = context.Event(); self.available.set()
        self.channels = {}; self.claimed = {}; self._drain_lock = threading.RLock()
    def sender(self, producer, task_ids):
        identifier(producer, 'producer')
        p = self.progress
        with p._lock:
            if producer == p._producer: raise OwnershipError('reporter ID collides with parent')
            if any(c['producer'] == producer and not c['closed'] for c in self.channels.values()): raise OwnershipError('producer already has an active reporter')
            allowed = list(task_ids) if task_ids is not None else [k for k,s in p._states.items() if s.data['producer'] in (None, producer)]
            if len(allowed) != len(set(allowed)): raise InvalidProgressError('duplicate sender task IDs')
            for key in allowed:
                if key not in p._states: raise InvalidProgressError(f'unknown task {key}')
                state = p._states[key]
                if state.spec.producer not in (None, producer): raise OwnershipError(f'task {key} assigned elsewhere')
                if key in self.claimed or key in p._local_claimed or (state.data['owner'] and state.data['producer'] != producer): raise OwnershipError(f'task {key} already owned')
            recv, send = mp.get_context('spawn').Pipe(duplex=False)
            token = uuid.uuid4().hex
            self.channels[token] = dict(producer=producer, ack=send, recv=recv, allowed=set(allowed), owner=None, closed=False)
            # Explicit assignments are reserved immediately; implicit scopes claim only touched tasks.
            if task_ids is not None:
                for key in allowed: self.claimed[key] = token
            p._producers[producer] = p._new_producer()
            return Reporter(self.queue, recv, token=token, run_id=p.run_id, producer=producer,
                            specs=[p._states[k].spec.to_dict() for k in allowed], states={k:p._states[k].snapshot() for k in allowed},
                            estimation=p.estimation, parent_owner=owner_identity(), available=self.available)
    def _ack(self, channel, event, error=None):
        if event.get('request') is not None or error:
            try: channel['ack'].send(dict(request=event.get('request', 0), error=error_record(error) if error else None))
            except (OSError, EOFError): pass
    def _consume(self, event):
        p = self.progress
        channel = self.channels.get(event.get('token'))
        if channel is None: return
        try:
            if event.get('schema') != 1 or event.get('run_id') != p.run_id: raise InvalidProgressError('invalid reporter event identity')
            if channel['closed']: raise OwnershipError('reporter session closed')
            if event['producer'] != channel['producer']: raise OwnershipError('reporter producer mismatch')
            kind = event['kind']; producer = channel['producer']
            if kind == 'activate':
                if channel['owner'] is not None and channel['owner'] != event['owner']: raise OwnershipError('reporter active in another process')
                channel['owner'] = event['owner']
                if event['owner']['pid'] != os.getpid(): channel['recv'].close()
                p._producers[producer].update(status='running', owner=event['owner'], closed=False)
            else:
                if channel['owner'] != event['owner']: raise OwnershipError('reporter ownership mismatch')
                if kind == 'state':
                    key, record = event['task_id'], event['state']
                    if key not in channel['allowed']: raise OwnershipError('task outside reporter scope')
                    owner = self.claimed.get(key)
                    if owner is not None and owner != event['token']: raise OwnershipError('task already claimed')
                    with p._lock:
                        state = p._states[key]; old = state.data
                        if key in p._local_claimed or (old['owner'] is not None and old['producer'] != producer): raise OwnershipError('task owned by parent or another producer')
                        version = (record['attempt'], record['phase_generation'], record['sequence'])
                        prior = (old['attempt'], old['phase_generation'], old['sequence'])
                        if version > prior:
                            if old['status'] in TERMINAL and record['attempt'] == old['attempt']:
                                # A late same-attempt event cannot reopen a terminal task.
                                self._ack(channel, event); return
                            self.claimed[key] = event['token']
                            state.load(record)
                            if p.log_events and event['operation'] not in ('advance', 'update'):
                                p._logs.append(f'{utcnow()} producer={producer} task={key} {event["operation"]}' + ('\n' + record['error']['traceback'] if record['error'] else ''))
                elif kind == 'run_error':
                    status = 'interrupted' if event['interrupted'] else 'failed'
                    p._producers[producer].update(status=status, error=event['error'])
                    p._run.update(status=status, error=event['error'], successful=False)
                    p._logs.append(event['error']['traceback'])
                elif kind == 'close':
                    own = [s.data for s in p._states.values() if s.data['producer'] == producer]
                    status = p._producers[producer]['status']
                    if status == 'running': status = 'completed' if all(s['status'] == 'completed' for s in own) else 'incomplete'
                    p._producers[producer].update(closed=True, status=status)
                    channel['closed'] = True
                    for key in list(self.claimed):
                        if self.claimed[key] == event['token']: del self.claimed[key]
                elif kind != 'flush': raise InvalidProgressError('unknown reporter operation')
            if event.get('request') is not None: p._emit(force=True)
            self._ack(channel, event)
            if kind == 'close':
                # Send the final ACK before retiring its writer. The receiving
                # Reporter closes its endpoint after reading this ACK.
                channel['ack'].close()
                self.channels.pop(event['token'], None)
        except BaseException as exc:
            self._ack(channel, event, exc)
            if not isinstance(exc, (InvalidProgressError, OwnershipError)): raise
    def drain(self):
        with self._drain_lock:
            # Bound a cycle so heartbeat and stop are serviced under continuous reports.
            for _ in range(1024):
                try: event = self.queue.get_nowait()
                except queue.Empty: break
                self._consume(event)
    def flush(self, timeout=5.):
        end = time.monotonic() + timeout
        with self._drain_lock:
            while True:
                if time.monotonic() >= end: raise ProgressUnavailableError('parent drain timed out')
                try: event = self.queue.get(timeout=.01)
                except queue.Empty: break
                self._consume(event)
    def failed(self, error):
        self.available.clear()
        for channel in self.channels.values(): self._ack(channel, {}, error)
    def close(self):
        self.available.clear()
        for channel in self.channels.values():
            channel['ack'].close(); channel['recv'].close()
        self.queue.cancel_join_thread(); self.queue.close()
