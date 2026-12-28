"""Opt-in macOS WindowServer checks using only the owned helper and guest."""
import hashlib
import io
import os

from PIL import Image
import pytest

from test_qemu_clock_budget_native import clock_runtime, clock_disk, park
from test_qemu_dos_process_native import create_project, launch_options, process_record, com_address, read_bytes
from support.qemu_video_frame_fixture import video_frame_program
from test_qemu_dos_le_checkpoint_native import _checkpoint_tool
from test_qemu_video_frame_native import _command, video_witness

pytestmark = pytest.mark.skipif(os.environ.get('FDISBULL_REQUIRE_QEMU_WINDOW') != '1',
                                reason='Opt in to an actual macOS desktop window and native DOS')


def _check_surface(project, debug, state):
    surface = debug.capture_surface()
    data, = project.db.execute('SELECT data FROM debug_artifacts WHERE id=?',
                               (surface['artifact'],)).fetchone()
    with Image.open(io.BytesIO(data)) as image:
        assert image.size == (state['frame']['width'], state['frame']['height'])
        assert hashlib.sha256(image.convert('RGB').tobytes()).hexdigest() == state['frame']['rgb_sha256']


def test_stopped_launch_window_refresh_and_replacement(tmp_path, clock_runtime, clock_disk, record_property):
    code, offsets = video_frame_program(tmp_path, clock_runtime['nasm'])
    _, project = create_project(tmp_path, code)
    options = launch_options(clock_runtime, clock_disk, qemu_clock='virtual', dot_mode=True,
                             qemu_checkpoint_tool=str(_checkpoint_tool()), boot_timeout_ms=30000)
    with project, project.debugger(clock_runtime['executable'], tmp_path, **options) as debug:
        first = debug.dot_mode()
        assert debug.metadata['window_requested'] is True
        assert first['enabled'] and first['native_window'] and first['window_number'] > 0
        assert first['source'] == 'qemu_display_surface' and first['view_only']
        assert not any(first[k] for k in ('host_input_capture', 'host_keyboard_forwarded', 'host_mouse_forwarded'))
        assert 'viewer_url' not in first
        process = debug._preview_viewer.child
        record_property('desktop_receipt', 'on-screen window number + matching helper PID + backing RGB')
        info = process_record(debug)
        park(debug, com_address(info, offsets['ready']))
        assert debug.dot_mode() == first
        before, cpu = debug.clock_observe(), debug.registers()
        second = debug.spectator_frame(timeout_ms=3000)
        assert second['window_number'] == first['window_number']
        assert second['frame']['rgb_sha256'] != first['frame']['rgb_sha256']
        assert second['frame']['completed_guest_frame'] is None
        after = debug.clock_observe()
        assert all(after[key] == before[key] for key in ('virtual_ns', 'epoch', 'counter'))
        assert debug.registers() == cpu
        _check_surface(project, debug, second)
        record_property('screen_rgb_sha256', second['frame']['rgb_sha256'])
        assert debug.spectator_frame(timeout_ms=3000) == second
        saved = debug.save_machine_state()
        debug.load_machine_state(saved['artifact'])
        assert process.poll() is not None and not debug.dot_mode()['enabled']
        assert debug.dot_mode(True, preview='native-window', timeout_ms=10000)['enabled']
        replacement = debug._preview_viewer.child
    assert replacement.poll() is not None


def test_explicit_refresh_tracks_guest_changes_without_running_the_guest(video_witness, record_property):
    """One view follows alternating guest-authored palettes across repeated stops."""
    with video_witness(precise=False) as (project, debug, symbols, _):
        initial = debug.dot_mode(True, preview='native-window', timeout_ms=10000)
        viewer = debug._preview_viewer.child
        previous = initial
        images = {0: initial['frame']['rgb_sha256']}
        commands = ('mutate', 'restore') * 12
        for i, command in enumerate(commands):
            _command(debug, symbols, command)
            index = int(command == 'mutate')
            assert read_bytes(debug, symbols['mutation_count'], 1) == bytes([index])
            # A guest change is invisible until an explicit stopped refresh.
            assert debug.dot_mode() == previous
            clock, registers = debug.clock_observe(), debug.registers()
            current = debug.spectator_frame(timeout_ms=3000)
            assert current['native_window'] and current['window_number'] == initial['window_number']
            assert debug._preview_viewer.child is viewer and viewer.poll() is None
            assert current['view_only'] and not any(current[k] for k in (
                'host_input_capture', 'host_keyboard_forwarded', 'host_mouse_forwarded'))
            assert current['frame']['completed_guest_frame'] is None
            image = current['frame']['rgb_sha256']
            assert image != previous['frame']['rgb_sha256']
            if index not in images:
                images[index] = image
            assert images[index] == image
            # Corroborate each distinct rendering against a separately archived surface.
            if i < 2:
                _check_surface(project, debug, current)
            after = debug.clock_observe()
            assert all(after[k] == clock[k] for k in ('virtual_ns', 'epoch', 'counter'))
            assert debug.registers() == registers
            previous = current
        assert not debug.dot_mode(False)['enabled'] and viewer.poll() is not None
        with pytest.raises(ValueError, match='Enable'):
            debug.spectator_frame()
        record_property('stopped_refreshes', len(commands))
        record_property('baseline_sha256', images[0])
        record_property('changed_sha256', images[1])
        record_property('helper_reaped', True)


def test_no_publication_if_window_confirmation_fails(tmp_path, clock_runtime, clock_disk, monkeypatch):
    from fdisbull import qemu_spectator
    _, project = create_project(tmp_path, b'\xb8\x00\x4c\xcd\x21')
    helpers = []

    def refuse(self, image, deadline):
        helpers.append(self.child)
        raise ValueError('test refused the first surface')
    monkeypatch.setattr(qemu_spectator.NativeWindow, 'update', refuse)
    options = launch_options(clock_runtime, clock_disk, window=True, boot_timeout_ms=30000)
    with project:
        with pytest.raises(ValueError, match='refused the first surface'):
            project.debugger(clock_runtime['executable'], tmp_path, **options)
        assert len(helpers) == 1 and helpers[0].poll() is not None
        assert not project._live_debuggers
        assert not project.db.execute('SELECT * FROM debug_runs').fetchall()


def test_appkit_local_event_filter(tmp_path, record_property):
    """Route synthetic events only to a test panel. No OS event injection."""
    import subprocess
    from fdisbull.qemu_native_window import _SOURCE
    source = tmp_path / 'filter.m'
    source.write_text(r'''
#define main spectator_entry
#include "qemu-spectator.m"
#undef main
int main(void) {
    @autoreleasepool {
        [NSApplication sharedApplication];
        [NSApp setActivationPolicy:NSApplicationActivationPolicyAccessory];
        SnapshotPanel *p = [[SnapshotPanel alloc] initWithContentRect:NSMakeRect(0,0,320,200)
            styleMask:NSWindowStyleMaskTitled | NSWindowStyleMaskClosable | NSWindowStyleMaskNonactivatingPanel
            backing:NSBackingStoreBuffered defer:NO];
        if (!p || p.canBecomeKeyWindow || p.canBecomeMainWindow) return 2;
        for (NSNumber *n in @[@(NSEventTypeKeyDown), @(NSEventTypeKeyUp)]) {
            NSEvent *e = [NSEvent keyEventWithType:n.integerValue location:NSZeroPoint
                modifierFlags:0 timestamp:0 windowNumber:p.windowNumber context:nil
                characters:@"a" charactersIgnoringModifiers:@"a" isARepeat:NO keyCode:0];
            if (![p filtersInput:e]) return 3;
            [p sendEvent:e];
        }
        for (NSNumber *n in @[@(NSEventTypeLeftMouseDown), @(NSEventTypeRightMouseDown)]) {
            for (int y=40; y<=210; y+=170) {
                NSEvent *e = [NSEvent mouseEventWithType:n.integerValue location:NSMakePoint(40,y)
                    modifierFlags:0 timestamp:0 windowNumber:p.windowNumber context:nil
                    eventNumber:0 clickCount:1 pressure:1];
                if ([p filtersInput:e] != (y==40)) return 4;
                if (y==40) [p sendEvent:e];
            }
        }
        // Check only this panel. Resizing and ordering it out must not
        // activate it or let the helper acknowledge an invisible window.
        p.hidesOnDeactivate = NO;
        p.animationBehavior = NSWindowAnimationBehaviorNone;
        [p center];
        for (int i=0; i<3; ++i) {
            [p setContentSize:NSMakeSize(320+16*i, 200+10*i)];
            [p orderFrontRegardless];
            NSDate *deadline = [NSDate dateWithTimeIntervalSinceNow:0.6];
            while (!displayed(p) && deadline.timeIntervalSinceNow > 0) {
                [NSRunLoop.currentRunLoop runUntilDate:[NSDate dateWithTimeIntervalSinceNow:0.01]];
            }
            if (!displayed(p) || p.keyWindow || p.mainWindow) return 5;
            [p orderOut:nil];
            if (displayed(p)) return 6;
        }
        return 0;
    }
}
''')
    exe = tmp_path / 'filter'
    subprocess.run(['/usr/bin/clang', '-fobjc-arc', '-framework', 'Cocoa',
                    '-I', str(_SOURCE.parent), str(source), '-o', str(exe)], check=True, timeout=30)
    subprocess.run([str(exe)], check=True, timeout=5, stdout=subprocess.PIPE, stdin=subprocess.DEVNULL)
    record_property('nonactivating_show_hide_cycles', 3)


def test_window_follows_mz_child_lifetime(tmp_path, clock_runtime, clock_disk):
    from support.dos_process_fixture import mz_exit
    from test_qemu_dos_process_native import assert_completion
    code, fixture = mz_exit()
    binary, project = create_project(tmp_path, code, mz=True)
    options = launch_options(clock_runtime, clock_disk, window=True, boot_timeout_ms=30000)
    with project, project.debugger(clock_runtime['executable'], tmp_path, **options) as debug:
        assert debug.dot_mode()['native_window']
        helper = debug._preview_viewer.child
        assert_completion(debug, debug.run(timeout_ms=5000), exit_code=fixture['exit_code'])
        assert helper.poll() is not None and not debug.dot_mode()['enabled']
    assert binary.read_bytes() == code
