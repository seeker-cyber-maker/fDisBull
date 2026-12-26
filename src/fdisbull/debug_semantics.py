"""Additive observation contracts. Native evidence is never replaced."""

PE_TRACE_SEMANTICS = ('instructions completed by the selected stopped thread; '
                      'pre-instruction registers; peer threads held per step')


def contract(backend, *, deterministic=False, native_features=()):
    if backend=='rust-dos':
        result = {'format':'fdisbull-debug-semantics-1','backend':backend,
                'native_hooks_available':True,
                'hook_dispatch':'paused_rpc',
                'instruction_access_stage':'checked operands, native fetch and paused readback unless substituted',
                'layered_access':'paused substitutions expose original data bytes and consume no native cycles',
                'rep_restart':'bounded native group with paused CX/IP edits, no interrupt timing guarantee',
                'execution_breakpoint_stage':'before-instruction',
                'watchpoint_stage':'observed value change, instruction completion unknown',
                'trace_registers_stage':'before-instruction',
                'trace_completion':'observed instruction bytes and registers, completion unknown',
                'timing':('native guest millisecond boundaries with optional profile worker, verify observed batching'
                          if deterministic else 'polled emulated time with bounded host wait, no acceleration'),
                'address_context':'static DOS addresses use the program entry displacement',
                'guest_exit_reporting':'program_exit stops include child programs, guest_exit returns to the shell'}
        if 'run_data_range_v1' in native_features:
            result['data_breakpoint_stage'] = 'after the matching interpreter handler, including unchanged stores'
            count = 'up to 32' if 'run_data_multi_v1' in native_features else 'one'
            result['data_breakpoint_scope'] = f'conventional DOS RAM, {count} concurrent range(s), inspect data_watch for interruptions'
        if 'run_data_rep_group_v1' in native_features:
            result['rep_restart'] = 'native iteration boundary for eligible groups, inspect restart evidence for each stop'
        if 'step_data_moffs_v1' in native_features:
            result['instruction_data'] = 'qualified accumulator MOV includes the actual interpreter operand'
        if 'step_fetch_accumulator_v1' in native_features:
            result['layered_access'] = 'guarded interpreter fetch or paused substitution, inspect native_fetch per step'
        if deterministic and 'next_draw' in native_features:
            result['draw_stage'] = 'first paused CPU observation of a counted draw, renderer callback unobserved'
        if deterministic and 'next_retrace_v1' in native_features:
            result['retrace_stage'] = 'timed VGA latch with separate paused CPU capture, including repeated pictures'
            if 'frame_tap_v1' in native_features:
                result['frame_tap_stage'] = 'paired controller insertions, guest consumption requires separate observation'
        if deterministic and 'deterministic_fast_resume' in native_features:
            result['timing'] = 'deterministic guest boundaries, inspect acceleration for owner batching or fallback'
        return result
    if backend=='scummvm-kyra':
        return {'format':'fdisbull-debug-semantics-1','backend':backend,
                'native_hooks_available':False,
                'execution_breakpoint_stage':'before EMC2 opcode; script generation + decoded DATA word',
                'watchpoint_stage':'optional instrumented VM register/game flag accessors; direct writes unobserved',
                'trace_registers_stage':'EMC2 VM state, not original x86 CPU',
                'trace_completion':'bounded VM dispatch; nested callbacks need separate completion',
                'timing':'ScummVM virtual time only when advertised; original DOS equivalence unverified',
                'address_context':'loaded EMC2 DATA words and generation, not original DOS/file offsets',
                'guest_exit_reporting':'ScummVM engine lifecycle, not original DOS process exit'}
    if backend=='scummvm-gob':
        return {'format':'fdisbull-debug-semantics-1','backend':backend,
                'native_hooks_available':False,
                'execution_breakpoint_stage':'before encoded Gob function/draw/gob opcode; inspect family and script generation',
                'watchpoint_stage':'instrumented byte-range accessor; pointer and uninstrumented bulk paths remain outside coverage',
                'trace_registers_stage':'Gob script boundary; no original CPU registers',
                'trace_completion':'correlated starts and returns; an unfinished nested caller remains incomplete',
                'timing':'ScummVM virtual milliseconds; original DOS timing equivalence unverified',
                'address_context':'source-bound loaded TOT, generation and original byte offset',
                'guest_exit_reporting':'ScummVM engine lifecycle; original DOS process exit unavailable'}
    if backend=='scummvm-agi':
        return {'format':'fdisbull-debug-semantics-1','backend':backend,
                'native_hooks_available':False,
                'execution_breakpoint_stage':'before-AGI-opcode',
                'watchpoint_stage':'instrumented AGI accessor observed at next safe point; direct raw field accesses may be unobserved',
                'trace_registers_stage':'script boundary; inspect event',
                'trace_completion':'opcode starts and completed-opcode counts; completion of a nested caller remains unknown',
                'timing':'ScummVM virtual milliseconds; original DOS timing equivalence unverified',
                'address_context':'AGI resource identity, logic number and byte offset',
                'guest_exit_reporting':'ScummVM engine lifecycle; original DOS process exit unavailable'}
    dos=backend in ('dosbox','dosbox-qemu')
    pe=backend in ('wine-qemu','ida-wine-qemu')
    machine=backend in ('qemu-machine','qemu-dos')
    return {'format':'fdisbull-debug-semantics-1','backend':backend,
            **({'native_hooks_available':True} if dos else {}),
            'execution_breakpoint_stage':'before-instruction',
            'watchpoint_stage':'after-access; instruction completion unknown' if dos else 'before-access' if backend=='wine-qemu' else 'unsupported' if backend=='ida-wine-qemu' else 'unknown; inspect native reply',
            'trace_registers_stage':'before-instruction',
            'trace_completion':'fetch-observed; completion unknown' if dos else 'native step stops; instruction completion unknown' if machine else 'confirmed completed steps',
            'timing':'guest ticks supported' if dos else 'host bounded; stepping has no elapsed-time fidelity',
            'address_context':'explicit CPU address space; DOS paragraph projection requires observed real mode' if dos else 'selected process virtual address' if pe else 'selected vCPU; explicit address space',
            'guest_exit_reporting':('Requires lifecycle.dos_guest_exit; selected DOS PSP after process cleanup; '
                                    'distinct from debugger/session shutdown') if dos else 'inspect native exit evidence'}


def _dos_exit_code(result, info, field):
    """Expose the reported DOS return byte and retain the backend's field name."""
    code = info.get(field)
    if type(code) is int and 0 <= code <= 255:
        result.update(exit_code=code, exit_code_source=field)


def normalize_stop(backend,native,*,outcome,stopped_pc=None):
    if backend == 'rust-dos':
        return _rust_dos_stop(native, outcome, stopped_pc)
    dos=backend in ('dosbox','dosbox-qemu')
    access=native.get('data_access')
    watch=bool(access) or native.get('kind')=='watchpoint'
    trigger='watchpoint' if watch else outcome
    if dos and outcome=='hook' and not watch and native.get('kind')=='breakpoint':
        # The hook is the reason for returning control to the caller.
        # Its execution breakpoint still identifies the pending instruction.
        trigger='breakpoint'
    stage='stopped; stage unknown';completed=None;cause=None
    if dos and access:
        # The pending access is consumed at the next normal-core check. REP
        # can yield there with work remaining; an interrupt can also change PC.
        # Neither an access record nor a different PC certifies completion.
        stage='after-access';cause=access.get('instruction')
    elif backend=='wine-qemu' and watch and native.get('before_access'):
        stage='before-instruction';completed=False;cause=native.get('address')
    elif trigger=='breakpoint':
        stage='before-instruction';completed=False;cause=native.get('address')
    resume_pc = stopped_pc if dos and (access or outcome=='hook') else native.get('address')
    result = {'format':'fdisbull-debug-stop-1','trigger':trigger,'native_kind':native.get('kind'),
            'causing_instruction':cause,'resume_pc':resume_pc,
            'instruction_completed':completed,'registers_stage':stage,
            'context':'dos-cpu' if dos else 'process' if backend in ('wine-qemu','ida-wine-qemu') else 'machine'}
    if dos:
        result['cpu_mode']=native.get('cpu_mode')
    if dos and native.get('kind') in ('guest_exit','guest_tsr'):
        # DOS has restored the parent context. It is not a final instruction or
        # register snapshot of the terminated target, and TSR is not normal exit.
        result.update(context='dos-process',
                      registers_stage='after-process-cleanup; target registers unavailable',
                      causing_instruction=None,resume_pc=None,instruction_completed=None)
        if isinstance(native.get('guest_exit'),dict):
            result['guest_exit'] = dict(native['guest_exit'])
            _dos_exit_code(result, native['guest_exit'], 'requested_exit_code')
    return result


def after_dos_hooks(stop, pc):
    """Keep the original trigger and report where execution can resume after edits."""
    # An earlier hook can be followed by a child exit. Do not expose the
    # restored parent's registers as the terminated program's PC.
    if stop.get('context') == 'dos-process':
        pc = None
    return dict(stop, after_hooks_pc=pc, resume_pc=pc)


def _rust_dos_stop(native, outcome, pc):
    """Distinguish checked access, value sampling and a paused substitution."""
    access = native.get('data_access')
    changed = native.get('observation') == 'value_change' or native.get('kind') == 'watchpoint'
    trigger = 'watchpoint' if access or changed else outcome
    result = dict(format='fdisbull-debug-stop-1', trigger=trigger, context='dos-cpu',
                  native_kind=native.get('native_kind', native.get('kind')),
                  cpu_mode=native.get('cpu_mode'), causing_instruction=None, resume_pc=pc,
                  instruction_completed=None, registers_stage='stopped; stage unknown')
    if outcome in ('guest_exit', 'guest_tsr', 'program_exit'):
        result.update(context='dos-process', resume_pc=None,
                      registers_stage='after-process-cleanup; target registers unavailable')
        if isinstance(native.get('exit'), dict):
            result['program_exit' if outcome == 'program_exit' else 'guest_exit'] = dict(native['exit'])
            _dos_exit_code(result, native['exit'], 'code')
    elif access:
        substituted = access.get('native_fetch') is False
        result.update(causing_instruction=access.get('instruction'), native_fetch=access.get('native_fetch'),
                      hardware_bus_observed=False, evidence=access.get('evidence'),
                      registers_stage='after-paused-substitution' if substituted else 'after-access')
        if access.get('native_data_access'):
            result.update(native_data_op=access['native_data_op'], observation='interpreter_operand',
                          stop_unit=access.get('stop_unit', 'instruction'))
        if access.get('rep_restart'):
            restarted = access['rep_restart'].get('native_restart') is True
            result.update(native_restart=restarted, registers_stage=('after-native-REP-group' if restarted else
                                                                     'after-REP-group-and-paused-restart'))
    elif changed:
        # The watched value can change in the emulator's interrupt handlers.
        # The stopped PC does not tell us which instruction wrote the value.
        result.update(registers_stage='after-value-change', hardware_bus_observed=False)
    elif trigger == 'breakpoint':
        result.update(registers_stage='before-instruction', instruction_completed=False,
                      causing_instruction=pc)
    return result


def trace_decode_bits(event):
    """Decode a DOS fetch only from that record's observed CPU mode/width."""
    mode=event.get('cpu_mode')
    if mode=='real':return 16
    bits=event.get('code_bits')
    if mode in ('protected','v86') and type(bits) is int and bits in (16,32):return bits
    return None


def before_last_window(count, prefix_count, pending, *, source):
    """Summarize the counted window without treating a pause as a native fetch."""
    seen = pending is not None
    return dict(view="before-last", requested_count=count, observed_count=prefix_count + int(seen),
                complete=seen and prefix_count + 1 == count, prefix_count=prefix_count,
                pending_project_address=pending.get("project_address") if seen else None,
                pending_instruction_completed=False if seen else None,
                pending_source=source if seen else None)


def normalize_trace(backend,events,*,version,delta=0,budget_reached=False):
    dos=backend in ('dosbox','dosbox-qemu')
    machine=backend in ('qemu-machine','qemu-dos')
    for index,event in enumerate(events):
        context='flat' if backend in ('wine-qemu','ida-wine-qemu') else 'machine'
        address=event.get('address')
        if dos:
            context=None
            if event.get('cpu_mode')=='real' and isinstance(address,dict) and address.get('space')=='segmented':
                cs=int(address['segment'],16)-delta//16
                context=f'real:{cs:04x}' if 0<=cs<=0xffff else None
            else:
                # A protected selector, virtual-8086 context, or legacy record
                # without mode does not establish a DOS source paragraph.
                event['project_address']=None
                if 'project_segmented_address' in event:event['project_segmented_address']=None
        event['identity']={'source_version':version,'context':context,'runtime_address':address,
                           'project_address':event.get('project_address')}
        event['observation']={'registers_stage':'before-instruction',
                              # A QEMU T05 can follow exception dispatch or one
                              # REP iteration. It does not certify retirement.
                              'instruction_completed':False if dos and budget_reached and index==len(events)-1 else None if dos or machine else True,
                              'evidence':'pending fetch at trace budget' if dos and budget_reached and index==len(events)-1 else 'native fetch' if dos else 'native step stop; instruction completion unknown' if machine else 'confirmed native step'}
    return events
