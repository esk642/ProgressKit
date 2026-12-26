import io
import json
import multiprocessing as mp
import os
from pathlib import Path
import subprocess
import sys
import time
import pytest
from progresskit import Progress, TaskSpec
from progresskit.errors import InvalidProgressError, OwnershipError
from progresskit.shared import observe


def report_many(reporter, count):
    with reporter:
        task = reporter.task('work')
        with task.scope():
            for _ in range(count): task.advance()
            task.complete()


def report_failure(reporter):
    try:
        with reporter:
            with reporter.task('work').scope(): raise RuntimeError('worker exploded')
    except RuntimeError:
        pass


def test_spawn_saturation_exact_counter_and_cleanup():
    context = mp.get_context('spawn')
    with Progress(tasks=[TaskSpec('work', total=20000)], stream=io.StringIO(), interval=60) as p:
        reporter = p.sender('worker')
        child = context.Process(target=report_many, args=(reporter, 20000)); child.start(); child.join(15)
        if child.is_alive(): child.terminate(); child.join(); pytest.fail('reporter hung')
        assert child.exitcode == 0
        p.flush()
        assert p.task('work').snapshot().current == 20000
        assert p.task('work').snapshot().status == 'completed'
    assert not p._thread.is_alive()


@pytest.mark.parametrize('log_events', [False, True])
def test_spawn_original_worker_exception_is_recorded(log_events):
    context = mp.get_context('spawn')
    stream = io.StringIO()
    with Progress(tasks=[TaskSpec('work')], stream=stream, log_events=log_events) as p:
        child = context.Process(target=report_failure, args=(p.sender('worker'),)); child.start(); child.join(10)
        if child.is_alive(): child.terminate(); child.join(); pytest.fail('reporter hung')
        assert child.exitcode == 0
        p.flush()
        assert p.task('work').snapshot().error.message == 'worker exploded'
    assert p.snapshot().run.status == 'failed'
    assert ('producer=worker task=work' in stream.getvalue()) is log_events
    assert stream.getvalue().count('RuntimeError: worker exploded') == (2 if log_events else 1)


def test_shared_task_event_setting_survives_join_and_resume(tmp_path):
    Progress.create_shared(tmp_path, tasks=[TaskSpec('a', total=3, producer='cpu')],
                           run_id='r', log_events=False)
    with Progress.join(tmp_path, producer='cpu', run_id='r') as p:
        p.task('a').phase('fit', total=3)
        p.task('a').advance()
    with Progress.join(tmp_path, producer='cpu', run_id='r', resume=True) as p:
        p.task('a').restore(current=1)
        p.task('a').advance(2)
        p.task('a').complete()
        p.log('saved result')
    assert observe(tmp_path)['run']['successful']
    log = (tmp_path / 'run.log').read_text()
    assert 'task=a' not in log and 'INFO saved result' in log


def test_shared_compact_log_settings_survive_join(tmp_path):
    Progress.create_shared(tmp_path, tasks=[TaskSpec('a', producer='cpu')],
                           run_id='r', log_events=False,
                           log_format='compact', wrap_logs=False)
    with Progress.join(tmp_path, producer='cpu', run_id='r') as p:
        p.log('saved result')
        p.task('a').complete()
    log = (tmp_path / 'run.log').read_text()
    assert log == 'saved result\n'


def test_shared_legacy_plan_uses_standard_log_defaults(tmp_path):
    Progress.create_shared(tmp_path, tasks=[TaskSpec('a', producer='cpu')], run_id='r')
    path = tmp_path / 'plan.json'
    plan = json.loads(path.read_text())
    plan.pop('log_format')
    plan.pop('wrap_logs')
    path.write_text(json.dumps(plan))
    with Progress.join(tmp_path, producer='cpu', run_id='r') as p:
        p.log('saved result')
        p.task('a').complete()
    assert 'INFO saved result' in (tmp_path / 'run.log').read_text()


@pytest.mark.parametrize('key,value', [('log_format', 'bad'), ('wrap_logs', 0)])
def test_shared_invalid_log_settings_are_rejected(tmp_path, key, value):
    Progress.create_shared(tmp_path, tasks=[TaskSpec('a', producer='cpu')], run_id='r')
    path = tmp_path / 'plan.json'
    plan = json.loads(path.read_text())
    plan[key] = value
    path.write_text(json.dumps(plan))
    with pytest.raises(InvalidProgressError, match=key):
        with Progress.join(tmp_path, producer='cpu', run_id='r'):
            pass


def test_shared_old_plan_defaults_to_task_events(tmp_path):
    Progress.create_shared(tmp_path, tasks=[TaskSpec('a', producer='cpu')], run_id='r')
    path = tmp_path / 'plan.json'
    plan = json.loads(path.read_text())
    plan.pop('log_events', None)
    path.write_text(json.dumps(plan))
    with Progress.join(tmp_path, producer='cpu', run_id='r') as p:
        p.task('a').complete()
    assert 'task=a attempt=1 completed' in (tmp_path / 'run.log').read_text()


def test_shared_plan_rejects_non_bool_log_events(tmp_path):
    Progress.create_shared(tmp_path, tasks=[TaskSpec('a', producer='cpu')], run_id='r')
    path = tmp_path / 'plan.json'
    plan = json.loads(path.read_text())
    plan['log_events'] = 0
    path.write_text(json.dumps(plan))
    with pytest.raises(InvalidProgressError, match='log_events'):
        with Progress.join(tmp_path, producer='cpu', run_id='r'):
            pass


def test_independent_producers_overlap_and_preserve_success(tmp_path):
    Progress.create_shared(tmp_path, tasks=[TaskSpec('a', total=30, producer='cpu'), TaskSpec('b', total=30, producer='gpu')], run_id='parallel', interval=.05)
    code = '''
import sys,time
from progresskit import Progress
with Progress.join(sys.argv[1],producer=sys.argv[2],run_id='parallel') as p:
    t=p.task(sys.argv[3]); t.start()
    for i in range(30):
        t.advance(); time.sleep(.005)
    t.complete()
'''
    children = [subprocess.Popen([sys.executable, '-c', code, str(tmp_path), lane, task]) for lane, task in [('cpu','a'),('gpu','b')]]
    try:
        for child in children: assert child.wait(10) == 0
    finally:
        for child in children:
            if child.poll() is None: child.kill(); child.wait()
    data = observe(tmp_path)
    assert data['summary']['completed'] == 2
    assert data['run']['successful'] and data['run']['closed']
    assert data['tasks']['a']['current'] == data['tasks']['b']['current'] == 30


def test_shared_owner_collision_and_resume(tmp_path):
    Progress.create_shared(tmp_path, tasks=[TaskSpec('a', total=10, producer='cpu')], run_id='r')
    with Progress.join(tmp_path, producer='cpu', run_id='r') as p:
        p.task('a').advance(8)
        with pytest.raises(OwnershipError): Progress.join(tmp_path, producer='cpu', run_id='r', resume=True).start()
    with Progress.join(tmp_path, producer='cpu', run_id='r', resume=True) as p:
        p.task('a').restore(current=5); p.task('a').advance(5); p.task('a').complete()
    assert observe(tmp_path)['run']['successful']


def test_killed_producer_observation_is_read_only(tmp_path):
    Progress.create_shared(tmp_path, tasks=[TaskSpec('a', producer='cpu')], run_id='r')
    code = '''
import sys,time
from progresskit import Progress
p=Progress.join(sys.argv[1],producer='cpu',run_id='r').start()
p.task('a').start(); p.flush()
print('ready',flush=True)
time.sleep(60)
'''
    child = subprocess.Popen([sys.executable, '-c', code, str(tmp_path)], stdout=subprocess.PIPE, text=True)
    try:
        assert child.stdout.readline().strip() == 'ready'
        child.kill(); child.wait(5)
        before = (tmp_path/'live_status.json').read_bytes()
        data = observe(tmp_path)
        assert data['tasks']['a']['status'] == 'interrupted'
        assert data['run']['closed']
        assert data['observation']['cpu']['observed_owner_alive'] is False
        assert (tmp_path/'live_status.json').read_bytes() == before
    finally:
        if child.poll() is None: child.kill(); child.wait()
        child.stdout.close()


def test_shared_first_close_does_not_finish_global_line(tmp_path):
    Progress.create_shared(tmp_path, tasks=[TaskSpec('a', producer='cpu'), TaskSpec('b', producer='gpu')], run_id='r')
    p = Progress.join(tmp_path, producer='cpu', run_id='r').start()
    p.task('a').complete()
    p.close()
    data = (tmp_path/'progress.log').read_bytes()
    assert not data.endswith(b'\n')
    assert observe(tmp_path)['run']['closed'] is False
    with Progress.join(tmp_path, producer='gpu', run_id='r') as q: q.task('b').complete()
    assert (tmp_path/'progress.log').read_bytes().endswith(b'\n')


def report_wait_and_fail(reporter, ready, release):
    from progresskit.errors import ProgressUnavailableError
    try:
        reporter.task('work').start()
        ready.set(); release.wait(5)
        reporter.flush(timeout=2)
    except ProgressUnavailableError:
        return
    raise AssertionError('expected unavailable parent')


def test_renderer_failure_reaches_spawn_with_bounded_wait(monkeypatch):
    context = mp.get_context('spawn')
    ready, release = context.Event(), context.Event()
    p = Progress(tasks=[TaskSpec('work')], stream=io.StringIO(), interval=.05).start()
    child = context.Process(target=report_wait_and_fail, args=(p.sender('worker'), ready, release))
    child.start()
    try:
        assert ready.wait(5)
        def broken(*args, **kwargs): raise BrokenPipeError('renderer failed')
        monkeypatch.setattr(p._renderers[0], 'render', broken)
        with pytest.raises(OSError): p.flush()
        release.set(); child.join(5)
        assert not child.is_alive() and child.exitcode == 0
    finally:
        if child.is_alive(): child.terminate(); child.join()
        with pytest.raises(OSError): p.close()


def test_logical_worker_can_reuse_id_only_after_close_ack():
    context = mp.get_context('spawn')
    with Progress(tasks=[TaskSpec('work', total=3), TaskSpec('next', total=0)], stream=io.StringIO()) as p:
        sender = p.sender('worker', task_ids=['work'])
        with pytest.raises(OwnershipError): p.sender('worker', task_ids=['next'])
        child = context.Process(target=report_many, args=(sender, 3)); child.start(); child.join(5)
        assert child.exitcode == 0
        with p.sender('worker', task_ids=['next']) as next_sender: next_sender.task('next').complete()
        assert p.snapshot().summary.completed == 2


def test_four_active_tasks_preserve_phase_and_epoch():
    from progresskit import ActiveRow
    with Progress(tasks=[TaskSpec(str(i)) for i in range(4)], rows=[ActiveRow(str(i), producer=str(i)) for i in range(4)], stream=io.StringIO()) as p:
        senders = [p.sender(str(i), task_ids=[str(i)]) for i in range(4)]
        try:
            for i, sender in enumerate(senders): sender.task(str(i)).phase('fit', fields={'epoch': i})
            p.flush()
            assert p.snapshot().summary.active == 4
            assert [p.task(str(i)).snapshot().fields.epoch for i in range(4)] == list(range(4))
            for i,sender in enumerate(senders): sender.task(str(i)).complete()
        finally:
            for sender in senders: sender.close()


def test_shared_failure_save_preserves_other_producer(tmp_path, monkeypatch):
    Progress.create_shared(tmp_path, tasks=[TaskSpec('a', producer='cpu'), TaskSpec('b', producer='gpu')], run_id='r')
    p = Progress.join(tmp_path, producer='cpu', run_id='r').start()
    with Progress.join(tmp_path, producer='gpu', run_id='r') as q: q.task('b').complete()
    def broken(*args, **kwargs): raise OSError('disk failed')
    monkeypatch.setattr(p._store, 'write', broken)
    with pytest.raises(OSError): p.close()
    saved = json.loads((tmp_path/'live_status.json').read_text())
    assert saved['tasks']['b']['status'] == 'completed'
    assert saved['producers']['gpu']['status'] == 'completed'
    assert saved['run']['status'] == 'failed'


def test_reporter_eta_override_reaches_parent():
    with Progress(tasks=[TaskSpec('work', total=10)], stream=io.StringIO()) as p:
        with p.sender('worker') as reporter:
            reporter.task('work').update(current=1, eta_seconds=12)
            reporter.flush()
            assert p.task('work').snapshot().eta_seconds == 12
            assert p.task('work').snapshot().eta_source == 'provided'


@pytest.mark.skipif(sys.platform != 'linux', reason='Linux process-reaping test')
def test_spawn_reports_parent_death_without_orphan_resource(tmp_path):
    # Subreaping is confined to this test subprocess, never the pytest host.
    script = tmp_path/'parent_loss.py'
    script.write_text('''
import ctypes, io, multiprocessing as mp, os, signal, sys, time
from pathlib import Path
from progresskit import Progress, TaskSpec
from progresskit.errors import ProgressUnavailableError

def worker(reporter, ready, result):
    reporter.task('work').start()
    ready.set()
    try:
        while True:
            reporter.flush(timeout=.5)
            time.sleep(.05)
    except ProgressUnavailableError:
        Path(result).write_text('unavailable')

def parent(connection, result):
    ctx = mp.get_context('spawn')
    p = Progress(tasks=[TaskSpec('work')], stream=io.StringIO()).start()
    ready = ctx.Event()
    child = ctx.Process(target=worker, args=(p.sender('worker'), ready, result))
    child.start()
    if not ready.wait(5): raise RuntimeError('worker not ready')
    connection.send(child.pid)
    time.sleep(60)

if __name__ == '__main__':
    assert ctypes.CDLL(None).prctl(36, 1, 0, 0, 0) == 0
    ctx = mp.get_context('spawn'); recv, send = ctx.Pipe(False)
    result = sys.argv[1]
    process = ctx.Process(target=parent, args=(send, result)); process.start()
    child_pid = None
    try:
        assert recv.poll(8)
        child_pid = recv.recv()
        os.kill(process.pid, signal.SIGKILL); process.join(5)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            pid, status = os.waitpid(child_pid, os.WNOHANG)
            if pid:
                child_pid = None
                assert os.waitstatus_to_exitcode(status) == 0
                break
            time.sleep(.02)
        assert child_pid is None, 'worker did not exit'
        assert Path(result).read_text() == 'unavailable'
    finally:
        if process.is_alive(): process.kill(); process.join()
        if child_pid:
            os.kill(child_pid, signal.SIGKILL); os.waitpid(child_pid, 0)
        recv.close(); send.close()
''')
    result = subprocess.run([sys.executable, str(script), str(tmp_path/'result')], capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stderr


def test_closed_reporters_retire_ack_fds_and_channels():
    with Progress(tasks=[], stream=io.StringIO()) as p:
        with p.sender('worker', task_ids=[]): pass
        baseline = len(os.listdir('/proc/self/fd'))
        for _ in range(20):
            with p.sender('worker', task_ids=[]): pass
        assert len(p._transport.channels) == 0
        assert len(os.listdir('/proc/self/fd')) <= baseline + 1
