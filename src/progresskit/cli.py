"""Read-only views of a producer's saved progress state."""
from __future__ import annotations

import argparse
from dataclasses import replace
import json
import math
import os
from pathlib import Path
import sys
import time

from . import __version__
from .errors import ProgressError, ProgressIOError
from .layout import SummaryRow, TaskRow, rows_from_dict
from .render import Renderer
from .shared import observe, read_plan
from .style import Style


def _positive(value):
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError("interval must be finite and positive")
    return number


def _width(value):
    number = int(value)
    if number < 20:
        raise argparse.ArgumentTypeError("width must be at least 20 cells")
    return number


def _key(snapshot):
    # Observation can discover a dead owner without mutating producer revision.
    return (snapshot["revision"], snapshot["run"]["status"],
            snapshot["run"].get("closed", False),
            tuple((key, item["status"]) for key, item in snapshot["tasks"].items()))


def _show_status(path, as_json):
    plan = read_plan(path)
    snapshot = observe(path)
    if as_json:
        print(json.dumps(snapshot, ensure_ascii=False, allow_nan=False))
        return
    rows = [SummaryRow()] + [TaskRow(key) for key in snapshot["tasks"]]
    renderer = Renderer(sys.stdout, style=Style(**plan["style"]), backend="plain")
    renderer.render(snapshot, rows, final=True)
    reason = snapshot["run"].get("reason")
    error = snapshot["run"].get("error")
    if reason:
        print(f"reason: {reason}")
    if error:
        print(f"error: {error.get('message', str(error))}")


def _watch(path, interval, width, stay):
    plan = read_plan(path)
    style = Style(**plan["style"])
    if width is not None:
        style = replace(style, width=width)
    rows = rows_from_dict(plan["rows"])
    terminal = sys.stdout.isatty() and os.environ.get("TERM") != "dumb"
    renderer = Renderer(sys.stdout, style=style, backend="terminal" if terminal else "plain")
    previous = None
    try:
        while True:
            snapshot = observe(path)
            if snapshot["run_id"] != plan["run_id"]:
                raise ValueError("run ID changed while viewing")
            key = _key(snapshot)
            done = snapshot["run"].get("closed", False)
            if terminal or key != previous:
                renderer.render(snapshot, rows, final=done and not stay)
                previous = key
            if done and not stay:
                return
            time.sleep(interval)
    finally:
        renderer.close()


def _silence_stdout():
    # Discard a failed buffered write when Python flushes stdout at shutdown.
    with open(os.devnull, "w") as sink:
        os.dup2(sink.fileno(), sys.stdout.fileno())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", action="version", version=f"progresskit {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)
    status = commands.add_parser("status", help="show the current state once")
    status.add_argument("path", type=Path)
    status.add_argument("--json", action="store_true")
    watch = commands.add_parser("watch", help="view updates without controlling the workload")
    watch.add_argument("path", type=Path)
    watch.add_argument("--interval", type=_positive, default=0.5)
    watch.add_argument("--width", type=_width)
    watch.add_argument("--stay", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.command == "status":
            _show_status(args.path, args.json)
        else:
            _watch(args.path, args.interval, args.width, args.stay)
        sys.stdout.flush()
    except KeyboardInterrupt:
        return 130
    except (ProgressError, OSError, ValueError, KeyError, TypeError) as exc:
        cause = exc.__cause__ if isinstance(exc, ProgressIOError) else exc
        if isinstance(cause, BrokenPipeError):
            _silence_stdout()
            return 0
        print(f"progresskit: {exc}", file=sys.stderr)
        return 2
    return 0
