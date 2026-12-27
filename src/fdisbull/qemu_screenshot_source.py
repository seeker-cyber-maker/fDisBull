"""Explicit DOS screenshot preparation on an already observing VGA stream."""
from copy import deepcopy
import time

from .qemu_frame_contract import FRAME_SOURCE
from .qemu_frame_step import STEP_FORMAT
from .qemu_input import require_released_machine_input


def validate_advance(frames, hooks, session):
    if frames is None:
        return
    # One accepted raster can include rows sampled before the layer change.
    if type(frames) is not int or not 2 <= frames <= 128 or hooks is not True:
        raise ValueError('advance_source_frames requires a literal 2..128 and hooks=True')
    if session is not None:
        caps = session.capabilities
        if not all(caps.get(k) for k in ('frame_step', 'frame_contract', 'video_frame_capture')):
            raise ValueError('Screenshot preparation requires native source frame stepping and capture')


def remaining_ms(deadline):
    timeout = int((deadline - time.monotonic()) * 1000)
    if timeout < 1:
        raise TimeoutError('Screenshot source preparation deadline expired')
    return timeout


def source_barrier(session, frames, deadline):
    """Check the owner, input and stream without dispatching a frame step."""
    validate_advance(frames, True, session)
    require_released_machine_input(session.vm)
    if session._input_schedule_bound():
        raise ValueError('Resolve scheduled input before screenshot preparation')
    observed = session.video_frame_observe(timeout_ms=remaining_ms(deadline))
    if (observed['state'] != 'observing' or not observed['stream']
            or observed['stream'] != getattr(session.vm, '_video_frame_token', None)
            or observed['run'] != session.run_id):
        raise ValueError('Screenshot preparation requires an explicitly started observing stream')
    sequence = observed['frame_sequence']
    if type(sequence) is not int or not 0 <= sequence <= (1 << 64) - 1 - frames:
        raise ValueError('Screenshot request exceeds the remaining source frame sequence')
    return dict(stream=observed['stream'], stream_generation=observed['stream_generation'],
                native_epoch=observed['native']['epoch'], frame_sequence=sequence,
                observed_ns=observed['observed_ns'], session_id=session.session_id)


def _raster_mode(observation, frame):
    """Bind the projected PNG dimensions and layout to the observed scanout."""
    mode = {k: observation[k] for k in ('frame_profile', 'mode_id', 'width', 'height')}
    if (type(mode['frame_profile']) is not str or not mode['frame_profile']
            or type(mode['mode_id']) is not int or mode['mode_id'] < 1
            or any(type(mode[k]) is not int or type(frame[k]) is not int
                   or mode[k] <= 0 or mode[k] != frame[k]
                   for k in ('width', 'height'))):
        raise ValueError('Screenshot source geometry or mode is inconsistent')
    if 'scanout-layout' in frame or 'scanout_layout' in observation:
        layout = frame.get('scanout-layout')
        if type(layout) is not str or not layout or observation.get('scanout_layout') != layout:
            raise ValueError('Screenshot source layout differs from its native raster')
        mode['scanout_layout'] = layout
    return mode


def prepare_source(session, frames, deadline, barrier, report, check):
    """Keep the actual prefix, including an interrupt. Never run to clean up."""
    if source_barrier(session, frames, deadline) != barrier:
        raise ValueError('Screenshot source changed during passive preparation')
    progress = report['source_preparation'] = dict(requested=frames, before=barrier, completed=[])
    prior = None
    for number in range(1, frames + 1):
        check()
        if (session.session_id != barrier['session_id']
                or session.vm._video_frame_token != barrier['stream']):
            raise ValueError('Screenshot source owner changed before advancement')
        try:
            step = session.frame_step(timeout_ms=remaining_ms(deadline))
        except Exception as error:
            progress['failure'] = deepcopy(getattr(error, 'result', None))
            raise
        progress['last_stop'] = deepcopy(step.get('stop_reason'))
        if (step.get('format') != STEP_FORMAT or step.get('source') != FRAME_SOURCE
                or step.get('completed') is not True or step.get('stop_consumed') is not True
                or step.get('completed_source_raster') is not True or step.get('owner_exited') is not False):
            progress['interrupted'] = deepcopy(step)
            raise ValueError('Screenshot preparation stopped before its requested source raster')
        # The guest has advanced even if the outer policy or deadline now
        # rejects the result. Preserve this receipt outside the accepted prefix.
        progress['unverified_step'] = step
        check()
        frame = step['native_advance']['frame']
        mode = _raster_mode(step, frame)
        identity = step['frame_identity']
        expected = barrier['frame_sequence'] + number
        if (step['run'] != session.run_id or step['session_id'] != barrier['session_id']
                or identity['owner_lifetime'] != barrier['session_id']
                or any(identity[k] != barrier[k] for k in ('native_epoch', 'stream', 'stream_generation'))
                or any(type(v) is not int or v != expected for v in
                       (step['frame_id'], identity['frame_id'], frame['frame-id']))
                or step['captured_ns'] != frame['completed-ns']
                or prior is not None and (prior['raster_mode'] != mode
                    or identity != dict(prior['frame_identity'], frame_id=expected)
                    or frame['first-sample-ns'] <= prior['captured_ns'])):
            raise ValueError('Screenshot preparation changed frame identity, mode or sampling order')
        prior = dict(frame_identity=deepcopy(identity), raster_mode=mode, captured_ns=step['captured_ns'],
                     state_revision=step['state_revision'], frame_start_ns=frame['frame-start-ns'],
                     first_sample_ns=frame['first-sample-ns'], pixel_sha256=frame['pixel-sha256'])
        progress['completed'].append(prior)
        del progress['unverified_step']
    if min(prior['frame_start_ns'], prior['first_sample_ns']) <= barrier['observed_ns']:
        raise ValueError('Selected raster includes a sample from before preparation')
    return prior


def bind_source(metadata, evidence):
    """Check the selected native raster immediately before PNG publication."""
    final = evidence['source_preparation']['completed'][-1]
    if (metadata['source'] != FRAME_SOURCE or metadata['completed_source_raster'] is not True
            or metadata['frame_identity'] != final['frame_identity']
            or _raster_mode(metadata, metadata['frame']) != final['raster_mode']
            or metadata['state_revision'] != final['state_revision']
            or metadata['pixel_sha256'] != final['pixel_sha256']
            or metadata['captured_ns'] != final['captured_ns']
            or metadata['frame']['frame-start-ns'] != final['frame_start_ns']
            or metadata['frame']['first-sample-ns'] != final['first_sample_ns']):
        raise ValueError('Screenshot capture differs from the prepared source raster')
    metadata.update(screenshot_hooks=evidence, completed_guest_frame=None, guest_frame_id=None)
