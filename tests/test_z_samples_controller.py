"""The Z controller must never resume a preserved stop as part of a recipe."""
import pytest

from test_z_controller import SOURCE, make_controller


def item(verb, **params):
    return dict(verb=verb, params=params)


def test_list_only_offers_rust_samples_in_deterministic_sessions(tmp_path):
    owner, _, _, session = make_controller(tmp_path, SOURCE)
    with owner:
        def listing():
            return owner.handle(item('list'))['result']
        before = listing()
        assert 'linear_bytes' in before['builtin_parameters']['sample-contexts']['optional']
        session.backend_name = 'rust-dos'
        session.deterministic = False
        assert 'sample-contexts' in listing()['unavailable_builtins']
        denied = owner.handle(item('sample-contexts'))
        assert not denied['ok'] and '--deterministic' in denied['error']['message']
        session.deterministic = True
        after = listing()
        assert set(before['builtins']) - set(after['builtins']) == set(after['unavailable_builtins'])
        assert 'program_start' in after['builtins']['sample-contexts']
        params = after['builtin_parameters']['sample-contexts']
        assert params['optional'] == {'probes': 12, 'guest_ms': 1, 'timeout_ms': 5000, 'linear_bytes': 0}
        assert 'call' in after['unavailable_builtins']
        assert session.calls == []


@pytest.mark.parametrize('bad', [dict(probes=False), dict(timeout_ms=-1), dict(linear_bytes=65)])
def test_saved_options_are_checked_before_earlier_steps_and_never_rewritten(tmp_path, bad):
    owner, _, _, session = make_controller(tmp_path, SOURCE)
    with owner:
        step = item('sample-contexts', **bad)
        for name, last in [('old', step), ('outer', item('old'))]:
            saved = owner.handle(item('capture-action', name=name, steps=[item('step'), last]))
            assert saved['ok'], saved
        initial = owner.recipes_path.read_bytes()
        session.backend_name = 'rust-dos'
        session.deterministic = True
        listing = owner.handle(item('list'))['result']
        assert set(listing['unavailable_actions']) == {'old', 'outer'}
        assert not owner.handle(item('outer'))['ok']
        assert not owner.handle(item('capture-action', name='bad', execute=True,
                                     steps=[item('step'), step]))['ok']
        assert not owner.handle(step)['ok']
        assert 'count' not in owner.ctx.state and not session.calls
        assert owner.recipes_path.read_bytes() == initial


@pytest.mark.parametrize('via', ['direct', 'recipe', 'queue', 'wrapper'])
def test_interrupted_samples_keep_diagnostics_without_running_another_step(tmp_path, monkeypatch, via):
    from fdisbull import z_rust_samples
    owner, _, _, session = make_controller(tmp_path, SOURCE + '''
def wrapped(ctx):
    return ctx.sample_contexts(probes=3)
ACTIONS['wrapped'] = {'handler': wrapped}
''')
    session.backend_name = 'rust-dos'
    session.deterministic = True
    interrupted = dict(status='stopped', completed_probes=1, stop=dict(kind='breakpoint'))
    calls = []

    def sample(s, **params):
        assert s is session
        calls.append(params)
        return interrupted

    monkeypatch.setattr(z_rust_samples, 'sample_contexts', sample)
    request = item('sample-contexts', probes=3)
    with owner:
        if via == 'direct':
            answer = owner.handle(request)
            assert answer['ok'] and answer['result'] == interrupted
        else:
            step = item('wrapped') if via == 'wrapper' else request
            if via == 'queue':
                owner.ctx.work_queue('add', id='measure', operation=request)
                step = item('run-work', id='measure')
            assert owner.handle(item('capture-action', name='measure', steps=[step, item('step')]))['ok']
            answer = owner.handle(item('measure'))
            assert not answer['ok'] and answer['samples'] == interrupted
            assert answer['recipe_progress'][-1]['active_step'] == 0
            if via == 'queue':
                assert owner.ctx._work_queue().snapshot()['tasks']['measure']['status'] == 'failed'
        assert calls == [dict(probes=3)]
        assert 'count' not in owner.ctx.state and not session.calls
        assert owner.handle(item('list'))['ok']


def test_private_clock_requires_explicit_negotiation_and_no_probe_on_list(tmp_path):
    owner, _, _, session = make_controller(tmp_path, SOURCE)
    with owner:
        session.backend_name = 'rust-dos'
        session.deterministic = False
        session._native_feature = lambda key: key == 'ordinary_sample_v1'
        after = owner.handle(item('list'))['result']
        assert 'ordinary batch' in after['builtins']['sample-contexts']
        assert len(after['unavailable_builtins']) == 7 and 'call' in after['unavailable_builtins']
        session._native_feature = lambda key: 1
        assert 'sample-contexts' in owner.handle(item('list'))['result']['unavailable_builtins']
        assert session.calls == []


def test_disabling_the_private_timer_leaves_queued_work_unclaimed(tmp_path, monkeypatch):
    from fdisbull import z_rust_samples
    owner, _, _, session = make_controller(tmp_path, SOURCE)
    session.backend_name = 'rust-dos'
    session.deterministic = False
    session._native_feature = lambda name: name == 'ordinary_sample_v1'
    stopped = dict(status='stopped', stop=dict(kind='request'), completed_probes=1)
    observations = []

    def observe(d, **options):
        assert d is session
        observations.append(options)
        return stopped

    monkeypatch.setattr(z_rust_samples, 'sample_contexts', observe)
    with owner:
        op = item('sample-contexts', probes=2)
        owner.ctx.work_queue('add', id='inspect', operation=op)
        assert owner.handle(item('capture-action', name='stored', steps=[item('step'), op]))['ok']
        queue = owner.ctx._work_queue().snapshot()
        session._native_feature = lambda name: False
        assert not owner.handle(item('run-work', id='inspect'))['ok']
        assert owner.ctx._work_queue().snapshot() == queue
        assert not owner.handle(item('stored'))['ok']
        assert not session.calls and not observations and 'count' not in owner.ctx.state

        session._native_feature = lambda name: name == 'ordinary_sample_v1'
        answer = owner.handle(item('run-work', id='inspect'))
        assert not answer['ok'] and answer['samples'] == stopped
        assert owner.ctx._work_queue().snapshot()['tasks']['inspect']['status'] == 'failed'
        assert observations == [dict(probes=2)]


@pytest.mark.parametrize('value', [True, -1, 65])
def test_invalid_byte_count_leaves_a_queued_sample_pending(tmp_path, value):
    owner, _, _, session = make_controller(tmp_path, SOURCE)
    with owner:
        session.backend_name = 'rust-dos'
        session.deterministic = True
        owner.ctx.work_queue('add', id='inspect', operation=item('sample-contexts', linear_bytes=value))
        before = owner.ctx._work_queue().snapshot()
        reply = owner.handle(item('run-work', id='inspect'))
        assert not reply['ok'] and 'linear_bytes' in reply['error']['message']
        assert owner.ctx._work_queue().snapshot() == before and not session.calls
