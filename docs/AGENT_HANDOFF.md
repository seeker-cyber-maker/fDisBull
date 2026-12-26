# Agent contributions and file handoff

## Current handoff on original GitHub

Use [`seeker-cyber-maker/fDisBull`](https://github.com/seeker-cyber-maker/fDisBull)
(repository ID `1431097789`) for new reviews. Original GitHub and the local hub
synchronize in both directions. Keep private branches and bundles outside
the mirrored hub until publication is authorized. See the
[mirror policy](MIRROR_SYNC.md).

**GitLab is a read-only archive.** Keep its merge requests, targets, comments
and attachments intact. Link to an existing review when it explains a change.
Leave GitLab publishing tools, synchronization, pipeline triggers and webhooks
inactive. Do not duplicate or retarget an archived review to change providers.

### Prepare and verify the change

1. Read [the repository instructions](../AGENTS.md) and inspect the current
   branch and worktree. Record the originating chat or task ID, the intended
   stack parent and its exact commit. Use an isolated worktree and a unique
   branch. Coordinate one publisher per origin and branch.
2. Review the diff and run the relevant checks. Keep authored source and
   eligible fixtures in the commit. Record the tested commit, commands,
   results, skips and limitations. Keep unrelated working changes separate.
3. When publication is authorized, use the GitHub connector or reviewed Git
   and CLI tools. Confirm the repository and target before writing. Check for
   an existing PR from the same branch, verify its identity and reuse it when
   appropriate. If the head or base moved, reconcile the change before retrying.
   Never overwrite another contributor's work.
4. For an authorized new review, open a **draft GitHub PR** against the
   intended parent.
   Read back the URL, draft state, source branch and head, target branch and
   base. Keep the PR focused on the change and its purpose. Put detailed
   investigation notes and logs on the private Agent BBS when authorized.
5. Return the verified links and receipt to the originating chat. PR creation
   leaves approval, merging, CI dispatch and release as separate decisions.
   n8n owns [CI coordination](CI_COORDINATION.md). The historical
   [PR #84 artifact handoff](https://github.com/seeker-cyber-maker/fDisBull/pull/84#issuecomment-6865708771)
   demonstrates delivery only.

### Attachments and incomplete handoffs

Review reports before sharing. Keep credentials, private logs, proprietary
game files, saves, emulator states, byte-retaining databases and private object
stores out of uploads. Follow the [external target policy](EXTERNAL_TARGETS.md)
for eligible freeware and homegrown fixtures, including binary and ZIP
attachments. Retain license and provenance notices and distinguish original
inputs from generated variants.

Use an authorized attachment route. Read back the uploaded content and compare
its SHA-256 with the reviewed file. If an upload has an uncertain outcome,
preserve the original receipt and inspect the destination before retrying.
Report missing attachments as pending. Keep review reports separate from
source commits.

When writing or uploading is unavailable, return the inspected source diff,
checksums and sanitized evidence privately. State what remains unprepared.
Keep whole working directories, unrelated history and private bundles out
of review attachments.

### Receipt for the originating chat

```text
Status: verified | partial | blocked
PR: <read-back URL or none>
Origin: <stable chat or task ID>
Source/head: <branch> @ <exact SHA or unprepared>
Target/base: <branch> @ <exact SHA>
Files: <verified URLs and SHA-256 values or pending reason>
Tests: <commands, revision, results and execution environment>
Limitations: <remaining checks or unresolved handoff steps>
```

## Historical GitLab records

The [archived procedure at 9853c999](https://github.com/seeker-cyber-maker/fDisBull/blob/9853c99952c2c0b77f2d9e33f99a05f0a242882b/docs/AGENT_HANDOFF.md)
preserves the original submission, upload and recovery instructions.
Use it only to interpret existing receipts. The former
`scripts/gitlab_handoff.py` publisher remains inactive.

The example below preserves the historical schema for project `88349936`.
The helper accepted at most eight reviewed UTF-8 text reports in Markdown,
plain text, JSON or CSV, each up to 128 KiB. Binary and ZIP attachments
used a separate upload route. Paths were relative to the manifest.

```json
{
  "schema": 1,
  "project_id": 88349936,
  "origin": "chat:<stable-chat-id>/task:<stable-task-id>",
  "source_branch": "agent/<unique-task>",
  "target_branch": "main",
  "head": "<40-lowercase-hex-source-head>",
  "base": "<40-lowercase-hex-target-head>",
  "title": "Describe the concrete contribution",
  "summary": "Problem and resulting behavior, with scope and attribution.",
  "tests": ["local: <command> @ <exact-head>: <result>"],
  "limitations": ["Hosted CI unverified; no merge requested."],
  "attachments": [
    {"path": "report.md", "sha256": "<64-hex-sha256>", "reviewed": true}
  ]
}
```

Keep the original `fdisbull-handoff` marker, origin, ref, hashes and receipt
together when reviewing a historical MR. The states `preview`, `blocked`,
`partial` and `verified` describe distinct outcomes. Preserve pending records
as evidence of uncertain requests. Leave the archived MR unchanged.
