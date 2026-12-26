# Harness²-inspired QA feedback and optional Salty notes

Opt-in, offline fdisbull.agent_friction: strict bounded friction-report schema, classification and scope triage, human choice, independent QA receipt gate, and Python -m CLI. It never edits the tool, weakens tests, dispatches agents or automatically merges.

Salty evaluation: allow candid subjective tester text, but DO NOT substitute sentiment or hostility scores for reproducible feature friction. Objective records include the failing command, expected and observed behavior, version, reproduction, costs, and evidence. Keep proprietary assets and private transcripts out of public MRs.

Human choices: go_with_it for scoped implementation; do_your_best for bounded workarounds; stop_here for parking that branch. No repeated questions within a recorded scope. Unknown capability status prompts inspection, not invention.

## Historical Castles II evidence

In the 0.34.1 cold QA run, the installed CLI rejected the documented
`fdisbull preflight` command. Check the installed version and command catalog
before classifying a missing command as a missing capability.

The [sanitized 0.34.1 receipt](evidence/castles2-original-qa-20261110/receipt.json)
records original game menu and save/load observations, including one load in a
fresh process. Static analysis exhausted its budget and the host forced shutdown.
This historical record establishes neither recovered UIL nor recompilation.

For current triage and scope choices, see the
[friction workflow](../src/fdisbull/skills/fdisbull-investigate/references/friction-to-feature.md).
Keep existing authorization in force and obtain a decision for new scope.

Promotions require independent QA assertions of reproduction, regression pass, and successful continuation of the blocked task, with evidence. The system itself does not validate the QA agent's honesty or run a formal proof. Later: persist reports in project DB, deduplicate fingerprints, reproduce cold agent A/B and develop a permission ledger.
