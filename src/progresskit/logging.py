"""Opt-in stdlib logging integration; no global logger mutation."""
import logging
class ProgressHandler(logging.Handler):
    def __init__(self, progress, level=logging.NOTSET):
        super().__init__(level); self.progress = progress
    def emit(self, record):
        try: self.progress.log(self.format(record), level=record.levelname)
        except Exception: self.handleError(record)
