"""Display contracts checked through bytes from a real POSIX PTY."""
import concurrent.futures
import dataclasses
import fcntl
import io
import os
import pty
import re
import select
import struct
import subprocess
import termios
import time

import pytest
from wcwidth import wcwidth, wcswidth


def modules():
    # Lazy import lets the first test report the missing implementation clearly.
    from progresskit import style
    from progresskit.layout import (ActiveRow, SummaryRow, TaskRow, TextRow,
                                    clean_text, fit_line, format_rows, log_lines,
                                    rows_from_dict, rows_to_dict)
    from progresskit.render import Renderer
    return locals()


def snapshot():
    task = dict(id="read", label="읽기", ordinal=1, producer="cpu",
                status="running", phase="train", current=4, total=10,
                total_kind="exact", unit="item", fields={"epoch": 2},
                metrics={"loss": 0.25}, rate=2, eta_seconds=3,
                elapsed_seconds=12, phase_elapsed_seconds=4)
    return dict(tasks={"read": task}, plan_sealed=True,
                run={"status": "running"},
                summary=dict(total=1, completed=0, active=1, failed=0,
                             interrupted=0, deferred=0, reused=0),
                text={"queue": {"queued": 3, "used": None}})


def test_display_modules_exist():
    assert modules()["Renderer"]


def test_styles_are_immutable_validated_and_serializable(tmp_path):
    m = modules(); style = m["style"]
    value = style.Style()
    assert value.to_dict() == dict(width=80, bar_width=16, color=False, number_precision=1)
    with pytest.raises(dataclasses.FrozenInstanceError):
        value.width = 100
    for kwargs in ({"width": 19}, {"width": True}, {"bar_width": -1},
                   {"color": 1}, {"number_precision": -1}):
        with pytest.raises(ValueError):
            style.Style(**kwargs)
    with pytest.raises(ValueError):
        style.resolve_style({"output": "somewhere"})
    path = tmp_path / "style.json"
    path.write_text('{"width": 100}', encoding="utf8")
    assert style.Style.from_file(path).width == 100
    assert style.Estimation().to_dict() == dict(rate_window=60.0, max_samples=256,
                                               stale_after=60.0)
    for kwargs in ({"rate_window": float("nan")}, {"max_samples": True},
                   {"max_samples": 2}, {"stale_after": 0}):
        with pytest.raises(ValueError):
            style.Estimation(**kwargs)


def test_style_context_nested_exception_and_thread_isolation():
    style = modules()["style"]
    with style.context({"width": 100}):
        assert style.resolve_style().width == 100
        with pytest.raises(RuntimeError):
            with style.context({"color": True}):
                assert style.resolve_style().width == 100
                raise RuntimeError("leave")
        assert style.resolve_style().color is False
        assert style.resolve_style({"width": 90}).width == 90
        with concurrent.futures.ThreadPoolExecutor(1) as executor:
            assert executor.submit(lambda: style.resolve_style().width).result() == 80
    assert style.resolve_style().width == 80


def test_rows_are_immutable_roundtrip_and_validate_columns_templates():
    m = modules()
    rows = [m["TaskRow"]("read"), m["SummaryRow"](),
            m["ActiveRow"]("cpu", producer="cpu", columns=["label", "status"]),
            m["TextRow"]("queue", template="Q={queued:d} used={used:.1f}")]
    assert m["rows_from_dict"](m["rows_to_dict"](rows)) == tuple(rows)
    assert rows[-1].keys == frozenset({"queued", "used"})
    with pytest.raises(dataclasses.FrozenInstanceError):
        rows[0].task_id = "other"
    with pytest.raises(ValueError):
        m["TaskRow"]("read", columns=["completed"])
    with pytest.raises(ValueError):
        m["SummaryRow"](columns=["phase"])
    for template in ("{x.attr}", "{x[0]}", "{x!r}", "{x:{width}}", "{}", "{x:s}"):
        with pytest.raises(ValueError):
            m["TextRow"]("bad", template=template)
    with pytest.raises(ValueError):
        m["rows_to_dict"]([m["TextRow"]("same", template="a"),
                              m["TextRow"]("same", template="b")])


def test_layout_count_status_unknown_limit_and_active_ambiguity():
    m = modules(); data = snapshot(); style = m["style"].Style(width=150)
    line = m["format_rows"](data, [m["TaskRow"]("read")], style)[0]
    assert "4/10 item" in line and "40.0%" in line and "running" in line
    data["tasks"]["read"].update(total=None, eta_seconds=None)
    line = m["format_rows"](data, [m["TaskRow"]("read")], style)[0]
    assert "4/? item" in line and "ETA --" in line and "--%" in line
    data["tasks"]["read"].update(total=50, total_kind="limit")
    assert "≤50" in m["format_rows"](data, [m["TaskRow"]("read")], style)[0]
    data["tasks"]["other"] = dict(data["tasks"]["read"], id="other")
    line = m["format_rows"](data, [m["ActiveRow"]("cpu", producer="cpu")], style)[0]
    assert "active=2" in line and "read" in line and "other" in line


def test_text_format_missing_and_type_error():
    m = modules(); rows = [m["TextRow"]("queue", template="Q={queued:d} U={used:.1f} X={missing:d}")]
    assert m["format_rows"](snapshot(), rows, m["style"].Style()) == ["Q=3 U=-- X=--"]
    data = snapshot(); data["text"]["queue"]["queued"] = "three"
    with pytest.raises(ValueError):
        m["format_rows"](data, rows, m["style"].Style())


def test_unicode_sanitization_truncation_and_log_wrapping():
    m = modules()
    assert m["clean_text"]("hi\x1b[2J\x1b]0;evil\x07\t한\n글\r\x00") == "hi  한 글 "
    assert m["clean_text"]("e\u0301") == "é"
    for text in ("한글" * 30, "e\u0301" * 30, "👩‍💻" * 30, "🇰🇷" * 30):
        clipped = m["fit_line"](text, 11)
        assert wcswidth(clipped) <= 11 and clipped.endswith("…")
        assert not clipped[:-1].endswith("\u200d")
        lines = m["log_lines"](text + "\ntraceback", 9)
        assert all(wcswidth(line) <= 9 for line in lines)
        assert "".join(lines).replace(" ", "") == m["clean_text"](text + "traceback").replace(" ", "")


def test_narrow_layout_preserves_status_and_identifier_before_extras():
    m = modules(); data = snapshot()
    task = data["tasks"]["read"]
    task.update(label="very long label that cannot fit", fields={"aux": "x" * 40},
                metrics={"loss": 0.12345})
    line = m["format_rows"](data, [m["TaskRow"]("read")], m["style"].Style(), width=25)[0]
    assert wcswidth(line) <= 25 and "running" in line and "…" in line
    assert "loss" not in line and "aux" not in line


def test_single_line_keeps_count_and_eta_as_values_get_wider():
    from progresskit import Progress, TaskSpec

    label = "Variance confirmation seed 974101"
    stream = io.StringIO()
    with Progress(tasks=[TaskSpec(label, total=2048, unit="group")],
                  stream=stream, backend="terminal", mode="line", log_events=False) as view:
        task = view.task(label)
        task.restore(current=0)
        for current, eta, shown in ((8, 1021, "17:01"), (16, 1021, "17:01"),
                                    (208, 3701, "01:01:41"), (2048, 0, "00:00")):
            task.update(current=current, eta_seconds=eta)
            view.refresh()
            frame = stream.getvalue().rsplit("\r\x1b[2K", 1)[-1]
            assert wcswidth(frame) <= 80
            assert label in frame and "running" in frame
            assert f"{current}/2048 group" in frame and f"ETA {shown}" in frame
        task.complete()


class Screen:
    """Small ANSI model: detects unwanted scrolling or leftover cells."""
    def __init__(self, width=80):
        self.width = width; self.rows = [[]]; self.row = self.col = 0
    def feed(self, text):
        tokens = re.split(r"(\x1b\[[0-9;]*[A-Za-z])", text)
        for token in tokens:
            if token.startswith("\x1b["):
                number = int(token[2:-1] or 1)
                if token.endswith("F"):
                    self.row = max(0, self.row-number); self.col = 0
                elif token.endswith("A"):
                    self.row = max(0, self.row-number)
                elif token.endswith("B"):
                    self.row += number
                elif token.endswith("K"):
                    self.rows[self.row] = []
                continue
            for char in token:
                if char == "\r": self.col = 0; continue
                if char == "\n":
                    self.row += 1
                    while len(self.rows) <= self.row: self.rows.append([])
                    continue
                size = max(0, wcwidth(char))
                if self.col + size > self.width:
                    self.row += 1; self.col = 0
                    while len(self.rows) <= self.row: self.rows.append([])
                row = self.rows[self.row]
                while len(row) < self.col + size: row.append(" ")
                if size:
                    row[self.col] = char
                    for i in range(1, size): row[self.col+i] = ""
                self.col += size
    @property
    def lines(self): return ["".join(row).rstrip() for row in self.rows]


class Terminal:
    def __init__(self, width=80, height=24):
        self.master, self.slave = pty.openpty()
        self.stream = os.fdopen(os.dup(self.slave), "w", encoding="utf8", newline="")
        self.resize(width, height)
    def resize(self, width, height):
        fcntl.ioctl(self.slave, termios.TIOCSWINSZ, struct.pack("HHHH", height, width, 0, 0))
    def read(self):
        output = bytearray()
        while select.select([self.master], [], [], 0.03)[0]:
            output.extend(os.read(self.master, 65536))
        return output.decode("utf8")
    def close(self):
        self.stream.close(); os.close(self.master); os.close(self.slave)


def test_real_pty_single_line_cr_refresh_and_final_cursor():
    m = modules(); terminal = Terminal(width=45); data = snapshot()
    try:
        renderer = m["Renderer"](terminal.stream)
        rows = [m["TaskRow"]("read")]
        renderer.render(data, rows); first = terminal.read()
        assert "\n" not in first and "\r\x1b[2K" in first
        data["tasks"]["read"].update(current=5, label="R")
        renderer.render(data, rows); second = terminal.read()
        screen = Screen(45); screen.feed(first + second)
        assert len(screen.rows) == 1 and "R" in screen.lines[0]
        assert wcswidth(screen.lines[0]) <= 44
        renderer.render(data, rows, final=True); final = terminal.read()
        assert final.count("\n") == 1 and renderer.drawn_height == 0
        renderer.close(); assert not terminal.stream.closed
        assert terminal.read() == ""
    finally: terminal.close()


def test_real_pty_long_unwrapped_log_preserves_following_progress():
    from progresskit import Progress, TaskSpec
    terminal = Terminal(width=30)
    path = '/input/' + 'segment-' * 10 + 'result.csv'
    try:
        with Progress(tasks=[TaskSpec('work', total=2)], stream=terminal.stream,
                      backend='terminal', mode='line', log_events=False,
                      log_format='compact', wrap_logs=False) as p:
            p.log(path)
            p.task('work').advance()
            p.refresh()
            p.task('work').advance()
            p.task('work').complete()
        output = terminal.read()
        assert path + '\r\n' in output
        screen = Screen(30)
        screen.feed(output)
        assert 'completed' in '\n'.join(screen.lines)
    finally:
        terminal.close()


def test_real_pty_panel_logs_do_not_grow_area_and_clear_short_values():
    m = modules(); terminal = Terminal(width=70); data = snapshot()
    rows = [m["SummaryRow"](), m["TaskRow"]("read"), m["TextRow"]("queue", template="Q={queued}")]
    try:
        renderer = m["Renderer"](terminal.stream); screen = Screen(70)
        renderer.render(data, rows); screen.feed(terminal.read())
        assert renderer.drawn_height == 3 and len(screen.rows) == 4
        for i in range(6):
            data["text"]["queue"]["queued"] = i
            renderer.render(data, rows); screen.feed(terminal.read())
        assert len(screen.rows) == 4 and screen.lines[2] == "Q=5"
        renderer.render(data, rows, logs=["hello\x1b[2J", "trace\nerror"])
        screen.feed(terminal.read())
        assert screen.lines[:3] == ["hello", "trace", "error"]
        assert screen.lines[5] == "Q=5" and renderer.drawn_height == 3
        renderer.close(); assert not terminal.stream.closed
    finally: terminal.close()


def test_progress_phases_redraw_panel_without_task_event_lines():
    from progresskit import Progress, TaskRow, TaskSpec, TextRow
    stream = io.StringIO()
    with Progress(tasks=[TaskSpec('work')], stream=stream, backend='terminal',
                  rows=[TaskRow('work', columns=['phase', 'status', 'count']),
                        TextRow('note', template='training')],
                  interval=60, log_events=False) as p:
        task = p.task('work')
        task.restore(current=1, phase='saved', total=3)
        for i in range(3):
            task.phase(f'epoch{i}', current=i, total=3)
        screen = Screen()
        screen.feed(stream.getvalue())
        assert len(screen.rows) == 3
        assert screen.lines[0].split() == ['epoch2', 'running', '2/3', 'item']
        assert screen.lines[1] == 'training'
        assert task.snapshot().phase == 'epoch2' and task.snapshot().current == 2
        task.advance()
        task.complete()
    assert 'task=work' not in stream.getvalue()
    screen = Screen()
    screen.feed(stream.getvalue())
    assert len(screen.rows) == 3
    assert screen.lines[0].split() == ['epoch2', 'completed', '3/3', 'item']


def test_real_pty_height_resize_and_tiny_terminal_recovery():
    m = modules(); terminal = Terminal(width=60, height=4); data = snapshot()
    rows = [m["TextRow"](f"r{i}", template=f"row{i}") for i in range(6)]
    try:
        renderer = m["Renderer"](terminal.stream)
        renderer.render(data, rows); text = terminal.read()
        assert renderer.drawn_height == 3 and "추가 4행" in text
        terminal.resize(12, 4); renderer.render(data, rows); tiny = terminal.read()
        # Cursor controls only clear the former area; tiny status itself is plain.
        assert renderer.drawn_height == 0 and tiny.endswith("\r\n")
        terminal.resize(40, 10); renderer.render(data, rows); resumed = terminal.read()
        assert renderer.drawn_height == 6 and not resumed.startswith("\x1b[3F")
        renderer.close()
    finally: terminal.close()


def test_plain_null_file_width_and_mode_validation():
    m = modules(); data = snapshot(); rows = [m["TaskRow"]("read")]
    for backend in ("plain", "null"):
        stream = io.StringIO(); renderer = m["Renderer"](stream, backend=backend)
        renderer.render(data, rows, logs=["message\x1b[2J"], final=True)
        assert "\x1b" not in stream.getvalue()
        assert bool(stream.getvalue()) == (backend == "plain")
        renderer.close(); assert not stream.closed
    stream = io.StringIO(); renderer = m["Renderer"](stream, backend="file", terminal_size=False)
    renderer.render(data, rows)
    assert renderer.drawn_height == 1 and "\n" not in stream.getvalue()
    with pytest.raises(ValueError):
        m["Renderer"](io.StringIO(), mode="line").render(data, [m["SummaryRow"](), *rows])
    with pytest.raises(ValueError): m["Renderer"](io.StringIO(), backend="unknown")


def test_renderer_shared_height_uses_persisted_single_line_without_newline():
    m = modules(); stream = io.StringIO()
    renderer = m["Renderer"](stream, backend="file", terminal_size=False, drawn_height=1)
    renderer.render(snapshot(), [m["TaskRow"]("read")])
    assert "\n" not in stream.getvalue() and "\x1b[1F" not in stream.getvalue()


def test_renderer_io_failure_is_package_error():
    from progresskit.errors import ProgressIOError
    class Broken(io.StringIO):
        def write(self, text): raise BrokenPipeError("gone")
    m = modules(); renderer = m["Renderer"](Broken())
    with pytest.raises(ProgressIOError):
        renderer.render(snapshot(), [m["TaskRow"]("read")])


def test_real_pty_four_row_refresh_resize_and_final_leave_visible():
    m = modules(); terminal = Terminal(width=90, height=24); data = snapshot()
    rows = [m["SummaryRow"](), m["TextRow"]("queue", template="Q={queued}"),
            m["ActiveRow"]("cpu", producer="cpu"), m["ActiveRow"]("gpu", producer="gpu")]
    try:
        renderer = m["Renderer"](terminal.stream); screen = Screen(90)
        for _ in range(5):
            renderer.render(data, rows); screen.feed(terminal.read())
        assert len(screen.rows) == 5 and screen.lines[3] == "gpu idle"
        terminal.resize(35, 24); renderer.render(data, rows)
        resized = terminal.read()
        for line in resized.splitlines():
            assert wcswidth(m["clean_text"](line)) <= 34
        renderer.render(data, rows, final=True)
        final = terminal.read()
        assert "gpu idle" in final and renderer.drawn_height == 0
        renderer.close(); assert terminal.read() == ""
    finally: terminal.close()


@pytest.mark.parametrize("count", [1, 3])
def test_exact_raw_tail_command_refreshes_complete_attached_frames(tmp_path, count):
    m = modules(); data = snapshot(); path = tmp_path / "progress.log"
    rows = [m["TaskRow"]("read")] if count == 1 else [m["TextRow"](f"r{i}", template=f"row{i}") for i in range(3)]
    with path.open("w", encoding="utf8") as stream:
        renderer = m["Renderer"](stream, backend="file", terminal_size=False)
        renderer.render(data, rows)
        # Attach after one whole frame: the documented raw-tail support case.
        process = subprocess.Popen(["tail", "-n", str(count), "-F", str(path)],
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            assert select.select([process.stdout], [], [], 3)[0]
            first = os.read(process.stdout.fileno(), 65536).decode("utf8")
            renderer.render(data, rows)
            assert select.select([process.stdout], [], [], 3)[0]
            second = os.read(process.stdout.fileno(), 65536).decode("utf8")
            screen = Screen(80); screen.feed(first + second)
            assert len(screen.rows) == (1 if count == 1 else 4)
            assert renderer.drawn_height == count
            renderer.render(data, rows, final=True)
        finally:
            process.terminate()
            process.communicate(timeout=3)
            assert process.poll() is not None


def test_tail_sees_compact_message_and_progress_in_one_log(tmp_path):
    from progresskit import Progress, TaskSpec
    path = tmp_path / 'run.log'
    message = '입력: /data/' + 'segment-' * 15 + 'result.csv'
    with path.open('w', encoding='utf8', buffering=1) as stream:
        with Progress(tasks=[TaskSpec('work', total=2)], stream=stream,
                      backend='terminal', mode='line', log_events=False,
                      log_format='compact', wrap_logs=False) as p:
            process = subprocess.Popen(['tail', '-n', '1', '-F', str(path)],
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            try:
                assert select.select([process.stdout], [], [], 3)[0]
                os.read(process.stdout.fileno(), 65536)
                p.log(message)
                p.task('work').advance()
                p.refresh()
                chunks = bytearray()
                deadline = time.monotonic() + 3
                while b'1/2 item' not in chunks and time.monotonic() < deadline:
                    if select.select([process.stdout], [], [], deadline - time.monotonic())[0]:
                        chunks.extend(os.read(process.stdout.fileno(), 65536))
                output = chunks.decode('utf8')
                assert message + '\n' in output
                assert '1/2 item' in output
                p.task('work').advance()
                p.task('work').complete()
            finally:
                process.terminate()
                process.communicate(timeout=3)
                assert process.poll() is not None


def test_stale_eta_is_visible():
    m = modules(); data = snapshot()
    data['tasks']['read']['eta_source'] = 'phase_stale'
    line = m['format_rows'](data, [m['TaskRow']('read')], m['style'].Style(width=150))[0]
    assert 'ETA 00:03 (stale)' in line
