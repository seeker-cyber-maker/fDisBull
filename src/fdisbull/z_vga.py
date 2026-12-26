"""Compare caller-identified VGA graphics and 80-column text."""
from hashlib import sha256
from io import BytesIO
from pathlib import Path

PLANAR_SIZES = {
    'mode0dh': (320, 200),
    'mode0eh': (640, 200),
    'mode10h': (640, 350),
    'mode12h': (640, 480),
}
LOGICAL_SIZES = {'mode13h': (320, 200), 'text80': (640, 400), **PLANAR_SIZES}


class _Rejected(ValueError):
    """Keep the rejecting condition separate from an actual pixel difference."""

    def __init__(self, reason, detail, *, cell=None):
        self.reason = reason
        self.cell = cell
        super().__init__(detail)


def _image(path, role, result, sizes):
    from PIL import Image

    # Decode and identify the same bytes. Preserve both original rasters.
    data = Path(path).read_bytes()
    digest = sha256(data).hexdigest()
    result[role + '_sha256'] = digest
    capture = result.get('frame', {})
    if capture.get('sha256', digest) != digest:
        raise _Rejected('frame_digest_mismatch', 'Export differs from the captured screenshot')
    with Image.open(BytesIO(data), formats=['PNG']) as source:
        result[role + '_size'] = list(source.size)
        if source.size not in sizes:
            allowed = ' or '.join(f'{w}×{h}' for w, h in sizes)
            raise _Rejected('image_size_mismatch', f'Expected a {allowed} image')
        if (capture.get('width', source.width), capture.get('height', source.height)) != source.size:
            raise _Rejected('frame_size_mismatch', 'Export dimensions differ from the capture')
        # Pillow can silently reduce 16-bit true color to 8 bits. Check the
        # PNG header's sample depth before requesting a converted region.
        if source.mode not in ('RGB', 'RGBA', 'P') or data[24] > 8 or source.is_animated:
            raise _Rejected('unsupported_image', 'Expected one RGB, RGBA or indexed PNG with up to 8 bits per sample')
        source.verify()
    with Image.open(BytesIO(data), formats=['PNG']) as source:
        return source.convert('RGBA')


def _opaque(region):
    if region.getchannel('A').getextrema() != (255, 255):
        raise _Rejected('transparent_pixels', 'The selected rectangle must be opaque')
    return region.convert('RGB')


def _region(path, role, box, result):
    # The two 200-line planar modes can both produce 640×400 captures.
    # Only the 320-column mode duplicates pixels horizontally.
    size = tuple(result['logical_size'])
    sizes = (size, (640, 400)) if size[1] == 200 else (size,)
    source = _image(path, role, result, sizes)
    sx, sy = source.width // size[0], source.height // size[1]
    if result['comparison'].startswith('mode13h-'):
        result[role + '_scale'] = sx
    else:
        result[role + '_scale_xy'] = [sx, sy]
    left, top, right, bottom = box
    rgb = _opaque(source.crop((sx * left, sy * top, sx * right, sy * bottom)))
    if sy == 1:
        return rgb.tobytes()
    # No averaging. Even a one-bit disagreement within a doubled cell
    # invalidates the comparison before the optional six-bit conversion.
    pixels = rgb.load()
    logical = bytearray()
    for y in range(0, rgb.height, sy):
        for x in range(0, rgb.width, sx):
            value = pixels[x, y]
            if (value != pixels[x, y + 1]
                    or (sx == 2 and not value == pixels[x + 1, y] == pixels[x + 1, y + 1])):
                cell = [left + x // sx, top + y // sy]
                raise _Rejected('nonuniform_pixels', f'Doubled pixels disagree at {cell}', cell=cell)
            logical.extend(value)
    return bytes(logical)


def _text_region(path, role, box, result):
    source = _image(path, role, result, ((640, 400), (720, 400)))
    width = result[role + '_cell_width'] = source.width // 80
    spacing = result[role + '_spacing'] = dict(black=0, repeated=0)
    if width == 8:
        return _opaque(source.crop(tuple(box))).tobytes()

    # Include a ninth column exactly when the box includes its preceding
    # eighth pixel. Check the original RGB bytes before reducing precision.
    left, top, right, bottom = box
    start = left + left // 8
    end = right + right // 8
    raw = _opaque(source.crop((start, top, end, bottom))).tobytes()
    # Each complete group ends at logical x = column * 8 + 7. Its
    # spacing byte offset is relative to the left edge of the crop.
    edges = [(col * 8 + 7, (col * 9 + 8 - start) * 3)
             for col in range(left // 8, right // 8)]
    logical = bytearray()
    stride = (end - start) * 3
    for y in range(top, bottom):
        row = (y - top) * stride
        pos = row
        for x, offset in edges:
            index = row + offset
            extra = raw[index:index + 3]
            if extra == b'\0\0\0':
                spacing['black'] += 1
            elif extra == raw[index - 3:index]:
                spacing['repeated'] += 1
            else:
                raise _Rejected('unsupported_spacing', f'Unexpected ninth column after {[x, y]}', cell=[x, y])
            logical.extend(raw[pos:index])
            pos = index + 3
        logical.extend(raw[pos:row + stride])
    return bytes(logical)


def _differences(expected, actual, box, bits):
    width = box[2] - box[0]
    if len(expected) != width * (box[3] - box[1]) * 3 or len(actual) != len(expected):
        raise ValueError('Decoded rectangles must contain all selected pixels')
    raw = changed = total = 0
    first = first_raw = None
    shift = 8 - bits

    def describe(offset, left, right):
        y, x = divmod(offset // 3, width)
        return dict(cell=[box[0] + x, box[1] + y], reference_rgb=list(left), frame_rgb=list(right))

    for offset in range(0, len(expected), 3):
        left, right = expected[offset:offset + 3], actual[offset:offset + 3]
        if left == right:
            continue
        raw += 1
        if first_raw is None:
            first_raw = describe(offset, left, right)
        error = sum(abs((a >> shift) - (b >> shift)) for a, b in zip(left, right, strict=True))
        if error:
            changed += 1
            total += error
            if first is None:
                first = describe(offset, left, right)
    return dict(matched=changed == 0, reason='pixel_mismatch' if changed else 'pixels_match',
                mean_error=total / len(expected), compared_pixels=len(expected) // 3,
                different_pixels=changed, rgb8_different_pixels=raw, first_difference=first,
                first_rgb8_difference=first_raw)


def compare_mode13h(reference, box, comparison, capture):
    """Compare single or uniformly doubled graphics pixels."""
    return _compare(reference, box, comparison, capture, _region, (320, 200), 'mode 13h',
                    'Selected cells of a caller-identified mode 13h image. '
                    'Video memory, palette indices, timing and scene identity are unverified.')


def compare_planar(reference, box, comparison, capture):
    """Use the declared BIOS grid, with a separate scale for each axis."""
    mode = comparison.split('-')[0]
    return _compare(reference, box, comparison, capture, _region, PLANAR_SIZES[mode],
                    'mode ' + mode[4:], 'Selected logical pixels in a caller-identified planar image. '
                    'The mode, plane contents, palette indices and guest time are unverified.')


def cursor_region(band, box, comparison):
    """Resolve a caller-declared cursor shape in the shared 640×400 grid."""
    if comparison != 'text80-rgb6':
        raise ValueError('cursor_band requires text80-rgb6')
    if (not isinstance(band, (tuple, list)) or len(band) != 4
            or any(type(i) is not int for i in band)):
        raise ValueError('cursor_band must be integer [column, row, first_scanline, last_scanline]')
    col, row, first, last = band
    if not (0 <= col < 80 and 0 <= row < 25 and 0 <= first <= last < 16):
        raise ValueError('cursor_band requires a valid 80×25 cell and ordered scanlines in 0..15')
    x, y = 8 * col, 16 * row
    area = [x, y + first, x + 8, y + last + 1]
    if not (box[0] <= x and box[1] <= area[1] and box[2] >= x + 8 and box[3] >= area[3]):
        raise ValueError('cursor_band must fit entirely inside box')
    return dict(cell=[col, row], scanlines=[first, last], box=area, applied=False,
                different_pixels=None, outside_differences=None)


def _check_cursor(result, expected, actual, box):
    """Accept either a strict match or a complete, uniform color transition."""
    cursor = result['cursor_band']
    left, top, right, bottom = cursor['box']
    width = box[2] - box[0]
    changed = 0
    transitions = set()
    for y in range(top, bottom):
        start = 3 * ((y - box[1]) * width + left - box[0])
        for i in range(start, start + (right - left) * 3, 3):
            before = tuple(c >> 2 for c in expected[i:i + 3])
            after = tuple(c >> 2 for c in actual[i:i + 3])
            if before != after:
                transitions.add((before, after))
                changed += 1
    outside = result['different_pixels'] - changed
    cursor.update(different_pixels=changed, outside_differences=outside)
    result['strict_match'] = result['matched']
    if not outside and changed == (right - left) * (bottom - top) and len(transitions) == 1:
        before, after = transitions.pop()
        cursor.update(applied=True, reference_rgb6=list(before), frame_rgb6=list(after))
        result.update(matched=True, reason='declared_cursor_band')


def compare_text80(reference, box, comparison, capture, *, cursor_band=None):
    """Check all eight shared pixels, retaining differences even in a declared cursor."""
    cursor = cursor_region(cursor_band, box, comparison) if cursor_band is not None else None
    return _compare(reference, box, comparison, capture, _text_region, (640, 400), '80-column text',
                    'Selected pixels in the first eight columns of each 80×25 text cell. '
                    'Black and repeated ninth pixels are counted separately and excluded. '
                    'Text mode, character codes, cursor phase and timing are unverified.', cursor=cursor)


def _compare(reference, box, comparison, capture, region, size, mode, claim, *, cursor=None):
    """Validate the reference before taking the one live screenshot."""
    from PIL import Image

    if box[2] > size[0] or box[3] > size[1]:
        raise ValueError(f'box extends outside the logical {size[0]}×{size[1]} screen')
    bits = 6 if comparison.endswith('-rgb6') else 8
    result = dict(matched=False, comparison=comparison, reference=str(reference), box=list(box),
                  logical_size=list(size), max_mean_error=0, mean_error=None,
                  metric=f'mean absolute RGB channel error, 0..{(1 << bits) - 1}', claim=claim)
    if cursor is not None:
        result.update(cursor_band=cursor, strict_match=None)
        result['claim'] += ' The caller supplied the cursor location. Pixels alone cannot establish its cause.'
    try:
        expected = region(reference, 'reference', box, result)
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValueError(f'Invalid {mode} reference. {exc}') from exc
    frame = result['frame'] = capture()
    try:
        actual = region(frame['path'], 'frame', box, result)
    except _Rejected as exc:
        result.update(reason=exc.reason, detail=str(exc))
        if exc.cell is not None:
            result['invalid_cell'] = exc.cell
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        result.update(reason='invalid_image', detail=str(exc))
    else:
        result.update(_differences(expected, actual, box, bits))
        if cursor is not None:
            _check_cursor(result, expected, actual, box)
    return result
