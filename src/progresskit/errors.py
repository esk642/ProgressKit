"""Errors raised by the progress state and its output transports."""
class ProgressError(Exception):
    pass
class InvalidProgressError(ProgressError, ValueError):
    pass
class PlanMismatchError(ProgressError):
    pass
class OwnershipError(ProgressError):
    pass
class ClosedProgressError(ProgressError):
    pass
class ProgressIOError(ProgressError, OSError):
    pass
class ProgressUnavailableError(ProgressError):
    pass
