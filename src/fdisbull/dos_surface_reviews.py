"""Validate the reviewed DOS surface contracts without starting an emulator.

The packaged inventory carries the evidence. The source audit also checks
the owning work group, its pytest selections, profiles and test helpers.
"""
from __future__ import annotations

from collections import Counter
from functools import cache
import hashlib
from importlib.machinery import PathFinder
from importlib.util import find_spec
import json
from pathlib import Path
import re
import sys


ROOTS = {'fdisbull': 'src', 'fdisbull_player': 'player', 'fdisbull_core': 'packages/fdisbull-core/src'}
# Removing a row from both ledgers must not remove a retirement obligation.
REQUIRED_CAMPAIGNS = (
    'native-dos-program-and-tsr', 'qemm-and-protected-v86', 'desqview-task-switching',
    'real-game-comparison', 'windows-shared-core-regression', 'cold-restore-and-epoch',
    'dosbox-fallback-rehearsal',
)
RAM = 'runtime-memory-adapter'
RAM_METHODS = {'debug-bind-runtime-memory': 'bind_runtime_memory',
               'debug-runtime-memory': 'runtime_memory',
               'debug-write-runtime-memory': 'write_runtime_memory'}
# Each lane needs its own receipt. A successful collection or an unexecuted
# declaration in the work plan is never a substitute for an observation.
RAM_RUNS = {'source-host': 'source-host', 'protected': 'protected-source-native',
            'host': 'runtime-memory-host', 'native': 'runtime-memory-native',
            'stable': 'runtime-memory-paired', 'layers': 'runtime-memory-paired',
            'stable-routes': 'runtime-memory-routes', 'layers-routes': 'runtime-memory-routes'}
# The initial review is deliberately narrow. Each of these six observations
# contributes a different part of the bind, read or write contract.
REQUIRED_NODES = {
    'runtime-memory-native': {
        'tests/test_qemu_runtime_memory_native.py::test_native_flat_le_ram_write_witness_consumption_and_cold_owner_restore',
        'tests/test_qemu_runtime_memory_native.py::test_native_paged_linear_refuses_while_explicit_physical_witness_remains_available',
    },
    'runtime-memory-paired': {
        'tests/test_qemu_runtime_memory_paired_native.py::test_paired_five_dice_physical_scorecard',
        'tests/test_qemu_runtime_memory_paired_native.py::test_paired_snake_linear_growth_and_reset',
        'tests/test_qemu_runtime_memory_paired_native.py::test_paired_authored_scratch_preimage_retirement_and_exit',
    },
    'runtime-memory-routes': {
        'tests/test_paired_runtime_memory_routes_native.py::test_paired_status_json_script_and_reopened_state',
    },
}
TEST_SUPPORT = {'tests/conftest.py', 'tests/support/dos_process_fixture.py',
                'tests/support/qemu_child_python.py', 'tests/test_qemu_game_cli_native.py',
                'tests/test_qemu_dos_workloads_native.py', 'tests/test_qemu_dosbox_parity_native.py'}


CONTROLS = 'macro-movement-proof'
CONTROL_METHODS = {'debug-macro': 'macro', 'debug-move': 'move', 'debug-proof-check': 'proof_check'}
CONTROL_RUNS = {
    'host': ['macro-host', 'movement-host', 'proof-host'],
    'direct': ['macro-native', 'movement-native'],
    'native-layers': ['movement-native'],
    'actions': ['application-actions-paired', 'application-interruptions-paired'],
    'layers': ['application-actions-paired', 'application-interruptions-paired'],
    'legacylayers': ['workflow-legacy'],
    'clock': ['clock-input-native'],
    'history': ['histories-native'],
}
CONTROL_ACTIONS = {
    'tests/test_qemu_macro_run_paired_native.py::test_paired_five_dice_timed_macro_and_saved_script',
    'tests/test_qemu_model_proof_paired_native.py::test_paired_paused_snake_tick_public_and_saved_model_checks',
    'tests/test_qemu_movement_game_native.py::test_paired_snake_steps_release_before_the_next_movement',
    'tests/test_qemu_macro_stop_paired_native.py::test_paired_macro_first_key_stop_and_cleanup',
    'tests/test_qemu_move_stop_paired_native.py::test_paired_script_move_preserves_first_irq_stop',
}
CONTROL_DIRECT = {
    'tests/test_qemu_macros_native.py::test_native_macro_public_input_wait_saved_script_and_cold_evidence',
    'tests/test_qemu_macros_native.py::test_native_macro_partial_input_stops_once_and_retains_native_receipt',
    'tests/test_qemu_movement_native.py::test_authored_hold_progress_release_and_two_tick_settle[qemu]',
    'tests/test_qemu_movement_native.py::test_authored_hold_progress_release_and_two_tick_settle[dosbox]',
    'tests/test_qemu_movement_native.py::test_native_first_irq_breakpoint_preserves_stop_without_release_or_resume',
    'tests/test_qemu_movement_native.py::test_native_caller_hold_remains_owned_after_movement_rejection',
    'tests/test_qemu_movement_native.py::test_guest_update_window_detects_obstacle_and_releases[qemu]',
    'tests/test_qemu_movement_native.py::test_guest_update_window_detects_obstacle_and_releases[dosbox]',
}
WORKSPACE = 'workspace-files'
WORKSPACE_METHODS = {'debug-workspace-' + name: 'workspace_' + name.replace('-', '_') for name in (
    'status', 'files', 'read', 'seal', 'edit', 'export', 'keep', 'save-output',
    'provenance-start', 'provenance-status', 'provenance-capture', 'provenance-stop',
    'keep-policy', 'keep-policy-enabled',
)}
WORKSPACE_RUNS = {
    'host': 'workspace-host', 'helper-host': 'workspace-helper-host',
    'native': 'workspace-native', 'history': 'workspace-history-native',
    'timeline': 'workspace-timeline-native', 'json': 'workspace-json-native',
    'handles': 'workspace-handles-reference',
    'stable': 'workspace-io-reference', 'layers': 'workspace-io-reference',
}
WORKSPACE_SUPPORT = {
    'tests/conftest.py', 'tests/support/dos_workspace_fixture.py',
    'tests/support/dos_workspace_slots.py', 'tests/support/dos_guest_receiver.py',
    'tests/support/dos_process_fixture.py', 'tests/support/qemu_child_python.py',
    'tests/test_qemu_game_cli_native.py', 'tests/test_qemu_dosbox_parity_native.py',
}
HISTORIES = 'histories-and-trials'
HISTORY_METHODS = {
    **{'debug-' + name: name.replace('-', '_') for name in (
        'rewind', 'rewind-start', 'rewind-record', 'rewind-status',
        'timeline-start', 'timeline-advance', 'timeline-rewind', 'timeline-pin',
        'timeline-image', 'timeline-status', 'timeline-stop',
        'save-experiment', 'compare-experiment', 'restore-experiment',
    )},
    **{'debug-delta-' + key: 'cpu_delta_' + key for key in ('start', 'record', 'rewind', 'status', 'recover')},
}
HISTORY_RUNS = {
    'host': 'histories-host', 'native': 'histories-native', 'legacy': 'histories-legacy',
    'workspace': 'workspace-history-native', 'handles': 'workspace-handles-reference',
    'timeline': 'workspace-timeline-native', 'paired': 'histories-paired', 'stop': 'history-script-stop-native',
}
HISTORY_NODES = {
    'tests/test_paired_history_deadline_native.py::test_paired_history_script_deadline',
    'tests/test_paired_cpu_undo_routes_native.py::test_paired_cpu_undo_routes',
    'tests/test_paired_timeline_routes_native.py::test_paired_bios_timeline_rewind_and_retained_pin',
    'tests/test_paired_history_experiment_native.py::test_paired_json_experiment_effect_failure_and_baseline',
}
MOUSE = 'coordinate-mouse'
MOUSE_METHODS = {'debug-click': 'click', 'debug-click-frame': 'click_frame', 'input.mouse.click': 'click'}
MOUSE_RUNS = {
    'host': 'mouse-client-host', 'mapped': 'mapped-mouse-native', 'clock': 'clock-input-legacy',
    'renderer': 'renderer-frame-legacy', 'interaction': 'mouse-interaction-native',
    'controller': 'z-controller-mouse', 'snake': 'snake-mouse-native',
    **{f'{key}-{profile}': selector for profile in ('stable', 'layers')
       for key, selector in (('paired', 'mouse-client-paired'), ('game', 'snake-mouse-paired'),
                             ('routes', 'coordinate-client-paired'))},
}

TRACE = 'trace-events'
TRACE_METHODS = {
    'debug-trace': 'trace',
    'debug-trace-until': 'trace_until',
    'trace.read': 'trace.read',
    'trace.start': 'trace.start',
    'trace.stop': 'trace.stop',
}
TRACE_RUNS = {
    'host': 'trace-host',
    'native': 'trace-native',
    'replay': 'trace-fetch-native',
    'pair': 'trace-fetch-paired',
    'legacy': 'trace-legacy',
    'stable': 'trace-stable',
    'protected': 'protected-source-native',
}

TIMING = 'clock-and-physical-input'
TIMING_METHODS = {
    'debug-keyboard-down': 'keyboard_key_down',
    'debug-keyboard-press': 'keyboard_press',
    'debug-keyboard-state': 'keyboard_state',
    'debug-keyboard-type': 'keyboard_type',
    'debug-keyboard-up': 'keyboard_key_up',
    'debug-memory-rule-run': 'memory_rule_run',
    'debug-wait': 'wait',
    'execution.timing': 'execution.timing',
    'input.keyboard.down': 'input.keyboard.down',
    'input.keyboard.press': 'input.keyboard.press',
    'input.keyboard.state': 'input.keyboard.state',
    'input.keyboard.type': 'input.keyboard.type',
    'input.keyboard.up': 'input.keyboard.up',
    'input.mouse.button': 'input.mouse.button',
    'input.mouse.move': 'input.mouse.move',
    'input.mouse.state': 'input.mouse.state',
}
TIMING_RUNS = {
    'host': 'clock-input-host',
    'keys-host': 'keyboard-client-host',
    'keyboard-stable': 'keyboard-client-paired',
    'keyboard-layers': 'keyboard-client-paired',
    'timer-host': 'timing-client-host',
    'timer-stable': 'timing-client-paired',
    'timer-layers': 'timing-client-paired',
    'frames-host': 'frame-key-client-host',
    'held-stable': 'frame-key-client-paired',
    'held-layers': 'frame-key-client-paired',
    'draw-stable': 'input-redraw-paired',
    'draw-layers': 'input-redraw-paired',
    'chord-stable': 'script-key-recovery-paired',
    'chord-layers': 'script-key-recovery-paired',
    'clock': 'clock-input-native',
    'legacy': 'clock-input-legacy',
    'mouse-host': 'mouse-client-host',
    'mouse-stable': 'mouse-client-paired',
    'mouse-layers': 'mouse-client-paired',
    'snake': 'snake-mouse-native',
    'game-stable': 'snake-mouse-paired',
    'game-layers': 'snake-mouse-paired',
    'source-host': 'source-host',
    'layers': 'layers-native',
}

FRAMES = 'coherent-frames'
FRAMES_METHODS = {
    'debug-frame-advance': 'advance_frames',
    'debug-frame-inputs': 'frame_inputs',
    'debug-frame-probe': 'frame_probe',
    'debug-screenshot': 'screenshot',
    'frame.step': 'frame.step',
    'input.keyboard.frame_edges': 'input.keyboard.frame_edges',
    'python-frame-rgba': 'frame_rgba',
    'video.probe': 'video.probe',
    'video.screenshot': 'video.screenshot',
}
FRAMES_RUNS = {
    'host': 'renderer-frame-host',
    'renderer': 'renderer-frame-native',
    'raster-host': 'raster-proof-host',
    'raster': 'raster-proof-native',
    'video-host': 'video-client-host',
    'video-stable': 'video-client-paired',
    'video-layers': 'video-client-paired',
    'source-host': 'screenshot-source-host',
    'compare': 'screenshot-source-paired',
    'game-stable': 'screenshot-game-paired',
    'game-layers': 'screenshot-game-paired',
    'independent': 'screenshot-game-native',
    'cold': 'screenshot-source-cold',
    'legacy': 'renderer-frame-legacy',
    'frames-host': 'frame-key-client-host',
    'held-stable': 'frame-key-client-paired',
    'held-layers': 'frame-key-client-paired',
    'draw-stable': 'input-redraw-paired',
    'draw-layers': 'input-redraw-paired',
    'timeline': 'workspace-timeline-native',
}

HOOKS = 'screenshot-hooks'
HOOKS_METHODS = {
    'debug-screenshot-hooks': 'screenshot_hooks',
}
HOOKS_RUNS = {
    'layers-host': 'layers-host',
    'layers': 'layers-native',
    'legacy': 'layers-legacy',
    'host': 'screenshot-hooks-host',
    'native': 'screenshot-hooks-native',
    'renderer': 'renderer-frame-native',
    'source-host': 'screenshot-source-host',
    'compare': 'screenshot-source-paired',
    'game-stable': 'screenshot-game-paired',
    'game-layers': 'screenshot-game-paired',
    'independent': 'screenshot-game-native',
    'cold': 'screenshot-source-cold',
}

BLOCKS = 'planned-block-services'
BLOCKS_METHODS = {
    'udl-uil-block-services': 'block_service',
}
BLOCKS_RUNS = {
    'lab-host': 'block-services-lab',
    'host': 'block-services-host',
    'native': 'block-services-native',
}

CHECKPOINT = 'checkpoint-contract'
CHECKPOINT_METHODS = {
    'debug-save-state': 'save_state',
    'debug-load-state': 'load_state',
    'debug-save-anchor-stone': 'save_anchor_stone',
    'debug-load-anchor-stone': 'load_anchor_stone',
    'state.save': 'state.save',
    'state.load': 'state.load',
}
CHECKPOINT_RUNS = {
    'alias-layers': 'checkpoint-alias-paired',
    'alias-stable': 'checkpoint-alias-paired',
    'child-layers': 'checkpoint-child-paired',
    'child-stable': 'checkpoint-child-paired',
    'client-host': 'checkpoint-client-host',
    'client-layers': 'checkpoint-client-paired',
    'client-stable': 'checkpoint-client-paired',
    'cold': 'screenshot-source-cold',
    'direct': 'direct-restore-legacy',
    'host': 'checkpoint-host',
    'image-first': 'checkpoint-producer-native',
    'image-reverse': 'checkpoint-producer-native',
    'input-layers': 'checkpoint-input-paired',
    'input-stable': 'checkpoint-input-paired',
    'legacy': 'checkpoint-legacy',
    'native': 'checkpoint-native',
    'paged': 'paged-identity-legacy',
    'pio': 'sync-pio-native',
    'pio-cold': 'sync-pio-checkpoint-native',
    'protected': 'protected-source-native',
    'rpc-layers': 'checkpoint-snake-rpc-paired',
    'rpc-stable': 'checkpoint-snake-rpc-paired',
    'script': 'checkpoint-script-native',
    'tsr-layers': 'checkpoint-tsr-paired',
    'tsr-stable': 'checkpoint-tsr-paired',
    'workspace': 'workspace-native',
}

SCENE = 'scene-workflows'
SCENE_METHODS = {
    'debug-assisted-travel': 'assisted_travel',
    'debug-scene-act': 'scene_act',
    'debug-scene-assert': 'scene_assert',
    'debug-scene-check': 'scene_check',
    'debug-scene-click': 'scene_click',
    'debug-scene-navigation': 'scene_navigation',
    'debug-scene-wait': 'scene_wait',
    'debug-spatial-action': 'spatial_action',
    'debug-spatial-policy': 'spatial_policy',
    'debug-text-act': 'text_act',
    'debug-text-observe': 'text_observe',
    'debug-workflow-act': 'workflow_act',
    'debug-workflow-observe': 'workflow_observe',
}
SCENE_RUNS = {
    'action': 'runtime-scene-act-native',
    'actions-host': 'runtime-scene-act-host',
    'frame': 'runtime-scene1-frame-wait-native',
    'histories': 'histories-native',
    'independent': 'real-game-qemu-only',
    'interaction': 'mouse-interaction-native',
    'legacy': 'workflow-legacy',
    'mapped': 'mapped-mouse-native',
    'passive': 'runtime-scenes-native',
    'passive-host': 'runtime-scenes-host',
    'renderer': 'renderer-frame-native',
    'spatial': 'spatial-policy-native',
    'spatial-host': 'spatial-policy-host',
    'wait': 'runtime-scene-wait-native',
    'wait-host': 'runtime-scene-wait-host',
    'workflow-host': 'workflow-adapters-host',
    'workflow-layers': 'workflow-adapters-native',
    'workflow-stable': 'workflow-adapters-native',
}

DISPLAY = 'native-display-window'
DISPLAY_RUNS = {
    'panel': 'appkit-window-native', 'preview': 'retained-preview-native',
    'host': 'consumers-host', 'legacy': 'window-legacy',
}
DISPLAY_FIXTURES = {
    'src/fdisbull/native_runtime/qemu-spectator.m',
    'experimental/dosbox-x/headless-agent.patch',
    'experimental/dosbox-x/layers/headless-agent.patch',
}
LINUX_DISPLAY_GUARD = 'tests/test_dosbox_window.py::test_window_requires_display_on_linux_when_no_driver_is_selected'

CONSUMERS = 'remote-consumers'
CONSUMER_RUNS = {
    'bridge': 'fallback-dosbox-qemu',
    'client': 'consumer-qemu-native',
    'cold': 'screenshot-source-cold',
    'consumers-host': 'consumers-host',
    'core': 'core-native',
    'doctor': 'guest-doctor-native',
    'doctor-host': 'guest-doctor-host',
    'fallback': 'fallback-paired',
    'fallback-host': 'fallback-host',
    'host': 'consumer-delivery-host',
    'interaction': 'mouse-interaction-native',
    'legacy': 'workflow-legacy',
    'offline': 'offline-client-native',
    'offline-host': 'offline-client-host',
    'pio-cold': 'sync-pio-checkpoint-native',
    'snake': 'snake-mouse-native',
    'workflow-layers': 'workflow-adapters-native',
    'workflow-stable': 'workflow-adapters-native',
    'z-host': 'z-controller-host',
    'z-mouse': 'z-controller-mouse',
    'z-native': 'z-controller-native',
    'z-paired': 'z-controller-paired',
}
CONSUMER_FILES = {
    'scripts/check_ci_qualification.py',
    'scripts/ci/native-unified.sh',
    'scripts/ci/retained-runtime-base.py',
    'scripts/ci/unified-acceptance.sh',
    'scripts/ci/unified-runtime-inputs.py',
    'scripts/qemu_dos_offline.py',
    'src/fdisbull/dos_guest/__init__.py',
    'src/fdisbull/dos_guest/broker.py',
    'src/fdisbull/dos_guest/dos_workspace_loader.asm',
    'src/fdisbull/dos_guest/init.sh',
    'src/fdisbull/dos_guest/offline_keys.asm',
    'src/fdisbull/dos_guest/process_loader.asm',
    'src/fdisbull/dos_guest/qemu_doctor.asm',
    'src/fdisbull/dos_guest/workspace_mbr.asm',
}

DOS_SOURCE = 'source-and-protected-dos'
DOS_SOURCE_ROUTES = {
    'debug-desqview-observe': 'desqview_observe', 'debug-memory-apply': 'memory_apply',
    'debug-memory-rule-tick': 'memory_rule_tick', 'debug-memory-snapshot': 'memory_snapshot',
    'session.start': 'Project.debugger(backend=qemu-dos, dos_boot_image=...) -> QemuDOSProcessSession',
    'private-target-and-entry': 'QemuDOSProcessSession',
    'process-and-resident-completion': 'debug-dos-process / QemuDOSProcessSession.dos_process_info',
    'protected-v86-memory': 'debug-memory-translation',
}
DOS_SOURCE_NATIVE = {'private-target-and-entry', 'protected-v86-memory', 'process-and-resident-completion'}
DOS_SOURCE_FILES = {
    'src/fdisbull/dos_guest/process_loader.asm', 'src/fdisbull/data/qpi-probe.json',
    'src/fdisbull/data/FdisbullQpiProbe.txt', 'src/fdisbull/data/desqview-probe.json',
    'src/fdisbull/data/FdisbullDesqviewProbe.txt', 'src/fdisbull/data/freedos-runtime-recipe.json',
}
DOS_SOURCE_RUNS = {
    'protected': 'protected-source-native', 'core': 'core-native', 'source-host': 'source-host',
    'counter': 'guest-counter-native', 'observation': 'desqview-report-native', 'lost': 'dos-owner-loss-native',
    'exec-host': 'dos-execution-host', 'modes-host': 'mode-fixtures-host', 'vendor-host': 'vendor-observation-host',
    'legacy': 'protected-mode-legacy', 'qemm': 'qemm-edr-native', 'qgame': 'qemm-game-paired',
    'dv': 'desqview-native', 'dvgame': 'desqview-game-native', 'dvdice': 'desqview-dice-native',
    **{key + '-' + ref: selector for ref in ('layers', 'stable') for key, selector in (
        ('child', 'checkpoint-child-paired'), ('tsr', 'checkpoint-tsr-paired'),
        ('returned', 'tsr-parent-return-paired'), ('execution', 'dos-execution-paired-native'))},
}

LAYER_CONTROL = 'layers-and-controls'
LAYER_CONTROL_FILES = {'src/fdisbull/dos_guest/process_loader.asm'}
LAYER_CONTROL_METHODS = {
    'debug-branch': 'branch',
    'debug-capture-code': 'capture_code',
    'debug-cave': 'cave',
    'debug-code': 'code',
    'debug-controls': 'controls',
    'debug-delete-hook': 'delete_hook',
    'debug-hook': 'hook',
    'debug-hooks': 'hooks',
    'debug-layer-enable': 'layer_enable',
    'debug-layer-patch': 'layer_patch',
    'debug-layer-stack': 'layers',
    'layers.configure': 'layers.configure',
}
LAYER_CONTROL_RUNS = {
    'layers': 'layers-native',
    'layers-host': 'layers-host',
    'legacy': 'layers-legacy',
    'protected': 'protected-source-native',
    'client-host': 'layer-client-host',
    'le-host': 'le-authority-host',
    'commands': 'layer-commands-native',
    'identity': 'layers-identity-legacy',
    'real': 'real-mode-code-paired',
    'client': 'layer-client-paired',
    'paging': 'protected-paged-le-code-paired',
    'remap': 'protected-remap-tracking-paired',
    'game': 'protected-doom-code-native',
    'partial-host': 'layer-hook-partial-host',
}

OBSERVED_GROUPS = {LAYER_CONTROL, DOS_SOURCE, TRACE, TIMING, FRAMES, HOOKS, BLOCKS, CHECKPOINT, SCENE, DISPLAY, CONSUMERS}
OBSERVED_RPC = {
    'layers.configure',
    'session.start',
    'trace.read', 'trace.start', 'trace.stop',
    'execution.timing', 'input.keyboard.down', 'input.keyboard.press',
    'input.keyboard.state', 'input.keyboard.type', 'input.keyboard.up',
    'input.mouse.button', 'input.mouse.move', 'input.mouse.state',
    'frame.step', 'input.keyboard.frame_edges', 'video.probe',
    'video.screenshot', 'state.save', 'state.load',
}
OBSERVED_NATIVE = {*DOS_SOURCE_NATIVE, 'python-frame-rgba', 'udl-uil-block-services', DISPLAY, 'remote-tool-consumers'}
BLOCK_FIXTURES = {'src/fdisbull/dos_guest/score_service.asm', 'src/fdisbull/data/dos-score-service.json',
                  'tests/fixtures/dos_block_regions.asm'}

# The plan and the ledger both point to the same evidence. Rewriting both
# pointers cannot turn a changed outcome into the one independently reviewed.
_BOUND_ORIGINS = {
    LAYER_CONTROL: '98c59b0c625f677269fd3e5672173f46b803cf56204e07d85862111e85ff0983',
    DOS_SOURCE: 'd7c03039fb0a069fef0decf8cf2a56a306f7c64bfa85e634dfd7f57e72d96156',
}
_REVIEWED = {
    LAYER_CONTROL: 'd6465e3af6bc69d02c676b4347cb8bcf9297f4049a4284ae8c0c57d2d44c39f5',
    DOS_SOURCE: 'd870c4a706c89c559afd70639b590897af2f510cd38adce05d49b9e799661d55',
    RAM: '54d8fd7c0740578a098d40b938c774b6b4984389f25d9895705182d1baba082d',
    CONTROLS: '0215657a7a695e5ef4999a862434e6661320f1290e1f3098469fe7b60c03c3d0',
    WORKSPACE: 'b64d3d61572131cf0c1509cb88ab8a49c96a1efa038122e932a30f0a0f69e467',
    HISTORIES: '42ac95ad40f3aa4b38a51790fbbf989b84c148f1ae39460e4e3ffa2942ab0e0a',
    MOUSE: 'fb4f134809b7ccf2f730593214c18ae7037bb0afafea0e2cffc9bc3c49eb2d8e',
    TRACE: '703e5580f4b9023956b6a89e226dd0164f371fcbda3d47a537985885bf0e5b6f',
    TIMING: 'a9ceab21caba439d4b9fcfb7458ddf27b29d4ce36583a1c103a313d25687fcd5',
    FRAMES: '670308cb39b2f6386ffb80e794262030bd98d0b7c5b4a23bfab0f8139d7fdfa5',
    HOOKS: 'ad5b21358db8082f8c8ecb2133badb8b841dd9f50f757fe8f57fd458a2343233',
    BLOCKS: '29161e7a2bd3034e707fbba0d9584a56fb6e7fd370359b2feb7508c8c5de0708',
    CHECKPOINT: '4347c4dbc3050115e09514f6fa4f02a40676e66695fd9f29889238ce86e948a8',
    SCENE: 'c8e5488c7aa72811e919ce2c8ef4020922085ccfd40cba442ea0034429aa6f20',
    DISPLAY: '3c0f994f44e791a8853b53eac4f525efb406b5cd23ccfae347b11a178dc33426',
    CONSUMERS: '8c0ca27c6549ab2e578e2eed4c2a5ea6fc0c886b6bd7a103507e5d5682d92cee',
}

GROUPS = {RAM: RAM_METHODS, CONTROLS: CONTROL_METHODS, WORKSPACE: WORKSPACE_METHODS,
          HISTORIES: HISTORY_METHODS, MOUSE: MOUSE_METHODS,
          TRACE: TRACE_METHODS, TIMING: TIMING_METHODS, FRAMES: FRAMES_METHODS,
          HOOKS: HOOKS_METHODS, BLOCKS: BLOCKS_METHODS,
          CHECKPOINT: CHECKPOINT_METHODS, SCENE: SCENE_METHODS,
          DISPLAY: {DISPLAY: 'dot_mode'}, CONSUMERS: {'remote-tool-consumers': 'remote_tool_consumers'},
          DOS_SOURCE: DOS_SOURCE_ROUTES, LAYER_CONTROL: LAYER_CONTROL_METHODS}
# The packaged inventory and the source audit must validate the same selectors.
_PROFILES = {
    LAYER_CONTROL: ('fdisbull-layer-control-review-1', 'guarded-code-views-controls-and-stopped-hook-actions',
                    'layers-hooks', LAYER_CONTROL_RUNS),
    DOS_SOURCE: ('fdisbull-source-review-1', 'selected-dos-load-process-and-stopped-source',
                 'dos-process', DOS_SOURCE_RUNS),
    RAM: ('fdisbull-ram-review-1', 'ordinary-witnessed-ram', 'dos-process', RAM_RUNS),
    CONTROLS: ('fdisbull-action-review-1', 'keyboard-controls-and-host-models', 'workflows', CONTROL_RUNS),
    WORKSPACE: ('fdisbull-workspace-review-1', 'checkpointed-freedos-files', 'layers-hooks', WORKSPACE_RUNS),
    HISTORIES: ('fdisbull-histories-review-1', 'dos-checkpoint-histories-and-trials', 'histories', HISTORY_RUNS),
    MOUSE: ('fdisbull-coordinate-review-1', 'observed-int33-mode-13h', 'clock-media-input', MOUSE_RUNS),
    TRACE: ('fdisbull-trace-review-1', 'before-execution-trace-v2',
             'trace-events', TRACE_RUNS),
    TIMING: ('fdisbull-timings-review-1', 'stopped-virtual-time-and-physical-input',
             'clock-media-input', TIMING_RUNS),
    FRAMES: ('fdisbull-frames-review-1', 'retained-rasters-and-frame-input',
             'clock-media-input', FRAMES_RUNS),
    HOOKS: ('fdisbull-shots-review-1', 'completed-capture-preparation',
             'layers-hooks', HOOKS_RUNS),
    BLOCKS: ('fdisbull-blocks-review-1', 'cooperative-com-score-services',
             'layers-hooks', BLOCKS_RUNS),
    CHECKPOINT: ('fdisbull-checkpoint-review-1', 'source-bound-dos-checkpoints-and-aliases',
             'checkpoints', CHECKPOINT_RUNS),
    SCENE: ('fdisbull-scene-review-1', 'witnessed-scenes-and-bounded-player-routes',
             'workflows', SCENE_RUNS),
    DISPLAY: ('fdisbull-display-review-1', 'macos-stopped-view-only-display',
              'clock-media-input', DISPLAY_RUNS),
    CONSUMERS: ('fdisbull-consumers-review-1', 'installed-local-dos-consumers',
                'workflows', CONSUMER_RUNS),
}


CORE = 'core-control'
HARDWARE = 'hardware-driver-campaigns'
PROGRAMS = 'native-dos-program-and-tsr'
CORE_PUBLIC = {
    'debug-breakpoint': 'breakpoint', 'debug-contexts': 'contexts',
    'debug-delete-breakpoint': 'delete_breakpoint', 'debug-memory': 'memory',
    'debug-registers': 'registers', 'debug-run': 'run', 'debug-script': 'script',
    'debug-status': 'status', 'debug-step': 'step', 'debug-tracking': 'tracking_status',
    'debug-write-memory': 'write_memory', 'debug-write-registers': 'write_registers',
}
CORE_RPC = {
    'agent.capabilities', 'breakpoints.create', 'breakpoints.delete', 'breakpoints.list',
    'debug.output.read', 'debugger.execute_command', 'execution.continue', 'execution.pause',
    'execution.step', 'execution.wait', 'memory.read', 'memory.write', 'session.status',
    'session.stop', 'state.get_registers', 'state.set_register',
}
PROFILE_METHODS = {
    CORE: {**CORE_PUBLIC, **{k: k for k in sorted(CORE_RPC)}, 'static-analysis-and-artifacts': 'host'},
    HARDWARE: {'hardware-and-driver-compatibility': 'guest'},
}
PROFILE_SCOPES = {
    CORE: 'selected-stopped-machine-and-dos-controls',
    HARDWARE: 'selected-dos-drivers-devices-and-games',
}


def _decisions(root=None):
    # The host selection itself imports this validator. Keep the immutable
    # decision digests separate so signing the observations cannot change the
    # implementation that was tested. Standalone audits use the evaluator's
    # copy for authority and compare it with the audited tree separately.
    package = Path(__file__).parent if root is None else root / ROOTS['fdisbull'] / 'fdisbull'
    path = package / 'data' / 'dos-review-decisions.json'
    try:
        if path.resolve() != path or not path.is_file():
            return {}
        pins = json.loads(path.read_bytes())
        if (isinstance(pins, dict) and pins.keys() <= {CORE, HARDWARE, PROGRAMS}
                and all(isinstance(v, str) and re.fullmatch('[0-9a-f]{64}', v) for v in pins.values())):
            return pins
    except (OSError, ValueError, RuntimeError):
        pass
    return {}


DECISIONS = _decisions()
for _group, _methods in PROFILE_METHODS.items():
    if _group in DECISIONS:
        GROUPS[_group] = _methods
        _REVIEWED[_group] = DECISIONS[_group]


class StaleReview(ValueError):
    """The evidence describes another source tree, selection or installation."""


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def _hash(value, length=64):
    return type(value) is str and re.fullmatch(r'[0-9a-f]{%d}' % length, value) is not None


def _check(ok, reason):
    if not ok:
        raise ValueError(reason)


def _current(ok, reason):
    if not ok:
        raise StaleReview(reason)


def contract(row):
    return digest({k: v for k, v in row.items() if k not in ('qualification', 'review_sha256')})


def selection(plan, group, sets):
    """Include inherited input requirements, even for unmodified argv."""
    profiles = {}

    def add(key, parents):
        _check(key not in parents, 'cyclic environment profile')
        profile = plan['environment_profiles'][key]
        profiles[key] = profile
        for parent in profile.get('extends', []):
            add(parent, parents | {key})

    tests = {name: plan['test_sets'][name] for name in sorted(set(sets))}
    for item in tests.values():
        add(item['environment_profile'], set())
    return digest(dict(tests=tests, profiles=profiles, requirements=group['minimum_acceptance'],
                       source_paths=group['source_paths']))


def _file(root, relative):
    path = root / relative
    _current(path.is_file() and path.resolve() == path, f'missing or redirected {relative}')
    return hashlib.sha256(path.read_bytes()).hexdigest()


def module_digest(modules, root=None, *, read=None):
    """Check flat package sources and the selected import, without importing it."""
    _check(type(modules) is dict and modules.keys() == ROOTS.keys(), 'incomplete package set')
    if read is None:
        read = _file
    hashes = {}
    for name, names in modules.items():
        _check(type(names) is list and '__init__' in names and names == sorted(set(names))
               and all(type(n) is str and n.isidentifier() for n in names), 'invalid package members')
        if root is None:
            spec = find_spec(name)
            _current(spec and spec.origin and spec.submodule_search_locations, f'missing {name}')
            parent = Path(spec.origin).parent
            _current(parent.name == name and spec.origin == str(parent / '__init__.py')
                     and list(spec.submodule_search_locations) == [str(parent)], f'redirected {name}')
        else:
            parent = root / ROOTS[name] / name
        for part in names:
            module = name if part == '__init__' else name + '.' + part
            path = parent / (part + '.py')
            spec = PathFinder.find_spec(module, [str(parent.parent if part == '__init__' else parent)])
            _current(spec and spec.origin == str(path), f'shadowed {module}')
            if root is None and module in sys.modules:
                loaded = sys.modules[module]
                _current(getattr(loaded, '__file__', None) == str(path)
                         and getattr(getattr(loaded, '__spec__', None), 'origin', None) == str(path),
                         f'different loaded {module}')
            hashes[f'{name}/{path.name}'] = read(parent, path.name)
    return digest(hashes)


def _pair_result(key, run, inputs):
    profile, _, routes = key.partition('-')
    _check(run['qemu'] == inputs['qemu'] and run['dosbox'] == inputs[profile]
           and _hash(run['observations_sha256']), f'different runtime or missing observations for {key}')
    apps = ('status',) if routes else ('status', 'dice', 'snake')
    _check(run['applications'] == {app: inputs[app] for app in apps}, f'different inputs for {key}')
    if routes:
        checkpoints = run['checkpoints']
        _check(checkpoints.keys() == {'qemu-dos', 'dosbox'} and all(map(_hash, checkpoints.values()))
               and len(set(checkpoints.values())) == 2 and _hash(run['server_imports_sha256'])
               and run['stale_writes_refused'] == 6 and run['direct_exit'] == run['restored_exit'] == 42,
               f'incomplete restore evidence for {key}')
    else:
        _check(run['scratch_exits'] == [42, 37] and run['dice_total'] == 37
               and run['snake_growth_reset'] is True, f'incomplete RAM observations for {key}')


def _run_result(key, name, run, tests, *, expected_skips=0):
    counts = run['files']
    _check(run['selection'] == name and type(run['passed']) is int and run['passed'] > 0
           and all(type(run[k]) is int and run[k] == 0 for k in ('failures', 'errors'))
           and type(run['skipped']) is int and run['skipped'] == expected_skips
           and all(_hash(run[k]) for k in ('junit_sha256', 'nodes_sha256', 'events_sha256', 'imports_sha256'))
           and type(counts) is dict and all(k in tests and type(n) is int and n > 0 for k, n in counts.items())
           and sum(counts.values()) == run['passed'], f'incomplete run {key}')
    if key.endswith('host') or (isinstance(name, list) and key in ('legacylayers', 'clock', 'history')):
        return
    nodes = run['nodes']
    _check(type(nodes) is list and len(nodes) == len(set(nodes)) == run['passed']
           and digest(nodes) == run['nodes_sha256']
           and all(n.partition('::')[2] for n in nodes)
           and Counter(n.partition('::')[0] for n in nodes) == counts, f'incomplete native nodes {key}')
    if isinstance(name, str) and name in REQUIRED_NODES:
        _check(set(nodes) == REQUIRED_NODES[name], f'changed RAM nodes for {key}')


def _proof(group, proof, rows):
    methods = GROUPS[group]
    schema, scope, section, required_runs = _PROFILES[group]
    _check(proof['format'] == schema and _hash(proof['source_commit'], 40)
           and _hash(proof['source_tree'], 40), 'invalid review identity')
    _check(proof['contracts'].keys() == methods.keys(), 'incomplete surface contracts')
    for name, operation in methods.items():
        row, item = rows[name], proof['contracts'][name]
        if group == WORKSPACE:
            _check(row['id'] == name and row['native_route'].startswith('QemuDOSWorkspaceMixin.' + operation),
                   f'changed native file method {name}')
        elif group == DOS_SOURCE and name == 'session.start':
            _check(row['method'] == name and 'operation' not in row and row['native_route'].startswith(operation),
                   'changed DOS startup adapter')
        elif group == DOS_SOURCE and name in DOS_SOURCE_NATIVE:
            _check(row['id'] == name and row['status'] == 'partial' and row['native_route'].startswith(operation),
                   'changed DOS observation route')
        elif name in OBSERVED_RPC:
            _check(row['method'] == name and 'operation' not in row
                   and row['native_route'].startswith(f"QemuDOSProcessSession.call('{operation}')"),
                   f'changed RPC route for {name}')
        elif group == CONSUMERS:
            _check(row['id'] == name and row['status'] == 'partial' and row['native_route'].strip()
                   and {'z_controller', 'qemu_guest_doctor', 'ida_dosbox', 'qemu_text_host', 'dos_tools'} <=
                   set(proof['modules']['fdisbull']), 'changed client route')
        elif name == DISPLAY:
            _check(row['id'] == name and row['status'] == 'partial'
                   and row['native_route'].startswith('Explicit macOS COM/MZ window')
                   and 'qemu_spectator' in proof['modules']['fdisbull']
                   and 'qemu_native_window' in proof['modules']['fdisbull'], 'changed view-only display route')
        elif name in OBSERVED_NATIVE:
            owner = 'QemuDOSProcessSession' if group == BLOCKS else 'QemuFrameContractMixin'
            _check(row['id'] == name and row['native_route'].startswith(f'{owner}.{operation}'),
                   f'changed native method {name}')
        elif group == MOUSE and name == 'input.mouse.click':
            _check(row['method'] == name and 'operation' not in row
                   and row['native_route'].startswith("QemuDOSProcessSession.call('input.mouse.click') -> click()"),
                   'changed coordinate RPC route')
        else:
            _check(row['operation'] == operation, f'changed operation for {name}')
        _check(row['slice'] == section
               and item['disposition'].strip() not in ('', 'pending') and item['row_sha256'] == contract(row),
               f'changed contract for {name}')
    review = proof['review']
    _check(review['decision'] == 'qualified' and review['scope'] == scope
           and review['independent'] is True and review['note'].strip() and proof['differences'].strip(),
           'missing review decision')
    runs = proof['runs']
    _check(runs.keys() == required_runs.keys(), 'missing reviewed run')
    _check(all(_hash(proof[k]) for k in ('modules_sha256', 'selection_sha256', 'packages_sha256',
                                          'artifacts_sha256')), 'missing review digest')
    _check(proof['wheels'].keys() == ROOTS.keys() and all(map(_hash, proof['wheels'].values())),
           'missing wheel identity')
    _check({'runtime_observations', 'qemu_runtime_memory', 'qemu_dos_process', 'debugger',
            '__main__', 'cli', 'debug_script'} <=
           set(proof['modules']['fdisbull']), 'missing reviewed implementation')
    tests = proof['test_hashes']
    support = WORKSPACE_SUPPORT if group == WORKSPACE else TEST_SUPPORT
    if group in OBSERVED_GROUPS:
        support = {'tests/conftest.py', 'tests/native_fixture.py', 'tests/support/dos_process_fixture.py'}
    if group == HISTORIES:
        support = support | WORKSPACE_SUPPORT | {'tests/test_paired_tracking_lifetime.py',
                                                 'tests/support/qemu_io_fixture.py'}
    if group == MOUSE:
        support = support | {'tests/test_qemu_dos_mouse_native.py', 'tests/test_qemu_dos_mouse_coordinate_native.py',
                             'tests/support/dos_binutils.py'}
    _check(support <= tests.keys() and all(
        re.fullmatch(r'tests/(?:support/)?[A-Za-z0-9_]+\.py', path) and _hash(value)
        for path, value in tests.items()), 'invalid test sources')
    required = {'qemu', 'firmware', 'boot', 'mcopy', 'qemu_img', 'nasm', 'layers', 'machine_qemu'}
    if group == DISPLAY:
        required.update(('clang', 'xcode'))
    else:
        required.update(('stable', 'freedos', 'qemu_layers', 'layers_firmware'))
    if group in OBSERVED_GROUPS:
        if group == CONSUMERS:
            required.update(('clock', 'attt', 'dice', 'snake', 'driver', 'pio', 'component', 'wheelhouse',
                             'kernel', 'initramfs', 'bridge_dosbox', 'bridge_resources', 'artifacts', 'payloads'))
        elif group != DISPLAY:
            required.update(('clock', 'as', 'ld', 'objcopy'))
        if group == CHECKPOINT:
            required.update(('pio', 'snake', 'dice', 'attt', 'save_operations', 'save_stop', 'provenance'))
        if group == SCENE:
            required.update(('snake', 'dice', 'attt', 'driver', 'legacy_mouse_click', 'legacy_mapped_mouse',
                             'legacy_display_probe', 'legacy_vga_configuration'))
        if group == TRACE:
            required.add('trace')
        if group == DOS_SOURCE:
            required.update(('attt', 'dice', 'qemm', 'dv'))
        if group == LAYER_CONTROL:
            required.update(('remap_qemu', 'primary_pse', 'pse', 'original'))
        if group == TIMING:
            required.update(('driver', 'snake', 'legacy_keyboard_type', 'legacy_keyboard_press',
                             'legacy_mouse_click', 'legacy_retrace'))
        if group in (FRAMES, HOOKS):
            required.update(('snake', 'legacy_display_probe', 'legacy_vga_configuration'))
        _check(type(proof['native_inputs']) is dict and all(map(_hash, proof['native_inputs'].values())),
               'invalid native fixtures')
    elif group in (WORKSPACE, HISTORIES):
        required.update(('save_operations', 'provenance', 'save_stop'))
    elif group == MOUSE:
        required.update(('driver', 'snake', 'clock', 'legacy_mapped_mouse', 'legacy_mouse_click',
                         'frame_fixture', 'as', 'ld', 'objcopy'))
    else:
        required.update(('dice', 'snake', 'status' if group == RAM else 'attt'))
    inputs = proof['inputs']
    _check(required <= inputs.keys() and all(map(_hash, inputs.values())), 'missing runtime inputs')
    if group != DISPLAY:
        _check(inputs['stable'] != inputs['layers'], 'two distinct DOSBox-X profiles required')
    _check(len({r['junit_sha256'] for r in runs.values()}) == len(runs), 'reused run receipt')
    for key, name in required_runs.items():
        # Only this platform-specific guard has a separate installed Linux result.
        platform_skip = group == DISPLAY and key == 'legacy'
        _run_result(key, name, runs[key], tests, expected_skips=int(platform_skip))
    if group == RAM:
        _ram_outcomes(runs, inputs)
    elif group == WORKSPACE:
        _workspace_outcomes(proof, runs, inputs)
    elif group == HISTORIES:
        _history_outcomes(proof, runs, inputs)
    elif group == MOUSE:
        _mouse_outcomes(proof, runs, inputs)
    elif group in OBSERVED_GROUPS:
        _observed_outcomes(group, proof, runs, inputs)
    else:
        _control_outcomes(proof, runs, inputs)


def _ram_outcomes(runs, inputs):
    for profile in ('stable', 'layers'):
        for end in ('', '-routes'):
            key = profile + end
            _pair_result(key, runs[key], inputs)
    _check(runs['stable']['observations_sha256'] == runs['layers']['observations_sha256'],
           'different paired RAM observations')
    for end in ('', '-routes'):
        _check(runs['stable' + end]['nodes'] == runs['layers' + end]['nodes'],
               'different paired selections')


def _control_outcomes(proof, runs, inputs):
    _check({'legacy_keyboard_type', 'legacy_keyboard_press', 'legacy_mouse_click',
            'legacy_retrace', 'as', 'ld'} <= inputs.keys(), 'missing clock or build inputs')
    _check({'qemu_movement', 'movement', 'input_macros', 'qemu_macros', 'proofs', 'qemu_proofs'}
           <= set(proof['modules']['fdisbull']), 'missing control implementation')
    _check({'tests/support/observed_movement_fixture.py', 'tests/test_qemu_scene_act_native.py',
            'tests/test_qemu_movement_native.py', 'tests/test_qemu_dos_game_parity_native.py'}
           <= proof['test_hashes'].keys(), 'missing control test fixture')
    _check(set(runs['direct']['nodes']) == CONTROL_DIRECT
           and set(runs['native-layers']['nodes']) == {n for n in CONTROL_DIRECT if n.endswith('[dosbox]')},
           'missing movement or macro boundary')
    for key in ('legacylayers', 'native-layers', 'direct', 'host'):
        reference = 'layers' if key.endswith('layers') else 'stable'
        _check(runs[key]['dosbox'] == inputs[reference], f'different reference for {key}')
    for key, profile in (('actions', 'stable'), ('layers', 'layers')):
        run = runs[key]
        _check(set(run['nodes']) == CONTROL_ACTIONS and run['dosbox'] == inputs[profile]
               and run['qemu'] == inputs['qemu'] and _hash(run['observations_sha256'])
               and run['applications'] == {n: inputs[n] for n in ('dice', 'snake', 'attt')},
               f'different paired control profile for {key}')
        _check(run['short_run_refused'] is True and run['score'] == 37
               and run['ticks'] == [0, 1, 2] and run['keys'] == [0, 1, 2]
               and run['draws'] == [1, 2, 3] and run['irq_runs'] == 1
               and run['cleanup_guest_ms'] == 0 and run['macro_input_count'] == 1
               and run['macro_suffix_skipped'] is True, f'missing guest evidence for {key}')
        _check(run['model_results'] == ['equivalent_under_assumptions', 'counterexample']
               and run['solver'].startswith('Z3 ') and run['solver'] == runs['actions']['solver'],
               f'missing host model evidence for {key}')
    _check(runs['actions']['observations_sha256'] == runs['layers']['observations_sha256'],
           'different paired control outcomes')
    attempt = proof.get('separate_legacy_attempt')
    if attempt is not None:
        _check(attempt['reference'] == 'stable' and attempt['failed'] == 1
               and _hash(attempt['junit_sha256']) and attempt['reason'].strip()
               and attempt['junit_sha256'] not in {r['junit_sha256'] for r in runs.values()},
               'invalid supplemental reference attempt')


def _workspace_outcomes(proof, runs, inputs):
    """Bind the private FAT profile to guest-visible behavior and its host journal."""
    _check({'qemu_workspace', 'qemu_workspace_output', 'qemu_dos_history', 'qemu_dos_provenance',
            'qemu_save_stop', 'dos_save_operations', 'dos_keep_policy', 'dos_file_layers',
            'dos_workspace_guest', 'dos_workspace_fat', 'qemu_experiments'} <= set(proof['modules']['fdisbull']),
           'incomplete workspace implementation')
    _check(all(inputs[k] == inputs['qemu'] for k in ('qemu_layers', 'save_stop', 'save_operations', 'provenance'))
           and inputs['layers_firmware'] == inputs['firmware'], 'different workspace producer')
    for key in ('native', 'history', 'timeline', 'json'):
        _check(runs[key]['qemu'] == inputs['qemu'], f'different QEMU for {key}')
    for key in ('handles', 'stable', 'layers'):
        _check(runs[key]['dosbox'] == inputs['stable' if key == 'stable' else 'layers'],
               f'different DOSBox-X for {key}')
    for key, servers in (('json', 3), ('history', 2)):
        _check(runs[key]['servers'] == servers and _hash(runs[key]['server_imports_sha256']),
               f'incomplete command servers for {key}')
    _check(runs['stable']['nodes'] == runs['layers']['nodes'] and len(runs['stable']['nodes']) == 6,
           'different reference cases')
    _check({n.partition('::')[2] for n in runs['json']['nodes']} == {
        'test_public_workspace_json_seal_edit_keep_and_export',
        'test_json_witnessed_save_publishes_only_authorized_revision[proof]',
        'test_json_witnessed_save_publishes_only_authorized_revision[policy]'}, 'missing public file route')
    native = {n.partition('::')[2] for n in runs['native']['nodes']}
    _check({'test_workspace_dirty_handle_and_findnext_cursor_restore',
            'test_attested_output_refuses_dirty_open_handle_without_closing_owner',
            'test_unarmed_script_loading_armed_checkpoint_suppresses_keep_until_public_run',
            'test_comparative_trial_does_not_publish_automatic_keeps',
            'test_keep_journal_failure_after_export_closes_without_replay',
            'test_temp_replaces_eligible_prior_file_by_delete_and_rename',
            'test_freecom_config_copy_and_reopen[qemu-dos]',
            'test_real_disk_full_write_taints_and_never_automatically_keeps[short-write]',
            'test_real_disk_full_write_taints_and_never_automatically_keeps[full-disk]'} <= native,
           'missing workspace failure or recovery case')
    history = {n.partition('::')[2] for n in runs['history']['nodes']}
    _check('test_rewind_scripted_save_keeps_only_on_explicit_root_run' in history
           and all(f'{name}[{image}]' in history for image in ('com', 'mz') for name in (
               'test_cold_workspace_history_keeps_open_file_and_search_per_branch',
               'test_cold_aliased_handles_and_failed_candidate', 'test_reopen_file_experiment_on_staged_generation',
               'test_cold_two_directory_searches_and_relative_reopen')), 'missing file-aware history')
    _check(len(runs['timeline']['nodes']) == 4 and len(runs['handles']['nodes']) == 4,
           'incomplete file controls')

    paired = proof['paired']
    _check(paired.keys() == {'search-com', 'search-mz', 'cycles-com', 'cycles-mz', 'replace-com', 'freecom'}
           and all(_hash(case['program_sha256']) for case in paired.values())
           and len({case['program_sha256'] for case in paired.values()}) == 6
           and all(runs[key]['comparisons_sha256'] == digest(paired)
                   for key in ('native', 'history', 'stable', 'layers')), 'inconsistent paired file observations')
    for image in ('com', 'mz'):
        result = paired['search-' + image]
        _check(result['exhausted_searches'] == '2' and result['active_right_dta'] == result['right_cwd'] == '1'
               and result['guest_exit'] == '42' and _hash(result['inputs_sha256'])
               and result['guest_readback_sha256'] == hashlib.sha256(b'LARB').hexdigest(),
               f'different search continuation for {image}')
    for variant in ('cycles-com', 'cycles-mz', 'replace-com'):
        result = paired[variant]
        value = b'NEW' if variant == 'replace-com' else b'AX!'
        _check(f'test_current_drive_save_reopens_and_replays[{variant}]' in native
               and result['guest_status'] == '48879' and result['guest_exit'] == '42'
               and result['final_save_sha256'] == hashlib.sha256(value).hexdigest()
               and (variant == 'replace-com' or result['first_save_sha256'] == hashlib.sha256(b'AXZ').hexdigest()),
               f'incomplete save observation for {variant}')
    shell = paired['freecom']
    _check(_hash(shell['shell_sha256']) and _hash(shell['fixture_sha256']) and shell['exit_code'] == '42'
           and shell['fixture_sha256'] == shell['saved_sha256'] == shell['reloaded_sha256'],
           'different FreeCOM configuration after restore')
    controls = proof['handle_controls']
    _check(controls.keys() == {'baseline-com', 'baseline-mz', 'layer-com', 'layer-mz'}
           and runs['history']['readbacks_sha256'] == runs['handles']['readbacks_sha256'] == digest(controls),
           'different independent handle controls')
    for image in ('com', 'mz'):
        plain, layer = controls['baseline-' + image], controls['layer-' + image]
        _check(_hash(plain['program_sha256']) and plain['program_sha256'] == layer['program_sha256']
               and plain['guest_readback'] == b'd3L>adefRA!3'.hex()
               and layer['guest_readback'] == b'd3L>bdefRB!3'.hex()
               and all(_hash(plain[k]) and _hash(layer[k]) and plain[k] != layer[k]
                       for k in ('left_sha256', 'right_sha256')), 'missing handle-dependent readback')

    effects = proof['publication']
    one, two, undo = effects['first'], effects['second'], effects['rewind']
    _check(all(runs[key]['publication_sha256'] == digest(effects) for key in ('json', 'native', 'history'))
           and _hash(one['source_sha256']) and one['source_sha256'] == two['source_sha256'] == undo['source_sha256'],
           'different witnessed application or policy evidence')
    for result, route, count, value in ((one, 'proof', '11', b'AXZ'), (two, 'policy', '17', b'AX!')):
        _check(result['qemu_sha256'] == inputs['qemu'] and result['late_arm_refused'] == '1'
               and result['save_route'] == route and result['save_events'] == count
               and result['kept_sha256'] == hashlib.sha256(value).hexdigest() and result['guest_exit_code'] == '42',
               f'incomplete publication evidence for {route}')
    trial = effects['trial']
    _check(undo['history_nodes'] == '2' and undo['reservations_before_public_run'] == '0'
           and undo['completed_keeps'] == '1' and undo['host_file_unchanged_after_rewinds'] == 'True'
           and undo['kept_sha256'] == one['kept_sha256'] == trial['explicit_kept_sha256']
           and trial['baseline_status'] == trial['layer_status'] == 'efbe'
           and effects['server']['paged_file_reads'] == '1' and effects['server']['durable_exports'] == '3'
           and all(_hash(effects['server'][k]) for k in ('source_sha256', 'guest_output_sha256', 'staged_output_sha256')),
           'unconfirmed script, trial, history or explicit file outcome')


def _history_outcomes(proof, runs, inputs):
    for key in ('paired', 'handles', 'legacy'):
        _check(runs[key]['dosbox'] == inputs['layers'], f'wrong history reference for {key}')
    for key in ('paired', 'stop', 'native', 'timeline', 'workspace'):
        _check(runs[key]['qemu'] == inputs['qemu'] == inputs['qemu_layers'], f'wrong history image for {key}')
    for key, count in (('paired', 8), ('stop', 1), ('workspace', 2)):
        _check(runs[key]['servers'] == count and _hash(runs[key]['server_imports_sha256']),
               f'missing history server evidence for {key}')
    _check(set(runs['paired']['nodes']) == HISTORY_NODES and runs['stop']['nodes'] == [
        'tests/test_qemu_history_script_stop_native.py::test_saved_history_interval_retains_operator_stop'
    ], 'changed history route selection')
    native = {n.partition('::')[2] for n in runs['native']['nodes']}
    _check({'test_native_irq_checkpoint_history_rewinds_branches_and_cold_restores',
            'test_native_corrupt_delta_base_refuses_before_replacing_live_owner',
            'test_native_delta_held_keys_restore_without_reinject',
            'test_native_cpu_projection_partial_undo_freezes_then_full_anchor_recovers[com]',
            'test_native_cpu_projection_partial_undo_freezes_then_full_anchor_recovers[mz]',
            'test_native_experiment_full_restore_recovers_frozen_projection_and_keeps_frame_dag'} <= native,
           'missing native history recovery')
    cases = proof['workflows']
    _check(set(cases) == {'record', 'undo', 'timeline', 'experiment', 'interrupted'}
           and digest({k: v for k, v in cases.items() if k != 'interrupted'}) == runs['paired']['observations_sha256']
           and digest(cases['interrupted']) == runs['stop']['observations_sha256'], 'history observation mismatch')
    record, undo, frame, trial, stop = (cases[k] for k in
                                       ('record', 'undo', 'timeline', 'experiment', 'interrupted'))
    for row in cases.values():
        _check(all(_hash(v) for k, v in row.items() if k.endswith('_sha256')), 'invalid history observation hash')
    for row in (record, undo, stop):
        _check(row['qemu_sha256'] == inputs['qemu'] and row['qemu_img_sha256'] == inputs['qemu_img']
               and row['guest_exit'] == '37', 'history guest did not resume')
    for row in (record, undo):
        _check(row['boot_image_sha256'] == inputs['boot'] and row['dosbox_sha256'] == inputs['layers']
               and _hash(row['prepared_boot_sha256']), 'different history inputs')
    for row in (frame, trial):
        _check(row['boot_sha256'] == inputs['boot'] and _hash(row['prepared_sha256'])
               and row['dosbox_executable_sha256'] == inputs['layers']
               and row['qemu-dos_executable_sha256'] == inputs['qemu'], 'different trial inputs')
    _check(record['program_sha256'] == trial['program_sha256'] == stop['program_sha256']
           and len({record['program_sha256'], frame['source_sha256'], undo['program_sha256']}) == 3
           and record['qemu_captures_after_restore'] == '2' and record['dosbox_captures_after_restore'] == '1'
           and stop['history_stop'] == 'breakpoint' and stop['history_nodes'] == '2'
           and stop['completed_steps'] == '0', 'lost history stop or changed boundary')
    for prefix in ('dosbox', 'qemu'):
        _check(record[prefix + '_accepted_script_sha256'] != record[prefix + '_rejected_script_sha256']
               and undo[prefix + '_captured_intervals'] == '1' and undo[prefix + '_restored_replay_word'] == '4661'
               and _hash(undo[prefix + '_anchor_sha256']) and _hash(undo[prefix + '_delta_sha256']),
               'missing selected undo or full recovery')
    _check([[undo[t + '_' + k] for k in ('ip', 'ax', 'word')] for t in ('before', 'recorded', 'undone')]
           == [['262', '4660', '4660'], ['266', '4660', '4661'], ['262', '4660', '4660']],
           'inconsistent selected projection')
    for prefix in ('dosbox', 'qemu-dos'):
        _check(_hash(frame[prefix + '_pin_sha256']) and _hash(frame[prefix + '_image_sha256'])
               and all(_hash(trial[f'{prefix}_{trial_kind}_{artifact}_sha256'])
                       for trial_kind in ('changed', 'mismatch') for artifact in ('checkpoint', 'comparison')),
               'missing retained timeline or trial artifacts')
    observations = json.dumps([[0x5679, 0x9abd], 37]).encode()
    _check(frame['dosbox_frame_unit'] == 'completed renderer frame followed by the next safe CPU boundary'
           and frame['qemu-dos_frame_unit'] == 'completed synchronous renderer update'
           and frame['bios_report_prefix_sha256'] == '9edd3527f993b256cff611c28579ddbc146ce232c7cf6352580469b98993032f'
           and trial['qemu-dos_layer_sha256'] == trial['dosbox_layer_sha256']
           and trial['observations_sha256'] == hashlib.sha256(observations).hexdigest(),
           'timeline input or comparison differs from the paired guest')


def _click_case(row, route, phase, source, profile, inputs):
    _check(row['route'] == route and row['requested_pixel'] == '160,90'
           and row['guest_position'] == '320,90' and row['guest_button_masks'] == '1,0,2,0'
           and row['guest_press_release_counts'] == '1,1,1,1' and row['owners_reaped'] == '2',
           'wrong driver target, edges or owner count')
    _check(row['qemu_sha256'] == inputs['qemu'] and row['dosbox_sha256'] == inputs[profile]
           and row['source_sha256'] == source and row['driver_sha256'] == inputs['driver']
           and row['freedos_sha256'] == inputs['boot'] and _hash(row['baseline_sha256'])
           and _hash(row['prepared_sha256']), 'wrong paired click inputs')
    left = {'complete': 'observed_hold_and_release', 'press-stop': 'press_stop_caller_release',
            'hold-stop': 'hold_stop_caller_release'}[phase]
    right = 'observed_hold_and_release' if phase == 'hold-stop' else 'observed_hold_then_release_stop'
    _check(row['dosbox_release'] == 'queued_guest_timer' and row['qemu_left'] == left
           and row['qemu_right'] == right and row['qemu_caller_releases'] == ('0' if phase == 'complete' else '1')
           and row['qemu_right_verified_hold_ns'] == '80000000'
           and row['qemu_left_verified_hold_ns'] == ('80000000' if phase == 'complete' else 'unconfirmed'),
           'unconfirmed click, missing release or duplicate dispatch')
    if phase == 'hold-stop':
        elapsed = row['qemu_interrupted_hold_elapsed_ns']
        _check(row['requested_left_hold_ms'] == '300' and row['requested_right_hold_ms'] == '80'
               and type(elapsed) is str and elapsed.isdecimal() and 0 < int(elapsed) < 300000000,
               'missing interrupted hold')
    else:
        _check(row['requested_hold_ms'] == '80', 'wrong hold request')


def _mouse_outcomes(proof, runs, inputs):
    facts = proof['clicks']
    _check(set(facts) == runs.keys() - {'clock', 'mapped', 'host', 'renderer'}
           and all(digest(item) == runs[k]['observations_sha256'] for k, item in facts.items()),
           'missing paired click observations')
    _check(inputs['clock'] == inputs['qemu'] == inputs['qemu_layers']
           and inputs['driver'] == '822cf550c9e19a22785722d2306aa08ede10ff20bfe931d5a81a15f77c5f363e'
           and runs['clock']['dosbox'] == inputs['layers'] and runs['renderer']['dosbox'] == inputs['stable'],
           'wrong mouse profile')
    failed = proof['separate_legacy_attempt']
    _check(failed['reference'] == 'stable' and _hash(failed['source_commit'], 40)
           and _hash(failed['junit_sha256']) and failed['node'] in runs['clock']['nodes']
           and failed['passed'] == 42 and failed['failed'] == 1 and failed['reason'].strip()
           and all(run['junit_sha256'] != failed['junit_sha256'] for run in runs.values()),
           'lost or reused paged restore failure')
    before, after = failed['protected_runtime'], runs['clock']['protected_runtime']
    _check(before['backend_sha256'] == inputs['stable'] and after['backend_sha256'] == inputs['layers']
           and before['fixture_sha256'] == after['fixture_sha256'] and _hash(before['fixture_sha256'])
           and _hash(before['qualification_sha256']) and _hash(after['qualification_sha256'])
           and before['qualification_sha256'] != after['qualification_sha256']
           and before['stages'] == 2 and after['stages'] == 5, 'wrong protected restore profiles')
    _check(all(runs[k]['qemu'] == inputs['qemu'] for k in ('mapped', *facts)), 'wrong mouse executable')
    phases = {'complete', 'press-stop', 'hold-stop'}
    routes = {f'tests/test_paired_public_coordinate_native.py::test_paired_public_coordinate_click[{phase}-{route}]'
              for phase in phases for route in MOUSE_METHODS}
    original = facts['paired-stable']['driver']['source_sha256']
    timed = facts['routes-stable']['debug-click']['hold-stop']['source_sha256']
    _check(_hash(original) and _hash(timed) and original != timed, 'missing timed coordinate fixture')
    for profile in ('stable', 'layers'):
        for prefix in ('paired', 'game', 'routes'):
            _check(runs[f'{prefix}-{profile}']['dosbox'] == inputs[profile], 'changed DOSBox-X reference')
        paired = facts['paired-' + profile]
        driver = paired['driver']
        _check(driver['matched_mouse_stops'] == '8' and driver['source_sha256'] == original
               and driver['driver_sha256'] == inputs['driver'] and driver['dosbox_sha256'] == inputs[profile]
               and driver['qemu_sha256'] == inputs['qemu'] and paired['query'] == facts['paired-stable']['query']
               and paired['query']['mouse_driver_sha256'] == inputs['driver'], 'wrong driver observations')
        key = 'routes-' + profile
        _check(set(runs[key]['nodes']) == routes and facts[key].keys() == MOUSE_METHODS.keys(),
               'missing public coordinate case')
        for route, cases in facts[key].items():
            _check(cases.keys() == phases, 'incomplete button phases')
            for phase, row in cases.items():
                source = timed if phase == 'hold-stop' else original
                _click_case(row, route, phase, source, profile, inputs)
        game = facts['game-' + profile]
        movement = game['movement']
        _check(movement['matched_mouse_samples'] == '8' and movement['game_exit_code'] == '0'
               and movement['released_after_redraw'] == '7'
               and _hash(movement['matched_states_sha256'])
               and movement['matched_states_sha256'] == facts['game-stable']['movement']['matched_states_sha256'],
               'missing Snake redraws')
        for mode in ('movement', 'positioned', 'motion'):
            case = game[mode]
            _check(case['source_sha256'] == inputs['snake'] and case['driver_sha256'] == inputs['driver']
                   and case['qemu_sha256'] == inputs['qemu'] and case['dosbox_sha256'] == inputs[profile],
                   'wrong Snake input')
            if mode != 'movement':
                _check(_hash(case['matched_step_sha256'])
                       and case['matched_step_sha256'] == facts['game-stable']['positioned']['matched_step_sha256']
                       and case['text_action'].startswith('incomplete; explicit release;'),
                       'redraw requires independent recovery')
    cold, controller = facts['snake'], facts['controller']
    _check(runs['snake']['servers'] == 2 and _hash(runs['snake']['server_imports_sha256'])
           and cold['controller_count'] == cold['stale_mouse_refusals'] == cold['source_steps'] ==
           cold['released_after_redraw'] == '2' and cold['game_exit_code'] == '0'
           and cold['source_sha256'] == controller['redraw']['source_sha256'] == inputs['snake']
           and cold['qemu_sha256'] == inputs['qemu'] and cold['driver_sha256'] == inputs['driver'],
           'lost replacement or stale frame checks')
    _check(controller['direct']['outcome'] == 'completed' and controller['interrupted']['outcome'] == 'competing_stop'
           and controller['redraw']['outcome'] == 'observation_refused'
           and controller['redraw']['guest_mouse_events'] == controller['redraw']['guest_ticks'] == '1'
           and all(v['driver_edges'] == '1,1' and v['qemu_game_machines_reaped'] == '1' for v in controller.values()),
           'wrong controller recovery')
    popup, door = facts['interaction']['popup'], facts['interaction']['door']
    _check(popup['direct'] == popup['script'] and popup['direct']['status'] == popup['recover']['status'] == 'matched'
           and popup['interrupt']['status'] == 'stopped'
           and json.loads(popup['interrupt']['guest_edges']) == [2, 326, 90, 326, 90, 0, 0, 0, 0]
           and popup['direct']['guest_edges'] == popup['recover']['guest_edges']
           and json.loads(popup['direct']['guest_edges']) == [4, 326, 90, 326, 90, 340, 96, 340, 96]
           and door['closed_frame_sha256'] != door['opened_frame_sha256'],
           'wrong popup recovery or Player observation')


def _supervised_result(run, facts, count, deadlines):
    """Keep the first stop and the owner cleanup within the approved attempt."""
    times, limits = run['case_ms'], run['deadline_s']
    _check((limits['case_s'], limits['cases_s'], limits['whole_s']) == deadlines
           and times.keys() == facts['cases'].keys() and len(times) == run['passed']
           and all(type(t) is int and 0 < t < 1000 * deadlines[0] for t in times.values())
           and sum(times.values()) <= run['worker_ms'] < 1000 * deadlines[1]
           and run['worker_ms'] < run['total_ms'] < 1000 * deadlines[2]
           and run['postflight'] is run['leader_reaped'] is run['group_gone'] is True
           and run['worker_exit'] == 0 and run['owners'] == count and run['logs'] == 2 * count
           and all(_hash(run[k]) for k in ('supervision_sha256', 'inputs_sha256', 'origins_sha256'))
           and facts['passed'] is True and all(v['passed'] is True for v in facts['cases'].values()),
           'incomplete supervised run or changed deadline')


def _combined_runs(group, proof, runs, inputs):
    """Bind reused runs to the product revision they actually exercised."""
    builds = proof['source_builds']
    primary = proof['source_commit'][:8]
    _check(all(builds[primary][k] == proof[k]
               for k in ('source_commit', 'source_tree', 'artifacts_sha256', 'wheels'))
           and builds.keys() == {run['build'] for run in runs.values()}
           and len(builds) == 3, 'incomplete source revisions')
    for tag, build in builds.items():
        _check(build['source_commit'].startswith(tag) and len(tag) == 8
               and all(_hash(build[k], 40) for k in ('source_commit', 'source_tree'))
               and all(_hash(build[k]) for k in ('artifacts_sha256', 'imports_sha256', 'test_sources_sha256'))
               and build['wheels'].keys() == ROOTS.keys() and all(map(_hash, build['wheels'].values()))
               and build['test_sources'] > 0 and build['imports'] > 0, 'unbound staged revision')
    for key, run in runs.items():
        if key.endswith('host'):
            if key == 'actions-host':
                _check(run['machine_qemu'] == inputs['machine_qemu'] and run['dosbox'] == inputs['layers']
                       and run['build'] != primary, 'missing emulator-enabled host selection')
            else:
                _check('qemu' not in run and 'dosbox' not in run, 'unexpected host runtime')
        elif key in ('legacy', 'direct', 'paged'):
            _check(run['dosbox'] == inputs['layers'] and 'qemu' not in run, 'wrong legacy reference')
        elif key in ('image-first', 'image-reverse'):
            before, after = ('qemu', 'pio') if key == 'image-first' else ('pio', 'qemu')
            _check(run['qemu'] == inputs[before] and run['replacement'] == inputs[after],
                   'missing producer direction')
        else:
            _check(run['qemu'] == inputs['pio' if key.startswith('pio') else 'qemu'],
                   f'wrong native executable for {key}')
        if key.endswith(('-layers', '-stable')):
            label, ref = key.rsplit('-', 1)
            other = runs[label + ('-layers' if ref == 'stable' else '-stable')]
            _check(run['dosbox'] == inputs[ref] and run['nodes'] == other['nodes']
                   and run['build'] == other['build'], f'changed paired profile for {key}')
    facts = proof['observations']
    if group == CHECKPOINT:
        _checkpoint_outcomes(proof, runs, facts, inputs, primary)
    else:
        _scene_outcomes(proof, runs, facts, inputs)


def _checkpoint_pair(ref, facts, runs, inputs, primary):
    observed = facts['input-' + ref]
    _check(observed['strict_dosbox_cold_exit'] is True and _hash(observed['receipt_sha256'])
           and observed['runtime_sha256'] == dict(boot_image=inputs['boot'], qemu=inputs['qemu'],
                                                  qemu_img=inputs['qemu_img'], dosbox=inputs[ref],
                                                  mcopy=inputs['mcopy']), 'unbound strict COM restore')
    for backend in ('qemu', 'dosbox'):
        hot, cold = observed['hot'][backend], observed['cold'][backend]
        _check(hot['guest_exit_observed'] is cold['guest_exit_observed'] is True
               and hot['guest_exit_code'] == cold['guest_exit_code'] == 37
               and hot['owner_returncode'] == cold['owner_returncode'] == 0
               and cold['key_byte'] == 107 and cold['marker'] == 165
               and cold['exit_boundary_reached'] is True, 'missing witnessed COM exit')
    for stop in ('guest-interval', 'host-interrupt'):
        child = facts['child-' + ref][stop]
        _check(child['result'] == dict(child_exit=37, child_key=107, parent_exit=17,
                                        parent_marker=48879, parent_psp_preserved=True)
               and child['initial_ds_matches_child'] ==
               {'dosbox': 'True', 'qemu-dos': str(stop == 'host-interrupt')},
               'changed parent or child identity')
    for site in ('parent-before-int60', 'resident-before-iret'):
        for code in ('0003', '2503'):
            tsr = facts['tsr-' + ref][site + '/' + code]
            _check(tsr['result'] == dict(parent_exit=17, handler_ax=27227, marker='efbe')
                   and tsr['engines'].keys() == {'dosbox', 'qemu'} and all(
                       e['child_status'] == code and e['owner_returncode'] == 0
                       and _hash(e['original_sha256']) and e['original_sha256'] == e['restored_sha256']
                       for e in tsr['engines'].values()), 'changed resident continuation')
    client, alias = facts['client-' + ref], facts['alias-' + ref]
    _check(client['counter']['checkpoint_continuation_word'] == '4661' and len(client['open_files']) == 2
           and all(f['restored_file_position'] == '2' and f['restored_file_read_hex'] == '4344'
                   for f in client['open_files'])
           and alias['dosbox_executable_sha256'] == inputs[ref] and alias['qemu_executable_sha256'] == inputs['qemu']
           and alias['cross_backend_refusals'] == '2' and alias['exit_code'] == '37',
           'incomplete file, client or alias continuation')
    run, snake = runs['rpc-' + ref], facts['rpc-' + ref]
    _check(run['test_build'] == primary != run['build'] and run['owners'].keys() == {'dosbox', 'qemu'}
           and all(o['passed'] is o['leader_reaped'] is o['group_gone'] is True and not o['cleanup_error']
                   and o['timeout_seconds'] == 150 for o in run['owners'].values())
           and snake['source_sha256'] == inputs['snake'] and snake['dosbox_sha256'] == inputs[ref]
           and snake['qemu_sha256'] == inputs['qemu'] and snake['cold_restore_children'] == '2'
           and snake['before_playfield_sha256'] != snake['future_playfield_sha256']
           and snake['saved_key_events'] == '5' and snake['before_tick_count'] == '4'
           and snake['future_tick_count'] == '5' and snake['before_score'] == snake['future_score'] == '1'
           and snake['before_turn_queued'] == snake['before_direction'] == '1'
           and snake['future_turn_queued'] == snake['future_direction'] == '0'
           and snake['foreign_refusals'] == '2' and snake['stale_session_refused'] == 'True'
           and snake['guest_exit_code'] == '0', 'changed queued turn or receiver ownership')


def _checkpoint_outcomes(proof, runs, facts, inputs, primary):
    _check(inputs['pio'] != inputs['qemu'] and proof['prior_register_refusal']['failed'] == 1
           and proof['prior_register_refusal']['result']['reason'] == 'session_revision_changed',
           'missing prior register refusal or distinct producer')
    for key, count in (('native', 2), ('input-stable', 2), ('input-layers', 2), ('tsr-stable', 8), ('tsr-layers', 8)):
        _check(runs[key]['cold_children'] == count and _hash(runs[key]['cold_imports_sha256']),
               f'missing restored interpreter for {key}')
    for key, count in (('cold', 6), ('alias-stable', 4), ('alias-layers', 4)):
        _check(runs[key]['servers'] == count and _hash(runs[key]['server_imports_sha256']),
               f'missing fresh server for {key}')
    for ref in ('stable', 'layers'):
        _checkpoint_pair(ref, facts, runs, inputs, primary)
    script = facts['script']
    _supervised_result(runs['script'], script, 4, (90, 145, 420))
    _check(script['completed_steps'] == 38 and script['owners_reaped'] == 4
           and script['cases'].keys() == {'anchor_state', 'state_anchor'}
           and script['cases']['anchor_state']['export_verified'] is True
           and all(c['rewind_and_canary'] is c['persisted'] is True and c['steps'] == 19
                   and c['owners_reaped'] == 2 for c in script['cases'].values()),
           'incomplete script restore')
    pio, cold = facts['pio'], facts['pio-cold']
    _check(pio['producer_sha256'] == cold['mode']['producer_sha256'] == inputs['pio']
           and len(pio['default_retries']) == 9 and all(n > 0 for n in pio['default_retries'])
           and pio['sync_retries'] == [0] * 9 and cold['mode']['cross_mode_refusals'] == '6'
           and cold['mode']['matching_process_restores'] == '2' and cold['mz']['qemu_owners_reaped'] == '4'
           and cold['mz']['selected_qemu_sha256'] == inputs['pio'], 'changed IDE read or restore profile')
    for key in ('image-first', 'image-reverse'):
        row = facts[key]
        _check(row['old_native_sha256'] == runs[key]['qemu'] and row['new_native_sha256'] == runs[key]['replacement']
               and row['constructor_calls_after_refusal'] == '0' and row['qemu_owners_reaped'] == '3'
               and row['shared_version'] == '10.0.13'
               and row['shared_launcher_sha256'] == facts['image-first']['shared_launcher_sha256'],
               'replacement image crossed a checkpoint boundary')


def _scene_outcomes(proof, runs, facts, inputs):
    prior = proof['prior_host']
    _check(prior['actions-host']['passed'] == 1121 and prior['actions-host']['skipped'] ==
           prior['switches']['passed'] == 10 and prior['switches']['skipped'] == 0
           and runs['actions-host']['passed'] == 1130 and _hash(prior['previous_source_sha256'])
           and prior['moved'] == 'tests/test_output_limits.py::test_exact_surface_and_slice_discovery_fit_the_default_wire_budget'
           and proof['separate_legacy_attempt']['failed'] == 1
           and proof['separate_legacy_attempt']['reference'] == 'stable'
           and runs['renderer']['cold_children'] == 5 and _hash(runs['renderer']['cold_imports_sha256']),
           'missing host relocation, previous reference attempt or renderer children')
    for key, owners, limits in (('wait', 11, (95, 200, 420)), ('action', 2, (60, 130, 180)),
                                ('frame', 1, (80, 90, 420))):
        _supervised_result(runs[key], facts[key], owners, limits)
        _check(facts[key]['owners'] == owners == sum(c['owners'] for c in facts[key]['cases'].values())
               and facts[key]['profile'] == key and facts[key]['phase'] == 'verified',
               'wrong supervised scene profile')
    wait = facts['wait']['cases']
    _check(wait['initial']['arm_attempted'] is False and wait['initial']['intervals'] == 0
           and wait['restore']['stale_refused'] is wait['restore']['rebound'] is True
           and wait['restore']['elapsed_ns'] == 0 and wait['timeout']['intervals'] == 4
           and wait['timeout']['elapsed_ns'] == 20000000 and wait['timeout']['overshoot_ns'] == 0
           and wait['guest_exit']['resident'] is False and wait['guest_tsr']['resident'] is True
           and wait['guest_exit']['dos_code'] == wait['guest_tsr']['dos_code'] == 37,
           'changed passive match, timeout, terminal stop or stale restore')
    for kind in ('breakpoint', 'watchpoint'):
        stop = wait[kind]
        _check(stop['release_outstanding'] is True and stop['stop'] == kind
               and stop['polls'] == stop['intervals'] == 1, 'lost first wait stop')
    for kind in ('json', 'python', 'script'):
        event = wait[kind]
        _check(event['matched'] is True and event['makes'] == event['breaks'] == event['intervals'] == 1
               and event['elapsed_ns'] == 107000000 and event['polls'] == 2, 'different guest wait effect')
    action = facts['action']['cases']
    saved, first = action['saved_script'], action['first_stop']
    _check(saved['effect_matched'] is True and saved['position'] == saved['makes'] == saved['breaks'] == 1
           and saved['elapsed_ns'] == 107000000 and first['effect_matched'] is None
           and first['pending_release'] is True and first['makes'] == first['intervals'] == 1
           and first['breaks'] == first['refusal_intervals'] == 0, 'lost interrupted key or replayed input')
    frame = facts['frame']['cases']['frame']
    _check(_hash(frame['rgb_sha256']) and frame['matched_samples'] == 3 and frame['immediate_intervals'] == 0
           and frame['stop_intervals'] == frame['stop_polls'] == 1, 'changed raster or polling after stop')
    for ref in ('stable', 'layers'):
        flow = facts['workflow-' + ref]
        player, interval = flow['player'], flow['interval']
        _check(player['source_sha256'] == interval['attt_workflow_source_sha256'] == inputs['attt']
               and player['qemu_sha256'] == inputs['qemu'] and player['dosbox_sha256'] == inputs[ref]
               and player['qemu_owners_reaped'] == '3' and player['matched_player_moves'] == '5'
               and interval['attt_workflow_slice_ms'] == '100'
               and interval['attt_workflow_polls'] == '1,2,3,3,5,1,2,3,3,5',
               'changed Player continuation or workflow interval')
        full = [4, 326, 90, 326, 90, 340, 96, 340, 96]
        _check(flow['legacy']['dosbox_sha256'] == inputs[ref] and flow['legacy']['guest_edges'] == full
               and flow['continue']['guest_edges'] == full and flow['both']['guest_edges'] == [0] * 9
               and flow['retry']['guest_edges'] == [4, 314, 87, 314, 87, 340, 96, 340, 96]
               and flow['interrupt']['guest_edges'] == [2, 326, 90, 326, 90, 0, 0, 0, 0]
               and flow['interrupt']['status'] == 'stopped', 'ambiguous or repeated popup input')
        for route in ('direct', 'script', 'interrupt', 'recover'):
            click = flow[route]
            _check(click == facts['interaction'][route] and click['driver_sha256'] == inputs['driver']
                   and (route == 'interrupt' or click['guest_edges'] == full and click['status'] == 'matched'),
                   f'changed popup route {route}')
    independent = facts['independent']
    _check(len(independent['owners_reaped']) == runs['independent']['passed']
           and all(n > 0 for n in independent['owners_reaped'])
           and {g['source_sha256'] for g in independent['games']} == {inputs[k] for k in ('attt', 'snake', 'dice')}
           and all(g['game_exit_code'] == '0' for g in independent['games'])
           and independent['dice']['score_after_restore'] == independent['transfer']['restored_score'] == '37'
           and independent['transfer']['continued_screen_sha256'] == independent['dice']['continued_screen_sha256']
           and independent['snake']['checkpoint_region_sha256'] != independent['snake']['continued_region_sha256'],
           'incomplete post-restore game progression')


def _fallback_outcomes(proof, facts, inputs):
    prior = proof['prior_attempts']
    _check(prior.keys() == {'controller', 'samples', 'reference', 'strict-bridge'}
           and all(v['failures'] == 1 and v['group_gone'] is True and _hash(v['junit_sha256'])
                   for v in prior.values())
           and prior['controller']['passed'] == 54 and prior['samples']['passed'] == 6
           and prior['samples']['errors'] == 1, 'incomplete consumer attempt history')
    recovery = facts['fallback']
    for ref, trial in (('stable', prior['reference']), ('layers', recovery)):
        screen = trial['screen']
        expected = [(3, 80, 25)] * 5 + [(3, 80, 25) if ref == 'layers' else (0, 40, 25)]
        _check(screen['owners_closed'] == 3 and screen['legacy_executables'] == [inputs[ref]] * 2
               and [r['label'] for r in screen['modes']] ==
               ['four-moves', 'four-moves', 'refused', 'qemu-win', 'rollback', 'legacy-win']
               and [(r['mode'], r['columns'], r['rows']) for r in screen['modes']] == expected,
               'changed console reference or post-restore winning screen')
    delivery = recovery['delivery']
    _check(delivery['scheduled'] == dict(state='cancelled', dispatch_ns=None, requires_resolution=True)
           and delivery['cancel'] == dict(cancelled_edges=1, delivery='cancelled_unsent')
           and delivery['outstanding'] is False and delivery['attempts'] == 1 and delivery['owners_ended'] == 4
           and delivery['dispatch'] == dict(delivery='delivery_unknown', edge_count=1,
                                            guest_consumed=None, reason='TimeoutError'),
           'lost cancelled or uncertain delivery evidence')
    for name in ('attt', 'dice', 'snake'):
        program = recovery['programs'][name]
        _check(program['source_sha256'] == inputs[name] and program['fallback_exit_code'] == '0'
               and (name == 'attt' or program['foreign_refusals'] == '2' and program['public_runs_ended'] == '4'),
               f'changed game fallback for {name}')
    bridge = facts['bridge']
    # Original guest exit and derived exit operand are distinct observations.
    _check(bridge == prior['strict-bridge']['bridge'] and bridge['bridge_qemu_sha256'] == inputs['machine_qemu']
           and bridge['bridge_kernel_sha256'] == inputs['kernel']
           and bridge['bridge_initramfs_sha256'] == inputs['initramfs']
           and bridge['bridge_dosbox_sha256'] == inputs['bridge_dosbox']
           and bridge['bridge_resources_sha256'] == inputs['bridge_resources']
           and bridge['bridge_memory_mib'] == bridge['bridge_fork_memory_mib'] == '4096'
           and bridge['bridge_exit_code'] == '42' and bridge['bridge_fork_identity_bound'] == 'False'
           and bridge['bridge_fork_exit_operand'] == '37', 'unsupported Linux bridge exit claim')


def _consumer_outcomes(proof, runs, facts, inputs):
    builds = proof['source_builds']
    primary = proof['source_commit'][:8]
    _check(all(builds[primary][k] == proof[k]
               for k in ('source_commit', 'source_tree', 'artifacts_sha256', 'wheels'))
           and builds.keys() == {r['build'] for r in runs.values()}, 'changed consumer installation')
    for tag, build in builds.items():
        _check(build['source_commit'].startswith(tag) and _hash(build['source_commit'], 40)
               and _hash(build['imports_sha256']) and _hash(build['artifacts_sha256'])
               and build['wheels'].keys() == ROOTS.keys() and all(map(_hash, build['wheels'].values())),
               'missing consumer product identity')
    console = proof['console']
    _run_result('console', 'consumer-qemu-native', console, proof['test_hashes'])
    _check(console['passed'] == 1 and console['nodes'] ==
           ['tests/test_qemu_game_cli_native.py::test_dedicated_dos_command_keeps_the_exact_cp437_tail']
           and console['junit_sha256'] not in {v['junit_sha256'] for v in runs.values()},
           'missing separate installed command check')
    for key, row in dict(runs, console=console).items():
        if row['build'] == primary:
            rev = row['revision']
            _check(proof['test_revisions'][rev].startswith(rev)
                   and _hash(proof['test_revisions'][rev], 40) and row['leader_reaped'] is row['group_gone'] is True
                   and all(_hash(row[n]) for n in ('runner_sha256', 'inputs_sha256', 'result_sha256')),
                   f'incomplete consumer cleanup for {key}')
        else:
            original = _PROFILES[row['reviewed_group']][3][row['reviewed_run']]
            _check(original == row['selection'] and _hash(row['prior_sha256']), f'changed reused case for {key}')
        if key != 'legacy' and (not key.endswith('host') or key == 'consumers-host'):
            role = {'bridge': 'machine_qemu', 'pio-cold': 'pio'}.get(key, 'qemu')
            _check(row['qemu'] == inputs[role], f'wrong native profile for {key}')
        if key in ('z-paired', 'workflow-stable', 'legacy', 'fallback', 'workflow-layers', 'consumers-host'):
            ref = 'stable' if key in ('z-paired', 'workflow-stable') else 'layers'
            _check(row['dosbox'] == inputs[ref], f'wrong legacy reference for {key}')
    for row, servers in ((runs['client'], 6), (runs['snake'], 2), (console, 1)):
        _check(row['servers'] == servers and _hash(row['server_imports_sha256']), 'missing fresh client imports')
    _check(runs['host']['files']['tests/test_qemu_consumer_refusal.py'] == 1, 'missing clock refusal')
    client = facts['client']
    for kind in ('module', 'console'):
        tail = client[kind]
        _check(tail['dos_entrypoint'] == kind and tail['emulator_sha256'] == inputs['qemu']
               and tail['cp437_tail'] == '  -p  CAFÉ.TXT '.encode('cp437').hex() and tail['tail_sum'] == '197',
               'lost CP437 command tail')
    game, player = client['game'], client['player']
    _check(game['source_sha256'] == inputs['attt'] and game['json_checkpoint_turn'] == '4'
           and game['json_winning_turn'] == '5' and game['json_runs_ended'] == '2' and game['game_exit_code'] == '0'
           and player['completed_inputs'] == '5' and player['host_and_player_pairs'] == '3'
           and client['mz']['qemu_owners_reaped'] == '3', 'incomplete consumer continuation')
    offline = facts['offline']
    _check(offline['offline_commit'] == proof['source_commit'] and offline['offline_reaped'] == '6'
           and offline['offline_original_pixels'] == hashlib.sha256(bytes((255, 0, 0)) * 64000).hexdigest()
           and offline['offline_restored_pixels'] == hashlib.sha256(bytes((0, 255, 0)) * 64000).hexdigest()
           and len(facts['doctor']) == 2 and all(d['guest_doctor_exit'] == '37' and d['guest_doctor_machines'] == '4'
               and d['guest_doctor_buffer'] == '41424344' for d in facts['doctor']), 'changed offline or file restore')
    z, pair, mouse, snake = (facts[k] for k in ('z-native', 'z-paired', 'z-mouse', 'snake'))
    _check(z['turns'] == [0, 0, 1, 0] and z['snake'] == [308, 309, 308] and z['loop_count'] > 0
           and z['queued'] == [[0, 0], [1, 1], [2, 2]] and len(z['owners_reaped']) == runs['z-native']['passed']
           and all(n > 0 for n in z['owners_reaped'])
           and pair['first.png_paired_pixels'] == pair['second.png_paired_pixels'] == '64000'
           and pair['dosbox_sha256'] == inputs['stable'], 'changed controller samples, releases or paired pixels')
    _check([p['outcome'] for p in mouse] == ['completed', 'competing_stop', 'observation_refused']
           and all(p['driver_edges'] == '1,1' for p in mouse) and snake['game_exit_code'] == '0'
           and snake['controller_count'] == snake['released_after_redraw'] == snake['stale_mouse_refusals'] == '2'
           and snake['driver_sha256'] == inputs['driver'], 'changed mouse consumer recovery')
    _fallback_outcomes(proof, facts, inputs)


def _display_outcomes(proof, runs, facts, inputs):
    """Separate actual WindowServer receipts from legacy and Linux refusal checks."""
    for key, run in runs.items():
        _check(run['group_gone'] is run['leader_reaped'] is True
               and all(_hash(run[k]) for k in ('runner_sha256', 'inputs_sha256', 'result_sha256')),
               f'incomplete display run {key}')
        if key != 'legacy':
            _check(run['qemu'] == inputs['qemu'], f'wrong display executable for {key}')
        if key in ('host', 'legacy'):
            _check(run['dosbox'] == inputs['layers'], f'wrong window reference for {key}')
    panel, preview = facts['panel'], facts['preview']
    _check(_hash(runs['panel']['test_revision'], 40)
           and runs['panel']['test_revision'] != proof['source_commit']
           and runs['panel']['runner_sha256'] != runs['preview']['runner_sha256']
           and panel['nonactivating_show_hide_cycles'] == '3' and panel['stopped_refreshes'] == '24'
           and panel['helper_reaped'] == 'True' and panel['owners_reaped'] == '1'
           and _hash(panel['baseline_sha256']) and _hash(panel['changed_sha256'])
           and panel['screen_rgb_sha256'] == panel['baseline_sha256'] != panel['changed_sha256'],
           'incomplete AppKit window, refresh or cleanup')
    _check(preview['authored_com_sha256'] == panel['authored_com_sha256']
           and preview['owners_reaped'] == [1, 2, 2] and preview['idle'] == 'idle-restored'
           and preview['active'] == 'active-restored' and preview['restart'] == 'fresh-public-stream-and-preview'
           and len(preview['text_surfaces']) == len(set(preview['text_surfaces'])) == 2
           and all(map(_hash, preview['text_surfaces'])), 'incomplete retained preview or revocation')
    legacy = runs['legacy']
    supplement = legacy['platform_result']
    _check(legacy['skipped_node'] == supplement['node'] == LINUX_DISPLAY_GUARD
           and LINUX_DISPLAY_GUARD not in legacy['nodes'] and _hash(legacy['selected_sha256'])
           and supplement['arch'] == 'linux-aarch64' and supplement['passed'] == 1
           and supplement['errors'] == supplement['failures'] == supplement['skipped'] == 0
           and supplement['removed'] is True and supplement['modules'] > 0
           and supplement['artifacts_sha256'] == proof['artifacts_sha256']
           and supplement['source_commit'] == proof['source_commit']
           and all(_hash(supplement[k]) for k in ('inputs_sha256', 'cleanup_sha256', 'junit_sha256', 'imports_sha256'))
           and all(r['junit_sha256'] != supplement['junit_sha256'] for r in runs.values()),
           'missing independent Linux display refusal')


def _origin_digest(runs):
    fields = ('build', 'revision', 'test_commit', 'reviewed_group', 'reviewed_run', 'reviewed_sha256',
              'inputs', 'inputs_sha256', 'runtime_sha256', 'runner_sha256', 'environment_sha256')
    return digest({key: {f: row[f] for f in fields if f in row} for key, row in runs.items()})


def _linked_runs(group_id, proof):
    """Check each historical selection against its own signed-off evidence and original build."""
    runs = proof['runs']
    _check(_origin_digest(runs) == _BOUND_ORIGINS[group_id], 'different per-run inputs or supplying records')
    builds = proof['source_builds']
    _check(builds.keys() == {row['build'] for row in runs.values()} and digest(builds) == proof['packages_sha256']
           and all(builds[proof['source_commit'][:8]][k] == proof[k]
                   for k in ('source_commit', 'source_tree', 'artifacts_sha256', 'wheels')),
           'different linked revisions')
    for tag, build in builds.items():
        _check(_hash(tag, 8) and _hash(build['source_commit'], 40) and build['source_commit'].startswith(tag)
               and _hash(build['source_tree'], 40) and _hash(build['artifacts_sha256'])
               and build['wheels'].keys() == ROOTS.keys() and all(map(_hash, build['wheels'].values())),
               'missing linked build identity')
    # Reuse only the signed-off selection. Its imports, tests and fixtures are
    # pinned here too. Unrelated selections in the parent have their own gate.
    parents = proof['dependencies']
    for group, binding in parents.items():
        accepted = VENDOR_REVIEWS[group][1] if group in VENDOR_REVIEWS else _REVIEWED[group]
        _current(accepted == binding, 'different supplying decision ' + group)
    _check(parents.keys() == {row['reviewed_group'] for row in runs.values() if 'reviewed_group' in row},
           'unreferenced supplying review')
    for key, row in runs.items():
        _check(row['origin'] == 'staged' and _hash(row['revision'], 8) and _hash(row['test_commit'], 8),
               'missing staged run or test identity ' + key)
        if 'inputs' in row:
            roles = row['inputs']
            _check(roles == sorted(set(roles)) and set(roles) <= proof['inputs'].keys()
                   and row['runtime_sha256'] == digest({k: proof['inputs'][k] for k in roles}),
                   'wrong native input roles ' + key)
        if 'reviewed_group' in row:
            group, which = row['reviewed_group'], row['reviewed_run']
            required = VENDOR_REVIEWS[group][2] if group in VENDOR_REVIEWS else _PROFILES[group][3]
            details = row['linked_fields']
            retained, original = details['retained'], details['original']
            _check(set(original) <= {'observations_sha256'} and len(set(retained)) == len(retained)
                   and not set(retained).intersection(original), 'ambiguous supplying fields ' + key)
            previous = {k: row[k] for k in retained}
            previous.update(original)
            _check(required[which] == previous['selection'] == row['selection']
                   and digest(previous) == row['reviewed_sha256']
                   and all(row[k] == previous[k] for k in (
                       'junit_sha256', 'nodes_sha256', 'events_sha256', 'imports_sha256', 'files', 'passed')),
                   'different linked receipt ' + key)
        else:
            files = {f: proof['test_hashes'][f] for f in set(row['files']) | {'tests/conftest.py'}}
            _check(row['import_layer'] == 'wheel' and row['tests_sha256'] == digest(files)
                   and row['import_roots'] == sorted(pkg + '/__init__.py' for pkg in ROOTS)
                   and row['leader_reaped'] is row['group_gone'] is True
                   and set(row['inputs']) <= proof['inputs'].keys()
                   and all(_hash(row[k]) for k in ('runner_sha256', 'inputs_sha256', 'result_sha256',
                                                    'environment_sha256')),
                   'missing imports, sources or cleanup ' + key)


def _mz_results(cases):
    expected = {'original': (81920, 0, 3), 'full-page': (81856, 19, 4), 'odd-tail': (81907, 19, 4)}
    _check(cases.keys() == expected.keys(), 'missing MZ file boundary')
    for key, shape in expected.items():
        case = cases[key]
        _check((case['length'], case['tail'], case['fixups']) == shape
               and all(_hash(case[k]) for k in ('source_sha256', 'before_sha256', 'after_sha256'))
               and case['before_sha256'] != case['after_sha256']
               and case['qemu']['live_bytes'] == case['length'], 'incorrect MZ source extent')
        for owner in ('qemu', 'dosbox'):
            process = case[owner]
            base = process['load'] * 16
            _check(process['load'] == process['psp'] + 16 and process['entry'] == base + 32
                   and process['stack'] == base + 0x14180
                   and base + case['length'] <= process['stack'] - 2
                   and process['stack'] <= process['psp'] * 16 + process['allocated'] <= 0x100000
                   and _hash(process['loaded_sha256']) and process['exit'] == 42,
                   'missing MZ placement or exit')


def _dos_source_results(proof, runs, facts, inputs):
    _check(facts.keys() == {'counter', 'lost', 'observation', 'modes-host', 'execution-stable',
                            'execution-layers', 'returned-stable', 'returned-layers'},
           'missing DOS observations')
    counter, lost, report = facts['counter'], facts['lost'], facts['observation']
    _check(counter['snapshot_sha256'] == hashlib.sha256(bytes([7])).hexdigest()
           and (counter['guest_copy'], counter['rule_applications'], counter['guest_exit']) == ('41', '1', '42'),
           'wrong observed counter history')
    _check(lost['owner_loss'] == 'observation_failed' and lost['reported_termination'] == 'False'
           and lost['live_ranges'] == '0', 'emulator loss mistaken for guest termination')
    _check(report['desqview_status'] == 'absent' and report['refused_observations'] == '2'
           and report['returned_yields'] == report['critical_balance'] == report['guest_exit'] == '0'
           and _hash(report['report_sha256']), 'missing public DESQview absence or rejection')
    _check(len(facts['modes-host']) == runs['modes-host']['passed'] and all(map(_hash, facts['modes-host'])),
           'missing assembled mode inputs')
    _check(proof['dependencies'].keys() == {CHECKPOINT, RAM, CONSUMERS, DESQVIEW, V86_MANAGER}
           and runs['qgame']['dosbox'] == runs['legacy']['dosbox'] == inputs['layers'], 'missing protected or vendor evidence')
    for key, row in runs.items():
        if key not in ('legacy', 'source-host', 'exec-host', 'modes-host', 'vendor-host'):
            _check(row['qemu'] == inputs['qemu'], 'wrong DOS process runtime')
    checkpoints = set()
    for ref in ('stable', 'layers'):
        for prefix in ('execution', 'returned', 'tsr', 'child'):
            row = runs[prefix + '-' + ref]
            _check(row['dosbox'] == inputs[ref] and row['nodes'] == runs[prefix + '-stable']['nodes'],
                   'different DOS reference or selected stops')
        executed = facts['execution-' + ref]
        _mz_results(executed['mz'])
        for name, module in executed['mz'].items():
            other = facts['execution-stable']['mz'][name]
            _check(all(module[k] == other[k] for k in ('source_sha256', 'before_sha256', 'after_sha256')),
                   'different authored or normalized MZ bytes')
        for key in ('stops', 'data_stop', 'word', 'children'):
            _check(executed[key] == facts['execution-stable'][key], 'different DOS process observations')
        word = executed['word']
        _check(word['qemu_initial_stack_word'] == '0000' and _hash(word['dosbox_initial_stack_word'], 4)
               and word['dosbox_initial_stack_word'] not in ('0000', 'efbe')
               and executed['stops'].keys() == {'pause', 'guest_exit', 'guest_tsr'}
               and all(map(_hash, executed['stops'].values()))
               and executed['data_stop']['before'] == '00' and executed['data_stop']['after'] == '34'
               and executed['data_stop']['exit'] == 37, 'missing DOS control or loader write')
        ah31, int27 = executed['children']
        for engine in ('qemu-dos', 'dosbox'):
            _check(ah31[engine + '_child_status'] == '2503'
                   and re.fullmatch('[0-9a-f]{2}03', int27[engine + '_child_status']),
                   'incorrect resident termination')
        returned = facts['returned-' + ref]
        _check(len(returned) == 2 and len({r['resident_sha256'] for r in returned}) == 2,
               'missing resident child return')
        for row in returned:
            _check(_hash(row['parent_sha256']) and _hash(row['resident_sha256'])
                   and row['parent_sha256'] != row['resident_sha256'], 'missing resident source')
            for engine, flags in (('qemu', 0x0202), ('dosbox', 0x7202)):
                checkpoints.add(row[engine + '_checkpoint_sha256'])
                state = row[engine]
                _check((state['ip'], state['sp'], state['flags'], state['ax']) == (0x14d, 0x800, flags, 0x6a5b)
                       and (state['initial'], state['written'], state['exit']) == ('0000', 'efbe', 17)
                       and _hash(state['original_and_restored']), 'incomplete IRET recovery')
    _check(len(checkpoints) == 8 and all(map(_hash, checkpoints)), 'missing distinct IRET checkpoints')


def _layer_cold_observations(facts, inputs):
    # The two legacy translations compare the guest-visible sequence. Their
    # page-table formats and accessed/dirty bit histories can differ.
    paging = facts['paging']
    _check(len(paging) == 3 and {(x['table'], x['paging']) for x in paging} ==
           {('gdt', True), ('ldt', False), ('ldt', True)}, 'missing LE translation case')
    for case in paging:
        paths = [0x200ffe, 0x205000] if case['paging'] else [0x120ffe, 0x121000]
        _check(type(case['paging']) is bool and case['physical'] == paths and case['restored'] is True
               and case['instruction_bytes'] == [2, 3] and case['fixup_fragments'] == [1, 3]
               and case['second_fragment_precedes_first'] is True and _hash(case['source_sha256'])
               and (case['canonical'], case['runtime']) == ('b880000200', 'b880001300'),
               'wrong split LE instruction, relocation or restore')
    remap = facts['remap']
    _check(remap['assisted'] is False and remap['original_binding_reused'] is False
           and (remap['events'], remap['restored'], remap['accessed_pdpt']) == (39, 32, 0x301021)
           and remap['mode_targets'] == {
               'pae-4k': [[12, 0x801400], [12, 0x810400], [28, 0x810400]],
               'pae-2m': [[12, 0x801400], [12, 0xa01400], [28, 0xa01400]]}
           and remap['observations'] == {'qemu-legacy-4k': 1, 'qemu-legacy-4m': 3, 'qemu-pae-4k': 2,
                                         'qemu-pae-2m': 2, 'dosbox-legacy-4k': 2, 'dosbox-legacy-4m': 2}
           and remap['helpers'] == {'le_remap_dosbox.py': 8, 'le_remap_qemu.py': 16, 'python': 17}
           and remap['export_children'] == 8 and _hash(remap['closed_review_sha256'])
           and remap['normalized_sha256'] == 'dbca89bab33d0a39de88b795fd25ab67148f228666db1962cc72f3c82fc9dc55',
           'wrong restored remap suffix, physical address or owner')
    traces = remap['projected_traces']
    _check(Counter(row['mode'] for row in traces) == {'pae-4k': 2, 'pae-2m': 2}
           and all(_hash(row[key]) for row in traces for key in ('source', 'events', 'suffix')),
           'incomplete remap traces')
    game = facts['game']
    _check(game['source_sha256'] == game['launch_files']['DOOM.EXE']
           and digest(game['launch_files']) == inputs['original'] and game['execution_proven'] is False
           and game['same_cpu_tick_location'] is game['fresh_binding'] is True
           and (game['observed_tick'], game['source_object'], game['target_object'], game['offset_width']) ==
           (5, 1, 3, 4) and len(set(game['capture_sha256'])) == len(game['capture_sha256']) ==
           game['independent_analyses'] == 2 and all(map(_hash, game['capture_sha256'])),
           'protected capture lacks independent relocation and cold observations')


def _layer_control_results(proof, runs, facts, inputs):
    _check(facts.keys() == {'commands', 'client', 'remap', 'paging', 'game'},
           'missing layer observations')
    _check(proof['dependencies'].keys() == {HOOKS, CHECKPOINT}
           and {'qemu_layers', 'qemu_hooks', 'qemu_experiments', 'qemu_dos_layer_rpc', 'qemu_dos_control_rpc',
                'qemu_checkpoint_controls', 'qemu_paged_le_capture', 'qemu_paged_le_tracking',
                'qemu_paged_le_trace_replay'} <= set(proof['modules']['fdisbull']),
           'incomplete layer dependencies')
    _check({'tests/support/le_remap_qemu.py', 'tests/support/le_remap_dosbox.py',
            'tests/support/le_translation_native.py', 'tests/support/doom_le_dosbox.py',
            'tests/support/qemu_dos_le_fixture.py', 'tests/support/doom_le_qemu.py',
            'tests/test_qemu_hook_partial_actions.py'} <= proof['test_hashes'].keys(),
           'missing child helper or hook refusal tests')
    _check(inputs['remap_qemu'] == '54434b72d53908d81bd6d1c115e62f175ef14216b664ee7809bd96ddf73f30df'
           and inputs['qemu'] != inputs['remap_qemu']
           and len({inputs[k] for k in ('stable', 'layers', 'primary_pse', 'pse')}) == 4,
           'missing distinct reference or remap image')
    for key, row in runs.items():
        native = inputs['remap_qemu'] if key == 'remap' else inputs['qemu']
        if key.endswith('host') or key in ('identity', 'legacy'):
            native = None
        legacy = inputs['layers'] if key in ('identity', 'legacy', 'client', 'real', 'paging') else None
        if key == 'remap':
            legacy = inputs['primary_pse']
            _check(row['dosbox_large_page'] == inputs['pse']
                   and all(row[k] == facts[key][k] for k in ('nodes_sha256', 'junit_sha256')),
                   'mismatched remap reference')
        _check((row.get('qemu'), row.get('dosbox')) == (native, legacy), 'wrong layer runtime ' + key)
    roles = {'identity': {'layers': 2}, 'real': {'layers': 1, 'qemu': 4, 'qemu_img': 2},
             'client': {'layers': 1, 'qemu': 4, 'qemu_img': 3},
             'paging': {'layers': 6, 'python': 12, 'qemu': 18, 'qemu_img': 15},
             'remap': {'primary_pse': 6, 'pse': 8, 'python': 40, 'qemu': 64, 'qemu_img': 48},
             'game': {'qemu': 22, 'python': 4}}
    for key, expected in roles.items():
        record = runs[key]['processes']
        _check(record['spawns'] == expected and record['interpreters'] == 1 + expected.get('python', 0)
               and record['loaded_files'] > 0 and all(_hash(record[k]) for k in
                   ('observer_sha256', 'children_sha256', 'files_sha256')), 'unverified layer processes ' + key)
    _check(runs['partial-host']['passed'] == 5 and runs['le-host']['passed'] == 1
           and runs['remap']['passed'] == 13 and runs['paging']['passed'] == 3,
           'missing partial action, retired source or remap case')
    focused = runs['game']
    _check(focused['supplying_selection'] == 'doom-qemu-only' and _hash(focused['supplying_selection_sha256'])
           and focused['selected_node'] == 'tests/test_doom_qemu_only_native.py::'
           'test_native_original_doom_protected_capture_after_cold_restore'
           and focused['nodes'].count(focused['selected_node']) == 1, 'missing selected game capture')
    choices = facts['commands']
    _check(len(choices) == runs['commands']['passed'] == 7 and
           all(x['guest_exit'] == '0' and _hash(x['source_sha256']) and x['qemu_sha256'] == inputs['qemu']
               for x in choices), 'missing guarded layer command result')
    _check([x['observed_fetch'] for x in choices[:-1]] ==
           ['7505', 'eb05', '9090', '0f850500', 'e9060090', '90909090']
           and [json.loads(x['answers']) for x in choices[:-1]] == [[1, 2], [2, 2], [1, 2]] * 2
           and choices[-1]['counter'] == '1' and choices[-1]['normalized_return'] == 'True',
           'branch did not restore original iteration or cave return')
    client = facts['client']
    _check(client['qemu_layer_stops'] == client['dosbox_layer_stops'] ==
           '1111/1111,3333/3333,2222/3333,4444/3333,2222/1111,1111/1111'
           and client['restored_layer_generation'] == '1' and _hash(client['layer_checkpoint_sha256'])
           and _hash(client['source_sha256']) and client['qemu_sha256'] == inputs['qemu']
           and client['qemu_img_sha256'] == inputs['qemu_img'] and client['dosbox_sha256'] == inputs['layers'],
           'wrong ordered client layers, input or restore generation')
    _layer_cold_observations(facts, inputs)


def _observed_outcomes(group, proof, runs, inputs):
    """Check the envelopes and guest observations shared by these profiles."""
    if group != DISPLAY:
        _check(inputs['qemu'] == inputs['qemu_layers'] == inputs['clock'],
               'different executable for a native observation')
    facts = proof['observations']
    _check(isinstance(facts, dict) and facts and facts.keys() <= runs.keys(), 'unowned observations')
    if group in (FRAMES, HOOKS, BLOCKS):
        host = runs['host' if group == BLOCKS else 'source-host']
        update = host['test_update']
        _check(update['test_source'] in host['files'] and _hash(update['source_commit'], 40)
               and _hash(update['source_tree'], 40) and _hash(update['artifacts_sha256'])
               and update['wheels'].keys() == ROOTS.keys() and all(map(_hash, update['wheels'].values())),
               'missing host test revision')
    for key, run in runs.items():
        if key in facts:
            _check(facts[key] and digest(facts[key]) == run['observations_sha256'],
                   f'changed guest observations for {key}')
        else:
            _check('observations_sha256' not in run, f'missing guest observations for {key}')
    if group == LAYER_CONTROL:
        return _layer_control_results(proof, runs, facts, inputs)
    if group == DOS_SOURCE:
        return _dos_source_results(proof, runs, facts, inputs)
    if group == CONSUMERS:
        return _consumer_outcomes(proof, runs, facts, inputs)
    if group == DISPLAY:
        return _display_outcomes(proof, runs, facts, inputs)
    if group in (CHECKPOINT, SCENE):
        return _combined_runs(group, proof, runs, inputs)
    for key, run in runs.items():
        if key.endswith('host'):
            _check('qemu' not in run and 'dosbox' not in run, f'host receipt used as guest proof for {key}')
            continue
        if key not in ('legacy', 'stable'):
            _check(run['qemu'] == inputs['qemu'], f'different QEMU executable for {key}')
        if key.endswith(('-layers', '-stable')):
            tag, profile = key.rsplit('-', 1)
            _check(run['dosbox'] == inputs[profile], f'wrong reference for {key}')
            other = runs[tag + ('-stable' if profile == 'layers' else '-layers')]
            _check(run['nodes'] == other['nodes'], f'changed paired selection for {tag}')
        if key.startswith('held-') or key == 'renderer':
            _check(_hash(run['cold_imports_sha256']) and run['cold_children'] == (5 if key == 'renderer' else 4),
                   f'incomplete fresh interpreter coverage for {key}')
        if key in ('cold', 'snake') or (group == BLOCKS and key == 'native'):
            count = {'cold': 6, 'snake': 2, 'native': 5}[key]
            _check(_hash(run['server_imports_sha256']) and run['servers'] == count,
                   f'incomplete server coverage for {key}')
    if 'legacy' in runs:
        ref = 'stable' if group == FRAMES else 'layers'
        _check(runs['legacy']['dosbox'] == inputs[ref], 'wrong DOSBox-X reference')
    if group == TRACE:
        _trace_outcomes(facts, runs, inputs)
    if group in (TIMING, FRAMES):
        _frame_key_outcomes(facts)
    if group == TIMING:
        _clock_outcomes(facts, runs, inputs)
    if group in (FRAMES, HOOKS):
        _image_outcomes(facts, runs, inputs)
    if group == BLOCKS:
        _service_outcomes(facts, inputs)


def _trace_outcomes(facts, runs, inputs):
    _check(inputs['trace'] == inputs['qemu'] and runs['pair']['dosbox'] == runs['stable']['dosbox']
           == inputs['stable'], 'different trace reference')
    for name, stop, pages, translated in (
        ('operator', 'user-stop', '2,2,2,2', '7'), ('budget', 'instruction-count', '2,1', '3'),
        ('revisit', 'user-stop', '2,2,2,2', '7'),
    ):
        pair = facts['pair'][name]
        count = sum(map(int, pages.split(',')))
        _check(pair['qemu_page_sizes'] == pair['dosbox_page_sizes'] == pages
               and pair['qemu_producer_stop_reason'] == stop and pair['qemu_dropped_count'] == '0'
               and pair['qemu_sequences'] == pair['dosbox_sequences'] == ','.join(str(i+1) for i in range(count))
               and pair['qemu_translated_count'] == pair['matched_instruction_count'] == translated
               and pair['qemu_offsets_hex'] == pair['dosbox_offsets_hex']
               and pair['qemu_source_sha256'] == pair['dosbox_source_sha256']
               and pair['qemu_executable_sha256'] == inputs['qemu']
               and pair['dosbox_executable_sha256'] == inputs['stable'],
               f'different dispatch, page or stop for {name}')
    replay, epoch = facts['replay']['revisit'], facts['replay']['epoch']
    _check(replay['qemu_replay_matches_original'] == 'True'
           and replay['qemu_before_mutation_sha256'] == facts['pair']['revisit']['qemu_dispatch_sha256']
           and epoch['hot_dispatch_sha256'] == epoch['cold_dispatch_sha256'] == epoch['cold_replay_dispatch_sha256']
           and all(epoch[key] == 'True' for key in (
               'save_retained_epoch', 'save_retained_events', 'hot_process_epoch_changed', 'hot_trace_epoch_changed',
               'hot_replacement_cursor_refused', 'hot_rearmed_cursor_refused', 'cold_prior_cursor_refused',
               'cold_replay_matches', 'cold_rewind_cursor_unchanged')), 'wrong trace cursor or replay')


def _frame_key_outcomes(facts):
    for reference in ('stable', 'layers'):
        state = facts['held-' + reference]
        draw = facts['draw-' + reference]
        _check(state['qemu_frame_bios_sample'] == state['dosbox_frame_bios_sample'] == '411e02ff'
               and state['bios']['held'] == {'count': 1, 'last': 0x1E41, 'shift': 2}
               and state['bios']['released'] == {'count': 1, 'last': 0x1E41, 'shift': 0}
               and state['raw']['held'] == {'count': 2, 'scans': '2a1e'}
               and state['raw']['released'] == {'count': 4, 'scans': '2a1e9eaa'},
               'wrong held key or duplicate consumption')
        _check(draw['qemu_bios_ax'] == draw['dosbox_bios_ax'] == '0x1e41'
               and draw['qemu_guest_consumed'] == draw['dosbox_guest_consumed'] == '1'
               and draw['owners_reaped'] == '2'
               and len({draw[k + '_rgba_sha256'] for k in ('initial', 'partial', 'final')}) == 3,
               'wrong redraw phase, ownership or consumption')


def _clock_outcomes(facts, runs, inputs):
    _check(runs['legacy']['protected_runtime']['backend_sha256'] == inputs['layers']
           and facts['clock']['observed_irq1_hex'] == '2a1e9eaa1e9e2a0282aa',
           'missing paged reference or shifted text IRQs')
    for name, steps, applications in (('rule-again', '0', '1'), ('clock-key', '1', '0'), ('clock-inspect', '3', '0')):
        row = facts['layers'][name]
        _check(row['clock_outcome'] == 'breakpoint' and row['clock_deadline_reached'] == 'False'
               and row['completed_steps'] == steps and row['rule_applications'] == applications,
               'competing stop or rule effect lost')
    for reference in ('stable', 'layers'):
        tick = facts['timer-' + reference]
        chord = facts['chord-' + reference]
        stream = facts['keyboard-' + reference]['sequence']
        _check(tick['qemu_two_bios_ticks_ms'] == tick['dosbox_two_bios_ticks_ms'] == '110'
               and chord['prefix_edges'] == chord['qemu_explicit_releases'] == '2'
               and chord['dosbox_explicit_releases'] == '0' and chord['resolved_edges'] == '4'
               and chord['matched_edges'] == stream['matched_edges'] == '12'
               and json.loads(stream['bios_words']) == [7681, 7777, 7777, 7745],
               'wrong BIOS timing, keyboard prefix, release or consumption')
        mouse = facts['mouse-' + reference]
        game = facts['game-' + reference]
        _check(mouse['driver_sha256'] == game['driver_sha256'] == inputs['driver']
               and game['source_sha256'] == inputs['snake'] and game['released_after_redraw'] == '7'
               and game['matched_mouse_samples'] == mouse['matched_mouse_stops'] == '8',
               'different driver input or game samples')
    _check(facts['snake']['stale_mouse_refusals'] == facts['snake']['source_steps'] == '2',
           'missing mouse ownership change')


def _image_outcomes(facts, runs, inputs):
    compare, cold = facts['compare'], facts['cold']
    _check(compare.keys() == cold.keys() == {'mode13', 'planar', 'banked'}
           and runs['compare']['dosbox'] == inputs['layers']
           and len({r['epoch_checkpoint_sha256'] for r in cold.values()}) == 3,
           'wrong screenshot profile or checkpoint')
    for mode, image in compare.items():
        entry = cold[mode]
        _check(image['source_hook_black_sha256'] != image['source_hook_red_sha256']
               and entry['epoch_layout'] == mode and entry['epoch_fresh_owners'] == '2'
               and entry['epoch_retained_screenshots'] == '3'
               and entry['epoch_continuation']['file_and_key'] == '41424344411e02'
               and entry['epoch_continuation']['frame_id'] == 6 and _hash(entry['epoch_continuation']['pixels'])
               and entry['epoch_continuation']['exit_code'] == 37,
               f'wrong fresh raster or restored continuation for {mode}')
    stop = compare['mode13']
    _check(stop['dosbox_interrupted_ip'] == stop['qemu_interrupted_ip'] == '284'
           and _hash(stop['qemu_post_failure_png_sha256']) and _hash(stop['dosbox_post_failure_png_sha256']),
           'lost screenshot preparation stop or completed PNG')
    for key in ('independent', 'game-stable', 'game-layers'):
        game = facts[key]
        _check(game['source_sha256'] == inputs['snake'] and game['qemu-dos_sha256'] == inputs['qemu']
               and game['comparison'] == ('qemu-only' if key == 'independent' else 'paired')
               and game['previous_field_sha256'] != game['redrawn_field_sha256']
               and game['key_events_before_after'] == '1,1' and game['draw_count_before_after'] == '1,2'
               and game['qemu_original_stream'] == 'configuration-changed, no PNG',
               'stale stream or duplicate action during redraw')
    if 'video-stable' in runs:
        for ref in ('stable', 'layers'):
            row = facts['video-' + ref]
            _check(row['paired_video_first_rgba_sha256'] == row['restored_video_rgba_sha256']
                   and row['paired_video_second_rgba_sha256'] == row['replayed_video_rgba_sha256']
                   and row['restored_video_rgba_sha256'] != row['replayed_video_rgba_sha256'],
                   'wrong restored raster or next frame')


def _service_outcomes(facts, inputs):
    service = facts['native']
    choice, response = service['choice'], service['reply']
    sessions, restore, regions = service['sessions'], service['restore'], service['regions']
    _check(choice['source_sha256'] == response['source_sha256'] == sessions['source_sha256']
           == restore['source_sha256'] != regions['source_sha256']
           and choice['block_counts_and_score'] == '1,1,1,35,13'
           and choice['block_checkpoint_sha256'] != choice['answered_checkpoint_sha256']
           and response['block_json_text'] == '43616682203335'
           and response['block_json_counts'] == '00000100020023000700',
           'wrong service choice, text or cancellation effect')
    _check(sessions['independent_score_runs'] == '2'
           and sessions['qemu_sha256'] == restore['qemu_sha256'] == inputs['qemu']
           and sessions['package_sha256'] == restore['package_sha256'] == response['block_package_sha256']
           and restore['qemu_img_sha256'] == inputs['qemu_img']
           and restore['pending_checkpoint_sha256'] != restore['answered_checkpoint_sha256']
           and regions['score_rounds_text_bytes'] == '41,2,6'
           and regions['display_cp437_hex'] == '3133204361668220343120',
           'wrong unit, restore, session or region evidence')


def _source(plan, group, root, proof, read):
    name = group['id']
    methods = GROUPS[name]
    runs = _PROFILES[name][3]
    selections = {key: [value] if isinstance(value, str) else value for key, value in runs.items()}
    sets = {item for values in selections.values() for item in values}
    _check(set(group['surface_ids']) == methods.keys()
           and len(group['surface_ids']) == len(methods), 'wrong owner group')
    _check(sets <= set(group['existing_test_sets']), 'missing reviewed test set')
    if name in OBSERVED_GROUPS:
        expected = {path for path in group['source_paths'] if path.startswith('native/')}
        if name in (FRAMES, SCENE):
            expected.add('tests/fixtures/frame_capture.S')
        if name == CHECKPOINT:
            expected.update(('native/qemu-ide-pio/manifest.json', 'native/qemu-ide-pio/sync-pio-read.patch'))
        if name == BLOCKS:
            expected.update(BLOCK_FIXTURES)
        if name == DISPLAY:
            expected.update(DISPLAY_FIXTURES)
        if name == CONSUMERS:
            expected.update(CONSUMER_FILES)
        if name == DOS_SOURCE:
            expected.update(DOS_SOURCE_FILES)
        if name == LAYER_CONTROL:
            expected.update(LAYER_CONTROL_FILES)
            # The single protected capture was part of a larger native-only
            # invocation. Bind both selections and keep the entire report.
            run = proof['runs']['game']
            parent = run['supplying_selection']
            whole = plan['test_sets'][parent]
            part = plan['test_sets'][run['selection']]
            _current(selection(plan, group, [parent]) == run['supplying_selection_sha256']
                     and whole['environment_profile'] == part['environment_profile'] == 'private-doom-native'
                     and whole['argv'] == [*part['argv'][:-1], part['argv'][-1].partition('::')[0]]
                     and run['selected_node'] == part['argv'][-1], 'changed supplying game selection')
        _check(proof['native_inputs'].keys() == expected, 'incomplete native inputs')
        for path, pin in proof['native_inputs'].items():
            _current(read(root, path) == pin, f'changed {path}')
        for path in group['source_paths']:
            if path in expected:
                continue
            for package, prefix in ROOTS.items():
                if path.startswith(prefix + '/' + package + '/') and path.endswith('.py'):
                    _check(Path(path).stem in proof['modules'][package], f'unreviewed implementation {path}')
    if name in (CHECKPOINT, SCENE):
        # The reviewer received the complete observations before dispositions
        # were added. Reconstruct that independent input without mutating it.
        submitted = {k: v for k, v in proof.items() if k not in ('review', 'differences')}
        submitted['contracts'] = {k: dict(v, disposition='pending') for k, v in proof['contracts'].items()}
        _check(digest(submitted) == proof['review']['observations_sha256'],
               'different record submitted for review')
    if name in (HISTORIES, MOUSE) or name in OBSERVED_GROUPS:
        _check(sets == set(group['existing_test_sets']), 'unreviewed selection')
    if name == MOUSE:
        _current(read(root, 'tests/fixtures/frame_capture.S') == proof['inputs']['frame_fixture'],
                 'changed renderer fixture')
    _current(selection(plan, group, sets) == proof['selection_sha256'], 'changed selection or profile')
    for key, tests in selections.items():
        selected = {arg.partition('::')[0] for test in tests for arg in plan['test_sets'][test]['argv']
                    if arg.startswith('tests/')}
        _check(selected == proof['runs'][key]['files'].keys(), f'different selected sources {key}')
    for path, pin in proof['test_hashes'].items():
        _current(read(root, path) == pin, f'changed {path}')


FALLBACK = 'dosbox-fallback-rehearsal'
FALLBACK_REVIEW = '633cc7d06daf34a103c2242f158e0077479bdbd71f3456ae9e27cd8905645feb'


def campaign_selection(plan, declaration):
    """Bind the full selector arguments, inherited inputs and acceptance criteria."""
    contract = dict(minimum_acceptance=declaration['accept'], source_paths=[])
    chosen = declaration['existing_test_sets']
    return digest(dict(groups=declaration['groups'], profile=selection(plan, contract, chosen)))


def check_fallback(inventory, verified, *, declaration=None, plan=None):
    """Require the same locally reviewed clients, checkpoints, display and trace."""
    try:
        item, = [c for c in inventory['required_campaigns'] if c.get('id') == FALLBACK]
        review = item['review']
        _check(review['format'] == 'fdisbull-local-fallback-review-1'
               and review['scope'] == 'local-explicit-dosbox-fallback'
               and review['decision'] == 'qualified' and review['independent'] is True
               and review['note'].strip() and review['differences'].strip()
               and _hash(review['plan_commit'], 40), 'missing fallback decision')
        _check(inventory['default_backend'] == 'dosbox'
               and inventory['retained_fallback_backends'] == ['dosbox', 'dosbox-qemu']
               and inventory['policy']['automatic_runtime_fallback'] is False
               and inventory['policy']['dosbox_retirement_allowed'] is False, 'changed fallback policy')
        if plan is not None:
            _check(declaration['review_sha256'] == digest(review), 'different fallback plan review')
            _check(len(declaration['existing_test_sets']) == len(set(declaration['existing_test_sets']))
                   and set(declaration['existing_test_sets']) == review['selections'].keys(),
                   'incomplete fallback selection')
            _current(campaign_selection(plan, declaration) == review['selection_sha256'],
                     'changed fallback profile or acceptance criteria')
        proofs = inventory['surface_reviews']
        selected = review['selections']
        _check(review['dependencies'].keys() == {CHECKPOINT, CONSUMERS, DISPLAY, TRACE}
               and len(selected) == len({v['junit_sha256'] for v in selected.values()}) == 11,
               'incomplete fallback records')
        for group, pin in review['dependencies'].items():
            _current(GROUPS[group].keys() <= verified and digest(proofs[group]) == pin,
                     f'changed fallback dependency {group}')
        clients = proofs[CONSUMERS]
        _check(review['source_commit'] == clients['source_commit']
               and review['previous_bridge'] == digest(clients['prior_attempts']['strict-bridge'])
               and review['previous_screen'] == digest(clients['prior_attempts']['reference']),
               'changed installation or missing prior failure')
        for name, link in selected.items():
            if name == 'core-paired':
                run = review['core']['run']
                _run_result('paired-core', name, run, clients['test_hashes'])
                _check(run['build'] == review['source_commit'][:8] and run['group_gone'] is run['leader_reaped'] is True
                       and run['dosbox'] == clients['inputs']['stable'] and run['qemu'] == clients['inputs']['qemu'],
                       'different paired core setup')
            else:
                _check(link['group'] in review['dependencies'], 'unreviewed fallback selection')
                run = proofs[link['group']]['runs'][link['run']]
            _check(run['selection'] == name and digest(run) == link['row_sha256']
                   and all(run[k] == link[k] for k in ('passed', 'skipped', 'junit_sha256')),
                   f'different fallback evidence for {name}')
        _check(digest(proofs[DISPLAY]['runs']['legacy']['platform_result']) == review['linux_check_sha256'],
               'changed Linux complement')
        # Keep the distinct stack initialization explicit. The two resident
        # children and both device initialization records agree across engines.
        stack, first, second, *devices = review['core']['cases']
        _check(stack == dict(qemu_initial_stack_word='0000', dosbox_initial_stack_word='a69f')
               and all(row['dosbox_child_status'] == row['qemu-dos_child_status'] == code
                       for row, code in ((first, '2503'), (second, '0003')))
               and len(devices) == 2 and all(v['dosbox-x_serial'] == v['qemu_serial'] and
                                             v['qemu_serial'].startswith('46444253595332') for v in devices),
               'different core or resident continuation')
        com = review['com']
        delivery = clients['observations']['fallback']['delivery']
        _check(com['outcome'] == 'guest_exit' and com['code'] == 37 and com['resident'] is False
               and com['dosbox'] == clients['inputs']['layers'] and com['distinct_receiver'] is True
               and com['closed'] == delivery['owners_ended'] == 4 and com['dispatches'] == delivery['attempts'] == 1
               and com['delivery'] == delivery['dispatch']['delivery'] == 'delivery_unknown'
               and com['guest_consumed'] is delivery['dispatch']['guest_consumed'] is None,
               'changed uncertain dispatch or explicit guest exit')
        _check(digest(review) == FALLBACK_REVIEW, 'changed independent fallback review')
    except StaleReview as error:
        return 'stale', str(error)
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        return 'invalid', str(error)
    return 'current', None


DESQVIEW = 'desqview-task-switching'
DESQVIEW_FILES = {'src/fdisbull/data/desqview-probe.json', 'src/fdisbull/data/FdisbullDesqviewProbe.txt'}
VENDOR_RUNS = {'protected': 'protected-source-native', 'vendor-host': 'vendor-observation-host',
               'scheduler': 'authored-task-native'}
DESQVIEW_RUNS = {**VENDOR_RUNS, 'absence': 'desqview-absence-legacy',
                 'dv': 'desqview-native', 'dvgame': 'desqview-game-native', 'dvdice': 'desqview-dice-native'}
DESQVIEW_ORIGINS = ('dv', 'dvgame', 'dvdice')


def _desqview_results(review):
    inputs, facts, runs = review['inputs'], review['observations'], review['runs']
    _check(runs['absence']['dosbox'] == inputs['stable']
           and inputs['dv'] == 'ab93f28f921ade6e00cb2e80ed2b4981d0f94ad0275131f9a7ac5de0cd8de2cb',
           'different DESQview installation or absence reference')
    _check(set(facts) == {key + suffix for key in DESQVIEW_ORIGINS for suffix in ('', '-src')},
           'incomplete DESQview application observations')
    menus = review['menu_intervals']
    _check(menus.keys() == facts.keys() and all(
        m['taps'] > 0 and 0 <= m['tracked_release'] <= m['interrupted'] <= m['taps']
        and (2 if m['interrupted'] else 1) <= m['windows_max'] <= 8
        and m['deferred'] >= 0 and _hash(m['intervals_sha256']) for m in menus.values()),
        'incomplete menu observations')
    for suffix in ('', '-src'):
        state = facts['dv' + suffix]
        first, pressure = state['transition'], state['relocation']
        for identity in (first, facts['dvgame' + suffix], facts['dvdice' + suffix]):
            _check(identity['image_sha256'] == inputs['dv'] and identity['qemu_sha256'] == inputs['qemu']
                   and identity['qemu_img_sha256'] == inputs['qemu_img']
                   and identity['program_sha256'] == facts['dv']['transition']['program_sha256'],
                   'different DESQview disk, monitor or emulator')
        a, b = first['generations']
        _check(first['imports_match'] is True and first['restored_window_bytes'] == 734
               and type(first['observation_gaps']) is int and first['observation_gaps'] >= 0
               and 0 < first['window_bytes_changed'] <= 734
               and 1 <= first['handle_reused_after_reopens'] <= 5 and 0 <= a < b
               and _hash(first['program_sha256']) and _hash(first['checkpoint_sha256']),
               'missing DESQview window, handle generation or cold receiver')
        _check(pressure['same_task_and_process'] is True and pressure['changed_physical_extents'] == 3
               and pressure['source_bytes_per_observation'] == 364
               and (pressure['pressure_available_ems_pages'], pressure['pressure_total_ems_pages']) == (48, 1963)
               and _hash(pressure['checkpoint_sha256']) and _hash(pressure['relocated_window_sha256'])
               and pressure['checkpoint_sha256'] != first['checkpoint_sha256'],
               'missing physical relocation after EMS pressure')
        for key, app, size in (('dvgame', 'attt', 1736), ('dvdice', 'dice', 504)):
            row = facts[key + suffix]
            _check(row['application_sha256'] == inputs[app] and row['game_verified_code_bytes'] == size
                   and row['imports_match'] is True and row['distinct_retired_tasks'] == 6
                   and _hash(row['prepared_sha256']) and _hash(row['checkpoint_sha256'])
                   and row['prepared_sha256'] == facts[key]['prepared_sha256']
                   and _hash(row['continuation_sha256'])
                   and row['continuation_sha256'] == facts[key]['continuation_sha256'],
                   'missing application identity, task retirement or continuation')
        game, dice = facts['dvgame' + suffix], facts['dvdice' + suffix]
        _check(game['file_reverted'] is True and game['observed'] == 5 and game['midgame_marks'] == 4
               and (game['winner'], game['reset_player'], game['reset_points']) == (1, 2, 1)
               and dice['data_bytes'] == 18 and dice['scores'] == [0, 25, 37]
               and dice['scored_after_consumed_key'] is True and dice['exit_to_shell'] is True,
               'missing game, file or consumed-input recovery')
    failed = review['prior_attempts']['pressure']
    _check(failed['delivery'] == 'unknown' and failed['phase'] == 'keyboard release'
           and failed['passed'] == 1 and failed['reaped'] is True
           and failed['failed_node'] in runs['dv']['nodes']
           and failed['junit_sha256'] != runs['dv']['junit_sha256']
           and _hash(failed['junit_sha256']) and _hash(failed['end_sha256']),
           'missing DESQview pressure failure history')
    menu = review['prior_attempts']['menu']
    _check(menu['guest_consumed'] is None and menu['next_command'] is False and menu['reaped'] is True
           and menu['phase'] == 'menu before checkpoint' and menu['stop'] == 'tracking-budget'
           and menu['dispatches'] == ['not_dispatched', 'qmp_accepted', 'qmp_accepted']
           and menu['failed_node'] in runs['dvgame']['nodes']
           and menu['junit_sha256'] != runs['dvgame']['junit_sha256']
           and _hash(menu['events_sha256']) and _hash(menu['junit_sha256']) and _hash(menu['end_sha256']),
           'missing DESQview menu failure history')
    held = review['prior_attempts']['tracking']
    _check(held['phase'] == 'held Alt under EMS pressure' and held['passed'] == 1
           and held['failed_node'] == failed['failed_node'] and held['reaped'] is True
           and held['guest_consumed'] is None and held['release_sent'] is False
           and held['dispatches'] == ['qmp_accepted'] and held['tracking_stops'] == [6, 6, 5, 6, 5, 6, 4, 6]
           and held['junit_sha256'] not in (failed['junit_sha256'], runs['dv']['junit_sha256'])
           and _hash(held['events_sha256']) and _hash(held['junit_sha256']) and _hash(held['end_sha256']),
           'missing tracking-only Alt deadline history')


def _vendor_record(review, required, mirrored, inputs):
    runs = review['runs']
    expected = {**required, **{k + '-src': required[k] for k in mirrored}}
    _check(runs.keys() == expected.keys()
           and len({r['junit_sha256'] for r in runs.values()}) == len(expected),
           'incomplete or reused vendor receipts')
    builds = review['source_builds']
    _check(digest(builds) == review['packages_sha256']
           and all(_hash(item['source_commit'], 40) and item['source_commit'].startswith(prefix)
                   and _hash(item['source_tree'], 40) and _hash(item['artifacts_sha256'])
                   and item['wheels'].keys() == ROOTS.keys() and all(map(_hash, item['wheels'].values()))
                   for prefix, item in builds.items()), 'missing vendor package identity')
    primary = builds[review['source_commit'][:8]]
    _check(all(primary[k] == review[k] for k in ('source_commit', 'source_tree', 'wheels', 'artifacts_sha256')),
           'different installed vendor candidate')
    for key, name in expected.items():
        row = runs[key]
        _run_result(key, name, row, review['test_hashes'])
        _check(row['build'] in builds and row['origin'] == ('source' if key.endswith('-src') else 'staged'),
               'wrong import origin for ' + key)
        if key != 'protected':
            source = key.endswith('-src')
            origins = sorted(str(Path(base if source else '') / pkg / '__init__.py')
                             for pkg, base in ROOTS.items())
            selected = {f: review['test_hashes'][f] for f in set(row['files']) | {'tests/conftest.py'}}
            _check(row['import_layer'] == ('source' if source else 'wheel')
                   and row['import_roots'] == origins and row['tests_sha256'] == digest(selected),
                   'different product origin or selected tests for ' + key)
            _check(row['leader_reaped'] is row['group_gone'] is True
                   and row['build'] == review['source_commit'][:8]
                   and all(_hash(row[k]) for k in ('inputs_sha256', 'result_sha256', 'runner_sha256',
                                                    'environment_sha256'))
                   and set(row['inputs']) <= inputs.keys(), 'incomplete vendor cleanup or input identity')
        if 'qemu' in row:
            _check(row['qemu'] == inputs['qemu'], 'different vendor QEMU executable')
    for key in mirrored:
        wheel, source = runs[key], runs[key + '-src']
        _check(all(wheel[k] == source[k] for k in ('nodes', 'inputs', 'imports_sha256', 'files', 'tests_sha256', 'build'))
               and all(_hash(r['properties_sha256']) for r in (wheel, source)),
               'inconsistent source and installed runs for ' + key)


def _vendor_sources(review, declaration, plan, root, fixtures):
    tests = review['test_hashes']
    _check({'tests/conftest.py', 'tests/support/dos_guest_receiver.py', 'tests/support/vendor_receiver.py',
            'tests/support/qemu_child_python.py', 'tests/test_vendor_receiver.py'} <= tests.keys()
           and all(re.fullmatch(r'tests/(?:support/)?[A-Za-z0-9_]+\.py', key) and _hash(pin)
                   for key, pin in tests.items()), 'incomplete vendor test sources')
    _current(module_digest(review['modules'], root) == review['modules_sha256'], 'changed vendor implementation')
    _check(review['native_inputs'].keys() == fixtures, 'incomplete vendor fixtures')
    for path, pin in review['native_inputs'].items():
        package = root / ROOTS['fdisbull'] / 'fdisbull' if root else Path(find_spec('fdisbull').origin).parent
        _current(_file(package, path.removeprefix('src/fdisbull/')) == pin, 'changed ' + path)
    if root is not None:
        for path, pin in tests.items():
            _current(_file(root, path) == pin, 'changed ' + path)
    if plan is None:
        return
    _check(declaration['review_sha256'] == digest(review), 'changed vendor review acceptance')
    chosen = declaration['existing_test_sets']
    _check(len(chosen) == len(set(chosen)) and set(chosen) == {r['selection'] for r in review['runs'].values()},
           'changed vendor selection')
    _current(campaign_selection(plan, declaration) == review['selection_sha256'],
             'changed vendor inputs or acceptance criteria')
    for key, row in review['runs'].items():
        selected = {a.partition('::')[0] for a in plan['test_sets'][row['selection']]['argv'] if a.startswith('tests/')}
        _check(row['files'].keys() == selected, 'incomplete vendor test files for ' + key)


V86_MANAGER = 'qemm-and-protected-v86'
V86_FILES = {'src/fdisbull/dos_guest/process_loader.asm', 'src/fdisbull/data/freedos-runtime-recipe.json',
             'src/fdisbull/data/qpi-probe.json', 'src/fdisbull/data/FdisbullQpiProbe.txt'}
V86_CASES = {
    'qemm': 'qemm-edr-native', 'jem': 'jemmex-native', 'qgame': 'qemm-game-paired',
    'qledger': 'qemm-ledger-native', 'qref': 'qemm-ledger-reference', 'qpair': 'qemm-ledger-paired',
    'jpair': 'jemmex-paired', 'v86': 'v86-manager-recovery-native',
}
V86_RUNS = {**VENDOR_RUNS, **V86_CASES}


def _cold_child(row, exit_code):
    _check(row['exit'] == exit_code and row['imports_match'] is True
           and _hash(row['child_sha256']) and _hash(row['checkpoint_sha256']),
           'missing cold process outcome')


def _v86_services(row, manager, primary):
    _check(row['manager'] == manager and row['entries'] == primary['entries']
           and row['control'] == primary['control'], 'different V86 client or entry')
    for name, code in (('com', 37), ('mz', 42), ('tsr', 37), ('async', 37)):
        entry = row['entries'][name]
        _check(entry['mode'] == 'v86' and entry['paging'] == 'legacy-32'
               and entry['exec_exit'] == code and entry['exec_live_ranges'] == 0 and entry['exec_code_bytes'] > 0
               and _hash(entry['child_sha256']), 'unverified V86 process boundary')
    _check(row['entries']['com'] == row['entries']['async']
           and row['entries']['tsr']['resident_mapping'] == 'v86-resident-allocation-only',
           'missing resident or asynchronous outcome')
    control = row['control']
    _check(control['passes'] == 2 and control['split'] == [2, 5] and control['same_epoch'] is True
           and control['ip'] == 0x101 and _hash(control['child_sha256']), 'incomplete paged read or step')
    first, second = row['ems']
    _check(first['checkpoint_sha256'] != second['checkpoint_sha256'], 'reused EMS checkpoint')
    for stage, cut in enumerate((first, second), 1):
        _cold_child(cut, 42)
        _check(cut['cut'] == stage and cut['page'] == stage % 2 and cut['restored'] == list(range(stage, 5))
               and cut['changed'] == 4 and cut['fresh'] == 8
               and cut['child_sha256'] == primary['ems'][0]['child_sha256']
               and cut['page0'] == '0e58a98c20b0edb743164bae23af8ff3e278c5f495950d8b5269c18acdd4f02b'
               and cut['page1'] == 'aeeb65621e79f8f4252d0bbed20b6ca1386b6656996492134a8bc80c80caefbd',
               'incomplete EMS remap, fresh layer or release')
    _cold_child(row['xms'], 42)
    _cold_child(row['devices'], 42)
    _cold_child(row['game'], 0)
    hma = row['hma']
    result, error = hma['release']
    _check(all(row[k]['child_sha256'] == primary[k]['child_sha256'] for k in ('xms', 'devices', 'hma'))
           and row['devices']['saved_file_cursor'] == 5 and hma['a20'] in ([0, 1, 0], [1, 1, 1])
           and (result == 1 or (hma['a20'][0] == 1 and result == 0 and error == 0x94)),
           'missing device cursor, XMS or A20 recovery')


def _v86_ledger(ledger, reference, comparison):
    variants = {'ordinary', 'queued'}
    if comparison is None:
        variants.update(('ordinary-speaker', 'queued-speaker'))
    _check(ledger.keys() == variants, 'missing V86 ledger variant')
    for name, row in ledger.items():
        _cold_child(row, 42)
        read, frame, clock, closing, original, restored = row['clock_ns']
        _check(row['stream_refused'] is True and row['owners'] == 3 and row['cursor'] == 5
               and row['bios_key'] == '411e' and row['record'] == row['readback']
               and row['green'] == '53c02d7589cd911947546e03c122aa83637720739c6cde6209592454d904df33'
               and row['record'] == '90658f9f0f9fa118f12edb7b227973db83ac7f3ce18d8d16460034622c454bf8'
               and 0 < read < frame <= clock < closing and min(original, restored) > 0,
               'incomplete file, device or owner continuity')
        if not name.endswith('speaker'):
            _check(row['child_sha256'] == reference['source_sha256'], 'different ledger source')
        if comparison is not None:
            _check(row['reference'] == dict(reference, ref=comparison), 'different reference ledger')
        if name.startswith('queued'):
            key = row['pending']
            before, after = key['ring']
            _check(key['fifo'] >= 0 and key['full'] in (0, 1) and key['fifo'] + key['full'] > 0
                   and key['makes'] == 2 and key['stale_release_refused'] is True
                   and before in range(0x1e, 0x3d, 2) and after == (0x1e if before == 0x3c else before + 2)
                   and key['red'] == '801c16cf5a8e5045a1b8f357b11226696e21e720feaf98e42291db3b5e169259'
                   and 0 < key['saved_ns'] < read,
                   'missing pending key or BIOS ring movement')
        if name.endswith('speaker'):
            notes = row['speaker']
            expected = [1193, 2386] if name.startswith('queued') else [1193, 1193, 2386]
            _check(row['fresh_window'] is True and [n['divisor'] for n in notes] == expected
                   and all(_hash(n['pcm_sha256']) and n['frames'] >= 4800
                           and type(n['hz']) in (int, float) and 0 < n['hz'] <= 16000
                           and abs(n['hz'] * n['divisor'] / 1193182 - 1) <= 0.03 for n in notes)
                   and all(a['frames'] + 4800 <= b['frames'] and a['ns'] < b['ns']
                           for a, b in zip(notes, notes[1:])), 'missing speaker continuation')


def _v86_results(review):
    inputs, facts, runs = review['inputs'], review['observations'], review['runs']
    _check(inputs['qemm'] == '260f118658e7be83d8a4c58a48afdba408a89e8755a992effdc0aeb08c77febe'
           and inputs['jemmex'] == '4b3046802518739652e0d90b92bbe240ac58870c572e3db9f6bbb94cc7d10ec2'
           and {'tests/support/ems_window.py', 'tests/support/qemm_io.py', 'tests/support/qemm_ledger.py',
                'tests/support/dos_memory_services.py', 'tests/support/ledger_audio.py'} <= review['test_hashes'].keys(),
           'changed memory manager or missing service clients')
    _check(facts.keys() == {key + suffix for key in V86_CASES for suffix in ('', '-src')},
           'missing V86 origin')
    failure = review['prior_attempts']['qpi']
    _check(failure['stage'] == 'reporting after checkpoint restore'
           and failure['failed_node'] in runs['qemm-src']['nodes'] and failure['reaped'] is True
           and failure['reported_pages'] == 272 and _hash(failure['end_sha256'])
           and _hash(failure['junit_sha256']) and failure['junit_sha256'] != runs['qemm-src']['junit_sha256'],
           'missing QPI reporting failure')
    canonical = facts['qemm']['service']
    reference = facts['qref']['reference']
    _check(reference['ref'] == 'stable' and _hash(reference['record_sha256']), 'missing reference ledger')
    for suffix in ('', '-src'):
        def result(key):
            return facts[key + suffix]

        for kind, labels, boot, driver, config in (
                ('qemm', ('qemm', 'qgame', 'qledger', 'qpair', 'v86'), 'qemm',
                 '47d53260c3034534c6a6c5fbbde86af38391af1ab2c1874e769e61dd74feff60',
                 'a4465f796267d1219f085440887b6aeea9311eddedd20319e87c8eb5a4abe839'),
                ('jemmex', ('jem', 'jpair', 'v86'), 'boot', inputs['jemmex'],
                 'e9bfb3dc28288808d1cfbb0d21eab9ec4c6d1a9a1ec943706a199dae92b62c56')):
            for key in labels:
                disk = result(key)[kind]
                _check(disk['boot_sha256'] == inputs[boot] and disk['driver_sha256'] == driver
                       and disk['configuration_sha256'] == config and _hash(disk['prepared_sha256'])
                       and disk['prepared_count'] == runs[key + suffix]['passed'] - int(key == 'qemm'),
                       'missing V86 disk identity')
        for key, ref in (('qref', 'stable'), ('qpair', 'stable'), ('qgame', 'layers'), ('jpair', 'layers')):
            _check(runs[key + suffix]['dosbox'] == inputs[ref], 'wrong DOSBox-X ledger or game profile')
        qpi = result('qemm')['service']['qpi']
        _check(qpi['version'] == '9.00' and qpi['pages'] == 272
               and qpi['qpi_renewed_epoch'] > qpi['qpi_before_epoch']
               and all(_hash(qpi[k]) for k in ('qpi_sha256', 'qpi_reobserved_sha256',
                                                'checkpoint_sha256', 'process_checkpoint')),
               'missing QPI observations or stale epoch')
        for key, manager, pair in (('qemm', 'QEMM', 'qgame'), ('jem', 'JemmEx', 'jpair')):
            service = result(key)['service']
            _v86_services(service, manager, canonical)
            game = result(pair)['game']
            _cold_child(game, 0)
            _check(game['matched'] == 7 and game['dosbox_sha256'] == inputs['layers']
                   and game['freedos_sha256'] == inputs['boot']
                   and game['child_sha256'] == inputs['attt'] == service['game']['child_sha256']
                   and _hash(game['winning_screen_sha256']) and _hash(game['three_runtime_observations_sha256'])
                   and game['winning_screen_sha256'] == service['game']['winning_screen_sha256']
                   and game['three_runtime_observations_sha256'] == facts['qgame']['game']['three_runtime_observations_sha256'],
                   'missing V86 game, text or continuation agreement')
        _check(result('qref')['reference'] == reference, 'changed reference ledger result')
        for key, ref in (('qledger', None), ('jem', None), ('qpair', 'stable'), ('jpair', 'layers')):
            _v86_ledger(result(key)['ledger'], reference, ref)
        switch = result('v86')['switch']
        _check(Counter(s['role'] for s in switch['servers']) == {'reader': 2, 'writer': 2}
               and all(type(s['modules']) is int and s['modules'] > 0
                       and _hash(s['imports_sha256']) and _hash(s['stderr_sha256'])
                       for s in switch['servers']), 'missing fresh V86 servers')
        for role in ('writer', 'reader'):
            origins = {(s['modules'], s['imports_sha256']) for s in switch['servers'] if s['role'] == role}
            installed = {(s['modules'], s['imports_sha256']) for s in facts['v86']['switch']['servers']
                         if s['role'] == role}
            _check(origins == installed and len(origins) == 1, 'inconsistent V86 server imports')
        _check(switch['directions'].keys() == {'qemm', 'jemmex'}, 'missing foreign manager direction')
        for row in switch['directions'].values():
            _check(row['refused'] is True and row['ended'] == 3 and row['exit'] == 37
                   and row['child_sha256'] == canonical['entries']['com']['child_sha256']
                   and _hash(row['checkpoint_sha256']) and _hash(row['selected_profile_sha256'])
                   and _hash(row['other_profile_sha256']) and row['selected_profile_sha256'] != row['other_profile_sha256'],
                   'missing foreign manager refusal, cleanup or matching restore')


VENDOR_REVIEWS = {
    V86_MANAGER: ('edr-qemm-900-freedos-jemmex-noram',
                  '958ac70dab76caa1502fafe14ce4968cc66e05237dd91bc5caaffe3408ce99bf',
                  V86_RUNS, V86_CASES, V86_FILES, _v86_results),
    DESQVIEW: ('desqview-2.8-32mib',
               '28e693cb3ec922f39db231ddafa1705c976e00cfcd961b6adbb7ba03c05f50fb',
               DESQVIEW_RUNS, DESQVIEW_ORIGINS, DESQVIEW_FILES, _desqview_results),
}


def check_vendor(inventory, verified, name, *, root=None, declaration=None, plan=None):
    """Validate the independently reviewed installation and both Python origins."""
    try:
        scope, accepted, required, mirrored, files, check_results = VENDOR_REVIEWS[name]
        item, = [c for c in inventory['required_campaigns'] if c.get('id') == name]
        review = item['review']
        _check(review['format'] == 'fdisbull-vendor-campaign-1' and review['scope'] == scope
               and review['decision'] == 'qualified' and review['independent'] is True
               and review['note'].strip() and review['differences'].strip()
               and _hash(review['plan_commit'], 40), 'missing vendor decision')
        inputs = review['inputs']
        _check({'qemu', 'firmware', 'boot', 'qemu_img', 'mcopy', 'nasm', 'layers', 'stable'} <= inputs.keys()
               and all(map(_hash, inputs.values())) and inputs['layers'] != inputs['stable'],
               'incomplete vendor runtime inputs')
        prior = inventory['surface_reviews'][CHECKPOINT]
        _current(GROUPS[CHECKPOINT].keys() <= verified
                 and review['dependencies'] == {CHECKPOINT: digest(prior)}, 'changed protected checkpoint review')
        for key in ('qemu', 'qemu_img', 'firmware', 'boot', 'mcopy', 'nasm'):
            _check(inputs[key] == prior['inputs'][key], 'different vendor input ' + key)
        protected = review['runs']['protected']
        _check(protected['reviewed_sha256'] == digest(prior['runs']['protected'])
               and all(protected[k] == v for k, v in prior['runs']['protected'].items()),
               'different protected source evidence')
        _vendor_record(review, required, mirrored, inputs)
        check_results(review)
        _vendor_sources(review, declaration, plan, root, files)
        submitted = {k: v for k, v in review.items() if k not in
                     ('decision', 'independent', 'observations_sha256')}
        _check(digest(submitted) == review['observations_sha256'], 'different vendor observations submitted')
        _check(digest(review) == accepted, 'changed independent vendor decision')
    except StaleReview as error:
        return 'stale', str(error)
    except (AttributeError, ImportError, KeyError, OSError, OverflowError, TypeError, ValueError) as error:
        return 'invalid', str(error)
    return 'current', None


_PROFILE_RUNS = {
    CORE: {
        'asm-host': 'helper-assembly-host',
        'async': 'dos-async-controls-native',
        'byte': 'dos-byte-watch-native',
        'calllayers': 'public-call-paired',
        'callstable': 'public-call-paired',
        'control-host': 'dos-control-host',
        'core-paired': 'core-paired',
        'corelegacy': 'core-legacy',
        'counted': 'counted-step-owned',
        'ctll': 'dos-control-paired-native',
        'ctls': 'dos-control-paired-native',
        'diagl': 'diagnostic-client-paired',
        'diagnostic-host': 'diagnostic-client-host',
        'diags': 'diagnostic-client-paired',
        'edit': 'guarded-machine-edits-native',
        'int': 'dos-interrupt-native',
        'inventory-host': 'inventory-and-public-host',
        'legacyid': 'legacy-process-identity',
        'loop': 'dos-loop-native',
        'loopref': 'dos-loop-paired',
        'once': 'dos-once-native',
        'points': 'dos-project-points-native',
        'pointsref': 'dos-project-points-paired',
        'reg': 'dos-register-view-native',
        'shutdown-host': 'shutdown-client-host',
        'shutdownl': 'shutdown-client-paired',
        'shutdowns': 'shutdown-client-paired',
        'single': 'core-control-paired-native',
        'source-guards-host': 'guarded-edits-and-source-host',
        'steplegacy': 'public-step-legacy',
        'stopack': 'debug-stop-native',
        'tracking': 'tracking-lifetime-paired',
    },
    HARDWARE: {'memsvc': 'memory-services-native', 'msdos': 'msdos622-native'},
}


_COUNTED_RECEIPTS = {
    'pending_sha256': '441e03cc3fc8f8338c3eaf659186ee71f332db756b1e4725c9d26bfa2c3e3643',
    'approval_sha256': '1f98b62f0329e80a379725160f6cc7503ba33ba7c760d12d978024783d19d90a',
    'controller_sha256': 'bf33ff32bae59dc63043b1721749899871beeb35ae182dc8fc997e2b43582259',
    'controller_check_sha256': 'b13e62b3b02d40eac00215442281842ca0c9e2c5b39569c515de77baa752fce8',
}
_COUNTED_NODES = 'ca2ff81c8ee0744130d2cf680f9e3116eee3a4f3d3b1f6ea1b4e047bb98a5a7e'
_COUNTED_PRODUCER = '5e1b501e61c1110d63713deffabad38db6d6f4857a7f9d29e9f9d0e9eeccecdc'


def _check_counted(run, facts, inputs):
    """A completed ordinary prefix and a terminal user stop have different meanings."""
    _check(run['source_commit'] == 'd789393a18b3e31cdb8f82bffdba00a65e5d2f00'
           and run['origin'] == 'linux-arm64-export' and run['qemu'] == inputs['linux_qemu'] == _COUNTED_PRODUCER
           and run['nodes_sha256'] == _COUNTED_NODES
           and run['junit_sha256'] == '754b427b065527f7a0181d686cc0461f842cd1b5646d9c07af8e2b63617dd029'
           and run['events_sha256'] == 'b21d1752b7c9aae50e03739aa971e5b1b5ff00017675b9bd4d2368d633bac5b4'
           and inputs['linux_qemu'] != inputs['qemu'] and run['passed'] == facts['reaped'] == 5
           and facts['logs'] == 10 and facts['records'] == 33 and facts['mappings'] == 66
           and facts['admitted_source_files'] == 162 and facts['source_entries'] == 8198,
           'unverified counted-step producer or ownership')
    _check(facts['machine']['cpu_model'] == '486' and facts['machine']['cpus'] == 1
           and facts['machine']['memory_mib'] == 32 and facts['machine']['boot_device'] == 'floppy'
           and facts['controller_commit'] == 'ca4449ca31695f76c26e5908da0de8ab1532271d'
           and all(facts[k] == v for k, v in _COUNTED_RECEIPTS.items()) and _hash(facts['records_sha256'])
           and digest(facts['worker_limits']) == '75cac50cfbbb22075bd1e7f0cacde5b2d0e8a49de7510680fe8342c185555c8b',
           'incomplete counted-step review')
    expected = [('step', 3, 3)] * 3 + [('breakpoint', 2, 1), ('watchpoint', 1, 0)]
    _check(len(facts['cases']) == len(expected), 'missing counted-step case')
    for case, (outcome, dispatches, ordinary) in zip(facts['cases'], expected):
        _check(case['terminal'] == outcome and case['dispatches'] == dispatches and case['ordinary'] == ordinary
               and case['pcs'] == ['0x7c32', '0x7c33', '0x7c2e'][:dispatches]
               and case['complete'] is (ordinary == 3), 'changed counted-step outcome')


def _control_results(runs, facts, inputs):
    _check_counted(runs['counted'], facts['counted'], inputs)
    _check(runs['inventory-host']['selection'] == 'inventory-and-public-host'
           and runs['source-guards-host']['selection'] == 'guarded-edits-and-source-host'
           and sum(runs['source-guards-host']['subtests'].values()) == 44, 'missing host checks')
    _check(inputs['layers'] != inputs['stable'], 'missing second comparison build')
    for labels in (('ctll', 'ctls'), ('diagl', 'diags'), ('shutdownl', 'shutdowns'), ('calllayers', 'callstable')):
        first, second = (runs[label] for label in labels)
        _check((first['dosbox'], second['dosbox']) == (inputs['layers'], inputs['stable'])
               and first['selection'] == second['selection'] and first['nodes'] == second['nodes'],
               'different paired controls')
    edits, = facts['edit']
    _check(edits['counter_hex'] == '0700,2900,0700' and edits['stale_refusals'] == '4'
           and edits['reopened_reports'] == '3' and edits['owner_returncode'] == '0', 'machine edits unverified')
    _check(len(facts['stopack']) == 3 and all(r['guest_exit'] == '37' and r['initial_event_count'] == '1'
           for r in facts['stopack']), 'initial stop mismatch')
    for ref in ('diagl', 'diags'):
        _check(any(q.get('retained_records') == '1024' for q in facts[ref])
               and any(q.get('qemu_gdt_source_offset') == q.get('dosbox_gdt_source_offset') == '360'
                       for q in facts[ref]), 'diagnostic records or source mismatch')


def _hardware_results(runs, facts, inputs):
    _check(runs['memsvc']['selection'] == 'memory-services-native'
           and runs['msdos']['selection'] == 'msdos622-native'
           and len({inputs[k] for k in ('boot', 'dos622', 'himem', 'himemx', 'jemmex', 'emm386')}) == 6,
           'different memory manager profiles required')
    xms, page1, page0 = facts['msdos']
    _check(xms['dos_version'] == '6.22' and xms['xms_version'] == '0x300' and xms['guest_return_codes'] == '42,42'
           and all(q['owners_reaped'] == '3' and q['disk_sha256'] == inputs['dos622']
                   and q['himem_sha256'] == inputs['himem'] and q['emm386_sha256'] == inputs['emm386']
                   and q['qemu_sha256'] == inputs['qemu'] for q in facts['msdos']),
           'unverified MS-DOS driver tuple')
    _check(page1['checkpoint_stage'] == '1' and page0['checkpoint_stage'] == '2'
           and all(q['released_stage'] == q['returned_pages'] == '4' and q['ems_frame'] == '0xd8000'
                   for q in (page1, page0)) and page1['checkpoint_sha256'] != page0['checkpoint_sha256']
           and page1['page1_sha256'] != page1['page0_sha256']
           and all(page1[k] == page0[k] for k in ('page1_sha256', 'page0_sha256', 'client_sha256')),
           'incomplete EMS window recovery')
    services = facts['memsvc']
    _check({q['ems_checkpoint_page'] for q in services if q.get('ems_release_stage') == '4'} == {'0', '1'}
           and {q['cold_observations'] for q in services if q.get('bios_query_sequence') == '10001110'} == {'4', '7'}
           and {q.get('xms_gate_sequence') for q in services if 'xms_checkpoint_stage' in q} == {'1001100', '10011100'},
           'incomplete FreeDOS manager or A20 observations')


def _profile_proof(name, proof, named, root, plan, read):
    """Validate each independently reviewed selection, including its carried evidence."""
    methods = PROFILE_METHODS[name]
    review = proof['review']
    _check(proof['format'] == 'fdisbull-dos-profile-review-1' and proof['scope'] == PROFILE_SCOPES[name]
           and review['scope'] == proof['scope'] and review['decision'] == 'qualified'
           and review['independent'] is True and review['note'].strip() and proof['differences'].strip()
           and _hash(proof['source_commit'], 40) and _hash(proof['source_tree'], 40)
           and digest({k: v for k, v in proof.items() if k != 'review'}) == review['observations_sha256'],
           'incomplete profile decision')
    _check(digest(proof) == DECISIONS[name], 'changed independent profile decision')
    _current(_decisions() == DECISIONS and (root is None or _decisions(root) == DECISIONS),
             'changed profile decision registry')
    _check(proof['contracts'].keys() == methods.keys(), 'incomplete operation contracts')
    for key, route in methods.items():
        row, item = named[key], proof['contracts'][key]
        _check(contract(row) == item['row_sha256'] and item['disposition'].strip()
               and row['slice'] == ('core' if name == CORE else 'qualification'), 'different contract ' + key)
        if key in CORE_PUBLIC:
            _check(row['operation'] == route and row['method'] == key, 'wrong public route ' + key)
        elif key in CORE_RPC:
            _check(row['method'] == key and 'operation' not in row
                   and row['native_route'].startswith(f"QemuDOSProcessSession.call('{key}')"), 'wrong RPC ' + key)
        else:
            _check(row['id'] == key and 'operation' not in row, 'wrong extra surface ' + key)
    runs, links = proof['runs'], proof['links']
    facts, tests, inputs = proof['observations'], proof['test_hashes'], proof['inputs']
    _check(facts.keys() == runs.keys() and all(map(_hash, inputs.values()))
           and len(runs) == len({r['junit_sha256'] for r in runs.values()}), 'incomplete profile evidence')
    builds = proof['source_builds']
    primary = proof['source_commit'][:8]
    _check(builds.keys() == {primary, *(r['build'] for r in runs.values() if r['origin'] == 'staged')}
           and digest(builds) == proof['packages_sha256']
           and all(builds[primary][k] == proof[k] for k in ('source_commit', 'source_tree', 'artifacts_sha256', 'wheels'))
           and all(item['source_commit'].startswith(prefix) and _hash(item['source_commit'], 40)
                   and _hash(item['source_tree'], 40) and _hash(item['artifacts_sha256'])
                   and item['wheels'].keys() == ROOTS.keys() and all(map(_hash, item['wheels'].values()))
                   for prefix, item in builds.items()), 'incomplete profile builds')
    selections = set()
    _check(runs.keys() == _PROFILE_RUNS[name].keys(), 'incomplete direct selections')
    for label, run in runs.items():
        _run_result(label, _PROFILE_RUNS[name][label], run, tests)
        _check(run['observations_sha256'] == digest(facts[label]), 'different observation ' + label)
        if label != 'counted':
            _check(run['leader_reaped'] and run['group_gone'] and run['origin'] == 'staged'
                   and run['import_layer'] == 'wheel' and run['build'] in proof['source_builds']
                   and digest({k: inputs[k] for k in run['inputs']}) == run['runtime_sha256'],
                   'unverified staged run ' + label)
        selections.add(run['selection'])
    # These rows retain their own original build and report identities. The
    # combined review pins the full module and test closure again, including
    # the selectors supplied by an earlier implementation.
    _check(links.keys() == proof['dependencies'].keys(), 'missing supplying decision')
    carried = set()
    for owner, rows in links.items():
        _check(_hash(proof['dependencies'][owner]) and rows, 'missing supplying review ' + owner)
        for label, row in rows.items():
            _check(row['passed'] > 0 and row['selection'] not in selections
                   and all(_hash(row[k]) for k in ('run_sha256', 'junit_sha256', 'events_sha256', 'nodes_sha256',
                                                   'imports_sha256', 'test_closure_sha256'))
                   and row['files'].keys() <= set(row['test_files']) <= tests.keys()
                   and row['test_closure_sha256'] == digest({k: tests[k] for k in row['test_files']})
                   and sum(row['files'].values()) == row['passed'],
                   'invalid carried evidence ' + label)
            carried.add(row['selection'])
    if name == CORE:
        _control_results(runs, facts, inputs)
    else:
        _hardware_results(runs, facts, inputs)
    if plan is not None:
        owner, = [g for g in plan['work_groups'] if g['id'] == name]
        _check(owner['qualification'] == 'qualified' and owner['review_sha256'] == digest(proof)
               and len(owner['surface_ids']) == len(methods) and set(owner['surface_ids']) == methods.keys(),
               'changed plan decision')
        chosen = owner['existing_test_sets']
        _check(len(chosen) == len(set(chosen)) and set(chosen) == selections | carried, 'changed profile selections')
        _current(selection(plan, owner, chosen) == proof['selection_sha256'], 'changed selected arguments or profiles')
        records = [*runs.values(), *(r for linked in links.values() for r in linked.values())]
        for run in records:
            args = plan['test_sets'][run['selection']]['argv']
            _check(run['files'].keys() == {a.partition('::')[0] for a in args if a.startswith('tests/')},
                   'changed selection files for ' + run['selection'])
        for path, expected in tests.items():
            _current(read(root, path) == expected, 'changed ' + path)
    for path, expected in proof['native_inputs'].items():
        if root is not None:
            _current(read(root, path) == expected, 'changed ' + path)
        elif path.startswith('src/fdisbull/'):
            package = Path(find_spec('fdisbull').origin).parent
            _current(read(package, path.removeprefix('src/fdisbull/')) == expected, 'changed ' + path)


def check_surfaces(inventory, *, root=None, plan=None):
    """Return explicitly covered IDs only. Any inconsistent set stays open."""
    rows = [r for key in ('public_methods', 'rpc_methods', 'extra_surfaces') for r in inventory[key]]
    named = {row.get('method', row.get('id')): row for row in rows}
    claimed = {k for k, row in named.items() if row.get('qualification') == 'qualified'}
    errors, stale, verified = [], {}, set()
    if inventory.get('format') == 'fdisbull-dosbox-qemu-migration-inventory-1':
        counts = Counter(c.get('id') for c in inventory.get('required_campaigns', ()))
        if counts != Counter(REQUIRED_CAMPAIGNS):
            errors.append('campaign inventory must list each required campaign exactly once')
    reviews = inventory.get('surface_reviews', {})
    groups = {} if plan is None else {g['id']: g for g in plan['work_groups']}
    if len(rows) != len(named):
        return verified, ['duplicate surface identifier'], stale
    if type(reviews) is not dict:
        return verified, ['invalid surface review table'], stale
    known = {name for methods in GROUPS.values() for name in methods}
    if reviews.keys() - GROUPS.keys() or claimed - known:
        errors.append('unknown or missing surface review')
    if plan is not None:
        declared = {k for k, g in groups.items() if g.get('qualification') == 'qualified'}
        if declared != reviews.keys():
            errors.append('surface review differs between inventory and plan')
        if plan.get('policy', {}).get('qualified_surfaces_added', len(claimed)) != len(claimed):
            errors.append('surface review count differs from inventory')
    public = {row.get('method') for row in inventory['public_methods']}
    extras = {row.get('id') for row in inventory['extra_surfaces']}
    rpc = {row.get('method') for row in inventory['rpc_methods']}
    # Several decisions use the same source. Read its bytes once per report.
    # Resolve origins on every check and retain nothing for the next request.
    read = cache(_file)
    for group, methods in GROUPS.items():
        if group not in reviews and not claimed.intersection(methods):
            continue
        try:
            if group in PROFILE_METHODS:
                if group == CORE:
                    _check(CORE_PUBLIC.keys() <= public and CORE_RPC <= rpc
                           and 'static-analysis-and-artifacts' in extras, 'wrong core operation kind')
                else:
                    _check(methods.keys() <= extras, 'wrong hardware operation kind')
            elif group == WORKSPACE:
                _check(methods.keys() <= extras, 'workspace reviews require native-only file rows')
            elif group in OBSERVED_GROUPS:
                _check(methods.keys() & rpc == methods.keys() & OBSERVED_RPC
                       and methods.keys() & extras == methods.keys() & OBSERVED_NATIVE
                       and methods.keys() - rpc - extras <= public, 'changed operation kind')
            elif group == MOUSE:
                _check(methods.keys() & rpc == {'input.mouse.click'}
                       and methods.keys() - rpc <= public, 'wrong coordinate RPC or public method')
            else:
                _check(methods.keys() <= public, 'reviewed operations must be public methods')
            proof = reviews[group]
            pin = digest(proof)
            _check(claimed >= methods.keys() and all(
                named[n].get('review_sha256') == pin for n in methods), 'surface review mismatch')
            if group in PROFILE_METHODS:
                _profile_proof(group, proof, named, root, plan, read)
            else:
                _proof(group, proof, named)
            if group in (DOS_SOURCE, LAYER_CONTROL):
                submitted = {k: v for k, v in proof.items() if k != 'review'}
                _check(proof['scope'] == proof['review']['scope']
                       and digest(submitted) == proof['review']['observations_sha256'],
                       'different linked observations submitted for review')
                _linked_runs(group, proof)
            if plan is not None and group not in PROFILE_METHODS:
                owner = groups[group]
                _check(owner.get('qualification') == 'qualified' and owner.get('review_sha256') == pin,
                       'work plan review mismatch')
                _source(plan, owner, root, proof, read)
            _current(module_digest(proof['modules'], root, read=read) == proof['modules_sha256'],
                     'changed implementation')
            if group in (BLOCKS, DISPLAY, CONSUMERS, DOS_SOURCE, LAYER_CONTROL) and root is None:
                parent = Path(find_spec('fdisbull').origin).parent
                fixtures = {BLOCKS: BLOCK_FIXTURES, DISPLAY: DISPLAY_FIXTURES, CONSUMERS: CONSUMER_FILES,
                            DOS_SOURCE: DOS_SOURCE_FILES, LAYER_CONTROL: LAYER_CONTROL_FILES}[group]
                _check(proof['native_inputs'].keys() == fixtures, 'incomplete packaged fixtures')
                for path in fixtures:
                    if path.startswith('src/fdisbull/'):
                        _current(read(parent, path.removeprefix('src/fdisbull/')) == proof['native_inputs'][path],
                                 f'changed {path}')
            _check(pin == _REVIEWED[group], 'changed independent review')
            verified.update(methods)
        except StaleReview as error:
            stale[group] = str(error)
        except (AttributeError, ImportError, KeyError, OSError, TypeError, ValueError) as error:
            errors.append(f'{group}: invalid review ({error})')
    return verified, errors, stale
