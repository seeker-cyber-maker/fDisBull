"""Coordinates for paused display samples, clicks and stored screenshot annotations."""
import io

from PIL import Image, ImageDraw, ImageFont


# BIOS mode, DOSBox-X capture, Rust-DOS capture. Text and doubled mode
# 13h can have the same dimensions, so also check the Rust-DOS mode.
_DOSBOX_PLACEMENT = {
    (80, 25): (0x03, (720, 400), (640, 400)),
    (320, 200): (0x13, (320, 200), (640, 400)),
    (640, 480): (0x12, (640, 480), (640, 480)),
}


def click_placement_options():
    """Return a fresh capability descriptor for the two native DOS clients."""
    return {'default': 'center', 'dosbox': [list(grid) for grid in _DOSBOX_PLACEMENT]}


def validate_step(step):
    if type(step) is not int or not 8 <= step <= 512:
        raise ValueError('grid step must be an integer in 8..512 screenshot pixels')


def validate_cell(cell_grid, x, y, *, allow_references=False):
    """Validate a caller-specified grid independent of a particular video mode."""
    if (not isinstance(cell_grid, (list, tuple)) or len(cell_grid) != 2
            or any(type(n) is not int or not 1 <= n <= 4096 for n in cell_grid)):
        raise ValueError('cell_grid must be [columns, rows] in 1..4096')
    for index, bound in zip((x, y), cell_grid):
        if allow_references and isinstance(index, str) and index.startswith('$'):
            continue
        if type(index) is not int or not 0 <= index < bound:
            raise ValueError('Cell target outside the requested grid')


def cell_center(cell_grid, x, y, metadata):
    """Take the center pixel of a whole rectangular cell on this exact capture."""
    validate_cell(cell_grid, x, y)
    cols, rows = cell_grid
    width, height = metadata['width'], metadata['height']
    if (any(type(n) is not int or not 1 <= n <= 4096 for n in (width, height))
            or width % cols or height % rows):
        raise ValueError('cell_grid must divide the captured screenshot into whole cells')
    dx, dy = width // cols, height // rows
    return (x * dx + dx // 2, y * dy + dy // 2,
            dict(column=x, row=y, columns=cols, rows=rows, width=dx, height=dy))


def validate_frame_click(x, y, *, backend, cell_grid=None, placement='center', button='left',
                         hold_ms=80, mode_id=None, name='click-frame.png', grid_step=8,
                         allow_references=False):
    """Reject invalid literals before capture or execution of a saved route."""
    from .debugger import bounded
    from .external_files import _file_name

    def literal(value):
        return not (allow_references and isinstance(value, str) and value.startswith('$'))

    if literal(name):
        _file_name(name)
    if literal(grid_step):
        validate_step(grid_step)
    if literal(button) and button not in ('left', 'right', 'middle'):
        raise ValueError('button must be left, right or middle')
    if literal(hold_ms):
        bounded(hold_ms, 'hold_ms', 1, 1000)
    if mode_id is not None and literal(mode_id):
        bounded(mode_id, 'mode_id', 0, (1 << 53) - 1)
    if cell_grid is None:
        for key, value in (('x', x), ('y', y)):
            if literal(value):
                bounded(value, key, 0, 4095)
    else:
        validate_cell(cell_grid, x, y, allow_references=allow_references)
    # The coordinate convention and grid must be known before the first
    # step. A saved DOS script can be checked before a backend is selected.
    if placement not in ('center', 'dosbox'):
        raise ValueError('placement must be center or dosbox')
    if placement == 'dosbox':
        if backend not in ('dosbox', 'rust-dos') and not (backend is None and allow_references):
            raise ValueError('dosbox placement requires one of the two DOS debuggers')
        if cell_grid is None or tuple(cell_grid) not in _DOSBOX_PLACEMENT:
            raise ValueError('dosbox placement requires an 80×25, 320×200 or 640×480 grid')


def click_target(cell_grid, x, y, metadata, *, placement, backend):
    """Map a validated cell request to the marked pixel of this capture."""
    px, py, cell = cell_center(cell_grid, x, y, metadata)
    if placement == 'center':
        return px, py, cell
    if placement != 'dosbox' or backend not in ('dosbox', 'rust-dos'):
        raise ValueError('Unknown DOS click placement or backend')
    mode, reference, rust = _DOSBOX_PLACEMENT[tuple(cell_grid)]
    if (metadata['width'], metadata['height']) != (rust if backend == 'rust-dos' else reference):
        raise ValueError('Capture size disagrees with the selected DOS grid')
    if backend == 'rust-dos' or 'video_mode' in metadata:
        if type(metadata.get('video_mode')) is not int or metadata['video_mode'] != mode:
            raise ValueError('BIOS video mode disagrees with the selected DOS grid')
    if backend == 'rust-dos':
        # DOSBox-X snaps text hits to the character origin and reports even
        # X in mode 13h. With the default Rust-DOS driver, the first sample
        # of the cell produces that position. Custom mouse ranges can differ.
        px, py = x * cell['width'], y * cell['height']
    return px, py, cell


def validate_probe_cells(cell_grid, points, *, allow_references=False):
    """Check literal coordinates before any reads, including saved script preflight."""
    validate_cell(cell_grid, 0, 0)
    if allow_references and isinstance(points, str) and points.startswith('$'):
        return
    if not isinstance(points, list) or len(points) > 4096:
        raise ValueError('Probe requires a list of at most 4096 cells')
    for point in points:
        if allow_references and isinstance(point, str) and point.startswith('$'):
            continue
        if not isinstance(point, (list, tuple)) or len(point) != 2:
            raise ValueError('Invalid probe cell')
        validate_cell(cell_grid, *point, allow_references=allow_references)


def probe_centers(cell_grid, points, metadata):
    """Resolve even an empty request against the dimensions of this frame."""
    if not points:
        cell_center(cell_grid, 0, 0, metadata)
    return [list(cell_center(cell_grid, x, y, metadata)[:2]) for x, y in points]


def describe_probe_cells(result, cell_grid, points):
    """Keep the raw sample and its native coordinates alongside the requested cell."""
    samples = [dict(sample, cell=list(point), rgb6=[v >> 2 for v in sample['rgb']])
               for point, sample in zip(points, result['samples'], strict=True)]
    return dict(result, cell_grid=list(cell_grid), samples=samples)


def coordinate_grid(data, *, step=32, target=None):
    validate_step(step)
    with Image.open(io.BytesIO(data)) as source:
        width,height=source.size
        if not 1 <= width <= 4096 or not 1 <= height <= 4096:
            raise ValueError('Grid source dimensions must be in 1..4096 pixels')
        image=source.convert('RGBA')
    if target is not None and (not isinstance(target,(list,tuple)) or len(target)!=2
            or any(type(value) is not int for value in target)
            or not 0<=target[0]<width or not 0<=target[1]<height):
        raise ValueError('Grid target must be [x,y] inside the native screenshot')
    overlay=Image.new('RGBA',image.size)
    draw=ImageDraw.Draw(overlay)
    xs=list(range(0,width,step));ys=list(range(0,height,step))
    label_step=step*max(1,(32+step-1)//step)
    for x in xs:
        major=x%label_step==0
        if major:draw.line((x,0,x,height-1),fill=(0,0,0,100),width=3)
        draw.line((x,0,x,height-1),fill=(90,240,255,160 if major else 65),width=1)
    for y in ys:
        major=y%label_step==0
        if major:draw.line((0,y,width-1,y),fill=(0,0,0,100),width=3)
        draw.line((0,y,width-1,y),fill=(90,240,255,160 if major else 65),width=1)
    font=ImageFont.load_default(size=10)

    def label(x,y,text,colour=(180,255,255,255), *, beside_target=False):
        box=draw.textbbox((0,0),text,font=font)
        w,h=box[2]-box[0],box[3]-box[1]
        if beside_target:
            # Leave the seven-pixel arms clear. A label that would fall
            # off the image goes to the other side of the target.
            x += 9 if x+9+w+3 <= width else -(w+3+8)
            y += 8 if y+8+h+3 <= height else -(h+3+7)
        x=max(0,min(x,width-w-3));y=max(0,min(y,height-h-3))
        draw.rectangle((x,y,x+w+2,y+h+2),fill=(0,0,0,225))
        draw.text((x+1-box[0],y+1-box[1]),text,font=font,fill=colour)

    label(2,2,'0,0')
    x_labels=list(range(0,width,label_step));y_labels=list(range(0,height,label_step))
    for x in x_labels[1:]:label(x+2,2,str(x))
    for y in y_labels[1:]:label(2,y+2,str(y))
    if target is not None:
        x,y=target;colour=(255,90,180,255)
        # On tiny images even a reversed label can overlap the mark.
        # Paint the crosshair last so the selected pixel stays visible.
        label(x,y,f'{x},{y}',colour,beside_target=True)
        draw.ellipse((x-4,y-4,x+4,y+4),outline=colour,width=1)
        draw.line((x-7,y,x+7,y),fill=colour,width=1)
        draw.line((x,y-7,x,y+7),fill=colour,width=1)
    result=Image.alpha_composite(image,overlay).convert('RGB')
    stream=io.BytesIO();result.save(stream,format='PNG')
    return stream.getvalue(),dict(coordinate_space='screenshot_pixels',origin=[0,0],
        max_coordinate=[width-1,height-1],step=step,x_lines=xs,y_lines=ys,
        label_step=label_step,x_labels=x_labels,y_labels=y_labels,
        target=list(target) if target is not None else None,
        x_direction='right',y_direction='down',resized=False,
        labels='x across top, y down left; native pixels, no aspect-ratio doubling')
