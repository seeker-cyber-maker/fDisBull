# Local hub and original GitHub mirror service

The optional user LaunchAgent reconciles the local bare hub and original GitHub on a
one-minute schedule. A local push to the hub also writes a wake signal so the
service can start sooner. The hook only drains its input and touches that
signal; it does not run Git, wait for the network, or block a successful push
when the signal cannot be written. The worker runs separately, under a single
local lock. This is a Git service, not a scheduled model or Codex automation.

The worker synchronizes eligible refs only when the destination can advance
without losing history. It holds divergent refs, deletions and other conflicts
for explicit review. It does not update a checked-out worktree, replace history,
resolve a conflict, or trigger CI. The current service excludes GitLab. The first setup establishes a baseline, so pre-existing unequal or
missing refs are not implicitly interpreted as a new deletion. The service can
catch up after an offline period on a later scheduled run; the one-minute
schedule is not a delivery guarantee.

Each push uses an exact expected-destination lease, including an empty expected
value for a new ref. The ancestry check still requires an existing branch to
advance without losing history; the lease rejects an absent or different
destination value at push time. It cannot detect deletion and recreation at
the identical object ID between observations. Before either creation or update, the
worker durably records the intended and observed values. A lost reply or
interruption cannot become a blind recreation or repeated update: an absent,
changed or unconfirmed outcome is held for explicit review. A branch-specific
push failure leaves other eligible refs free to progress. Ordinary conflicts
can resume after their histories are reconciled; deletion and uncertain-create
holds require deliberate review of the retained per-ref state.

## Current provider policy

Use the local hub for durable source branches. The original
`seeker-cyber-maker/fDisBull` is the only active network peer. In the managed
configuration, `gitlab_archive: true` requires that exact GitHub peer. The
GitLab URL, previous cursor and cache remain available for historical reads.
The worker skips GitLab entirely, including initialization and follow-up passes.
Earlier dual-peer installation and acceptance records below are historical.
A fresh install without the managed peer settings defaults to the legacy
configuration. Do not initialize it against the archived project.

The active cache path is `github.cache`. The internal pair schema retains
`gitlab` as the remote-side field name even for GitHub. Inspect the top-level
`peers.github` and `archived_peers` status fields and verify the configured
URL. Existing annotated tag exceptions remain exact and hash-bound.
A local push to the mirrored hub can become public. Keep private branches,
evidence, bundles and originals in isolated repositories outside the hub.

The worker compares a fresh remote advertisement with the object inventory.
It fetches missing tips, checks for ref drift and retains prior tips in its
independent archive. If a command times out, investigate the transport cache
without erasing the prior state or reinitializing tombstones.

## Storage behavior

Reserve-based admission was removed by user direction on 2026-11-14.
Free-space values and legacy storage helper failures do not stop mirroring.
Legacy storage options remain accepted for upgrade compatibility and have no
admission effect. New configurations explicitly record `storage.mode: none`.

Mounted-volume UUIDs, repository identities, global and per-peer locks,
fast-forward ancestry checks, tag preservation and bounded command deadlines
remain enforced. Missing or substituted volumes still stop the worker before
Git operations. Fetch-time automatic maintenance remains disabled. The service
never deletes caches or user files to recover space; actual I/O failures are
reported as errors while preserving reconciliation state for recovery.

## Preview an existing installation

This project uses an existing managed installation. Run
`python3 scripts/install_mirror_sync.py` to preview it without making changes.
The installer checks volume identities, the bare hub, hook, configuration,
worker and LaunchAgent. Compare the preview against the saved installation
record. The following settings are required together.

- `config.gitlab_archive` is the JSON boolean `true`.
- `config.github.url` is exactly
  `https://github.com/seeker-cyber-maker/fDisBull.git`.
- The peer has its own state directory and cache. Retain the reviewed tag
  identities and the separate GitLab history. See the
  [restoration record](GITHUB_RESTORATION.md).

Stop before applying, initializing or loading the service if either setting
is missing or if the installed configuration differs from the recorded hash.
A default first install uses the legacy GitLab profile. It cannot establish
this project's archive policy. For a new Mac or lost configuration, restore
the reviewed configuration and matching manifest from a trusted backup first.
Preserve both existing sets of refs and deletion history. If no such record
exists, keep synchronization disabled pending an explicit topology decision.
Do not regenerate a digest merely to accept unexplained local changes.

For an authorized upgrade of a verified pair, repeat the preview with
`--apply` only after reviewing the output. The installer rechecks under the
worker lock and refuses drift. It keeps the previous
`receive.denyCurrentBranch` value in the manifest and sets it to `refuse`.
It leaves `receive.denyNonFastForwards` unchanged. Runtime files live under
`~/.local/state/fdisbull-mirror`, with the LaunchAgent under
`~/Library/LaunchAgents`. Applying an upgrade does not itself start the
service, fetch refs or push changes.

An existing initialized pair keeps its history. Before any separately
authorized startup, recheck the installed bytes against the installation
manifest and confirm both settings above. A healthy result has only
`peers.github` active and lists `gitlab` in `archived_peers`. Check the
pending actions and live branch identities as well.

## Observe and disable

Inspect `~/.local/state/fdisbull-mirror/status.json` for the worker's latest
receipt, including held refs or errors, and use `launchctl print
"gui/$(id -u)/org.fdisbull.mirror-sync"` for launchd state. Check actual refs on
both sides before treating a sync as complete. A successful wake or an elapsed
minute alone is not proof that a remote update landed.
The latest run ID and timestamp are retained in `refs.json`. Expected external
volume UUIDs are checked on each run; missing or changed mounts stop external
writes and update only the already-existing internal status location. The
transport cache's immutable archive refs retain fetched tips on both sides.

To stop and remove the managed activation, first unload the user job, then
run the installer disable operation using the same path arguments as install:

```sh
launchctl bootout "gui/$(id -u)/org.fdisbull.mirror-sync"
python3 scripts/install_mirror_sync.py --disable
```

Disable checks that the hook and plist still match the installation manifest
and that `receive.denyCurrentBranch` still has the managed value. It removes only matching managed files created by the installer, retains any
identical files that were already present, and restores the saved value. It
refuses for manual review if ownership or configuration changed. Runtime files, status,
manifest, and the external cache are retained. If an earlier apply did not
finish, inspect the manifest and the local hub configuration before manually
recovering; do not delete object storage as a repair step.

## Local activation evidence, 2026-11-11

The user-authorized Mac installation uses a stable worker copy, system Git,
the configured Python interpreter, and the 60-second user LaunchAgent. Initial
cache setup was read-only. The first live sync copied six GitLab-only branches
to the hub and one hub-only branch to GitLab, with no holds or errors.
Commit `9de519c497fd550c7273aab52a71ccb85d82f26d` was then pushed only to the
hub; the service propagated it to GitLab and both endpoints reported 681
matching refs. The hub receive hook changed the wake file without network work
in the push path. Local source checks passed 52 tests plus the separate
concurrent-readback archive witness. No CI was run. These are bounded local
checks; later operation must still be read back from the current status and
actual repository refs.

## Concurrency and storage correction, 2026-11-11

Three isolated regressions first reproduced stale pushes overwriting a
destination deletion, rewind or competing creation. Exact destination leases
and durable update intent now preserve those concurrent results across a fresh
worker run. Additional witnesses cover lost acknowledgments on existing refs,
storage denial before initialization/transfer/publication, invalid capacity
receipts, and locked installation updates.

The final focused source command covered `test_mirror_sync_races.py`,
`test_mirror_sync_storage.py`, `test_mirror_storage_admit.py`,
`test_mirror_sync_service.py`, `test_install_mirror_sync.py` and
`test_sync_mirrors.py`: **72 passed**, with no skips. The real host admission
check refused growth because internal storage was below 20 GB and the separate
hub container was below its destination reserve. That is a storage hold, not
a passing propagation result. Restore capacity before normal synchronization;
the installer can replace the small control payload without reinitializing
the retained reconciliation baseline. No hosted CI was run for this correction.

The historical storage-denial witnesses below describe the former policy;
current tests verify mirroring without capacity admission.
