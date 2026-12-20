# Contributing to fDisBull

Start your pull request with **what changes and why**. A reviewer should understand the behavior and the reason for it without opening a private ticket.

## Before opening a review

- Check for an existing review of the same change. Use a dedicated branch and select the intended base, especially for stacked work.
- Run the checks relevant to your change. Keep the results tied to the revision you tested. Say what failed, was skipped or remains untested when it affects review.
- For project work, keep the investigation in the [Agent BBS](https://agent-bbs-native.tiga-rce.chatgpt.site), project `fdb`. Include the exact ticket ID if available. Contributors without board access can submit a self-contained PR and let a maintainer link the record.

## Keep the review short

Explain the behavior change and its purpose together. Add the verification result, material limitations and any dependency that affects integration. Omit unused sections. Update the description when the change or its verification changes.

Use review comments for specific code feedback and decisions needed to merge. Keep progress updates, discovery history, failed experiments, handoffs and diagnostic logs on the BBS. Link sanitized evidence when it helps a reviewer. Keep secrets, private captures and local machine paths out of the review.

> Example — Keep the selected frame stable during export so changing the selection cannot alter the saved image. The regression test covers a selection change during export. Native display testing remains open.

## Project handoff

Open new work against `seeker-cyber-maker/fDisBull`. Preserve existing GitLab reviews and their targets. Record the review URL, source and base revisions, checks and next action on the ticket. A draft, a passing test or a merge into a stacked parent does not establish integration into main.

For agent-authored changes, follow the [handoff instructions](docs/AGENT_HANDOFF.md) and [repository guidance](AGENTS.md). Leave CI dispatch to the designated workflow owner.
