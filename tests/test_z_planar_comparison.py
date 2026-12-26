import pytest
from PIL import Image

from test_z_vga_comparison import check, frames as frames


# Logical dimensions and the largest allowed physical sample per pixel.
MODES = [
    ('mode0dh', (320, 200), (2, 2)),
    ('mode0eh', (640, 200), (1, 2)),
    ('mode10h', (640, 350), (1, 1)),
    ('mode12h', (640, 480), (1, 1)),
]
COLOR = (100, 148, 252)
LOW = (103, 151, 255)
CROSS = (99, 148, 252)


@pytest.mark.parametrize('mode,size,scale', MODES)
@pytest.mark.parametrize('bits', [6, 8])
def test_planar_edge(frames, mode, size, scale, bits):
    w, h = size
    box = [w - 3, h - 2, w, h]
    logical = Image.new('RGB', size, COLOR)
    logical.putpixel((w - 2, h - 2), (0, 255, 0))
    expanded = logical.resize((w * scale[0], h * scale[1]), Image.Resampling.NEAREST)
    if bits == 6:
        logical.putpixel((w - 1, h - 1), LOW)
        reference, actual = expanded, logical
    else:
        reference, actual = logical, expanded
    controller, _, _ = frames(reference.convert('RGBA'), actual)
    comparison = f'{mode}-rgb{bits}'
    reply = check(controller, comparison, box)
    assert reply['ok'], reply
    result = reply['result']
    assert result['matched'] and result['comparison'] == comparison
    assert result['logical_size'] == list(size) and result['box'] == box
    assert result['reference_scale_xy'] == (list(scale) if bits == 6 else [1, 1])
    assert result['frame_scale_xy'] == ([1, 1] if bits == 6 else list(scale))
    assert result['compared_pixels'] == 6 and result['different_pixels'] == 0
    assert result['first_difference'] is None
    assert result['rgb8_different_pixels'] == (1 if bits == 6 else 0)


@pytest.mark.parametrize('mode,size,scale', MODES)
@pytest.mark.parametrize('bits,count,first,color', [(6, 1, [8, 12], CROSS), (8, 2, [7, 11], LOW)])
def test_planar_counts_logical_differences_across_byte_boundary(frames, mode, size, scale,
                                                               bits, count, first, color):
    sx, sy = scale
    actual = Image.new('RGB', (size[0] * sx, size[1] * sy), COLOR)
    actual.paste(LOW, (7 * sx, 11 * sy, 8 * sx, 12 * sy))
    actual.paste(CROSS, (8 * sx, 12 * sy, 9 * sx, 13 * sy))
    controller, _, _ = frames(Image.new('RGB', size, COLOR), actual)
    reply = check(controller, f'{mode}-rgb{bits}', [6, 11, 9, 13])
    assert not reply['ok'], reply
    result = reply['frame_expectation']
    assert result['reason'] == 'pixel_mismatch' and result['compared_pixels'] == 6
    assert result['rgb8_different_pixels'] == 2 and result['different_pixels'] == count
    assert result['first_difference'] == {
        'cell': first, 'reference_rgb': list(COLOR), 'frame_rgb': list(color)}


@pytest.mark.parametrize('mode,size,scale', MODES[:2])
def test_planar_only_checks_selected_samples(frames, mode, size, scale):
    sx, sy = scale
    actual = Image.new('RGBA', (640, 400), (*COLOR, 255))
    for point in [(7 * sx - 1, 10 * sy), (9 * sx, 10 * sy),
                  (7 * sx, 10 * sy - 1), (7 * sx, 13 * sy)]:
        actual.putpixel(point, (0, 0, 0, 0))
    controller, _, _ = frames(Image.new('RGB', size, COLOR), actual)
    reply = check(controller, mode + '-rgb8', [7, 10, 9, 13])
    assert reply['ok'], reply


@pytest.mark.parametrize('mode,point,cell', [
    ('mode0dh', (639, 398), [319, 199]),
    ('mode0dh', (638, 399), [319, 199]),
    ('mode0dh', (639, 399), [319, 199]),
    ('mode0eh', (639, 399), [639, 199]),
])
@pytest.mark.parametrize('bad_reference', [True, False])
def test_planar_checks_each_copy_before_quantizing(frames, mode, point, cell, bad_reference):
    good = Image.new('RGB', (640, 400), COLOR)
    bad = good.copy()
    bad.putpixel(point, (101, 148, 252))
    controller, _, session = frames(bad, good) if bad_reference else frames(good, bad)
    reply = check(controller, mode + '-rgb6', [cell[0] - 2, 198, cell[0] + 1, 200])
    assert not reply['ok'], reply
    if bad_reference:
        assert reply['error']['type'] == 'ValueError' and session.calls == []
    else:
        result = reply['frame_expectation']
        assert result['reason'] == 'nonuniform_pixels' and result['invalid_cell'] == cell


@pytest.mark.parametrize('mode,size,scale', MODES)
def test_planar_box_must_fit_logical_screen(frames, mode, size, scale):
    image = Image.new('RGB', (size[0] * scale[0], size[1] * scale[1]), COLOR)
    controller, _, session = frames(image, image)
    for box in ([0, 0, size[0] + 1, 1], [0, 0, 1, size[1] + 1]):
        reply = check(controller, mode + '-rgb8', box)
        assert not reply['ok'] and reply['error']['type'] == 'ValueError', reply
    assert session.calls == []


@pytest.mark.parametrize('mode,size,invalid', [
    ('mode0dh', (320, 200), (640, 200)),
    ('mode0dh', (320, 200), (320, 400)),
    ('mode0eh', (640, 200), (720, 400)),
    ('mode0eh', (640, 200), (320, 200)),
    ('mode10h', (640, 350), (640, 400)),
    ('mode12h', (640, 480), (640, 350)),
])
def test_planar_rejects_other_geometries(frames, mode, size, invalid):
    controller, _, _ = frames(Image.new('RGB', size), Image.new('RGB', invalid))
    reply = check(controller, mode + '-rgb6', [0, 0, 1, 1])
    assert not reply['ok'] and reply['frame_expectation']['reason'] == 'image_size_mismatch', reply


@pytest.mark.parametrize('problem', ['bmp', 'grayscale', 'alpha', 'wrong-size'])
def test_planar_invalid_reference_prevents_capture(frames, problem):
    actual = Image.new('RGB', (640, 200), COLOR)
    reference = actual.copy()
    if problem == 'grayscale':
        reference = reference.convert('L')
    elif problem == 'alpha':
        reference = Image.new('RGBA', (640, 400), (*COLOR, 255))
        reference.putpixel((8, 21), (*COLOR, 254))
    elif problem == 'wrong-size':
        reference = Image.new('RGB', (640, 350), COLOR)
    controller, _, session = frames(reference, actual, reference_format='BMP' if problem == 'bmp' else 'PNG')
    reply = check(controller, 'mode0eh-rgb6', [8, 10, 9, 11])
    assert not reply['ok'] and reply['error']['type'] == 'ValueError', reply
    assert session.calls == []
