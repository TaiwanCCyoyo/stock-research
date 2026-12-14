---
name: research-direction-draft
description: Draft and confirm a research direction, gate computation and headlines, and close out against its promises. Use for 定研究方向, 新研究, 方向草稿, mission 之前, 開工作包, or a study with direction-draft.md; do not retrofit existing studies without drafts.
---

# Research direction draft

Rules and fields are in [direction-drafts](../../../docs/en/direction-drafts.md); the
template is [direction-draft](../../../docs/en/templates/direction-draft.md). Existing studies
without a draft are not retrofitted.

- GitHub preserves the draft and confirmation record; discussion need not be text-only.
  For comparisons, outcome branches or choices that benefit from exploration, proactively
  provide a working [interactive discussion view](../../../docs/en/direction-discussion-ui.md).
  Use the shared kit standalone or through the Dashboard's direction entry, using the same
  version-matched model and feedback contract. Simple questions may stay conversational. Record in ③ what the owner can operate,
  what changes and how feedback returns; do not merely wrap prose in panels.
- Use the [PR body template](../../../docs/en/templates/direction-draft-pr.md), keeping purpose,
  headlines and choices readable on a phone and linking the view at its source revision.
  Give one concrete exploration invitation, verify the controls and export, and reconcile
  returned choices/notes into the current draft before showing the change for confirmation.
  A stale export needs reconciliation; page clicks or downloads never set `agreed`.
  Before opening the PR, have a subagent read the draft and exercise the view to state purpose,
  main comparison, headline form and primary/secondary boundary.
- Every unresolved predecessor question, including inherited questions, must be in `carries`
  or explicitly declined in ⑪ with an exact reference and reason. `closes` is planned work,
  must also be carried, and needs delivery evidence before it counts as answered. Inspect
  old reports without drafts manually and preserve unknown sources as `待確認`.
- Market computation is forbidden until the direction PR is merged and the owner's
  confirmation is recorded. Everyone acts on GitHub as the same login, so a merge record or
  comment alone never identifies the owner. Consent is either the owner's own verified merge of
  the revision he read (`owner_verified`; the merge is the consent, evidence recorded afterwards) or,
  when Jean merges or the actor cannot be told apart, his explicit prior confirmation in
  conversation or by voice (`relayed_by_jean`); if neither can be verified, keep `discussing`.
  No GitHub tick or comment is needed. The PR body is a
  plain-language decision record without private chat text or links. Before opening the work
  package, check the evidence, back-fill the approval fields, the `owner_confirmation`
  block (`kind` `owner_verified` or `relayed_by_jean`, `pr`, `revision`, `statement`, `source`)
  and ⑧ decisions, set `stage: agreed`, and record that in the package. The test checks
  format only, not authorization. Direction approval does not authorize a market run: the
  mission/preregistration and execution-authorization gates still apply. An agent can never
  confirm or merge on the owner's behalf. Only PR #163's legacy tick draft keeps the old format.
- If the result fits none of the three headline branches, hold the headline, write
  `amendments/YYYY-MM-DD-headline-shape.md` (shape, why three branches fail, a new `▢`
  headline) in a separate draft PR, and wait for owner confirmation and merge before publishing.
  Record shape, supporting results and any amendment evidence in report.md's `## 頭條發布確認`;
  the reviewer checks semantic fit. Presentation changes only, never the preregistered reading.
- Titles, `study.json` `question`/`answer` and headlines promise only the main comparison;
  secondary multiples sit in a bracket that says 次要. Define 大漲 or 飆股 in
  `title_outcome_terms` or drop them. Conditions are thresholds, outcomes are targets.
- At closeout put `擁有者原話目的：` plus the verbatim `owner_purpose` in `report.md` and the
  web report, and add a `## 承諾 vs 交付` table to `report.md` (columns 承諾, 實際交付; one row
  per ⑩ promise, none empty). Link each delivered promise to its evidence; mark undelivered
  promises `未交付` and link to ⑫ or an amendment. The reviewer must inspect those links and
  confirm the claims before closeout; a non-empty cell passing the validator is insufficient.
  The frozen draft is not edited for closeout.
- Maintain `research-lineage.md` with source versions, relationship, extra question, differing
  denominators and publication status. Use `data-related-report` links and JSON-LD `isBasedOn`
  as documented; do not extend `study-card.v2` or treat a later rerun as earlier design evidence.
- Unknown dates, proposers and sources stay `待確認`; never invent an owner quote. A frozen
  draft is not edited: later changes go through `carries`, `closes` or an amendment.

This skill authorizes no backtest, download or recomputation.
