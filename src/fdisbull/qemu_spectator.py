"""Explicit stopped views with no guest input or automatic machine advancement."""
import base64
from copy import deepcopy
import hashlib
import io
import threading
import time

from .operation_budget import deadline_scope, request_deadline
from .qemu_native_window import NativeWindow
from .qemu_frame_contract import FRAME_SOURCE
from .windows_ui import _Spectator


def _state():
    return dict(mode='retained-source', enabled=False, view_only=True, native_window=False,
                host_input_capture=False, host_keyboard_forwarded=False,
                host_mouse_forwarded=False, source=FRAME_SOURCE, frame=None)


class _Preview(_Spectator):
    poll_interval = 0.05
    title = heading = 'QEMU DOS retained-source preview'
    description = ('Last explicit capture only. Run debug-spectator-frame to refresh. '
                   'The guest may have changed since this capture.')

    def __init__(self):
        # HTTP handlers own only this buffer. Give them no session or VM handle.
        super().__init__(None)

    def state(self):
        # The URL belongs only in the explicit enable response.
        with self.lock:
            return dict(_state(), enabled=not self.closed, frame=deepcopy(self.frame))

    def url(self):
        return super().state()['viewer_url']


class _SurfacePreview(_Preview):
    title = heading = 'QEMU DOS stopped-surface preview'
    description = ('Last explicit stopped display only. The program may be partway through a draw. '
                   'Run debug-spectator-frame to refresh.')

    def state(self):
        return dict(super().state(), mode='stopped-surface', source='qemu_display_surface',
                    refresh='explicit-stopped')


def _require_surface_history_idle(session):
    # A QMP screendump can affect the emulated display. Its ordinary machine
    # operation guard invalidates live history before touching the transport.
    # Refuse the optional viewer read earlier, under the same owner lock.
    for field in ('_qemu_history_live', '_qemu_le_history_live', '_qemu_cpu_delta_history'):
        history = getattr(session, field, None)
        if history and (history.get('valid') or history.get('frozen')):
            raise ValueError('Stopped display preview cannot capture during active rewind '
                             'or CPU delta history. Use retained-source if available.')


def _surface_png(image):
    # The stopped screendump has no guest frame number or completion fence.
    output = io.BytesIO()
    image.save(output, format='PNG')
    data = output.getvalue()
    return data, dict(width=image.width, height=image.height,
                      sha256=hashlib.sha256(data).hexdigest(), completed_guest_frame=None)


def _owner(session):
    vm = session.vm
    return (id(vm), id(vm.lock), id(getattr(vm, 'process', None)),
            id(vm.qmp), id(getattr(vm.qmp, 'socket', None)),
            id(vm.gdb), id(getattr(vm.gdb, 'socket', None)),
            id(getattr(vm, 'observation_authority', None)),
            session.session_id, session._runtime_epoch, getattr(session, '_checkpoint_epoch', None))


def _raster(data, owner):
    identity = data['frame_identity']
    png = base64.b64decode(data['png_base64'], validate=True)
    if (data['source'] != FRAME_SOURCE or data['completed_source_raster'] is not True
            or data['encoding'] != 'png' or not png.startswith(b'\x89PNG\r\n\x1a\n')
            or hashlib.sha256(png).hexdigest() != data['sha256']
            or (identity['owner_lifetime'], identity['runtime_epoch'], identity['checkpoint_epoch']) != owner[-3:]
            or identity['frame_id'] != data['frame_id']):
        raise ValueError('Preview requires an intact retained PNG from this DOS lifetime')
    # Do not export stream selectors, run identifiers, paths or control receipts.
    return png, {key: data[key] for key in ('frame_id', 'mode_id', 'frame_profile', 'width',
                                           'height', 'captured_ns', 'sha256', 'atomic')}


class QemuSpectatorMixin:
    def _preview_lock(self):
        # Disable must not wait for a guest read or let it reopen a revoked URL.
        return self.__dict__.setdefault('_preview_mutex', threading.RLock())

    def _revoke_preview(self, *, closing=False):
        with self._preview_lock():
            self._preview_ticket = object()
            if closing:
                self._preview_closing = True
            self.__dict__.pop('_preview_owner', None)
            viewer = self.__dict__.pop('_preview_viewer', None)
            pending = self.__dict__.pop('_preview_pending', None)
        for item in (viewer, pending):
            if item is None:
                continue
            try:
                try:
                    if not isinstance(item, NativeWindow):
                        item.unavailable('revoked')
                finally:
                    item.close()
            except Exception as exc:
                # An observer failure must not prevent process/epoch retirement.
                self._preview_cleanup_error = type(exc).__name__

    def _disabled_preview(self):
        result = _state()
        if getattr(self, '_preview_cleanup_error', None):
            result['cleanup_error'] = self._preview_cleanup_error
        return result

    def dot_mode(self, enabled=None, *, preview=None, timeout_ms=None):
        """Select one stopped viewer explicitly. A mode change requires disable first."""
        if enabled is not None and type(enabled) is not bool:
            raise ValueError('enabled must be boolean')
        if enabled is True:
            if preview not in ('retained-source', 'stopped-surface', 'native-window'):
                raise ValueError('Select preview="retained-source", "stopped-surface" or "native-window"')
            if timeout_ms is None:
                timeout_ms = 10000 if preview == 'native-window' else 1000
            return self._publish_preview(timeout_ms, enable=preview)
        if preview is not None:
            raise ValueError('preview applies only to explicit enable')
        if enabled is False:
            self._revoke_preview()
            return self._disabled_preview()
        with self._preview_lock():
            viewer = getattr(self, '_preview_viewer', None)
            state = viewer.state() if viewer else self._disabled_preview()
            if viewer and not state['enabled']:
                self._revoke_preview()
            return state

    def spectator_frame(self, *, timeout_ms=1000):
        return self._publish_preview(timeout_ms, enable=False)

    def _publish_preview(self, timeout_ms, *, enable):
        vm = self.vm
        deadline = request_deadline(self, timeout_ms)
        for scope in (self, vm, vm.qmp, vm.gdb):
            limit = getattr(scope, '_deadline' if scope is self else 'operation_deadline', None)
            if limit is not None:
                deadline = min(deadline, limit)
        with self._preview_lock():
            current = getattr(self, '_preview_viewer', None)
            if isinstance(current, NativeWindow) and not current.state()['enabled']:
                self._revoke_preview()
                current = None
            ticket = self.__dict__.setdefault('_preview_ticket', object())
            if not enable and not current:
                raise ValueError('Enable retained-source preview, stopped-surface preview or a native window first')
            if current and enable and current.state()['mode'] != enable:
                raise ValueError('Disable the current spectator before selecting another')
            native = enable == 'native-window' or isinstance(current, NativeWindow)
            surface = enable == 'stopped-surface' or isinstance(current, _SurfacePreview)
            owner = _owner(self)
            if getattr(self, '_preview_busy', False):
                raise ValueError('A spectator capture is already in progress')
            self._preview_busy = True

        def check():
            if time.monotonic() >= deadline:
                raise TimeoutError('Preview deadline expired')
            if (self._preview_ticket is not ticket or getattr(self, '_preview_closing', False)
                    or self.closed or self.vm is not vm or _owner(self) != owner):
                raise ValueError('Preview owner changed or preview revoked')
            if getattr(self, '_preview_owner', owner) != owner:
                raise ValueError('Preview cannot follow a replacement machine')

        lock = vm.lock
        def acquire():
            if not lock.acquire(timeout=max(0, deadline - time.monotonic())):
                raise TimeoutError('Preview could not acquire machine before deadline')

        acquired = False
        try:
            viewer = current
            if native and current is None:
                if not self.capabilities.get('native_stopped_window'):
                    raise ValueError('Native window requires macOS and QEMU screendump support')
                # Avoid launching a helper for an already incompatible session.
                # History can start during helper startup, so check again below.
                acquire()
                try:
                    check()
                    _require_surface_history_idle(self)
                finally:
                    lock.release()
                # Compiler and AppKit startup hold neither the machine nor the
                # publication lock. The helper has no pixels until admission.
                check()
                viewer = NativeWindow(deadline, check)
                try:
                    with self._preview_lock():
                        check()
                        self._preview_pending = viewer
                except BaseException:
                    viewer.close()
                    raise
            acquire()
            acquired = True
            check()
            if getattr(self, '_preview_viewer', None) is not current:
                raise ValueError('Preview changed during admission')
            self._runtime_admit()
            if native or surface:
                _require_surface_history_idle(self)
            if native:
                if not self.capabilities.get('native_stopped_window'):
                    raise ValueError('Native window requires macOS and QEMU screendump support')
                with deadline_scope(self, deadline):
                    image = self._window_surface(check)
                check()
                self._runtime_admit()
                viewer.update(image, deadline)
                with self._preview_lock():
                    check()
                    state = viewer.state()
                    if not state['enabled']:
                        raise ValueError('Native spectator was closed during presentation')
                    self.__dict__.pop('_preview_pending', None)
                    self._preview_viewer = viewer
                    self._preview_owner = owner
                    return state
            if surface:
                if not self.capabilities.get('stopped_surface_preview'):
                    raise ValueError('Stopped-surface preview requires QEMU screendump support')
                with deadline_scope(self, deadline):
                    image = self._window_surface(check)
                check()
                png, frame = _surface_png(image)
            else:
                if not self.capabilities.get('frame_contract'):
                    raise ValueError('Preview requires the owned retained-frame contract')
                check()
                # This existing operation enforces stopped ownership, pending events,
                # history fences, source raster validation and all transport deadlines.
                remaining_ms = int((deadline - time.monotonic()) * 1000)
                if remaining_ms <= 0:
                    raise TimeoutError('Preview has no time left for capture')
                data = self._frame_screenshot(encoding='png', timeout_ms=remaining_ms)
                png, frame = _raster(data, owner)
            check()
            self._runtime_admit()
            with self._preview_lock():
                check()
                viewer = getattr(self, '_preview_viewer', None)
                if viewer is None:
                    viewer = self._preview_viewer = _SurfacePreview() if surface else _Preview()
                    self._preview_owner = owner
                check()
                viewer.update(png, frame)
                result = viewer.state()
                if enable:
                    result['viewer_url'] = viewer.url()
                return result
        except BaseException:
            with self._preview_lock():
                if self._preview_ticket is ticket:
                    self._revoke_preview()
            raise
        finally:
            if acquired:
                lock.release()
            with self._preview_lock():
                self._preview_busy = False
