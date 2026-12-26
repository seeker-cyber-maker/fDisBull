# Frozen spatial debug overlays

Use `dotbox.debug_overlay.render_debug_overlay(png, spec)` to render diagnostics
on a previously captured PNG. The caller supplies the frame bytes, its SHA-256,
the logical width and height, a calibrated native viewport, regions and evidence.
The result contains a new PNG and JSON-compatible metadata with the source and
output digests, a copy of the evidence, and the projected bounds and mask hashes
for each region. A legend appears below the frame.

Here is an authored specification for a 100-by-80 logical image projected onto
a 200-by-160 viewport. Replace the digest with the hash of the input PNG and
supply the coordinates established for that capture.

```json
{
  "format": "dotbox-debug-overlay-2",
  "source_sha256": "<lowercase SHA-256 of the input PNG>",
  "source_size": [100, 80],
  "viewport": [0, 0, 200, 160],
  "regions": [{
    "id": "door",
    "label": "Door approach",
    "area": {"rect": [20, 20, 40, 30]},
    "meaning": "must-in",
    "status": "unknown",
    "support": "source"
  }],
  "evidence": {"frame_id": 1}
}
```

Rectangles and viewport bounds use exclusive right and bottom edges. A region
can also use polygons, row runs or boolean combinations from DotBox's spatial
map. The renderer projects mask cells into the viewport with nearest-neighbor
resizing. Each image can contain up to 1,048,576 pixels and each specification
can include up to 32 regions.

In version 2, the color and pattern describe the region's meaning. A separate
badge and legend show its supplied status (`pass`, `fail` or `unknown`).

| Meaning | Region appearance | Badge |
| --- | --- | --- |
| `must-in` | Cyan with inward arrows | IN, OK / NO / ? |
| `must-out` | Violet, hatched with outward arrows | OUT, OK / NO / ? |
| `blocked` | Gray crosshatch | X, ON / OFF / ? |
| `hazard` | Amber sparse hatch | !, ON / OFF / ? |
| `danger` | Red dense hatch | !, ON / OFF / ? |
| `transition` | Blue outline | ->, ON / OFF / ? |
| `visual` | White outline | V, SEEN / ABSENT / ? |
| `unknown` | Dashed gray outline | ?, ON / OFF / ? |

For `must-out`, supply the excluded positive region as the paint area.
A `candidate` has a dashed boundary. The legend retains the caller's
`candidate`, `source` or `observed` support label. Use `hazard` for a
suspected danger. The renderer accepts `danger` with source or observed support.

In version 1 (`dotbox-debug-overlay-1`), replace `meaning` and `support`
with a `role` of `visual`, `activation` or `hazard`. Its green, red and amber
paints show predicate status. Both versions display caller-supplied observations
and leave action availability unknown.

From a checkout with DotBox installed, render a prepared PNG and specification
into a new directory. Keep captured game frames and derived output private.

```sh
python examples/render_debug_overlay.py --frame capture.png --spec overlay.json --output rendered
```

The example writes `rendered/overlay.png` and `rendered/overlay.json`.
From an installed wheel, `dotbox kit-export --directory kit` writes the same
example to `kit/examples/render_debug_overlay.py`. In Python, `result["png"]`
and `result["metadata"]` provide both outputs in memory.
