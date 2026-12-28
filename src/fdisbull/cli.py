"""One-shot JSON CLI and line-oriented agent protocol over stdin/stdout."""

import argparse
import json
from pathlib import Path
import sqlite3
import sys
from . import __version__
from .output_limits import (
    OutputPolicy,
    current_output_policy,
    output_policy_context,
    validate_request_id,
)

AGENT_SKILL_GUIDES = {
    "SKILL.md": "Investigation method and evidence limits",
    "references/contradiction-recovery.md": "Counterexamples and repair checks",
    "references/next-steps.md": "Choose probes and recovery steps",
    "references/analysis-types.md": "Types and file or runtime addresses",
    "references/scenes.md": "Scene recognition and named actions",
    "references/methodology.md": "Evidence plans and causal tests",
    "references/runtime-navigation.md": "Movement, policy and projections",
    "references/sweding.md": "Equivalent behavior across backends",
    "references/reconstruction.md": "Source, UIL and target acceptance",
    "references/proofs.md": "Bounded Z3 proofs and assumptions",
    "references/workflows.md": "Analysis, media and UIL commands",
    "references/analysis-approach.md": "Choose analysis by cost and value",
    "references/udl-uil-udc.md": "Replay and DOS, AGI or Zork backends",
    "references/common-uil.md": "Typed UIL, native modules and packages",
    "references/recovery-research.md": "Reuse research and compare findings",
    "references/simulation-experiments.md": "Predict and test hidden game rules",
    "references/code-cues.md": "Recognise x86 records, loops and flags",
    "references/semantic-contracts.md": "Intent facts, effects, timing, projection losses",
    "references/media-modules.md": "Media APIs and bounded missing-reader extensions",
    "references/wad-media.md": "WAD lumps, palette, textures, bounded export",
    "references/file-formats.md": "SQLite header catalog, bounded video framing",
    "references/kint6-sherlock7.md": "KINT 6 and Sherlock 7 profiles",
    "references/scene-recovery.md": "UIL scene elements, source dependencies, residuals",
    "references/source-and-concepts.md": "Pinned sources and concepts",
    "references/formats-and-media.md": "Container formats and media capture",
    "references/agi-scenes.md": "AGI resources, typed references, unqualified IR",
    "references/binary-claim-verification.md": "Verify original behavior and writers",
    "references/task-framing.md": "Task scope, reports and handoffs",
    "references/dos-drivers-and-qemm.md": "DOS drivers, mixed LE, QEMM profiles",
    "references/dos-qemu-migration.md": "QEMU DOS execution, gates, DOSBox fallback",
    "references/dos-qemu-input-display.md": "QEMU scheduled input, retrace, display",
    "references/dos-file-layers.md": "FreeDOS files and checkpoints",
    "references/chip8-qemu.md": "CHIP-8 QEMU profiles and source-bound checkpoints",
    "references/desqview-and-memory-search.md": "DESQview and guarded memory searches",
    "references/execution-event-search.md": "Events and instruction predicates",
    "references/block-orchestration.md": "Pinned block ABI, placement, typed fixups",
    "references/friction-to-feature.md": "Turn reproducible QA issues into proposals",
}
AGENT_SKILL_RESOURCES = tuple(AGENT_SKILL_GUIDES)
DEFAULT_AGENT_SKILL = "fdisbull-investigate"
AGENT_SKILL_GUIDES_FDISBULL = {
    "SKILL.md": "Router: pick the child skill and load only its entrypoint plus needed reference",
}
AGENT_SKILLS = {
    "fdisbull": {
        "purpose": "Route to the correct child skill without loading unrelated guidance",
        "guides": AGENT_SKILL_GUIDES_FDISBULL,
    },
    DEFAULT_AGENT_SKILL: {
        "purpose": "Investigate programs, qualify evidence and recover game behavior",
        "guides": AGENT_SKILL_GUIDES,
    },
    "write-gamefaqs-guide": {
        "purpose": "Write a reversing-first game review covering mechanics, discoveries, routes, formats and engine reuse",
        "guides": {
            "SKILL.md": "Start here: scope, evidence and workflow for a readable game guide",
            "references/evidence-and-provenance.md": "Distinguish recovered facts, observations, external sources and unknowns",
            "references/guide-structure.md": "Organize routes, reference sections, navigation, spoilers and text exports",
            "references/technical-mechanics.md": "Explain algorithms, numeric semantics and worked examples with evidence",
            "references/routes-and-discoveries.md": "Cover unused code, bugs, cheats, alternate routes, speedrun rules and completion goals",
            "references/formats-and-engine-reuse.md": "Specify recovered files and media; qualify interpreters and cross-game reuse",
            "references/engine-source-examples.md": "External engine/layout examples: read only when the information policy permits game facts",
            "references/source-examples.md": "External guide examples and rationale: check the information policy before reading",
        },
    },
}

METHODS = {
    "debug-step": "Step into or qualified single over. QEMU counts observed stops. run,[count,mode,timeout_ms]",
    "debug-spectator": "Watch Windows or paused QEMU DOS. Keep viewer_url private. run,[enabled,preview,timeout_ms]",
    "debug-spectator-frame": "Refresh the Windows viewer or the explicitly enabled stopped QEMU DOS viewer. run,[timeout_ms]",
    "debug-agi-scene-observe": "Read coherent stopped AGI actor state and native observation journal; run,[timeout_ms]",
    "debug-agi-reply": "Answer a pending AGI request. run,ticket,accepted,[text,number,snapshot_hex,guest_save_artifact,timeout_ms] (requires agi_host_replies)",
    "debug-agi-capture-guest-save": "Capture a pending AGI guest save into a private project artifact without answering; run,ticket,[name,timeout_ms] (requires agi_guest_saves)",
    "debug-engine-state": "Read paused engine VM state with its own address context; run",
    "debug-write-engine-state": "Apply a checked engine state edit; run,kind,index,value,[expected,width,signed,endian]",
    "debug-read-variable": "Read a typed engine variable at a byte offset; run,offset,[width,signed,endian]",
    "debug-write-variable": "Write a typed engine variable with an optional expected value; run,offset,value,[width,signed,endian,expected]",
    "debug-hotspot-events": "Read retained engine hotspot dispatch receipts; run",
    "debug-watchpoint": "Watch a typed engine location or a Rust-DOS value change (1..256 bytes); run,kind,index or run,address,[cs,access,length]",
    "debug-delete-watchpoint": "Remove an engine or Rust-DOS watchpoint; run,watchpoint_id",
    "debug-resource": "Read an engine resource identity and original source extent; run,kind,number",
    "debug-read-resource": "Read source-bound loaded engine bytes; run,[logic,script,generation,offset,length] (parameters depend on backend)",
    "debug-patch-resource": "Apply a checked reversible loaded-logic edit; run,logic,offset,expected_hex,data_hex",
    "debug-engine-cycle": "Run to an explicit engine cycle boundary; run,[max_instructions,timeout_ms]",
    "debug-restore-resource": "Restore retained original loaded-logic bytes after checking current identity; run,logic,[expected_fnv1a64]",
    "debug-run-async": "Start one finite ScummVM run while keeping the foreground server responsive; run,[timeout_ms,guest_ms,max_instructions]",
    "debug-run-result": "Read the result of an explicitly started asynchronous run; run,operation,[wait_ms]",
    "uil-check": "Validate indexed common UIL or a complete package; program,[presentation,catalog,orchestration] or package; no execution",
    "uil-catalog": "Compile a list of UDL descriptors into exact semantic groups; blocks; unsupported languages remain explicit",
    "uil-run": "Execute bounded indexed UIL with typed copies and planned effects; program,presentation,[catalog,orchestration,inputs,max_steps]",
    "uil-compile": "Generate Python/JavaScript or build a typed native realization; program,presentation,catalog,orchestration,output,[target,arithmetic,module_requirements,c_compiler,source_only]",
    "uil-link": "Resolve native module/intrinsic requirements deterministically; program,presentation,catalog,orchestration,target,[arithmetic,module_requirements]",
    "uil-components": "Describe nested typed module/provider choices without execution; modules,providers,target,[pins]",
    "uil-build": "Compile and seal an existing native source realization; output,[c_compiler]",
    "uil-seal": "Seal externally compiled native artifacts against retained sources; output,[compiler_evidence]",
    "uil-desktop": "Emit or build a native window shell over fixed-arena common UIL; program,presentation,catalog,orchestration,plan,initial,output,[target,source_only,variants,c_compiler]; build is not runtime qualification",
    "uil-desktop-build": "Compile and seal an existing desktop source shell; output,[c_compiler]; no application execution",
    "uil-desktop-seal": "Seal externally compiled desktop artifacts against their sources; output; no application execution",
    "uil-fold": "Retain a function child graph in a recoverable higher-level block; program,function,semantic_id",
    "uil-expand": "Recover the exact lower-level program from a pinned fold receipt; program,recovery",
    "uil-store": "Persist an immutable common UIL package; project,name,package,[version,parent,author]",
    "uil-info": "Inspect an immutable common UIL package; project,revision,[full]",
    "uil-list": "List common UIL packages without payloads; project,[limit,offset]",
    "capture-audit": "Decode/hash finalized AVI segments and optionally sample frames; inputs,output,[every,html,timeout,max_frames,max_frame_bytes,max_input_bytes,max_metadata_bytes,max_output_bytes,ffmpeg,ffprobe]; no guest or project required",
    "macos-snapshot": "Inspect native macOS displays, target accessibility and menu state without input; bundle_id",
    "macos-session": "Capture a bounded reversible native session; bundle_id,output,[live,status_index,display_id,rect,keys,preference_changes,max_seconds]",
    "macos-session-recover": "Inspect and restore owned pending native session changes; output",
    "capabilities": "Read-only analysis capability/dependency catalog; [analyze_headless,lldb,java,rust_dos]; no project or tool execution",
    "media-modules": "Discover shipped media adapters, APIs, dependencies and limits; no project required",
    "format-modules": "Discover format signatures, header fields and linked reader capabilities; [catalog_path]; no project required",
    "intake-inventory": "Inventory one or many private input roots through the format catalog; paths,[catalog_path,max_files,max_read_bytes,max_binary_bytes]; no extraction or input execution",
    "file-identify": "Identify executable/media headers and nested views with a bounded format registry; path,[catalog_path,max_binary_bytes]; no input execution",
    "smk-frame": "Frame bounded SMK2 video with native holds and unchanged audio; path,output,[keep_frames,max_output_bytes,ffmpeg,ffprobe,timeout]; independent decoding required",
    "mve-frame": "Frame an admitted Interplay MVE with native holds and unchanged control/audio; path,output,[keep_frames,max_output_bytes,ffmpeg,timeout]; independent decoding required",
    "media-inspect": "Inventory bounded source members without execution; path,adapter,[volume_root,number,index_path,base_wad,start,limit]",
    "media-extract": "Copy one member to a new private directory outside Git; path,output,adapter,member,[volume_root,number,max_output_bytes,base_wad,palette,wad_mode]",
    "media-decode": "Decode selected ACT/PIC/ABT images or explicitly profiled SLB/ABT audio into new private outputs; path,output,adapter,[index,slot,palette_path,palette_index,palette_policy,sample_rate,channels,playback_profile,max_output_bytes]",
    "dinopark-animate": "Simulate a supported ACT sequence subset on explicit logical ticks; path,ticks,[program_indices,instruction_budget,display_mode,initial_time,initial_positions]; no rendering or native execution",
    "gog-list": "List local GOG Inno Setup payloads without Wine; path,[include,timeout]; no project required",
    "gog-unpack": "Unpack local GOG Inno Setup payloads into a new private directory; path,output,[include,timeout]; no project required",
    "output-info": "Inspect an immutable private output artifact; artifact",
    "output-read": "Read a bounded base64 byte range without executing the original operation; artifact,[offset,length]",
    "output-select": "Read a complete small JSON Pointer selection or an explicit incomplete descriptor; artifact,[pointer,max_bytes]",
    "output-export": "Export retained JSON to a new private file outside Git; artifact,output",
    "debug-save-spatial-map": "Save an immutable source-bound room map; name,document,[parent,version,author]",
    "debug-spatial-map-info": "Read a pinned room-map revision; revision,[version]",
    "debug-spatial-domain-audit": "Audit stored world/room/viewport extents without changing navigation; revision,[version,max_checks]",
    "debug-spatial-check": "Check actor footprint against known safe masks; revision,point,[conditions,version]",
    "debug-spatial-candidates": "Propose clear anchors in game units; revision,[zone,origin,limit,clearance,conditions,version]",
    "debug-spatial-route": "Plan a bounded cardinal route through known clear cells; revision,start,goal,[conditions,maxnodes,version]",
    "debug-spatial-overlay": "Export a stored game-unit map as PNG; revision,output,[conditions,version]",
    "debug-spatial-policy": "Inspect or select physical, assisted or story policy; run,[mode,fair_play]",
    "debug-spatial-action": "Apply spatial policy. QEMU needs physical scene-3 input. run,map_revision,definition,[room_field,conditions,zone,actor_recipe,travel_plan,timeout_ms]",
    "debug-save-workflow": "Save a resource-bound partial workflow; name,definition,resource_root,[parent,version,author]",
    "debug-workflow-info": "Read an immutable workflow revision; workflow,[version]",
    "debug-workflow-receipts": "Read persisted workflow attempts and outcomes; workflow,[version]",
    "debug-save-text-projection": "Save a public projection over a pinned workflow; name,definition,[parent,version]",
    "debug-text-projection-info": "Read a projection revision for authoring; name,[version]",
    "debug-workflow-observe": "Check workflow readiness and any cursor plan. run,workflow,resource_root,[action,research_context,position_cursor]",
    "debug-workflow-act": "Request scene action. QEMU allows scene-1 click or scene-3 key. run,workflow,action,resource_root,[timeout_ms,position_cursor]",
    "debug-text-observe": "Read a stopped projection. Opt into motion again on act. run,projection,resource_root,[position_cursor]",
    "debug-text-act": "Send a projected click or key. run,projection,request,resource_root,[position_cursor]",
    "debug-assisted-travel": "Apply qualified travel assistance and observe the original engine; run,plan,[timeout_ms]. QEMU supports one witnessed within-room field edit",
    "proof-check": "Check a bounded explicit bitvector model and persist assumptions/result; spec,[version,timeout_ms,author,evidence]",
    "proofs": "List source/version-bound proof results; [version]",
    "proof-info": "Read and authenticate a persisted bounded proof; proof,[version]",
    "debug-define-macros": "Save an immutable typed source-bound input vocabulary; definition,[version,author,parent]",
    "debug-macro-sets": "List exact-version input vocabularies; [version]",
    "debug-macro-info": "Inspect a saved vocabulary; macro_set,[version]",
    "debug-export-macros": "Return a metadata-only portable vocabulary envelope; macro_set,[version]",
    "debug-import-macros": "Import a matching source/version vocabulary envelope; envelope,[version,author]",
    "debug-macro": "Expand and execute a selected typed input macro; run,macro_set,name,[args,timeout_ms,allowed_authorities]",
    "debug-move": "Track route progress. run,macro_set,start,stop,observations,until,progress,settle,[guest_ms,timeout_ms,slice_ms,cleanup_guest_ms,max_polls,context,scene,spatial_map,map_conditions,room_field,position,target,target_tolerance,boundary_tolerance]",
    "debug-bind-runtime-memory": "Qualify explicit runtime RAM with a source witness and address context; run,name,address,length,expected_hex,provenance,[mask_hex,space]",
    "debug-runtime-memory": "Read a qualified runtime view; run,binding,[offset,length]",
    "debug-write-runtime-memory": "Guard and verify a live RAM edit without save/load; run,binding,data_hex,expected_hex,[offset]",
    "debug-proof-check": "Persist a bounded model check with live run provenance; run,spec,[timeout_ms,author,evidence]",
    "debug-keyboard-down": "Queue make and return an owned physical key lease; run,key",
    "debug-keyboard-up": "Consume an owned lease and queue physical break; run,lease",
    "debug-scene-navigation": "Check an actor footprint in explicit game-space geometry; run,scene,point,[footprint]",
    "agent-skill": "Discover or read bundled skills; [skill,list,index,reference]; no project required",
    "debug-save-scene": "Save a frame-backed scene-1 manifest or explicit scene-2 runtime-memory profile; name,definition,[parent,version,author]",
    "debug-scenes": "List current scene revisions; [version]",
    "debug-scene-info": "Read a scene manifest, evidence and persistent object identities; scene,[version]",
    "debug-scene-domain-audit": "Audit stored object extents and expected margins; scene,[version,max_checks]",
    "debug-scene-overlay": "Render shared masks with names or numbers and a legend; scene,[artifact,name,grid_step,version,labels]",
    "debug-scene-observation": "Read one retained full or compact historical observation; observation,[compact]",
    "debug-export-scenes": "Export compatible scene definitions and clean PNG evidence only; scenes,output,[version]",
    "debug-import-scenes": "Atomically import a portable scene bundle with new local IDs; bundle,[version]",
    "debug-scene-observations": "Read persisted checks, collisions and diagnostic captures; [revision,run,limit]",
    "debug-frame-probe": "Read up to 4096 stopped RGB pixels or DOS cells. mode13h adds raw VGA bytes. run,points,[cell_grid,mode13h]",
    "debug-scene-check": "Check scene identity and optional object availability; run,scene,[object,compact]",
    "debug-scene-assert": "Assert current scene/object or save a diagnostic snapshot; run,scene,[object,compact]",
    "debug-scene-click": "Click and verify. QEMU needs observed-int33 and frame identity. run,scene,object,[handle_popups,timeout_ms,slice_ms,compact]",
    "debug-scene-act": "Perform and verify a scene action. run,scene,object,[handle_popups,timeout_ms,slice_ms,compact,guest_ms]",
    "debug-scene-wait": "Wait on authored scene/object conditions with explicit budgets; run,scene,[object,guest_ms,timeout_ms,slice_ms,compact]",
    "capture-signature": "Capture a named closed stored function for cross-project reuse; address,name,[version,cs,author,max_instructions]",
    "import-signatures": "Atomically import an explicit signature catalog; catalog,[version]",
    "export-signatures": "Export registered project identities as a reusable JSON catalog; [version]",
    "omf-catalog": "Extract fixup-free DOS16 public routines from an OMF library; path,[abi]",
    "dos-services": "List DOS/BIOS/audio contracts or describe a vector with pre-call registers",
    "debug-wait": "Poll guest and host budgets. run,observations,until,guest_ms,[slice_ms,timeout_ms,fast_forward,max_polls,timeout_screenshot]",
    "debug-trace-view": "Compare stored trace instruction bytes/context against a temporal interpretation; artifact,version",
    "debug-compare-runtime-code": "Compare PE64 snapshots under fixed traces. baseline_version,layer_version,baseline_trace,layer_trace,contract,[correspondence,baseline_memory,layer_memory,timeout_ms]",
    "debug-compare-runtime-functions": "Recover complete returning PE64 path families; baseline_version,layer_version,baseline_paths,layer_paths,contract,[timeout_ms,execution_mode]",
    "debug-compare-runtime-modules": "Recover PE entry through observed ExitProcess. baseline_version,layer_version,baseline_paths,layer_paths,contract,[timeout_ms]",
    "debug-recover-loader-module": "Combine DLL callbacks, Wine APIs and optional loader dispatch. dll_project,evidence,environment_contract,[loader_source,timeout_ms]",
    "debug-import-call": "Observe PE64 import CALL. run,[name,memory_ranges,code_ranges,timeout_ms,trace_implementation]",
    "debug-loader-control": "Select stops before continuing PE64 DLL-load events in process-create mode; run,stop_on_load",
    "debug-loader-events": "Read bounded native loader history with explicit retention gaps; run,[after,limit]",
    "debug-thread-info": "Observe selected-thread debug-event TEB; hidden GS-base register remains unobserved; run",
    "debug-capture-module-entry": "Capture original PE data/IAT at actual post-loader entry; run,data_ranges,[name]",
    "doctor": "Check a disposable guest. backend,executable,[kernel,initramfs,output,boot_timeout_ms,qemu_transport,qemu_firmware,native_extensions,freedos_runtime,dos_mcopy,qemu_checkpoint_tool]",
    "preflight": "Report installation capability readiness without execution; expectations",
    "debug-analyze-le-tracking-trace": "Replay a stored paged LE tracking trace offline; artifact",
    "debug-analyze-le-code": "Revalidate a stored protected-mode LE instruction, selector and fixups offline; artifact",
    "debug-promote-code": "Analyze a qualified runtime code capture as a preserved temporal child; artifact,[label,max_instructions,defer]",
    "runtime-version-info": "Inspect temporal capture/edit provenance for a byte version; [version]",
    "debug-controls": "Inspect owned breakpoint/watch/hook definitions and layer controls for experiment capture; run",
    "debug-save-experiment": "Capture a native checkpoint, controls, script and observations; run,name,[script,script_id,observations]",
    "debug-experiments": "List immutable saved experiments; [version]",
    "debug-experiment-info": "Inspect a saved experiment and verify its identities offline; artifact",
    "debug-restore-experiment": "Restore native state, layers, breakpoints, watches and hook hit counts; run,experiment",
    "debug-compare-experiment": "Compare a candidate layer stack from a full checkpoint. run,experiment,layers,[timeout_ms]",
    "debug-contexts": "List explicit DOS/process and outer-machine execution contexts; run",
    "debug-chip8-seed-rng": "Seed the stopped native CHIP-8 RNG without executing CPU instructions; run,seed",
    "debug-chip8-environment": "Observe stopped CHIP-8 pixels, keypad and 60 Hz timer state; run",
    "debug-chip8-keypad": "Set the complete held CHIP-8 hex-key list without running; run,keys",
    "debug-chip8-tick": "Apply explicit stopped CHIP-8 timer ticks without advancing CPU or virtual time; run,ticks",
    "debug-pause": "Request a pause in a supported execution context; run,[context,timeout_ms]",
    "debug-resume": "Resume a supported execution context with its declared budgets; run,[context,timeout_ms,guest_ms,max_instructions]",
    "debug-launch": "Launch a project session. [executable,game_dir,version,backend,guest_profile,loader_mode,qemu_transport,qemu_firmware,qemu_clock,qemu_audio,qemu_retrace,qemu_checkpoint_tool,qemu_disk_read_profile,qemu_key_repeat_profile,qemu_video_source_profile,agi_runtime_package,dos_boot_image,dos_mcopy,dos_startup_batch,dos_arguments,freedos_runtime,dos_directory,dos_file_mode,dos_generation,deterministic,real_mode,native_extensions,arguments,guest_dir,game_id,language,platform,kernel,initramfs,files,boot_timeout_ms,state,remote_server,window,dot_mode,memory_mib,win16_cpus,spatial_mode,fair_play]",
    "debug-le-map": "Rust-DOS LE project: verify where the loaded LE objects are at this pause; run",
    "debug-le-entry": "Rust-DOS LE project: find the module the DOS extender loads, then stop at its LE entry; run,[guest_ms,slice_ms,timeout_ms]",
    "debug-screen-text": "Read the guest text-mode screen from a Rust-DOS session; run",
    "debug-clock-observe": "Observe a stopped QEMU clock profile; run (instruction and native virtual clocks stay distinct)",
    "debug-clock-advance": "Continue once with a native QEMU virtual timer; run,delta_ns,[timeout_ms] (requires virtual profile and clock extension)",
    "debug-capture-surface": "Capture a stopped QEMU display and CPU/clock bracket; run,[name] (not a completed guest frame)",
    "debug-audio-start": "Start bounded native PCM capture without running (default u8-mono; s16-stereo requires sb16-opl); run,[max_frames],[capture_format]",
    "debug-audio-observe": "Observe native retained PCM frames and callback timestamps; run",
    "debug-mixer-observe": "Read stopped native software-voice gains and channel formats without changing audio; run",
    "debug-audio-stop": "Stop native audio capture without flushing or advancing the machine; run",
    "debug-capture-audio": "Save retained native PCM as WAV with stopped clock brackets; run,[name]",
    "debug-display-start": "Start native completed-renderer observation at an explicit virtual cadence; run,[period_ns]",
    "debug-display-observe": "Observe the latest retained renderer publication and its age; run",
    "debug-display-probe": "Read retained RGB samples without refresh (renderer_probe). run,points,[window,update_id,timeout_ms]",
    "debug-vga-configuration": "Read VGA state and last publication stamp while stopped (vga_configuration). run,[timeout_ms]",
    "debug-display-stop": "Stop renderer observation without refreshing or advancing the machine; run",
    "debug-capture-display": "Save a retained renderer publication without refresh; run,[name,after_update] (guest frame completion unknown)",
    "debug-video-frame-start": "Start stopped VGA capture (video_frame_capture, virtual/precise). run,[timeout_ms]",
    "debug-video-frame-observe": "Read the stopped raster stream. Application redraw completion is unknown. run,[timeout_ms]",
    "debug-video-frame-state-observe": "Bracket raster and stopped RAM. Non-atomic, keyboard only. run,ram_ranges,[stream,frame_id,timeout_ms,native_control_token]",
    "debug-stopped-control-arm": "Arm native_stopped_control once after verified raster export (one process, non-atomic). run,[timeout_ms]",
    "debug-video-frame-stop": "Retain the last complete raster and stop sampling. run,[timeout_ms]",
    "debug-video-frame-probe": "Read 0..4096 ordered RGB pixels while stopped. run,points,[stream,frame_id,timeout_ms]",
    "debug-capture-video-frame": "Save retained VGA raster as PNG while stopped. run,[name,stream,frame_id,max_bytes,timeout_ms]",
    "debug-video-frame-advance": "Run to the next accepted raster or earlier stop (video_frame_control). run,[timeout_ms,stop_on_hook]",
    "debug-retrace-observe": "Read stopped VGA phase and generation. Drawing completion unknown. run,[timeout_ms]",
    "debug-retrace-wait": "Run to next VGA retrace edge or earlier stop and verify generation. run,[edge,timeout_ms]",
    "debug-clock-sync-start": "Map virtual to host monotonic time 1:1 while stopped. run,[tolerance_ns,max_lag_ns,max_wait_ns,timeout_ms]",
    "debug-clock-sync-observe": "Read accumulated clock drift while stopped. run,[timeout_ms]",
    "debug-clock-sync-step": "Catch up or wait once within budget. Earlier stops win. run,[timeout_ms]",
    "debug-clock-sync-stop": "End the clock mapping while stopped. run,[timeout_ms]",
    "debug-mouse-observe-int33": "Read CuteMouse 2.1b4 beside a stopped Mode 13h raster (QEMU DOS floppy, virtual/precise). run,[stream,frame_id,timeout_ms]",
    "debug-mouse-move-int33": "Queue one CuteMouse packet, then run and verify separately. run,x,y,stream,frame_id,[step_toward,timeout_ms]",
    "debug-mouse-move-relative": "Queue PS/2 motion for the next bounded run. run,dx,dy",
    "debug-mouse-button-down": "Queue a mouse press and own its lease. run,button",
    "debug-mouse-button-up": "Queue release of a held button. run,lease",
    "debug-mouse-button-click": "Arm a timed click without motion or execution (virtual_mouse_click). run,[button,hold_ms]",
    "debug-mouse-move-mapped": "Request scaled VGA motion. Landing unverified. run,dx_pixels,dy_pixels,counts_per_pixel,window,update_id,configuration_generation,[timeout_ms]",
    "debug-input-state": "Read pending edges and leases. Guest consumption unknown. run",
    "debug-input-schedule": "Arm queued input after a virtual delay without running. run,delta_ns",
    "debug-input-schedule-observe": "Read dispatch or cancellation. Guest consumption unknown. run",
    "debug-input-schedule-retrace": "Arm for next precise retrace edge. Timing changes cancel. run,[edge,timeout_ms]",
    "debug-input-cancel-pending": "Cancel only unsent QEMU edges; run (accepted holds remain owned)",
    "dos-profile": "Pin a caller-owned raw DOS/PC boot image for native QEMU; boot_image,[cpu,memory_mib,max_ram_below_4g_mib]; does not boot or qualify DOS",
    "dos-migration": "Inspect DOSBox-to-QEMU capability slices and retained fallback; [details,surface,slice]; no runtime execution",
    "le-driver-inspect": "Inspect mixed-width LE driver objects and symbolic fixups without process loading; path",
    "le-driver-disasm": "Bounded object-relative LE driver view; path,object_number,[offset,max_instructions,abi]",
    "rtlink-inspect": "Inspect a DOS RTLink/Plus embedded-overlay image; path",
    "rtlink-extract": "Extract private RTLink regions and a manifest; path,output,[expected_sha256]",
    "rtlink-disasm": "Linear candidate disassembly of one RTLink overlay; path,overlay_id,[offset,max_instructions,max_bytes]",
    "qemm-config": "Preview or validate an unconditional QEMM CONFIG.SYS without editing files; [config_file,config_sys,qemm_path,options,validate_only]",
    "qemm-profile": "Bind a QEMM guest profile to the selected configuration and driver in a FAT12/16 boot image. Parameters include boot_image,[config_name,config_sys,driver_path]",
    "qpi-probe": "Export an authored read-only DOS QPI observation helper; output,[mode]",
    "qpi-report": "Read a bounded guest-produced QPI report; path,[include_pages]",
    "debug-memory-translation": "Observe an x86 page walk or read one verified RAM backing layer at the current stop; run,address,[context,length]",
    "debug-memory-snapshot": "Capture an immutable paused DOS memory range with run/task/mapping identity; run,address,length,[space,task_id,name,context]",
    "debug-memory-apply": "Apply one owned memory edit plan with fresh context/expected-byte guards and readback; run,plan,[context]",
    "memory-snapshot-info": "Inspect a retained private memory snapshot and capture provenance; snapshot",
    "runtime-objects": "List source-bound LE objects or mapped regions for runtime relationships; [version]",
    "runtime-task-start": "Record a fresh task incarnation; run,external_id,evidence,[version,capture_epoch]",
    "runtime-task-end": "End one task incarnation without deleting history; task,evidence",
    "runtime-map": "Record a caller-supplied bounded object relationship; task,object_id,object_offset,length,linear_start,evidence,[physical_start,selector,mapping_context,replace]",
    "runtime-map-snapshot": "Bind only a local snapshot's compared object extent; task,snapshot,object_id,object_offset,length,[snapshot_offset,replace]",
    "runtime-unmap": "Close explicitly selected active binding lifetimes; task,bindings,evidence",
    "runtime-map-checkpoint": "Record the selected task's current binding set; task,evidence",
    "runtime-map-restore": "Restore a same-task checkpoint as fresh binding lifetimes; task,checkpoint,evidence",
    "runtime-mappings": "Inspect a task's current or historical recorded relationships; task,[at,offset,limit]",
    "runtime-tasks": "Page persisted task incarnations; [run,offset,limit]",
    "runtime-resolve": "Return every matching bounded relationship without guessing ownership; task,address,[space,at,selector]",
    "runtime-mapping-events": "Page append-only task mapping history; task,[after,limit]",
    "memory-search-start": "Search a retained snapshot using unknown, exact or range values; snapshot,[width,signed,byteorder,stride,mode,value,minimum,maximum,bias,max_candidates]",
    "memory-search-refine": "Narrow only existing candidates against a compatible new snapshot; search,snapshot,mode,[value,delta,max_candidates]",
    "memory-search-results": "Page retained memory candidates with current/previous scalar values; search,[offset,limit]",
    "memory-edit-plan": "Plan a conditional guarded candidate edit without writing; search,offset,value,[condition,compare_value]",
    "memory-rule-create": "Create a finite conditional edit/freeze rule for an owned candidate; search,offset,value,[condition,compare_value,max_applications,max_ticks,name]",
    "memory-rule-info": "Read a stored memory rule and its durable execution budgets/progress; rule",
    "event-search-start": "Start an immutable code-site or register-value search from a closed trace window; trace,[feature,registers,predicate,label,regions]",
    "event-search-refine": "Intersect or subtract another qualified trace window; search,trace,[mode,predicate,label]",
    "event-search-results": "Verify and page retained event candidates with bounded witnesses; search,[offset,limit]",
    "event-trace-query": "Find historical predicate matches without changing the live stop; trace,predicate,[regions,offset,limit]",
    "debug-memory-rule-tick": "Observe and conditionally edit one rule candidate at a qualified stop; run,rule,[context]",
    "debug-memory-rule-run": "Execute finite rule ticks with DOSBox or deterministic Rust-DOS guest-time intervals; run,rule,ticks,[interval_ms,timeout_ms]",
    "desqview-profile": "Pin a caller-owned DOS boot image and selected DESQview MZ/modules. Parameters include boot_image,[program,modules,qemm,qemm_config_name,startup]",
    "desqview-probe": "Emit an authored presence-gated cooperative DESQview COM helper; output,[mode,yields,nonce]",
    "desqview-report": "Parse an exact guest-produced DESQview report without inferring freshness; path",
    "desqview-module-inspect": "Inspect raw DVdx or caller-described older DESQview modules; path,[expected_type,expected_version]",
    "debug-desqview-observe": "Read a stopped DESQview report, optionally verifying authored helper/nonce/ready PC; run,address,[space,probe_base,expected_nonce,context]",
    "debug-qemm-observe": "Read a QPI report from stopped machine memory; run,address,[length,context]",
    "debug-tracking": "Automatic stopped-state source bindings and lifetime diagnostics; run,[context]",
    "debug-status": "Live debugger status and address mapping; run",
    "debug-dos-process": "Read the selected DOS PSP, source map, drivers and exit evidence. Use run and optional include_children=true for stopped child allocations",
    "debug-block-service": "Reply to a cooperative COM. Read status first. run,action,[session_id,epoch,entries,mask,ticket,event_id,event_ids]",
    "debug-dos-source-admit": "Verify unpaged LE source at the current stop. run,[name,max_compare_bytes,max_scan_bytes,timeout_ms,expected_source_sha256]",
    "debug-dos-source-bind": "Install an owned protected32 LE source revalidation recipe; run,[name,max_compare_bytes,max_scan_bytes,timeout_ms,expected_source_sha256]",
    "debug-dos-source-binding": "Inspect or refresh the owned LE source relation; run,[refresh,timeout_ms]",
    "debug-dos-source-unbind": "Retire the LE source recipe without changing guest controls; run,[timeout_ms]",
    "debug-dos-task-bind": "Bind the current native DOS COM/MZ task to its cooperating monitor anchor; run,anchor_address,expected_monitor",
    "debug-dos-task-observe": "Observe the current cooperating monitor task against the bound native DOS task; run",
    "debug-dos-task-switching": "Enable native cooperating-monitor task-private views for the bound DOS process; run",
    "debug-dos-task-register": "Register one cooperating DOS task lifetime and its private physical pages; run,cookie,incarnation,[pages]",
    "debug-dos-task-layer-patch": "Define a guarded task-private RAM or fetch patch; run,name,address,expected_hex,data_hex,[kind,task,activate]",
    "debug-dos-task-layers": "Inspect or replace one cooperating task's private layer stack; run,[active,task,conflict]",
    "debug-dos-task-memory": "Inspect an explicit task-private or shared base memory view; run,address,[length,task,view]",
    "debug-dos-task-retire": "Retire one registered cooperating task lifetime; run,task",
    "debug-dos-task-scheduler": "Initialize the native DOS CPU scheduler for the current task; run",
    "debug-dos-task-fork": "Admit a registered DOS task with a cloned CPU context and explicit source entry and stack; run,task,entry,stack,[registers,eflags]",
    "debug-dos-task-context": "Inspect a selected or dormant native DOS task CPU context; run,[task]",
    "debug-dos-task-runnable": "Change a registered native DOS task's runnable state; run,task,[runnable]",
    "debug-dos-task-scheduler-observe": "Inspect the native DOS task scheduler and run queue; run",
    "debug-dos-task-scheduler-disable": "Disable the native DOS task scheduler at a supported stop; run",
    "debug-dos-task-preemption": "Configure native PIC timer/IRQ preemption after real guest EOI; run,[enabled,irq,quantum]",
    "debug-registers": "Live CPU registers. Use run and optional view=dos for DOS fields and project address",
    "debug-diagnostics": "Read bounded owned QEMU diagnostic bytes by cursor; run,[cursor,limit,identity,timeout_ms,context]",
    "debug-cpu-inventory": "Read architecture-neutral QEMU target, CPU and status inventory; run,[timeout_ms,context]",
    "debug-layer": "Save an immutable guarded RAM or execution layer; name,kind,patches,[version]",
    "debug-layer-info": "Inspect an immutable layer definition; layer",
    "debug-layers": "List saved layers for a static version; [version]",
    "debug-events": "Read the persisted runtime event timeline; run,[after,limit]",
    "debug-layer-stack": "Inspect or replace the active ordered layer stack; run,[active,conflict]",
    "debug-layer-enable": "Enable or disable a saved layer; run,layer,[enabled]",
    "debug-layer-patch": "Create and optionally activate a guarded RAM/execute patch; run,name,address,expected_hex,data_hex,[kind,activate,space]",
    "debug-code": "Decode observed RAM or effective instruction-fetch bytes; run,address,[cs,length,view,space]",
    "debug-capture-code": "Save a temporal code view as an immutable project artifact; run,address,[cs,length,view,name,space]",
    "debug-branch": "Invert or force an observed 16-bit Jcc using an execution layer; run,name,address,[mode,activate]",
    "debug-cave": "Create an execution-only code cave with normalized far return; run,name,address,code_hex,return_to,[activate]",
    "debug-hook": "Bind breakpoint actions. Use stop_on_hook to inspect redirects. run,address,actions,[once,max_hits,cs,access,length,space]",
    "debug-hooks": "Inspect active breakpoint actions and hit counts; run",
    "debug-delete-hook": "Remove an owned hook and its native breakpoints; run,hook",
    "debug-breakpoint": "Set execution or data stops. Rust-DOS ranges require negotiated support. run,address,[cs,access,length,view,rep_boundaries,max_steps,max_string_bytes]",
    "debug-delete-breakpoint": "Delete a live breakpoint; run,breakpoint_id",
    "debug-run": "Run to a stop. QEMU DOS guest_ms needs a virtual clock. run,[timeout_ms,guest_ms,fast_forward,stop_on_hook]",
    "debug-click": "Click a pixel. QEMU needs delivery=observed-int33 and session_id. run,x,y,[button,hold_ms,mode_id,frame_id]",
    "debug-input-result": "Check a Rust-DOS input operation without resending it; run,operation",
    "debug-mouse-down": "Hold a Rust-DOS mouse button and return a lease; run,x,y,[button,mode_id,frame_id]",
    "debug-mouse-up": "Release an owned Rust-DOS mouse button at its current position; run,lease",
    "debug-mouse-move": "Move the Rust-DOS pointer in screenshot pixels; run,x,y,[mode_id,frame_id]",
    "debug-keyboard-press": "Queue a guest keyboard press/release; run,key,[modifiers,hold_ms,gap_ms]",
    "debug-keyboard-type": "Queue 1..64 US-layout ASCII characters; run,text,[hold_ms,gap_ms]",
    "debug-keyboard-state": "Inspect guest keyboard events or CHIP-8 logical frame-key ownership; run",
    "debug-click-frame": "Label and click a pixel or zero-based grid cell. QEMU needs delivery=observed-int33. run,x,y,[name,grid_step,button,hold_ms,mode_id,cell_grid,placement]",
    "debug-screenshot": "Save guest PNG. QEMU advance_source_frames=2..128 runs the stream first. run,[name,grid,grid_step,hooks,encoding,advance_source_frames]",
    "debug-screenshot-hooks": "Inspect or persist DOS screenshot pre/post scripts and suspended layers; run,[configuration]",
    "debug-grid": "Derive a coordinate grid from a stored clean screenshot offline; artifact,[name,step,target]",
    "debug-trace": "Trace source steps. Choose initial-dos or bound embedded-le on QEMU. run,[name,count,timeout_ms,fast_forward,source_view,view]",
    "debug-trace-until": "Stop on a source or instruction match. Send QEMU input separately. run,until,[regions,max_steps,timeout_ms,name,action,label,source_view]",
    "debug-memory": "Read runtime bytes. Select view=static for a DOS project address. QEMU defaults to physical RAM. run,address,[cs,length,view,space]",
    "debug-stack-memory": "Observe a bounded window around the stopped Wine thread's stack pointer; run,[offset,length]",
    "debug-write-memory": "Guarded PE64 or Rust-DOS runtime edit with readback; run,address,data_hex,expected_hex",
    "debug-write-registers": "Guarded PE64 or Rust-DOS register edits; run,registers",
    "debug-save-state": "Compatibility name for saving a full native Anchor Stone; run,[name,max_bytes]",
    "debug-load-state": "Load Anchor Stone. Active legacy layers require expected_layers. run,artifact,[expected_sha256,expected_layers]",
    "debug-save-machine-state": "QEMU DOS owned VM/private-disk checkpoint, separate from source binding; run,[name,max_bytes]",
    "debug-load-machine-state": "Recover QEMU DOS machine state; optional fresh stopped LE rebind; run,artifact,[timeout_ms,rebind_protected_source]",
    "debug-save-le-source-state": "Capture qualified stopped LE proof and full owned machine; run,[name,max_bytes,timeout_ms]",
    "debug-load-le-source-state": "Restore LE checkpoint with fresh source proof before completion; run,artifact,[timeout_ms]",
    "debug-le-rewind-start": "Start or attach capture-only LE source checkpoint history; run,[max_steps,max_bytes,history,timeout_ms]",
    "debug-le-rewind-status": "Inspect separate LE source checkpoint history; run,[history]",
    "debug-le-rewind-record": "Capture one stopped LE source history node; run,[count=1,advance=capture,timeout_ms]",
    "debug-le-rewind": "Restore an LE source history node with fresh proof; run,[count,history,node,timeout_ms]",
    "debug-rewind-start": "Start bounded native checkpoint history. QEMU DOS/CHIP-8 also accept [history,timeout_ms]; run,[max_steps,max_bytes]",
    "debug-rewind-status": "Inspect history cursor, budgets and validity. QEMU DOS/CHIP-8 accept [history] for persistent history; run",
    "debug-rewind-record": "Record DOSBox fetch intervals or QEMU DOS/CHIP-8 full checkpoints. QEMU adds advance=step|capture; run,[count,timeout_ms]",
    "debug-rewind": "Restore an earlier full checkpoint. QEMU DOS/CHIP-8 also accept [history,node,timeout_ms]; run,[count]",
    "debug-save-anchor-stone": "Save a full native Anchor Stone; run,[name,max_bytes]",
    "debug-load-anchor-stone": "Jump directly to a compatible Anchor Stone; run,artifact",
    "debug-anchor-stone-info": "Inspect a saved Anchor Stone offline; artifact",
    "debug-delta-start": "Track CPU/RAM. QEMU freezes after undo. run,ranges,[registers,max_steps,max_bytes,timeout_ms]",
    "debug-delta-status": "Inspect selected-state delta scope, cursor, costs and execution guard; run",
    "debug-delta-record": "Log CPU/RAM. QEMU counts stops only. run,[count,timeout_ms]",
    "debug-delta-rewind": "Undo CPU/RAM with experimental policy. QEMU freezes until recovery. run,[count,policy,timeout_ms]",
    "debug-delta-recover": "Load the recovery Anchor Stone and clear the partial-state guard; run",
    "debug-workspace-status": "Inspect sealed DOS workspace and stopped cursors. run,[include_guest_files,timeout_ms]",
    "debug-workspace-files": "Inspect sealed base/effective/diff file generations. run,[generation,view,timeout_ms]",
    "debug-workspace-read": "Read a file from a retained DOS workspace generation. run,path,[generation,timeout_ms]",
    "debug-workspace-seal": "Save a complete native VM/C:/D: checkpoint and seal its committed FAT generation; run,[name,timeout_ms]",
    "debug-workspace-export": "Export a sealed file to a new exclusive destination. run,path,new_destination,[generation,timeout_ms]",
    "debug-workspace-keep": "Keep a staged creation or proven guest save at a new destination. run,path,new_destination,[generation,provenance,timeout_ms]",
    "debug-workspace-edit": "Stage an immutable generation without changing the VM. run,generation,operation,[path,data_hex,offset,size,destination,expected_sha256,timeout_ms]",
    "debug-workspace-save-output": "Export caller-attested closed output on stopped FreeDOS. run,path,new_destination,closed_and_flushed,[timeout_ms]",
    "debug-workspace-provenance-start": "Arm native evidence for one root D: save; run,path,[mode,temporary_path,predecessor,timeout_ms]",
    "debug-workspace-provenance-status": "Inspect the owned native guest-create ledger and optional keep policy; run,[timeout_ms]",
    "debug-workspace-provenance-capture": "Seal and verify native guest-create evidence against exact FAT bytes; run,[timeout_ms]",
    "debug-workspace-provenance-stop": "Persist and disarm the native guest-create observer; run,[timeout_ms]",
    "debug-workspace-keep-policy": "Version one witnessed save path at seals. run,path,directory,[mode,temporary_path,predecessor,safe_stop,timeout_ms]",
    "debug-workspace-keep-policy-enabled": "Enable or disable a host keep policy independently of guest rewind; run,policy,enabled,[timeout_ms]",
    "freedos-runtime-info": "Verify a selected FreeDOS runtime component; [path], or FDISBULL_FREEDOS_RUNTIME",
    "freedos-runtime-prepare": "Build a new private FreeDOS runtime component from locked inputs; boot_image,kernel_package,freecom_package,output,mtools_dir",
    "debug-frame-advance": "Advance DOS or CHIP-8 samples without recording. run,[frames,timeout_ms,sampling,max_steps]",
    "debug-frame-inputs": "Apply owned DOS keyboard or CHIP-8 hex-key edges at a stopped boundary. Requires frame-key ownership; run,edges",
    "debug-timeline-start": "Start frame history. QEMU allows frame_source=source-raster. CHIP-8 deltas require v6. run,[storage_mode,keyframe_interval,timeline,timeout_ms]",
    "debug-timeline-status": "Inspect live frame history, cursor, input log, retained bytes and validity; run",
    "debug-timeline-advance": "Record DOS or CHIP-8 frames. Indexed input requires key ownership. run,[frames,inputs,timeout_ms,sampling,max_steps]",
    "debug-timeline-rewind": "Restore a frame. Zero selects current. RAM retention is experimental. run,[frames,policy,timeline,point,timeout_ms]",
    "debug-timeline-stop": "Stop automatic recording and release its live cache; run",
    "debug-timeline-pin": "Persist the current cached frame as a durable Anchor Stone without recapture; run,[name]",
    "debug-timeline-image": "Export cached PNG. Rust-DOS defaults to checkpoint. run,[name,observation]",
    "debug-script": "Execute bounded menu/debug script; run,[script,script_id,timeout_ms]",
    "debug-save-script": "Save an immutable version-bound script; name,script,[version]",
    "debug-scripts": "List saved scripts; [version]",
    "debug-state-info": "Inspect native checkpoint metadata and component sizes offline; artifact",
    "debug-fork-state": "Fork stopped state. QEMU needs the source COM/MZ launch and full checkpoint. artifact,executable,game_dir,[name,memory,registers,backend,kernel,initramfs,window,boot_timeout_ms]",
    "debug-stop": "Stop and reap a live emulator; run",
    "debug-runs": "Saved runtime history for a static version; [version]",
    "debug-artifacts": "Saved screenshots and traces, available after restart; [version,run]",
    "debug-export": "Export a saved artifact without running an emulator; artifact,output",
    "label-links": "List shared label links and optional removal history; [version,include_removed,limit,offset]",
    "unlink-labels": "Retract a mistaken shared label link with provenance; link_id,reason,[version,author]",
    "link-labels": "Link corresponding native/file byte ranges; left,right,evidence,[size,name,version,author]",
    "rename-file": "Rename a file field and every linked identity; file,offset,name,[version,author]",
    "label-info": "Resolve a shared field label and its evidence chain; endpoint,[version]",
    "attach-file": "Snapshot an external data/save/resource file; path,[name,kind,version,author]",
    "files": "Attached file identities, hashes and type bindings; [version,limit,offset]",
    "file-bytes": "Read bounded attached-file hex and text; name,[offset,size,version]",
    "apply-file-type": "Bind a structural type in file-offset space; file,type_name,[offset,name,version,author]",
    "file-data": "Read an exact typed attached-file binding; file,[offset,version,max_items]",
    "file-reference": "Author an instruction-to-file relationship; address,file,evidence,[offset,width,count,stride,access,cs,version,author]",
    "file-xrefs": "Query authored references to attached-file bytes; file,[offset,size,version,limit,page_offset,include_stale]",
    "refresh-dos-state": "Rebuild legacy DOS states and dependent facts; [version,max_instructions]",
    "auto-analyze": "Run persistent native and derived analysis to a bounded fixed point; [version,start,cs,ds,es,ss,max_instructions,max_functions,max_steps,max_entries,max_rounds,abi]",
    "advanced-status": "Derived job states, pending entries and fixed point; [version]",
    "function-analysis": "Stored frame, indirect-target, signature and effect evidence; address,[version,cs]",
    "function-membership": "Shared instruction/block membership from candidate entries; [version,max_work,max_instructions]",
    "define-type": "Register scalar/pointer/array/struct/union/enum/bitfield/typedef/function; name,definition,[version,author]",
    "set-function-type": "Apply a declared function prototype and ABI; address,type_name,[version,cs,author]",
    "apply-type": "Bind a type to shared data identity; address,type_name,[name,version,author]",
    "types": "Registered layouts and data bindings; [version]",
    "export-types": "Export unbound structural interpretations with declared provenance; [version,names,output]",
    "import-types": "Atomically import structural definitions without bindings; catalog,[version,author]",
    "typed-data": "Interpret a bound data object; address,[version,max_items]",
    "set-summary": "Register a qualified function contract; address,name,[prototype,summary,abi,version,cs,author]",
    "summaries": "Registered and signature-qualified function contracts; [version]",
    "add-signature": "Register an exact or relocation-masked full-body signature; signature,[version]",
    "signatures": "Builtin and registered function signatures; [version]",
    "call-effects": "Qualified memory effects at call sites; [address,size,access,version,include_unresolved,limit,offset]",
    "libraries": "Declared dependency names and load ordinals; [version,limit,offset]",
    "relocations": "Static relocation records with symbol/addend provenance; [version,limit,offset]",
    "linkage": "GOT/PLT or dyld slot/stub metadata; [version]",
    "refresh-metadata": "Reinspect retained ELF/Mach-O/PE bytes and invalidate consumers; [version]",
    "analyze-module": "Offline DLL/shared-library analysis; path,project,[export,entry,max_instructions,slice_arch,image]",
    "analysis-status": "Current persisted queues, seed states and fixed-point status; [version]",
    "cfg": "Reachable stored CFG from exact entry; address,[version,cs,max_instructions,highlights]",
    "code-backings": "Exact entry-qualified native encodings and source occurrences (x86 and Mach-O ARM64); entries,[version,cs,max_instructions]",
    "ghidra-arm64": "Cross-check selected source-bound Mach-O ARM64 instructions with optional Ghidra; project,path,addresses,analyze_headless,[decompile_entry,version]",
    "macos-observe": "Launch one exact source-bound Mach-O ARM64 executable to a named LLDB breakpoint; project,executable,symbol,[version,argv]",
    "code-blocks": "Logical entry-qualified code blocks without source layout changes; entries,[version,cs,max_instructions,split_at]",
    "code-layout": "Bounded raw x86 layout with explicit jumps and caller assumptions; entries,assumptions,[version,cs,max_instructions,order,base,entry_references]",
    "udc-native-capture": "Persist native UDL blocks for direct UDC pass-through; name,entries,[version,cs,max_instructions,split_at,parent,author]",
    "udc-native-info": "Read an immutable native UDC definition; definition,[include_blocks]",
    "udc-native-compile": "Exact original-layout pass-through or explicit raw relayout; definition,[mode,assumptions,base,order,block_order,entry_references]",
    "render-cfg": "Export reachable basic-block CFG as SVG; address,output,[version,cs,max_instructions,highlights]",
    "memory-accesses": "Read/write/overlap and unresolved memory evidence; address,[size,version,access,limit,offset,include_unresolved]",
    "refresh-facts": "Backfill persisted fallthrough and memory-access facts from stored instructions; [version]",
    "calls": "Grouped native function/library calls with incoming xrefs; [version,limit,offset,kind]",
    "locate": "Byte position in stored instructions/data and unexplored memory; address,[version,cs]",
    "function-patterns": "Candidate prologue/epilogue evidence; [version,limit,offset,scan_unexplored]",
    "managed": "Inspect .NET metadata or disassemble one CIL method; path or project,[token,max_instructions,version]",
    "agi-logic": "Read-only partial AGI 2.917 logic decoding; logdir, volume_dir, logic, profile, [max_instructions]",
    "structure-scan": "Read-only directory/ROM/console-ZIP leads; game_dir,output,[max_instructions,max_native,candidate_functions,max_console_views,console_profile]",
    "structure-intents": "Page non-executable intent drafts from discovery; report,[offset,limit]",
    "structure-compose": "Validate existing contracts and implementation-specific phase dependencies; spec",
    "structure-trace": "Audit retained invocation/phase observations; spec,trace",
    "structure-compare": "Compare exact contract outputs and ordered effects; expected,actual",
    "structure-episode": "Classify selected local/navigation observations; episode",
    "structure-info": "Inspect a retained discovery lead or bounded page; report,[lead_id,pattern,offset,limit]",
    "agi-scenes": "Read-only AGI scene census, not executable UIL; game_dir, profile, [stage,include_ir,include_text,max_updates,max_instructions,max_code_bytes]",
    "kq1-bow-intents": "Export one source-bound court intent with UDL and retained IR; game_dir,output,[uil,udl]",
    "kq1-bow-evaluate": "Evaluate court intent rules and engine requests; package,state or state_file,[event,event_file]; no native guest",
    "decoder-modules": "List explicitly registered trusted source decoder modules; no project required",
    "module-analyze": "Direct source analysis without native ASM; module,path,[volume_dir,logic,profile,address,max_instructions]",
    "module-lift": "Direct source-to-UDL/UIL projection; module,path,initial_state,[volume_dir,logic,profile,entry_offset,stop_offsets,stop_points,callee_entries,max_instructions,max_call_depth,control_flow,allow_opaque,effect_profile]",
    "zmachine-disasm": "Read-only Z-machine v3 instruction slice; path,[address,max_instructions]",
    "zmachine-analyze": "Bounded recursive Z-machine v3 processor analysis; path,[entry_points,max_instructions]",
    "decoder-check": "Compare x86 iced/Capstone proposals without execution; data,[bits,address,scan_offsets,max_candidates]",
    "import": "Create a new project from binary; params: project, path, [arch,bits,base,entry,load_segment,slice_arch,image]",
    "segments": "DOS inferred segment inventory; [version]",
    "code-regions": "DOS decoded instruction runs by CS; [version]",
    "identify": "Identify file header from bytes; path; no project required",
    "inspect": "Parse file metadata; path; no project required",
    "rom-inspect": "Parse console cartridge or Sega data-track descriptor; path; no project required",
    "console-udc": "Compile bounded UIL to a new private NES/Genesis cartridge directory; path,target,output,[display_variable,scene_path]",
    "console-udc-targets": "List native console compiler targets and accepted UIL operations; no project required",
    "rom-game-lift": "Export the reviewed full Miniplanets game/audio UIL to a new private directory; path,output",
    "genesis-replay-profiles": "List registered Genesis-source UIL/replay profiles and explicit target limits",
    "genesis-replay-source": "Preflight original ROM parsing and registered semantic-profile eligibility; path",
    "genesis-replay-export": "Capture semantic UIL and a locked NES or Genesis build in a new private bundle; path,output,[target,cc65_root,m68k_root,variant,procedures]",
    "genesis-replay-inspect": "Check private replay payload integrity without executing tools or trusting qualification claims; path",
    "genesis-replay-build": "Replay a registered bundle with exact original ROM and explicit trusted target compiler; path,output,rom_path,[target,cc65_root,m68k_root]",
    "shadowrun-systems": "List recovered Shadowrun procedural components and whole-game gaps; no parameters",
    "shadowrun-play-build": "Build the bounded scene-2 NES play profile; path,rom_path,capture,cc65_root,output",
    "shadowrun-ai-profiles": "List source-bound Shadowrun actor/combat profiles and their limits",
    "shadowrun-ai-build": "Build a private Shadowrun AI NES or native macOS ARM64 profile; path,rom_path,capture,output,[cc65_root,profile,preset,target]",
    "shadowrun-snes-build": "Build the private prepared SNES opening scene as a native ARM64 movement study; rom_path,ram,save_ram,output",
    "shadowrun-city-export": "Export a private investigator city snapshot as JSON, text and interactive HTML; rom_path,snapshot,output",
    "shadowrun-system-export": "Export one registered source-bound component as UIL; rom_path,system,output",
    "shadowrun-system-inspect": "Validate a private Shadowrun component bundle; path",
    "shadowrun-system-build-check": "Compile finite scalar UIL cases to a headless NES check cartridge; path,rom_path,procedure,cases_path,cc65_root,output",
    "shadowrun-opening-profiles": "List the bounded Shadowrun Genesis opening and Stoker projection profile; no parameters",
    "shadowrun-opening-export": "Export a source-bound Shadowrun opening GameIL and private capture/atlas bundle; rom_path,snapshot,atlas,output",
    "shadowrun-opening-inspect": "Verify a private Shadowrun opening bundle integrity without executing tools; path",
    "shadowrun-opening-build": "Build a registered Shadowrun opening bundle for NES with exact ROM and explicit cc65 root; path,rom_path,cc65_root,output",
    "shadowrun-opening-animation-build": "Build the separate right-only animated NES probe; path,rom_path,capture,cc65_root,output",
    "nes-multicart-profiles": "List bounded NES packaging UDC profiles and compatibility requirements",
    "nes-multicart-inspect": "Inspect NES cartridge mapper and bank geometry without assuming a game count; path",
    "nes-multicart-build": "Package two compatible authored NROM cartridges behind a bank-switching menu; inputs,output,authored_compatible",
    "rom-disasm": "Decode bounded, explicitly mapped SH-2 bytes with interchangeable engines; path,base_address,[backend,offset,length,max_instructions,mode,ghidra_home,saturn_recomp_root,timeout]",
    "disc-inspect": "Parse bounded CUE/BIN or ISO primary filesystem metadata; path,[mode,max_entries,max_directory_bytes,max_depth]",
    "info": "Parsed container summary; [version]",
    "header": "Parsed header fields; [version]",
    "sections": "Disk and virtual section layout; [version,limit,offset]",
    "imports": "Static imports and persisted IAT recovery; [version,limit,offset]",
    "exports": "Export addresses, ordinals and forwarders; [version,limit,offset]",
    "strings": "File-backed ASCII/UTF16 strings; [version,limit,offset]",
    "items": "Investigated memory locations; [version,limit,offset]",
    "queue": "Code/data investigation work; [version,limit,offset]",
    "represent": "Shared data/code/unexplored definition; address,representation,[size,author,version,max_instructions,defer]",
    "recover-imports": "Offline CHimpREC-derived recovery; module_exports or export_map,[candidate_slots,version,max_slots,gap_limit]",
    "status": "Image mappings, hashes, counts and remaining work; [version]",
    "analyze": "Recursive code/data analysis; [version,start,max_instructions,cs,ds,es,ss]",
    "functions": "Candidate function entries; [version,limit,offset]",
    "disasm": "Stored decoded rows; [version,address,lines,cs]",
    "xrefs": "Direct control/data references; address, [version,direction,limit,cs]",
    "rename": "Persistent address label; address,name,[version,author]",
    "comment": "Persistent evidence note; address,text,[version,author]",
    "versions": "Immutable mapped-byte snapshots and provenance",
    "patch": "Create a new snapshot, preserve parent; address,data,[version,label,origin]",
    "issues": "Pending/rejected/unresolved work; [version,limit]",
    "render": "Export stored rows as SVG/PNG; output,[version,address,lines,format,cs]",
    "storage-info": "Read-only storage inventory; project",
    "migrate-external": "Explicitly create an external-storage derivative; project,destination",
    "source-info": "Recorded target size/SHA-256, loader provenance and current availability; [version]",
    "chip8-intake": "Create a G0 project from an exact pinned classic CHIP-8 corpus member; path,project,manifest_path,manifest_sha256,member,[profile]; no execution",
    "chip8-intake-info": "Reverify stored CHIP-8 G0 source/member/profile identity; [version,expected_manifest_sha256,expected_intake_sha256]; no execution",
    "chip8-packages": "Inspect exact versioned CHIP-8 ISA/environment declarations; no project or execution",
    "chip8-closure-resolve": "Resolve and persist a G0-bound compatible declared package closure; environment,[version,requirements,pins,runtime,include_analysis,expected_intake_sha256]; no execution",
    "chip8-closure-info": "Reverify an immutable CHIP-8 package closure and its source dependencies; closure,[version,expected_intake_sha256]; no execution",
    "chip8-source-map": "Map a G0/G1-bound original CHIP-8 source to bounded contexts and typed UDL candidates; closure,[max_instructions,max_states,max_call_depth,version,expected_intake_sha256]; no execution or semantic proof",
    "chip8-source-map-info": "Reverify a private original-source map, spans, contexts and typed candidates without decoding; mapping,[version,expected_intake_sha256]",
    "source-candidate": "Inspect candidate identity without attaching; path,[version]",
    "bind-source": "Bind exact source or explicitly approved divergent layer; path,[version,approval]",
    "new-source-analysis": "Explicitly create a separate analysis without changing this one; path,destination,[version]",
    "help": "List method signatures. Use method for one full description or details=true for all. Project operations need a project path.",
    'udc-dos-define': 'Define a bounded DOS COM compiler from native blocks and fixed data; name,native_definition,[data,references,parent,author]',
    'udc-dos-info': 'Read a standard DOS compiler definition; definition,[include_blocks]',
    'udc-dos-implementation': 'Register an immutable straight-line replacement; definition,block,code,expected_block_revision,[purpose,projection,references,parent,author]',
    'udc-dos-implementation-info': 'Inspect a pinned DOS block implementation; implementation',
    'udc-dos-compile': 'Generate a DOS COM/MZ with selected blocks and checked reference fixups; definition,[implementations,entry,block_order,assumptions,code_base,container]',
    'zmachine-udc-capture': 'Capture a private immutable Z-machine v3 source scaffold; path,[max_instructions]',
    'zmachine-udc-compile': 'Emit exact story or fixed-footprint scalar experiment; definition|definition_file,[edits,edits_file,mode,assumptions,assumptions_file]',
}

from .udc_api import METHODS as BLOCK_METHODS

METHODS.update(BLOCK_METHODS)
from .source_api import METHODS as SOURCE_METHODS

METHODS.update(SOURCE_METHODS)
METHODS["source-info"] = (
    "Recorded target size/SHA-256, loader provenance and current availability; [version]; "
    "or source-catalog counts and scope with catalog"
)

RUNTIME_MAPPING_WRITES = frozenset((
    "runtime-task-start", "runtime-task-end", "runtime-map", "runtime-map-snapshot",
    "runtime-unmap", "runtime-map-checkpoint", "runtime-map-restore",
))
RUNTIME_MAPPING_METHODS = RUNTIME_MAPPING_WRITES | frozenset((
    "runtime-objects", "runtime-tasks", "runtime-mappings", "runtime-resolve", "runtime-mapping-events",
))


def _runtime_mapping_parameters(method, params):
    """CLI definitions are bounded data, never a recipe to execute."""
    if "definition_file" not in params:
        return params
    if method not in RUNTIME_MAPPING_WRITES or set(params) != {"definition_file"}:
        raise ValueError("runtime mapping definition_file cannot be combined with other parameters")
    path = Path(params["definition_file"])
    maximum = 4 * 1024 * 1024
    if not path.is_file() or path.stat().st_size > maximum:
        raise ValueError("expected one runtime mapping JSON definition file at most 4 MiB")
    with path.open("rb") as stream:
        raw = stream.read(maximum + 1)
    if len(raw) > maximum:
        raise ValueError("runtime mapping definition exceeds 4 MiB")
    def unique(pairs):
        result = {}
        for name, value in pairs:
            if name in result:
                raise ValueError("duplicate runtime mapping definition key: " + name)
            result[name] = value
        return result
    def finite(value):
        raise ValueError("nonfinite runtime mapping definition value: " + value)
    definition = json.loads(raw.decode("utf-8"), object_pairs_hook=unique, parse_constant=finite)
    if not isinstance(definition, dict):
        raise ValueError("runtime mapping definition must be a JSON object")
    if "project" in definition or "definition_file" in definition:
        raise ValueError("runtime mapping definition cannot override project or definition_file")
    return definition


METHODS.update({
    'runtime-objects': 'List source-bound LE objects or mapped regions for runtime relationships; [version]',
    'runtime-task-start': 'Record a fresh task incarnation; run,external_id,evidence,[version,capture_epoch]',
    'runtime-task-end': 'End one task incarnation without deleting history; task,evidence',
    'runtime-map': 'Record a caller-supplied bounded object relationship; task,object_id,object_offset,length,linear_start,evidence,[physical_start,selector,mapping_context,replace]',
    'runtime-map-snapshot': "Bind only a local snapshot's compared object extent; task,snapshot,object_id,object_offset,length,[snapshot_offset,replace]",
    'runtime-unmap': 'Close explicitly selected active binding lifetimes; task,bindings,evidence',
    'runtime-map-checkpoint': "Record the selected task's current binding set; task,evidence",
    'runtime-map-restore': 'Restore a same-task checkpoint as fresh binding lifetimes; task,checkpoint,evidence',
    'runtime-mappings': "Inspect a task's current or historical recorded relationships; task,[at,offset,limit]",
    'runtime-tasks': 'Page persisted task incarnations; [run,offset,limit]',
    'runtime-resolve': 'Return every matching bounded relationship without guessing ownership; task,address,[space,at,selector]',
    'runtime-mapping-events': 'Page append-only task mapping history; task,[after,limit]',
})

RUNTIME_MAPPING_WRITES = frozenset((
    "runtime-task-start", "runtime-task-end", "runtime-map", "runtime-map-snapshot",
    "runtime-unmap", "runtime-map-checkpoint", "runtime-map-restore",
))
RUNTIME_MAPPING_METHODS = RUNTIME_MAPPING_WRITES | frozenset((
    "runtime-objects", "runtime-tasks", "runtime-mappings", "runtime-resolve", "runtime-mapping-events",
))


def _runtime_mapping_parameters(method, params):
    """CLI definitions are bounded data, never a recipe to execute."""
    if "definition_file" not in params:
        return params
    if method not in RUNTIME_MAPPING_WRITES or set(params) != {"definition_file"}:
        raise ValueError("runtime mapping definition_file cannot be combined with other parameters")
    path = Path(params["definition_file"])
    maximum = 4 * 1024 * 1024
    if not path.is_file() or path.stat().st_size > maximum:
        raise ValueError("expected one runtime mapping JSON definition file at most 4 MiB")
    with path.open("rb") as stream:
        raw = stream.read(maximum + 1)
    if len(raw) > maximum:
        raise ValueError("runtime mapping definition exceeds 4 MiB")
    def unique(pairs):
        result = {}
        for name, value in pairs:
            if name in result:
                raise ValueError("duplicate runtime mapping definition key: " + name)
            result[name] = value
        return result
    def finite(value):
        raise ValueError("nonfinite runtime mapping definition value: " + value)
    definition = json.loads(raw.decode("utf-8"), object_pairs_hook=unique, parse_constant=finite)
    if not isinstance(definition, dict):
        raise ValueError("runtime mapping definition must be a JSON object")
    if "project" in definition or "definition_file" in definition:
        raise ValueError("runtime mapping definition cannot override project or definition_file")
    return definition


def source_catalog_request(method, params):
    """Select the source-catalog API only when its catalog argument is present."""
    return (
        method in SOURCE_METHODS
        and isinstance(params, dict)
        and (method != "source-info" or "catalog" in params)
    )


# Keep method names and parameter lists in the default response. Additional
# backend conditions are available separately, even on a small output budget.
_METHOD_NOTES = {
    "debug-launch": "New DOS COM/MZ launches default to the reviewed QEMU executable (FDISBULL_QEMU_DOS). Supply executable for explicit backends, including dosbox for recovery. No automatic retry.",
    "debug-breakpoint": "Rust-DOS supports instruction, layered, dosbox-rep, rep-element and rep-boundary views. For instruction use max_steps=1..10000 and max_string_bytes=1..65535. Native ranges watch r, w or rw for up to 10000 instructions. Check native_range.max_ranges.",
    "debug-trace": "Use before-last to leave the last instruction pending. The Rust-DOS layered view separates native runs and stopped substitutions.",
    "debug-click-frame": "Set cell_grid=[columns,rows]. DOSBox-X and Rust-DOS support placement=center (default) or dosbox on supported grids. QEMU requires delivery=observed-int33 and session_id when supplying expected mode or frame.",
    "debug-frame-probe": "Use cell_grid=[columns,rows] for centers, pixel coordinates and six high bits per RGB channel. mode13h=true reads A000 separately for a known 320x200 linear VGA layout.",
    "debug-trace-until": "QEMU supports initial-dos or bound embedded-le. DOSBox and real or V86 Rust-DOS can take an input action.",
    "debug-scene-click": "QEMU requires delivery=observed-int33, session_id, mode_id and frame_id. Position the cursor first or use position_cursor=true for CuteMouse. Full motion evidence permits one declared pixel popup with handle_popups=true.",
    "debug-timeline-rewind": "DOSBox supports partial policy. QEMU DOS and CHIP-8 support timeline, point and timeout_ms.",
    "debug-timeline-advance": "CHIP-8 samples at 60 Hz. Rust-DOS supports guest-ms, step or negotiated retrace sampling.",
    "doctor": "For a QEMU DOS guest restore, provide freedos_runtime, dos_mcopy and qemu_checkpoint_tool together. native_extensions is Rust-DOS only.",
    "debug-hook": "Inspect stop.causing_instruction and stop.resume_pc after a DOS hook redirect.",
    "debug-fork-state": "QEMU also supports dos_boot_image, dos_mcopy, dos_directory, dos_arguments, dos_startup_batch, dos_file_mode, freedos_runtime, qemu_firmware, qemu_transport, qemu_clock, qemu_checkpoint_tool and qemu_disk_read_profile.",
    "debug-frame-advance": "Use guest-ms, step or negotiated retrace sampling with Rust-DOS. CHIP-8 samples at 60 Hz.",
    "debug-spectator": "QEMU opens with enabled=true. Choose preview=stopped-surface, retained-source or native-window.",
    "debug-mouse-move-mapped": "Requires mapped_mouse_motion and the retained display and VGA state. Supply your own scale.",
    "debug-video-frame-state-observe": "Requires video_frame_state_observe. A token also requires native_stopped_control.",
    "debug-timeline-start": "CHIP-8 deltas preserve 60 Hz samples.",
    "debug-workflow-observe": "For QEMU frame clicks, position_cursor checks the plan without moving.",
    "debug-run": "For QEMU DOS, guest_ms requests one virtual interval in 1..60000. Omit fast_forward or set false. Active hooks require stop_on_hook=true. Check outcome and input_delivery before continuing. Without guest_ms the original run controls apply.",
    "debug-step": "DOSBox-X and Rust-DOS support into and a single qualified over. QEMU over supports real16 near CALL or NEXT. Mapped DOS also supports direct Jcc, JCXZ, JMP, near C3 RET, INT 10h mode 13h or query, INT 16h AH=01h with an empty queue, printable front key or arrow, INT 16h AH=00h with exactly one such key, INT 1Ah AH=00h with stable ticks and pinned CuteMouse INT 33h position. Stops do not prove instruction retirement.",
    "debug-delta-record": "The DOSBox boundary is next fetch. Wine reports completed instructions. QEMU DOS and CHIP-8 observe stops without proving retirement.",
    "debug-load-state": "Rust-DOS can check the expected hash and ordered layer IDs.",
    "debug-dos-source-admit": "The protected32 LE/GDT/fixup check leaves the MZ binding unchanged.",
    "debug-compare-experiment": "Compare the same script from one full checkpoint. Native DOS and CHIP-8 require final full baseline recovery.",
    "debug-delta-rewind": "After selected CPU/RAM undo, native DOS and CHIP-8 require full recovery before resuming.",
    "debug-block-service": "Commit and cancel send one typed guest reply.",
    "debug-delta-start": "Native DOS and CHIP-8 accept selected registers. Keep the full recovery anchor.",
    "debug-timeline-image": "Rust-DOS also supports first_observed when retained, including after rewind.",
    "debug-text-act": "QEMU supports projected frame clicks or runtime keyboard presses.",
    "debug-import-call": "Optional Set/GetLastError implementation proof.",
    "debug-scene-act": "Use guest_ms for QEMU scene-3.",
    "debug-click": "QEMU requires delivery=observed-int33 and the retained session_id, mode_id and frame_id.",
}


def _method_help(params):
    name = params.pop("method", None)
    details = params.pop("details", False)
    if params or type(details) is not bool:
        raise ValueError("help accepts method or Boolean details")
    if name is not None and (not isinstance(name, str) or name not in METHODS or details):
        raise ValueError("Specify a known method without details")
    methods = METHODS
    if details or name is not None:
        selected = METHODS if details else [name]
        methods = {key: " ".join((METHODS[key], _METHOD_NOTES.get(key, ""))).rstrip()
                   for key in selected}
    return {
        "application": "fDisBull",
        "version": __version__,
        "protocol": "JSON lines, one response per request; not MCP/JSON-RPC",
        "methods": methods,
    }


def invoke(method, params, debugger=None):
    if method not in METHODS:
        raise ValueError(f"unknown method: {method}")
    if not isinstance(params, dict):
        raise ValueError("params must be an object")
    p = dict(params)
    if method == "help":
        return _method_help(p)
    if method == "chip8-packages":
        from .chip8_packages import catalog
        if p:
            raise ValueError("chip8-packages accepts no parameters")
        return catalog()
    if source_catalog_request(method, p):
        from .source_api import invoke as source_invoke

        return source_invoke(method, p)
    if method.startswith("uil-"):
        from .uil_api import invoke_common

        return invoke_common(method, p)
    if method in ("output-info", "output-read", "output-select", "output-export"):
        policy = current_output_policy()
        artifact = p.pop("artifact")
        store = policy.store()
        if method == "output-info":
            if p:
                raise ValueError("output-info accepts only artifact")
            return store.info(artifact)
        if method == "output-read":
            offset = p.pop("offset", 0)
            length = p.pop("length", 1024)
            if p:
                raise ValueError("unknown output-read parameter")
            if (
                type(length) is not int
                or length < 1
                or ((length + 2) // 3) * 4 + 2048 > policy.max_inline_bytes
            ):
                raise ValueError("requested range exceeds the inline output budget")
            return store.read(artifact, offset=offset, length=length)
        if method == "output-select":
            pointer = p.pop("pointer", "")
            maximum = p.pop("max_bytes", 16384)
            if p:
                raise ValueError("unknown output-select parameter")
            if (
                not isinstance(pointer, str)
                or len(json.dumps(pointer, ensure_ascii=True))
                > policy.max_inline_bytes - 2048
            ):
                raise ValueError("pointer exceeds the inline output budget")
            result = store.select(artifact, pointer=pointer, max_bytes=maximum)
            if (
                len(
                    json.dumps(
                        result, ensure_ascii=True, separators=(",", ":")
                    ).encode()
                )
                + 1024
                > policy.max_inline_bytes
            ):
                result = {
                    k: v
                    for k, v in result.items()
                    if k not in ("value", "selected_bytes")
                }
                result.update(complete=False, reason="selection_too_large")
            return result
        output = p.pop("output")
        if p:
            raise ValueError("unknown output-export parameter")
        return store.export(artifact, output)
    if method == "agent-skill":
        skill_supplied = "skill" in p
        skill = p.pop("skill", DEFAULT_AGENT_SKILL)
        listing = p.pop("list", False)
        reference = p.pop("reference", None)
        index = p.pop("index", False)
        if p:
            raise ValueError("agent-skill accepts only skill, list, index or reference")
        if not isinstance(skill, str) or skill not in AGENT_SKILLS:
            raise ValueError("unknown bundled skill name")
        if type(listing) is not bool:
            raise ValueError("list must be boolean")
        if type(index) is not bool:
            raise ValueError("index must be boolean")
        if listing and (skill_supplied or index or reference is not None):
            raise ValueError("list cannot be combined with skill, index or reference")
        if index and reference is not None:
            raise ValueError("index and reference are mutually exclusive")
        if listing:
            return {
                "format": "fdisbull-skill-catalog-1",
                "default_skill": DEFAULT_AGENT_SKILL,
                "skills": [
                    {"name": name, "purpose": item["purpose"], "entrypoint": "SKILL.md"}
                    for name, item in AGENT_SKILLS.items()
                ],
            }
        guides = AGENT_SKILLS[skill]["guides"]
        if index:
            return {
                "name": skill,
                "format": "fdisbull-skill-index-1",
                "entrypoint": "SKILL.md",
                "guides": [
                    {"reference": name, "purpose": purpose}
                    for name, purpose in guides.items()
                ],
            }
        if reference is not None and (
            not isinstance(reference, str) or reference not in guides
        ):
            raise ValueError("unknown bundled skill reference")
        from importlib.resources import files

        root = files("fdisbull").joinpath("skills", skill)
        resources = (reference,) if reference is not None else tuple(guides)
        return {
            "name": skill,
            "files": {
                n: root.joinpath(n).read_text(encoding="utf-8") for n in resources
            },
        }
    if method == "media-modules":
        from .media import media_modules

        if p:
            raise ValueError("media-modules takes no parameters")
        return media_modules()
    if method == "intake-inventory":
        from .intake import intake_inventory

        return intake_inventory(**p)
    if method in ("format-modules", "file-identify"):
        from .format_registry import format_catalog, identify_file

        return (format_catalog if method == "format-modules" else identify_file)(**p)
    if method == "smk-frame":
        from .smacker import frame_smk

        return frame_smk(**p)
    if method == "mve-frame":
        from .mve import frame_mve

        return frame_mve(**p)
    if method == "capture-audit":
        from .capture_audit import audit_capture

        return audit_capture(**p)
    if method in ("media-inspect", "media-extract"):
        from .media import inspect_media, extract_media

        return (inspect_media if method == "media-inspect" else extract_media)(**p)
    if method == "media-decode":
        from .media import decode_media

        return decode_media(**p)
    if method == "dinopark-animate":
        from .dinopark_media import simulate_animation

        return simulate_animation(**p)
    if method in ("gog-list", "gog-unpack"):
        from .gog_unpack import list_gog, unpack_gog

        return (list_gog if method == "gog-list" else unpack_gog)(**p)
    if method == "omf-catalog":
        from .omf_catalog import omf_signatures

        path = Path(p.pop("path"))
        if not path.is_file() or path.stat().st_size > 16 * 1024 * 1024:
            raise ValueError("OMF library must be at most 16 MiB")
        return omf_signatures(path.read_bytes(), source=str(path), **p)
    if method == "dos-services":
        from .dos_services import service_catalog, describe_interrupt

        vector = p.pop("vector", None)
        registers = p.pop("registers", {})
        ax = p.pop("ax", None)
        if p or not isinstance(registers, dict):
            raise ValueError("dos-services expects vector, registers and optional ax")
        if vector is None:
            if registers or ax is not None:
                raise ValueError("registers/ax require a vector")
            return service_catalog()
        from .project import integer

        vector = integer(vector, "vector", 0, 255)
        if ax is not None:
            ax = integer(ax, "ax", 0, 65535)
            if "ax" in registers and registers["ax"] != ax:
                raise ValueError("conflicting AX selectors")
            registers = {**registers, "ax": ax}
        return describe_interrupt(vector, registers)
    if method == "doctor":
        from .doctor import doctor

        return doctor(**p)
    if method == "preflight":
        from .preflight import preflight

        return preflight(**p)
    if method == "capabilities":
        from .capabilities import capabilities

        return capabilities(**p)
    if method == "dos-profile":
        from .qemu_dos import prepare_dos_profile

        return prepare_dos_profile(**p)
    if method == "dos-migration":
        from .dos_migration import migration_status

        return migration_status(**p)
    if method in ("rtlink-inspect", "rtlink-extract", "rtlink-disasm"):
        from .rtlink_json import disassemble_rtlink, extract_rtlink, inspect_rtlink

        operation = {
            "rtlink-inspect": inspect_rtlink,
            "rtlink-extract": extract_rtlink,
            "rtlink-disasm": disassemble_rtlink,
        }[method]
        return operation(**p)
    if method == "freedos-runtime-info":
        from .freedos_runtime import runtime_info

        return runtime_info(**p)
    if method == "freedos-runtime-prepare":
        import subprocess
        from .freedos_runtime import prepare_runtime

        try:
            return prepare_runtime(**p)
        except subprocess.SubprocessError as error:
            raise ValueError("FreeDOS runtime preparation failed: " + str(error)) from error
    if method in ("macos-snapshot", "macos-session", "macos-session-recover"):
        from .macos_capture import NativeCapture

        native = NativeCapture()
        if method == "macos-snapshot":
            if set(p) != {"bundle_id"} or not isinstance(p["bundle_id"], str):
                raise ValueError("macos-snapshot requires only bundle_id")
            return native("snapshot", **p)
        from .macos_session import run_session, recover_session

        return (run_session if method == "macos-session" else recover_session)(
            native=native, **p
        )
    if method in ("decoder-modules", "module-analyze", "module-lift"):
        from .decoder_modules import analyze_input, builtin_registry, lift_input

        registry = builtin_registry()
        if method == "decoder-modules":
            if p:
                raise ValueError("decoder-modules takes no parameters")
            return {
                "format": "fdisbull-decoder-modules-1",
                "modules": registry.catalog(),
                "registration": "explicit trusted in-process objects; no automatic imports",
            }
        identity, path = p.pop("module"), p.pop("path")
        limit = p.pop("max_instructions", 40 if method == "module-analyze" else 128)
        if method == "module-analyze":
            address = p.pop("address", None)
            if p.get("function_index") is None:
                p.pop("function_index", None)
            return analyze_input(
                registry.open(identity, path, **p),
                address=address,
                max_instructions=limit,
            )
        state_file = p.pop("state_file", None)
        if state_file is not None:
            if "initial_state" in p:
                raise ValueError("supply initial_state or state_file, not both")
            with Path(state_file).open("rb") as handle:
                raw = handle.read(65537)
            if len(raw) > 65536:
                raise ValueError("initial state exceeds 64 KiB")
            p["initial_state"] = json.loads(raw)
        initial_state = p.pop("initial_state")
        call_depth = p.pop("max_call_depth", None)
        control_flow, allow_opaque = (
            p.pop("control_flow", None),
            p.pop("allow_opaque", None),
        )
        effect_profile = p.pop("effect_profile", None)
        return lift_input(
            registry.open(identity, path, **p),
            initial_state=initial_state,
            max_instructions=limit,
            max_call_depth=call_depth,
            control_flow=control_flow,
            allow_opaque=allow_opaque,
            effect_profile=effect_profile,
        )
    if method in ("zmachine-disasm", "zmachine-analyze"):
        from .zmachine_analysis import analyze_story, disassemble_story

        operation = disassemble_story if method == "zmachine-disasm" else analyze_story
        return operation(**p)
    if method in (
        "le-driver-inspect",
        "le-driver-disasm",
        "qemm-config",
        "qemm-profile",
        "qpi-probe",
        "qpi-report",
    ):
        from .qemm_tools import invoke as qemm_invoke

        return qemm_invoke(method, p)
    if method in (
        "desqview-profile",
        "desqview-probe",
        "desqview-report",
        "desqview-module-inspect",
    ):
        from .desqview_runtime import invoke as desqview_invoke

        return desqview_invoke(method, p)
    if method in ('zmachine-udc-capture', 'zmachine-udc-compile'):
        from .zmachine_udc import capture_zmachine_definition, compile_zmachine_definition
        if method == 'zmachine-udc-capture':
            from .zmachine import MAX_STORY_FILE
            path = p.pop('path')
            with Path(path).open('rb') as stream:
                story = stream.read(MAX_STORY_FILE + 1)
            return capture_zmachine_definition(story, **p)
        for field in ('definition', 'edits', 'assumptions'):
            filename = p.pop(field + '_file', None)
            if filename is not None:
                path = Path(filename)
                if field in p or not path.is_file() or path.stat().st_size > 4*1024*1024:
                    raise ValueError('expected one JSON argument file at most 4 MiB')
                with path.open('rb') as stream:
                    payload = stream.read(4*1024*1024 + 1)
                if len(payload) > 4*1024*1024:
                    raise ValueError('JSON argument file exceeds 4 MiB')
                p[field] = json.loads(payload)
        return compile_zmachine_definition(**p)

    from .project import Project, number

    for field in ("base", "entry"):
        if field in p and p[field] is not None:
            p[field] = number(p[field])
    if method == "analyze-module":
        from .modules import analyze_module

        return analyze_module(**p)
    if method == "decoder-check":
        from .decoder_check import compare_decoders

        data = p.pop("data")
        if not isinstance(data, str):
            raise ValueError("data must be hexadecimal bytes")
        return compare_decoders(bytes.fromhex(data), **p)
    if method in ("ghidra-arm64", "macos-observe"):
        import hashlib

        project = p.pop("project", None)
        version = p.pop("version", 1)
        if not project:
            raise ValueError("project path is required")
        if type(version) is not int or version != 1:
            raise ValueError(
                "macOS native probes currently require the original byte version 1"
            )
        path = Path(p.pop("path" if method == "ghidra-arm64" else "executable"))
        if not path.is_file() or not 0 < path.stat().st_size <= 64 * 1024 * 1024:
            raise ValueError("expected a nonempty Mach-O source file at most 64 MiB")
        with path.open("rb") as stream:
            checked_bytes = stream.read(64 * 1024 * 1024 + 1)
        if not 0 < len(checked_bytes) <= 64 * 1024 * 1024:
            raise ValueError("Mach-O source grew beyond the 64 MiB probe limit")
        with Project(project) as db:
            state = db.status(version=version)
            source = db.source_info(version=version)
        if (
            state["format"] != "Mach-O"
            or state["arch"] != "arm64"
            or state["bits"] != 64
        ):
            raise ValueError("project must contain a Mach-O ARM64 image")
        identity = source["identity"]
        if not source["verified"] or path.stat().st_size != identity["size"]:
            raise ValueError(
                "original source identity is unavailable or does not match this file"
            )
        if hashlib.sha256(checked_bytes).hexdigest() != identity["sha256"]:
            raise ValueError(
                "probe file does not match the recorded original source hash"
            )
        if method == "ghidra-arm64":
            from .ghidra_arm64 import probe_macho_arm64

            try:
                result = probe_macho_arm64(path, p.pop("addresses"), **p)
            except RuntimeError as error:
                raise ValueError(str(error)) from error
        else:
            from .macos_lldb import observe_macos_arm64_launch

            result = observe_macos_arm64_launch(path, **p)
        observed_hash = (
            result.get("source_sha256")
            if method == "ghidra-arm64"
            else (result.get("source") or {}).get("sha256")
        )
        if observed_hash != identity["sha256"]:
            raise ValueError(
                "native probe source changed or could not be verified against the project"
            )
        result["fdisbull_project"] = {
            "version": version,
            "mapped_sha256": state["version"]["sha256"],
            "source_sha256": identity["sha256"],
        }
        return result
    if method == "managed" and "path" in p:
        from .managed import inspect_managed, disassemble_managed

        path = Path(p.pop("path"))
        if not path.is_file() or not 0 < path.stat().st_size <= 64 * 1024 * 1024:
            raise ValueError("expected one nonempty input file at most 64 MiB")
        with path.open("rb") as stream:
            data = stream.read(64 * 1024 * 1024 + 1)
        token = p.pop("token", None)
        if token is not None:
            return disassemble_managed(data, token, **p)
        if p:
            raise ValueError("unexpected managed inspection options")
        return inspect_managed(data)
    if method == "agi-logic":
        from .agi import inspect_logic

        return inspect_logic(**p)
    if method == "structure-scan":
        from .structure_discovery import scan_to_directory
        return scan_to_directory(**p)
    if method == "structure-intents":
        from .structure_intents import draft_file
        return draft_file(**p)
    if method == "structure-compose":
        from .structure_intents import composition_file
        return composition_file(**p)
    if method == "structure-trace":
        from .structure_intents import audit_files
        return audit_files(**p)
    if method == "structure-compare":
        from .structure_intents import compare_files
        return compare_files(**p)
    if method == "structure-episode":
        from .structure_intents import read_json
        from .structure_events import classify_episode
        if set(p)!={"episode"}:raise ValueError("expected episode file")
        return classify_episode(read_json(p["episode"]))
    if method == "structure-info":
        from .structure_discovery import read_findings
        return read_findings(**p)
    if method == "agi-scenes":
        from .agi_scenes import inspect_scenes

        return inspect_scenes(**p)
    if method == "kq1-bow-intents":
        from .kq1_bow import export_bow

        return export_bow(**p)
    if method == "kq1-bow-evaluate":
        from .court_adapter import evaluate_bow

        return evaluate_bow(**p)
    if method == "disc-inspect":
        from .disc import inspect_disc_path

        return inspect_disc_path(**p)
    if method == "console-udc":
        from .console_udc import compile_console_path

        return compile_console_path(**p)
    if method == "rom-game-lift":
        from .udl_miniplanets_full import lift_game_path

        return lift_game_path(**p)
    if method.startswith("nes-multicart-"):
        from . import nes_multicart

        if method == "nes-multicart-profiles":
            if p:
                raise ValueError("nes-multicart-profiles accepts no parameters")
            return nes_multicart.multicart_profiles()
        handler = {
            "nes-multicart-inspect": nes_multicart.inspect_multicart_path,
            "nes-multicart-build": nes_multicart.build_multicart,
        }.get(method)
        if handler is not None:
            return handler(**p)
    if method.startswith("genesis-replay-"):
        from . import udc_genesis

        if method == "genesis-replay-profiles":
            if p:
                raise ValueError("genesis-replay-profiles accepts no parameters")
            return udc_genesis.translation_profiles()
        handler = {
            "genesis-replay-source": udc_genesis.inspect_translation_source,
            "genesis-replay-export": udc_genesis.write_translation,
            "genesis-replay-inspect": udc_genesis.inspect_translation_bundle,
            "genesis-replay-build": udc_genesis.replay_translation,
        }.get(method)
        if handler is not None:
            return handler(**p)
    if method == "shadowrun-snes-build":
        from .shadowrun_snes_macos import build

        return build(**p)
    if method.startswith("shadowrun-ai-"):
        from . import shadowrun_ai

        if method == "shadowrun-ai-profiles":
            if p:
                raise ValueError("shadowrun-ai-profiles accepts no parameters")
            return shadowrun_ai.profiles()
        if method == "shadowrun-ai-build":
            return shadowrun_ai.build(**p)
    if method == "shadowrun-play-build":
        from .shadowrun_nes_play import build_play

        path = p.pop("path")
        return build_play(path, **p)
    if method == "shadowrun-city-export":
        from .shadowrun_city_view import export_city

        return export_city(**p)
    if method == "shadowrun-systems" or method.startswith("shadowrun-system-"):
        from . import shadowrun_systems

        if method == "shadowrun-systems":
            if p:
                raise ValueError("shadowrun-systems accepts no parameters")
            return shadowrun_systems.catalog()
        if method == "shadowrun-system-export":
            return shadowrun_systems.export_system(**p)
        if method == "shadowrun-system-inspect":
            path = p.pop("path")
            if p:
                raise ValueError("shadowrun-system-inspect accepts only path")
            return shadowrun_systems.inspect_system(path)
        if method == "shadowrun-system-build-check":
            path = p.pop("path")
            return shadowrun_systems.build_system_check(path, **p)
    if method.startswith("shadowrun-opening-"):
        from . import shadowrun_replay

        if method == "shadowrun-opening-profiles":
            if p:
                raise ValueError("shadowrun-opening-profiles accepts no parameters")
            return shadowrun_replay.profiles()
        if method == "shadowrun-opening-export":
            return shadowrun_replay.export_opening(**p)
        if method == "shadowrun-opening-inspect":
            path = p.pop("path")
            if p:
                raise ValueError("shadowrun-opening-inspect accepts only path")
            return shadowrun_replay.inspect_opening(path)
        if method == "shadowrun-opening-build":
            path = p.pop("path")
            return shadowrun_replay.build_opening(path, **p)
        if method == "shadowrun-opening-animation-build":
            path = p.pop("path")
            return shadowrun_replay.build_animated_opening(path, **p)
    if method == "console-udc-targets":
        from .console_udc import console_targets

        if p:
            raise ValueError("console-udc-targets accepts no parameters")
        return console_targets()
    if method == "rom-disasm":
        from .rom_asm import disassemble_rom_path

        return disassemble_rom_path(**p)
    if method == "rom-inspect":
        from .roms import inspect_rom_path

        path = p.pop("path")
        if p:
            raise ValueError("rom-inspect accepts only path")
        return inspect_rom_path(path)
    if method in ("identify", "inspect"):
        from .inspection import identify_header, inspect_binary

        path = Path(p.pop("path"))
        slice_arch = p.pop("slice_arch", None)
        image = p.pop("image", None)
        if (
            p
            or (method == "identify" and (slice_arch is not None or image is not None))
            or not path.is_file()
            or path.stat().st_size > 64 * 1024 * 1024
        ):
            raise ValueError("expected one regular input file at most 64 MiB")
        with path.open("rb") as stream:
            data = stream.read(64 * 1024 * 1024 + 1)
        return (
            identify_header(data)
            if method == "identify"
            else inspect_binary(data, slice_arch=slice_arch, image=image)
        )
    project = p.pop("project", None)
    if not project:
        raise ValueError("project path is required")
    if method in RUNTIME_MAPPING_METHODS:
        p = _runtime_mapping_parameters(method, p)
        with Project(project) as db:
            return getattr(db, method.replace("-", "_"))(**p)
    if method == "storage-info":
        from .target_storage import storage_report

        return storage_report(project)
    if method == "migrate-external":
        return Project.migrate_external(project, p["destination"])
    scene_offline = (
        "debug-save-scene",
        "debug-scenes",
        "debug-scene-info",
        "debug-scene-domain-audit",
        "debug-scene-overlay",
        "debug-scene-observations",
        "debug-scene-observation",
        "debug-export-scenes",
        "debug-import-scenes",
        "debug-save-workflow",
        "debug-workflow-info",
        "debug-workflow-receipts",
        "debug-save-text-projection",
        "debug-text-projection-info",
        "debug-save-spatial-map",
        "debug-spatial-map-info",
        "debug-spatial-domain-audit",
        "debug-spatial-check",
        "debug-spatial-candidates",
        "debug-spatial-route",
        "debug-spatial-overlay",
    )
    macro_offline = (
        "debug-define-macros",
        "debug-macro-sets",
        "debug-macro-info",
        "debug-export-macros",
        "debug-import-macros",
    )
    if method in scene_offline + macro_offline:
        if "definition_file" in p:
            file = Path(p.pop("definition_file"))
            if (
                method != "debug-save-scene"
                or "definition" in p
                or not file.is_file()
                or file.stat().st_size > 1024 * 1024
            ):
                raise ValueError(
                    "Expected one scene definition JSON file at most 1 MiB"
                )
            p["definition"] = json.loads(file.read_text())
        with Project(project) as db:
            return getattr(db, method.replace("-", "_"))(**p)
    if method.startswith("debug-") and method not in (
        "debug-runs",
        "debug-artifacts",
        "debug-export",
        "debug-grid",
        "debug-save-script",
        "debug-scripts",
        "debug-state-info",
        "debug-anchor-stone-info",
        "debug-fork-state",
        "debug-layer",
        "debug-layer-info",
        "debug-layers",
        "debug-events",
        "debug-experiments",
        "debug-experiment-info",
        "debug-analyze-le-tracking-trace",
        "debug-analyze-le-code",
        "debug-promote-code",
        "debug-trace-view",
        "debug-compare-runtime-code",
        "debug-compare-runtime-functions",
        "debug-compare-runtime-modules",
        "debug-recover-loader-module",
    ):
        if debugger is None:
            raise ValueError(
                "Live debugger commands require fdisbull serve or fdisbull debug; sessions close on server exit"
            )
        return debugger.invoke(method, project, p)
    if method == "import":
        binary = p.pop("path", None)
        if binary is None:
            raise ValueError("path is required for import")
        with Project.create(project, binary, **p) as db:
            return db.status()
    if method == "chip8-intake":
        from .chip8_intake import create_intake

        with create_intake(project, **p) as db:
            return db.chip8_intake_info()
    with Project(project) as db:
        if method in (
            "memory-snapshot-info",
            "memory-search-start",
            "memory-search-refine",
            "memory-search-results",
            "memory-edit-plan",
            "memory-rule-create",
            "memory-rule-info",
            "event-search-start",
            "event-search-refine",
            "event-search-results",
            "event-trace-query",
        ):
            return getattr(db, method.replace("-", "_"))(**p)
        if method in (
            "code-backings",
            "code-blocks",
            "code-layout",
            "udc-native-capture",
            "udc-native-info",
            "udc-native-compile",
            'udc-dos-define',
            'udc-dos-info',
            'udc-dos-implementation',
            'udc-dos-implementation-info',
            'udc-dos-compile',
        ):
            for field in ("assumptions", "order", "block_order", "entry_references",
                          "data", "references", "projection", "implementations"):
                filename = p.pop(field + "_file", None)
                if filename is not None:
                    path = Path(filename)
                    if (
                        field in p
                        or not path.is_file()
                        or path.stat().st_size > 4 * 1024 * 1024
                    ):
                        raise ValueError(
                            "expected one JSON argument file at most 4 MiB"
                        )
                    p[field] = json.loads(path.read_text())
            return getattr(db, method.replace("-", "_"))(**p)
        if method in BLOCK_METHODS:
            from .udc_api import invoke as invoke_block
            return invoke_block(db,method,p)
        if method in ("source-info", "source-candidate", "bind-source", "chip8-intake-info",
                      "chip8-closure-resolve", "chip8-closure-info", "chip8-source-map",
                      "chip8-source-map-info"):
            return getattr(db, method.replace("-", "_"))(**p)
        if method == "new-source-analysis":
            p["project"] = p.pop("destination")
            return db.new_source_analysis(**p)
        if method in ("proof-check", "proofs", "proof-info"):
            return getattr(db, method.replace("-", "_"))(**p)
        if method in (
            "debug-runs",
            "debug-artifacts",
            "debug-export",
            "debug-grid",
            "debug-save-script",
            "debug-scripts",
            "debug-state-info",
            "debug-anchor-stone-info",
            "debug-fork-state",
            "debug-layer",
            "debug-layer-info",
            "debug-layers",
            "debug-events",
            "debug-experiments",
            "debug-experiment-info",
            "debug-analyze-le-tracking-trace",
            "debug-analyze-le-code",
            "debug-promote-code",
            "debug-trace-view",
            "debug-compare-runtime-code",
            "debug-compare-runtime-functions",
        "debug-compare-runtime-modules",
        "debug-recover-loader-module",
            "runtime-version-info",
        ):
            return getattr(db, method.replace("-", "_"))(**p)
        if method in (
            "link-labels",
            "rename-file",
            "label-info",
            "label-links",
            "unlink-labels",
        ):
            return getattr(db, method.replace("-", "_"))(**p)
        if method == "refresh-dos-state":
            return db.refresh_dos_state(**p)
        file_methods = {
            "attach-file": "attach_file",
            "files": "external_files",
            "file-bytes": "file_bytes",
            "apply-file-type": "apply_file_type",
            "file-data": "typed_file",
            "file-reference": "file_reference",
            "file-xrefs": "file_xrefs",
        }
        if method in file_methods:
            return getattr(db, file_methods[method])(**p)
        if method == "export-types":
            output = p.pop("output", None)
            catalog = db.export_types(**p)
            if output is None:
                return catalog
            from .type_catalog import _json as catalog_json

            raw = catalog_json(catalog).encode("utf-8")
            if len(raw) > 4 * 1024 * 1024:
                raise ValueError("Type catalog exceeds 4 MiB")
            destination = Path(output).expanduser()
            with destination.open("xb") as stream:
                stream.write(raw)
            import hashlib

            return dict(
                output=str(destination),
                bytes=len(raw),
                sha256=hashlib.sha256(raw).hexdigest(),
                exported=len(catalog["types"]),
                version=catalog["source"]["version"],
            )
        if method in (
            "define-type",
            "add-signature",
            "set-summary",
            "import-signatures",
            "import-types",
        ):
            for field in ("definition", "signature", "prototype", "summary", "catalog"):
                filename = p.pop(field + "_file", None)
                if filename is not None:
                    path = Path(filename)
                    if not path.is_file() or path.stat().st_size > 4 * 1024 * 1024:
                        raise ValueError("expected a JSON file at most 4 MiB")
                    if method == "import-types":
                        with path.open("rb") as stream:
                            raw = stream.read(4 * 1024 * 1024 + 1)
                        if len(raw) > 4 * 1024 * 1024:
                            raise ValueError("expected a JSON file at most 4 MiB")
                        p[field] = json.loads(raw)
                    else:
                        p[field] = json.loads(path.read_text())
        if method in (
            "auto-analyze",
            "advanced-status",
            "function-analysis",
            "function-membership",
            "define-type",
            "apply-type",
            "types",
            "export-types",
            "import-types",
            "typed-data",
            "set-summary",
            "set-function-type",
            "capture-signature",
            "import-signatures",
            "export-signatures",
            "summaries",
            "add-signature",
            "signatures",
            "call-effects",
        ):
            return getattr(db, method.replace("-", "_"))(**p)
        if method == "memory-accesses":
            return db.memory_accesses(**p)
        if method == "refresh-facts":
            return db.refresh_facts(**p)
        if method == "render-cfg":
            from .cfg_render import render_cfg

            destination = Path(p.pop("output")).expanduser().resolve()
            protected = [
                db.path,
                Path(str(db.path) + "-wal"),
                Path(str(db.path) + "-shm"),
            ]
            if any(
                destination == item
                or (
                    destination.exists()
                    and item.exists()
                    and destination.samefile(item)
                )
                for item in protected
            ):
                raise ValueError(
                    "render output cannot overwrite a project database or SQLite sidecar"
                )
            return render_cfg(db.cfg(**p), destination)
        if method == "code-regions":
            return db.code_regions(**p)
        if method == "function-patterns":
            return db.function_patterns(**p)
        if method == "analysis-status":
            return db.analysis_status(**p)
        if method == "refresh-metadata":
            return db.refresh_metadata(**p)
        if method in (
            "info",
            "header",
            "sections",
            "imports",
            "exports",
            "strings",
            "libraries",
            "relocations",
            "linkage",
        ):
            return db.information(topic="summary" if method == "info" else method, **p)
        if method == "recover-imports":
            return db.recover_imports(**p)
        if method == "rename":
            p["text"] = p.pop("name")
            return db.annotate(kind="name", **p)
        if method == "comment":
            return db.annotate(kind="comment", **p)
        if method == "disasm":
            return db.disassembly(**p)
        if method == "render":
            from .render import render_snapshot

            output = p.pop("output")
            fmt = p.pop("format", None)
            if fmt is not None and (
                not isinstance(fmt, str) or fmt not in ("svg", "png")
            ):
                raise ValueError("format must be svg or png")
            destination = Path(output).expanduser().resolve()
            protected = [
                db.path,
                Path(str(db.path) + "-wal"),
                Path(str(db.path) + "-shm"),
            ]
            if any(
                destination == item
                or (
                    destination.exists()
                    and item.exists()
                    and destination.samefile(item)
                )
                for item in protected
            ):
                raise ValueError(
                    "render output cannot overwrite a project database or SQLite sidecar"
                )
            snapshot = db.disassembly(**p)
            if not snapshot["instructions"]:
                raise ValueError(
                    "no stored instructions at this address; run analyze first"
                )
            return render_snapshot(snapshot, destination, fmt)
        return getattr(db, method)(**p)


def public_addresses(value, field=None):
    # This receipt has typed physical-RAM selections shared by Python, JSON
    # and nested scripts. Keep its observed evidence unchanged on every route.
    if (isinstance(value, dict) and (value.get("format") == "fdisbull-source-raster-state-observation-1"
            or value.get("schema") == "fdisbull-qemu-agi-scene-observation-1")):
        return value
    address_fields = {
        "address",
        "virtual_address",
        "entrypoint",
        "imagebase",
        "target",
        "start",
        "end",
        "source",
        "concrete_target",
        "interval_start",
        "interval_end",
        "possible_start",
        "possible_end",
        "slot",
        "stub",
        "slot_address",
        "stub_address",
        "storage_address",
        "resolver_address",
        "source_address",
        "target_address",
        "next_address",
    }
    if isinstance(value, dict):
        return {key: public_addresses(item, key) for key, item in value.items()}
    if isinstance(value, list):
        return [
            public_addresses(
                item, "address" if field in ("addresses", "stub_addresses") else None
            )
            for item in value
        ]
    if (
        field in address_fields
        and isinstance(value, int)
        and not isinstance(value, bool)
    ):
        return hex(value)
    return value


def _dos_checkpoint_failure(request, error):
    """Expose only the committed artifact reference, never a live binding."""
    if not isinstance(request, dict):
        return None
    method = request.get("method")
    if method in ("debug-save-state", "debug-save-anchor-stone"):
        expected = "artifact_persisted"
    elif method in ("debug-load-state", "debug-load-anchor-stone"):
        expected = "replacement_verified"
    else:
        return None
    value = getattr(error, "_dos_checkpoint_effect", None)
    if type(value) is not tuple or len(value) != 3 or value[0] != expected:
        return None
    import re
    _, artifact, digest = value
    if (type(artifact) is not str or not re.fullmatch("[0-9a-f]{32}", artifact)
            or type(digest) is not str or not re.fullmatch("[0-9a-f]{64}", digest)):
        return None
    failed = any(hasattr(error, key) for key in ("machine_cleanup_error", "new_machine_cleanup_error"))
    return dict(format="fdisbull-qemu-dos-checkpoint-failure-1", effect=expected,
                artifact=artifact, sha256=digest, retry_safe=False, live_owner_confirmed=False,
                cleanup="close_failed" if failed else "close_returned")


def _workspace_failure(request, error, observed):
    """Return only recognized file effects, never a raw execution or observer binding."""
    result = _workspace_effects(request, error, observed)
    cleanup = getattr(error, 'workspace_close_error', None)
    if isinstance(result, dict) and isinstance(cleanup, dict) and 'close_error' not in result:
        return dict(result, close_error=cleanup)
    return result


def _workspace_effects(request, error, observed):
    method = request.get("method") if isinstance(request, dict) else None
    if method in ("debug-run", "debug-workspace-seal"):
        receipt = getattr(error, "workspace_keep_receipt", None)
        if (isinstance(receipt, dict) and receipt.get("format") == "fdisbull-qemu-keep-failure-1"
                and receipt.get("publication") == "do not replay"):
            return receipt
    if method in ("debug-workspace-provenance-start", "debug-workspace-keep-policy",
                  "debug-workspace-provenance-stop"):
        receipt = getattr(error, "workspace_witness_receipt", None)
        if (isinstance(receipt, dict) and receipt.get("format") == "fdisbull-qemu-witness-failure-1"
                and receipt.get("operation") == method.removeprefix("debug-workspace-")
                and receipt.get("publication") == "do not replay"):
            return receipt
    if not isinstance(observed, dict):
        return None
    kind = observed.get("format")
    # The outer deadline can expire just after the operation returns. In that
    # case the exception carries a completed result, including its receipt.
    if isinstance(error, TimeoutError) and "publication" not in observed:
        if (method == "debug-workspace-provenance-capture"
                and kind in ("fdisbull-dos-guest-create-1", "fdisbull-dos-save-operations-1")
                and observed.get("kind") == "workspace-guest-create-provenance"
                and observed.get("guest_create_provenance") is True
                and all(isinstance(observed.get(k), str) and observed[k]
                        for k in ("artifact", "generation", "sha256"))):
            reference = {k: observed[k] for k in ("kind", "artifact", "generation", "sha256", "format")}
            return dict(reference, guest_create_provenance=True, receipt_persisted=True,
                        export_published=False, publication="do not replay")
        if (method in ("debug-workspace-keep-policy", "debug-workspace-provenance-start",
                       "debug-workspace-provenance-stop")
                and kind == "fdisbull-dos-save-witness-checkpoint-1"
                and isinstance(observed.get("binding"), dict) and isinstance(observed.get("native"), dict)
                and isinstance(observed["binding"].get("path"), str)
                and type(observed["native"].get("active")) is bool):
            return dict(format="fdisbull-qemu-witness-failure-1", path=observed["binding"]["path"],
                        operation=method.removeprefix("debug-workspace-"), publication="do not replay",
                        policy=observed["binding"].get("policy_id"), active_at_return=observed["native"]["active"])
        if (method in ("debug-workspace-export", "debug-workspace-keep")
                and kind == "fdisbull-dos-workspace-generation-1"
                and observed.get("durable") is True and isinstance(observed.get("artifact"), str)):
            return dict(observed, receipt_persisted=True, publication="do not replay")
        if (method == "debug-workspace-save-output" and kind == "fdisbull-qemu-workspace-output-1"
                and isinstance(observed.get("artifact"), str) and "export" in observed):
            return dict(observed, receipt_persisted=True, publication="do not replay")
        if method in ("debug-run", "debug-workspace-seal"):
            saved = observed.get("save_keep") if method == "debug-run" else observed
            if (isinstance(saved, dict) and isinstance(saved.get("workspace"), dict)
                    and saved["workspace"].get("format") == "fdisbull-qemu-workspace-1"):
                from .qemu_workspace import _keep_failure_receipt
                return _keep_failure_receipt(saved, saved.get("policy" if method == "debug-run" else "keep_policy"))
    if (method in ("debug-workspace-export", "debug-workspace-keep")
            and kind == "fdisbull-dos-workspace-generation-1"
            and observed.get("publication") == "uncertain; do not replay"):
        return observed
    if (method == "debug-workspace-save-output" and kind == "fdisbull-qemu-workspace-output-1"
            and observed.get("receipt_persisted") is False and "checkpoint" in observed):
        return observed
    if (method == "debug-workspace-provenance-capture" and kind == "fdisbull-dos-guest-create-1"
            and observed.get("export_published") is False and observed.get("receipt_persisted") is False
            and "checkpoint" in observed):
        return observed
    return None


def respond(request, default_project=None, debugger=None):
    request_id = None
    policy = None
    try:
        policy = current_output_policy()
        if not isinstance(request, dict) or not isinstance(request.get("method"), str):
            raise ValueError(
                "request must be an object with method and optional params/id"
            )
        request_id = validate_request_id(request.get("id"))
        params = request.get("params", {})
        standalone = source_catalog_request(request["method"], params) or (
            request["method"]
            in (
                "uil-check",
                "uil-catalog",
                "uil-run",
                "uil-compile",
                "uil-link",
                "uil-components",
                "uil-build",
                "uil-seal",
                "uil-desktop",
                "uil-desktop-build",
                "uil-desktop-seal",
                "uil-fold",
                "uil-expand",
                "capture-audit",
                "macos-snapshot",
                "macos-session",
                "macos-session-recover",
                "capabilities",
                "dos-profile",
                "dos-migration",
                "rtlink-inspect",
                "rtlink-extract",
                "rtlink-disasm",
                "media-modules",
                "format-modules",
                "intake-inventory",
                "chip8-packages",
                "file-identify",
                "smk-frame",
                "mve-frame",
                "media-inspect",
                "media-extract",
                "media-decode",
                "dinopark-animate",
                "agent-skill",
                "identify",
                "inspect",
                "help",
                "decoder-check",
                "doctor",
                "dos-services",
                "omf-catalog",
                "gog-list",
                "gog-unpack",
                "agi-logic",
                "decoder-modules",
                "module-analyze",
                "module-lift",
                "zmachine-disasm",
                "zmachine-analyze",
                "zmachine-udc-capture",
                "zmachine-udc-compile",
                "le-driver-inspect",
                "le-driver-disasm",
                "qemm-config",
                "qemm-profile",
                "qpi-probe",
                "qpi-report",
                "desqview-profile",
                "desqview-probe",
                "desqview-report",
                "desqview-module-inspect",
                "output-info",
                "output-read",
                "output-select",
                "output-export",
            )
            or request["method"] == "managed"
            and isinstance(params, dict)
            and "path" in params
        )
        standalone = standalone or request["method"] in {
            "console-udc",
            "console-udc-targets",
            "disc-inspect",
            "genesis-replay-build",
            "genesis-replay-export",
            "genesis-replay-inspect",
            "genesis-replay-profiles",
            "genesis-replay-source",
            "nes-multicart-build",
            "nes-multicart-inspect",
            "nes-multicart-profiles",
            "rom-disasm",
            "rom-game-lift",
            "rom-inspect",
            "shadowrun-ai-build",
            "shadowrun-ai-profiles",
            "shadowrun-city-export",
            "shadowrun-opening-animation-build",
            "shadowrun-opening-build",
            "shadowrun-opening-export",
            "shadowrun-opening-inspect",
            "shadowrun-opening-profiles",
            "shadowrun-play-build",
            "shadowrun-snes-build",
            "shadowrun-system-build-check",
            "shadowrun-system-export",
            "shadowrun-system-inspect",
            "shadowrun-systems",
        }
        standalone = standalone or request["method"] in {
            "agi-scenes",
            "kq1-bow-intents",
            "kq1-bow-evaluate",
        }
        standalone = standalone or request["method"] in {"structure-scan", "structure-info", "structure-intents", "structure-compose", "structure-trace", "structure-compare", "structure-episode", "agi-scenes", "kq1-bow-intents", "kq1-bow-evaluate"}
        if default_project is not None and isinstance(params, dict) and not standalone:
            params = {"project": default_project, **params}
        result = invoke(request["method"], params, debugger)
        # Catalog definitions can contain enum members named "address" or
        # "target". Preserve their numeric values for exact round trips.
        if (
            request["method"] not in BLOCK_METHODS
            and request["method"] not in SOURCE_METHODS
            and request["method"] != "export-types"
            and not request["method"].startswith("uil-")
        ):
            result = public_addresses(result)
        value = {"id": request_id, "ok": True, "result": result}
    except Exception as e:
        # Counted native steps and scene waits preserve their primary exception type. Return
        # the bounded prefix on this route even for a callback RuntimeError;
        # unrelated exceptions keep the previous propagation behavior.
        observed = getattr(e, "result", None)
        workspace_failure = _workspace_failure(request, e, observed)
        checkpoint_failure = _dos_checkpoint_failure(request, e)
        step_sequence_error = False
        if isinstance(request, dict) and request.get("method") == "debug-step" and isinstance(observed, dict):
            from .qemu_steps import FORMAT as STEP_SEQUENCE_FORMAT
            from .qemu_step_over import FORMAT as STEP_OVER_FORMAT
            step_sequence_error = observed.get("format") in (STEP_SEQUENCE_FORMAT, STEP_OVER_FORMAT)
        agi_execution_error = (isinstance(request, dict) and request.get('method') in ('debug-step', 'debug-run')
                               and isinstance(observed, dict)
                               and observed.get('format') == 'fdisbull-qemu-agi-execution-error-1')
        agi_reply_error = (isinstance(request, dict) and request.get('method') == 'debug-agi-reply'
                           and isinstance(observed, dict)
                           and observed.get('format') == 'fdisbull-qemu-agi-host-reply-error-1')
        agi_guest_save_error = (isinstance(request, dict) and request.get('method') == 'debug-agi-capture-guest-save'
                                and isinstance(observed, dict)
                                and observed.get('format') == 'fdisbull-qemu-agi-guest-save-error-1')
        agi_checkpoint_error = (isinstance(request, dict) and request.get('method') in
                                ('debug-save-state', 'debug-load-state', 'debug-save-anchor-stone',
                                 'debug-load-anchor-stone') and isinstance(observed, dict)
                                and observed.get('format') == 'fdisbull-qemu-agi-checkpoint-error-1')
        movement_result = getattr(e, "movement_result", None)
        movement_error = (isinstance(request, dict) and request.get("method") == "debug-move"
                          and any(isinstance(item, dict) and item.get("backend") == "qemu-dos"
                                  and item.get("format") == "fdisbull-movement-result-1"
                                  for item in (observed, movement_result)))
        scene_wait_result = getattr(e, "scene_wait_result", None)
        coordinate_click = getattr(e, "coordinate_click", observed)
        coordinate_click_error = (isinstance(request, dict)
            and request.get("method") in ("debug-click", "debug-click-frame")
            and isinstance(coordinate_click, dict)
            and coordinate_click.get("format") == "fdisbull-qemu-coordinate-click-1")
        scene_act_result = getattr(e, "scene_act_result", None)
        spatial_result = getattr(e, "spatial_result", None)
        spatial_error = (isinstance(request, dict) and isinstance(spatial_result, dict)
                         and spatial_result.get("backend") == "qemu-dos"
                         and (request.get("method"), spatial_result.get("format")) in (
                             ("debug-spatial-action", "fdisbull-spatial-action-result-1"),
                             ("debug-assisted-travel", "fdisbull-assisted-travel-result-1")))
        script_result = getattr(e, "script_result", None)
        video_frame_error = (isinstance(request,dict) and request.get("method") in (
            "debug-video-frame-start", "debug-video-frame-observe", "debug-video-frame-stop",
            "debug-video-frame-probe", "debug-capture-video-frame", "debug-video-frame-advance")
            and any(isinstance(item,dict) and item.get("format") in (
                "fdisbull-video-frame-error-1", "fdisbull-video-frame-advance-1")
                for item in (observed, getattr(e,"video_frame_evidence",None),
                             getattr(e,"video_frame_advance_evidence",None))))
        video_frame_state_error = (isinstance(request,dict)
            and request.get("method") == "debug-video-frame-state-observe"
            and any(isinstance(item,dict)
                    and item.get("format") == "fdisbull-source-raster-state-observation-1"
                    for item in (observed, getattr(e,"video_frame_state_evidence",None))))
        native_stopped_control_error = (isinstance(request,dict)
            and request.get("method") == "debug-stopped-control-arm"
            and any(isinstance(item,dict)
                    and item.get("format") == "fdisbull-qemu-stopped-control-1"
                    for item in (observed, getattr(e,"native_stopped_control_evidence",None))))
        checkpoint_script_error = (isinstance(request, dict) and request.get("method") == "debug-script"
                                   and getattr(e, "_qemu_checkpoint_script_error", False) is True
                                   and isinstance(script_result, dict)
                                   and script_result.get("format") == "fdisbull-script-result-1")
        scene_wait_error = (isinstance(request, dict) and request.get("method") == "debug-scene-wait"
                            and any(isinstance(item, dict)
                                    and item.get("format") == "fdisbull-scene-observation-2"
                                    and isinstance(item.get("wait"), dict)
                                    and item["wait"].get("format") == "fdisbull-scene-wait-1"
                                    for item in (observed, scene_wait_result)))
        scene_act_error = (isinstance(request, dict) and request.get("method") in ("debug-scene-act", "debug-workflow-act")
                           and any(isinstance(item, dict)
                                   and item.get("format") == "fdisbull-scene-action-1"
                                   for item in (observed, scene_act_result)))
        scene_click_error = (isinstance(request, dict) and request.get("method") == "debug-scene-click"
                             and isinstance(observed, dict)
                             and observed.get("format") == "fdisbull-qemu-scene-click-1")
        action_script_error = (isinstance(request, dict) and request.get("method") == "debug-script"
                               and getattr(e, "_qemu_scene_action_script_error", False) is True
                               and isinstance(script_result, dict)
                               and script_result.get("format") == "fdisbull-script-result-1")
        if not isinstance(e, (ValueError, TypeError, KeyError, OSError, sqlite3.Error,
                              OverflowError, AttributeError, RecursionError)) and workspace_failure is None and checkpoint_failure is None and not (step_sequence_error or movement_error or scene_wait_error or scene_act_error or scene_click_error or spatial_error or checkpoint_script_error or action_script_error or video_frame_error or video_frame_state_error or native_stopped_control_error or coordinate_click_error or agi_execution_error or agi_checkpoint_error or agi_reply_error or agi_guest_save_error):
            raise
        value = {
            "id": request_id,
            "ok": False,
            "error": {"type": type(e).__name__, "message": str(e)},
        }
        # Formatting an unrelated error must not import a debugger backend.
        # A backend that raised its own exception is already loaded.
        def raised_by(module, name):
            return isinstance(e, getattr(sys.modules.get(f"{__package__}.{module}"), name, ()))

        if raised_by("qemu_control", "QMPCommandError") and not agi_reply_error:
            value["error"]["type"] = "DebuggerError"
        if raised_by("udc_layers", "LayerQualificationError"):
            value["error"]["qualification"] = e.receipt
        if raised_by("execution_trace", "ExecutionTraceError"):
            value["error"]["result"] = e.result
        if (isinstance(request, dict) and request.get("method") == "debug-screenshot"
                and raised_by("screenshot_hooks", "ScreenshotHookError") and isinstance(observed, dict)):
            # Capture can have committed before the postcondition failed. Return
            # the original attempt, including the stop and layer restoration.
            value["error"]["result"] = public_addresses(observed)
        if step_sequence_error or agi_execution_error or agi_checkpoint_error or agi_reply_error or agi_guest_save_error:
            value["error"]["result"] = observed
        if workspace_failure is not None:
            value["error"]["result"] = workspace_failure
        if checkpoint_failure is not None:
            value["error"]["result"] = checkpoint_failure
        if coordinate_click_error:
            value["error"]["coordinate_click"] = coordinate_click
            if observed is not None:
                value["error"]["result"] = observed
        if video_frame_error:
            if observed is not None:
                value["error"]["result"] = observed
            for field in ("video_frame_evidence", "video_frame_advance_evidence"):
                detail = getattr(e,field,None)
                if isinstance(detail,dict) and detail is not observed:
                    value["error"][field] = detail
            for field in ("video_frame_cleanup_error", "video_frame_file_cleanup_error"):
                detail = getattr(e,field,None)
                if isinstance(detail,str):
                    value["error"][field] = detail
        if video_frame_state_error:
            if observed is not None:
                value["error"]["result"] = observed
            detail = getattr(e,"video_frame_state_evidence",None)
            if isinstance(detail,dict) and detail is not observed:
                value["error"]["video_frame_state_evidence"] = detail
            for field in ("video_frame_state_cleanup_error", "video_frame_cleanup_error",
                          "video_frame_file_cleanup_error", "video_frame_state_evidence_error",
                          "native_stopped_control_cleanup_error"):
                detail = getattr(e,field,None)
                if isinstance(detail,str):value["error"][field] = detail
        if native_stopped_control_error:
            if observed is not None:
                value["error"]["result"] = observed
            detail = getattr(e,"native_stopped_control_evidence",None)
            if isinstance(detail,dict) and detail is not observed:
                value["error"]["native_stopped_control_evidence"] = detail
            detail = getattr(e,"native_stopped_control_cleanup_error",None)
            if isinstance(detail,str):value["error"]["native_stopped_control_cleanup_error"] = detail
        if movement_error:
            if observed is not None:
                value["error"]["result"] = observed
            if isinstance(movement_result, dict) and movement_result is not observed:
                value["error"]["movement_result"] = movement_result
            cleanup = getattr(e, "movement_cleanup_error", None)
            if isinstance(cleanup, str):
                value["error"]["movement_cleanup_error"] = cleanup
        if scene_wait_error or scene_act_error or scene_click_error or spatial_error:
            # Keep a primary native stop separate from the wait's observed
            # prefix. The ordinary output policy bounds this failure envelope
            # exactly as successful replies; exporting it never reruns a wait.
            if observed is not None:
                value["error"]["result"] = observed
            if scene_wait_result is not None and scene_wait_result is not observed:
                value["error"]["scene_wait_result"] = scene_wait_result
            if scene_act_result is not None and scene_act_result is not observed:
                value["error"]["scene_act_result"] = scene_act_result
            if spatial_error and spatial_result is not observed:
                value["error"]["spatial_result"] = spatial_result
        if scene_act_error or spatial_error:
            for field in ("scene_act_cleanup_error", "scene_act_owner_cleanup_error", "scene_act_evidence_error"):
                detail = getattr(e, field, None)
                if isinstance(detail, str):
                    value["error"][field] = detail
        if checkpoint_script_error or action_script_error:
            if observed is not None:
                value["error"]["result"] = observed
            value["error"]["script_result"] = script_result
            for field in ("script_publication_error", "script_cleanup_error"):
                detail = getattr(e, field, None)
                if isinstance(detail, dict):
                    value["error"][field] = detail
            for field in ("machine_cleanup_error", "new_machine_cleanup_error"):
                detail = getattr(e, field, None)
                if isinstance(detail, str):
                    value["error"][field] = detail
    return (policy or OutputPolicy()).bound(value)


def load_request(value):
    def invalid_constant(value):
        raise ValueError(f"non-finite JSON number is not supported: {value}")

    return json.loads(value, parse_constant=invalid_constant)


def emit(value):
    line = current_output_policy().render(value) + "\n"
    binary = getattr(sys.stdout, "buffer", None)
    if binary is not None:
        # Keep the promised wire budget even if the text stream translates LF.
        sys.stdout.flush()
        binary.write(line.encode("ascii"))
        binary.flush()
    else:
        sys.stdout.write(line)
        sys.stdout.flush()


class _ServerDebugger:
    """Own one workspace per stream, loading transports only for live calls."""

    def __init__(self):
        self.workspace = None

    def invoke(self, method, project, params):
        if self.workspace is None:
            try:
                from .debugger import DebugWorkspace
            except ModuleNotFoundError as error:
                if error.name not in ("fdisbull_core", "fdisbull_core.pipe_rpc"):
                    raise
                raise ValueError("Live debugging requires the matching fdisbull-core package") from error
            self.workspace = DebugWorkspace()
        return self.workspace.invoke(method, project, params)

    def close(self):
        if self.workspace is not None:
            self.workspace.close()


def serve(default_project=None, debug_launch=None):
    debugger = _ServerDebugger()
    try:
        if debug_launch is not None:
            result = respond(
                {"id": "launch", "method": "debug-launch", "params": debug_launch},
                default_project,
                debugger,
            )
            emit(result)
            if not result["ok"]:
                return 1
        while True:
            line = sys.stdin.buffer.readline(1024 * 1024 + 1)
            if not line:
                return 0
            if len(line) > 1024 * 1024:
                emit(
                    {
                        "id": None,
                        "ok": False,
                        "error": {
                            "type": "ValueError",
                            "message": "request exceeds 1 MiB; stream closed",
                        },
                    }
                )
                return 1
            try:
                request = load_request(line)
            except (ValueError, UnicodeDecodeError, RecursionError) as e:
                emit(
                    {
                        "id": None,
                        "ok": False,
                        "error": {"type": "InvalidJSON", "message": str(e)},
                    }
                )
                continue
            emit(respond(request, default_project, debugger))
    finally:
        debugger.close()


class _VersionJsonAction(argparse.Action):
    def __init__(self, option_strings, dest, nargs=0, **kwargs):
        super().__init__(option_strings, dest, nargs=nargs, **kwargs)

    def __call__(self, parser, namespace, values, option_string=None):
        from .runtime_identity import identity

        print(
            json.dumps(
                identity(), sort_keys=True, separators=(",", ":"), allow_nan=False
            )
        )
        parser.exit()


def _rust_dos_options(command):
    command.add_argument("--real-mode", action="store_true", default=None,
                         help="Rust-DOS only. Disable EMS and verify real mode at program entry.")
    command.add_argument("--native-extensions", action="store_true", default=None,
                         help="Rust-DOS only. Require and use negotiated debugger extensions on a compatible build.")
    command.add_argument("--deterministic", action="store_true", default=None,
                         help="Rust-DOS only. Fix the clock and use native guest-time stops.")
    command.add_argument("--arguments", type=json.loads,
                         help='Rust-DOS only. JSON list of DOS command-line arguments, such as ["-l0"].')
    command.add_argument("--guest-dir",
                         help="Rust-DOS only. DOS directory below game-dir that holds the program; becomes the current directory.")


def add_qemu_dos_debug_options(c):
    """Keep both DOS command lines on the same native launch vocabulary."""
    c.add_argument("--guest-profile", choices=["dos", "dos-pc-v1", "qemm", "qemm-edr", "qemm-386-v1",
                   "jemmex-freedos", "jemmex-freedos-v1", "desqview", "desqview-386-v1"],
                   help="Select a native DOS, QEMM, JemmEx or DESQview image. DOS and JemmEx use qemu-dos.")
    c.add_argument("--qemu-transport", choices=["unix", "pipe"],
                   help="Native QEMU control transport; pipe needs no Unix sockets")
    c.add_argument("--qemu-firmware", help="Explicit QEMU firmware directory (-L), recorded in runtime identity")
    c.add_argument("--qemu-clock", choices=["standard", "instruction", "virtual"],
                   help="Explicit native clock profile; virtual requires the fDisBull QEMU clock extension")
    c.add_argument("--qemu-audio", choices=["off", "pc-speaker", "sb16", "sb16-opl"],
                   help="Explicit native audio profile; capture requires virtual clock and the matching audio/checkpoint extension")
    c.add_argument("--qemu-disk-read-profile", choices=["sync-pio"],
                   help="Synchronous IDE PIO reads for QEMU DOS COM/MZ with virtual clock, pinned firmware and checkpoint tool.")
    c.add_argument("--qemu-key-repeat-profile", choices=["dosbox-millisecond"],
                   help="Select legacy DOSBox-X repeat pacing on a native DOS process.")
    from .qemu_video_checkpoint import VIDEO_SOURCE_PROFILES
    c.add_argument("--qemu-video-source-profile", choices=VIDEO_SOURCE_PROFILES,
                   help="Select Mode 13h source timing or timed unchained VGA page selection.")
    c.add_argument("--qemu-retrace", choices=["standard", "precise"],
                   help="Explicit native VGA retrace profile; precise requires virtual clock and retrace extension")
    c.add_argument("--qemu-checkpoint-tool",
                   help="Explicit qemu-img executable for native machine and DOS process checkpoints")
    c.add_argument("--dos-boot-image", help="Separate caller-owned DOS disk for native COM/MZ launch; original disk is preserved")
    c.add_argument("--dos-mcopy", help="mcopy executable used to stage a private native DOS process disk")
    c.add_argument("--dos-startup-batch", help="Existing guest startup batch to append the loader to, default FDAUTO.BAT")
    c.add_argument("--dos-arguments", help="Exact CP437 command-tail string for the DOS program, including any leading space")
    c.add_argument("--freedos-runtime", help="Versioned minimal FreeDOS component; default selector FDISBULL_FREEDOS_RUNTIME")
    c.add_argument("--dos-directory", help="Workspace root; defaults to game_dir, or the captured caller workspace when game_dir is omitted")
    c.add_argument("--dos-file-mode", choices=["checkpointed", "live"], help="Native file-layer mode; live mode currently refuses")
    c.add_argument("--dos-generation", help="Activate a retained staged workspace generation at cold launch")


def parser():
    root = argparse.ArgumentParser(
        prog="fdisbull",
        description="Agent-first disassembly with SQLite persistence and headless image export",
    )
    root.add_argument("--version", action="version", version=__version__)
    root.add_argument(
        "--version-json",
        action=_VersionJsonAction,
        help="Print the full runtime identity as one JSON object and exit",
    )
    root.add_argument(
        "--max-output-bytes",
        type=int,
        help="Core JSON reply budget including newline (4096..1048576; default 65536)",
    )
    root.add_argument(
        "--output-artifact-dir", help="Private output-artifact directory outside Git"
    )
    sub = root.add_subparsers(dest="command", required=True)
    c = sub.add_parser(
        "z-controller",
        help="Retain one native guest and reload explicitly trusted local Z actions",
    )
    c.add_argument("project", help="Existing private fDisBull project")
    c.add_argument("--backend", choices=["dosbox", "rust-dos", "qemu-dos"],
                   help="Select a DOS debugger. Omit to keep project defaults.")
    _rust_dos_options(c)
    from .z_qemu import add_options as add_z_qemu_options
    add_z_qemu_options(c)
    c.add_argument(
        "--executable", help="Prepared backend. For new COM/MZ launches omit to use FDISBULL_QEMU_DOS."
    )
    c.add_argument(
        "--game-dir", required=True, help="Private writable target directory"
    )
    c.add_argument(
        "--actions",
        required=True,
        help="Trusted Python ACTIONS module; executes local code",
    )
    c.add_argument(
        "--root", help="Private action workspace; defaults to the actions directory"
    )
    c.add_argument("--version-id", type=int, help="Selected project version")
    c.add_argument(
        "--spatial-mode", choices=["physical", "assisted", "story"], default="assisted"
    )
    for name in ("output-info", "output-read", "output-select", "output-export"):
        c = sub.add_parser(name, help=METHODS[name])
        c.add_argument("artifact")
        if name == "output-read":
            c.add_argument("--offset", type=int, default=0)
            c.add_argument("--length", type=int, default=1024)
        elif name == "output-select":
            c.add_argument("pointer", nargs="?", default="")
            c.add_argument("--max-bytes", type=int, default=16384)
        elif name == "output-export":
            c.add_argument("output")
    c = sub.add_parser(
        "text-host",
        help="Serve one local text player over a qualified original-game projection",
    )
    c.add_argument(
        "configuration",
        help="Private JSON configuration; game, state and project paths remain local",
    )
    c.add_argument(
        "--fair-play",
        action="store_true",
        help="Disable assisted within-room teleports and room jumps for this host",
    )
    c.add_argument(
        "--spatial-mode",
        choices=["physical", "assisted", "story"],
        help="Choose ordinary movement, qualified placement or source-identified proximity waivers",
    )
    c = sub.add_parser("fuzz", help="Run a bounded source-bound Windows route campaign from a private configuration")
    c.add_argument("configuration", help="Private fdisbull-native-fuzz-1 JSON configuration")
    c = sub.add_parser(
        "zork",
        help="Bounded original-story JSON-lines harness with an explicitly selected Jericho Python",
    )
    c.add_argument("story")
    c.add_argument("--python", required=True)
    c.add_argument("--seed", type=int, default=123)
    c.add_argument("--timeout-ms", type=int, default=10000)
    c.add_argument("--resume")
    c.add_argument(
        "--checkpoint",
        help="Private checkpoint updated atomically after each completed command",
    )
    c.add_argument("--scenes", help="Private qualified named-scene/action JSON mapping")
    c = sub.add_parser(
        "story-info",
        help="Recognize raw Z-machine v3 by structure, independent of extension",
    )
    c.add_argument("story")
    c = sub.add_parser(
        "zork-recover",
        help="Recover the qualified R88 mailbox action into shared source-backed IL",
    )
    c.add_argument("story")
    c = sub.add_parser(
        "zork-uil",
        help="Convert a complete v3 story to executable word16 IR (legacy command name)",
    )
    c.add_argument("story")
    c.add_argument("--output", required=True)
    c.add_argument(
        "--mapping", help="Optional private UDL source mapping (.json or .json.gz)"
    )
    c.add_argument("--world", help="Optional private initial Z object/state projection")
    c = sub.add_parser(
        "zork-intents",
        help="Recover bounded game-intent UIL with UDL definitions and retained low-level IR",
    )
    c.add_argument("story")
    c.add_argument(
        "--output", required=True, help="New private runnable intent/IR package"
    )
    c.add_argument(
        "--ir", help="Preserved word16 IR; compiled from the story when omitted"
    )
    c.add_argument("--uil", help="Optional private address-free game-intent definition")
    c.add_argument(
        "--udl",
        help="Optional private source bindings, evidence and residual definitions",
    )
    c = sub.add_parser(
        "zork-scenes",
        help="Recover named scene rules and direct handler links with explicit residual IR",
    )
    c.add_argument("story")
    c.add_argument("--output", required=True, help="New private runnable scene package")
    c.add_argument("--intents", help="Existing intent/IR package to preserve exactly")
    c.add_argument("--uil", help="Optional private address-free scene definitions")
    c.add_argument(
        "--dispatch",
        help="Optional private named rule links with explicit residual bodies",
    )
    c.add_argument("--udl", help="Optional private source correspondence and witnesses")
    for name in ("il-check", "il-run"):
        c = sub.add_parser(
            name,
            help="Validate or evaluate the shared UDL/UIL primitive block representation",
        )
        c.add_argument("program")
        c.add_argument("--state")
        c.add_argument(
            "--capability",
            action="append",
            choices=("graphics", "audio", "input"),
            default=[],
        )
        if name == "il-run":
            c.add_argument(
                "--effect-context",
                help="Private explicit object/resource model context",
            )
            c.add_argument("--checkpoint", help="Private suspended model invocation")
            c.add_argument(
                "--host-result", help="Matching explicit host completion result"
            )
            c.add_argument("--max-steps", type=int, default=1024)
            c.add_argument("--max-call-depth", type=int, default=8)
    c = sub.add_parser(
        "il-store",
        help="Store an immutable source-checked shared IL revision with a project",
    )
    c.add_argument("project")
    c.add_argument("name")
    c.add_argument("program")
    c.add_argument("--version", type=int)
    c.add_argument("--parent")
    c.add_argument("--source")
    c.add_argument("--source-name", default="story")
    c = sub.add_parser(
        "il-info",
        help="Read an immutable IL revision and verify its attached source evidence",
    )
    c.add_argument("project")
    c.add_argument("revision")
    c.add_argument("--version", type=int)
    for name in ("uil-check", "uil-run", "uil-compile", "uil-link"):
        c = sub.add_parser(name, help=METHODS[name])
        c.add_argument("program")
        c.add_argument("--presentation", required=name != "uil-check")
        c.add_argument("--catalog", required=name in ("uil-compile", "uil-link"))
        c.add_argument("--orchestration", required=name in ("uil-compile", "uil-link"))
        if name == "uil-run":
            c.add_argument(
                "--inputs", help="JSON file with the indexed entry input list"
            )
            c.add_argument("--max-steps", type=int, default=4000000)
        if name == "uil-compile":
            c.add_argument("--output", required=True)
            c.add_argument("--c-compiler")
            c.add_argument("--source-only", action="store_true")
        if name in ("uil-compile", "uil-link"):
            c.add_argument(
                "--target",
                choices=(
                    "python",
                    "javascript",
                    "macos-arm64",
                    "linux-x64",
                    "windows-x64",
                )
                if name == "uil-compile"
                else ("macos-arm64", "linux-x64", "windows-x64"),
                required=name == "uil-link",
                default="python" if name == "uil-compile" else None,
            )
            c.add_argument(
                "--arithmetic",
                choices=("portable-c", "native-asm"),
                default="portable-c",
            )
            c.add_argument(
                "--module-requirements",
                help="JSON file of exact per-module intrinsic/component requirements",
            )
    c = sub.add_parser("uil-build", help=METHODS["uil-build"])
    c.add_argument("output")
    c.add_argument("--c-compiler")
    c = sub.add_parser("uil-seal", help=METHODS["uil-seal"])
    c.add_argument("output")
    c.add_argument("--compiler-evidence")
    c = sub.add_parser("uil-desktop", help=METHODS["uil-desktop"])
    for field in (
        "program",
        "presentation",
        "catalog",
        "orchestration",
        "plan",
        "initial",
        "output",
    ):
        c.add_argument(field)
    c.add_argument(
        "--target",
        choices=("macos-arm64", "linux-x64", "windows-x64"),
        default="macos-arm64",
    )
    c.add_argument("--source-only", action="store_true")
    c.add_argument(
        "--variants",
        help="JSON file containing declared sealed implementation variants",
    )
    c.add_argument("--c-compiler")
    c = sub.add_parser("uil-desktop-build", help=METHODS["uil-desktop-build"])
    c.add_argument("output")
    c.add_argument("--c-compiler")
    c = sub.add_parser("uil-desktop-seal", help=METHODS["uil-desktop-seal"])
    c.add_argument("output")
    c = sub.add_parser("uil-components", help=METHODS["uil-components"])
    c.add_argument("modules")
    c.add_argument("providers")
    c.add_argument(
        "--target", required=True, choices=("macos-arm64", "linux-x64", "windows-x64")
    )
    c.add_argument("--pins")
    c = sub.add_parser("uil-catalog", help=METHODS["uil-catalog"])
    c.add_argument("blocks")
    c = sub.add_parser("uil-fold", help=METHODS["uil-fold"])
    c.add_argument("program")
    c.add_argument("function", type=int)
    c.add_argument("semantic_id")
    c = sub.add_parser("uil-expand", help=METHODS["uil-expand"])
    c.add_argument("program")
    c.add_argument("recovery")
    c = sub.add_parser("uil-store", help=METHODS["uil-store"])
    c.add_argument("project")
    c.add_argument("name")
    c.add_argument("package")
    c.add_argument("--version", type=int)
    c.add_argument("--parent")
    c.add_argument("--author", default="agent")
    c = sub.add_parser("uil-info", help=METHODS["uil-info"])
    c.add_argument("project")
    c.add_argument("revision")
    c.add_argument("--full", action="store_true")
    c = sub.add_parser("uil-list", help=METHODS["uil-list"])
    c.add_argument("project")
    c.add_argument("--limit", type=int, default=100)
    c.add_argument("--offset", type=int, default=0)
    for name in ("udc-capture", "udc-info", "udc-programs", "udc-compile"):
        c = sub.add_parser(
            name,
            help="Original-backed DOS block definitions and private byte-preserving compilation",
        )
        c.add_argument("project")
        c.add_argument("name" if name == "udc-capture" else "definition")
        if name == "udc-capture":
            c.add_argument("--resources")
            c.add_argument("--blocks")
            c.add_argument("--version", type=int, default=1)
            c.add_argument("--parent")
            c.add_argument("--author", default="agent")
            c.add_argument("--main-name")
        elif name == "udc-info":
            c.add_argument("--full", action="store_true")
        elif name == "udc-programs":
            c.add_argument("--role", choices=("udl", "uil"), default="uil")
            c.add_argument("--output", required=True)
        else:
            c.add_argument("output")
            c.add_argument("--programs")
    for name in ("udl-lift-asm", "udl-lift-c"):
        c = sub.add_parser(
            name, help="Lift only the declared straight-line u16 register subset"
        )
        c.add_argument("source")
        c.add_argument("--bindings", required=True)
        c.add_argument("--input", action="append", default=[])
        c.add_argument("--output-register", action="append", required=True)
        c.add_argument("--output", required=True)
    c = sub.add_parser(
        "udl-verify",
        help="Z3 comparison of a source block and candidate UIL under explicit assumptions",
    )
    c.add_argument("lift")
    c.add_argument("program")
    c.add_argument("--timeout-ms", type=int, default=1000)
    c.add_argument(
        "--output", help="Save the full proof specifications; stdout stays compact"
    )
    c = sub.add_parser("agent-skill", help=METHODS["agent-skill"])
    c.add_argument(
        "--skill",
        choices=tuple(AGENT_SKILLS),
        help="Select a bundled skill (default: fdisbull-investigate)",
    )
    g = c.add_mutually_exclusive_group()
    g.add_argument(
        "--reference",
        help="Read one allowlisted file from the selected skill; use --index for paths",
    )
    g.add_argument(
        "--index",
        action="store_true",
        help="List guide purposes without fetching any guide contents",
    )
    g.add_argument(
        "--list",
        action="store_true",
        help="List bundled skills without fetching their contents",
    )
    for name in (
        "debug-save-scene",
        "debug-scenes",
        "debug-scene-info",
        "debug-scene-domain-audit",
        "debug-scene-overlay",
        "debug-scene-observations",
        "debug-scene-observation",
        "debug-export-scenes",
        "debug-import-scenes",
    ):
        c = sub.add_parser(name, help=METHODS[name])
        c.add_argument("project")
        if name not in ("debug-scene-observations", "debug-scene-observation"):
            c.add_argument("--version", type=int)
        if name == "debug-save-scene":
            c.add_argument("name")
            c.add_argument("definition_file")
            c.add_argument("--parent")
            c.add_argument("--author", default="agent")
        elif name in (
            "debug-scene-info",
            "debug-scene-domain-audit",
            "debug-scene-overlay",
        ):
            c.add_argument("scene")
            if name == "debug-scene-domain-audit":
                c.add_argument("--max-checks", type=int, default=4096)
            if name == "debug-scene-overlay":
                c.add_argument("--artifact")
                c.add_argument("--name", default="scene-overlay.png")
                c.add_argument("--grid-step", type=int, default=8)
                c.add_argument(
                    "--labels", choices=["names", "numbers"], default="names"
                )
        elif name == "debug-scene-observations":
            c.add_argument("--revision")
            c.add_argument("--run")
            c.add_argument("--limit", type=int, default=100)
        elif name == "debug-scene-observation":
            c.add_argument("observation")
            c.add_argument("--compact", action="store_true")
        elif name == "debug-export-scenes":
            c.add_argument("output")
            c.add_argument("scenes", nargs="+")
        elif name == "debug-import-scenes":
            c.add_argument("bundle")
    c = sub.add_parser("dos-services", help=METHODS["dos-services"])
    c.add_argument("--vector", type=lambda s: int(s, 0))
    c.add_argument("--ax", type=lambda s: int(s, 0))
    c.add_argument("--registers", type=json.loads, default={})
    c = sub.add_parser("omf-catalog", help=METHODS["omf-catalog"])
    c.add_argument("path")
    c.add_argument("--abi", default="x86_16_cdecl_near")
    c = sub.add_parser("capabilities", help=METHODS["capabilities"])
    c.add_argument("--analyze-headless")
    c.add_argument("--lldb")
    c.add_argument("--java")
    c.add_argument("--rust-dos", help="Check the specified Rust-DOS executable path without launching it")
    c = sub.add_parser("dos-profile", help=METHODS["dos-profile"])
    c.add_argument("boot_image")
    c.add_argument("--cpu", choices=["486", "max"], default="486")
    c.add_argument("--memory-mib", type=int, default=32)
    c.add_argument("--max-ram-below-4g-mib", type=int)
    c = sub.add_parser("dos-migration", help=METHODS["dos-migration"])
    c.add_argument("--details", action="store_true")
    c.add_argument("--surface")
    c.add_argument("--slice")
    c = sub.add_parser("freedos-runtime-info", help=METHODS["freedos-runtime-info"])
    c.add_argument("--path", help="Component directory; defaults to FDISBULL_FREEDOS_RUNTIME")
    c = sub.add_parser("freedos-runtime-prepare", help=METHODS["freedos-runtime-prepare"])
    c.add_argument("boot_image")
    c.add_argument("kernel_package")
    c.add_argument("freecom_package")
    c.add_argument("output", help="New private component directory")
    c.add_argument("--mtools-dir", required=True)
    c = sub.add_parser("macos-snapshot", help=METHODS["macos-snapshot"])
    c.add_argument("bundle_id")
    c = sub.add_parser("macos-session", help=METHODS["macos-session"])
    c.add_argument("bundle_id")
    c.add_argument("output")
    c.add_argument(
        "--live",
        action="store_true",
        help="Explicitly permit the selected status-menu action and declared preference changes",
    )
    c.add_argument("--status-index", type=int)
    c.add_argument("--display-id", type=int)
    c.add_argument(
        "--rect",
        type=json.loads,
        help="Global CoreGraphics logical rectangle as JSON {x,y,width,height}",
    )
    c.add_argument("--keys", action="append", default=[])
    c.add_argument(
        "--preference-changes",
        type=json.loads,
        help="Explicit key-to-binary-plist values as JSON; null removes a key",
    )
    c.add_argument("--max-seconds", type=float, default=30)
    c = sub.add_parser("macos-session-recover", help=METHODS["macos-session-recover"])
    c.add_argument("output")
    c = sub.add_parser("rom-inspect", help=METHODS["rom-inspect"])
    c.add_argument("path")
    sub.add_parser("console-udc-targets", help=METHODS["console-udc-targets"])
    c = sub.add_parser("console-udc", help=METHODS["console-udc"])
    c.add_argument("path")
    c.add_argument("--target", choices=["nes", "genesis"], required=True)
    c.add_argument("--output", required=True)
    c.add_argument("--display-variable")
    c.add_argument("--scene", dest="scene_path", help="optional NES level scene JSON")
    c.add_argument(
        "--region",
        dest="region_path",
        help="original immutable ROM region for a procedural game profile",
    )
    c.add_argument(
        "--cc65-root",
        help="prepared external cc65 toolchain for the banked procedural game profile",
    )
    c.add_argument(
        "--m68k-root",
        help="prepared external m68k-elf toolchain for the full Genesis procedural profile",
    )
    c = sub.add_parser("rom-game-lift", help=METHODS["rom-game-lift"])
    c.add_argument("path")
    c.add_argument("--output", required=True)
    c.add_argument("--variant", choices=["efficient", "baseline"], default="efficient")
    sub.add_parser("genesis-replay-profiles", help=METHODS["genesis-replay-profiles"])
    for name in ("genesis-replay-source", "genesis-replay-inspect"):
        c = sub.add_parser(name, help=METHODS[name])
        c.add_argument("path")
    c = sub.add_parser("genesis-replay-export", help=METHODS["genesis-replay-export"])
    c.add_argument("path")
    c.add_argument("--output", required=True)
    c.add_argument("--target", choices=["nes", "genesis"], default="nes")
    c.add_argument("--cc65-root")
    c.add_argument("--m68k-root")
    c.add_argument("--variant", choices=["efficient", "baseline"], default="efficient")
    c.add_argument(
        "--procedures",
        type=json.loads,
        help="JSON map of reviewed procedure names to baseline/efficient",
    )
    c = sub.add_parser("genesis-replay-build", help=METHODS["genesis-replay-build"])
    c.add_argument("path")
    c.add_argument("--output", required=True)
    c.add_argument("--rom", dest="rom_path", required=True)
    c.add_argument("--target", choices=["nes", "genesis"], default="nes")
    c.add_argument("--cc65-root")
    c.add_argument("--m68k-root")
    sub.add_parser("shadowrun-systems", help=METHODS["shadowrun-systems"])
    c = sub.add_parser("shadowrun-play-build", help=METHODS["shadowrun-play-build"])
    c.add_argument("path")
    c.add_argument("--rom", dest="rom_path", required=True)
    c.add_argument("--capture", required=True)
    c.add_argument("--cc65-root", required=True)
    c.add_argument("--output", required=True)
    sub.add_parser("shadowrun-ai-profiles", help=METHODS["shadowrun-ai-profiles"])
    c = sub.add_parser("shadowrun-snes-build", help=METHODS["shadowrun-snes-build"])
    c.add_argument('--profile', choices=['static-morgue','live-morgue','npc-intro','scripted-intro','opening'], default='static-morgue')
    c.add_argument('--hardware-mode', choices=['disabled','seeded'], default='disabled')
    c.add_argument('--hardware-seed', type=lambda value:int(value,0), default=1)
    c.add_argument("--rom", dest="rom_path", required=True)
    c.add_argument("--ram", required=True)
    c.add_argument("--save-ram", required=True)
    c.add_argument("--output", required=True)
    c = sub.add_parser("shadowrun-ai-build", help=METHODS["shadowrun-ai-build"])
    c.add_argument("path")
    c.add_argument("--rom", dest="rom_path", required=True)
    c.add_argument("--capture", required=True)
    c.add_argument("--cc65-root")
    c.add_argument("--output", required=True)
    c.add_argument(
        "--profile",
        choices=["assisted-arena", "captured-courtyard"],
        default="assisted-arena",
    )
    c.add_argument("--preset", choices=["stationary", "moving", "courtyard"])
    c.add_argument("--target", choices=["nes", "macos-arm64"])
    c = sub.add_parser("shadowrun-city-export", help=METHODS["shadowrun-city-export"])
    c.add_argument("rom_path")
    c.add_argument("--snapshot", required=True)
    c.add_argument("--output", required=True)
    c.add_argument("--profile", choices=["static", "assisted-arena"], default="static")
    c.add_argument("--preset", choices=["stationary", "moving"], default="stationary")
    c = sub.add_parser(
        "shadowrun-z",
        help="Serve a prepared Shadowrun model through the text-player protocol",
    )
    c.add_argument("rom_path")
    c.add_argument("--snapshot", required=True)
    c.add_argument("--policy", choices=["physical", "assisted"], default="physical")
    c.add_argument("--profile", choices=["static", "assisted-arena"], default="static")
    c.add_argument("--preset", choices=["stationary", "moving"], default="stationary")
    c = sub.add_parser(
        "shadowrun-system-export", help=METHODS["shadowrun-system-export"]
    )
    c.add_argument("rom_path")
    c.add_argument("--system", required=True)
    c.add_argument("--output", required=True)
    c = sub.add_parser(
        "shadowrun-system-inspect", help=METHODS["shadowrun-system-inspect"]
    )
    c.add_argument("path")
    c = sub.add_parser(
        "shadowrun-system-build-check", help=METHODS["shadowrun-system-build-check"]
    )
    c.add_argument("path")
    c.add_argument("--rom", dest="rom_path", required=True)
    c.add_argument("--procedure", required=True)
    c.add_argument("--cases", dest="cases_path", required=True)
    c.add_argument("--cc65-root", required=True)
    c.add_argument("--output", required=True)
    sub.add_parser(
        "shadowrun-opening-profiles", help=METHODS["shadowrun-opening-profiles"]
    )
    c = sub.add_parser(
        "shadowrun-opening-export", help=METHODS["shadowrun-opening-export"]
    )
    c.add_argument("rom_path")
    c.add_argument("--snapshot", required=True)
    c.add_argument("--atlas", required=True)
    c.add_argument("--output", required=True)
    c = sub.add_parser(
        "shadowrun-opening-inspect", help=METHODS["shadowrun-opening-inspect"]
    )
    c.add_argument("path")
    c = sub.add_parser(
        "shadowrun-opening-build", help=METHODS["shadowrun-opening-build"]
    )
    c.add_argument("path")
    c.add_argument("--rom", dest="rom_path", required=True)
    c.add_argument("--cc65-root", required=True)
    c.add_argument("--output", required=True)
    c = sub.add_parser(
        "shadowrun-opening-animation-build",
        help=METHODS["shadowrun-opening-animation-build"],
    )
    c.add_argument("path")
    c.add_argument("--rom", dest="rom_path", required=True)
    c.add_argument("--capture", required=True)
    c.add_argument("--cc65-root", required=True)
    c.add_argument("--output", required=True)
    sub.add_parser("nes-multicart-profiles", help=METHODS["nes-multicart-profiles"])
    c = sub.add_parser("nes-multicart-inspect", help=METHODS["nes-multicart-inspect"])
    c.add_argument("path")
    c = sub.add_parser("nes-multicart-build", help=METHODS["nes-multicart-build"])
    c.add_argument("inputs", nargs="+")
    c.add_argument("--output", required=True)
    c.add_argument(
        "--authored-compatible",
        action="store_true",
        help="assert these authored NROM games use no PRG-ROM writes or cartridge RAM",
    )
    c = sub.add_parser("rom-disasm", help=METHODS["rom-disasm"])
    c.add_argument("path")
    c.add_argument(
        "--base-address",
        type=lambda s: int(s, 0),
        required=True,
        help="explicit address mapping source file offset zero",
    )
    c.add_argument(
        "--backend", choices=["capstone", "ghidra", "saturn-recomp"], default="capstone"
    )
    c.add_argument("--offset", type=lambda s: int(s, 0), default=0)
    c.add_argument("--length", type=lambda s: int(s, 0))
    c.add_argument("--max-instructions", type=int, default=256)
    c.add_argument("--mode", choices=["linear", "word-scan"], default="linear")
    c.add_argument("--ghidra-home")
    c.add_argument("--saturn-recomp-root")
    c.add_argument("--timeout", type=float, default=60.0)
    c = sub.add_parser("disc-inspect", help=METHODS["disc-inspect"])
    c.add_argument("path")
    c.add_argument("--mode", choices=["MODE1/2048", "MODE1/2352"])
    c.add_argument("--max-entries", type=int, default=10000)
    c.add_argument("--max-directory-bytes", type=int, default=8 * 1024 * 1024)
    c.add_argument("--max-depth", type=int, default=32)
    c = sub.add_parser("doctor", help=METHODS["doctor"])
    c.add_argument("--native-extensions", action="store_true", default=None,
                   help="Check the negotiated native extensions of a compatible Rust-DOS binary.")
    c.add_argument(
        "--backend", choices=["dosbox", "dosbox-qemu", "qemu-dos", "wine-qemu", "rust-dos"], required=True
    )
    c.add_argument("--executable", required=True)
    c.add_argument("--kernel")
    c.add_argument("--initramfs")
    c.add_argument("--output")
    c.add_argument("--boot-timeout-ms", type=int, default=240000)
    c.add_argument("--qemu-transport", choices=["unix", "pipe"])
    c.add_argument("--qemu-firmware")
    c.add_argument("--freedos-runtime", help="Choose a prepared FreeDOS component for the optional guest restore check")
    c.add_argument("--dos-mcopy", help="Select mcopy for FreeDOS staging")
    c.add_argument("--qemu-checkpoint-tool", help="Select qemu-img for the FreeDOS restore check")
    c = sub.add_parser("preflight", help=METHODS["preflight"])
    c.add_argument("--expectations", required=True)
    c.add_argument("--output")
    for name in ("le-driver-inspect", "le-driver-disasm"):
        c = sub.add_parser(name, help=METHODS[name])
        c.add_argument("path")
        if name == "le-driver-disasm":
            c.add_argument("object_number", type=lambda s: int(s, 0))
            c.add_argument("--offset", type=lambda s: int(s, 0), default=0)
            c.add_argument("--max-instructions", type=int, default=32)
            c.add_argument(
                "--abi", choices=["unknown", "windows-vxd"], default="unknown"
            )
    c = sub.add_parser("qemm-config", help=METHODS["qemm-config"])
    c.add_argument("--config-file")
    c.add_argument("--qemm-path", default=r"C:\QEMM\QEMM386.SYS")
    c.add_argument("--options", default="RAM")
    c.add_argument("--validate-only", action="store_true")
    c = sub.add_parser("qemm-profile", help=METHODS["qemm-profile"])
    c.add_argument("boot_image")
    c.add_argument("--config-name", choices=["CONFIG.SYS", "DCONFIG.SYS"], default="CONFIG.SYS")
    c.add_argument(
        "--config-sys", help="Optional host file to compare with the selected configuration"
    )
    c.add_argument(
        "--driver-path",
        help="Optional host file to compare with the image's QEMM386.SYS",
    )
    c = sub.add_parser("qpi-probe", help=METHODS["qpi-probe"])
    c.add_argument("output")
    c.add_argument("--mode", choices=["breakpoint", "file"], default="breakpoint")
    c = sub.add_parser("qpi-report", help=METHODS["qpi-report"])
    c.add_argument("path")
    c.add_argument("--include-pages", action="store_true")
    c = sub.add_parser('desqview-profile', help=METHODS['desqview-profile'])
    c.add_argument('boot_image')
    c.add_argument('--program', default=r'\DV\DV.EXE')
    c.add_argument('--module', dest='modules', action='append')
    c.add_argument('--qemm', action='store_true')
    c.add_argument('--qemm-config-name', choices=['CONFIG.SYS', 'DCONFIG.SYS'])
    c.add_argument('--startup')
    c = sub.add_parser('desqview-probe', help=METHODS['desqview-probe'])
    c.add_argument('output')
    c.add_argument('--mode', choices=['file','breakpoint'], default='file')
    c.add_argument('--yields', type=int, default=0)
    c.add_argument('--nonce')
    c = sub.add_parser('desqview-report', help=METHODS['desqview-report'])
    c.add_argument('path')
    c = sub.add_parser('desqview-module-inspect', help=METHODS['desqview-module-inspect'])
    c.add_argument('path')
    c.add_argument('--expected-type')
    c.add_argument('--expected-version', type=lambda value: int(value,0))
    for name in sorted(RUNTIME_MAPPING_METHODS):
        c = sub.add_parser(name, help=METHODS[name])
        c.add_argument('project')
        if name in RUNTIME_MAPPING_WRITES:
            c.add_argument('--definition-file', required=True,
                           help='UTF-8 JSON object containing operation parameters; at most4MiB')
        elif name == 'runtime-objects':
            c.add_argument('--version', type=int)
        elif name == 'runtime-tasks':
            c.add_argument('--run')
            c.add_argument('--offset', type=int, default=0)
            c.add_argument('--limit', type=int, default=100)
        else:
            c.add_argument('task')
            if name == 'runtime-mapping-events':
                c.add_argument('--after', type=int, default=0)
                c.add_argument('--limit', type=int, default=100)
            else:
                c.add_argument('--at', type=int)
            if name == 'runtime-mappings':
                c.add_argument('--offset', type=int, default=0)
                c.add_argument('--limit', type=int, default=256)
            if name == 'runtime-resolve':
                c.add_argument('address', type=lambda value: int(value,0))
                c.add_argument('--space', choices=['linear','physical','preferred','selector'], default='linear')
                c.add_argument('--selector', type=lambda value: int(value,0))
    for name in ('memory-snapshot-info','memory-search-start','memory-search-refine','memory-search-results','memory-edit-plan','memory-rule-create','memory-rule-info'):
        c = sub.add_parser(name, help=METHODS[name])
        c.add_argument("project")
        c.add_argument(
            "snapshot"
            if name in ("memory-snapshot-info", "memory-search-start")
            else "rule"
            if name == "memory-rule-info"
            else "search"
        )
        if name == "memory-search-refine":
            c.add_argument("snapshot")
            c.add_argument(
                "--mode",
                required=True,
                choices=[
                    "equal",
                    "not_equal",
                    "changed",
                    "unchanged",
                    "increased",
                    "decreased",
                    "delta",
                ],
            )
            c.add_argument("--value", type=int)
            c.add_argument("--delta", type=int)
            c.add_argument("--max-candidates", type=int, default=1048576)
        elif name == "memory-search-start":
            c.add_argument(
                "--mode", choices=["unknown", "equal", "range"], default="unknown"
            )
            c.add_argument("--width", type=int, choices=[1, 2, 4, 8], default=1)
            c.add_argument("--signed", action="store_true")
            c.add_argument("--byteorder", choices=["little", "big"], default="little")
            c.add_argument("--stride", type=int, default=1)
            c.add_argument("--bias", type=int, default=0)
            c.add_argument("--value", type=int)
            c.add_argument("--minimum", type=int)
            c.add_argument("--maximum", type=int)
            c.add_argument("--max-candidates", type=int, default=1048576)
        elif name == "memory-search-results":
            c.add_argument("--offset", type=int, default=0)
            c.add_argument("--limit", type=int, default=64)
        elif name in ("memory-edit-plan", "memory-rule-create"):
            c.add_argument("--offset", type=int, required=True)
            c.add_argument("--value", type=int, required=True)
            c.add_argument(
                "--condition",
                choices=[
                    "equal",
                    "not_equal",
                    "greater",
                    "greater_equal",
                    "less",
                    "less_equal",
                    "always",
                ],
                default="always" if name == "memory-rule-create" else "equal",
            )
            c.add_argument("--compare-value", type=int)
            if name == "memory-rule-create":
                c.add_argument("--max-applications", type=int, default=128)
                c.add_argument("--max-ticks", type=int, default=4096)
                c.add_argument("--name", default="memory-rule")
    for name in (
        "event-search-start",
        "event-search-refine",
        "event-search-results",
        "event-trace-query",
    ):
        c = sub.add_parser(name, help=METHODS[name])
        c.add_argument("project")
        c.add_argument(
            "trace" if name in ("event-search-start", "event-trace-query") else "search"
        )
        if name == "event-search-refine":
            c.add_argument("trace")
            c.add_argument("--mode", choices=["retain", "exclude"], default="retain")
        if name in ("event-search-start", "event-search-refine", "event-trace-query"):
            c.add_argument(
                "--predicate", type=json.loads, required=name == "event-trace-query"
            )
        if name in ("event-search-start", "event-trace-query"):
            c.add_argument("--regions", type=json.loads)
        if name in ("event-search-start", "event-search-refine"):
            c.add_argument("--label", default="trial")
        if name == "event-search-start":
            c.add_argument(
                "--feature", choices=["site", "register-value"], default="site"
            )
            c.add_argument("--register", dest="registers", action="append")
        if name in ("event-search-results", "event-trace-query"):
            c.add_argument("--offset", type=int, default=0)
            c.add_argument("--limit", type=int, default=64)
    c = sub.add_parser(
        "debug",
        help="Launch a project execution backend and accept live debugger JSON commands on stdin",
    )
    c.add_argument("project")
    c.add_argument("--executable", help="Required except for new COM/MZ launches using FDISBULL_QEMU_DOS")
    c.add_argument("--game-dir", help="Target directory; qemu-dos defaults to the captured caller workspace; qemu-agi uses its bound source")
    c.add_argument("--memory-mib", type=int, help="Owned Windows or explicit DOSBox/QEMU guest RAM, up to 8192 MiB")
    c.add_argument("--win16-cpus", type=int, choices=[1, 2],
                   help="Select one or two virtual CPUs for an NE Wine guest. Defaults to two or the saved count.")
    c.add_argument("--version", type=int)
    add_qemu_dos_debug_options(c)
    c.add_argument("--agi-runtime-package", help="Private native AGI runtime package bound to the imported entry LOGIC")
    c.add_argument(
        "--backend",
        choices=["dosbox", "dosbox-qemu", "qemu-dos", "wine-qemu", "ida-wine-qemu", "qemu-machine", "qemu-chip8", "qemu-agi", "wine-ne",
                 "scummvm-agi", "scummvm-gob", "scummvm-kyra", "rust-dos"],
        help="New DOS COM/MZ launches default to qemu-dos. Select dosbox for DOSBox-X recovery.",
    )
    c.add_argument("--loader-mode", choices=["entry", "process-create"],
                   help="PE64 Wine launch stop, default entry")
    c.add_argument("--game-id", help="Explicit ScummVM engine/game ID")
    c.add_argument("--language", help="Explicit Gob language code")
    _rust_dos_options(c)
    c.add_argument("--platform", help="Explicit Gob game platform, for example dos")
    c.add_argument(
        "--remote-server",
        help="User-supplied IDA 9.4 win64_remote.exe (IDA backend only)",
    )
    c.add_argument("--kernel")
    c.add_argument("--initramfs")
    c.add_argument("--files", type=json.loads)
    c.add_argument("--boot-timeout-ms", type=int, default=240000)
    c.add_argument(
        "--state", help="PE64 native checkpoint artifact to restore without cold launch"
    )
    c.add_argument(
        "--spectator",
        "--dot-mode",
        "--window",
        dest="window",
        action="store_true",
        help="Request a watch-only DOSBox, Rust-DOS or Windows viewer, or a stopped QEMU DOS COM/MZ window on macOS. Refresh QEMU DOS with debug-spectator-frame.",
    )
    c.add_argument("--spatial-mode", choices=["physical", "assisted", "story"])
    c.add_argument(
        "--fair-play", action="store_true", help="Lock this session to physical mode"
    )
    for name in (
        "debug-runs",
        "debug-artifacts",
        "debug-export",
        "debug-grid",
        "debug-save-script",
        "debug-scripts",
        "debug-state-info",
        "debug-anchor-stone-info",
        "debug-fork-state",
        "debug-experiments",
        "debug-experiment-info",
        "debug-analyze-le-tracking-trace",
        "debug-analyze-le-code",
        "debug-promote-code",
        "debug-trace-view",
        "debug-compare-runtime-code",
        "debug-compare-runtime-functions",
        "debug-compare-runtime-modules",
        "debug-recover-loader-module",
        "runtime-version-info",
    ):
        c = sub.add_parser(name, help=METHODS[name])
        c.add_argument("project")
        if name in (
            "debug-state-info",
            "debug-anchor-stone-info",
            "debug-experiment-info",
            "debug-analyze-le-code",
            "debug-analyze-le-tracking-trace",
        ):
            c.add_argument("artifact")
        elif name == "debug-trace-view":
            c.add_argument("artifact")
            c.add_argument("--version", type=int, required=True)
        elif name == "debug-recover-loader-module":
            c.add_argument("dll_project")
            c.add_argument("--evidence", type=json.loads, required=True)
            c.add_argument("--environment-contract", type=json.loads, required=True)
            c.add_argument("--loader-source", help="Private original Wine ntdll.dll for captured dispatch proofs")
            c.add_argument("--timeout-ms", type=int, default=30000)
        elif name in ("debug-compare-runtime-functions", "debug-compare-runtime-modules"):
            c.add_argument("baseline_version", type=int)
            c.add_argument("layer_version", type=int)
            c.add_argument("--baseline-paths", type=json.loads, required=True)
            c.add_argument("--layer-paths", type=json.loads, required=True)
            c.add_argument("--contract", type=json.loads, required=True)
            c.add_argument("--timeout-ms", type=int,
                           default=10000 if name == "debug-compare-runtime-modules" else 5000)
            if name == "debug-compare-runtime-functions":
                c.add_argument("--execution-mode", choices=("stable_leaf", "single_threaded_calls_smc"),
                               default="stable_leaf")
        elif name == "debug-compare-runtime-code":
            c.add_argument("baseline_version", type=int)
            c.add_argument("layer_version", type=int)
            c.add_argument("baseline_trace")
            c.add_argument("layer_trace")
            c.add_argument("--contract", type=json.loads, required=True)
            c.add_argument("--correspondence", type=json.loads)
            c.add_argument("--baseline-memory", type=json.loads)
            c.add_argument("--layer-memory", type=json.loads)
            c.add_argument("--timeout-ms", type=int, default=1000)
        elif name == "debug-promote-code":
            c.add_argument("artifact")
            c.add_argument("--label", default="runtime interpretation")
            c.add_argument("--max-instructions", type=int, default=128)
            c.add_argument("--defer", action="store_true")
        elif name == "debug-fork-state":
            c.add_argument("artifact")
            c.add_argument("--executable", required=True)
            c.add_argument("--game-dir", required=True)
            c.add_argument("--boot-timeout-ms", type=int, default=240000)
            c.add_argument("--name", default="derived.sav")
            c.add_argument("--memory", type=json.loads, default=[])
            c.add_argument("--registers", type=json.loads, default={})
            c.add_argument("--backend", choices=["dosbox", "dosbox-qemu", "wine-qemu", "rust-dos", "qemu-dos"])
            c.add_argument("--dos-boot-image")
            c.add_argument("--dos-mcopy")
            c.add_argument("--dos-startup-batch")
            c.add_argument("--dos-arguments")
            c.add_argument("--dos-directory")
            c.add_argument("--dos-file-mode", choices=["checkpointed"])
            c.add_argument("--freedos-runtime", help="Versioned FreeDOS component used to create the saved workspace")
            c.add_argument("--qemu-transport", choices=["pipe", "unix"])
            c.add_argument("--qemu-firmware")
            c.add_argument("--qemu-clock", choices=["standard", "virtual"])
            c.add_argument("--qemu-checkpoint-tool")
            c.add_argument("--qemu-disk-read-profile", choices=["sync-pio"])
            c.add_argument("--kernel")
            c.add_argument("--initramfs")
            c.add_argument(
                "--spectator",
                "--dot-mode",
                "--window",
                dest="window",
                action="store_true",
                help="Request dot-mode: a watch-only DOSBox window or Rust-DOS spectator viewer",
            )
        elif name == "debug-export":
            c.add_argument("artifact")
            c.add_argument("output")
        elif name == "debug-grid":
            c.add_argument("artifact")
            c.add_argument("--name", default="coordinate-grid.png")
            c.add_argument("--step", type=int, default=32)
            c.add_argument(
                "--target",
                type=json.loads,
                help="Optional native [x,y] coordinate marker",
            )
        else:
            c.add_argument("--version", type=int)
            if name == "debug-artifacts":
                c.add_argument("--run")
            if name == "debug-save-script":
                c.add_argument("name")
                c.add_argument("script", type=json.loads, help="JSON script object")
    sub.add_parser("media-modules", help=METHODS["media-modules"])
    c = sub.add_parser("format-modules", help=METHODS["format-modules"])
    c.add_argument(
        "--catalog",
        dest="catalog_path",
        help="Persist/reopen metadata-only SQLite format catalog",
    )
    c = sub.add_parser("intake-inventory", help=METHODS["intake-inventory"])
    c.add_argument(
        "paths", nargs="+", help="Explicit game/collection file or directory roots"
    )
    c.add_argument("--catalog", dest="catalog_path")
    c.add_argument("--max-files", type=int, default=10000)
    c.add_argument("--max-read-bytes", type=int, default=256 * 1024 * 1024)
    c.add_argument("--max-binary-bytes", type=int, default=64 * 1024 * 1024)
    c = sub.add_parser("file-identify", help=METHODS["file-identify"])
    c.add_argument("path")
    c.add_argument("--catalog", dest="catalog_path")
    c.add_argument("--max-binary-bytes", type=int, default=64 * 1024 * 1024)
    c.add_argument("--max-read-bytes", type=int)
    c = sub.add_parser("smk-frame", help=METHODS["smk-frame"])
    c.add_argument("path")
    c.add_argument(
        "output", help="New directory beneath an existing private parent outside Git"
    )
    c.add_argument(
        "--keep-frames",
        type=int,
        default=32,
        help="Retain this many opening and ending images",
    )
    c.add_argument(
        "--max-movie-bytes",
        dest="smk_max_output_bytes",
        type=int,
        default=64 * 1024 * 1024,
    )
    c.add_argument("--ffmpeg", default="ffmpeg")
    c.add_argument("--ffprobe", default="ffprobe")
    c.add_argument("--timeout", type=float, default=120)
    c = sub.add_parser("mve-frame", help=METHODS["mve-frame"])
    c.add_argument("path")
    c.add_argument("output", help="New directory beneath an existing private parent outside Git")
    c.add_argument("--keep-frames", type=int, default=32, help="Retain this many opening and ending images, with explicit bounded reference recovery")
    c.add_argument("--max-movie-bytes", dest="mve_max_output_bytes", type=int, default=64 * 1024 * 1024)
    c.add_argument("--ffmpeg", default="ffmpeg")
    c.add_argument("--timeout", type=float, default=120)
    c = sub.add_parser("capture-audit", help=METHODS["capture-audit"])
    c.add_argument(
        "inputs", nargs="+", help="Finalized AVI files; each keeps its own clock"
    )
    c.add_argument(
        "--output",
        required=True,
        help="New directory beneath an existing private parent outside Git",
    )
    c.add_argument(
        "--every",
        type=int,
        default=0,
        help="Export frames 0,N,2N,...; 0 hashes all without PNG export",
    )
    c.add_argument(
        "--html",
        action="store_true",
        help="Self-contained sampled-frame viewer; requires --every",
    )
    c.add_argument(
        "--timeout", type=float, default=120, help="Host seconds per reader process"
    )
    c.add_argument("--max-frames", type=int, default=10000)
    c.add_argument("--max-frame-bytes", type=int, default=16 * 1024 * 1024)
    c.add_argument("--max-input-bytes", type=int, default=512 * 1024 * 1024)
    c.add_argument("--max-metadata-bytes", type=int, default=32 * 1024 * 1024)
    c.add_argument(
        "--audit-output-bytes",
        dest="capture_max_output_bytes",
        type=int,
        default=512 * 1024 * 1024,
        help="Audit file budget, separate from the global JSON reply budget",
    )
    c.add_argument("--ffmpeg", default="ffmpeg")
    c.add_argument("--ffprobe", default="ffprobe")
    from .media import INSPECT_ADAPTERS
    for name in ("media-inspect", "media-extract"):
        c = sub.add_parser(name, help=METHODS[name])
        c.add_argument("path")
        from .media import media_modules

        choices = tuple(
            item["name"]
            for item in media_modules()["modules"]
            if name in item["methods"]
        )
        c.add_argument("--adapter", required=True, choices=choices)
        c.add_argument("--volume-root")
        c.add_argument("--number", type=int)
        c.add_argument("--base-wad", help="Optional classic base WAD for doom-wad dependency resolution")
        source_choice = c.add_mutually_exclusive_group()
        source_choice.add_argument("--source-member", help="Unique HAG resource name")
        source_choice.add_argument(
            "--source-index",
            type=int,
            help="Exact HAG directory index for duplicate names",
        )
        c.add_argument("--map-path", help="Explicit companion MM source")
        map_choice = c.add_mutually_exclusive_group()
        map_choice.add_argument("--map-member", help="Unique companion HAG member name")
        map_choice.add_argument(
            "--map-index", type=int, help="Exact companion HAG directory index"
        )
        c.add_argument(
            "--expected-size", type=int, help="Decoded length required by raw FAB"
        )
        c.add_argument("--width", type=int, help="Explicit mask width")
        c.add_argument("--height", type=int, help="Explicit mask height")
        if name == "media-inspect":
            c.add_argument("--start", type=int, help="doom-wad member start; default 0")
            c.add_argument("--limit", type=int, help="doom-wad page size; default 40")
            c.add_argument(
                "--index-path",
                help="Explicit TFTD VID companion IDX for structural cross-check",
            )
        if name == "media-extract":
            c.add_argument("output")
            c.add_argument("--member", required=True, help="Inspected member name; PNG atlas adapters also accept all")
            c.add_argument("--palette", type=int, help="doom-wad palette index; default 0")
            c.add_argument("--wad-mode", choices=("raw", "decoded", "both"), help="doom-wad export mode; default both")
            c.add_argument(
                "--max-payload-bytes",
                dest="media_max_output_bytes",
                type=int,
                default=64 * 1024 * 1024,
                help="Payload limit defaults to 64 MiB. WAD accepts up to 512 MiB including the manifest. The reply budget is separate.",
            )
    c = sub.add_parser("media-decode", help=METHODS["media-decode"])
    c.add_argument("path")
    c.add_argument("output")
    c.add_argument("--adapter", required=True, choices=("dinopark-act", "dinopark-pic", "dinopark-abt", "castles2-slb"))
    c.add_argument("--index", type=int)
    c.add_argument("--slot", type=int, help="Original Castles II SLB directory slot; no randomized key selection")
    c.add_argument("--palette-path")
    c.add_argument("--palette-index", type=int, default=0)
    c.add_argument("--palette-policy", choices=("shift2", "replicate6"), default="shift2")
    c.add_argument("--sample-rate", type=int)
    c.add_argument("--channels", type=int, choices=(1, 2))
    c.add_argument("--playback-profile", help="Explicit recovered consumer/driver profile; excludes --sample-rate/--channels")
    c.add_argument("--max-decoded-output-bytes", dest="decode_max_output_bytes", type=int, default=64 * 1024 * 1024)
    c = sub.add_parser("dinopark-animate", help=METHODS["dinopark-animate"])
    c.add_argument("path")
    c.add_argument("--tick", dest="ticks", action="append", type=int, required=True,
                   help="Explicit logical tick; repeat for 1..128 bounded updates, no assumed Hz")
    c.add_argument("--program", dest="program_indices", action="append", type=int)
    c.add_argument("--instruction-budget", type=int, default=256)
    c.add_argument("--display-mode", type=int, choices=(0, 1, 2, 3, 4), default=0)
    c.add_argument("--initial-time", type=int, default=0)
    c.add_argument("--initial-position", dest="initial_positions", nargs=2, action="append", type=int,
                   metavar=("X", "Y"), help="One initial x/y pair per selected actor, in program order")
    for name in ("gog-list", "gog-unpack"):
        c = sub.add_parser(name, help=METHODS[name])
        c.add_argument("path", help="local GOG Inno Setup offline installer")
        if name == "gog-unpack":
            c.add_argument("output", help="new private directory outside the checkout")
        c.add_argument(
            "--include",
            action="append",
            help="repeatable native Inno 5.6.2 member filter; list first",
        )
        c.add_argument(
            "--library-config",
            help="libraries.json to check registered SHA-256 identities (read-only)",
        )
        c.add_argument(
            "--timeout",
            type=int,
            default=300,
            help="bounded native decoding deadline in seconds (1..3600)",
        )
    for name in ("identify", "inspect"):
        c = sub.add_parser(name, help=METHODS[name])
        c.add_argument("path")
        if name == "inspect":
            c.add_argument("--slice-arch", choices=["x86", "x86_64", "arm64"])
            c.add_argument(
                "--image", choices=["auto", "pe", "le", "ne", "mz", "sys", "com", "ail"]
            )
    c = sub.add_parser("ghidra-arm64", help=METHODS["ghidra-arm64"])
    c.add_argument("project")
    c.add_argument("path")
    c.add_argument(
        "--address",
        dest="addresses",
        action="append",
        type=lambda s: int(s, 0),
        required=True,
    )
    c.add_argument(
        "--analyze-headless",
        required=True,
        help="Ghidra support/analyzeHeadless executable",
    )
    c.add_argument("--java-home", help="JDK home used by Ghidra")
    c.add_argument("--max-instructions", type=int, default=64)
    c.add_argument("--timeout-s", type=float, default=120)
    c.add_argument("--decompile-entry", type=lambda s: int(s, 0))
    c.add_argument("--decompile-timeout-s", type=int, default=10)
    c.add_argument("--version", type=int, default=1)
    c = sub.add_parser("macos-observe", help=METHODS["macos-observe"])
    c.add_argument("project")
    c.add_argument("executable")
    c.add_argument("--symbol", required=True)
    c.add_argument("--arg", dest="argv", action="append", default=[])
    c.add_argument("--timeout-seconds", type=float, default=20)
    c.add_argument("--memory-bytes", type=int, default=32)
    c.add_argument("--instruction-count", type=int, default=8)
    c.add_argument("--lldb-path")
    c.add_argument("--version", type=int, default=1)
    for name in (
        "storage-info",
        "migrate-external",
        "source-info",
        "source-candidate",
        "bind-source",
        "new-source-analysis",
    ):
        c = sub.add_parser(name, help=METHODS[name])
        if name == "source-info":
            c.add_argument("project", nargs="?")
            c.add_argument("--catalog")
        else:
            c.add_argument("project")
        if name in ("source-candidate", "bind-source", "new-source-analysis"):
            c.add_argument("path")
        if name in ("migrate-external", "new-source-analysis"):
            c.add_argument("destination")
        if name not in ("storage-info", "migrate-external"):
            c.add_argument("--version", type=int)
        if name == "bind-source":
            c.add_argument(
                "--approval",
                type=json.loads,
                help="Exact source-candidate receipt, only after user approval of this base and candidate",
            )
    c = sub.add_parser("chip8-intake", help=METHODS["chip8-intake"])
    c.add_argument("path")
    c.add_argument("project")
    c.add_argument("--manifest-path", required=True)
    c.add_argument("--manifest-sha256", required=True)
    c.add_argument("--member", required=True)
    c.add_argument("--profile", choices=["chip8-classic-pilot-default-v1"])
    c = sub.add_parser("chip8-intake-info", help=METHODS["chip8-intake-info"])
    c.add_argument("project")
    c.add_argument("--version", type=int)
    c.add_argument("--expected-manifest-sha256")
    c.add_argument("--expected-intake-sha256")
    sub.add_parser("chip8-packages", help=METHODS["chip8-packages"])
    c = sub.add_parser("chip8-closure-resolve", help=METHODS["chip8-closure-resolve"])
    c.add_argument("project")
    c.add_argument("--environment", required=True)
    c.add_argument("--version", type=int)
    c.add_argument("--requirements", type=json.loads)
    c.add_argument("--pins", type=json.loads)
    c.add_argument("--runtime", type=json.loads)
    c.add_argument("--include-analysis", action="store_true")
    c.add_argument("--expected-intake-sha256")
    c = sub.add_parser("chip8-closure-info", help=METHODS["chip8-closure-info"])
    c.add_argument("project")
    c.add_argument("closure")
    c.add_argument("--version", type=int)
    c.add_argument("--expected-intake-sha256")
    c = sub.add_parser("chip8-source-map", help=METHODS["chip8-source-map"])
    c.add_argument("project")
    c.add_argument("closure")
    c.add_argument("--max-instructions", type=int)
    c.add_argument("--max-states", type=int)
    c.add_argument("--max-call-depth", type=int)
    c.add_argument("--version", type=int)
    c.add_argument("--expected-intake-sha256")
    c = sub.add_parser("chip8-source-map-info", help=METHODS["chip8-source-map-info"])
    c.add_argument("project")
    c.add_argument("mapping")
    c.add_argument("--version", type=int)
    c.add_argument("--expected-intake-sha256")
    c = sub.add_parser(
        "import", help="create project from executable or explicit raw code"
    )
    c.add_argument("path")
    c.add_argument("project")
    c.add_argument(
        "--profile",
        choices=["cortex-m", "chip8-classic-pilot-default-v1"],
        help="explicit Cortex-M vector image or bounded classic CHIP-8 ROM profile",
    )
    c.add_argument(
        "--vector-count",
        type=int,
        help="declared number of vector words (16..256)",
    )
    c.add_argument(
        "--arch",
        choices=["x86", "arm64", "thumb", "chip8", "agi"],
        help="explicit raw mode (bypasses executable loader)",
    )
    c.add_argument("--bits", type=int, choices=[16, 32, 64])
    c.add_argument("--base", default=None, type=lambda s: int(s, 0))
    c.add_argument("--entry", type=lambda s: int(s, 0))
    c.add_argument("--load-segment", type=lambda s: int(s, 0), default=0x1000)
    c.add_argument(
        "--image",
        choices=["auto", "pe", "le", "ne", "mz", "sys", "com", "ail"],
        help="select PE, DOS/4GW LE, Win16 NE, MZ, declared DOS COM or AIL driver",
    )
    c.add_argument(
        "--slice-arch",
        choices=["x86", "x86_64", "arm64"],
        help="select a thin/universal Mach-O CPU slice",
    )
    c.add_argument(
        "--module",
        action="store_true",
        help="allow a library without an executable entry",
    )
    c = sub.add_parser("analyze-module", help=METHODS["analyze-module"])
    c.add_argument("path")
    c.add_argument("project")
    c.add_argument("--image", choices=["auto", "pe", "le", "ne", "mz", "sys", "ail"])
    c.add_argument("--slice-arch", choices=["x86", "x86_64", "arm64"])
    c.add_argument("--export")
    c.add_argument("--entry", type=lambda s: int(s, 0))
    c.add_argument("--max-instructions", type=int, default=10000)
    c = sub.add_parser("managed", help=METHODS["managed"])
    c.add_argument("path")
    c.add_argument("--token", type=lambda s: int(s, 0))
    c.add_argument("--max-instructions", type=int)
    c = sub.add_parser("agi-logic", help=METHODS["agi-logic"])
    c.add_argument("logdir")
    c.add_argument("volume_dir")
    c.add_argument("logic", type=int)
    c.add_argument("--profile", required=True, choices=["2.917"])
    c.add_argument("--max-instructions", type=int, default=1000)
    c = sub.add_parser("structure-scan", help=METHODS["structure-scan"])
    c.add_argument("game_dir")
    c.add_argument("--output", required=True)
    c.add_argument("--max-instructions", type=int, default=30000)
    c.add_argument("--max-native", type=int, default=8)
    c.add_argument("--candidate-functions", action="store_true")
    c.add_argument("--max-file-bytes", type=int, default=32*1024*1024)
    c.add_argument("--max-console-views", type=int, default=8)
    c.add_argument("--console-profile")
    c = sub.add_parser("structure-intents", help=METHODS["structure-intents"])
    c.add_argument("report")
    c.add_argument("--offset",type=int,default=0)
    c.add_argument("--limit",type=int,default=5)
    for command, fields in (("structure-compose",("spec",)),("structure-trace",("spec","trace")),
                            ("structure-compare",("expected","actual")),("structure-episode",("episode",))):
        c = sub.add_parser(command,help=METHODS[command])
        for field in fields:c.add_argument(field)
    c = sub.add_parser("structure-info", help=METHODS["structure-info"])
    c.add_argument("report")
    c.add_argument("--lead-id")
    c.add_argument("--pattern")
    c.add_argument("--offset", type=int, default=0)
    c.add_argument("--limit", type=int, default=5)
    c = sub.add_parser("agi-scenes", help=METHODS["agi-scenes"])
    c.add_argument("game_dir")
    c.add_argument("--profile", required=True, choices=["2.917"])
    c.add_argument("--stage", choices=["outline", "resolve"], default="resolve")
    c.add_argument("--include-ir", action="store_true")
    c.add_argument("--include-text", action="store_true")
    c.add_argument("--max-updates", type=int, default=200000)
    c.add_argument("--max-instructions", type=int, default=100000)
    c.add_argument("--max-code-bytes", type=int, default=1048576)
    c = sub.add_parser("kq1-bow-intents", help=METHODS["kq1-bow-intents"])
    c.add_argument("game_dir")
    c.add_argument("--output", required=True)
    c.add_argument("--uil")
    c.add_argument("--udl")
    c = sub.add_parser("kq1-bow-evaluate", help=METHODS["kq1-bow-evaluate"])
    c.add_argument("package")
    c.add_argument("--state-file", required=True)
    c.add_argument("--event-file")
    c = sub.add_parser(
        "debug-spatial-domain-audit", help=METHODS["debug-spatial-domain-audit"]
    )
    c.add_argument("project")
    c.add_argument("revision")
    c.add_argument("--version", type=int)
    c.add_argument("--max-checks", type=int, default=4096)
    sub.add_parser("decoder-modules", help=METHODS["decoder-modules"])
    for name in ("module-analyze", "module-lift"):
        c = sub.add_parser(name, help=METHODS[name])
        c.add_argument("module")
        c.add_argument("path")
        c.add_argument("--volume-dir")
        c.add_argument("--logic", type=int)
        c.add_argument("--profile", choices=["2.917", "kyrandia1-dos", "lol1-dos"])
        c.add_argument(
            "--max-instructions",
            type=int,
            default=40 if name == "module-analyze" else 128,
        )
        if name == "module-analyze":
            c.add_argument("--address", type=lambda s: int(s, 0))
            c.add_argument("--function-index", type=int)
        else:
            c.add_argument("--state-file", required=True)
            c.add_argument("--entry-offset", type=lambda s: int(s, 0),
                           help="Optional module-specific entry; omit to use the module's own default")
            c.add_argument("--stop-offset", dest="stop_offsets", action="append", type=lambda s: int(s, 0))
            c.add_argument("--stop-point", dest="stop_points", action="append", help="LOGIC:OFFSET component boundary")
            c.add_argument("--callee-entry", dest="callee_entries", action="append", help="LOGIC:OFFSET cached scan-entry witness")
            c.add_argument("--max-call-depth", type=int)
            c.add_argument("--control-flow", choices=["tree", "compact"])
            c.add_argument(
                "--allow-opaque",
                action="store_const",
                const=True,
                default=None,
                help="Retain known unmodeled actions in a non-executable compact graph",
            )
            c.add_argument(
                "--effect-profile",
                choices=["agi-2.917"],
                help="Explicit object/resource effect contract",
            )
    c = sub.add_parser("zmachine-disasm", help=METHODS["zmachine-disasm"])
    c.add_argument("path")
    c.add_argument("--address", type=lambda s: int(s, 0))
    c.add_argument("--max-instructions", type=int, default=40)
    c = sub.add_parser("zmachine-analyze", help=METHODS["zmachine-analyze"])
    c.add_argument("path")
    c.add_argument(
        "--entry", dest="entry_points", action="append", type=lambda s: int(s, 0)
    )
    c.add_argument("--max-instructions", type=int, default=10000)
    c=sub.add_parser('zmachine-udc-capture',help=METHODS['zmachine-udc-capture'])
    c.add_argument('path');c.add_argument('--max-instructions',type=int,default=10000)
    c=sub.add_parser('zmachine-udc-compile',help=METHODS['zmachine-udc-compile'])
    c.add_argument('definition_file')
    c.add_argument('--mode',choices=('original-layout','experiment'),default='original-layout')
    c.add_argument('--edits',dest='edits_file');c.add_argument('--assumptions',dest='assumptions_file')
    c = sub.add_parser("decoder-check", help=METHODS["decoder-check"])
    c.add_argument("data")
    c.add_argument("--bits", type=int, choices=[16, 32, 64], default=64)
    c.add_argument("--address", type=lambda s: int(s, 0), default=0)
    c.add_argument("--scan-offsets", action="store_true")
    c.add_argument("--max-candidates", type=int, default=16)
    for name in ("code-backings", "code-blocks", "code-layout"):
        c = sub.add_parser(name, help=METHODS[name])
        c.add_argument("project")
        c.add_argument("--entry", dest="entries", action="append", required=True)
        c.add_argument("--version", type=int)
        c.add_argument("--cs", type=lambda s: int(s, 0))
        c.add_argument("--max-instructions", type=int, default=10000)
        if name == "code-blocks":
            c.add_argument("--split-at", dest="split_at", action="append")
        if name == "code-layout":
            c.add_argument("--assumptions", dest="assumptions_file", required=True)
            c.add_argument("--order", dest="order_file")
            c.add_argument("--entry-references", dest="entry_references_file")
            c.add_argument("--base", type=lambda s: int(s, 0), default=0)
    for name in ('udc-dos-define', 'udc-dos-info', 'udc-dos-implementation',
                 'udc-dos-implementation-info', 'udc-dos-compile'):
        c = sub.add_parser(name, help=METHODS[name]); c.add_argument('project')
        if name == 'udc-dos-define':
            c.add_argument('name'); c.add_argument('native_definition')
            c.add_argument('--data', dest='data_file'); c.add_argument('--references', dest='references_file')
            c.add_argument('--parent'); c.add_argument('--author', default='agent')
        elif name == 'udc-dos-implementation-info':
            c.add_argument('implementation')
        else:
            c.add_argument('definition')
            if name == 'udc-dos-info':
                c.add_argument('--full', dest='include_blocks', action='store_true')
            elif name == 'udc-dos-implementation':
                c.add_argument('block'); c.add_argument('code')
                c.add_argument('--expected-block-revision', required=True)
                c.add_argument('--purpose', choices=('experiment', 'register-equivalence'), default='experiment')
                c.add_argument('--projection', dest='projection_file')
                c.add_argument('--references', dest='references_file')
                c.add_argument('--parent'); c.add_argument('--author', default='agent')
            else:
                c.add_argument('--implementations', dest='implementations_file')
                c.add_argument('--entry'); c.add_argument('--block-order', dest='block_order_file')
                c.add_argument('--assumptions', dest='assumptions_file')
                c.add_argument('--code-base', type=lambda s:int(s,0))
                c.add_argument('--container', choices=('com', 'mz'), default='com')

    for name in ("udc-native-capture", "udc-native-info", "udc-native-compile"):
        c = sub.add_parser(name, help=METHODS[name])
        c.add_argument("project")
        if name == "udc-native-capture":
            c.add_argument("name")
            c.add_argument("--entry", dest="entries", action="append", required=True)
            c.add_argument("--version", type=int)
            c.add_argument("--cs", type=lambda s: int(s, 0))
            c.add_argument("--max-instructions", type=int, default=10000)
            c.add_argument("--split-at", dest="split_at", action="append")
            c.add_argument("--parent")
            c.add_argument("--author", default="agent")
        else:
            c.add_argument("definition")
            if name == "udc-native-info":
                c.add_argument("--full", dest="include_blocks", action="store_true")
            else:
                c.add_argument(
                    "--mode",
                    choices=("original-layout", "relayout"),
                    default="original-layout",
                )
                c.add_argument("--assumptions", dest="assumptions_file")
                c.add_argument("--base", type=lambda s: int(s, 0), default=0)
                c.add_argument("--order", dest="order_file")
                c.add_argument("--block-order", dest="block_order_file")
                c.add_argument("--entry-references", dest="entry_references_file")
    for name in [
        "status",
        "analyze",
        "functions",
        "disasm",
        "xrefs",
        "rename",
        "comment",
        "versions",
        "patch",
        "issues",
        "render",
        "info",
        "header",
        "sections",
        "imports",
        "exports",
        "strings",
        "items",
        "queue",
        "represent",
        "recover-imports",
        "segments",
        "code-regions",
        "locate",
        "function-patterns",
        "analysis-status",
        "calls",
        "cfg",
        "render-cfg",
        "memory-accesses",
        "refresh-facts",
        "libraries",
        "relocations",
        "linkage",
        "refresh-metadata",
        "refresh-dos-state",
    ]:
        c = sub.add_parser(name, help=METHODS[name])
        c.add_argument("project")
        if name != "versions":
            c.add_argument("--version", type=int)
        if name in (
            "xrefs",
            "rename",
            "comment",
            "patch",
            "represent",
            "locate",
            "cfg",
            "render-cfg",
            "memory-accesses",
        ):
            c.add_argument("address")
        if name in (
            "analyze",
            "disasm",
            "xrefs",
            "render",
            "locate",
            "cfg",
            "render-cfg",
        ):
            c.add_argument("--cs", type=lambda s: int(s, 0))
        if name == "analyze":
            for register in ("ds", "es", "ss"):
                c.add_argument("--" + register, type=lambda s: int(s, 0))
        if name in ("analyze", "represent", "cfg", "render-cfg", "refresh-dos-state"):
            if name == "analyze":
                c.add_argument("--start")
            c.add_argument("--max-instructions", type=int, default=10000)
        if name in (
            "functions",
            "xrefs",
            "issues",
            "sections",
            "imports",
            "exports",
            "strings",
            "items",
            "queue",
            "function-patterns",
            "calls",
            "memory-accesses",
            "libraries",
            "relocations",
        ):
            c.add_argument("--limit", type=int, default=200)
        if name in (
            "functions",
            "sections",
            "imports",
            "exports",
            "strings",
            "items",
            "queue",
            "function-patterns",
            "calls",
            "memory-accesses",
            "libraries",
            "relocations",
        ):
            c.add_argument("--offset", type=int, default=0)
        if name in ("disasm", "render"):
            c.add_argument("--address")
            c.add_argument("--lines", type=int, default=40)
        if name == "xrefs":
            c.add_argument("--direction", choices=["to", "from"], default="to")
        if name == "rename":
            c.add_argument("name")
        if name == "comment":
            c.add_argument("text")
        if name in ("rename", "comment", "represent"):
            c.add_argument("--author", default="agent")
        if name == "represent":
            c.add_argument(
                "representation",
                choices=[
                    "code",
                    "byte",
                    "word",
                    "dword",
                    "qword",
                    "pointer",
                    "ascii",
                    "utf-16le",
                    "unexplored",
                ],
            )
            c.add_argument("--size", type=int)
            c.add_argument(
                "--defer",
                action="store_true",
                help="change representation and leave reanalysis queued",
            )
        if name in ("cfg", "render-cfg"):
            c.add_argument("--highlight", dest="highlights", action="append")
        if name == "render-cfg":
            c.add_argument("output")
        if name == "memory-accesses":
            c.add_argument("--size", type=int, default=1)
            c.add_argument("--access", choices=["all", "read", "write"], default="all")
            c.add_argument(
                "--no-unresolved", dest="include_unresolved", action="store_false"
            )
        if name == "function-patterns":
            c.add_argument("--scan-unexplored", action="store_true")
        if name == "calls":
            c.add_argument(
                "--kind",
                choices=["all", "function", "library", "unresolved"],
                default="all",
            )
        if name == "recover-imports":
            c.add_argument(
                "export_map", help="JSON list of runtime module export addresses"
            )
            c.add_argument("--max-slots", type=int, default=4096)
            c.add_argument("--gap-limit", type=int, default=10)
        if name == "patch":
            c.add_argument("data", help="replacement hex bytes; creates child version")
            c.add_argument("--label", default="patch")
            c.add_argument("--origin", default="agent supplied bytes")
        if name == "render":
            c.add_argument("output")
            c.add_argument("--format", choices=["svg", "png"])
    for name in (
        "auto-analyze",
        "advanced-status",
        "function-analysis",
        "function-membership",
        "define-type",
        "apply-type",
        "types",
        "export-types",
        "import-types",
        "typed-data",
        "set-summary",
        "set-function-type",
        "capture-signature",
        "import-signatures",
        "export-signatures",
        "summaries",
        "add-signature",
        "signatures",
        "call-effects",
    ):
        c = sub.add_parser(name, help=METHODS[name])
        c.add_argument("project")
        c.add_argument("--version", type=int)
        if name in (
            "function-analysis",
            "apply-type",
            "typed-data",
            "set-summary",
            "set-function-type",
            "capture-signature",
        ):
            c.add_argument("address")
        if name in (
            "function-analysis",
            "set-summary",
            "auto-analyze",
            "set-function-type",
            "capture-signature",
        ):
            c.add_argument("--cs", type=lambda s: int(s, 0))
        if name == "auto-analyze":
            c.add_argument("--start")
            c.add_argument("--abi")
            for field, default in [
                ("max-instructions", 10000),
                ("max-functions", 200),
                ("max-steps", 100000),
                ("max-entries", 256),
                ("max-rounds", 8),
            ]:
                c.add_argument("--" + field, type=int, default=default)
            for register in ("ds", "es", "ss"):
                c.add_argument("--" + register, type=lambda s: int(s, 0))
        if name == "function-membership":
            c.add_argument("--max-work", type=int, default=1000000)
            c.add_argument("--max-instructions", type=int, default=100000)
        if name == "define-type":
            c.add_argument("name")
            c.add_argument("definition_file")
        if name == "apply-type":
            c.add_argument("type_name")
            c.add_argument("--name")
        if name == "set-function-type":
            c.add_argument("type_name")
        if name == "typed-data":
            c.add_argument("--max-items", type=int, default=256)
        if name == "set-summary":
            c.add_argument("name")
            c.add_argument("--abi")
            c.add_argument("--prototype-file")
            c.add_argument("--summary-file")
        if name == "capture-signature":
            c.add_argument("name")
            c.add_argument("--max-instructions", type=int, default=4096)
        if name in ("import-signatures", "import-types"):
            c.add_argument("catalog_file")
        if name == "export-types":
            c.add_argument("--output", help="write the raw catalog to a new file")
            c.add_argument(
                "--name",
                dest="names",
                action="append",
                help="select a type and its dependencies; repeat to select more",
            )
        if name == "add-signature":
            c.add_argument("signature_file")
        if name in (
            "define-type",
            "apply-type",
            "set-summary",
            "set-function-type",
            "capture-signature",
            "import-types",
        ):
            c.add_argument("--author", default="agent")
        if name == "call-effects":
            c.add_argument("--address")
            c.add_argument("--size", type=int, default=1)
            c.add_argument("--access", choices=["all", "read", "write"], default="all")
            c.add_argument(
                "--no-unresolved", dest="include_unresolved", action="store_false"
            )
            c.add_argument("--limit", type=int, default=200)
            c.add_argument("--offset", type=int, default=0)
    for name in (
        "attach-file",
        "files",
        "file-bytes",
        "apply-file-type",
        "file-data",
        "file-reference",
        "file-xrefs",
    ):
        c = sub.add_parser(name, help=METHODS[name])
        c.add_argument("project")
        c.add_argument("--version", type=int)
        if name == "attach-file":
            c.add_argument("path")
            c.add_argument("--name")
            c.add_argument("--kind", default="data")
        elif name == "files":
            c.add_argument("--limit", type=int, default=200)
            c.add_argument("--offset", type=int, default=0)
        elif name == "file-bytes":
            c.add_argument("name")
            c.add_argument("--offset", type=lambda s: int(s, 0), default=0)
            c.add_argument("--size", type=lambda s: int(s, 0), default=64)
        else:
            if name == "file-reference":
                c.add_argument("address")
            c.add_argument("file")
            if name in ("file-reference", "file-xrefs"):
                c.add_argument("offset", type=lambda s: int(s, 0))
            else:
                c.add_argument("--offset", type=lambda s: int(s, 0), default=0)
            if name == "apply-file-type":
                c.add_argument("type_name")
                c.add_argument("--name")
            if name == "file-data":
                c.add_argument("--max-items", type=int, default=256)
            if name == "file-reference":
                c.add_argument("--width", type=lambda s: int(s, 0), default=1)
                c.add_argument("--count", type=int, default=1)
                c.add_argument("--stride", type=lambda s: int(s, 0))
                c.add_argument(
                    "--access",
                    choices=["read", "write", "read_write", "address", "unknown"],
                    default="unknown",
                )
                c.add_argument("--evidence", required=True)
                c.add_argument("--cs", type=lambda s: int(s, 0))
            if name == "file-xrefs":
                c.add_argument("--size", type=lambda s: int(s, 0), default=1)
                c.add_argument("--limit", type=int, default=200)
                c.add_argument("--page-offset", type=int, default=0)
                c.add_argument(
                    "--active-only", dest="include_stale", action="store_false"
                )
        if name in ("attach-file", "apply-file-type", "file-reference"):
            c.add_argument("--author", default="agent")
    for name in (
        "link-labels",
        "rename-file",
        "label-info",
        "label-links",
        "unlink-labels",
    ):
        c = sub.add_parser(name, help=METHODS[name])
        c.add_argument("project")
        c.add_argument("--version", type=int)
        if name == "link-labels":
            c.add_argument("left", type=json.loads)
            c.add_argument("right", type=json.loads)
            c.add_argument("--size", type=lambda s: int(s, 0), default=1)
            c.add_argument("--evidence", required=True)
            c.add_argument("--name")
            c.add_argument("--author", default="agent")
        elif name == "label-links":
            c.add_argument("--include-removed", action="store_true")
            c.add_argument("--limit", type=int, default=200)
            c.add_argument("--offset", type=int, default=0)
        elif name == "unlink-labels":
            c.add_argument("link_id", type=int)
            c.add_argument("--reason", required=True)
            c.add_argument("--author", default="agent")
        elif name == "rename-file":
            c.add_argument("file")
            c.add_argument("offset", type=lambda s: int(s, 0))
            c.add_argument("name")
            c.add_argument("--author", default="agent")
        else:
            c.add_argument("endpoint", type=json.loads)
    c = sub.add_parser(
        "serve", help="JSON-lines stdin/stdout protocol; no listening socket"
    )
    c.add_argument("--project")
    c = sub.add_parser("request", help="one JSON request")
    c.add_argument("json")
    for name in ('rtlink-inspect', 'rtlink-extract', 'rtlink-disasm'):
        c = sub.add_parser(name, help=METHODS[name])
        c.add_argument('path')
        if name == 'rtlink-extract':
            c.add_argument('output')
            c.add_argument('--expected-sha256')
        elif name == 'rtlink-disasm':
            c.add_argument('--overlay-id', type=int, required=True)
            c.add_argument('--offset', type=lambda s: int(s, 0), default=0)
            c.add_argument('--max-instructions', type=int, default=64)
            c.add_argument('--max-bytes', type=int, default=4096)
    c = sub.add_parser("methods", help="describe JSON methods")
    selection = c.add_mutually_exclusive_group()
    selection.add_argument("--method", help="Show the full description of one JSON method")
    selection.add_argument("--details", action="store_true", help="Return all descriptions, possibly as an output artifact")
    return root


def _udc_command(command, args):
    """Bounded metadata replies; original binary and lifted source stay in files."""
    import hashlib
    from .udc import (
        capture_dos_definition,
        definition_info,
        shared_programs,
        compile_dos,
        UDCQualificationError,
    )

    def read(path, limit=4 * 1024 * 1024):
        with open(path, "rb") as stream:
            raw = stream.read(limit + 1)
        if len(raw) > limit:
            raise ValueError("input exceeds its size budget")
        return raw

    def read_json(path):
        def pairs(values):
            result = {}
            for key, value in values:
                if key in result:
                    raise ValueError("duplicate JSON field")
                result[key] = value
            return result

        return json.loads(read(path), object_pairs_hook=pairs)

    def write_json(path, value):
        raw = (
            json.dumps(
                value, sort_keys=True, separators=(",", ":"), allow_nan=False
            ).encode()
            + b"\n"
        )
        with open(path, "xb") as stream:
            stream.write(raw)
        return {
            "output": str(Path(path).resolve()),
            "size": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(),
        }

    def compact_verification(value):
        return {k: v for k, v in value.items() if k != "outputs"} | {
            "outputs": {
                name: {k: v for k, v in result.items() if k != "spec"}
                for name, result in value.get("outputs", {}).items()
            }
        }

    try:
        if command.startswith("udl-"):
            from .udl_blocks import lift_asm_block, lift_c_block, verify_block

            if command == "udl-verify":
                result = verify_block(
                    read_json(args["lift"]),
                    read_json(args["program"]),
                    timeout_ms=args["timeout_ms"],
                )
                exported = write_json(args["output"], result) if args["output"] else {}
                emit({**compact_verification(result), **exported})
                return 0 if result["status"] == "equivalent_under_assumptions" else 1
            bindings = read_json(args["bindings"])
            raw = read(args["source"], 1024)
            lift = (lift_asm_block if command == "udl-lift-asm" else lift_c_block)(
                raw if command == "udl-lift-asm" else raw.decode("utf-8"),
                bindings,
                inputs=args["input"],
                outputs=args["output_register"],
            )
            emit(
                {
                    "status": "lifted",
                    "scope": lift["scope"],
                    **write_json(args["output"], lift),
                }
            )
            return 0
        from .project import Project

        with Project(args["project"]) as project:
            if command == "udc-capture":
                result = capture_dos_definition(
                    project,
                    args["name"],
                    resources=read_json(args["resources"])
                    if args["resources"]
                    else None,
                    semantic_blocks=read_json(args["blocks"])
                    if args["blocks"]
                    else None,
                    version=args["version"],
                    parent=args["parent"],
                    author=args["author"],
                    main_name=args["main_name"],
                )
            elif command == "udc-info":
                result = definition_info(
                    project, args["definition"], include_blocks=args["full"]
                )
            elif command == "udc-programs":
                programs = shared_programs(
                    project, args["definition"], role=args["role"]
                )
                result = {
                    "definition": args["definition"],
                    "role": args["role"],
                    "program_count": len(programs),
                    **write_json(args["output"], programs),
                }
            else:
                result = compile_dos(
                    project,
                    args["definition"],
                    args["output"],
                    programs=read_json(args["programs"]) if args["programs"] else None,
                )
                # Full artifact/proof receipts are saved alongside emitted files.
                result = {
                    k: result[k]
                    for k in (
                        "output",
                        "definition",
                        "definition_sha256",
                        "primary",
                        "scope",
                        "generated_dos_lowering",
                        "native_execution",
                    )
                } | {
                    "artifact_count": len(result["artifacts"]),
                    "qualification": {
                        k: v
                        for k, v in result["qualification"].items()
                        if k != "proofs"
                    },
                    "manifest": str(Path(result["output"]) / "udc-manifest.json"),
                }
            if "artifacts" in result and not args.get("full"):
                result = {k: v for k, v in result.items() if k != "artifacts"} | {
                    "artifact_count": len(result["artifacts"])
                }
            emit(result)
            return 0
    except UDCQualificationError as error:
        emit(
            {
                "complete": False,
                "status": "refused",
                "error": str(error),
                "verification": compact_verification(error.verification),
            }
        )
        return 1
    except (
        ValueError,
        OSError,
        KeyError,
        TypeError,
        RecursionError,
        sqlite3.Error,
    ) as error:
        emit({"complete": False, "status": "refused", "error": str(error)})
        return 1


def _language_command(command, args):
    """Local language/harness entry points; user stories and states stay external."""

    def read_json(path, limit=65536):
        with open(path, "rb") as stream:
            raw = stream.read(limit + 1)
        if len(raw) > limit:
            raise ValueError("JSON input exceeds its size budget")
        return json.loads(raw)

    try:
        if command == "story-info":
            from .zmachine import inspect_story

            emit(inspect_story(args["story"]))
            return 0
        if command == "zork-recover":
            from .zork_recovery import recover_mailbox

            emit(recover_mailbox(args["story"]))
            return 0
        if command == "zork-uil":
            from .zork_uil import convert_story

            emit(
                convert_story(
                    args["story"],
                    output=args["output"],
                    mapping=args["mapping"],
                    world=args["world"],
                )
            )
            return 0
        if command == "zork-intents":
            from .zork_intent_export import export_intents

            emit(
                export_intents(
                    args["story"],
                    output=args["output"],
                    ir=args["ir"],
                    uil=args["uil"],
                    udl=args["udl"],
                )
            )
            return 0
        if command == "zork-scenes":
            from .zork_scene_export import export_scenes

            emit(
                export_scenes(
                    args["story"],
                    output=args["output"],
                    intents=args["intents"],
                    uil=args["uil"],
                    udl=args["udl"],
                    dispatch=args["dispatch"],
                )
            )
            return 0
        if command.startswith("il-"):
            from .interaction_il import execute_il, validate_il
            from .il_recovery import save_il, load_il

            if command in ("il-check", "il-run"):
                program = read_json(args["program"])
                validate_il(program)
                result = (
                    {"complete": True, "status": "valid", "role": program["role"]}
                    if command == "il-check"
                    else execute_il(
                        program,
                        state=read_json(args["state"]) if args["state"] else None,
                        capabilities=args["capability"],
                        max_steps=args["max_steps"],
                        max_call_depth=args["max_call_depth"],
                        effect_context=read_json(args["effect_context"])
                        if args["effect_context"]
                        else None,
                        checkpoint=read_json(args["checkpoint"])
                        if args["checkpoint"]
                        else None,
                        host_result=read_json(args["host_result"])
                        if args["host_result"]
                        else None,
                    )
                )
                emit(result)
                return 0 if result["complete"] else 1
            from .project import Project

            with Project(args["project"]) as project:
                if command == "il-info":
                    result = load_il(project, args["revision"], version=args["version"])
                else:
                    if args["source"]:
                        project.attach_file(
                            args["source"],
                            name=args["source_name"],
                            version=args["version"],
                        )
                    result = save_il(
                        project,
                        args["name"],
                        read_json(args["program"]),
                        version=args["version"],
                        parent=args["parent"],
                    )
                emit(result)
            return 0
        from .zork import ZorkSession, NamedZorkHarness, ZorkError

        with ZorkSession(
            args["story"],
            python=args["python"],
            seed=args["seed"],
            timeout_ms=args["timeout_ms"],
        ) as session:
            if args["resume"]:
                session.restore_checkpoint(args["resume"])
            harness = (
                NamedZorkHarness(session, read_json(args["scenes"]))
                if args["scenes"]
                else None
            )
            emit(
                {
                    "status": "ready",
                    **session.observe(),
                    "story": session.story_info,
                    "policy": {"assisted_travel": False},
                }
            )
            while True:
                line = sys.stdin.readline(1024 * 1024 + 1)
                if not line:
                    break
                if len(line.encode()) > 1024 * 1024 or not line.endswith("\n"):
                    raise ValueError("Incomplete or excessive request line")
                request = json.loads(line)
                if not isinstance(request, dict):
                    raise ValueError("Expected request object")
                op = request.get("op")
                executed = False
                if op == "observe" and set(request) == {"op"}:
                    result = session.observe()
                elif op == "command" and set(request) == {"op", "text"}:
                    result = session.command(request["text"])
                    executed = True
                elif op in ("save", "restore") and set(request) == {"op", "path"}:
                    result = (
                        session.save_checkpoint
                        if op == "save"
                        else session.restore_checkpoint
                    )(request["path"])
                elif (
                    harness
                    and op in ("scene", "reacquire")
                    and set(request) == {"op", "scene"}
                ):
                    result = (harness.observe if op == "scene" else harness.reacquire)(
                        request["scene"]
                    )
                elif (
                    harness
                    and op == "act"
                    and set(request) == {"op", "scene", "action", "token"}
                ):
                    result = harness.act(
                        request["scene"], request["action"], request["token"]
                    )
                    executed = True
                else:
                    raise ValueError("Unsupported request or fields")
                if executed and args["checkpoint"]:
                    result["checkpoint"] = session.save_checkpoint(args["checkpoint"])
                emit(result)
                if result.get("outcome") == "unexpected":
                    return 1
        return 0
    except (ValueError, OSError, RuntimeError, EOFError, KeyError, TypeError) as error:
        emit({"complete": False, "status": "stopped", "error": str(error)})
        return 1


def main(argv=None):
    args = vars(parser().parse_args(argv))
    try:
        policy = OutputPolicy.from_environment(
            max_inline_bytes=args.pop("max_output_bytes"),
            artifact_dir=args.pop("output_artifact_dir"),
        )
    except ValueError as error:
        print(
            json.dumps(
                {"complete": False, "status": "refused", "error": str(error)},
                separators=(",", ":"),
            ),
            flush=True,
        )
        return 1
    with output_policy_context(policy):
        code = _dispatch(args)
        return 2 if code == 0 and policy.delivery_failed else code


def _dispatch(args):
    command = args.pop("command")
    if command == "z-controller":
        from .z_controller import serve as serve_z_controller

        options = {"spatial_mode": args["spatial_mode"]}
        if args["version_id"] is not None:
            options["version"] = args["version_id"]
        try:
            if args["backend"] is not None:
                options["backend"] = args["backend"]
            for field in ("real_mode", "deterministic", "native_extensions"):
                if args[field]:
                    if args["backend"] != "rust-dos":
                        raise ValueError(f"--{field.replace('_', '-')} requires --backend rust-dos")
                    options[field] = True
            for field in ("arguments", "guest_dir"):
                if args[field] is not None:
                    if args["backend"] != "rust-dos":
                        raise ValueError(f"--{field.replace('_', '-')} requires --backend rust-dos")
                    options[field] = args[field]
            from .z_qemu import launch_options as z_qemu_options

            options.update(z_qemu_options(args))
            return serve_z_controller(
                args["project"],
                args["executable"],
                args["game_dir"],
                args["actions"],
                root=args["root"],
                debugger_options=options,
                input_stream=sys.stdin,
                output_stream=sys.stdout,
                error_stream=sys.stderr,
            )
        except (ValueError, OSError, RuntimeError) as error:
            emit({"ok": False, "error": str(error)})
            return 1
    if command.startswith("uil-"):
        try:
            from .uil_api import invoke_common

            result = invoke_common(
                command, {k: v for k, v in args.items() if v is not None}
            )
            emit(result)
            return (
                1
                if isinstance(result, dict)
                and result.get("status") in ("refused", "pending_host")
                else 0
            )
        except (
            ValueError,
            TypeError,
            KeyError,
            OSError,
            sqlite3.Error,
            RecursionError,
        ) as error:
            emit({"status": "refused", "error": str(error)})
            return 1
    if command == "shadowrun-z":
        from .shadowrun_city_view import open_runtime
        from .shadowrun_z import ShadowrunZBackend
        from .text_projection import serve_stream

        try:
            backend = ShadowrunZBackend(
                open_runtime(
                    args["rom_path"],
                    snapshot=args["snapshot"],
                    profile=args["profile"],
                    preset=args["preset"],
                ),
                policy=args["policy"],
            )
            serve_stream(backend, sys.stdin, sys.stdout)
            return 0
        except (ValueError, OSError, KeyError, TypeError) as error:
            print(
                json.dumps(
                    {"complete": False, "status": "refused", "reason": str(error)}
                ),
                flush=True,
            )
            return 1
    if command in ("media-inspect", "media-extract"):
        for index_option, member_option in (
            ("source_index", "source_member"),
            ("map_index", "map_member"),
        ):
            index = args.pop(index_option, None)
            if index is not None:
                args[member_option] = index
    if command == "media-extract":
        args["max_output_bytes"] = args.pop("media_max_output_bytes")
    if command == "media-decode":
        args["max_output_bytes"] = args.pop("decode_max_output_bytes")
    if command == "smk-frame":
        args["max_output_bytes"] = args.pop("smk_max_output_bytes")
    if command == "mve-frame":
        args["max_output_bytes"] = args.pop("mve_max_output_bytes")
    if command == "capture-audit":
        args["max_output_bytes"] = args.pop("capture_max_output_bytes")
    if command.startswith(("udc-", "udl-")) and not command.startswith(("udc-native-", "udc-dos-")):
        return _udc_command(command, args)
    if command in (
        "story-info",
        "zork",
        "zork-recover",
        "zork-uil",
        "zork-intents",
        "zork-scenes",
        "il-check",
        "il-run",
        "il-store",
        "il-info",
    ):
        return _language_command(command, args)
    if command == "text-host":
        from .text_host import host

        try:
            path = Path(args["configuration"])
            if not path.is_file() or path.stat().st_size > 1024 * 1024:
                raise ValueError("Expected a text host configuration at most 1 MiB")
            configuration = json.loads(path.read_text())
            if args["fair_play"]:
                configuration = dict(
                    configuration, fair_play=True, spatial_mode="physical"
                )
            if args["spatial_mode"] is not None:
                configuration = dict(configuration, spatial_mode=args["spatial_mode"])
            emit(
                host(
                    configuration,
                    on_listen=lambda address: emit({"text_player_endpoint": address}),
                )
            )
            return 0
        except (ValueError, OSError) as error:
            emit({"ok": False, "error": str(error)})
            return 1
    if command == "fuzz":
        from .debug_fuzz_native import run_native_fuzz
        try:
            result = run_native_fuzz(args["configuration"])
            emit(result)
            return 0 if result["report"]["stop_reason"] == "completed" else 1
        except (ValueError, OSError, RuntimeError, sqlite3.Error) as error:
            reason = str(error)
            emit({"ok": False, "error": reason if reason.startswith("native_fuzz_") else "native_fuzz_refused"})
            return 1
    if command == "serve":
        return serve(args["project"])
    if command == "debug":
        project = args.pop("project")
        return serve(project, {k: v for k, v in args.items() if v is not None})
    if command == "request":
        try:
            request = load_request(args["json"])
        except (ValueError, RecursionError) as e:
            emit(
                {
                    "id": None,
                    "ok": False,
                    "error": {"type": "InvalidJSON", "message": str(e)},
                }
            )
            return 1
    else:
        request = {
            "method": "help" if command == "methods" else command,
            "params": {k: v for k, v in args.items() if v is not None},
        }
    result = respond(request)
    emit(result)
    if command == "preflight" and result["ok"]:
        body = result["result"]
        if body["status"] != "ready":
            return 1
    if command in ("doctor", "capture-audit") and result["ok"]:
        body = result["result"]
        status = (
            body["execution"]["status"]
            if body.get("format") == "fdisbull-output-ref-1"
            else body["status"]
        )
        if status != "passed":
            return 1
    if command in ("macos-session", "macos-session-recover") and result["ok"]:
        body = result["result"]
        status = (
            body["execution"]["status"]
            if body.get("format") == "fdisbull-output-ref-1"
            else body["status"]
        )
        if status != "confirmed":
            return 1
    return 0 if result["ok"] else 1
