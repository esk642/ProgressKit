import io
import json
import pytest
from progresskit.api import Progress, track
from progresskit.state import TaskSpec
from progresskit.errors import InvalidProgressError, ClosedProgressError


def test_count_is_not_completion_and_snapshot_is_detached():
    with Progress(tasks=[TaskSpec('a', total=2)], backend='null') as p:
        t = p.task('a'); t.advance(2)
        s = p.snapshot()
        assert s.tasks['a'].status == 'running'
        assert s.summary.completed == 0
        with pytest.raises((AttributeError, TypeError)): s.summary.completed = 5
        t.complete()
        assert s.summary.completed == 0
        assert p.snapshot().summary.successful is False
    assert p.snapshot().summary.successful is True
    with pytest.raises(ClosedProgressError): t.advance()


def test_phase_restore_validation():
    with Progress(tasks=[TaskSpec('a', total=10)], backend='null') as p:
        t = p.task('a'); t.restore(current=6); t.advance(2)
        with pytest.raises(InvalidProgressError): t.restore(current=2)
        with pytest.raises(InvalidProgressError): t.update(current=7)
        with pytest.raises(InvalidProgressError): t.complete()
        for value in (True, -1, float('nan'), float('inf')):
            with pytest.raises(InvalidProgressError): t.advance(value)
        t.phase('epoch', total=50, total_kind='limit', fields={'epoch': 1})
        t.advance(3)
        with pytest.raises(InvalidProgressError): t.complete()
        t.complete(reason='early_stop'); t.complete(reason='early_stop')
        t.restore(current=0, total=1); t.advance(); t.complete()
        assert t.snapshot().attempt == 3


def test_track_exhaustion_break_unknown_and_initial():
    items = track([1, 2], initial=3, backend='null')
    with items: assert list(items) == [1, 2]
    assert items.task.snapshot().current == 5
    assert items.task.snapshot().status == 'completed'
    items = track(iter([1, 2]), backend='null')
    with items:
        for _ in items: break
    assert items.task.snapshot().current == 0
    assert items.task.snapshot().status == 'interrupted'
    items = track(iter([]), backend='null')
    assert list(items) == []
    assert items.task.snapshot().total == 0


def test_scope_preserves_original_after_terminal():
    p = Progress(tasks=[TaskSpec('a')], backend='null')
    with pytest.raises(RuntimeError, match='save failed'):
        with p:
            with p.task('a').scope() as t:
                t.complete()
                raise RuntimeError('save failed')
    assert p.snapshot().tasks['a'].status == 'completed'
    assert p.snapshot().run.status == 'failed'


def test_file_resume_uses_checkpoint(tmp_path):
    with Progress(tasks=[TaskSpec('a', total=100)], output=tmp_path) as p:
        p.task('a').update(current=90)
    with Progress(output=tmp_path, resume=True) as p:
        assert p.task('a').snapshot().reason == 'awaiting_restore'
        p.task('a').restore(current=60)
        assert p.task('a').snapshot().current == 60
        assert p.task('a').snapshot().rate is None
        p.task('a').update(current=100); p.task('a').complete()
    saved = json.loads((tmp_path / 'live_status.json').read_text())
    assert saved['run']['successful']
    assert not (tmp_path / 'live_status.partial').exists()


def test_task_track_does_not_complete():
    with Progress(tasks=[TaskSpec('a')], backend='null') as p:
        t = p.task('a')
        with t.track([1, 2]) as items: list(items)
        assert t.snapshot().current == 2
        assert t.snapshot().status == 'running'
        t.phase('save'); t.complete()


@pytest.mark.parametrize('error, status', [
    (OSError('result save failed'), 'failed'),
    (KeyboardInterrupt(), 'interrupted'),
])
def test_track_context_records_errors_after_loop_exhaustion(tmp_path, error, status):
    items = track([1, 2], output=tmp_path)
    with pytest.raises(type(error)) as raised:
        with items:
            assert list(items) == [1, 2]
            raise error
    assert raised.value is error
    saved = json.loads((tmp_path / 'live_status.json').read_text())
    assert saved['tasks']['track']['status'] == 'completed'
    assert saved['tasks']['track']['current'] == 2
    assert saved['run']['status'] == status
    assert saved['run']['closed'] and not saved['run']['successful']


def test_task_track_context_records_error_after_loop_exhaustion():
    with Progress(tasks=[TaskSpec('a')], backend='null') as p:
        with pytest.raises(OSError, match='result save failed'):
            with p.task('a').track([1, 2]) as items:
                assert list(items) == [1, 2]
                raise OSError('result save failed')
        assert p.task('a').snapshot().status == 'failed'
    assert p.snapshot().run.status == 'failed'


def test_final_save_failure_marks_run_failed(tmp_path, monkeypatch):
    p = Progress(tasks=[TaskSpec('a')], output=tmp_path).start()
    p.task('a').complete()
    def fail(*args, **kwargs): raise OSError('disk unavailable')
    monkeypatch.setattr(p._store, 'write', fail)
    with pytest.raises(OSError): p.close()
    assert p.snapshot().summary.completed == 1
    assert p.snapshot().run.status == 'failed'
    assert not p.snapshot().summary.successful


def test_high_rate_eta_remains_available_with_bounded_samples(monkeypatch):
    from progresskit import state
    from progresskit.style import Estimation
    clock = [0.]
    monkeypatch.setattr(state.time, 'monotonic', lambda: clock[0])
    task = state.TaskState(TaskSpec('work', total=100000), 1, Estimation())
    task.apply('start')
    for i in range(1, 10001):
        clock[0] = i / 1000.
        task.apply('update', current=i)
    assert len(task.samples) <= 256
    assert task.snapshot()['rate'] == pytest.approx(1000.)
    assert task.snapshot()['eta_seconds'] == pytest.approx(90.)


def test_file_snapshot_survives_renderer_failure(tmp_path, monkeypatch):
    p = Progress(tasks=[TaskSpec('a', total=10)], output=tmp_path).start()
    p.task('a').update(current=7)
    def broken(*args, **kwargs): raise BrokenPipeError('display gone')
    monkeypatch.setattr(p._renderers[0], 'render', broken)
    with pytest.raises(OSError): p.flush()
    assert json.loads((tmp_path/'live_status.json').read_text())['tasks']['a']['current'] == 7
    with pytest.raises(OSError): p.close()


def test_null_bad_restore_phase_rejected():
    with Progress(tasks=[TaskSpec('a')], backend='null') as p:
        with pytest.raises(InvalidProgressError): p.task('a').restore(current=0, phase=123)


def test_track_external_exception_and_nested_track():
    items = track([1,2], backend='null')
    with pytest.raises(RuntimeError):
        with items:
            for _ in items: raise RuntimeError('consumer')
    assert items.task.snapshot().current == 0
    assert items.task.snapshot().status == 'failed'
    with Progress(tasks=[TaskSpec('a')], backend='null') as p:
        with p.task('a').track([1]) as iterator:
            with pytest.raises(InvalidProgressError): iter(p.task('a').track([2]))
            with pytest.raises(InvalidProgressError): p.task('a').phase('other')
            list(iterator)


def test_same_task_thread_advances_are_exact():
    from concurrent.futures import ThreadPoolExecutor
    with Progress(tasks=[TaskSpec('a', total=4000)], backend='null') as p:
        t = p.task('a')
        def work():
            for _ in range(1000): t.advance()
        with ThreadPoolExecutor(4) as pool: list(pool.map(lambda _: work(), range(4)))
        assert t.snapshot().current == 4000
        t.complete()


def test_null_boundary_events_do_not_accumulate_logs():
    with Progress(tasks=[TaskSpec('a')], backend='null') as p:
        for i in range(100): p.task('a').phase(str(i))
        assert not p._logs


@pytest.mark.parametrize('log_events', [False, True])
def test_task_event_logging_preserves_explicit_logs_and_errors(tmp_path, log_events):
    with Progress(tasks=[TaskSpec('a')], output=tmp_path, log_events=log_events) as p:
        task = p.task('a')
        task.phase('fit')
        task.fail(RuntimeError('task fault'))
        p.log('checkpoint notice', task_id='a')
        p.fail(RuntimeError('run fault'))
    log = (tmp_path / 'run.log').read_text()
    assert ('task=a attempt=' in log) is log_events
    assert ('RuntimeError: task fault' in log) is log_events
    assert 'INFO task=a checkpoint notice' in log
    assert 'ERROR RuntimeError: run fault' in log
    saved = json.loads((tmp_path / 'live_status.json').read_text())
    assert saved['tasks']['a']['error']['message'] == 'task fault'
    assert saved['run']['status'] == 'failed'


def test_task_events_are_logged_by_default():
    stream = io.StringIO()
    with Progress(tasks=[TaskSpec('a')], stream=stream) as p:
        p.task('a').phase('fit')
        p.task('a').complete()
    assert 'task=a attempt=1 phase' in stream.getvalue()
    assert 'task=a attempt=1 completed' in stream.getvalue()


def test_compact_logs_preserve_messages_severity_and_task_context():
    stream = io.StringIO()
    with Progress(tasks=[TaskSpec('a')], stream=stream, backend='terminal',
                  mode='line', log_events=False, log_format='compact',
                  wrap_logs=False) as p:
        path = '/long/' + 'segment-' * 20 + 'result.csv'
        p.log('입력: ' + path)
        p.log('공간 부족', level='WARNING', task_id='a')
        p.task('a').complete()
    output = stream.getvalue()
    assert '입력: ' + path + '\n' in output
    assert 'WARNING task=a 공간 부족\n' in output
    assert 'INFO 입력:' not in output
    assert 'task=a attempt=' not in output


def test_compact_error_retains_traceback_without_wrapping():
    stream = io.StringIO()
    with pytest.raises(RuntimeError, match='failed'):
        with Progress(tasks=[TaskSpec('a')], stream=stream, backend='terminal',
                      log_events=False, log_format='compact', wrap_logs=False):
            raise RuntimeError('failed ' + 'x' * 100)
    output = stream.getvalue()
    assert 'Traceback (most recent call last):' in output
    assert 'RuntimeError: failed ' + 'x' * 100 in output


def test_compact_file_stream_keeps_blank_lines_and_long_paths(tmp_path):
    path = '/input/' + 'part-' * 30 + 'data.csv'
    with Progress(tasks=[TaskSpec('a')], output=tmp_path, log_events=False,
                  log_format='compact', wrap_logs=False) as p:
        p.log('읽기 시작')
        p.log('')
        p.log(path)
        p.task('a').complete()
    assert (tmp_path / 'run.log').read_text() == '읽기 시작\n\n' + path + '\n'
    assert path + '\n' in (tmp_path / 'progress.log').read_text()


def test_log_format_and_wrap_validation():
    with pytest.raises(InvalidProgressError, match='log_format'):
        Progress(backend='null', log_format='unknown')
    with pytest.raises(InvalidProgressError, match='wrap_logs'):
        Progress(backend='null', wrap_logs=0)


@pytest.mark.parametrize('value', [None, 0, 1, 'false'])
def test_log_events_requires_bool(value):
    with pytest.raises(InvalidProgressError, match='log_events'):
        Progress(backend='null', log_events=value)


def test_estimation_override_resets_at_phase():
    with Progress(tasks=[TaskSpec('a', total=10)], backend='null') as p:
        t = p.task('a'); t.update(eta_seconds=12)
        assert t.snapshot().eta_seconds == 12 and t.snapshot().eta_source == 'provided'
        t.update(eta_seconds=None)
        assert t.snapshot().eta_seconds is None and t.snapshot().eta_source == 'provided'
        t.phase('next')
        assert t.snapshot().eta_source == 'window'


def test_start_failure_cleans_stream_and_partial(tmp_path, monkeypatch):
    from progresskit.shared import FileStore
    original = FileStore._replace
    def failed(self, data):
        original(self, data)
        raise OSError('start write failure')
    monkeypatch.setattr(FileStore, '_replace', failed)
    p = Progress(tasks=[TaskSpec('a')], output=tmp_path)
    with pytest.raises(OSError): p.start()
    assert p._store.lock_file is None
    assert not (tmp_path/'live_status.partial').exists()


def test_direct_task_preserves_declared_logical_producer():
    from progresskit import ActiveRow
    with Progress(tasks=[TaskSpec('a', producer='cpu')], rows=[ActiveRow('cpu', producer='cpu')], backend='null') as p:
        t = p.task('a'); t.start(); t.phase('fit'); t.advance(); t.complete()
        assert t.snapshot().producer == 'cpu'


@pytest.mark.parametrize('damage', ['missing_summary', 'nan_counter', 'bad_owner', 'missing_task_field'])
def test_snapshot_reader_validates_required_fields(tmp_path, damage):
    from progresskit.shared import observe
    with Progress(tasks=[TaskSpec('a')], output=tmp_path): pass
    path = tmp_path/'live_status.json'
    data = json.loads(path.read_text())
    if damage == 'missing_summary': del data['summary']['completed']
    if damage == 'nan_counter': data['tasks']['a']['current'] = float('nan')
    if damage == 'bad_owner': data['producers']['root']['owner'] = {'pid': 1}
    if damage == 'missing_task_field': del data['tasks']['a']['phase_generation']
    path.write_text(json.dumps(data))
    from progresskit.errors import ProgressError
    with pytest.raises(ProgressError): observe(tmp_path)


def test_eta_fallback_uses_phase_start_and_marks_stale(monkeypatch):
    from progresskit import state
    from progresskit.style import Estimation
    clock = [0.]
    monkeypatch.setattr(state.time, 'monotonic', lambda: clock[0])
    task = state.TaskState(TaskSpec('work', total=100), 1, Estimation(rate_window=10, stale_after=10))
    task.apply('phase', name='work', current=20, total=100)
    clock[0] = 20.
    task.apply('update', current=30)
    snap = task.snapshot()
    assert snap['eta_source'] == 'phase'
    assert snap['eta_seconds'] == pytest.approx(140.)
    clock[0] = 40.
    snap = task.snapshot()
    assert snap['eta_source'] == 'phase_stale'
    assert snap['eta_seconds'] == pytest.approx(280.)


def test_eta_resume_counts_only_new_progress(monkeypatch):
    from progresskit import state
    from progresskit.style import Estimation
    clock = [0.]
    monkeypatch.setattr(state.time, 'monotonic', lambda: clock[0])
    task = state.TaskState(TaskSpec('work', total=100), 1, Estimation())
    task.apply('restore', current=40)
    clock[0] = 10.
    assert task.snapshot()['eta_seconds'] is None
    task.apply('update', current=50)
    assert task.snapshot()['eta_seconds'] == pytest.approx(50.)
    task.apply('phase', name='unknown', total=None)
    clock[0] = 20.
    task.apply('update', current=10)
    assert task.snapshot()['eta_seconds'] is None


def test_loaded_phase_fallback_advances_with_elapsed_time(monkeypatch):
    from progresskit import state
    from progresskit.style import Estimation
    clock = [0.]
    monkeypatch.setattr(state.time, 'monotonic', lambda: clock[0])
    source = state.TaskState(TaskSpec('work', total=100), 1, Estimation())
    source.apply('restore', current=40)
    clock[0] = 10.
    source.apply('update', current=50)
    remote = state.TaskState(source.spec, 1, Estimation())
    remote.load(source.snapshot())
    clock[0] = 20.
    assert remote.snapshot()['eta_seconds'] == pytest.approx(100.)
    remote.apply('update', current=60)
    assert remote.snapshot()['eta_seconds'] == pytest.approx(40.)
