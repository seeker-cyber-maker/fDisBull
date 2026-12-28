"""Behavior checks for a bounded debugger-operation feedback campaign."""
import json
import hashlib
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from windows_sequence_campaign import WIN16_CASES, fault_family, observe, retain_campaign, run_bounded, select_corpus
from test_win16_native import (_continue_to_slice, _idle_input, _named_step, _same_client, _verified_pause,
                               qualify_win16_snake)

FULL, ENTRY, BOOTSTRAP = WIN16_CASES


def _pause(sequence):
    return dict(outcome='timeout', session=dict(
        state='stopped', stop_reason=dict(kind='timeout', thread=17, address='0x1010'),
        pause_helper=dict(mechanism='observed-target32-ntdll-export', sequence=sequence,
                          thread=17, breakpoint='0x1010', verified_breakpoint=True, pending=False)))


def _queue(revision, delivered, clock, scheduled):
    return SimpleNamespace(keyboard_state=lambda: dict(
        pending=0, held=[], owned_leases=[], idle=True, revision=revision,
        delivered_to_OS=delivered, clock_ms=clock, scheduled_until_ms=scheduled))


def _keyboard_batch(scan):
    return dict(events=[dict(scan_code=scan, extended=False, down=down, delay_ms=delay)
                        for down, delay in ((True, 0), (False, 40))], duration_ms=80)


def test_win16_compares_physical_and_named_key_requests_without_an_extra_call():
    from test_win16_native import _key_requests

    seen = []
    receipt = {}
    ticks = iter([10, 17, 20, 34, 50, 99])

    def call(method, params, **options):
        seen.append((method, options))
        if method == 'keyboard':
            before = receipt['last_input_observation']
            return dict(queued=2, pending=2, revision=before['revision'] + 1,
                        scheduled_until_ms=before['clock_ms'] + 80)
        return dict(stop_reason=dict(kind='exception' if method == 'slice' else 'timeout', detail='private'))

    session = SimpleNamespace(call=call)
    with _key_requests(session, receipt, clock=lambda: next(ticks)):
        for index, (scan, command) in enumerate(((49, 'run'), (19, 'run'), (49, 'slice'))):
            receipt['last_input_observation'] = dict(revision=4 + 3 * index, clock_ms=1000 * index)
            session.call('keyboard', _keyboard_batch(scan))
            state = session.call(command, {'timeout_ms': 999}, timeout_ms=30000)
    assert state['stop_reason']['kind'] == 'exception' and session.call is call
    assert [method for method, options in seen] == ['keyboard', 'run', 'keyboard', 'run', 'keyboard', 'slice']
    assert all(options == {'timeout_ms': 30000} for _, options in seen[1::2])
    rows = receipt['key_requests']
    assert [row['ack_to_request_ns'] for row in rows] == [7, 14, 49]
    assert [row['revision'] for row in rows] == [5, 8, 11]
    assert rows[0]['events'] == rows[2]['events'] == _keyboard_batch(49)['events']
    assert rows[2]['first_request'] == 'slice' and rows[2]['outcome'] == 'exception'
    assert 'private' not in json.dumps(rows)


def test_win16_request_timing_wraps_the_real_keyboard_and_slice_adapter():
    from fdisbull.windows_ui import WindowsUIMixin
    from test_win16_native import _key_requests

    messages = []

    class Adapter(WindowsUIMixin):
        run_id = 'window'
        metadata = {}

        def _event(self, kind, payload):
            pass

        def call(self, method, params=None, **options):
            messages.append((method, params))
            if method == 'keyboard':
                return dict(queued=2, pending=2, revision=5, scheduled_until_ms=580)
            return dict(stop_reason=dict(kind='exception'))

    session = Adapter()
    receipt = dict(last_input_observation=dict(revision=4, clock_ms=500))
    with _key_requests(session, receipt):
        result = session.keyboard_press('n', hold_ms=40, gap_ms=40)
        assert result['dispatch_outcome'] == 'queued' and not result['application_consumption_verified']
        assert session.scene_advance(slice_ms=1000, timeout_ms=30000)['outcome'] == 'exception'
    assert messages == [('keyboard', _keyboard_batch(49)), ('slice', dict(timeout_ms=1000))]
    row, = receipt['key_requests']
    assert row['outcome'] == 'exception' and row['ack_to_request_ns'] >= 0


@pytest.mark.parametrize('wrong', ['key', 'delay', 'revision', 'schedule', 'pending', 'uncertain'])
def test_win16_request_mismatch_stops_before_continuation(wrong):
    from test_win16_native import _key_requests

    seen = []
    receipt = dict(last_input_observation=dict(revision=4, clock_ms=100))
    params = _keyboard_batch(19 if wrong == 'key' else 49)
    if wrong == 'delay':
        params['events'][1]['delay_ms'] = 0

    def call(method, params):
        seen.append(method)
        if wrong == 'uncertain':
            raise TimeoutError('unknown input')
        return dict(queued=2, pending=1 if wrong == 'pending' else 2,
                    revision=6 if wrong == 'revision' else 5,
                    scheduled_until_ms=181 if wrong == 'schedule' else 180)

    session = SimpleNamespace(call=call)
    with pytest.raises(TimeoutError if wrong == 'uncertain' else RuntimeError):
        with _key_requests(session, receipt):
            session.call('keyboard', params)
            session.call('run', {'timeout_ms': 100})
    assert session.call is call
    assert seen == ([] if wrong in ('key', 'delay') else ['keyboard'])


@pytest.mark.parametrize('case', ['matched', 'missing_edge', 'reused_pause', 'exception'])
def test_named_step_separates_delivery_from_paint_and_first_stop(case):
    before = _idle_input(_queue(10, 7, 100, 100))
    queued = dict(kind='keyboard', queued=2, pending=2, revision=11, dispatch_outcome='queued')
    session = _queue(13, 8 if case == 'missing_edge' else 9, 200, 180)
    calls, receipt = [], {}
    stop = RuntimeError('original guest exception')

    def advance(**kwargs):
        calls.append(kwargs)
        if case == 'exception':
            return dict(outcome='exception', scene_elapsed_ms=0.25)
        result = _pause(5 if case == 'reused_pause' else 6)
        result.update(outcome='slice', scene_elapsed_ms=1001.25)
        result['session']['stop_reason']['kind'] = 'slice'
        return result

    def act(name, *, slice_ms):
        result = session.scene_advance(slice_ms=slice_ms, timeout_ms=29000)
        if result['outcome'] == 'exception':
            raise stop
        return dict(complete=True, status='matched', input=queued)

    session.scene_advance = advance
    session.scene = lambda scene: SimpleNamespace(act=act)
    if case == 'matched':
        assert _named_step(session, 'scene', 5, before, receipt)['complete']
        assert receipt['named_step']['delivered_after'] == 9
        assert receipt['named_step']['slices'][0]['verified_pause'] == 6
    else:
        with pytest.raises(RuntimeError) as failure:
            _named_step(session, 'scene', 5, before, receipt)
        if case == 'exception':
            assert failure.value is stop and 'last_input_observation' not in receipt
            assert receipt['named_step']['slices'][0]['outcome'] == 'exception'
        elif case == 'missing_edge':
            assert receipt['last_input_observation']['delivered_to_OS'] == 8
        else:
            assert 'matching native pause' in str(failure.value)
    assert session.scene_advance is advance
    assert calls == [dict(slice_ms=1000, timeout_ms=29000)]


def test_win16_gui_focus_and_key_use_separate_completed_pauses():
    first = _verified_pause(_pause(5), None)
    baseline = _idle_input(_queue(0, 0, 100, 0))
    click = dict(kind='click', queued=3, pending=3, revision=1, dispatch_outcome='queued')
    focused = _idle_input(_queue(4, 3, 1600, 140), baseline, click)
    second = _verified_pause(_pause(6), first)
    settled = _idle_input(_queue(4, 3, 3100, 140), focused)
    third = _verified_pause(_pause(7), second)
    key = dict(kind='keyboard', queued=2, pending=2, revision=5, dispatch_outcome='queued')
    observed = _idle_input(_queue(7, 5, 4600, 3180), settled, key)
    assert third == 7 and observed['delivered_to_OS'] == 5
    assert focused['revision'] == settled['revision'] == 4


@pytest.mark.parametrize('change', [
    dict(pending=True), dict(verified_breakpoint=False), dict(sequence=5), dict(sequence=7),
    dict(thread=19), dict(breakpoint='0x1011'), dict(mechanism='unverified'),
])
def test_win16_gui_refuses_incomplete_or_displaced_pause(change):
    result = _pause(6)
    result['session']['pause_helper'].update(change)
    with pytest.raises(RuntimeError, match='matching native pause'):
        _verified_pause(result, 5)


def test_win16_gui_host_timeout_cannot_reuse_a_pause():
    result = _pause(6)
    result['session']['stop_reason'].update(native_kind='timeout', native_budget_pause=False)
    with pytest.raises(RuntimeError, match='matching native pause'):
        _verified_pause(result, 5)


@pytest.mark.parametrize('kind,count', [('click', 3), ('keyboard', 2)])
@pytest.mark.parametrize('change', [
    dict(held=[{}]), dict(owned_leases=[{}]), dict(idle=False), dict(pending=1),
    dict(delivered_to_OS=1), dict(delivered_to_OS=4), dict(revision=1), dict(clock_ms=101),
])
def test_win16_gui_requires_complete_delivery_before_next_input(kind, count, change):
    before = _idle_input(_queue(0, 0, 100, 0))
    queued = dict(kind=kind, queued=count, pending=count, revision=1, dispatch_outcome='queued')
    state = _queue(count + 1, count, 1600, 180).keyboard_state()
    state.update(change)
    receipt = {}
    with pytest.raises(RuntimeError, match='Win16 input'):
        _idle_input(SimpleNamespace(keyboard_state=lambda: state), before, queued, receipt=receipt)
    observed = receipt['last_input_observation']
    assert observed['pending'] == state['pending'] and observed['revision'] == state['revision']
    assert not {'held', 'owned_leases'} & observed.keys()


def test_win16_gui_requires_an_input_free_interval_on_the_same_client():
    focused = _idle_input(_queue(4, 3, 1600, 140))
    for changed in (_queue(4, 3, 1600, 140), _queue(4, 4, 3100, 140), _queue(5, 3, 3100, 240)):
        with pytest.raises(RuntimeError, match='Win16 input'):
            _idle_input(changed, focused)
    frame = dict(window='window', mode_id=1, width=320, height=240)
    with pytest.raises(RuntimeError, match='client changed'):
        _same_client(frame, dict(frame, window='other'))


def test_win16_gui_unexpected_event_stops_before_a_second_interval(tmp_path):
    calls = []
    def run(**options):
        calls.append(options)
        return dict(outcome='exception', session=dict(stop_reason=dict(first_chance=1)))
    with pytest.raises(RuntimeError, match='Unexpected Win16 exception'):
        _continue_to_slice(SimpleNamespace(run=run), lambda *a, **k: None, tmp_path, {}, startup=False)
    assert calls == [dict(timeout_ms=1500)]


def fault(*,pc='ne:2:0xa56d',raw='0xa4a97d',access='0x0',target='0xffffffffffffffff'):
    return {'stop': {'project_address':pc,'raw_address':raw},
            'registers': {'cs':'0x2f7','ss':'0x2ff'},
            'stack_descriptor': {'type':19,'default_big':False},
            'native_contexts': {'pending_event': {'exception': {
                'code':0xC0000005,'parameter_count':2,'parameters':[access,target]}}}}


def receipt(case,stages,*,status='failed'):
    return {'source_sha256':'a'*64,'status':status,'debug_probes':case.debug_probes,
            'trace_farcall':case.trace_farcall,'gpr_probe':case.gpr_probe,
            'gpr_probe_kind':'paired-integer-edit-restore' if case.gpr_probe else None,
            'adapter_sha256':'b'*64,'runtime_inputs':{'initramfs':{'sha256':'c'*64}},
            'checks':[{'stage':stage} for stage in stages],
            'first_unknown_av':{'file':'first-unknown-av.json'} if status=='failed' else None,
            'owned_process_reaped':True}


def passed_stages(case):
    stages=['actual-original-ne-entry',
            'actual-ne-checked-register-edit-restored-before-continuation']
    if case.trace_farcall:
        stages.append('actual-ne-memory-execution-breakpoint-step-trace')
    elif case.debug_probes:
        stages.append('controlled-entry-jmp-step-and-breakpoint-without-far-call-trace')
    stages.extend(('physical-ne-key-produced-observed-body-pixel',
                   'actual-ne-ordinary-r-reset',
                   'actual-ne-named-scene-replayed-physical-transition',
                   'actual-ne-dot-mode-retained-frame-http-no-host-input'))
    return stages


def test_fault_family_uses_access_kind_and_source_location_instead_of_code_and_pc_only():
    a=fault();b=fault(raw='0xb4a97d');c=fault(access='0x8',target='0x0');d=fault(pc=None,raw='0x0')
    assert fault_family(a)==fault_family(b)  # relocation does not split one source failure
    assert fault_family(a)!=fault_family(c)  # read vs execute AV is material
    assert fault_family(a)!=fault_family(d)  # source location vs unmapped null PC


def test_shortest_declared_failure_case_keeps_completed_prefix_and_new_stage_feedback():
    full=observe(FULL,receipt(FULL,['actual-original-ne-entry','step','fault']),fault())
    minimal=observe(BOOTSTRAP,receipt(BOOTSTRAP,['actual-original-ne-entry','fault']),fault(raw='0xb4a97d'))
    different=observe(BOOTSTRAP,receipt(BOOTSTRAP,['entry','fault']),fault(access='0x8',target='0x0'))
    result=select_corpus([full,minimal,different])
    assert [row['case'] for row in result['novel_cases']]==['full-debugger','bootstrap-only','bootstrap-only']
    assert len(result['shortest_declared_failure_cases'])==2
    selected=result['shortest_declared_failure_cases'][0]
    assert selected['case']=='bootstrap-only'
    assert selected['declared_operations']==list(BOOTSTRAP.operations)
    assert selected['completed_operations']==['bootstrap']
    assert len(selected['completed_operations'])<len(selected['declared_operations'])
    assert result['shortest_declared_failure_cases'][1]['fault_family']!=selected['fault_family']


def test_candidate_identity_scopes_stage_and_fault_novelty():
    case=BOOTSTRAP
    initial=receipt(case,['actual-original-ne-entry','fault'])
    changed=receipt(case,['actual-original-ne-entry','fault'])
    changed['adapter_sha256']='d'*64
    observations=[observe(case,initial,fault()),observe(case,changed,fault())]
    result=select_corpus(observations)
    assert [row['new_fault_family'] for row in result['novel_cases']]==[True,True]
    assert all(row['new_stage_edges']==3 for row in result['novel_cases'])
    assert len(result['shortest_declared_failure_cases'])==2
    assert {row['adapter_sha256'] for row in result['shortest_declared_failure_cases']}=={'b'*64,'d'*64}


def test_invalid_or_unidentified_native_receipt_never_becomes_feedback():
    case=BOOTSTRAP
    with pytest.raises(ValueError,match='identified'):
        observe(case,{'status':'failed','checks':[]},fault())
    invalid=receipt(case,['entry']);invalid['source_sha256']='unknown'
    with pytest.raises(ValueError,match='source, runtime and adapter identities'):
        observe(case,invalid,fault())
    wrong=receipt(case,['entry']);wrong['debug_probes']=True
    with pytest.raises(ValueError,match='flags differ'):
        observe(case,wrong,fault())
    with pytest.raises(ValueError,match='authoritative'):
        observe(case,receipt(case,['entry']),None)


def test_completed_operation_feedback_tracks_observed_stages_only():
    case=BOOTSTRAP
    stages=['actual-original-ne-entry','actual-ne-checked-register-edit-restored-before-continuation',
            'physical-ne-key-produced-observed-body-pixel']
    result=observe(case,receipt(case,stages,status='passed'))
    assert result['completed_operations']==['bootstrap','register-edit-restore','physical-n']
    assert result['operations']==list(case.operations)
    assert len(result['completed_operations'])<len(result['operations'])


def test_campaign_summary_uses_fresh_private_file_and_does_not_embed_fault_dump(tmp_path):
    case=BOOTSTRAP;observation=observe(case,receipt(case,['entry','fault']),fault())
    path=tmp_path/'campaign.json'
    identity=retain_campaign(path,[observation])
    text=path.read_text();result=json.loads(text)
    assert identity['cases']==1 and identity['fault_families']==1
    assert result['shortest_declared_failure_cases'][0]['case']==case.name
    assert result['shortest_declared_failure_cases'][0]['completed_operations']==[]
    assert 'native_contexts' not in text and 'stack_descriptor' not in text
    with pytest.raises(ValueError,match='fresh file'):
        retain_campaign(path,[observation])


def test_bounded_runner_never_replays_or_continues_after_uncertain_guest_cleanup():
    called=[]
    def fresh(case):
        called.append(case.name)
        result=receipt(case,['entry','fault'])
        if len(called)==2:result['owned_process_reaped']=False
        return result,fault()
    observations,feedback=run_bounded(WIN16_CASES,fresh,max_cases=3)
    assert called==['full-debugger','entry-step']
    assert len(observations)==2 and observations[-1]['original_reaped'] is False
    assert feedback['schema']=='fdisbull-windows-sequence-campaign-2'
    with pytest.raises(ValueError,match='one to three'):
        run_bounded(WIN16_CASES,fresh,max_cases=4)


def test_adaptive_campaign_starts_with_full_route_and_stops_after_its_pass():
    assert [case.name for case in WIN16_CASES]==['full-debugger','entry-step','bootstrap-only']
    called=[]
    def fresh(case):
        called.append(case.name)
        return receipt(case,passed_stages(case),status='passed'),None
    observations,feedback=run_bounded(WIN16_CASES,fresh,max_cases=3)
    assert called==['full-debugger']
    assert len(observations)==1 and observations[0]['status']=='passed'
    assert feedback['shortest_declared_failure_cases']==[]


def test_adaptive_campaign_refuses_a_partial_first_case_pass():
    called=[]
    def fresh(case):
        called.append(case.name)
        return receipt(case,['actual-original-ne-entry'],status='passed'),None
    with pytest.raises(ValueError,match='Passed case lacks observed operation milestones'):
        run_bounded(WIN16_CASES,fresh,max_cases=3)
    assert called==['full-debugger']


def test_adaptive_campaign_isolates_terminal_full_failure_with_two_fresh_cases():
    called=[]
    def fresh(case):
        called.append(case.name)
        if case is FULL:
            return receipt(case,['actual-original-ne-entry']),fault()
        return receipt(case,passed_stages(case),status='passed'),None
    observations,feedback=run_bounded(WIN16_CASES,fresh,max_cases=3)
    assert called==['full-debugger','entry-step','bootstrap-only']
    assert [item['status'] for item in observations]==['failed','passed','passed']
    assert [item['case'] for item in feedback['shortest_declared_failure_cases']]==['full-debugger']


def test_adaptive_campaign_refuses_a_partial_narrow_case_pass():
    called=[]
    def fresh(case):
        called.append(case.name)
        if case is FULL:
            return receipt(case,['actual-original-ne-entry']),fault()
        return receipt(case,['actual-original-ne-entry'],status='passed'),None
    with pytest.raises(ValueError,match='Passed case lacks observed operation milestones'):
        run_bounded(WIN16_CASES,fresh,max_cases=3)
    assert called==['full-debugger','entry-step']


def test_real_win16_bounded_operation_campaign():
    """Opt-in fresh native cases through the ordinary NE GUI qualification."""
    names=('FDISBULL_NE_QEMU','FDISBULL_NE_KERNEL','FDISBULL_NE_INITRAMFS',
           'FDISBULL_NE_SNAKE_EXE','FDISBULL_NE_SNAKE_INITIAL','FDISBULL_NE_CAMPAIGN_OUTPUT')
    missing=[name for name in names if not os.environ.get(name)]
    if missing:
        if os.environ.get('FDISBULL_REQUIRE_NE_CAMPAIGN')=='1':
            pytest.fail('Missing real Win16 operation campaign inputs: '+', '.join(missing))
        pytest.skip('Requires explicit native inputs and an external campaign output directory')
    output=Path(os.environ['FDISBULL_NE_CAMPAIGN_OUTPUT']).resolve(strict=True)
    if not output.is_dir() or any(output.iterdir()):
        raise ValueError('Native campaign requires a fresh empty external output directory')
    count=int(os.environ.get('FDISBULL_NE_CAMPAIGN_CASES','3'))
    def fresh(case):
        case_output=output/case.name
        try:
            receipt=qualify_win16_snake(case_output,qemu=os.environ['FDISBULL_NE_QEMU'],
                kernel=os.environ['FDISBULL_NE_KERNEL'],runtime=os.environ['FDISBULL_NE_INITRAMFS'],
                fixture=os.environ['FDISBULL_NE_SNAKE_EXE'],initial=os.environ['FDISBULL_NE_SNAKE_INITIAL'],
                debug_probes=case.debug_probes,trace_farcall=case.trace_farcall,gpr_probe=case.gpr_probe)
        except Exception:
            path=case_output/'qualification.json'
            if not path.is_file():raise
            receipt=json.loads(path.read_text())
        ref=receipt.get('first_unknown_av')
        fault=None
        if ref:
            path=case_output/ref['file']
            data=path.read_bytes()
            if hashlib.sha256(data).hexdigest()!=ref['sha256']:
                raise ValueError('Native first-fault receipt changed during campaign')
            fault=json.loads(data)
        return receipt,fault
    observations,feedback=run_bounded(WIN16_CASES,fresh,max_cases=count)
    retained=retain_campaign(output/'summary.json',observations)
    assert retained['cases']==len(observations)
    assert feedback['schema']=='fdisbull-windows-sequence-campaign-2'
    assert all(item['original_reaped'] for item in observations),'Campaign stopped after uncertain guest cleanup'


def test_stopped_win16_scene_retains_exception_without_private_observation_fields():
    from fdisbull.scenes import SceneError
    from test_win16_native import _record_scene_failure
    reason = dict(kind='exception', exception_code=0xc0000005, first_chance=1, address='private')
    result = dict(status='stopped', complete=False, observation='inner', polls=[dict(frame='private')],
                  host_active_elapsed_ms=27.700208, stop=dict(outcome='exception', run='private',
                  session=dict(stop_reason=reason)))
    inner = SceneError(result)
    outer = SceneError(dict(result, observation='outer', outcome_observation='inner',
                            input=dict(queued=2, dispatch_outcome='queued', input_id='private')))
    outer.__cause__ = inner
    receipt = dict(status='failed', owned_process_reaped=True)
    _record_scene_failure(receipt, outer)
    assert receipt == dict(status='failed', owned_process_reaped=True,
        scene_failure=dict(status='stopped', complete=False, outcome='exception', kind='exception',
                           exception_code=0xc0000005, first_chance=True, queued_edges=2,
                           poll_count=1, host_active_elapsed_ms=27.7))
    assert outer.__cause__ is inner and inner.result is result
    assert outer.result['input']['queued'] == 2 and outer.result['observation'] == 'outer'


@pytest.mark.parametrize('invalid', [True, -1, 2**32, 'unknown', float('nan')])
def test_win16_unknown_failure_fields_cannot_turn_into_a_public_claim(invalid):
    from fdisbull.scenes import SceneError
    from test_win16_native import _record_scene_failure
    reason = dict(kind='exception', exception_code=invalid, first_chance='yes')
    result = dict(status='stopped', complete=False, input={'queued': invalid, 'dispatch_outcome': 'queued'},
                  host_active_elapsed_ms=invalid, polls='unknown',
                  stop=dict(outcome='exception', session=dict(stop_reason=reason)))
    receipt = {}
    _record_scene_failure(receipt, SceneError(result))
    assert receipt['scene_failure'] == dict(status='stopped', complete=False, outcome='exception', kind='exception')
    for error in (ValueError(), SceneError(dict(result, status='timeout')),
                  SceneError(dict(result, stop={})), SceneError(dict(result, complete=True))):
        other = {}
        _record_scene_failure(other, error)
        assert not other


@pytest.mark.parametrize(('poll_fails', 'mark_fails'), [(True, False), (False, True), (True, True)])
def test_win16_reporting_errors_keep_the_original_stop(tmp_path, monkeypatch, poll_fails, mark_fails):
    from contextlib import nullcontext
    import test_win16_native as native
    from fdisbull.scenes import SceneError

    failure = SceneError(dict(status='stopped', complete=False, stop=dict(outcome='exception',
                              session=dict(stop_reason=dict(kind='exception', first_chance=True)))))
    events = []

    def poll():
        events.append('poll')
        if poll_fails:
            raise OSError('private cleanup detail')
        return 0

    def fail_on_entry():
        events.append('entry')
        raise failure

    session = SimpleNamespace(
        metadata=dict(win16_cpus=1, runtime_inputs={}, guest_runtime={}), registers=fail_on_entry,
        rpc=SimpleNamespace(command=['guest', '-smp', '1'], process=SimpleNamespace(poll=poll)))
    project = SimpleNamespace(analyze=lambda **kw: None, meta=dict(entry=1),
                              debugger=lambda *a, **kw: nullcontext(session))
    monkeypatch.setattr(native, 'Project', SimpleNamespace(create=lambda *a, **kw: nullcontext(project)))
    image = tmp_path / 'test-ne'
    initial = tmp_path / 'test-initial'
    image.write_bytes(b'host test program')
    initial.write_bytes(b'host test state')
    monkeypatch.setattr(native, 'SNAKE_EXE_SHA256', hashlib.sha256(image.read_bytes()).hexdigest())
    monkeypatch.setattr(native, 'SNAKE_INITIAL_SHA256', hashlib.sha256(initial.read_bytes()).hexdigest())
    write = Path.write_text
    captured = {}

    def output(path, text, *args, **kwargs):
        if path.name == 'qualification.json':
            captured.update(json.loads(text))
            if captured.get('status') == 'failed':
                events.append('mark')
                if mark_fails:
                    raise PermissionError('private report detail')
        return write(path, text, *args, **kwargs)

    monkeypatch.setattr(Path, 'write_text', output)
    with pytest.raises(SceneError) as retained:
        native.qualify_win16_snake(tmp_path / 'report', qemu='unused', kernel='unused',
                                   runtime='unused', fixture=image, initial=initial)
    assert retained.value is failure and events == ['entry', 'poll', 'mark']
    assert captured['status'] == 'failed' and captured['scene_failure']['kind'] == 'exception'
    assert captured['owned_process_reaped'] is (None if poll_fails else True)
    notes = getattr(failure, '__notes__', [])
    if poll_fails:
        assert captured['reporting_errors'] == {'poll': 'OSError'}
        assert 'Win16 failure poll raised OSError' in notes
    if mark_fails:
        assert 'Win16 failure mark raised PermissionError' in notes
    assert all('private' not in note for note in notes)
