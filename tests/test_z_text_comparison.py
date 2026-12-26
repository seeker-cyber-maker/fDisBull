from hashlib import sha256
import json
from pathlib import Path

import pytest
from PIL import Image

from test_z_vga_comparison import check, frames as frames


RGB6, RGB8 = 'text80-rgb6', 'text80-rgb8'
NARROW, WIDE = (640, 400), (720, 400)
INK = (100, 148, 252)
BLACK = (0, 0, 0)


@pytest.mark.parametrize('ref_size', [NARROW, WIDE])
@pytest.mark.parametrize('frame_size', [NARROW, WIDE])
def test_partial_cell_through_bottom_right_corner(frames, ref_size, frame_size):
    def screen(size):
        image = Image.new('RGB', size, INK)
        # Last pixel of character 78, then the start of character 79.
        if size == WIDE:
            image.putpixel((709, 399), BLACK)
            image.putpixel((710, 399), BLACK)
            image.putpixel((711, 399), (255, 255, 255))
        else:
            image.putpixel((631, 399), BLACK)
            image.putpixel((632, 399), (255, 255, 255))
        return image

    controller, _, session = frames(screen(ref_size), screen(frame_size))
    box = [631, 399, 640, 400]
    reply = check(controller, RGB8, box)
    assert reply['ok'], reply
    result = reply['result']
    assert result['comparison'] == RGB8 and result['logical_size'] == list(NARROW)
    assert result['matched'] and result['box'] == box and result['compared_pixels'] == 9
    for role, size in [('reference', ref_size), ('frame', frame_size)]:
        assert result[role + '_size'] == list(size)
        assert result[role + '_cell_width'] == size[0] // 80
        count = 1 if size == WIDE else 0
        assert result[role + '_spacing'] == {'black': count, 'repeated': count}
    assert [name for name, _ in session.calls] == ['screenshot']


def test_only_selected_eighth_columns_require_spacing(frames):
    reference = Image.new('P', WIDE, 1)
    reference.putpalette([0, 0, 0, *INK])
    reference.info['transparency'] = 0
    # Logical [8, 15) maps to raw [9, 16). Neither adjacent spacer belongs.
    for x in (7, 8, 16, 17):
        reference.putpixel((x, 16), 0)
    controller, _, _ = frames(reference, Image.new('RGBA', NARROW, (*INK, 255)))
    reply = check(controller, RGB8, [8, 16, 15, 17])
    assert reply['ok'], reply
    assert reply['result']['reference_spacing'] == {'black': 0, 'repeated': 0}


@pytest.mark.parametrize('comparison', [RGB6, RGB8])
def test_low_bits_reported_once_even_with_repeated_spacing(frames, comparison):
    actual = Image.new('RGB', WIDE, INK)
    actual.paste((103, 151, 255), (16, 15, 18, 16))
    controller, _, _ = frames(Image.new('RGB', NARROW, INK), actual)
    reply = check(controller, comparison, [15, 15, 16, 16])
    assert reply['ok'] is (comparison == RGB6), reply
    result = reply['result'] if reply['ok'] else reply['frame_expectation']
    difference = {'cell': [15, 15], 'reference_rgb': list(INK), 'frame_rgb': [103, 151, 255]}
    assert result['rgb8_different_pixels'] == 1 and result['first_rgb8_difference'] == difference
    assert result['different_pixels'] == (0 if comparison == RGB6 else 1)
    assert result['first_difference'] == (None if comparison == RGB6 else difference)


@pytest.mark.parametrize('options', [{}, {'cursor_band': None}])
def test_visible_cursor_scanlines_are_compared(frames, options):
    actual = Image.new('RGB', WIDE)
    actual.paste(INK, (711, 398, 720, 400))
    controller, _, _ = frames(Image.new('RGB', NARROW), actual)
    reply = check(controller, RGB6, [632, 384, 640, 400], **options)
    assert not reply['ok'], reply
    failure = reply['frame_expectation']
    assert failure['reason'] == 'pixel_mismatch'
    assert failure['different_pixels'] == 16 and failure['first_difference']['cell'] == [632, 398]
    assert 'cursor_band' not in failure and 'strict_match' not in failure


def test_declared_cursor_preserves_one_capture_and_both_difference_counts(frames):
    actual = Image.new('RGB', WIDE)
    actual.paste(INK, (711, 398, 720, 400))
    # Low bits vary both outside the band and within the same six-bit pair.
    actual.putpixel((711, 384), (1, 2, 3))
    actual.putpixel((713, 399), (103, 151, 255))
    controller, _, session = frames(Image.new('RGB', NARROW), actual)
    reply = check(controller, RGB6, [632, 384, 640, 400], cursor_band=[79, 24, 14, 15])
    assert reply['ok'], reply
    result = reply['result']
    assert result['matched'] is True and result['strict_match'] is False
    assert result['reason'] == 'declared_cursor_band'
    assert result['cursor_band'] == {
        'cell': [79, 24], 'scanlines': [14, 15], 'box': [632, 398, 640, 400],
        'applied': True, 'different_pixels': 16, 'outside_differences': 0,
        'reference_rgb6': [0, 0, 0], 'frame_rgb6': [25, 37, 63]}
    assert result['compared_pixels'] == 128 and result['mean_error'] > 0
    assert result['different_pixels'] == 16 and result['rgb8_different_pixels'] == 17
    assert result['first_difference'] == {
        'cell': [632, 398], 'reference_rgb': list(BLACK), 'frame_rgb': list(INK)}
    assert result['first_rgb8_difference']['cell'] == [632, 384]
    retained = json.loads(Path(result['path']).read_text())
    assert retained['cursor_band'] == result['cursor_band'] and retained['different_pixels'] == 16
    assert [name for name, _ in session.calls] == ['screenshot']


def test_six_bit_match_keeps_the_cursor_allowance_unused(frames):
    reference = Image.new('RGB', WIDE, INK)
    actual = Image.new('RGB', NARROW, (103, 151, 255))
    controller, _, _ = frames(reference, actual)
    reply = check(controller, RGB6, [0, 0, 8, 1], cursor_band=[0, 0, 0, 0])
    assert reply['ok'], reply
    result = reply['result']
    assert result['matched'] is True and result['strict_match'] is True
    assert result['reason'] == 'pixels_match' and result['rgb8_different_pixels'] == 8
    assert result['cursor_band']['applied'] is False
    assert result['cursor_band']['different_pixels'] == result['different_pixels'] == 0


def test_cursor_export_failure_does_not_report_a_match_or_a_measured_band(frames):
    image = Image.new('RGB', NARROW)
    controller, _, session = frames(image, image)

    def fail(artifact, path):
        raise OSError('output unavailable')

    controller.ctx.p.debug_export = fail
    reply = check(controller, RGB6, [0, 0, 8, 16], cursor_band=[0, 0, 13, 14])
    assert not reply['ok'], reply
    result = reply['frame_expectation']
    assert result['reason'] == 'export_failed' and result['frame']['artifact'] == 'frame-id'
    assert result['strict_match'] is None and result['cursor_band']['applied'] is False
    assert result['cursor_band']['box'] == [0, 13, 8, 15]
    assert result['cursor_band']['different_pixels'] is None
    assert [name for name, _ in session.calls] == ['screenshot']


def test_saved_route_accepts_a_disappearing_single_scanline_cursor(frames):
    reference = Image.new('RGB', WIDE)
    reference.paste(INK, (0, 0, 9, 1))
    controller, _, session = frames(reference, Image.new('RGB', NARROW))
    params = dict(reference='reference.png', comparison=RGB6, box=[0, 0, 8, 1], cursor_band=[0, 0, 0, 0])
    saved = controller.handle({'verb': 'capture-action', 'params': {
        'name': 'cursor-check', 'steps': [{'verb': 'expect-frame', 'params': params}]}})
    assert saved['ok'] and session.calls == [], saved
    reply = controller.handle({'verb': 'cursor-check'})
    assert reply['ok'], reply
    assert [name for name, _ in session.calls] == ['screenshot']


@pytest.mark.parametrize('problem,inside,outside', [
    ('partial', 15, 0), ('extra', 16, 1), ('wrong-cell', 0, 16),
    ('mixed-reference', 16, 0), ('mixed-frame', 16, 0), ('reversed', 16, 0)])
def test_declared_cursor_requires_one_ordered_pair_and_exact_coverage(frames, problem, inside, outside):
    reference = Image.new('RGB', NARROW)
    actual = Image.new('RGB', NARROW)
    actual.paste(INK, (8, 18, 16, 20))
    band = [1, 1, 2, 3]
    if problem == 'partial':
        actual.putpixel((15, 19), BLACK)
    elif problem == 'extra':
        actual.putpixel((16, 19), INK)
    elif problem == 'wrong-cell':
        band = [2, 1, 2, 3]
    elif problem == 'mixed-reference':
        reference.putpixel((15, 19), (4, 0, 0))
    elif problem == 'mixed-frame':
        actual.putpixel((15, 19), (104, 148, 252))
    elif problem == 'reversed':
        reference.putpixel((15, 19), INK)
        actual.putpixel((15, 19), BLACK)
    controller, _, session = frames(reference, actual)
    reply = check(controller, RGB6, [8, 18, 24, 20], cursor_band=band)
    assert not reply['ok'], reply
    failure = reply['frame_expectation']
    assert failure['matched'] is False and failure['strict_match'] is False
    assert failure['different_pixels'] == failure['rgb8_different_pixels'] == inside + outside
    assert failure['first_difference']['cell'] == [8, 18]
    assert failure['cursor_band']['applied'] is False
    assert failure['cursor_band']['different_pixels'] == inside
    assert failure['cursor_band']['outside_differences'] == outside
    assert [name for name, _ in session.calls] == ['screenshot']


def test_cursor_never_excuses_a_bad_ninth_column(frames):
    actual = Image.new('RGB', WIDE)
    actual.paste(INK, (9, 16, 17, 17))
    actual.putpixel((17, 16), (101, 148, 252))
    controller, _, session = frames(Image.new('RGB', NARROW), actual)
    reply = check(controller, RGB6, [8, 16, 16, 17], cursor_band=[1, 1, 0, 0])
    assert not reply['ok'] and reply['frame_expectation']['reason'] == 'unsupported_spacing', reply
    assert [name for name, _ in session.calls] == ['screenshot']


@pytest.mark.parametrize('band', [
    [], [0, 0, 1], [0, 0, 1, 2, 3], '0012', False,
    [True, 0, 0, 1], [0, 1.0, 0, 1], [0, 0, False, 1], [0, 0, 0, '1'],
    [-1, 0, 0, 1], [80, 0, 0, 1], [0, -1, 0, 1], [0, 25, 0, 1],
    [0, 0, -1, 1], [0, 0, 2, 1], [0, 0, 0, 16]])
def test_invalid_cursor_coordinates_do_not_capture(frames, band):
    image = Image.new('RGB', NARROW)
    controller, _, session = frames(image, image)
    reply = check(controller, RGB6, [0, 0, 640, 400], cursor_band=band)
    assert not reply['ok'] and reply['error']['type'] == 'ValueError', reply
    assert session.calls == []


@pytest.mark.parametrize('comparison,box', [
    (RGB8, [8, 18, 16, 20]), ('native', [8, 18, 16, 20]), ('mode13h-rgb6', [8, 18, 16, 20]),
    (RGB6, [9, 18, 16, 20]), (RGB6, [8, 19, 16, 20]),
    (RGB6, [8, 18, 15, 20]), (RGB6, [8, 18, 16, 19])])
def test_cursor_requires_text_rgb6_and_a_containing_box_before_capture_or_save(frames, comparison, box):
    image = Image.new('RGB', NARROW)
    controller, _, session = frames(image, image)
    params = dict(reference='reference.png', comparison=comparison, box=box, cursor_band=[1, 1, 2, 3])
    step = {'verb': 'expect-frame', 'params': params}
    for request in [step, {'verb': 'capture-action', 'params': {'name': 'cursor-check', 'steps': [step]}}]:
        reply = controller.handle(request)
        assert not reply['ok'] and reply['error']['type'] == 'ValueError', reply
    assert session.calls == [] and not controller.recipes_path.exists()


@pytest.mark.parametrize('side', ['reference', 'frame'])
@pytest.mark.parametrize('x,color,reason', [
    (17, (101, 148, 252, 255), 'unsupported_spacing'),
    (17, (0, 0, 1, 255), 'unsupported_spacing'),
    (17, (*INK, 254), 'transparent_pixels'),
    (16, (*INK, 254), 'transparent_pixels')])
def test_invalid_pixels_before_or_after_capture(frames, side, x, color, reason):
    good = Image.new('RGB', NARROW, INK)
    bad = Image.new('RGBA', WIDE, (*INK, 255))
    bad.putpixel((x, 16), color)
    controller, _, session = frames(bad, good) if side == 'reference' else frames(good, bad)
    reply = check(controller, RGB6, [15, 16, 16, 17])
    assert not reply['ok'], reply
    if side == 'reference':
        assert reply['error']['type'] == 'ValueError' and session.calls == []
        assert 'Invalid 80-column text reference' in reply['error']['message']
        cause = 'Unexpected ninth column' if reason == 'unsupported_spacing' else 'opaque'
        assert cause in reply['error']['message']
        return
    assert reply['error']['type'] == 'FrameExpectationError'
    assert [name for name, _ in session.calls] == ['screenshot']
    failure = reply['frame_expectation']
    assert failure['reason'] == reason and failure['mean_error'] is None
    if reason == 'unsupported_spacing':
        assert failure['invalid_cell'] == [15, 16]
    retained = json.loads(Path(failure['path']).read_text())
    assert retained['reason'] == reason and retained['frame'] == failure['frame']
    assert sha256(Path(retained['frame']['path']).read_bytes()).hexdigest() == failure['frame_sha256']


@pytest.mark.parametrize('size,mode,fmt,box,threshold', [
    ((720, 350), 'RGB', 'PNG', [0, 0, 1, 1], 0),
    (NARROW, 'L', 'PNG', [0, 0, 1, 1], 0),
    (WIDE, 'RGB', 'BMP', [0, 0, 1, 1], 0),
    (WIDE, 'RGB', 'PNG', [639, 399, 641, 400], 0),
    (WIDE, 'RGB', 'PNG', [0, 399, 1, 401], 0),
    (WIDE, 'RGB', 'PNG', [0, 0, 0, 1], 0),
    (WIDE, 'RGB', 'PNG', [0, 0, 1, 1], 1)])
def test_invalid_reference_or_options_do_not_capture(frames, size, mode, fmt, box, threshold):
    controller, _, session = frames(Image.new(mode, size), Image.new('RGB', WIDE), reference_format=fmt)
    reply = check(controller, RGB8, box, max_mean_error=threshold)
    assert not reply['ok'] and reply['error']['type'] == 'ValueError', reply
    assert 'comparison must be one of' not in reply['error']['message']
    assert session.calls == []


def test_default_comparison_keeps_raw_ninth_column(frames):
    reference = Image.new('RGB', WIDE, INK)
    actual = reference.copy()
    actual.putpixel((719, 399), BLACK)
    controller, _, _ = frames(reference, actual)
    reply = controller.handle({'verb': 'expect-frame', 'params': {
        'reference': 'reference.png', 'box': [719, 399, 720, 400]}})
    assert not reply['ok'] and reply['error']['type'] == 'FrameExpectationError', reply
    assert reply['frame_expectation']['mean_error'] > 0
    logical = check(controller, RGB8, [639, 399, 640, 400])
    assert logical['ok'], logical
    assert logical['result']['frame_spacing'] == {'black': 1, 'repeated': 0}
