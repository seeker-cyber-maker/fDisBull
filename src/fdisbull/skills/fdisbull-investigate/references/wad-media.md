# Classic WAD media: preserve first, decode second

Use `media-modules` to confirm `doom-wad` is installed. This adapter handles
classic little-endian IWAD/PWAD containers; it does not execute a game, download
assets, extract installers, emulate DMX/OPL, or reconstruct gameplay.

```text
fdisbull media-inspect /private/DOOM.WAD --adapter doom-wad --limit 12
fdisbull media-inspect /private/DOOM.WAD --adapter doom-wad --start 12 --limit 12
fdisbull media-extract /private/DOOM.WAD /private/exports/new-doom --adapter doom-wad --member all
fdisbull media-extract /private/DOOM.WAD /private/exports/new-title --adapter doom-wad --member name:TITLEPIC
fdisbull media-extract /private/addon.wad /private/exports/new-addon --adapter doom-wad --base-wad /private/DOOM.WAD --member all
```

The output's **parent must exist, be owned by the caller with mode 0700, and
be outside Git/worktrees**. The destination must be new. Do not put extracted
game assets, generated PNG/WAV/MIDI files, or the asset manifest in public Git.

`--member all` selects every primary directory occurrence, including duplicate
names and empty markers. Use `lump:N` for exact selection; `name:NAME` refuses
ambiguity instead of silently selecting a duplicate. An optional `--base-wad`
supplies palette/PNAMES/patch dependencies only. It is not silently exported or
promoted into a reconstructed merged game. Global resource lookup is
case-insensitive, last occurrence wins, with primary overriding base.

`--wad-mode both` is the default. `raw` retains original lumps and container
ranges without decoding, and `decoded` omits the raw copy. `--palette N` chooses
a PLAYPAL bank for PNG derivatives. No PLAYPAL means index/opacity planes and an
explicit missing dependency, **not an invented grayscale palette**.

## What comes out

- `raw/`: one exact lump per directory index, never an unchecked source path.
- `container/`: header, directory and unreferenced gaps. Together with every raw
  lump and the manifest offsets these permit byte-exact source reconstruction.
- `images/`: RGBA PNG plus exact row-major index and 0/255 opacity planes. Signed
  patch origins stay in the manifest. Index 255 is an ordinary opaque color when
  it occurs inside a post; transparency comes from absent posts.
- `textures/`: classic TEXTURE1/2 definitions and effective composites, with
  resolved PNAMES/patch dependencies, clipping and original patch order.
- `palettes/` and `tables/`: all palette banks, colormap index mappings and names.
- `audio/`: PCM8 mono WAV at the declared rate, a separately labelled DMX-style
  edge-trim derivative, PC-speaker tone-code JSON, GENMIDI OPL parameters, and
  exact DMXGUS text. The first WAV retains all declared sample bytes.
- `music/`: MUS event JSON and standard MIDI. Existing MIDI is preserved. MIDI
  is a score, not a recording of the original sound card. No music MP3 synthesis.
- `maps/`: all ten classic map members, full fixed-record projections and
  selected reference checks. REJECT/BLOCKMAP bytes stay raw. No collision or
  playable-scene claim.
- `text/`: ENDOOM CP437 characters plus color/blink attributes; no original font
  or timed screen reproduction.
- `sprite-views.json`: conventional frame/rotation/mirror associations only.
  Timing, actor states, switches and animation tables may live in executable
  code. Do not invent them from filename ordering.

The compact reply identifies the full `wad-manifest.json`. Its `complete` means
export completed, not universal decode coverage. Inspect `decode_failure_count`,
`missing_dependency_count`, `opaque_lumps` and per-member status separately.
Unknown lumps and demos remain raw; known malformed resources retain their raw
bytes and a decode error. Invalid container extents, budget exhaustion and I/O
failures abort and remove only the newly created destination.

## Limits and next investigation

64 MiB per source, 20,000 directory entries per source, 256 MiB aggregate
repeated-payload work, 64 million decoded pixel-work positions, 50,000 output
files. The CLI and generic media API default to 64 MiB. The direct Python
function `extract_wad_media` defaults to 256 MiB. For a larger export set
`--max-payload-bytes` explicitly, up to 512 MiB. The complete manifest also counts
toward this budget. The global JSON reply budget is a different setting.

Classic absolute patch posts are the automatic profile. Tall-post extensions
are available only in the low-level codec with explicit `tall=True`, not inferred
in the public WAD adapter. WAD2/WAD3, compressed console WADs, PNG/Ogg replacement
lumps, Hexen/UDMF maps and source-port text definitions are not silently decoded
as the classic formats. Bounded raw extraction still preserves unknown payloads.

An extraction result answers **what bytes/resources exist and how supported
resources decode**. To use an image provider, retain palette, origins, opacity
and the surrounding contract. To investigate an unresolved operation, follow
the executable consumers, rather than equating a texture name with door behavior.
