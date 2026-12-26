"""Snapshot-only row layout and terminal-cell-safe text handling."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
import math
import re
import string
import unicodedata

from wcwidth import wcswidth

from .errors import InvalidProgressError
from .style import resolve_style


_TASK_COLUMNS = ("label", "ordinal", "phase", "count", "bar", "percent", "eta", "fields", "metrics", "status")
_TASK_ALLOWED = frozenset((*_TASK_COLUMNS, "rate", "elapsed"))
_SUMMARY_COLUMNS = ("completed", "active", "failed", "interrupted", "deferred", "reused", "status")
_ANSI = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[P^_X].*?\x1b\\|\x1b\[[0-?]*[ -/]*[@-~]|\x1b[@-_]", re.DOTALL)
_FORMAT = re.compile(r"(?:(?:[^{}])?[<>=^])?[+ -]?[z]?[#]?[0]?[0-9]*[_,]?(?:\.[0-9]+)?[bcdeEfFgGnoxX%]?")
_FORMATTER = string.Formatter()


def _identifier(value, name):
    if not isinstance(value, str) or not value or any(unicodedata.category(c).startswith("C") for c in value):
        raise InvalidProgressError(f"{name} must be a nonempty identifier without control characters")


def _columns(value, allowed, default):
    if value is None:
        return None
    if isinstance(value, str):
        raise InvalidProgressError("columns must be a sequence of column names")
    try:
        columns = tuple(value)
    except TypeError as error:
        raise InvalidProgressError("columns must be a sequence") from error
    if not columns or any(not isinstance(key, str) or key not in allowed for key in columns) or len(set(columns)) != len(columns):
        raise InvalidProgressError(f"columns must contain unique names from {', '.join(default)}")
    return columns


@dataclass(frozen=True)
class TaskRow:
    task_id: str
    columns: tuple[str, ...] | None = field(default=None, kw_only=True)

    def __post_init__(self):
        _identifier(self.task_id, "task_id")
        object.__setattr__(self, "columns", _columns(self.columns, _TASK_ALLOWED, _TASK_COLUMNS))


@dataclass(frozen=True)
class BarRow:
    """One tqdm-shaped bar; language only changes the words inside the brackets."""
    task_id: str
    language: str = field(default="en", kw_only=True)

    def __post_init__(self):
        _identifier(self.task_id, "task_id")
        if self.language not in ("en", "ko"):
            raise InvalidProgressError("language must be en or ko")


@dataclass(frozen=True)
class SummaryRow:
    columns: tuple[str, ...] | None = field(default=None, kw_only=True)

    def __post_init__(self):
        object.__setattr__(self, "columns", _columns(self.columns, frozenset(_SUMMARY_COLUMNS), _SUMMARY_COLUMNS))


@dataclass(frozen=True)
class ActiveRow:
    row_id: str
    producer: str = field(kw_only=True)
    columns: tuple[str, ...] | None = field(default=None, kw_only=True)

    def __post_init__(self):
        _identifier(self.row_id, "row_id")
        _identifier(self.producer, "producer")
        object.__setattr__(self, "columns", _columns(self.columns, _TASK_ALLOWED, _TASK_COLUMNS))


@dataclass(frozen=True)
class TextRow:
    row_id: str
    template: str = field(kw_only=True)

    def __post_init__(self):
        _identifier(self.row_id, "row_id")
        if not isinstance(self.template, str):
            raise InvalidProgressError("template must be a string")
        try:
            pieces = tuple(_FORMATTER.parse(self.template))
        except ValueError as error:
            raise InvalidProgressError(f"invalid template: {error}") from error
        for _, key, spec, conversion in pieces:
            if key is None:
                continue
            if not key.isidentifier() or conversion is not None or (spec and not _FORMAT.fullmatch(spec)):
                raise InvalidProgressError("template permits named keys and numeric format specifications only")

    @property
    def keys(self):
        return frozenset(key for _, key, _, _ in _FORMATTER.parse(self.template) if key is not None)


def rows_to_dict(rows):
    output = []
    explicit = set()
    for row in rows:
        row_id = getattr(row, "row_id", None)
        if row_id is not None:
            if row_id in explicit:
                raise InvalidProgressError(f"duplicate row_id: {row_id}")
            explicit.add(row_id)
        if isinstance(row, TaskRow):
            value = dict(kind="task", task_id=row.task_id, columns=row.columns)
        elif isinstance(row, BarRow):
            value = dict(kind="bar", task_id=row.task_id, language=row.language)
        elif isinstance(row, SummaryRow):
            value = dict(kind="summary", columns=row.columns)
        elif isinstance(row, ActiveRow):
            value = dict(kind="active", row_id=row.row_id, producer=row.producer, columns=row.columns)
        elif isinstance(row, TextRow):
            value = dict(kind="text", row_id=row.row_id, template=row.template)
        else:
            raise InvalidProgressError(f"invalid row: {type(row).__name__}")
        if "columns" in value and value["columns"] is not None:
            value["columns"] = list(value["columns"])
        output.append(value)
    return output


def rows_from_dict(items):
    kinds = dict(task=TaskRow, bar=BarRow, summary=SummaryRow, active=ActiveRow, text=TextRow)
    rows = []
    for item in items:
        if not isinstance(item, Mapping):
            raise InvalidProgressError("row must be a mapping")
        value = dict(item)
        kind = value.pop("kind", None)
        if kind not in kinds:
            raise InvalidProgressError(f"unknown row kind: {kind}")
        try:
            rows.append(kinds[kind](**value))
        except TypeError as error:
            raise InvalidProgressError(f"invalid {kind} row: {error}") from error
    rows_to_dict(rows)
    return tuple(rows)


def clean_text(value):
    """Strip executable controls; normalize text and retain joined graphemes."""
    text = unicodedata.normalize("NFC", _ANSI.sub("", str(value))).expandtabs(4)
    return "".join(" " if char in "\r\n" else char
                   for char in text
                   if not unicodedata.category(char).startswith("C") or char in "\r\n\u200d")


def _clusters(text):
    """Conservative clusters for combining marks, emoji joins and flag pairs."""
    cluster = ""
    regional_count = 0
    for char in text:
        regional = 0x1F1E6 <= ord(char) <= 0x1F1FF
        attach = (unicodedata.combining(char) or unicodedata.category(char).startswith("M")
                  or char == "\u200d" or cluster.endswith("\u200d")
                  or 0x1F3FB <= ord(char) <= 0x1F3FF
                  or regional and regional_count == 1)
        if cluster and not attach:
            yield cluster
            cluster = ""
        cluster += char
        regional_count = regional_count + 1 if regional else 0
        if regional_count == 2:
            regional_count = 0
    if cluster:
        yield cluster


def fit_line(value, width):
    width = max(0, int(width))
    text = clean_text(value)
    if wcswidth(text) <= width:
        return text
    if width == 0:
        return ""
    output = ""
    for cluster in _clusters(text):
        if wcswidth(output + cluster + "…") > width:
            break
        output += cluster
    return output + "…"


def log_lines(value, width):
    """Wrap logs explicitly without dropping text or relying on soft wrap."""
    width = max(1, int(width))
    output = []
    for source in str(value).splitlines() or [""]:
        line = ""
        for cluster in _clusters(clean_text(source)):
            if line and wcswidth(line + cluster) > width:
                output.append(line)
                line = ""
            # A two-cell glyph cannot fit a one-cell terminal. Preserve its
            # presence visibly; the complete original remains in run.log.
            if wcswidth(cluster) > width:
                output.append("…")
            else:
                line += cluster
        output.append(line)
    return output


def _number(value, precision):
    if value is None:
        return "--"
    if isinstance(value, int) or isinstance(value, float) and value.is_integer():
        return str(int(value))
    return f"{value:.{precision}f}"


def _duration(value):
    if value is None or not isinstance(value, (int, float)) or not math.isfinite(value):
        return "--"
    seconds = int(max(0, value))
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes:02d}:{seconds:02d}"


def _count(task, precision):
    current, total, unit = task.get("current", 0), task.get("total"), task.get("unit", "item")
    if unit == "B":
        scale_value = max(current or 0, total or 0)
        index = min(5, int(math.log(scale_value, 1024))) if scale_value >= 1024 else 0
        divisor = 1024 ** index
        unit = ("B", "KiB", "MiB", "GiB", "TiB", "PiB")[index]
        current = current / divisor
        total = total / divisor if total is not None else None
    upper = "?" if total is None else ("≤" if task.get("total_kind") == "limit" else "") + _number(total, precision)
    return f"{_number(current, precision)}/{upper} {clean_text(unit)}"


def _pairs(values, precision):
    return " ".join(f"{clean_text(key)}={_number(value, precision) if isinstance(value, (int, float)) and not isinstance(value, bool) else clean_text('--' if value is None else value)}"
                    for key, value in values.items())


def _task_line(task, columns, snapshot, style, width):
    columns = columns or _TASK_COLUMNS
    current, total = task.get("current", 0), task.get("total")
    fraction = None if total is None else current / total if total else 1.0
    number = style.number_precision
    ordinal = task.get("ordinal")
    plan_total = snapshot.get("summary", {}).get("total")
    pieces = dict(label=clean_text(task.get("label") or task.get("id", "?")),
                  ordinal=f"{ordinal}/{'?' if plan_total is None else plan_total}" if ordinal is not None else "",
                  phase=clean_text(task.get("phase") or ""), count=_count(task, number),
                  percent="--%" if fraction is None else f"{fraction * 100:.{number}f}%",
                  rate=f"{_number(task.get('rate'), number)} {clean_text(task.get('unit', 'item'))}/s",
                  elapsed=f"elapsed {_duration(task.get('elapsed_seconds'))}",
                  eta=f"ETA {_duration(task.get('eta_seconds'))}" + (" (stale)" if task.get("eta_seconds") is not None and task.get("eta_source", "").endswith("_stale") else ""),
                  status=clean_text(task.get("status", "pending")),
                  fields=_pairs(task.get("fields", {}), number), metrics=_pairs(task.get("metrics", {}), number))
    bar_width = style.bar_width
    omitted = False

    def compose():
        fill = int(min(1.0, max(0.0, fraction or 0)) * bar_width)
        pieces["bar"] = "[" + "#" * fill + "-" * (bar_width - fill) + "]" if bar_width else ""
        body = "  ".join(pieces[key] for key in columns if pieces.get(key))
        return body + (" …" if omitted else "")

    text = compose()
    for key in ("metrics", "rate"):
        if wcswidth(text) <= width:
            break
        if key in columns and pieces[key]:
            pieces[key] = ""; omitted = True; text = compose()
    while wcswidth(text) > width and bar_width:
        bar_width = max(0, bar_width - max(1, wcswidth(text) - width))
        omitted = True; text = compose()
    if wcswidth(text) > width and "fields" in columns and pieces["fields"]:
        pieces["fields"] = ""; omitted = True; text = compose()
    # Drop secondary indicators before giving up the actual count and ETA.
    for key in ("ordinal", "percent", "elapsed"):
        if wcswidth(text) <= width:
            break
        if key in columns and pieces[key]:
            pieces[key] = ""
            omitted = True
            text = compose()
    if wcswidth(text) <= width:
        return text
    # The rightmost lifecycle state must survive crowded optional columns.
    # Keep the label/task identifier at the left and indicate omitted details.
    status = pieces["status"] if "status" in columns else ""
    label = pieces["label"] if "label" in columns else clean_text(task.get("id", "?"))
    suffix = (" " + status) if status else ""
    return fit_line(label, max(0, width - wcswidth(suffix) - 2)) + " …" + suffix if width > wcswidth(suffix) + 2 else fit_line(status or label, width)


def _scaled(value, unit):
    """Decimal prefixes with three significant digits, as tqdm prints sizes."""
    if value is None:
        return "?"
    if unit != "B":
        return _number(value, 1)
    for prefix in ("", "k", "M", "G", "T"):
        if value < 999.5:
            break
        value /= 1000
    else:
        prefix = "P"
    if not prefix:
        return f"{value:.0f}"
    return f"{value:.{2 if value < 9.995 else 1 if value < 99.95 else 0}f}{prefix}"


def _spoken_duration(seconds, korean, *, precise=False):
    hour, minute, second = ("시간", "분", "초") if korean else ("h", "m", "s")
    if precise and seconds < 9.95:
        return f"{seconds:.1f}{second}"
    minutes, seconds = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}{hour} {minutes}{minute}"
    return f"{minutes}{minute} {seconds}{second}" if minutes else f"{seconds}{second}"


def _bar_label(task):
    return clean_text(task.get("label") or task.get("id", "?"))


def _bar_line(task, row, style, width, label_width):
    current, total, unit = task.get("current", 0), task.get("total"), task.get("unit", "item")
    status, elapsed = task.get("status", "pending"), task.get("elapsed_seconds") or 0
    eta, korean = task.get("eta_seconds"), row.language == "ko"
    fraction = None if total is None else min(1.0, current / total) if total else 1.0
    # A settled task reports its whole-run average; the recent window no longer applies.
    speed = task.get("rate") if status == "running" else None
    if speed is None:
        # Work restored from an earlier run took no time in this one.
        done = current - (task.get("phase_initial_current") or 0)
        seconds = task.get("phase_elapsed_seconds") or elapsed
        if seconds > 0 and done > 0:
            speed = done / seconds
    rate = "" if speed is None else _scaled(speed, unit) + ("B/s" if unit == "B" else f" {clean_text(unit)}/s")

    spent = _spoken_duration(elapsed, korean, precise=status == "completed")
    if status == "pending":
        times = ["대기 중" if korean else "waiting"]
    elif status == "running":
        times = [f"{spent} 지남" if korean else spent]
        if eta is not None:
            left = _spoken_duration(eta, korean)
            times.append(f"{left} 남음" if korean else f"{left} left")
    elif status == "completed":
        times = [spent]
    else:
        times = [f"{spent} 지나 멈춤"] if korean else [spent, status]

    label = _bar_label(task)
    label += ":" + " " * (label_width - wcswidth(label))
    # Never round an unfinished task up to 100%.
    percent = "  ?%" if fraction is None else f"{int(fraction * 100):3d}%"
    count = f"{_scaled(current, unit)}/{_scaled(total, unit)}"
    details = [*times, rate] if rate else times
    bar_width = style.bar_width

    def compose():
        fill = int((fraction or 0) * bar_width)
        bar = f"|{'█' * fill}{' ' * (bar_width - fill)}| " if bar_width else " "
        return f"{label} {percent}{bar}{count} [{', '.join(details)}]"

    text = compose()
    if wcswidth(text) > width:
        # Shorten the bar first: the numbers carry more than its resolution.
        bar_width = max(0, bar_width - (wcswidth(text) - width))
        if bar_width < 5:
            bar_width = 0
        text = compose()
    if wcswidth(text) > width and rate:
        details = times
        text = compose()
    return fit_line(text, width)


def format_rows(snapshot: dict, rows, style, width=None) -> list[str]:
    style = resolve_style(style)
    width = style.width if width is None else max(0, width)
    rows = tuple(rows)
    rows_to_dict(rows)
    tasks = snapshot.get("tasks", {})
    # Bars start in the same column whatever their labels are.
    label_width = max((wcswidth(_bar_label(tasks[row.task_id])) for row in rows
                       if isinstance(row, BarRow) and row.task_id in tasks), default=0)
    output = []
    for row in rows:
        if isinstance(row, TaskRow):
            if row.task_id not in tasks:
                raise InvalidProgressError(f"unknown TaskRow task: {row.task_id}")
            line = _task_line(tasks[row.task_id], row.columns, snapshot, style, width)
        elif isinstance(row, BarRow):
            if row.task_id not in tasks:
                raise InvalidProgressError(f"unknown BarRow task: {row.task_id}")
            line = _bar_line(tasks[row.task_id], row, style, width, label_width)
        elif isinstance(row, ActiveRow):
            active = [task for task in tasks.values() if task.get("producer") == row.producer and task.get("status") == "running"]
            if len(active) == 1:
                line = _task_line(active[0], row.columns, snapshot, style, width)
            elif active:
                line = f"{clean_text(row.row_id)} active={len(active)} " + ", ".join(clean_text(task["id"]) for task in active)
            else:
                line = f"{clean_text(row.row_id)} idle"
        elif isinstance(row, SummaryRow):
            summary = snapshot.get("summary", {})
            total = summary.get("total")
            values = dict(completed=f"completed {summary.get('completed', 0)}/{'?' if total is None else total}",
                          status=clean_text(snapshot.get("run", {}).get("status", "pending")))
            for key in _SUMMARY_COLUMNS[1:-1]:
                value = summary.get(key, 0)
                values[key] = f"{key} {value}" if value or key == "active" else ""
            line = " · ".join(values[key] for key in row.columns or _SUMMARY_COLUMNS if values[key])
            if wcswidth(line) > width:
                suffix = " " + values["status"] if "status" in (row.columns or _SUMMARY_COLUMNS) else ""
                line = fit_line(line.removesuffix(" · " + values["status"]), max(0, width - wcswidth(suffix))) + suffix
        else:
            values = snapshot.get("text", {}).get(row.row_id, {})
            parts = []
            for literal, key, spec, _ in _FORMATTER.parse(row.template):
                parts.append(literal)
                if key is not None:
                    value = values.get(key)
                    try:
                        parts.append("--" if value is None else format(value, spec))
                    except (ValueError, TypeError, OverflowError) as error:
                        raise InvalidProgressError(f"cannot format {row.row_id}.{key}: {error}") from error
            line = "".join(parts)
        output.append(fit_line(line, width))
    return output
