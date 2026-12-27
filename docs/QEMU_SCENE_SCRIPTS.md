# Saved QEMU DOS scene routes

Use a stopped, owned QEMU DOS process with the virtual clock. Save a
`fdisbull-script-1` with `backend` set to `qemu-dos`. The eight operations
below are script steps. They do not extend the macro vocabulary.

## Text and workflow

Start with the [version 2 workflow](PROGRESSIVE_SCENES.md#native-qemu-dos-process)
and [version 2 text projection](TEXT_PROJECTION.md#qemu-dos-process). Establish
the declared witnessed RAM bindings in the live session. Use a stable private
resource directory outside the checkout and outside the paths used for script
outputs. The route stores the path. Treat the project and route as private.

The example also works for a version 1 projection and version 1 workflow
using a [positioned click](QEMU_WORKFLOW_GATES.md#positioned-workflow-clicks).
Place the pointer on the object before running the script or include
`position_cursor=True` in the shared `selection` below for a version 1
workflow. Both steps must use the same literal Boolean. Preflight checks
the current driver, visible target, movement budget and retained raster
before the first script effect. The click performs fresh checks at dispatch.

This example assumes the first visible public object is the intended target.
Assert its label before acting. Replace `revision` with the exact projection ID,
`root` with the resource path and the label and verb with your authored terms.

```python
selection = dict(projection=revision, resource_root=str(root))
script = {
    "format": "fdisbull-script-1", "backend": "qemu-dos",
    "steps": [
        {"op": "text-observe", **selection, "as": "view"},
        {"op": "assert", "value": "$view.objects.0.label", "equals": "door"},
        {"op": "text-act", **selection, "request": {
            "verb": "open", "target": "$view.objects.0.id", "item": None,
            "context_token": "$view.context.token"
        }}
    ]
}
saved = project.debug_save_script("door.json", script)
report = session.script(script_id=saved["script_id"], timeout_ms=10000)
```

Use `debug-script` for JSON dispatch. `text-act` must refer to one earlier
`text-observe` alias with the same projection and literal resource path.
Target and optional item each use `$view.objects.N.id` or
`$view.inventory.N.id` with a zero-based index. An intervening action or
policy change can invalidate the token. The script never refreshes it for you.

For investigator details, use `workflow-observe` with a literal workflow
revision, `resource_root`, optional action name and optional `research_context`.
`workflow-act` requires an explicit action name. Both observation routes
also support version 1 under the owned retained-frame contract. Preflight
matches the visible object and optional item by index. A second object
with the same verb cannot authorize a click on the first. Version 1
actions require a ready physical click with a verified landing. An observation
may report a complete mismatch. Assert the expected status before acting.

## Text after a checkpoint

A full DOS process restore retires the previous runtime bindings and opaque
text IDs even if the run ID and visible board are unchanged. Check the
`load-state` result's `source_binding_restored` field before using its
process mapping. Explicitly bind each required RAM region again with its
identity witness and provenance. Use a new `text-observe` alias for the
token, target and any inventory item. Pairing a fresh token with an old
target cannot dispatch input.

The opt-in ATTT [checkpoint test](../tests/test_qemu_scene_script_checkpoint_game_native.py)
saves after two moves, finishes the round, then reopens the project for a
second run. It checks the stale request at the same board after a scripted
restore and compares subsequent moves, winning text and guest exit. The
project retains the checkpoint, script reports and separate workflow
receipts. Use the action's capture epoch alongside its run ID to distinguish
the two owners in the restored run.

## Frame and map operations

* `scene-navigation` takes the exact scene-1 revision, a literal point and
  optional footprint. Both clear and blocked are known results. Unknown
  navigation terminates the script. Assert `classification` when needed.
* `scene-click` takes a scene-1 revision, object, `delivery="observed-int33"`,
  and the current retained `session_id`, `mode_id` and `frame_id`. A stale
  selection fails. The default requires the cursor already at the target.
  Explicit `position_cursor=true` permits calibrated movement within the
  scene's guest budget and 32-packet limit. Each motion is rechecked before
  a press. With motion enabled, `handle_popups=true` permits one uniquely matched
  [popup click](QEMU_SCENE_INTERACTION.md#dismiss-one-declared-popup-before-the-target).
  The script checks both paths before its first effect. Compact click
  evidence is refused.
* `spatial-action` requires physical mode, the exact map revision and a
  literal spatial definition with one matching scene-3 keyboard press.
* `assisted-travel` requires assisted mode without fair play. Its literal
  within-room plan permits one checked RAM edit using a live binding.
  This is assistance. A readback does not establish a guest outcome.
  Scripts using either spatial operation must use literal policy changes.

## Failure and evidence

The dispatcher preflights the expanded route before the first guest effect.
Use literal parameters except for the text identifiers above. Live checks
still run at dispatch. Nested calls inherit the script deadline and retain
their own shorter caps. `workflow-act`, `scene-click`, `spatial-action` and
`assisted-travel` accept literal `timeout_ms` values in 1 through 60000.

Inspect the report's `ok`, `completed_steps`, failed step and artifact.
A rejected text action, incomplete result or first competing stop ends the
route. A private workflow receipt can contain a partial input or native stop
when the text reply exposes only an incomplete outcome. Inspect
`project.debug_workflow_receipts(workflow_revision)` and the owned input state
before continuing. A click can stop during motion or with a held button.
An assisted write may already have committed. No implicit retry, continuation
through a stop or rollback is provided. A reporting failure can carry a
`script_result` prefix even when the artifact was unavailable.

In a script containing one of these eight operations, an explicit
`clock-advance` must finish on an ordinary timer stop. A fired timer alongside
a breakpoint, hook, signal or conflicting boundary ends the route with the
original stop. Standalone timing scripts keep their inspection semantics.

If recording a spatial action fails, inspect `result` and, when a separate
lower-level result exists, `spatial_result` on the failed step or direct JSON
error. Check `inputs` and `writes` before continuing. A missing event after
possible input or a write quarantines that owner. Controller cancellation
propagates with the script prefix and does not attempt a second publication.
