"""DOS guest names for Rust-DOS command-line launches."""

import re

from .dos_launch import guest_name as _dos_guest_name


# Rust-DOS 1.10.0 src/command.rs split_name stops at the first dot
# following a COMMANDS entry, even with an explicit .COM or .EXE suffix.
# CONFIG and MODE are Z_PROGRAMS, which prefer a local executable.
_BUILTINS = frozenset("""
    DIR LS VER VERSION TYPE CLS EXIT HISTORY CD CHDIR ECHO REM GOTO CALL
    SHIFT IF FOR PAUSE VERIFY BREAK CHOICE PROMPT COPY DEL ERASE REN RENAME
    MD MKDIR RD RMDIR VOL KEYB DATE TIME MOUNT IMGMOUNT REMOUNT SUBST
    MAKEIMG COMMIT SET PATH DOSCONFIG LOADHIGH LH MIXER MEM BOOT LAN MORE
    EDIT RC FIND SORT AWEUTIL
""".split())


def launch_arguments(arguments):
    """Return a checked DOS command tail, without shell syntax or quoting."""
    if arguments is None:
        return ()
    if not isinstance(arguments, (list, tuple)):
        raise ValueError("arguments must be a list of strings")
    result = tuple(arguments)
    for item in result:
        if (not isinstance(item, str) or not item
                or any(not "!" <= c <= "~" or c in "<>|%\"" for c in item)):
            raise ValueError("Each argument needs printable ASCII without spaces, quotes, %, < > or |")
    # The PSP tail holds 126 bytes after its length byte, including the space.
    if sum(len(item) + 1 for item in result) > 126:
        raise ValueError("arguments exceed the 126-byte DOS command tail")
    return result


def guest_directory(value):
    """A DOS directory below C:, as 8.3 components."""
    if value is None:
        return ()
    parts = tuple(value.replace("\\", "/").strip("/").split("/")) if isinstance(value, str) else ()
    if not parts or any(not re.fullmatch(r"[A-Za-z0-9_-]{1,8}(?:\.[A-Za-z0-9_-]{1,3})?", part) for part in parts):
        raise ValueError("guest_dir must name a DOS 8.3 directory below game_dir")
    return parts


def guest_name(filename, source_sha256, image_format="MZ"):
    """Force the shared digest alias for commands that shadow a DOS image."""
    return _dos_guest_name(filename, source_sha256, image_format, commands=_BUILTINS)
