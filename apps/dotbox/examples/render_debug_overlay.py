"""Render a frozen frame/spec pair without touching a running game.

Use an explicit calibrated viewport and source-bound geometry. Region statuses
are supplied diagnostics, not proof that an action is available or a route safe.
"""
import argparse
import json
from pathlib import Path

from dotbox.debug_overlay import MAX_PNG_BYTES, render_debug_overlay


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--frame', type=Path, required=True, help='Original native PNG')
    parser.add_argument('--spec', type=Path, required=True, help='dotbox-debug-overlay-1 or -2 JSON')
    parser.add_argument('--output', type=Path, required=True, help='New private output directory')
    args = parser.parse_args()
    with args.frame.open('rb') as stream:
        png = stream.read(MAX_PNG_BYTES + 1)
    with args.spec.open('rb') as stream:
        raw = stream.read(1048577)
    if len(raw) > 1048576:
        parser.error('Specification exceeds one MiB')
    result = render_debug_overlay(png, json.loads(raw))
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / 'overlay.png').write_bytes(result['png'])
    (args.output / 'overlay.json').write_text(json.dumps(result['metadata'], indent=2) + '\n')
    print(args.output / 'overlay.png')


if __name__ == '__main__':
    main()
