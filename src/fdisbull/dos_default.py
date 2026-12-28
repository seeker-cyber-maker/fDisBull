"""Local evaluation policy for new DOS program launches only."""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import sys
import time

DEFAULT_DOS_BACKEND = 'qemu-dos'
REVIEWED_BASE = '291f11df54fec361d86d6212fd78b4bb7c896ce9'

# Direct producers used by the two core-control reviews on REVIEWED_BASE.
# A legacy positional executable must never be identified by running it.
_PRODUCERS = {
    'darwin': '77f3e5f43e48209c37d16ca7662aac93b44f942196b0e7c106fef4d13ec38aee',
    'linux': '5e1b501e61c1110d63713deffabad38db6d6f4857a7f9d29e9f9d0e9eeccecdc',
}


@dataclass(frozen=True)
class NativeInputs:
    executable: str
    producer_sha256: str
    mcopy: str
    firmware: str
    runtime: str | None
    timeout_ms: int


def _path(value, variable, *, executable=False):
    if value is None:
        value = os.environ.get(variable)
    if not isinstance(value, (str, os.PathLike)) or not os.fspath(value):
        raise ValueError(f'Supply a path or set {variable}')
    path = Path(value).expanduser()
    if not path.is_absolute():
        raise ValueError(f'{variable} requires an absolute path')
    if executable and (not path.is_file() or not os.access(path, os.X_OK)):
        raise ValueError(f'{variable} requires an executable file')
    return path


def _remaining(deadline):
    remaining = int((deadline - time.monotonic()) * 1000)
    if remaining <= 0:
        raise TimeoutError('Default QEMU input checks exhausted the DOS startup budget')
    return remaining


def select(executable, *, mcopy, firmware, runtime, boot_image, checkpoint_tool, clock, timeout_ms):
    """Admit all required inputs before staging, probing or spawning anything."""
    if type(timeout_ms) is not int or not 1 <= timeout_ms <= 600000:
        raise ValueError('DOS process startup timeout must be 1..600000 ms')
    deadline = time.monotonic() + timeout_ms / 1000
    from .freedos_runtime import resolve_runtime
    from .qemu_image import launcher_hash
    from .qemu_machine import firmware_identity

    try:
        if checkpoint_tool is not None:
            if clock not in (None, 'standard', 'virtual'):
                raise ValueError('Checkpoint mode requires a standard or virtual clock')
            _path(checkpoint_tool, 'qemu_checkpoint_tool', executable=True)
        producer = _PRODUCERS.get(sys.platform)
        if producer is None:
            raise ValueError('No reviewed QEMU producer on this platform')
        path = _path(executable, 'FDISBULL_QEMU_DOS', executable=True).resolve(strict=True)
        if executable is not None and 'FDISBULL_QEMU_DOS' in os.environ:
            configured = _path(None, 'FDISBULL_QEMU_DOS', executable=True).resolve(strict=True)
            if path != configured:
                raise ValueError('executable differs from FDISBULL_QEMU_DOS')
        if launcher_hash(path, deadline) != producer:
            raise ValueError('Expected the reviewed direct QEMU executable for this host')
        # mcopy may be a multicall link. Its invocation name is significant.
        tool = _path(mcopy, 'FDISBULL_QEMU_DOS_MCOPY', executable=True)
        roms = firmware_identity(_path(firmware, 'FDISBULL_QEMU_DOS_FIRMWARE'))
        _remaining(deadline)
        if boot_image is None:
            runtime = resolve_runtime(_path(runtime, 'FDISBULL_FREEDOS_RUNTIME'))['root']
        elif runtime is not None:
            raise ValueError('Choose one of dos_boot_image and freedos_runtime')
        elif not Path(boot_image).expanduser().is_file():
            raise ValueError('Expected an existing dos_boot_image file')
        return NativeInputs(str(path), producer, str(tool), roms['path'], runtime, _remaining(deadline))
    except TimeoutError:
        raise
    except (OSError, ValueError) as error:
        raise ValueError(f'Local qemu-dos default unavailable. {error}. '
                         "Select backend='dosbox' (--backend dosbox) with DOSBox-X for recovery, "
                         "or backend='qemu-dos' for an explicitly selected native setup.") from error
