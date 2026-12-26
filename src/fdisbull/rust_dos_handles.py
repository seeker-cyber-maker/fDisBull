"""Check regular file descriptions of one paused, locally owned probe child.

Strict media checking compares mounted names and bytes. A reopened DOS handle
can nevertheless name a different inode, or be missing after a successful load.
No host path or descriptor list belongs in a public receipt.
"""

from collections import Counter
import json
import os
from pathlib import Path
import re
import select
import stat
import subprocess
import sys
import time

from .rust_dos_probe import RustDOSProbe, RustDOSProbeError


_MAX_BYTES = 1024 * 1024
_MAX_FDS = 4096
_MAX_HOLDER_SIDECAR = 4096
_HOLDER_DIR_PARTS = ("Library", "Application Support", "rust-dos", "run-lock", "holders")


def _lsof(pid, deadline):
    # -X requests only the descriptor table, -o requests offsets. Never run
    # without the PID selector. Bound bytes while reading, before buffering.
    command = ["/usr/sbin/lsof", "-nPoX", "-p", str(pid), "-F0pfatDion"]
    output = bytearray()
    with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL) as child:
        try:
            while len(output) <= _MAX_BYTES:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not select.select([child.stdout], [], [], remaining)[0]:
                    raise TimeoutError
                chunk = os.read(child.stdout.fileno(), 16384)
                if not chunk:
                    if child.wait(timeout=max(0, deadline - time.monotonic())):
                        raise ValueError
                    return bytes(output)
                output.extend(chunk)
            raise ValueError
        finally:
            if child.poll() is None:
                child.kill()


def _mac_files(pid, deadline):
    records = _lsof(pid, deadline).split(b"\0\n")
    if (records[0] != f"p{pid}".encode() or records[-1] or not 3 <= len(records) <= _MAX_FDS + 2):
        raise ValueError
    seen = set()
    for row in records[1:-1]:
        fields = {part[:1]: part[1:] for part in row.split(b"\0")}
        fd = int(fields[b"f"])
        if fd in seen or not fields[b"t"]:
            raise ValueError
        seen.add(fd)
        if fields[b"t"] != b"REG":
            continue
        offset = fields[b"o"]
        if offset.startswith(b"0t"):
            position = int(offset[2:])
        elif offset.startswith(b"0x"):
            position = int(offset, 16)
        else:
            raise ValueError
        yield (Path(os.fsdecode(fields[b"n"])), int(fields[b"D"], 16),
               int(fields[b"i"]), position, fields[b"a"].decode("ascii"))


def _linux_files(pid, deadline):
    root = Path("/proc") / str(pid)
    with os.scandir(root / "fd") as entries:
        for index, entry in enumerate(entries):
            if index >= _MAX_FDS or time.monotonic() >= deadline or not entry.name.isdecimal():
                raise ValueError
            info = entry.stat()
            if not stat.S_ISREG(info.st_mode):
                continue
            with (root / "fdinfo" / entry.name).open("rb") as f:
                data = f.read(4096)
            fields = dict(line.split(b":", 1) for line in data.splitlines() if b":" in line)
            mode = int(fields[b"flags"], 8) & os.O_ACCMODE
            access = {os.O_RDONLY: "r", os.O_WRONLY: "w", os.O_RDWR: "u"}[mode]
            yield Path(os.readlink(entry.path)), info.st_dev, info.st_ino, int(fields[b"pos"]), access


def _metal_cache(path, info):
    # Metal can give one renderer functions.data/list and another
    # functions1.data/list in the same cache directory.
    if (sys.platform != "darwin" or info.st_uid != os.getuid() or info.st_nlink != 1
            or not re.fullmatch(r"functions[0-9]*\.(data|list)", path.name)
            or not re.fullmatch(r"[0-9]+_[0-9]+", path.parent.name)):
        return False
    # _CS_DARWIN_USER_CACHE_DIR in Darwin's unistd.h
    cache = Path(os.confstr(65538)).resolve(strict=True) / "com.apple.metal"
    return path.parent.parent == cache


def _strict_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _reject_constant(_value):
    raise ValueError("invalid JSON constant")


def _holder_stamp(info):
    return info.st_dev, info.st_ino, info.st_ctime_ns, info.st_mtime_ns


def _read_holder_sidecar(path, uid):
    # The emulator publishes a small regular file by rename. Never follow
    # a link, wait on a pipe, create a file or acquire a lock here.
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode):
        return None
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(path, flags), "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not os.path.samestat(before, info) or not stat.S_ISREG(info.st_mode)
                or info.st_uid != uid or info.st_nlink != 1
                or not 0 < info.st_size <= _MAX_HOLDER_SIDECAR):
            return None
        raw = stream.read(_MAX_HOLDER_SIDECAR + 1)
    if len(raw) != info.st_size:
        return None
    identity = _holder_stamp(info)
    if identity != _holder_stamp(before) or identity != _holder_stamp(path.lstat()):
        return None
    data = json.loads(raw.decode("utf-8"), object_pairs_hook=_strict_object,
                      parse_constant=_reject_constant)
    return data, identity, raw


def _default_holders_dir(uid):
    if sys.platform != "darwin":
        return None
    if "RUST_DOS_RUN_LOCK_DIR" in os.environ:
        return None
    try:
        home = Path.home().resolve(strict=True)
        holders = home.joinpath(*_HOLDER_DIR_PARTS)
        current = home
        for part in _HOLDER_DIR_PARTS:
            current = current / part
            info = current.lstat()
            if (stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode)
                    or info.st_uid != uid):
                return None
        return holders if holders.resolve(strict=True) == holders else None
    except (OSError, RuntimeError):
        return None


def _holder_identity(probe, process, path, resolved, device, inode, position,
                     access, info, deadline):
    """Compare a verified Rust-DOS shared holder by its lock directory.

    Stock protocol 2 holds one PID-specific file per process. Keep a counted
    entry so absence on either side still matters. On any uncertainty the
    caller retains the original file identity and ordinary comparison rules.
    """
    if (sys.platform != "darwin" or path.name != f"{process.pid}.lock"
            or path != resolved or position != 0 or access != "u" or info.st_size
            or info.st_nlink != 1 or info.st_uid != os.getuid()
            or process.poll() is not None or probe.process is not process):
        return None
    uid = info.st_uid
    try:
        holders = _default_holders_dir(uid)
        if holders is None or resolved.parent != holders or probe.game_dir in resolved.parents:
            return None
        folder = holders.lstat()
        if not os.path.samestat(info, path.lstat()) or (device, inode) != (info.st_dev, info.st_ino):
            return None
        companion = path.with_suffix(".json")
        sidecar = _read_holder_sidecar(companion, uid)
        if sidecar is None:
            return None
        record, identity, raw = sidecar
        if (not isinstance(record, dict) or type(record.get("protocol")) is not int
                or record["protocol"] != 2 or type(record.get("pid")) is not int
                or record["pid"] != process.pid or record.get("program") != "rust-dos"
                or record.get("name") is not None or record.get("mode") != "shared"
                or record.get("state") != "holding" or type(record.get("asked")) is not int
                or type(record.get("held")) is not int or not 0 < record["asked"] <= record["held"]
                or not isinstance(record.get("debug_server"), str)
                or "http://" + record["debug_server"] != probe.base_url
                or not isinstance(record.get("instance"), str)
                or not re.fullmatch(r"[0-9a-f]{16}", record["instance"])):
            return None
        # Check the two live identities within the original inspection budget.
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        version = probe._json_request("GET", "/api/version", timeout=remaining)
        remaining = deadline - time.monotonic()
        if (remaining <= 0 or not isinstance(version, dict) or version.get("name") != "rust-dos"
                or type(version.get("api_version")) is not int or version["api_version"] != 1
                or version.get("instance") != record["instance"]):
            return None
        live = probe.status(timeout=remaining)
        if (not isinstance(live, dict) or live.get("paused") is not True
                or live.get("instance") != record["instance"]):
            return None
        # A fresh status can race an exit or a replaced holder record.
        if not os.path.samestat(folder, holders.lstat()) or path.resolve(strict=True) != resolved:
            return None
        again = _read_holder_sidecar(companion, uid)
        # Compare the original bytes as JSON equality conflates numbers and booleans.
        if again is None or again[1:] != (identity, raw):
            return None
        current = path.lstat()
        if (_holder_stamp(info) != _holder_stamp(current) or current.st_size or current.st_uid != uid
                or current.st_nlink != 1 or process.poll() is not None
                or probe.process is not process or time.monotonic() >= deadline):
            return None
        return holders, folder.st_dev, folder.st_ino, position, access, info.st_size
    except (OSError, ValueError, TypeError, RuntimeError, RustDOSProbeError):
        return None


def file_handles(probe, deadline):
    """Return a private multiset, or None when continuity cannot be checked."""
    if not isinstance(probe, RustDOSProbe):
        return None
    process = probe.process
    if (not isinstance(process, subprocess.Popen) or process.poll() is not None
            or type(process.pid) is not int or process.pid <= 0 or probe.base_url is None
            or not isinstance(process.args, list) or not process.args
            or process.args[0] != str(probe.executable)):
        return None
    inspect = {"darwin": _mac_files, "linux": _linux_files}.get(sys.platform)
    deadline = min(deadline, time.monotonic() + 2.0)
    if inspect is None or time.monotonic() >= deadline:
        return None
    try:
        log = probe.log_path.resolve(strict=True)
        handles = Counter()
        found_log = False
        for path, device, inode, position, access in inspect(process.pid, deadline):
            if (not path.is_absolute() or access not in ("r", "w", "u") or position < 0
                    or time.monotonic() >= deadline):
                return None
            info = path.stat()
            if not stat.S_ISREG(info.st_mode) or (device, inode) != (info.st_dev, info.st_ino):
                return None
            resolved = path.resolve(strict=True)
            if probe.game_dir not in resolved.parents:
                if resolved == log and info.st_nlink == 1 and not found_log:
                    found_log = True
                    continue
                if _metal_cache(resolved, info):
                    continue
                holder = _holder_identity(probe, process, path, resolved, device, inode,
                                           position, access, info, deadline)
                if holder is not None:
                    handles[holder] += 1
                    continue
            handles[(resolved, device, inode, position, access, info.st_size)] += 1
        if found_log and process.poll() is None and probe.process is process:
            return handles
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError):
        pass
    return None


def restored_files(probe, request):
    """Stock loads log a missing host handle but can still report success."""
    if type(request) is not int or request <= 0:
        return None
    try:
        page = probe._json_request("GET", "/api/log?grep=%5BSTATE%5D&limit=256", timeout=2.0)
    except RustDOSProbeError:
        return None
    lines = page.get("lines") if isinstance(page, dict) else None
    if (not isinstance(lines, list) or not all(isinstance(item, dict) and isinstance(item.get("line"), str)
                                               for item in lines)):
        return None
    messages = [item["line"] for item in lines if type(item.get("cause")) is int and item["cause"] == request]
    if any("was open and can't be opened again" in message for message in messages):
        return False
    return True if any(message.startswith("[STATE] Loaded ") for message in messages) else None


def possibly_cached(source, loaded, game_dir):
    """Only surplus writable handles can be stock's one-second ClosedFiles cache."""
    extra = source - loaded
    return (not loaded - source and 0 < sum(extra.values()) <= 8
            and all(access in ("w", "u") and game_dir in path.parents
                    for path, _, _, _, access, _ in extra))
