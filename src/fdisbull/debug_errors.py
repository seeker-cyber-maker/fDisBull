"""Debugger failures shared by local, machine and guest transports."""
from copy import deepcopy


class DebuggerError(ValueError):
    """The debugger reported a failure. Never replay an uncertain request."""


class DebuggerShutdownError(DebuggerError):
    """Terminal ownership was released without a successful shutdown certificate."""
    def __init__(self, receipt):
        self.receipt = deepcopy(receipt)
        reason = receipt.get('error') or receipt.get('reason') or 'guest stop or process cleanup incomplete'
        super().__init__('Debugger shutdown interrupted: ' + reason)
