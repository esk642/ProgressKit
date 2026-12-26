"""Scalar-only state transitions, detached snapshots and aggregation."""
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
import copy
import math
import time
import traceback
from .errors import InvalidProgressError

UNSET = object()
TERMINAL = frozenset({'completed', 'failed', 'interrupted', 'deferred'})

def utcnow():
    return datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')

def number(value, name='value', *, nullable=False, positive=False):
    if value is None and nullable: return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0 or (positive and value == 0):
        raise InvalidProgressError(f'{name} must be a finite {"positive" if positive else "nonnegative"} number')
    return value

def identifier(value, name='id'):
    if not isinstance(value, str) or not value.strip():
        raise InvalidProgressError(f'{name} must be a nonempty string')
    return value

def values(value, *, metrics=False):
    if not isinstance(value, Mapping): raise InvalidProgressError('fields/metrics must be mappings')
    result = {}
    for key, item in value.items():
        identifier(key, 'field key')
        if metrics:
            if item is not None and (isinstance(item, bool) or not isinstance(item, (int, float)) or not math.isfinite(item)):
                raise InvalidProgressError('metrics must contain finite numbers or None')
        elif item is not None and not isinstance(item, (str, bool, int, float)):
            raise InvalidProgressError('fields must contain scalar values')
        elif isinstance(item, float) and not math.isfinite(item):
            raise InvalidProgressError('fields must contain finite numbers')
        result[key] = item
    return result

def error_record(error):
    if isinstance(error, BaseException):
        return {'type': type(error).__name__, 'message': str(error), 'traceback': ''.join(traceback.format_exception(type(error), error, error.__traceback__))}
    return {'type': 'Error', 'message': str(error), 'traceback': str(error)}

@dataclass(frozen=True)
class TaskSpec:
    id: str
    label: str | None = None
    total: int | float | None = None
    unit: str = 'item'
    total_kind: str = 'exact'
    producer: str | None = None
    def __post_init__(self):
        identifier(self.id)
        if self.label is not None and not isinstance(self.label, str): raise InvalidProgressError('label must be a string')
        number(self.total, 'total', nullable=True)
        identifier(self.unit, 'unit')
        if self.total_kind not in ('exact', 'limit'): raise InvalidProgressError('invalid total_kind')
        if self.producer is not None: identifier(self.producer, 'producer')
    def to_dict(self): return asdict(self)

class FrozenRecord(Mapping):
    __slots__ = ('_data',)
    def __init__(self, data): object.__setattr__(self, '_data', copy.deepcopy(data))
    def __setattr__(self, name, value): raise AttributeError('snapshot is immutable')
    def __getitem__(self, key):
        value = self._data[key]
        if isinstance(value, dict): return FrozenRecord(value)
        if isinstance(value, list): return tuple(FrozenRecord(v) if isinstance(v, dict) else v for v in value)
        return value
    def __iter__(self): return iter(self._data)
    def __len__(self): return len(self._data)
    def __getattr__(self, key):
        try: return self[key]
        except KeyError as exc: raise AttributeError(key) from exc
    def to_dict(self): return copy.deepcopy(self._data)
class TaskSnapshot(FrozenRecord): pass
class ProgressSnapshot(FrozenRecord): pass

class TaskState:
    def __init__(self, spec, ordinal, estimation):
        self.spec, self.estimation = spec, estimation
        self.data = dict(id=spec.id, label=spec.label or spec.id, ordinal=ordinal, status='pending', producer=spec.producer,
                         owner=None, attempt=1, phase=None, phase_generation=0, sequence=0, current=0,
                         total=spec.total, total_kind=spec.total_kind, unit=spec.unit, fields={}, metrics={},
                         elapsed_seconds=0.0, phase_elapsed_seconds=0.0, phase_initial_current=0, started_at=None, last_progress_at=None,
                         rate=None, eta_seconds=None, eta_source='window', reused=False, reason=None, error=None)
        self.started = self.phase_started = None
        self.phase_initial = 0
        self.samples = deque(maxlen=estimation.max_samples)
        self.eta_override = UNSET
        self.track_active = False
        self.reported = False
        self.remote_loaded_at = None
    def load(self, data):
        self.data = copy.deepcopy(data)
        self.remote_loaded_at = time.monotonic()
        self.started = self.phase_started = None
        self.samples.clear()
        self.reported = self.data['status'] != 'pending'
    def _begin(self):
        if self.data['status'] == 'pending':
            now = time.monotonic()
            self.started = self.phase_started = now
            self.phase_initial = self.data['current']
            self.data.update(status='running', started_at=utcnow(), phase_initial_current=self.phase_initial)
            self.samples.append((now, self.data['current']))
    def _active(self):
        if self.data['status'] in TERMINAL: raise InvalidProgressError('terminal task requires explicit restore')
    def snapshot(self):
        d = copy.deepcopy(self.data)
        now = time.monotonic()
        if self.remote_loaded_at is not None:
            if d['status'] == 'running':
                delta = now - self.remote_loaded_at
                d['elapsed_seconds'] += delta
                d['phase_elapsed_seconds'] += delta
            if d.get('last_progress_at') and d.get('eta_source') != 'provided':
                age = (datetime.now(timezone.utc) - datetime.fromisoformat(d['last_progress_at'].replace('Z', '+00:00'))).total_seconds()
                stale = age > self.estimation.stale_after and d['status'] == 'running'
                initial = d.get('phase_initial_current')
                if (stale or d['eta_source'] in ('phase', 'phase_stale')) and initial is not None:
                    progress = d['current'] - initial
                    elapsed = d['phase_elapsed_seconds']
                    if progress > 0 and elapsed > 0 and d['total'] is not None:
                        d['eta_seconds'] = (d['total'] - d['current']) * elapsed / progress
                        d['eta_source'] = 'phase_stale' if stale else 'phase'
                    else:
                        d['eta_seconds'] = None
                    d['rate'] = None
                elif stale:
                    d['rate'] = None
                    if d.get('eta_seconds') is not None and not d['eta_source'].endswith('_stale'):
                        d['eta_source'] += '_stale'
            return d
        if self.started is not None and d['status'] == 'running': d['elapsed_seconds'] = now - self.started
        if self.phase_started is not None and d['status'] == 'running': d['phase_elapsed_seconds'] = now - self.phase_started
        while len(self.samples) > 1 and now - self.samples[0][0] > self.estimation.rate_window: self.samples.popleft()
        rate = None
        if len(self.samples) >= 3:
            first, last = self.samples[0], self.samples[-1]
            if self.phase_started is not None and now - self.phase_started >= 2 and last[0] > first[0] and now - last[0] <= self.estimation.stale_after:
                rate = (last[1] - first[1]) / (last[0] - first[0])
        d['rate'] = rate
        if self.eta_override is not UNSET:
            d['eta_seconds'], d['eta_source'] = self.eta_override, 'provided'
        else:
            d['eta_source'] = 'window'
            estimate_rate = rate
            elapsed = d['phase_elapsed_seconds']
            progress = d['current'] - self.phase_initial
            if not estimate_rate and self.phase_started is not None and elapsed > 0 and progress > 0:
                estimate_rate = progress / elapsed
                d['eta_source'] = 'phase'
                if d['status'] == 'running' and self.samples and now - self.samples[-1][0] > self.estimation.stale_after:
                    d['eta_source'] = 'phase_stale'
            d['eta_seconds'] = (d['total'] - d['current']) / estimate_rate if estimate_rate and d['total'] is not None else None
        return d
    def apply(self, kind, **kw):
        d = self.data
        if self.remote_loaded_at is not None and d['status'] == 'running':
            now = time.monotonic()
            delta = now - self.remote_loaded_at
            self.started = now - d['elapsed_seconds'] - delta
            self.phase_started = now - d['phase_elapsed_seconds'] - delta
            self.phase_initial = d.get('phase_initial_current', d['current'])
            self.samples.clear()
            self.samples.append((now, d['current']))
            self.eta_override = d['eta_seconds'] if d.get('eta_source') == 'provided' else UNSET
        self.remote_loaded_at = None
        if kind in TERMINAL or kind == 'reuse':
            target = 'completed' if kind == 'reuse' else kind
            reason = kw.get('reason')
            error = kw.get('error')
            if kind == 'reuse':
                if d['status'] == 'interrupted' and d['reason'] == 'awaiting_restore':
                    d['attempt'] += 1; d['status'] = 'pending'
                if d['status'] not in ('pending', 'completed'): raise InvalidProgressError('reuse requires pending or awaiting_restore task')
            if d['status'] in TERMINAL:
                if d['status'] == target and d['reason'] == reason and d['error'] == error and d['reused'] == (kind == 'reuse'): return False
                raise InvalidProgressError('terminal outcome cannot change in the same attempt')
            if kind == 'completed': self._check_completion(reason)
            frozen = self.snapshot()
            d.update(status=target, reason=reason, error=error, reused=kind == 'reuse',
                     elapsed_seconds=frozen['elapsed_seconds'], phase_elapsed_seconds=frozen['phase_elapsed_seconds'])
        elif kind == 'restore':
            if self.reported and d['status'] not in TERMINAL: raise InvalidProgressError('restore only before reporting or after terminal')
            status = kw.get('status', 'running'); reused = kw.get('reused', False)
            if kw.get('phase') is not None: identifier(kw['phase'], 'phase')
            if status not in ('running', 'completed') or (reused and status != 'completed'): raise InvalidProgressError('invalid restore status')
            current = number(kw['current'], 'current')
            total = kw.get('total', UNSET); total = self.spec.total if total is UNSET else number(total, 'total', nullable=True)
            unit = kw.get('unit', UNSET); unit = self.spec.unit if unit is UNSET else identifier(unit, 'unit')
            total_kind = kw.get('total_kind', UNSET); total_kind = self.spec.total_kind if total_kind is UNSET else total_kind
            self._counts(current, total, total_kind)
            if status == 'completed' and total is not None and current != total: raise InvalidProgressError('completed restore must satisfy total')
            fields = kw.get('fields', UNSET); fields = {} if fields is UNSET else values(fields)
            d.update(attempt=d['attempt'] + 1, phase=kw.get('phase'), phase_generation=0, sequence=0,
                     current=current, total=total, unit=unit, total_kind=total_kind, fields=fields, metrics={},
                     status='pending', reason=None, error=None, reused=reused, started_at=None,
                     last_progress_at=None, elapsed_seconds=0., phase_elapsed_seconds=0.)
            self.samples.clear(); self.started = self.phase_started = None; self.eta_override = UNSET
            self._begin()
            if status == 'completed':
                if total is None: d['total'] = current
                d['status'] = 'completed'
        else:
            self._active()
            if kind == 'phase':
                if self.track_active: raise InvalidProgressError('cannot change phase while tracking')
                name = identifier(kw['name'], 'phase')
                current = number(kw.get('current', 0), 'current'); total = number(kw.get('total'), 'total', nullable=True)
                total_kind = kw.get('total_kind', 'exact'); self._counts(current, total, total_kind)
                unit = kw.get('unit') or d['unit']; identifier(unit, 'unit')
                fields = values(kw.get('fields') or {})
                self._begin()
                d.update(phase=name, phase_generation=d['phase_generation'] + 1, current=current, total=total,
                         total_kind=total_kind, unit=unit, fields=fields, metrics={}, last_progress_at=None)
                d['phase_initial_current'] = current
                self.phase_started = time.monotonic(); self.phase_initial = current; self.samples.clear(); self.samples.append((self.phase_started, current)); self.eta_override = UNSET
            elif kind in ('update', 'advance'):
                current = kw.get('current', UNSET)
                if kind == 'advance': current = d['current'] + number(kw.get('amount', 1), 'amount')
                current = d['current'] if current is UNSET else number(current, 'current')
                total = kw.get('total', UNSET); total = d['total'] if total is UNSET else number(total, 'total', nullable=True)
                if d['total'] is not None and total != d['total']: raise InvalidProgressError('known total can change only with phase or restore')
                self._counts(current, total, d['total_kind'])
                if current < d['current']: raise InvalidProgressError('current cannot decrease')
                fields = kw.get('fields', UNSET); fields = {} if fields is UNSET else values(fields)
                metrics = kw.get('metrics', UNSET); metrics = {} if metrics is UNSET else values(metrics, metrics=True)
                eta = kw.get('eta_seconds', UNSET)
                if eta is not UNSET: number(eta, 'eta_seconds', nullable=True)
                self._begin()
                if current > d['current']:
                    self.samples.append((time.monotonic(), current)); d['last_progress_at'] = utcnow()
                d.update(current=current, total=total); d['fields'].update(fields); d['metrics'].update(metrics)
                if eta is not UNSET: self.eta_override = eta
            elif kind == 'start': self._begin()
            else: raise InvalidProgressError(f'unknown event {kind}')
        d['sequence'] += 1
        self.reported = True
        return True
    @staticmethod
    def _counts(current, total, kind):
        if kind not in ('exact', 'limit'): raise InvalidProgressError('invalid total_kind')
        if total is not None and current > total: raise InvalidProgressError('current exceeds total')
    def _check_completion(self, reason):
        d = self.data
        if d['total'] is None: d['total'] = d['current']
        elif d['current'] < d['total'] and not (d['total_kind'] == 'limit' and reason == 'early_stop'):
            raise InvalidProgressError('completion requires exact total or explicit early_stop for limit')

def summarize(tasks, sealed, successful=False):
    result = dict(total=len(tasks) if sealed else None, registered=len(tasks), completed=0, active=0, pending=0,
                  failed=0, interrupted=0, deferred=0, reused=0, all_settled=False, successful=successful)
    for task in tasks.values():
        key = 'active' if task['status'] == 'running' else task['status']
        result[key] += 1
        result['reused'] += int(task['status'] == 'completed' and task['reused'])
    result['all_settled'] = sealed and not result['pending'] and not result['active']
    return result

def outcome(tasks, sealed=True, forced=None):
    statuses = {t['status'] for t in tasks.values()}
    if forced == 'failed' or 'failed' in statuses: return 'failed'
    if forced == 'interrupted' or 'interrupted' in statuses: return 'interrupted'
    if forced == 'incomplete' or not sealed or statuses - {'completed'}: return 'incomplete'
    return 'completed'

from typing import Protocol, runtime_checkable, Any
@runtime_checkable
class TaskHandle(Protocol):
    def start(self) -> None: ...
    def update(self, *, current: Any = ..., total: Any = ..., fields: Any = ..., metrics: Any = ..., eta_seconds: Any = ...) -> None: ...
    def advance(self, amount: Any = 1, *, fields: Any = ..., metrics: Any = ...) -> None: ...
    def phase(self, name: str, *, total: Any = None, current: Any = 0, unit: Any = None, total_kind: str = 'exact', fields: Any = None) -> None: ...
    def restore(self, *, current: Any, phase: Any = None, total: Any = ..., unit: Any = ..., total_kind: Any = ..., fields: Any = ..., status: str = 'running', reused: bool = False) -> None: ...
    def complete(self, *, reason: Any = None) -> None: ...
    def reuse(self, *, reason: str = 'saved_result') -> None: ...
    def fail(self, error: Any) -> None: ...
    def interrupt(self, *, reason: str = 'interrupted') -> None: ...
    def defer(self, *, reason: str) -> None: ...
    def snapshot(self) -> TaskSnapshot: ...
    def scope(self) -> Any: ...
    def track(self, iterable: Any, *, total: Any = None) -> Any: ...
