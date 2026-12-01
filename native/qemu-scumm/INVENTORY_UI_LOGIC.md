# Hidden inventory redraw semantics

`inventory_ui_logic.{h,c}` is an isolated source-backed helper over the shared
`ObjectInventoryHeadlessUI` sidecar. It does not draw pixels or build text.
Only the v0-v2 Classic hidden-interface path can complete; active inventory or
sentence rendering returns a typed pending result without mutating UI state.

The source order is preserved:

1. `runInventoryScript` enters `redrawV2Inventory`, which sets the mouse-over
   box to `-1` before checking whether inventory UI is active. Hidden inventory
   therefore completes with that hover reset.
2. `runInventoryScriptEx` also enters the redraw. Version 0 does not call
   `drawSentence`.
3. Versions 1 and 2 call `drawSentence`. It reads VAR 26 and calls
   `getVerbSlot(VAR_SENTENCE_VERB, 0)` before checking the sentence-interface
   bit. If sentence UI is hidden, the call returns with no text/render effects.
   If it is visible, the helper returns pending after recording the lookup.

The slot search uses the existing `ScummRuntime.verbs` state and pinned
`_numVerbs=100` bound. It compares the full signed 32-bit VAR 26 value against
the verb ID; it does not narrow the value. The variable pointer and count are
explicit so the full-mode caller can pass authoritative `ScummFullState.vars`.

Stage/apply is synchronous and generation-bound. Apply rechecks the profile,
user state, VAR 26, matching verb slot, and sidecar epoch/generation before it
changes the shared hover value. It does not change `ScummRuntime.ui_revision`
or claim that inventory or sentence text was rendered.

Pinned references at
`verification/object-verification/reference/`:
`script_v2.cpp:1698-1705` (redraw and Ex call order), `verbs.cpp:423-455`
(hover reset before hidden-inventory return), `string.cpp:851-860` (VAR 26 and
slot lookup before hidden-sentence return), `verbs.cpp:1266-1273`
(slot search), `vars.cpp:147` (VAR 26), and `resource_v4.cpp:221-228`
(`_numVerbs=100` from MAXS).

Run the strict C11 sanitizer fixture with:

```sh
python3 -m pytest -q native/qemu-scumm/test_inventory_ui_logic_build.py
```
