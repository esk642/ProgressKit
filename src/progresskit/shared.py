"""Stable-lock local file store and read-only observer utilities."""
from contextlib import contextmanager
from pathlib import Path
import copy
import json
import os
import socket
import time
from .errors import InvalidProgressError, OwnershipError, PlanMismatchError, ProgressIOError
from .state import utcnow, summarize, outcome, number, identifier, values, TaskSpec, TaskState

OWNED = ('plan.json', 'live_status.json', 'progress.log', 'run.log')

def owner_identity(attempt=1):
    ticks = 0
    try: ticks = int(Path(f'/proc/{os.getpid()}/stat').read_text().rsplit(')', 1)[1].split()[19])
    except (OSError, ValueError, IndexError): pass
    try: boot = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
    except OSError: boot = ''
    return dict(pid=os.getpid(), start_ticks=ticks, hostname=socket.gethostname(), boot_id=boot, attempt=attempt)

def owner_alive(owner):
    if not owner: return False
    current = owner_identity()
    if owner.get('hostname') != current['hostname'] or owner.get('boot_id') != current['boot_id']: return False
    try:
        if owner.get('start_ticks'):
            parts = Path(f"/proc/{owner['pid']}/stat").read_text().rsplit(')', 1)[1].split()
            return parts[0] != 'Z' and int(parts[19]) == owner['start_ticks']
        os.kill(owner['pid'], 0)
        return True
    except (OSError, ValueError, IndexError): return False

def read_json(path):
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'), parse_constant=lambda x: (_ for _ in ()).throw(ValueError(x)))
    except (OSError, ValueError) as exc: raise ProgressIOError(f'cannot read {path}: {exc}') from exc
    if not isinstance(data, dict) or type(data.get('schema')) is not int or data['schema'] != 1:
        raise InvalidProgressError(f'unsupported or missing schema: {path}')
    return data

def read_plan(output):
    data = read_json(Path(output) / 'plan.json')
    required = {'run_id': str, 'mode': str, 'initialized': bool, 'plan_sealed': bool, 'tasks': list,
                'rows': list, 'style': dict, 'estimation': dict, 'interval': (int, float), 'expected_producers': list}
    for key, typ in required.items():
        if not isinstance(data.get(key), typ): raise InvalidProgressError(f'invalid plan field {key}')
    if not data['initialized'] or data['mode'] not in ('single', 'shared'): raise InvalidProgressError('plan is not initialized')
    identifier(data['run_id'], 'run_id')
    number(data['interval'], 'interval', positive=True)
    if type(data.get('log_events', True)) is not bool: raise InvalidProgressError('invalid plan field log_events')
    if data.get('log_format', 'standard') not in ('standard', 'compact'): raise InvalidProgressError('invalid plan field log_format')
    if type(data.get('wrap_logs', True)) is not bool: raise InvalidProgressError('invalid plan field wrap_logs')
    specs = [TaskSpec(**item) for item in data['tasks']]
    if len({spec.id for spec in specs}) != len(specs): raise InvalidProgressError('duplicate plan task')
    from .layout import rows_from_dict
    from .style import Style, Estimation
    rows_from_dict(data['rows']); Style(**data['style']); Estimation(**data['estimation'])
    for producer in data['expected_producers']: identifier(producer, 'producer')
    return data

def read_snapshot(output):
    data = read_json(Path(output) / 'live_status.json')
    for key, typ in {'run_id': str, 'revision': int, 'updated_at': str, 'plan_sealed': bool, 'run': dict,
                     'summary': dict, 'tasks': dict, 'producers': dict, 'text': dict}.items():
        if not isinstance(data.get(key), typ): raise InvalidProgressError(f'invalid snapshot field {key}')
    _fields(data['run'], {'status': str, 'closed': bool, 'successful': bool, 'attempt': int,
                          'reason': (str, type(None)), 'error': (dict, type(None))}, 'run')
    if data['run']['status'] not in ('pending', 'running', 'completed', 'failed', 'interrupted', 'incomplete'):
        raise InvalidProgressError('invalid run status')
    _fields(data['summary'], {**{key:int for key in ('registered', 'completed', 'active', 'pending', 'failed', 'interrupted', 'deferred', 'reused')},
                             'total': (int, type(None)), 'all_settled': bool, 'successful': bool}, 'summary')
    required_task = {'id': str, 'label': str, 'ordinal': int, 'owner': (dict, type(None)),
                     'producer': (str, type(None)), 'status': str, 'attempt': int, 'phase': (str, type(None)),
                     'phase_generation': int, 'sequence': int, 'current': (int,float), 'total': (int,float,type(None)),
                     'total_kind': str, 'unit': str, 'fields': dict, 'metrics': dict, 'elapsed_seconds': (int,float),
                     'phase_elapsed_seconds': (int,float), 'started_at': (str,type(None)), 'last_progress_at': (str,type(None)),
                     'rate': (int,float,type(None)), 'eta_seconds': (int,float,type(None)), 'eta_source': str,
                     'reused': bool, 'reason': (str,type(None)), 'error': (dict,type(None))}
    for key, task in data['tasks'].items():
        _fields(task, required_task, 'task')
        if key != task['id'] or task['status'] not in ('pending', 'running', 'completed', 'failed', 'interrupted', 'deferred'):
            raise InvalidProgressError('invalid task identity/status')
        number(task['current'], 'current'); number(task['total'], 'total', nullable=True)
        TaskState._counts(task['current'], task['total'], task['total_kind'])
        for name in ('rate','eta_seconds'): number(task[name], name, nullable=True)
        for name in ('elapsed_seconds','phase_elapsed_seconds'): number(task[name], name)
        values(task['fields']); values(task['metrics'], metrics=True); _owner(task['owner']); _error(task['error'])
    for producer in data['producers'].values():
        _fields(producer, {'status':str, 'closed':bool, 'owner':(dict,type(None)), 'updated_at':str,
                          'reason':(str,type(None)), 'error':(dict,type(None)), 'last_frame_at':(int,float)}, 'producer')
        _owner(producer['owner']); _error(producer['error'])
    for fields in data['text'].values(): values(fields)
    _error(data['run']['error'])
    return data

def _fields(data, required, name):
    if not isinstance(data, dict): raise InvalidProgressError(f'invalid {name}')
    for key, types in required.items():
        types = types if isinstance(types, tuple) else (types,)
        if key not in data or type(data[key]) not in types:
            raise InvalidProgressError(f'invalid {name} field {key}')

def _owner(owner):
    if owner is not None:
        _fields(owner, {'pid':int,'start_ticks':int,'hostname':str,'boot_id':str,'attempt':int}, 'owner')

def _error(error):
    if error is not None: _fields(error, {'type':str,'message':str,'traceback':str}, 'error')

def settle_run(data):
    producers = data['producers']
    closed = bool(producers) and all(p['closed'] for p in producers.values())
    failures = {p['status'] for p in producers.values()}
    forced = 'failed' if 'failed' in failures else 'interrupted' if 'interrupted' in failures else 'incomplete' if 'incomplete' in failures else None
    status = outcome(data['tasks'], data['plan_sealed'], forced) if closed else ('failed' if forced == 'failed' else 'running')
    data['run'].update(status=status, closed=closed, successful=closed and status == 'completed')
    data['summary'] = summarize(data['tasks'], data['plan_sealed'], data['run']['successful'])

def mark_orphans(data, *, observation=False):
    observations = {}
    for pid, producer in data['producers'].items():
        if producer['owner'] is None or producer['closed']: continue
        alive = owner_alive(producer['owner'])
        observations[pid] = {'observed_owner_alive': alive, 'observed_at': utcnow()}
        if not alive:
            producer.update(status='interrupted', closed=True, reason='owner_missing')
            for task in data['tasks'].values():
                if (task['producer'] == pid or task['owner'] == producer['owner']) and task['status'] == 'running': task.update(status='interrupted', reason='owner_missing')
    if observations: settle_run(data)
    if observation: data['observation'] = observations
    return data

def observe(output):
    plan = read_plan(output)
    data = read_snapshot(output)
    if data['run_id'] != plan['run_id']: raise PlanMismatchError('plan and snapshot run IDs differ')
    return mark_orphans(data, observation=True)

class FileStore:
    def __init__(self, output, *, shared=False, producer='root'):
        self.path = Path(output)
        self.shared, self.producer = shared, producer
        self.progress = self.events = self.lock_file = None
    def open(self):
        self.path.mkdir(parents=True, exist_ok=True)
        self.lock_file = (self.path / '.progress.lock').open('a+b')
    @contextmanager
    def locked(self, timeout=5.):
        import fcntl
        end = time.monotonic() + timeout
        while True:
            try: fcntl.flock(self.lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB); break
            except BlockingIOError:
                if time.monotonic() >= end: raise ProgressIOError('progress file lock timed out')
                time.sleep(.01)
        try: yield
        finally: fcntl.flock(self.lock_file.fileno(), fcntl.LOCK_UN)
    def initialize(self, plan, data):
        with self.locked():
            if any((self.path / name).exists() for name in OWNED): raise PlanMismatchError('progress output already exists; use resume explicitly')
            # The initialized plan is published last under the stable lock.
            self._replace(data)
            (self.path / 'progress.log').touch(exist_ok=False)
            (self.path / 'run.log').touch(exist_ok=False)
            with (self.path / 'plan.json').open('x', encoding='utf-8') as stream:
                json.dump(plan, stream, ensure_ascii=False, allow_nan=False)
        self.open_streams()
    def open_streams(self):
        if self.progress is None: self.progress = (self.path / 'progress.log').open('a', encoding='utf-8', buffering=1)
        if self.events is None: self.events = (self.path / 'run.log').open('a', encoding='utf-8', buffering=1)
    def _replace(self, data):
        partial = self.path / 'live_status.partial'
        try:
            with partial.open('w', encoding='utf-8') as stream:
                json.dump(data, stream, ensure_ascii=False, allow_nan=False)
                stream.flush()
            os.replace(partial, self.path / 'live_status.json')
        finally:
            try: partial.unlink(missing_ok=True)
            except OSError: pass
    def write(self, data, renderer, rows, *, logs=(), final=False, force=True):
        with self.locked():
            if self.shared:
                disk = mark_orphans(read_snapshot(self.path))
                owner = disk['producers'][self.producer]['owner']
                if owner != data['producers'][self.producer]['owner']: raise OwnershipError('shared owner changed')
                for key, task in data['tasks'].items():
                    if task['producer'] == self.producer: disk['tasks'][key] = task
                disk['producers'][self.producer] = data['producers'][self.producer]
                disk['text'].update(data['text'])
                disk['run']['attempt'] = max(disk['run']['attempt'], data['run']['attempt'])
                settle_run(disk)
                data = disk
            previous = read_snapshot(self.path)
            data['revision'] = previous['revision'] + 1
            data['updated_at'] = utcnow()
            now = time.time()
            draw = force or now - previous.get('last_frame_at', 0) >= data.get('interval', 2.)
            # Commit observations before touching the stream; a broken pipe cannot
            # discard the latest successfully received work counters.
            self._replace(data)
            if draw:
                renderer.drawn_height = previous.get('drawn_height', 0)
                renderer.render(data, rows, logs=logs, final=final and data['run']['closed'])
                data['drawn_height'] = renderer.drawn_height
                data['last_frame_at'] = now
            else:
                data['drawn_height'] = previous.get('drawn_height', 0)
                data['last_frame_at'] = previous.get('last_frame_at', 0)
            self.progress.flush()
            for message in logs: self.events.write(str(message) + '\n')
            self.events.flush()
            self._replace(data)
            return data
    def persist_failure(self, data):
        with self.locked():
            if self.shared:
                disk = read_snapshot(self.path)
                for key, task in data['tasks'].items():
                    if task['producer'] == self.producer: disk['tasks'][key] = task
                disk['producers'][self.producer] = data['producers'][self.producer]
                settle_run(disk)
                data = disk
            data['revision'] += 1
            data['updated_at'] = utcnow()
            self._replace(data)
            return data
    def close(self):
        for stream in (self.progress, self.events, self.lock_file):
            if stream is not None: stream.close()
        self.progress = self.events = self.lock_file = None
