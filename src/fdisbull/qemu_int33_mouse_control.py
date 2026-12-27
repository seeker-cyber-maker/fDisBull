"""Positioned mouse input for the stopped, source-bound Mode 13h witness."""
from .qemu_video_frame import validate_video_frame_parameters


_FORMAT = 'fdisbull-qemu-int33-input-1'
_BUTTONS = ('left', 'right')


def validate_int33_input(x, y, *, stream, frame_id, timeout_ms=1000, button='left'):
    validate_video_frame_parameters(stream=stream, frame_id=frame_id, timeout_ms=timeout_ms)
    if stream is None:
        raise ValueError('Positioned INT33 input requires the exact retained source raster')
    if type(x) is not int or type(y) is not int or not 0 <= x < 320 or not 0 <= y < 200:
        raise ValueError('Positioned INT33 target must be within the 320x200 source raster')
    if type(button) is not str or button not in _BUTTONS:
        raise ValueError('Positioned INT33 input supports left and right buttons')


def validate_int33_motion(x, y, *, stream, frame_id, step_toward=False, timeout_ms=1000,
                          allow_references=False):
    # Validate each known literal even when a different parameter is supplied
    # by a prior saved-script result. The resolved call is checked again.
    def literal(value, sample):
        if allow_references and isinstance(value, str) and value.startswith('$'):
            return sample
        return value

    validate_int33_input(literal(x, 0), literal(y, 0), stream=literal(stream, 'stream'),
                         frame_id=literal(frame_id, 1), timeout_ms=literal(timeout_ms, 1000))
    if type(literal(step_toward, False)) is not bool:
        raise ValueError('INT33 step_toward must be boolean')


def _stopped_target(owner, x, y, stream, frame_id, timeout_ms):
    state = owner.input_state()
    if (not state['valid'] or state['pending_edges'] or state['leases']
            or owner._input_schedule_bound() or getattr(owner.vm, '_frame_key_owner', None) is not None):
        raise ValueError('Positioned INT33 input requires a neutral owned input queue and no frame-key owner')
    cursor = owner.observe_int33_mouse(stream=stream, frame_id=frame_id, timeout_ms=timeout_ms)
    if cursor['buttons'] != 0:
        raise ValueError('Positioned INT33 input requires the driver to report all buttons released')
    # The admitted driver reports two horizontal coordinate units per VGA
    # pixel in this mode. Vertical coordinates are already in source rows.
    target = [2 * x, y]
    if any(not low <= value <= high for low, value, high in
           zip(cursor['minimum'], target, cursor['maximum'], strict=True)):
        raise ValueError('Positioned INT33 target lies outside the observed guest clip range')
    return cursor, target


def _calibrated_counts(cursor, target):
    if cursor['position'] == target:
        return (0, 0)
    if (cursor['mickeys_per_eight_units'] != [8, 16]
            or cursor['sensitivity_coefficients'] != [256, 256]
            or cursor['position_remainders'] != [0, 0]):
        raise ValueError('Positioned INT33 motion requires the qualified driver ratio, sensitivity and rounding state')
    current_x, current_y = cursor['raw_position']
    dx = 0 if cursor['position'][0] == target[0] else target[0] - current_x
    dy = 2 * (target[1] - current_y)
    return dx, dy


def calibrated_packet(dx, dy):
    """Stay inside the measured no-acceleration region of the pinned driver."""
    return max(-4, min(4, dx)), max(-4, min(4, dy))


def mouse_move_int33(self, x, y, *, stream, frame_id, step_toward=False, timeout_ms=1000):
    """Queue at most one calibrated physical motion packet.

    The default requires the entire movement to fit one packet. An explicit
    step_toward allows a shorter movement. Run separately and re-observe
    before selecting the next packet. The expected position is a prediction.
    """
    cursor, target = _stopped_target(self, x, y, stream, frame_id, timeout_ms)
    result = dict(format=_FORMAT, operation='motion', source_target=[x, y], target=target,
                  observed=cursor, counts=None, input=None, guest_consumed=None)
    counts = _calibrated_counts(cursor, target)
    dx, dy = calibrated_packet(*counts)
    if step_toward:
        raw_x, raw_y = cursor['raw_position']
        predicted = [(raw_x + dx) & ~1, raw_y + dy // 2]
        result.update(step_toward=True, partial_packet=(dx, dy) != counts,
                      expected_position=predicted, expected_source_pixel=[predicted[0] // 2, predicted[1]])
    elif (dx, dy) != counts:
        raise ValueError('Positioned INT33 motion requires at most four physical counts on each axis')
    if cursor['position'] == target:
        return dict(result, delivery='already_at_target')
    queued = self.mouse_move_relative(dx, dy)
    return dict(result, delivery=queued['delivery'], counts=[dx, dy], input=queued)


def mouse_button_down_int33(self, x, y, *, stream, frame_id, button='left', timeout_ms=1000):
    """Queue one physical press only after an exact stopped landing readback.

    Run separately and observe the driver. Release with mouse_button_up using
    the returned lease and observe the final driver state after execution.
    """
    cursor, target = _stopped_target(self, x, y, stream, frame_id, timeout_ms)
    if cursor['position'] != target:
        raise ValueError('Positioned INT33 target has no observed landing; no press was queued')
    queued = self.mouse_button_down(button)
    return dict(format=_FORMAT, operation='button-down', source_target=[x, y], target=target,
                observed=cursor, input=queued, delivery=queued['delivery'],
                lease=queued['lease'], guest_consumed=None)
