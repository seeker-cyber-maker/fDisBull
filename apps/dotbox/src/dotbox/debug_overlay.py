"""Render frozen spatial diagnostics over a separately preserved native frame.

The viewport is supplied evidence, never inferred from screenshot dimensions.
Version 1 colors describe predicate results. Version 2 separates stable semantic
colors from condition-status badges. Neither establishes action availability.
This module performs no file, network, emulator or other live-runtime I/O.
"""

from copy import deepcopy
import hashlib
import io
import json
import math
import re

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, UnidentifiedImageError

from .spatial_map import _mask


FORMAT = "dotbox-debug-overlay-1"
SEMANTIC_FORMAT = "dotbox-debug-overlay-2"
MAX_PIXELS = 1048576
MAX_PNG_BYTES = 16 * 1024 * 1024
COLORS = {"pass": (40, 215, 120), "fail": (255, 64, 64), "unknown": (255, 191, 64)}
DISCLOSURE = "Spatial diagnostics only; action availability unknown"
SEMANTICS = {
    # color, symbol, role, pattern
    "visual": ((255, 255, 255), "V", "visual", "none"),
    "blocked": ((184, 190, 200), "X", "terrain", "crosshatch"),
    "danger": ((255, 71, 87), "!", "hazard", "dense-hatch"),
    "hazard": ((255, 191, 64), "!", "hazard", "sparse-hatch"),
    "must-in": ((0, 212, 255), "IN", "activation", "none"),
    "must-out": ((211, 140, 255), "OUT", "activation", "diagonal-hatch"),
    "transition": ((76, 141, 255), "->", "transition", "none"),
    "unknown": ((155, 163, 175), "?", "unknown", "none"),
}


def _integer(value, low, high, label):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{label} must be an integer in {low}..{high}")
    return value


def _text(value, limit, label):
    if (not isinstance(value, str) or not value.strip() or len(value) > limit
            or not value.isascii() or not value.isprintable()):
        raise ValueError(f"{label} must contain 1..{limit} printable ASCII characters")
    return value


def _dimensions(value, label):
    if not isinstance(value, list) or len(value) != 2:
        raise ValueError(f"{label} requires [width,height]")
    width, height = [_integer(n, 1, 4096, label) for n in value]
    if width * height > MAX_PIXELS:
        raise ValueError(f"{label} exceeds one million pixels")
    return width, height


def _evidence(value):
    """Copy bounded JSON evidence without evaluating or interpreting its IDs."""
    if not isinstance(value, dict):
        raise ValueError("evidence must be an object")
    nodes = 0

    def visit(item, depth=0):
        nonlocal nodes
        nodes += 1
        if nodes > 4096 or depth > 8:
            raise ValueError("Evidence exceeds its nesting or item budget")
        if item is None or type(item) in (bool, int):
            return
        if type(item) is float:
            if not math.isfinite(item):
                raise ValueError("Evidence numbers must be finite")
            return
        if isinstance(item, str):
            _text(item, 1024, "Evidence text")
        elif isinstance(item, list):
            for child in item:
                visit(child, depth + 1)
        elif isinstance(item, dict):
            for key, child in item.items():
                _text(key, 128, "Evidence key")
                visit(child, depth + 1)
        else:
            raise ValueError("Evidence must contain JSON values")

    visit(value)
    try:
        encoded = json.dumps(value, allow_nan=False, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError, OverflowError) as error:
        raise ValueError("Invalid JSON evidence") from error
    if len(encoded.encode("utf-8")) > 65536:
        raise ValueError("Evidence exceeds 64 KiB")
    return deepcopy(value)


def _native_image(png):
    if not isinstance(png, bytes) or not 1 <= len(png) <= MAX_PNG_BYTES:
        raise ValueError("Expected PNG bytes no larger than 16 MiB")
    if not png.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("Expected a PNG frame")
    try:
        with Image.open(io.BytesIO(png)) as image:
            if image.format != "PNG" or getattr(image, "n_frames", 1) != 1:
                raise ValueError("Expected a single PNG frame")
            _dimensions(list(image.size), "Native frame")
            image.verify()
        with Image.open(io.BytesIO(png)) as image:
            return image.convert("RGBA")
    except (OSError, SyntaxError, UnidentifiedImageError, Image.DecompressionBombError) as error:
        raise ValueError("Invalid PNG frame") from error


def _box(mask, origin=(0, 0)):
    bounds = mask.getbbox()
    if bounds is None:
        return None
    x, y = origin
    return [bounds[0] + x, bounds[1] + y, bounds[2] + x, bounds[3] + y]


def _legend(image, rows):
    """Append a bounded legend without moving the native frame's origin."""
    font = ImageFont.load_default()
    width = max(image.width, 320)
    # Fit actual glyph widths; no host font discovery or clipped long labels.
    def wrap(text):
        lines, current = [], ""
        for word in text.split():
            candidate = f"{current} {word}" if current else word
            if current and font.getlength(candidate) > width - 28:
                lines.append(current)
                current = ""
            for char in word if not current else " " + word:
                if current and font.getlength(current + char) > width - 28:
                    lines.append(current)
                    current = ""
                current += char
        if current:
            lines.append(current)
        return lines

    lines = [(None, line) for line in wrap(DISCLOSURE)]
    for row in rows:
        if "meaning" in row:
            caption = f"{row['badge_text']} {row['meaning']} / {row['support']} - {row['label']}"
        else:
            caption = f"{row['number']}. {row['status']} / {row['role']} - {row['label']}"
        lines.extend((row["color_rgb"], line) for line in wrap(caption))
    line_height = 14
    height = 12 + line_height * len(lines)
    # The source and native frame are each <=1 Mi-pixel. The separate legend
    # adds a fixed, bounded number of short rows; never allocate a huge canvas.
    if width * (image.height + height) > 4 * MAX_PIXELS:
        raise ValueError("Derived overlay exceeds its image budget")
    canvas = Image.new("RGBA", (width, image.height + height), (18, 21, 26, 255))
    canvas.paste(image, (0, 0))
    pen = ImageDraw.Draw(canvas)
    pen.line((0, image.height, width - 1, image.height), fill=(100, 110, 120, 255))
    y = image.height + 6
    for color, line in lines:
        if color is not None:
            pen.rectangle((6, y + 2, 13, y + 9), fill=tuple(color) + (255,))
        pen.text((20, y), line, fill=(240, 242, 245, 255), font=font)
        y += line_height
    return canvas, [0, image.height, width, canvas.height]


def _hatch(size, spacing, *, cross=False):
    pattern = Image.new("L", size, 0)
    pen = ImageDraw.Draw(pattern)
    width, height = size
    for start in range(-height, width + height, spacing):
        pen.line((start, 0, start + height, height), fill=255)
        if cross:
            pen.line((start, 0, start - height, height), fill=255)
    return pattern


def _semantic_paint(projected, meaning, support):
    """Return alpha and style; all texture remains inside the supplied mask."""
    color, symbol, role, pattern = SEMANTICS[meaning]
    style = {"semantic_color_rgb": list(color), "stroke": "dashed" if support == "candidate" or meaning == "unknown" else "solid",
             "pattern": pattern, "cue": {"must-in": "inward", "must-out": "outward"}.get(meaning, symbol)}
    fill = {"visual": 0, "must-in": 16, "must-out": 12, "transition": 12,
            "blocked": 24, "danger": 32, "hazard": 16, "unknown": 0}[meaning]
    alpha = projected.point(lambda value: fill if value else 0)
    if pattern != "none":
        spacing = {"crosshatch": 8, "dense-hatch": 4, "sparse-hatch": 12, "diagonal-hatch": 8}[pattern]
        hatch = ImageChops.multiply(projected, _hatch(projected.size, spacing, cross=pattern == "crosshatch"))
        alpha = ImageChops.lighter(alpha, hatch.point(lambda value: 150 if value else 0))
    edge = projected.filter(ImageFilter.FIND_EDGES)
    if support == "candidate" or meaning == "unknown":
        # A checker cuts both horizontal and vertical boundaries into dashes.
        dash = Image.new("L", projected.size, 0)
        pen = ImageDraw.Draw(dash)
        for y in range(0, projected.height, 4):
            for x in range(4 * ((y // 4) % 2), projected.width, 8):
                pen.rectangle((x, y, x + 3, y + 3), fill=255)
        edge = ImageChops.multiply(edge, dash)
    alpha = ImageChops.lighter(alpha, edge)
    bounds = projected.getbbox()
    if bounds is not None and meaning in ("must-in", "must-out"):
        x0, y0, x1, y1 = bounds
        mx, my = (x0 + x1 - 1) // 2, (y0 + y1 - 1) // 2
        cue = Image.new("L", projected.size, 0)
        pen = ImageDraw.Draw(cue)
        for start, inward in [((mx, y0), (0, 1)), ((mx, y1 - 1), (0, -1)),
                              ((x0, my), (1, 0)), ((x1 - 1, my), (-1, 0))]:
            dx, dy = inward
            end = (start[0] + 4 * dx, start[1] + 4 * dy)
            tail, tip = (start, end) if meaning == "must-in" else (end, start)
            vx, vy = (tip[0] - tail[0]) // 4, (tip[1] - tail[1]) // 4
            pen.line((tail, tip), fill=255)
            pen.line((tip[0] - 2 * vx - 2 * vy, tip[1] - 2 * vy + 2 * vx,
                      tip[0], tip[1], tip[0] - 2 * vx + 2 * vy, tip[1] - 2 * vy - 2 * vx), fill=255)
        alpha = ImageChops.lighter(alpha, ImageChops.multiply(projected, cue))
    return color, symbol, role, alpha, style


def _semantic_badges(image, rows, viewport):
    """Small explicit status labels; a hazard is never recolored as safe."""
    pen, font, occupied = ImageDraw.Draw(image), ImageFont.load_default(), []
    left, top, right, bottom = viewport
    for row in rows:
        bounds = row["projected_bbox"]
        row["badge_bbox"] = None
        if bounds is None:
            continue
        text = row["badge_text"]
        width, height = int(font.getlength(text)) + 8, 12
        if width > right - left or height > bottom - top:
            continue  # The complete badge remains in the appended legend.
        x0, y0, x1, y1 = bounds
        candidates = [(x0, y0 - height - 1), (x1 + 1, y0), (x0, y1 + 1), (x0, y0)]
        boxes = [[max(left, min(x, right - width)), max(top, min(y, bottom - height))] for x, y in candidates]
        boxes = [[x, y, x + width, y + height] for x, y in boxes]
        overlap = lambda box: any(max(box[0], other[0]) < min(box[2], other[2]) and
                                  max(box[1], other[1]) < min(box[3], other[3]) for other in occupied)
        box = next((box for box in boxes if not overlap(box)), boxes[0])
        row["badge_overlap"] = overlap(box)
        row["badge_bbox"] = box
        occupied.append(box)
        pen.rectangle((box[0], box[1], box[2] - 1, box[3] - 1), fill=(18, 21, 26, 255))
        pen.line((box[0], box[1], box[0], box[3] - 1), fill=tuple(row["color_rgb"]) + (255,))
        color = COLORS[row["status"]] if row["meaning"] in ("must-in", "must-out") else (
            tuple(row["color_rgb"]) if row["status"] == "pass" else (240, 242, 245))
        pen.text((box[0] + 4, box[1]), text, font=font, fill=color + (255,))


def render_debug_overlay(png: bytes, spec: dict) -> dict:
    """Return derived PNG bytes and evidence metadata for a frozen capture.

    Shape rectangles and the explicit native viewport are half-open. Geometry
    uses DotBox's spatial masks, including exact row runs and boolean operations.
    Logical mask cells are projected by nearest-neighbor resizing into that
    viewport. A supplied status is displayed, not independently established.
    """
    required = {"format", "source_sha256", "source_size", "viewport", "regions", "evidence"}
    if not isinstance(spec, dict) or set(spec) != required or spec.get("format") not in (FORMAT, SEMANTIC_FORMAT):
        raise ValueError("Invalid debug overlay schema")
    semantic = spec["format"] == SEMANTIC_FORMAT
    digest = spec["source_sha256"]
    if not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
        raise ValueError("source_sha256 must be a lowercase SHA-256 digest")
    if not isinstance(png, bytes) or hashlib.sha256(png).hexdigest() != digest:
        raise ValueError("Source PNG hash mismatch")
    logical_width, logical_height = _dimensions(spec["source_size"], "Logical source")
    image = _native_image(png)
    viewport = spec["viewport"]
    if not isinstance(viewport, list) or len(viewport) != 4:
        raise ValueError("viewport requires [left,top,right,bottom]")
    left, top, right, bottom = viewport
    for value in (left, right):
        _integer(value, 0, image.width, "Viewport x")
    for value in (top, bottom):
        _integer(value, 0, image.height, "Viewport y")
    if left >= right or top >= bottom:
        raise ValueError("Viewport must be nonempty and inside the native frame")
    regions = spec["regions"]
    if not isinstance(regions, list) or len(regions) > 32:
        raise ValueError("Expected at most 32 diagnostic regions")
    evidence = _evidence(spec["evidence"])
    try:
        if len(json.dumps(spec, allow_nan=False, separators=(",", ":")).encode()) > 1048576:
            raise ValueError("Overlay specification exceeds one MiB")
    except (TypeError, OverflowError, RecursionError) as error:
        raise ValueError("Overlay specification must be bounded JSON") from error

    seen = set()
    rows = []
    projected_size = (right - left, bottom - top)
    for number, item in enumerate(regions, 1):
        fields = {"id", "label", "area", "status"} | ({"meaning", "support"} if semantic else {"role"})
        if not isinstance(item, dict) or set(item) != fields:
            raise ValueError("Invalid diagnostic region schema")
        identity = _text(item["id"], 64, "Region ID")
        if identity in seen:
            raise ValueError("Region IDs must be unique")
        seen.add(identity)
        label = _text(item["label"], 96, "Region label")
        status = item["status"]
        if not isinstance(status, str) or status not in COLORS:
            raise ValueError("Region status must be pass, fail or unknown")
        if semantic:
            meaning, support = item["meaning"], item["support"]
            if not isinstance(meaning, str) or meaning not in SEMANTICS:
                raise ValueError("Invalid region meaning")
            if not isinstance(support, str) or support not in ("candidate", "source", "observed"):
                raise ValueError("Region support must be candidate, source or observed")
            if meaning == "danger" and support == "candidate":
                raise ValueError("Candidate danger must remain a hazard until supported")
        else:
            role = item["role"]
            if not isinstance(role, str) or role not in ("visual", "activation", "hazard"):
                raise ValueError("Region role must be visual, activation or hazard")
        mask = _mask(item["area"], logical_width, logical_height)
        projected = mask.resize(projected_size, resample=Image.Resampling.NEAREST)
        window = image.crop(tuple(viewport))
        extra = {}
        if semantic:
            color, symbol, role, alpha, style = _semantic_paint(projected, meaning, support)
            marks = (dict(pass_="OK", fail="NO", unknown="?") if meaning in ("must-in", "must-out") else
                     dict(pass_="SEEN", fail="ABSENT", unknown="?") if meaning == "visual" else
                     dict(pass_="ON", fail="OFF", unknown="?"))
            mark = marks["pass_" if status == "pass" else status]
            extra = {"meaning": meaning, "support": support, "symbol": symbol, "style": style,
                     "badge_text": f"{number}:{symbol} [{mark}]"}
        else:
            color = COLORS[status]
            alpha = projected.point(lambda value: 64 if value else 0)
            alpha = ImageChops.lighter(alpha, projected.filter(ImageFilter.FIND_EDGES))
        tint = Image.new("RGBA", projected_size, color + (0,))
        tint.putalpha(alpha)
        image.paste(Image.alpha_composite(window, tint), (left, top))
        rows.append({
            "number": number, "id": identity, "label": label, "role": role, "status": status,
            "color_rgb": list(color), "color_hex": "#%02x%02x%02x" % color,
            "source_mask_sha256": hashlib.sha256(mask.tobytes()).hexdigest(),
            "projected_mask_sha256": hashlib.sha256(projected.tobytes()).hexdigest(),
            "source_bbox": _box(mask), "projected_bbox": _box(projected, (left, top)),
            "action_availability": "unknown",
            **extra,
        })
    if semantic:
        _semantic_badges(image, rows, viewport)
    native_size = list(image.size)
    result, legend_bounds = _legend(image, rows)
    output = io.BytesIO()
    result.save(output, format="PNG")
    derived = output.getvalue()
    metadata = {
        "format": spec["format"], "source_sha256": digest, "sha256": hashlib.sha256(derived).hexdigest(),
        "source_size": [logical_width, logical_height], "viewport": list(viewport),
        "native_frame_size": native_size, "output_size": list(result.size),
        "legend_bbox": legend_bounds, "geometry": "half-open rectangles; inclusive polygon raster",
        "projection": "nearest-neighbor logical mask to explicit native viewport",
        "status_origin": "caller-supplied spatial diagnostic", "regions": rows,
        "evidence": evidence, "action_availability": "unknown", "disclosure": DISCLOSURE,
    }
    if semantic:
        metadata["semantic_origin"] = "Caller-supplied meaning/support; not independently verified"
        metadata["area_basis"] = "Reference paint region; must-out paints the excluded positive zone, not its complement"
    return {"png": derived, "metadata": metadata}
