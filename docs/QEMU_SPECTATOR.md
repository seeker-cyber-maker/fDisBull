# QEMU DOS spectator modes

The default launch is headless. For a COM or MZ session, choose one of three
view-only modes. Disable the current viewer before switching. None advances the
guest, schedules input or polls the machine for frames.

## Viewing during rewind

Opening or refreshing a native window or stopped-surface preview requires
a QEMU screendump. While a DOS or embedded LE rewind cursor is valid, or a
CPU delta history is valid or frozen, these requests refuse before capture
and preserve the history. A refused refresh closes the viewer. Reading the
last viewer receipt and disabling the viewer remain available. A supported
retained-source preview reads the existing source raster without a screendump.
This protection applies to viewers. A separate explicit surface capture can
still invalidate a live rewind cursor.

## Native macOS window

Pass `window=True` or `dot_mode=True` to `project.debugger` with
`backend="qemu-dos"`. The session must present its first stopped QEMU display
surface before it publishes a run. A missing desktop, compiler, screendump
command or visible-window receipt fails the launch. Raw boot and the IDA
endpoint keep their original window restrictions.

An existing stopped debugger can use
`debug.dot_mode(True, preview="native-window")` or `debug-spectator` with
`{"enabled":true,"preview":"native-window"}`. Opening the panel has a default
10-second allowance. Launch uses the existing boot deadline. Read the last
receipt with `debug.dot_mode()`. Request another stopped display with
`debug.spectator_frame()` or `debug-spectator-frame` (default one second).
Disable with `debug.dot_mode(False)` or close the panel. A new capture epoch,
machine replacement, failed refresh or session close retires the viewer.
Explicitly open a new one after a restore.

The bundled Objective-C source builds on demand in a private executable
temporary directory using the installed Apple command line tools. The
nonactivating AppKit panel receives RGB through a pipe. It cannot become the
key window. It drops keyboard and content-click events, leaving window
controls to AppKit. The return pipe accepts only a window number, dimensions
and a digest of the backing pixels. QEMU keeps its display disabled and
receives no desktop events. The helper has no debugger descriptors, guest
control channel or project argument.

Each receipt requires a successful draw of the current bitmap and a visible
window owned by the helper in WindowServer. The RGB digest covers the bitmap
before host scaling. It does not attest to unobscured desktop pixels. A
stopped QMP surface can include an unfinished guest draw. It may stay on the
screen after execution resumes. It carries no frame ID, timing guarantee or
continuous refresh claim. A screendump can change debugger observation
state. Reacquire current action tokens after a capture.

Set `FDISBULL_REQUIRE_QEMU_WINDOW=1` with the native clock, DOS disk and
checkpoint fixtures for `tests/test_qemu_native_window_native.py`. It opens a
temporary panel, verifies RGB against a separately stored surface, checks
guest time and selected CPU, restores a checkpoint and tests failed-launch
cleanup and retirement on MZ exit. The local event test constructs AppKit events only inside its own
test panel. It sends nothing to the host desktop or other applications.

## Stopped display in a local browser

Use this mode for an ordinary text-mode or graphics session without a desktop
window. Check `debug.capabilities["stopped_surface_preview"]` for QEMU
`screendump` support. A standard clock is sufficient. You do not need a
video stream or precise retrace.

With the DOS process stopped, call
`debug.dot_mode(True, preview="stopped-surface")` or send
`debug-spectator` with `{"enabled":true,"preview":"stopped-surface"}`.
Open the private `viewer_url` from that reply locally. After moving to a new
stop, call `debug.spectator_frame()` or `debug-spectator-frame` to replace
the PNG. Disable with `debug.dot_mode(False)` or send
`debug-spectator` with `{"enabled":false}`. Both loopback modes use the
same deadlines, privacy precautions and revocation rules below.

The receipt identifies `source="qemu_display_surface"` and includes the
PNG dimensions and SHA-256. The surface can show an unfinished draw.
There is no frame ID or completion guarantee. A screendump can change
debugger observation state, so reacquire current action tokens after a
capture. The preview stores no project screenshot. Request a separate
surface capture if you need one. The debugger never substitutes this mode
when a retained-source capture fails.

## Retained-source loopback preview

This mode needs no native desktop and serves only the last explicitly
captured PNG.

Use a stopped COM or MZ process with the native retained-frame extension,
virtual clock and precise retrace. Start the video frame stream separately
and let the guest produce a complete supported source raster before enabling
the preview. The preview never starts a stream, advances the guest or falls
back to a host screenshot.

In a persistent debugger workspace, send these operations with the current
project and run identifiers.

| Operation | Additional parameters | Result |
| --- | --- | --- |
| `debug-spectator` | none | Current preview state without a URL |
| `debug-spectator` | `{"enabled":true,"preview":"retained-source"}` | Read one stopped frame and return a private loopback `viewer_url` |
| `debug-spectator-frame` | none | Replace the one retained PNG, returning frame metadata |
| `debug-spectator` | `{"enabled":false}` | Clear the buffer and close the listener |

Python callers can use `debug.dot_mode(True, preview='retained-source')`,
`debug.spectator_frame()` and `debug.dot_mode(False)`. Enable and refresh
accept `timeout_ms` (default 1000) within the caller's deadline. A failed
frame read revokes the preview. A DOS capture epoch change, checkpoint
replacement or session close also revokes it. Enable again to obtain a new
URL after revocation.

## Loopback access and refresh

Open the returned URL manually in a trusted local client. Keep it private.
Anyone with that URL and access to this host's loopback can read the frame.
Keep the enable reply out of logs and shared transcripts. A browser can retain
history or copies of pixels it already received. Revocation stops further
access through the listener.

The page reloads its in-memory view periodically. It cannot request a guest
capture, send input or read project files. A viewer can still see an older
frame while the guest moves. Both modes report the PNG digest. Only the retained-source
mode identifies a completed source raster. It does not establish atomic CPU state or a completed application
draw. Use an explicit debugger capture for a persistent artifact.

## Verification

`tests/test_qemu_spectator.py` exercises public requests, loopback isolation,
ownership, failed reads and revocation with host peers. The opt-in
`tests/test_qemu_spectator_native.py` uses `FDISBULL_REQUIRE_QEMU_SPECTATOR=1`
and the pinned native clock and DOS boot fixtures. It checks a guest-authored
pixel oracle over loopback, an unchanged stopped clock during viewing and
listener shutdown. The stopped-surface case uses a small COM program that
writes two different text pages. It checks manual refresh, selected CPU
stability and matching pixels against independent stopped surface captures.
These tests do not open a browser or native display.

The native checkpoint tests open a preview and replace the owner using a
snapshot saved before the video stream started. They verify that the old
process exited, the old address refuses connections and a new owner requires
a fresh opt-in. A second test saves during the stream. Check
`owned_machine_active_video_restore` in addition to `retained_source_preview`
before planning this route. The replacement must be able to invalidate the
saved raster using `x-fdisbull-invalidate-video-frame`. Without that command,
the loader refuses the saved stream before starting a replacement, preserving
the existing stopped owner and viewer. Disabling the viewer alone leaves
the saved stream unchanged.

Set `FDISBULL_REQUIRE_QEMU_ACTIVE_VIDEO_RESTORE=1` to require a successful
active-stream replacement, or `0` to require the unsupported path. With the
variable unset, the test checks the behavior advertised by the native commands
and records the actual outcome in the `owned_video_restore` test property.

After a supported replacement, the old pixels are unavailable. Observe the
invalidated stream with `video_frame_observe()`, start a new stream with
`video_frame_start()`, and wait for a fresh raster before opting in again.
The native test performs this sequence through the public debugger. The
[optional QEMU source delta](../native/qemu-video-invalidate/README.md)
documents the matching extension.
