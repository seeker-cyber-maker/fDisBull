"""One sequential Player channel over an original QEMU DOS process.

The host owns the session, its fair-play latch and its private launch recipe.
No request supplies a guest address, script, executable or input sequence.
"""
from contextlib import contextmanager
from copy import deepcopy
import uuid

from . import player_checkpoints as slots
from .progressive_scenes import RUNTIME_WORKFLOW, _digest, resource_inventory
from .qemu_clock import clock_timer_stop_is_ordinary
from .qemu_dos_checkpoint import _compatibility, checkpoint_format
from .qemu_runtime_memory import validate_binding
from .text_projection import RUNTIME_PROJECTION


FORMAT = 'fdisbull-qemu-player-checkpoint-1'
# ':' cannot appear in the public slot grammar. A game can keep independent
# native and DOSBox-X saves under the same public name.
SLOT_PREFIX = 'qemu-dos:'


def validate_config(config):
    options = config['qemu_dos']
    required = {'dos_boot_image', 'dos_mcopy', 'qemu_firmware', 'qemu_checkpoint_tool'}
    optional = {'dos_startup_batch', 'qemu_disk_read_profile', 'dos_file_mode', 'qemu_retrace'}
    if (not isinstance(options, dict)
            or not required <= set(options) <= required | optional
            or ('qemu_retrace' in options and options['qemu_retrace'] != 'precise')
            or any(not isinstance(v, str) or not v.strip() for v in options.values())
            or ('dos_file_mode' in options and options['dos_file_mode'] != 'checkpointed')
            or ('qemu_disk_read_profile' in options and options['qemu_disk_read_profile'] != 'sync-pio')):
        raise ValueError('Invalid native QEMU DOS text host launch options')
    if 'state' in config or 'checkpoint_prepare_guest_ms' in config:
        raise ValueError('QEMU Player restores its own stopped checkpoint without extra guest time')
    if config.get('fair_play', True) is not True or config.get('spatial_mode', 'physical') != 'physical':
        raise ValueError('The QEMU text host requires physical fair play')
    if 'qemu_retrace' in options:
        if config.get('bindings') or not config.get('prepare_guest_ms'):
            raise ValueError('The frame Player needs initial guest time and no keyboard bindings')
        return
    if not config.get('bindings'):
        raise ValueError('The QEMU text host needs original module bindings')
    names = set()
    fields = {'name', 'space', 'source_offset', 'length', 'expected_hex', 'provenance'}
    for spec in config['bindings']:
        if (not isinstance(spec, dict) or not fields <= set(spec) <= fields | {'mask_hex'}
                or spec['space'] != 'physical'):
            raise ValueError('Use a physical original module offset for each QEMU Player binding')
        validate_binding(spec['name'], spec['source_offset'], length=spec['length'], space=spec['space'],
                         expected_hex=spec['expected_hex'], mask_hex=spec.get('mask_hex'),
                         provenance=spec['provenance'])
        if spec['name'] in names:
            raise ValueError('Duplicate QEMU Player binding')
        names.add(spec['name'])


def _reference_identity(artifact, row, metadata):
    return dict(artifact=artifact, sha256=row['sha256'], pixel_sha256=metadata['pixel_sha256'])


def _manifest(project, version, revision, root, *, frame=False):
    info = project.debug_text_projection_info(revision, version=version)
    definition = info['definition']
    projection_format = 'fdisbull-text-projection-1' if frame else RUNTIME_PROJECTION
    workflow_format = 'fdisbull-progressive-workflow-1' if frame else RUNTIME_WORKFLOW
    if info['id'] != revision or definition['format'] != projection_format:
        kind = 'frame' if frame else 'runtime'
        raise ValueError(f'The QEMU text host requires a pinned {kind} projection revision')
    workflow = project.debug_workflow_info(definition['workflow_revision'], version=version)
    doc = workflow['definition']
    if (workflow['id'] != definition['workflow_revision'] or doc['format'] != workflow_format
            or any(action['kind'] != 'scene' for action in doc['actions'])):
        raise ValueError('The QEMU text host requires a pinned physical scene workflow')
    inventory = doc['inventory']
    current = resource_inventory(root, engine=inventory['engine'], profile=inventory['profile'],
                                 adapter=inventory['adapter'])
    if current != inventory:
        raise ValueError('QEMU Player resources changed')
    manifest = dict(projection=revision, projection_sha256=info['sha256'], workflow=workflow['id'],
                    workflow_sha256=workflow['sha256'])
    if frame:
        actions = doc['actions']
        revisions = {action['scene_revision'] for action in actions}
        if len(revisions) != 1 or any(ctx['scene_revision'] not in revisions for ctx in definition['contexts']):
            raise ValueError('The frame Player requires one pinned scene')
        revision, = revisions
        scene = project.debug_scene_info(revision, version=version)
        spec = scene['definition']
        clicks = {obj['id'] for obj in spec['objects'] if obj['action']['kind'] == 'click'}
        if (scene['id'] != revision or spec['format'] != 'fdisbull-scene-1'
                or (spec['width'], spec['height']) != (320, 200)
                or any(action['object_id'] not in clicks for action in actions)):
            raise ValueError('The frame Player requires 320 by 200 scene clicks')
        artifact = spec['reference']
        row, metadata = project._scene_snapshot(artifact, version)
        manifest.update(input_profile='scene-1-positioned-click', scenes={revision: scene['sha256']},
                        reference=_reference_identity(artifact, row, metadata))
    return manifest


def _bind(session, recipes):
    """Resolve the original module again for every new owner, then witness RAM."""
    process = session.dos_process_info()
    mapping = process['source_mapping']
    if (process.get('state') != 'active' or mapping.get('live') is not True
            or mapping.get('source_sha256') != session.project.meta['source_sha256']):
        raise ValueError('QEMU Player requires the verified live original module')
    resolved = []
    for spec in recipes:
        recipe = deepcopy(spec)
        offset = recipe.pop('source_offset')
        address = mapping['runtime_base'] + offset
        if (offset + recipe['length'] > mapping['module_size']
                or not any(r['runtime_address'] <= address and
                           address + recipe['length'] <= r['runtime_address'] + r['length']
                           for r in mapping['live_ranges'])):
            raise ValueError('Player binding leaves the live original module')
        resolved.append(dict(recipe, address=address))
    return {r['name']: session.bind_runtime_memory(**r)['id'] for r in resolved}


def _prepare(session, requested, timeout):
    if not requested:
        return None
    delta = requested * 1_000_000
    run = session.clock_advance(delta, timeout_ms=min(timeout, 30000))
    if not clock_timer_stop_is_ordinary(run):
        raise ValueError('QEMU Player preparation was interrupted')
    budget = run['clock_budget']
    elapsed = budget.get('elapsed_ns')
    if (budget.get('requested_delta_ns') != delta or type(elapsed) is not int or elapsed < delta
            or session.clock_observe()['virtual_ns'] != budget.get('stopped_ns')):
        raise ValueError('QEMU Player preparation clock mismatch')
    return dict(requested_guest_ms=requested, guest_elapsed_ms=elapsed // 1_000_000,
                guest_elapsed_ns=elapsed, outcome='guest_time')


def _start_frame(session, prepared, timeout):
    """At fresh launch only, wait for one complete source raster in the selected mode."""
    bound = min(timeout, 30000)
    start = session.video_frame_start(timeout_ms=bound)
    result = session.video_frame_advance(timeout_ms=bound)
    if (result['advance_completed'] is not True or result['completed_source_raster'] is not True
            or result['stream'] != start['stream']):
        raise ValueError('QEMU Player initial frame was interrupted')
    elapsed = result['clocks']['after']['virtual_ns'] - start['observed_ns']
    if elapsed <= 0 or result['clocks']['before']['virtual_ns'] != start['observed_ns']:
        raise ValueError('QEMU Player initial frame clock mismatch')
    total = prepared['guest_elapsed_ns'] + elapsed
    return dict(prepared, frame_elapsed_ns=elapsed, guest_elapsed_ns=total, guest_elapsed_ms=total // 1_000_000)


def _bind_frame(session, manifest, timeout, *, restored=None):
    """Give this owner a new reference only after an exact raster match."""
    from hashlib import sha256
    from io import BytesIO
    from PIL import Image
    from .qemu_frame_contract import FRAME_SOURCE
    from .qemu_scenes import _identity

    owner, identity = session.vm, _identity(session)
    [(scene, digest)] = manifest['scenes'].items()
    version = session.version['id']
    info = session.project.debug_scene_info(scene, version=version)
    doc = info['definition']
    row, original = session.project._scene_snapshot(doc['reference'], version)
    if (info['id'] != scene or info['sha256'] != digest or original.get('source') != FRAME_SOURCE
            or _reference_identity(doc['reference'], row, original) != manifest['reference']
            or original.get('mode_id') != doc['mode_id'] or original.get('run') != row['run']
            or original.get('completed_source_raster') is not True):
        raise ValueError('QEMU Player needs an authored native scene reference')
    with Image.open(BytesIO(row['data'])) as image:
        if image.size != (320, 200) or image.mode != 'RGB':
            raise ValueError('QEMU Player needs a native mode 13h reference')
        expected = sha256(image.tobytes()).hexdigest()
    if expected != original['pixel_sha256']:
        raise ValueError('QEMU Player reference pixels changed')
    if restored is not None:
        # The guest can have changed the scene after the initial match.
        # A restored slot must reproduce its own saved frame and mouse.
        if _frame_witness(session, timeout) != restored:
            raise ValueError('Restored QEMU Player frame or driver changed')
        expected = restored['raster']['native_pixel_sha256']
    live = session.frame_probe([], timeout_ms=min(timeout, 30000))
    if (owner is not session.vm or identity != _identity(session)
            or live['source'] != FRAME_SOURCE or live['completed_source_raster'] is not True
            or live['frame_profile'] != original['frame_profile']
            or (live['width'], live['height']) != (320, 200) or live['frame']['pixel-sha256'] != expected):
        raise ValueError('Live QEMU Player frame differs from the expected raster')
    reference = {key: live[key] for key in ('session_id', 'frame_identity', 'mode_id', 'frame_id')}
    return dict(owner=owner, identity=identity, reference=reference,
                scene=(scene, digest, row['sha256'], original['pixel_sha256']))


def _frame_witness(session, timeout):
    """Compare the retained pixels and guest driver state independently of the owner."""
    from .qemu_scene_act import _clear_input
    _clear_input(session, session.vm, initialize=False)
    sample = session.observe_int33_mouse(timeout_ms=min(timeout, 30000))
    if sample['complete'] is not True or sample['buttons'] != 0:
        raise ValueError('The frame Player requires a stopped driver with all buttons released')
    frame = sample['raster']
    pixels = {key: frame[key] for key in ('frame_id', 'configuration_generation', 'completed_ns',
                                         'native_pixel_sha256')}
    # The private EXEC helper makes the staged floppy different on each
    # launch. Check it against its own admission. The immutable input image
    # is part of _compatibility. Compare the actual driver across owners.
    driver = dict(sample['driver'])
    if driver.pop('boot_image_sha256') != session._checkpoint_launch['boot_image_sha256']:
        raise ValueError('QEMU Player driver came from a different boot image')
    mouse = {key: sample[key] for key in ('position', 'raw_position', 'minimum', 'maximum',
             'button_edges', 'driver_mickeys', 'mickeys_per_eight_units', 'sensitivity_coefficients',
             'position_remainders')}
    return dict(raster=pixels, mouse_sha256=_digest(dict(mouse, driver=driver)),
                virtual_ns=sample['clock']['virtual_ns'])


@contextmanager
def open_player(project, config, timeout):
    validate_config(config)
    if project.meta.get('format') not in ('COM', 'MZ'):
        raise ValueError('The QEMU text host supports original COM and MZ programs')
    version = project.version(config.get('version'))['id']
    root, projection = config['game_dir'], config['projection']
    frame = 'qemu_retrace' in config['qemu_dos']
    manifest = _manifest(project, version, projection, root, frame=frame)
    with project.debugger(config['backend'], root, version=version, backend='qemu-dos',
                          qemu_transport='pipe', qemu_clock='virtual', boot_timeout_ms=min(timeout, 60000),
                          **config['qemu_dos']) as session:
        session.spatial_policy('physical', fair_play=True)
        prepared = _prepare(session, config.get('prepare_guest_ms', 0), timeout)
        if frame:
            prepared = _start_frame(session, prepared, timeout)
        channel = _Player(session, root, manifest, config.get('bindings', []), timeout)
        channel.ready()
        yield session, channel, prepared


class _FrameChanged(ValueError):
    """The previous reference no longer describes the stopped Player."""


class _Player:
    """The text host dispatches one request at a time on this session's thread."""

    def __init__(self, session, root, manifest, recipes, timeout):
        self.session = session
        self.root = root
        self.manifest = manifest
        self.frame = manifest.get('input_profile') == 'scene-1-positioned-click'
        self.recipes = deepcopy(recipes)
        self.timeout = timeout
        self.failed = False
        self.bindings = _bind(session, self.recipes)
        self.reference = _bind_frame(session, manifest, timeout) if self.frame else None
        self._saved = None

    def _identity(self):
        s = self.session
        manifest = _manifest(s.project, s.version['id'], self.manifest['projection'], self.root, frame=self.frame)
        if (manifest != self.manifest or s._spatial_mode != 'physical' or not s._fair_play
                or s._allow_assisted_travel):
            raise ValueError('QEMU Player channel identity changed')
        return dict(**manifest, source_sha256=s.project.meta['source_sha256'], version=s.version['id'],
                    version_sha256=s.version['sha256'], runtime_sha256=_digest(_compatibility(s)),
                    bindings_sha256=_digest(self.recipes))

    @contextmanager
    def _channel(self):
        if not self.frame:
            yield
            return
        from .qemu_scene_interaction import _pin, _player_reference, _same_source
        from .debug_errors import DebuggerError
        token = _player_reference.set(self.reference)
        try:
            # Text availability intentionally hides ineligible verbs. Check
            # the owner independently, even when no verbs remain on screen.
            try:
                reference = _pin(self.session, self.reference['scene'][0])[-1]
                live = self.session.frame_probe([], timeout_ms=min(self.timeout, 30000))
                if not _same_source(reference, live):
                    raise ValueError('Player stream changed')
            except (ValueError, DebuggerError, KeyError, OSError) as error:
                self.failed = True
                raise _FrameChanged('Player frame recovery required') from error
            yield
        finally:
            _player_reference.reset(token)

    def _observation(self):
        with self._channel():
            return self.session.text_observe(self.manifest['projection'], resource_root=self.root)

    def observe(self):
        if not self.failed:
            try:
                return self._observation()
            except _FrameChanged:
                pass
        return {'complete': False}

    def act(self, request):
        if self.failed:
            return dict(complete=False, status='incomplete', message='Checkpoint recovery required.')
        # LiveSession saves at the end of every turn, including interruptions.
        # A partial key or button press must never replace the last known-good slot.
        self._saved = None
        self.failed = True
        try:
            with self._channel():
                result = self.session.text_act(self.manifest['projection'], request, resource_root=self.root)
        except _FrameChanged:
            return dict(complete=False, status='incomplete', message='Checkpoint recovery required.')
        if result.get('complete') is True and result.get('status') in ('success', 'rejected'):
            self.failed = False
        return result

    def ready(self):
        # Compare content across owners. Target IDs and tokens are deliberately
        # private to one observation channel and must change on replacement.
        view = deepcopy(self._observation())
        if view.get('complete') is not True or view.get('policy') != dict(
                assisted_travel=False, spatial_mode='physical', fair_play=True):
            raise ValueError('QEMU Player needs one complete fair play observation')
        view['context'].pop('token')
        view['context'].pop('id')
        for item in view['objects'] + view['inventory']:
            item.pop('id')
        witnesses = {}
        for name, identifier in self.bindings.items():
            result = self.session.runtime_memory(name, length=1)
            if result['binding'] != identifier:
                raise ValueError('Player binding changed')
            witnesses[name] = result['witness_hex']
        result = dict(view_sha256=_digest(view), witnesses=witnesses,
                      virtual_ns=self.session.clock_observe()['virtual_ns'])
        if self.frame:
            witness = _frame_witness(self.session, self.timeout)
            if witness['virtual_ns'] != result['virtual_ns']:
                raise ValueError('QEMU Player frame observation changed clocks')
            result['frame'] = witness
        return result

    def _state(self, artifact):
        info = self.session.project.debug_state_info(artifact)
        if (info['metadata']['format'] != checkpoint_format(self.session)
                or info['version'] != self.session.version['id']
                or info['artifact'] != artifact):
            raise ValueError('Wrong QEMU Player process checkpoint')
        return dict(artifact=artifact, sha256=info['sha256'])

    def _marker(self):
        # This channel is the only controller. A revision is an extra guard,
        # never a substitute for excluding all action attempts and checking
        # the owner, the stopped observation and the original archive.
        vm = self.session.vm
        return vm, vm.session_revision.snapshot()

    def _error(self, operation, selected, error):
        try:
            slots._event(self.session.project, operation, selected,
                         dict(status='incomplete', backend='qemu-dos', type=type(error).__name__, error=str(error)))
        except Exception:
            pass
        return dict(status='incomplete', complete=False)

    def save(self, slot='live'):
        project = self.session.project
        selected = None
        try:
            if self.failed:
                raise ValueError('Prior QEMU restore incomplete')
            name = SLOT_PREFIX + slots._slot(slot)
            slots._init(project)
            # Compare the revision at request entry. The private first read
            # itself can advance the conservative session control counter.
            marker = self._marker()
            identity = self._identity()
            before = self.ready()
            prior = self._saved
            self._saved = None
            reused = (prior is not None and marker[0] is prior[0] and marker[1] == prior[1]
                      and prior[2]['identity'] == identity and prior[2]['observation'] == before)
            if reused:
                state = prior[2]['state']
            else:
                saved = self.session.call('state.save', dict(session_id=self.session.session_id,
                                          name='player.qcow2', timeout_ms=self.timeout))
                if saved.get('completed') is not True:
                    raise ValueError('QEMU Player save did not complete')
                state = dict(artifact=saved['artifact'], sha256=saved['sha256'])
            if self.ready() != before or self._identity() != identity or self.session.vm is not marker[0]:
                raise ValueError('QEMU Player changed during capture')
            selected = uuid.uuid4().hex
            doc = dict(format=FORMAT, identity=identity, state=state, observation=before)
            captured = (*self._marker(), doc)
            with project.transaction(True):
                if self._state(state['artifact']) != state:
                    raise ValueError('QEMU Player archive changed before slot publication')
                slots._store(project, selected, name, doc)
                slots._event(project, 'save', selected, dict(status='saved', backend='qemu-dos',
                             slot=slot, reused_archive=reused))
            self._saved = captured
            return dict(status='saved', complete=True, checkpoint=selected, slot=slot)
        except Exception as error:
            return self._error('save', selected, error)

    def load(self, checkpoint='live'):
        project = self.session.project
        selected = None
        try:
            slots._init(project)
            selected = slots._resolve(project, checkpoint, prefix=SLOT_PREFIX)
            if selected is None:
                if self.failed:
                    raise ValueError('Prior QEMU restore incomplete')
                return dict(status='missing', complete=True)
            doc = slots._document(project, selected)
            if (set(doc) != {'format', 'identity', 'state', 'observation'} or doc['format'] != FORMAT
                    or doc['identity'] != self._identity()
                    or doc['state'] != self._state(doc['state']['artifact'])):
                raise ValueError('Incompatible QEMU Player checkpoint')
            # Native restore rechecks the full runtime, archive and live process
            # before replacing the owner. Never advance a restored guest.
            self.failed = True
            previous = self.session.vm
            self._saved = None
            restored = self.session.call('state.load', dict(session_id=self.session.session_id,
                                         timeout_ms=self.timeout, **doc['state']))
            if (restored.get('completed') is not True or restored.get('source_binding_restored') is not True
                    or restored.get('artifact') != doc['state']['artifact']
                    or restored.get('sha256') != doc['state']['sha256']
                    or previous is self.session.vm or previous.process.poll() is None):
                raise ValueError('QEMU Player restore did not replace the original owner')
            self.bindings = _bind(self.session, self.recipes)
            if self.frame:
                self.reference = _bind_frame(self.session, self.manifest, self.timeout,
                                             restored=doc['observation']['frame'])
            if self.ready() != doc['observation'] or self._identity() != doc['identity']:
                raise ValueError('Restored QEMU Player observation differs')
            slots._event(project, 'load', selected, dict(status='restored', backend='qemu-dos'))
            self._saved = (*self._marker(), doc)
            self.failed = False
            return dict(status='restored', complete=True, checkpoint=selected)
        except Exception as error:
            self.failed = True
            return self._error('load', selected, error)
