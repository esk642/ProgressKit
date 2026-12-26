"""CLI must observe actual persisted state, and never own the workload."""
import json
import os
import fcntl
import pty
import select
import struct
import subprocess
import sys
import termios
import time

import pytest
from wcwidth import wcswidth

from progresskit import Progress, TaskSpec


def run_cli(*args):
    return subprocess.run([sys.executable, "-m", "progresskit", *map(str, args)],
                          capture_output=True, text=True, timeout=10)


def test_status_reads_completed_run_and_preserves_files(tmp_path):
    with Progress(tasks=[TaskSpec("convert", total=2)], output=tmp_path) as view:
        task = view.task("convert")
        task.advance(2)
        task.complete()
    before = (tmp_path / "live_status.json").read_bytes()
    result = run_cli("status", tmp_path, "--json")
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)
    assert data["summary"]["completed"] == 1
    assert data["run"]["successful"] is True
    assert (tmp_path / "live_status.json").read_bytes() == before


def test_watch_exits_only_after_run_close(tmp_path):
    with Progress(tasks=[TaskSpec("fit", total=1)], output=tmp_path) as view:
        view.task("fit").advance()
        view.task("fit").complete()
        view.flush()
        viewer = subprocess.Popen([sys.executable, "-m", "progresskit", "watch",
                                   str(tmp_path), "--interval", "0.05"],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            time.sleep(0.2)
            assert viewer.poll() is None, "Task completion is not run completion"
        except BaseException:
            viewer.terminate()
            viewer.communicate(timeout=5)
            raise
    try:
        out, err = viewer.communicate(timeout=5)
        assert viewer.returncode == 0, err
        assert "completed" in out or "완료" in out
        assert "\x1b" not in out
    finally:
        if viewer.poll() is None:
            viewer.terminate()
            viewer.communicate(timeout=5)


def test_status_missing_or_invalid_schema_is_error(tmp_path):
    missing = run_cli("status", tmp_path)
    assert missing.returncode == 2
    assert missing.stderr
    with Progress(tasks=[], output=tmp_path):
        pass
    state = json.loads((tmp_path / "live_status.json").read_text())
    state["schema"] = 999
    (tmp_path / "live_status.json").write_text(json.dumps(state))
    invalid = run_cli("status", tmp_path, "--json")
    assert invalid.returncode == 2
    assert invalid.stderr


def test_watch_failed_run_is_successful_observation(tmp_path):
    with Progress(tasks=[TaskSpec("job")], output=tmp_path) as view:
        view.task("job").fail("training failed")
    result = run_cli("watch", tmp_path)
    assert result.returncode == 0, result.stderr
    assert "failed" in result.stdout or "실패" in result.stdout


def test_version_has_no_output_artifacts(tmp_path):
    result = subprocess.run([sys.executable, "-m", "progresskit", "--version"],
                            cwd=tmp_path, capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    assert "1.0.0" in result.stdout
    assert not list(tmp_path.iterdir())


def test_status_scrolls_all_tasks_on_short_terminal_and_fits_width(tmp_path):
    tasks = [TaskSpec(f"task{i}", total=1) for i in range(6)]
    with Progress(tasks=tasks, output=tmp_path) as view:
        for task in tasks:
            view.task(task.id).advance()
            view.task(task.id).complete()
    master, slave = pty.openpty()
    try:
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 4, 45, 0, 0))
        result = subprocess.run([sys.executable, "-m", "progresskit", "status", str(tmp_path)],
                                stdout=slave, stderr=subprocess.PIPE, timeout=5)
        output = bytearray()
        while select.select([master], [], [], 0.05)[0]:
            output.extend(os.read(master, 65536))
        assert result.returncode == 0, result.stderr
        lines = output.decode("utf8").splitlines()
        assert len(lines) == 7
        for task in tasks:
            assert any(task.id in line for line in lines)
        assert all(wcswidth(line) <= 44 for line in lines)
        assert "\x1b" not in output.decode("utf8")
    finally:
        os.close(master)
        os.close(slave)


@pytest.mark.parametrize("command", [("watch",), ("status",), ("status", "--json")])
@pytest.mark.parametrize("unbuffered", [False, True])
def test_closed_stdout_pipe_exits_cleanly(tmp_path, command, unbuffered):
    with Progress(tasks=[], output=tmp_path):
        pass
    read_fd, write_fd = os.pipe()
    os.close(read_fd)
    try:
        args = [sys.executable] + (["-u"] if unbuffered else [])
        args += ["-m", "progresskit", command[0], str(tmp_path), *command[1:]]
        result = subprocess.run(args, stdout=write_fd, stderr=subprocess.PIPE,
                                text=True, timeout=5)
        assert result.returncode == 0, result.stderr
        assert result.stderr == ""
    finally:
        os.close(write_fd)
