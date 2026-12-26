"""Execute documented programs against installed package, outside source cwd."""
import json
from pathlib import Path
import subprocess
import sys

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def call(name, *args, cwd):
    proc = subprocess.run([sys.executable, str(EXAMPLES / name), *map(str, args)],
                          cwd=cwd, capture_output=True, text=True, timeout=20)
    assert proc.returncode == 0, proc.stderr
    return proc


def state(path):
    return json.loads((path / "live_status.json").read_text())


def test_simple_and_checkpoint_resume(tmp_path):
    call("simple.py", "--output", tmp_path / "simple", cwd=tmp_path)
    data = state(tmp_path / "simple")
    assert data["tasks"]["track"]["current"] == 1000
    assert data["run"]["successful"]
    call("resume.py", tmp_path / "resume", cwd=tmp_path)
    data = state(tmp_path / "resume")
    assert data["tasks"]["rows"]["current"] == 100
    assert data["run"]["successful"]


def test_pipeline_preserves_source_byte_accounting(tmp_path):
    source = tmp_path / "input.txt"
    source.write_text("Straße\n한글 테스트\n", encoding="utf-8")
    dest = tmp_path / "output.txt"
    call("pipeline.py", source, dest, "--progress", tmp_path / "progress", cwd=tmp_path)
    assert dest.read_text() == "STRASSE\n한글 테스트\n"
    data = state(tmp_path / "progress")
    for task in data["tasks"].values():
        assert task["current"] == source.stat().st_size
        assert task["status"] == "completed"
    assert data["run"]["successful"]


def test_independent_commands_overlap_and_both_finish(tmp_path):
    output = tmp_path / "parallel"
    call("parallel.py", output, "prepare", cwd=tmp_path)
    workers = []
    try:
        for lane in ("cpu", "gpu"):
            workers.append(subprocess.Popen(
                [sys.executable, str(EXAMPLES / "parallel.py"), str(output), lane],
                cwd=tmp_path, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True))
        for worker in workers:
            _, err = worker.communicate(timeout=20)
            assert worker.returncode == 0, err
        data = state(output)
        assert data["summary"]["completed"] == 2
        assert data["run"]["closed"] and data["run"]["successful"]
        assert data["tasks"]["cpu"]["current"] == 1000
        assert data["tasks"]["gpu"]["current"] == 1000
    finally:
        for worker in workers:
            if worker.poll() is None:
                worker.terminate()
                worker.communicate(timeout=5)


def test_spawned_workers_report_to_one_parent(tmp_path):
    output = tmp_path / "workers"
    call("workers.py", output, cwd=tmp_path)
    data = state(output)
    assert data["run"]["successful"]
    assert data["summary"]["completed"] == 2
    assert all(task["current"] == 1000 for task in data["tasks"].values())
