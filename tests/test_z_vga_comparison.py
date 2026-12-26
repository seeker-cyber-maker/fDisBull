from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path

import pytest
from PIL import Image

from fdisbull.z_controller import FrameExpectationError
from test_z_controller import SOURCE, make_controller


RGB6, RGB8 = 'mode13h-rgb6', 'mode13h-rgb8'
SIZE, DOUBLE = (320, 200), (640, 400)
COLOR = (100, 148, 252)
EDGE = [318, 198, 320, 200]


@pytest.fixture
def frames(tmp_path):
    controller, actions, project, session = make_controller(tmp_path, SOURCE)

    def prepare(reference, actual, *, reference_format='PNG'):
        reference.save(tmp_path / 'reference.png', format=reference_format)
        buffer = BytesIO()
        actual.save(buffer, format='PNG')
        data = buffer.getvalue()

        def screenshot(name):
            session.calls.append(('screenshot', name))
            return {'artifact': 'frame-id', 'name': name, 'sha256': sha256(data).hexdigest(),
                    'metadata': {'width': actual.width, 'height': actual.height}}

        def export(artifact, path):
            project.exports.append((artifact, path))
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            Path(path).write_bytes(data)

        session.screenshot = screenshot
        project.debug_export = export
        return controller, actions, session

    yield prepare
    controller.close()


def check(controller, comparison, box=EDGE, **options):
    return controller.handle({'verb': 'expect-frame', 'params': {
        'reference': 'reference.png', 'box': box, 'comparison': comparison, **options}})


@pytest.mark.parametrize('ref_scale,frame_scale,comparison', [
    (1, 2, RGB6), (2, 1, RGB6), (2, 2, RGB8), (1, 1, RGB8)])
def test_logical_edge_and_rgb_precision(frames, ref_scale, frame_scale, comparison):
    reference = Image.new('RGBA', SIZE, (*COLOR, 255))
    actual = Image.new('RGB', SIZE, COLOR)
    reference.putpixel((318, 198), (0, 128, 16, 255))
    actual.putpixel((318, 198), (0, 128, 16))
    # Count one logical pixel even when all three channels and four samples differ.
    if comparison == RGB6:
        actual.putpixel((319, 199), (103, 151, 255))
    if ref_scale == 2:
        reference = reference.resize(DOUBLE, Image.Resampling.NEAREST)
    if frame_scale == 2:
        actual = actual.resize(DOUBLE, Image.Resampling.NEAREST)
    controller, _, session = frames(reference, actual)
    reply = check(controller, comparison)
    assert reply['ok'], reply
    result = reply['result']
    assert result['matched'] is True and result['comparison'] == comparison
    assert result['box'] == EDGE and result['different_pixels'] == 0
    assert result['compared_pixels'] == 4 and result['first_difference'] is None
    assert result['rgb8_different_pixels'] == (1 if comparison == RGB6 else 0)
    if comparison == RGB6:
        assert result['first_rgb8_difference'] == {
            'cell': [319, 199], 'reference_rgb': list(COLOR), 'frame_rgb': [103, 151, 255]}
    else:
        assert result['first_rgb8_difference'] is None
    assert result['reference_size'] == list(reference.size) and result['reference_scale'] == ref_scale
    assert result['frame_size'] == list(actual.size) and result['frame_scale'] == frame_scale
    assert [name for name, _ in session.calls] == ['screenshot']


def test_indexed_colors_and_exclusive_bounds(frames):
    reference = Image.new('P', DOUBLE, 1)
    reference.putpalette([0, 0, 0, *COLOR])
    reference.info['transparency'] = 0
    actual = Image.new('P', DOUBLE, 0)
    actual.putpalette([*COLOR, 255, 0, 0])
    # Mixed blocks immediately outside all four sides must be ignored.
    for point in [(19, 20), (20, 19), (22, 20), (20, 22)]:
        reference.putpixel(point, 0)
        actual.putpixel(point, 1)
    controller, _, _ = frames(reference, actual)
    result = controller.ctx.expect_frame('reference.png', (10, 10, 11, 11), comparison=RGB8)
    assert result['matched'] is True and result['rgb8_different_pixels'] == 0


@pytest.mark.parametrize('options', [
    {'comparison': 'auto'}, {'comparison': None}, {'comparison': []},
    {'comparison': RGB6, 'max_mean_error': 0.01}, {'comparison': RGB8, 'max_mean_error': 1},
    {'comparison': RGB6, 'box': [0, 0, 321, 200]}, {'comparison': RGB8, 'box': [0, 0, 320, 201]}])
def test_invalid_options_do_not_capture(frames, options):
    image = Image.new('RGB', DOUBLE, COLOR)
    controller, _, session = frames(image, image)
    reply = check(controller, **options)
    assert not reply['ok'] and reply['error']['type'] == 'ValueError', reply
    assert session.calls == []


@pytest.mark.parametrize('problem', ['size', 'grayscale', 'bmp', 'alpha', 'palette-alpha', 'mixed'])
def test_bad_reference_does_not_capture(frames, problem):
    reference = Image.new('RGB', DOUBLE, COLOR)
    if problem == 'size':
        reference = Image.new('RGB', (640, 480), COLOR)
    elif problem == 'grayscale':
        reference = reference.convert('L')
    elif problem == 'alpha':
        reference = Image.new('RGBA', SIZE, (*COLOR, 254))
    elif problem == 'palette-alpha':
        reference = Image.new('P', SIZE, 0)
        reference.putpalette(list(COLOR))
        reference.info['transparency'] = 0
    elif problem == 'mixed':
        reference.putpixel((639, 399), (101, 148, 252))
    controller, _, session = frames(reference, Image.new('RGB', SIZE, COLOR),
                                    reference_format='BMP' if problem == 'bmp' else 'PNG')
    reply = check(controller, RGB6)
    assert not reply['ok'] and reply['error']['type'] == 'ValueError', reply
    assert session.calls == []


def test_translucent_frame_raises_with_retained_diagnostic(frames):
    actual = Image.new('RGBA', SIZE, (*COLOR, 255))
    actual.putpixel((318, 198), (*COLOR, 254))
    controller, _, _ = frames(Image.new('RGB', SIZE, COLOR), actual)
    with pytest.raises(FrameExpectationError) as failure:
        controller.ctx.expect_frame('reference.png', EDGE, comparison=RGB6)
    diagnostic = failure.value.diagnostic
    assert json.loads(Path(diagnostic['path']).read_text())['matched'] is False
    assert Path(diagnostic['frame']['path']).is_file()


@pytest.mark.parametrize('problem,comparison,reason', [
    ('size', RGB8, 'image_size_mismatch'), ('mixed', RGB6, 'nonuniform_pixels'),
    ('low-bit', RGB8, 'pixel_mismatch'), ('boundary', RGB6, 'pixel_mismatch')])
def test_bad_frame_stops_action_and_retains_evidence(frames, problem, comparison, reason):
    actual = Image.new('RGB', (640, 200) if problem == 'size' else DOUBLE, COLOR)
    if problem == 'mixed':
        actual.putpixel((638, 399), (100, 149, 252))
    elif problem in ('low-bit', 'boundary'):
        color = (100, 148, 253) if problem == 'low-bit' else (99, 148, 252)
        actual.paste(color, (638, 398, 640, 400))
    controller, actions, session = frames(Image.new('RGB', SIZE, COLOR), actual)
    actions.write_text(SOURCE + f'''
def guarded(ctx):
    ctx.expect_frame('reference.png', {EDGE}, comparison={comparison!r})
    ctx.run(guest_ms=50)
    ctx.state['continued'] = True
ACTIONS['guarded'] = {{'handler': guarded}}
''')
    reply = controller.handle({'verb': 'guarded'})
    assert not reply['ok'] and reply['error']['type'] == 'FrameExpectationError', reply
    result = reply['frame_expectation']
    assert result['matched'] is False and result['reason'] == reason
    if reason == 'pixel_mismatch':
        assert result['different_pixels'] == result['rgb8_different_pixels'] == 1
        assert result['first_difference']['cell'] == [319, 199]
    if reason == 'nonuniform_pixels':
        assert result['invalid_cell'] == [319, 199]
    retained = json.loads(Path(result['path']).read_text())
    assert retained['reason'] == reason and retained['frame'] == result['frame']
    frame = result['frame']
    assert sha256(Path(frame['path']).read_bytes()).hexdigest() == frame['sha256']
    assert 'continued' not in controller.ctx.state
    assert [name for name, _ in session.calls] == ['screenshot']


def test_discovery_and_explicit_native_keep_physical_threshold(frames):
    reference = Image.new('RGB', DOUBLE, COLOR)
    actual = reference.copy()
    actual.putpixel((639, 399), (103, 148, 252))
    controller, _, _ = frames(reference, actual)
    listing = controller.handle({'verb': 'list'})['result']['builtin_parameters']['expect-frame']
    assert listing['optional']['comparison'] == 'native'
    reply = check(controller, 'native', [639, 399, 640, 400], max_mean_error=1)
    assert reply['ok'] and reply['result']['mean_error'] == 1


@pytest.mark.parametrize('field,reason', [
    ('sha256', 'frame_digest_mismatch'), ('width', 'frame_size_mismatch'),
    ('height', 'frame_size_mismatch')])
def test_logical_check_keeps_conflicting_capture_evidence(frames, field, reason):
    image = Image.new('RGB', DOUBLE, COLOR)
    controller, _, session = frames(image, image)
    screenshot = session.screenshot

    def conflict(name):
        shot = screenshot(name)
        if field == 'sha256':
            shot['sha256'] = '0' * 64
        else:
            shot['metadata'][field] -= 1
        return shot

    session.screenshot = conflict
    response = check(controller, RGB6)
    assert response['ok'] is False
    failure = response['frame_expectation']
    assert failure['reason'] == reason and failure['mean_error'] is None
    assert failure['frame_sha256'] == sha256(Path(failure['frame']['path']).read_bytes()).hexdigest()
    assert len(session.calls) == 1


def test_mixed_block_cannot_hide_when_both_images_use_same_six_bits(frames):
    reference = Image.new('RGB', SIZE, COLOR)
    actual = Image.new('RGB', DOUBLE, COLOR)
    actual.putpixel((0, 0), (101, 148, 252))
    controller, _, _ = frames(reference, actual)
    response = check(controller, RGB6, [0, 0, 1, 1])
    assert response['ok'] is False
    assert response['frame_expectation']['invalid_cell'] == [0, 0]


@pytest.mark.parametrize('comparison', ['native', RGB6, RGB8])
def test_only_expectations_bypass_configured_capture_hooks(frames, comparison):
    image = Image.new('RGB', SIZE, COLOR)
    controller, _, session = frames(image, image)
    original = session.screenshot
    observed = []

    def configured(name, *, hooks=True):
        observed.append(hooks)
        if hooks:
            session.run(guest_ms=90)
        return original(name)

    session.screenshot = configured
    assert check(controller, comparison)['ok']
    assert observed == [False]
    assert [k for k, _ in session.calls] == ['screenshot']
    controller.ctx.frame()
    assert observed == [False, True]
    assert [k for k, _ in session.calls] == ['screenshot', 'run', 'screenshot']


@pytest.mark.parametrize('comparison', ['native', RGB6])
def test_export_error_keeps_the_one_captured_artifact(frames, comparison):
    image = Image.new('RGB', SIZE, COLOR)
    controller, _, session = frames(image, image)

    def fail(artifact, path):
        raise OSError('output unavailable')

    controller.ctx.p.debug_export = fail
    reply = check(controller, comparison)
    assert not reply['ok'] and reply['error']['type'] == 'FrameExpectationError'
    failure = reply['frame_expectation']
    assert failure['reason'] == 'export_failed' and failure['frame']['artifact'] == 'frame-id'
    assert failure['mean_error'] is None and 'path' not in failure['frame']
    assert json.loads(Path(failure['path']).read_text())['frame'] == failure['frame']
    assert len(session.calls) == 1


def test_failed_output_directory_still_returns_the_project_artifact(frames, tmp_path):
    image = Image.new('RGB', SIZE, COLOR)
    controller, _, session = frames(image, image)
    (tmp_path / 'evidence').write_text('occupied')
    reply = check(controller, RGB8)
    assert not reply['ok'] and reply['error']['type'] == 'FrameExpectationError'
    failure = reply['frame_expectation']
    assert failure['reason'] == 'export_failed' and failure['diagnostic_write_error']
    assert failure['frame']['artifact'] == 'frame-id' and 'path' not in failure
    assert len(session.calls) == 1 and (tmp_path / 'evidence').read_text() == 'occupied'
