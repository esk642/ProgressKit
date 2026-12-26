"""One synchronous, stream-owning-caller renderer for producers and viewers."""
from __future__ import annotations

import os

from .errors import ClosedProgressError, InvalidProgressError, ProgressIOError
from .layout import clean_text, fit_line, format_rows, log_lines, rows_to_dict
from .style import resolve_style


class Renderer:
    """Write complete frames; the caller supplies synchronization and cadence.

    A line rests on its own row without a newline. A panel rests at column one
    immediately below its rows. Only this renderer's occupied area is reused.
    Passed streams are always owned by the caller, including after failure.
    """

    def __init__(self, stream, *, style=None, backend="terminal", mode="auto",
                 drawn_height=0, terminal_size=True, wrap_logs=True):
        if backend not in ("terminal", "file", "plain", "null"):
            raise InvalidProgressError(f"unknown backend: {backend}")
        if mode not in ("auto", "line", "panel"):
            raise InvalidProgressError(f"unknown mode: {mode}")
        if type(drawn_height) is not int or drawn_height < 0:
            raise InvalidProgressError("drawn_height must be a nonnegative integer")
        self.stream = stream
        self.style = resolve_style(style)
        self.backend = backend
        self.mode = mode
        self.terminal_size = terminal_size
        self.wrap_logs = wrap_logs
        self.drawn_height = drawn_height
        self._drawn_line = mode != "panel"
        self._rows = None
        self._closed = False
        self._final = False

    def _dimensions(self):
        if not self.terminal_size or self.backend == "file":
            return self.style.width, None, False
        try:
            size = os.get_terminal_size(self.stream.fileno())
        except (AttributeError, OSError, ValueError):
            return self.style.width, None, False
        # Some ptys (containers, remote runners) report 0x0: unknown, not tiny.
        width = min(self.style.width, max(1, size.columns - 1)) if size.columns else self.style.width
        height = max(1, size.lines - 1) if size.lines else None
        return width, height, 0 < size.columns < 20

    def _write(self, text):
        if not text:
            return
        try:
            self.stream.write(text)
            self.stream.flush()
        except (OSError, ValueError) as error:
            raise ProgressIOError(f"progress output failed: {error}") from error

    def _erase_area(self):
        if not self.drawn_height:
            return ""
        if self._drawn_line:
            return "\r\x1b[2K"
        height = self.drawn_height
        return (f"\x1b[{height}F" + "\n".join("\r\x1b[2K" for _ in range(height))
                + (f"\x1b[{height - 1}F" if height > 1 else "\r"))

    def render(self, snapshot, rows, *, logs=(), final=False):
        if self._closed or self._final:
            raise ClosedProgressError("renderer is closed")
        rows = tuple(rows)
        rows_to_dict(rows)
        if not rows:
            raise InvalidProgressError("at least one row is required")
        if self.mode == "line" and len(rows) != 1:
            raise InvalidProgressError("line mode requires exactly one row")
        if self._rows is not None and rows != self._rows:
            raise InvalidProgressError("row count and order are fixed after first render")
        line_mode = self.mode == "line" or self.mode == "auto" and len(rows) == 1
        if self._rows is None:
            self._drawn_line = line_mode
        width, height, tiny = self._dimensions()
        lines = format_rows(snapshot, rows, self.style, width=width)
        if self.backend == "terminal" and height is not None and len(lines) > height:
            hidden = len(lines) - height + 1
            lines = lines[:height - 1] + [fit_line(f"추가 {hidden}행: status로 조회", width)]
        messages = [line for message in logs for line in
                    (log_lines(message, width) if self.wrap_logs else
                     [clean_text(part) for part in str(message).splitlines() or ['']])]
        if self.backend == "null":
            self._rows = rows
            self.drawn_height = 0
            self._final = bool(final)
            return
        if self.backend == "plain":
            self._write("".join(line + "\n" for line in messages + lines))
            self.drawn_height = 0
        elif tiny:
            text = self._erase_area()
            # Small displays cannot safely maintain an ANSI area. Emit one
            # short status and start a fresh area when the terminal grows.
            status = snapshot.get("run", {}).get("status", "pending")
            text += "".join(line + "\n" for line in messages)
            text += fit_line(status, width) + "\n"
            self._write(text)
            self.drawn_height = 0
        else:
            if self.style.color:
                state = snapshot.get("run", {}).get("status")
                color = "31" if state in ("failed", "interrupted") else "32" if state == "completed" else "36"
                lines = [f"\x1b[{color}m{line}\x1b[0m" for line in lines]
            text = self._erase_area()
            text += "".join(line + "\n" for line in messages)
            if line_mode:
                # Always use CR+erase, even the first frame, so a shorter value
                # cannot leave characters at the right edge.
                text += "\r\x1b[2K" + lines[0] + ("\n" if final else "")
            else:
                text += "".join("\r\x1b[2K" + line + "\n" for line in lines)
            self._write(text)
            self.drawn_height = 0 if final else len(lines)
            self._drawn_line = line_mode
        self._rows = rows
        self._final = bool(final)

    def close(self):
        if self._closed:
            return
        if self.drawn_height and self._drawn_line:
            self._write("\n")
        self.drawn_height = 0
        self._closed = True
