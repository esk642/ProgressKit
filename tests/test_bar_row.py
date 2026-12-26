"""BarRow: tqdm-shaped lines from a snapshot, without a clock."""
import io
import os

import pytest
from wcwidth import wcswidth

from progresskit import BarRow, InvalidProgressError, Progress, Style, TaskSpec
from progresskit.layout import format_rows, rows_from_dict, rows_to_dict


def line(language="ko", width=100, **task):
    data = dict(id="read", label="읽기", unit="B", current=1_200_000_000, total=2_000_000_000,
                status="running", elapsed_seconds=3.0, eta_seconds=2.0, rate=4e8) | task
    return format_rows({"tasks": {"read": data}}, [BarRow("read", language=language)],
                       Style(width=100, bar_width=20), width=width)[0]


def test_running_and_completed():
    assert line() == "읽기:  60%|████████████        | 1.20G/2.00G [3초 지남, 2초 남음, 400MB/s]"
    assert line("en") == "읽기:  60%|████████████        | 1.20G/2.00G [3s, 2s left, 400MB/s]"
    done = dict(status="completed", current=2_000_000_000, elapsed_seconds=8.0, eta_seconds=0.0)
    # The final speed is the average over the whole run, not the last window.
    assert line(**done) == "읽기: 100%|████████████████████| 2.00G/2.00G [8.0초, 250MB/s]"


def test_restored_work_does_not_count_as_speed():
    started = dict(phase_initial_current=800_000_000, phase_elapsed_seconds=4.0, elapsed_seconds=4.0)
    assert "[4s, 2s left, 100MB/s]" in line("en", rate=None, **started)
    assert line("en", rate=None, **(started | {"current": 800_000_000})).endswith("[4s, 2s left]")


def test_unfinished_states():
    assert "[3s, failed, 400MB/s]" in line("en", status="failed")
    assert "[1h 1m, 2m 5s left" in line("en", elapsed_seconds=3661, eta_seconds=125)
    assert "[대기 중]" in line(status="pending", current=0, elapsed_seconds=0, rate=None)
    assert "[3초 지나 멈춤, 400MB/s]" in line(status="failed")
    assert " 99%|" in line(current=1_999_999_999)
    assert "?%" in line(total=None, eta_seconds=None)
    assert "[1시간 1분 지남, 2분 5초 남음" in line(elapsed_seconds=3661, eta_seconds=125)


@pytest.mark.parametrize("width", range(1, 90))
def test_never_wider_than_the_terminal(width):
    assert wcswidth(line(width=width)) <= width


def test_narrow_line_keeps_numbers():
    assert line(width=60).endswith("1.20G/2.00G [3초 지남, 2초 남음, 400MB/s]")


def test_plan_round_trip_and_validation():
    rows = (BarRow("read", language="ko"),)
    assert rows_from_dict(rows_to_dict(rows)) == rows
    with pytest.raises(InvalidProgressError):
        BarRow("read", language="fr")
    with pytest.raises(InvalidProgressError):
        Progress(tasks=[TaskSpec("other")], rows=rows)


def test_drawn_by_progress():
    out = io.StringIO()
    with Progress(tasks=[TaskSpec("read", total=10, unit="B")], rows=[BarRow("read")],
                  stream=out, backend="terminal", log_events=False) as view:
        view.task("read").update(current=10)
        view.task("read").complete()
    assert "read: 100%|" in out.getvalue()


def test_unknown_terminal_size_shows_every_row(monkeypatch):
    monkeypatch.setattr("os.get_terminal_size", lambda fd: os.terminal_size((0, 0)))
    out = io.StringIO()
    out.fileno = lambda: 1
    names = ("read", "convert", "save")
    with Progress(tasks=[TaskSpec(n) for n in names], rows=[BarRow(n) for n in names],
                  stream=out, backend="terminal", log_events=False):
        pass
    assert all(f"{n}:" in out.getvalue() for n in names)
    lines = [line for line in out.getvalue().splitlines() if "%" in line]
    assert len({line.index("%") for line in lines}) == 1
