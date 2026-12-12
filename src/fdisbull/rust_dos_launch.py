"""DOS guest names for Rust-DOS command-line launches."""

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


def guest_name(filename, source_sha256, image_format="MZ"):
    """Force the shared digest alias for commands that shadow a DOS image."""
    if filename.partition(".")[0].upper() in _BUILTINS:
        filename = ""  # Force the same fallback as a non-8.3 filename.
    return _dos_guest_name(filename, source_sha256, image_format)
