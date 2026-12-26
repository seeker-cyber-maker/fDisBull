# Bounded WAD media recovery

The recovered authored readers support Doom IWAD/PWAD directories, retained
lump occurrences, linked maps and bounded palette, image, texture, sound and
music decoding. This is format recovery, not a claim of native rendering or
whole-game equivalence. Inputs and extracted bytes remain private.

`media-modules` advertises `doom-wad`. `media-inspect --adapter doom-wad` provides
a bounded first inventory page; `media-extract --adapter doom-wad --member all`
exports into a new private directory. The Python API
`fdisbull.wad_media.inspect_wad_media` accepts `start`, `limit` and an explicit
`base_wad`; `extract_wad_media` accepts `wad_mode` (`raw`, `decoded`, `both`),
`palette`, output budget and an optional base. Duplicate names remain separate:
use `lump:N` when `name:NAME` is ambiguous. Unsupported decodes keep raw records
and explicit errors; no source is rewritten.

Recovered source provenance: `73ec8dfc`. The adaptation is checked with authored
lumps and existing structural fixtures. Historical game/corpus observations in
adjacent recovery documents are retained as historical reports and do not
qualify the current release or caller inputs.

The [installed guide](../src/fdisbull/skills/fdisbull-investigate/references/wad-media.md)
covers the command line and the output layout. The technical notes below
retain the original adapter's format references and describe the public entry
points in this revision.

## Design

`wad_archive.py` is the shared immutable directory reader used by structural
map discovery and media extraction. `wad_codecs.py` owns bounded pure resource
transformations. `wad_media.py` joins dependencies, produces paged inventory and
exports into the existing private-output policy. `media.py`, the CLI, capability
catalog and format registry expose the adapter without requiring an FDB.

A direct Python request can inspect selected directory entries before export.

```python
from fdisbull.media import inspect_media, extract_media
report = inspect_media('/private/DOOM.WAD', adapter='doom-wad', limit=12)
receipt = extract_media('/private/DOOM.WAD', '/private/exports/new-doom',
                        adapter='doom-wad', member='all')
```

The JSON `media-inspect` / `media-extract` methods accept the same named fields.
`base_wad`, `palette`, `wad_mode`, `start` and `limit` are explicitly WAD-specific;
other adapters reject nondefault use of them. Existing non-WAD output limits are
unchanged. The generic media API and CLI default to a 64 MiB output budget.
The direct Python function `extract_wad_media` defaults to 256 MiB. The maximum
WAD budget is 512 MiB. The CLI uses `--max-payload-bytes` to set it.
File identification checks the directory extent. It validates individual lump
extents for directories up to 64 KiB and otherwise reports
`directory_checked=false`. Use the media reader to validate a larger directory.

The extractor never uses lump names as path components. Directory index is the
stable local identity; sanitised labels are decorative. It retains exact name
bytes, offsets, sizes and hashes, including aliases and repeated names. Optional
base/primary dependency lookup is explicit and last-match, not a title heuristic.
Texture-definition order is retained; no merged game or mod loading behavior is
claimed beyond the documented resource dependency lookup.

## Transformations and fidelity boundaries

Graphics are exported at stored pixel dimensions, without aspect correction,
gamma, lighting or player-color translation. Index and opacity planes allow
those operations later. PNG is RGBA because a single transparent palette index
would lose opaque instances of that same index. Patch header origins are
metadata; texture placement uses the texture definition's signed coordinates.
Later opaque patch pixels replace earlier ones; holes reveal previous layers.

PLAYPAL exports all 768-byte banks; COLORMAP exports 256-entry index maps.
Sprites retain the 29 classic frame slots A through ] (including [, \ and ]),
rotation and mirror metadata, but no invented frame duration.
Classic flat rasters are exactly 64 by 64 bytes inside the flat namespace.
All texture definitions remain available as JSON; only the effective TEXTURE1/2
lumps in the primary input are composed. A base WAD supplies dependencies but
is not exported wholesale. A map-only PWAD does not silently acquire exports
of every unrelated base-WAD texture.

DMX format 3 exports all declared unsigned eight-bit mono samples in `.wav`.
A separate `.dmx-playback.wav`, when the length exceeds 48, excludes the first
and last 16 declared samples following the inspected Chocolate Doom compatibility
policy. Raw lump and complete sample WAV stay authoritative for stored data.
No resampling, volume normalisation, pitch shift or filter is applied. This
separately labelled derivative is not a new native-DOS/physical-audio proof.

PC-speaker format 0 exports its entire declared tone-code sequence and a nominal
140 Hz tick reference. It is not rendered through a guessed frequency formula.
GENMIDI yields 175 fixed records, their two voice parameter sets and optional
names; this is not a synthesizer or a generated SoundFont. DMXGUS/DMXGUSC text
is preserved, not interpreted as permission to fetch external instrument files.

MUS events retain original channel, offset and absolute ticks. MIDI uses type 0,
70 pulses/quarter and an explicit 500000 microsecond tempo, giving 140 ticks/s.
MUS channel 15 maps to MIDI percussion 9; other channels map injectively around
that reservation. Note velocity persists per MUS channel. Bend values expand
by 64. Controller values over 127 are explicitly reported and clamped for valid
MIDI, while original raw bytes stay preserved. No extra all-notes-off events,
looping, synthesis, instrument substitutions or original-sound parity are claimed.
MIDI pass-through validates chunk extents, not every event in arbitrary input.

Map exports preserve all fixed-record values and reference errors. Unknown
BSP reachability, BLOCKMAP/REJECT meaning, dynamic actors, trigger semantics and
runtime clearance are not certified. Hexen/UDMF indicators are refused at the
map-decoding boundary while the underlying lumps remain extractable.
ENDOOM exports 80x25 characters/attributes with safe Unicode CP437 glyphs rather
than emitting terminal escape codes. No system or original font file is emitted.

## Qualification scope

Use authored fixtures to verify duplicate names, malformed extents, dependency
selection, output limits and rollback. The checks below compare exported data
with source bytes. Real game playback and native audio remain unqualified.

## Primary references consulted

The implementation was authored for this tool after source-assisted format
review. No upstream C functions are vendored. This is not a clean-room claim;
retain the project's existing license/provenance review before public release.
The following URLs were read on 2026-11-08. Network access in the build container
could not pin/fetch a Git object; URLs name the consulted branch, not an invented
commit.

1. id Software, `linuxdoom-1.10/w_wad.c` and `w_wad.h`: directory and last-name lookup.
   https://github.com/id-Software/DOOM/blob/master/linuxdoom-1.10/w_wad.c
2. id Software, `linuxdoom-1.10/r_defs.h` and `r_data.c`: patch posts, PNAMES,
   TEXTURE1/2 placement, order and clipping.
   https://github.com/id-Software/DOOM/blob/master/linuxdoom-1.10/r_data.c
3. id Software, `linuxdoom-1.10/doomdata.h`: classic fixed-record map layouts.
   https://github.com/id-Software/DOOM/blob/master/linuxdoom-1.10/doomdata.h
4. Chocolate Doom, `src/i_sdlsound.c`: DMX sample envelope and separate edge-trim policy.
   https://github.com/chocolate-doom/chocolate-doom/blob/master/src/i_sdlsound.c
5. Chocolate Doom, `src/mus2mid.c`: MUS event kinds, controller mapping, timing and channel reservation.
   https://github.com/chocolate-doom/chocolate-doom/blob/master/src/mus2mid.c
6. Chocolate Doom, `src/i_pcsound.c` and `src/i_oplmusic.c`: PC-speaker sequence and GENMIDI layouts.
   https://github.com/chocolate-doom/chocolate-doom/blob/master/src/i_pcsound.c
   https://github.com/chocolate-doom/chocolate-doom/blob/master/src/i_oplmusic.c

8. id Software, `r_things.c`: 29 sprite frame slots, rotation and mirrored-view naming.
   https://github.com/id-Software/DOOM/blob/master/linuxdoom-1.10/r_things.c

## Reproduce independent export checks

The source-only verifier uses separately implemented post and MUS walks plus
NumPy/Pillow/wave/mido readback, without importing the production WAD codecs:

```sh
python scripts/verify_wad_media.py --source /private/DOOM.WAD \
  --extracted /private/exports/new-doom --receipt /private/new-verification.json
```

Install NumPy and mido for this optional verification script; the production
adapter needs neither. The script expects the admitted complete classic exports
with their raw copies and palettes, not arbitrary malformed corpus input. The
receipt is newly created and never overwrites an earlier file. Reusing the same
published formats is not independent proof of the format specification itself.
