# Direction drafts

A direction draft is the reviewable artifact between "an idea came up in conversation" and
"a mission is written". The owner (or Jean, whom the owner delegates) reads it in conversation,
the purpose and the shape of the answer are confirmed by the owner (by merging the direction PR
himself, or in conversation before Jean merges), and only then does market computation start. It exists because four things went
missing in the PR17 → PR61 → PR113 chain and could not be recovered afterwards:

| Gap                                    | What happened                                                                                                                                                           |
| -------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| The owner's purpose was not written    | The owner wants a stop-loss method; the studies answered "how many eventual doublers would a signal kill". Nothing said how many steps remained to the purpose.         |
| Title promised more than the main grid | The title named 2/3/5/10x while the main comparison fixed 2x (W6); the secondary multiples were not marked secondary.                                                   |
| Condition and outcome shared a word    | 1.6x (a look-back condition threshold) and 2x (a look-forward outcome target) were both "x" with different bases.                                                       |
| Questions and forks had no lifecycle   | "Pattern's extra contribution" was saved as "not evaluated"; why a direction was chosen was reconstructed after delivery. No question had an ID, an owner or a way out. |

The evidence for the cases is in [the examples](#worked-examples). Template:
[`templates/direction-draft.md`](templates/direction-draft.md). Skill:
`research-direction-draft` (Claude and Codex copies).

## Scope

New studies only. Existing `tasks/*` reports, `study.json` cards and PR113 are not rewritten;
the examples below are retrospective demonstrations. A study with a draft keeps the draft in
`tasks/<task-id>/direction-draft.md`. The file is the only record: the PR body collects the
decision record (see below); the file carries the same record. **The confirmation is the owner's
own act, recorded in the draft's `owner_confirmation` block** (see step 4): either his own
verified merge, or his explicit statement relayed by Jean. Everyone, the owner, Jean and agents,
acts on GitHub as the same login `TaiwanCCyoyo`, so a merge record or comment alone never shows
who acted. An agent never confirms or merges a direction PR itself.
GitHub keeps the reviewable direction and confirmation record. It is not the only discussion
surface: when comparing choices, exploring outcome branches or understanding scope benefits
from interaction, the author must provide an interactive discussion view, not just prose.
Use the [discussion kit and its data contract](direction-discussion-ui.md); an optional fake
report can accompany it. Both keep placeholder numbers and visible draft status. The shared
renderer works standalone and in the Dashboard's dedicated `#directions` / `#direction/<task-id>`
views. The read-only adapter consumes a reviewed, version-matched model; it does not create a
research direction. This follows the [2026-11-02 owner clarification](decision-records/2026-11-02-interactive-direction-discussion.md).
This page changes no study-card or report-kit contract; `study-card.v2` is unchanged (see
[study-presentation](study-presentation.md#study-cards-v2) for how a `not_evaluated` card may
point at a draft).

## Flow

```mermaid
flowchart LR
  A["Draft PR: direction-draft.md<br/>stage: discussing"] --> I["Explore the same revision interactively<br/>compare choices, branches and questions"]
  I --> J["Export preferences and notes<br/>agent reconciles them into the draft"]
  J --> B{"Owner understands the resulting revision in conversation:<br/>purpose is right / this is the headline I want"}
  B -- changes --> A
  B -- understood --> C["Direction PR merged (owner himself, verified; or Jean after the owner's explicit confirmation)<br/>first work package checks the private source, records owner_confirmation, sets stage: agreed"]
  C --> D["Write the mission, then market computation"]
  D --> E{"Result fits one of the<br/>three headline shapes?"}
  E -- yes --> F["Fill the numbers, publish"]
  E -- "no: a fourth shape" --> G["Hold the headline; write<br/>amendments/YYYY-MM-DD-headline-shape.md"]
  G --> H{"Owner (or Jean after confirming) merges the amendment PR<br/>(still shown with ▢)"} --> F
```

| Role                           | Responsibility                                                                                                                                                                                                                                                                                                                                        |
| ------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Draft author (Codex or Claude) | Record the owner's purpose and steps remaining; log forks in ⑪ and turn "later" into ⑫ questions. Have a cold-reading subagent state the purpose, main comparison, headline form and primary/secondary boundary from the draft alone. Write the plain-language decision record.                                                                       |
| Executing agent                | Before any market command, verify the direction PR is merged, check the private source of `owner_confirmation` and that the draft is agreed. Before publishing, assess the actual result against the agreed shapes; hold any fourth shape for the owner. At closeout write delivery and verbatim purpose in the reports, preserving the frozen draft. |
| The owner                      | Understand the draft, then either merge that revision himself (the verified merge is the yes) or say yes once in conversation for Jean to relay and merge; a merge that cannot be verified as his is not the confirmation. Most PRs never reach the owner.                                                                                            |

### GitHub discussion and confirmation

1. Create `direction-draft.md` from the template with `stage: discussing`. Inventory the
   predecessor reports and their open questions before proposing scope. Mark unavailable
   wording or evidence `待確認`; a retrospective example does not authorize a new study.
2. Open a **draft PR** and append the [direction discussion body](templates/direction-draft-pr.md)
   to the normal PR description. Link the rendered draft at the exact commit being discussed.
   The body exposes purpose, the three fake headlines, choices and predecessor dispositions
   directly on the phone. For a discussion that benefits from interaction, also link a working
   interactive view and say what the owner can try and what changes as they do. Use the Dashboard
   entry when a version-matched model is available, or the standalone view. A diagram or short conversational
   answer remains appropriate for a simpler question; record the presentation choice in ③.
   Interaction exports preferences and notes tied to the source revision. Reconcile them into
   the draft and show the resulting change before asking for confirmation; clicks are not approval.
3. Discuss in conversation until the owner understands the purpose, the fake headlines and each
   choice C in plain words. Checkboxes are not used: the owner did not recognise the terms
   and ticked after asking, so a tick proves nothing. Write the result as a **decision record**
   in the PR body (template below) and in the draft: what was decided, why, the option given
   up and why, and the owner's own words with dates. A first-time reader weeks later must follow
   it without development jargon. Clicks in an interactive view are not approval either.
4. **The owner's own act is the confirmation; GitHub cannot identify it by itself.** Two paths:
    - **Owner merges himself (`kind: owner_verified`).** When it can be independently verified
      that the owner personally performed the merge, and that he meant to merge the same revision
      he had read, the merge is the consent. No further statement in conversation is required;
      the evidence is recorded afterwards. Verifiable means, for example, he merged on his own
      machine or phone and said so in the conversation at that time, or Jean saw or heard him do
      it, and the merged revision equals the one he read.
    - **Jean merges, or the actor cannot be told apart (`kind: relayed_by_jean`).** Before Jean
      merges, or before the draft is marked agreed, the owner explicitly confirms that revision
      in conversation or by voice.

    A shared login, a bot, or a merged state is never evidence by itself. If path 1 cannot be
    verified, use path 2; this does not disable path 1. If neither holds (for example a shared
    login, or the merged revision differs from the one he read), the draft stays `discussing`.
    The agent never merges. If the purpose, scope or fake headline changes after merge, open a
    new direction PR; the change does not take effect until that PR is merged. The PR body and
    draft carry only the confirmed plain-language summary; private chat text or links are not
    published.

5. **Ordering, so nothing deadlocks.** Before merge the draft stays `stage: discussing` with the
   decision record already written (the confirmation fields stay `null`). After merge, the
   first work package that would run a market computation confirms the merge and checks the
   evidence behind the owner's consent (his verified merge, or his statement). In its own PR it fills `owner_purpose_confirmed`
   and `fake_headline_approved` with the merged direction PR link, adds the `owner_confirmation`
   block below, records each choice C as `- C1 決定：…`, and sets `stage: agreed`.
   Reason: the confirmation cannot already be recorded in the file it confirms; backfilling in
   the first package costs one edit and keeps the check mechanical. No market command runs
   before that package's PR shows the verification.

    ```yaml
    owner_confirmation:
        kind: owner_verified # owner merged himself, verified; or relayed_by_jean: Jean merged / actor unclear, after the owner's explicit confirmation
        pr: https://github.com/TaiwanCCyoyo/stock-research/pull/<N> # the same PR as both approval fields
        revision: <40 lowercase hex> # the draft commit that was confirmed
        statement: "plain-language summary of what the owner confirmed"
        source: "how it can be checked privately; no private text or link"
        # owner_verified, e.g.: "owner merged on his phone 2026-12-14 and said so in the conversation; merged revision = the one he read"
        # relayed_by_jean, e.g.: "owner confirmed this revision by voice to Jean 2026-12-14"
        # Not owner_verified: shared login only, or merged revision differs from the one he read -> relayed_by_jean, or stay discussing.
    ```

    `scripts/tests/test_direction_drafts.py` checks the format only: `kind` is one of the two
    values, `pr` is a stock-research PR URL with the same number as both approval fields,
    `revision` is 40 hex, `statement` and `source` are non-blank prose rather than a bare link.
    It does not verify the authorization. The executing agent, before any market command,
    checks the evidence (verified merge, or confirmation) against the statement and the revision against the merged PR.

6. Before opening a computation package, the executing agent reads that evidence again and
   records the agreed draft commit and the direction PR link in the work package. The ordinary
   mission/preregistration and execution authorization still apply. The direction approval does
   not authorize a market run.
7. **Old format is an allowlist, not an option.** Only `tasks/20261105-pattern-stops-high-multiples`
   (PR #163, owner ticks with comment links) keeps the old format; the validator matches that
   `task_id`. It is accepted unchanged and not rewritten. Every other `stage: agreed` draft needs
   a complete `owner_confirmation`; omitting the block does not fall back to the old format, and
   `merged_by` / `merge_confirmation` are retired.

### Decision record (PR body)

Plain language, no jargon, readable cold. See [the template](templates/direction-draft-pr.md).
Cover: what was decided; why; each option given up and why; the owner's words with dates; what
was deliberately left out. This record, not a checkbox, is what a later review reads.

### Retrospective: communication or execution?

An implementation or execution PR links the direction PR it follows in its description (and the
work package records the agreed draft commit plus that PR link). When the owner feels the
product is not going where expected, compare the direction PR's decision record with the later PRs'
"why": if the record never said it, the problem was communication; if it said it and a later
PR departed from it without a new direction PR, the problem was execution. No extra tooling.

### Hard gates and their limits

| Decision | Required behavior                                                                                                         | Automatic evidence                                                                                                                                                                            | Human responsibility                                                                                                                                                                                                                                                                                                          |
| -------- | ------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| D2       | No market computation before the direction PR is merged and the owner's confirmation is verified from its private source. | An agreed draft requires approval links, a well-formed `owner_confirmation` and resolved choices. A task with repository-visible results, run receipts or formal reports must pass that gate. | The executing agent checks the private source behind `owner_confirmation` (GitHub cannot tell the owner from Jean or an agent), approved revision, merged direction PR and run authority immediately before launching any market command. Tests cannot observe earlier executions or external/ignored results absent from CI. |
| D3       | A result outside the three agreed shapes must go back to the owner before any headline is published.                      | Placeholder/number and title consistency checks catch some wording errors; they cannot classify the result's meaning.                                                                         | Before publishing report, card or headline, the executing agent records the shape and supporting main-cell evidence in the report's `## 頭條發布確認`; the reviewer checks it. For a fourth shape, both require the owner-confirmed, merged amendment. No self-approved relabelling.                                          |
| D5       | Every unresolved predecessor question must be carried or explicitly declined with a reason.                               | Exact question references, known question states and predecessor dispositions are checked. `closes` alone cannot bypass carrying an unresolved question.                                      | The draft author inventories actual predecessors and checks closing evidence; the reviewer verifies completeness before owner confirmation. Missing predecessors, old reports without drafts and semantic adequacy of reasons require manual inspection.                                                                      |

Repository-visible output checks cover non-empty `results/` and `runs/`, `run_receipt.json`,
`run-receipt.json`, `report.md` and `web-report/index.html` within a task that has a draft.
Use `preview/index.html` for the fake report. Existing tasks without drafts are not retrofitted.
These checks are safeguards at review time, not an execution lock or proof of authorization.

The shared discussion kit is a presentation layer, not a second approval store. A study-specific
view must identify its actual task, draft path and exact revision; a demonstrator must say it is
a demo. Recheck a view against the draft when either changes. The same source and proposed
feedback contracts apply standalone and in the Dashboard; neither surface may start a run.

## Draft contents

Front matter is YAML (the repository already depends on PyYAML). Tables stay in the body
because they read well on a phone and are parsed row by row.

| Key                                             | Meaning                                                                                                                                                                    |
| ----------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `schema`, `task_id`, `stage`                    | `direction-draft.v1`; the task directory; `discussing` or `agreed`.                                                                                                        |
| `owner_purpose`, `owner_purpose_source`         | The owner's own words, one sentence, and where they said it. Never a paraphrase presented as a quote.                                                                      |
| `owner_purpose_confirmed`                       | `null` until `agreed`; then the merged direction PR link (legacy: the owner's confirming comment).                                                                         |
| `fake_headline_approved`                        | `null` until `agreed`; then the merged direction PR link (legacy: the owner's "this is what I want" tick).                                                                 |
| `owner_confirmation`                            | Required at `agreed` (except the one legacy task, step 7): `kind` (`owner_verified` or `relayed_by_jean`), `pr`, `revision`, `statement`, `source`; format-checked only.   |
| `title`, `title_outcome_multiples`              | The title and the outcome multiples it promises.                                                                                                                           |
| `outcome_multiples`, `condition_thresholds`     | Outcome targets (`primary`, `secondary`) and look-back condition thresholds, declared apart so thresholds never count.                                                     |
| `title_outcome_terms`                           | Definitions of outcome words such as 大漲 or 飆股 when the title or card uses them.                                                                                        |
| `based_on`, `carries`, `closes`, `open_choices` | Predecessors; questions (`<task-id>#Q<n>`) carried or intended to close; owner choices C1… awaiting a decision. `closes` must also be carried and is not closing evidence. |

Body sections, fixed order, headings `## ①` … `## ⑫`:

| #   | Section                        | Content                                                                                                                                                      |
| --- | ------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| ①   | Purpose and decisions          | Verbatim purpose; what the owner does if the answer holds / does not hold / cannot be told; numbered table of steps still missing (or "0 步" with a reason). |
| ②   | Fake headline                  | One `>` line per branch, numbers as `▢▢%`.                                                                                                                   |
| ③   | Report skeleton                | 3–5 main panels: sentence, chart, denominator, period, primary or secondary.                                                                                 |
| ④   | Condition vs outcome legend    | The fixed legend below plus a one-line plain definition for each term.                                                                                       |
| ⑤   | Predecessor → this → follow-up | Mermaid or table; whether the denominator is shared.                                                                                                         |
| ⑥   | Data                           | Shared-data IDs; whether the period was already seen.                                                                                                        |
| ⑦   | Not done / known traps         | Each "not done" that touches the purpose links to a Q in ⑫ or a step in ①.                                                                                   |
| ⑧   | Owner choices                  | `- C1 待確認 …` with what changes if chosen; after agreement `- C1 決定：… 放棄：…因為…`. (Legacy: `- [x]` plus a link.)                                     |
| ⑨   | Size limit                     | Work packages, longest computation.                                                                                                                          |
| ⑩   | Promises                       | One row per promise in the title or card (承諾, 主要／次要, 對應主格). Frozen with the draft; delivery is written in `report.md`, never here.                |
| ⑪   | Fork log                       | One row per fork, kept even when dropped.                                                                                                                    |
| ⑫   | Open questions                 | One row per question, with where it is stuck and how it closes.                                                                                              |

### Legend (fixed text in ④)

Condition numbers are **thresholds** with a stated base; outcome numbers are **targets** with
the price written out. "翻倍" always means outcome target 2x. Condition and outcome numbers carry
different small labels on the page. Every draft and report reuses the same 100-yuan example:

```text
           過去 ◀──────────── 今天 t0（起點 100 元）────────────▶ 未來
  【條件】往回看，用來挑股票                     【結果】往前看，要統計的事
  年均價 62.5 元 ──×1.6──▶ 100 元             100 元 ──×2──▶ 200 元（一年內曾收盤到）
  近一年低點 40 元 ──×2.5──▶ 100 元           100 元 ──×3──▶ 300 元 …
  寫法：「條件門檻 1.6 倍（相對年均價）」      寫法：「結果目標 2 倍（200 元）」
```

### Fork log (⑪) and open questions (⑫)

Columns of ⑪: `ID | 日期 | 提出者 | 分岔 | 結果 | 理由 | 來源 | 待解`.

- Proposer is 擁有者, Opus (or Claude when the model is not distinguished) or Codex. Result is
  採用, 放棄, 部分採用 or 不承接. The reason may not be empty.
- Source is a link, `對話 YYYY-MM-DD：「short quote」`, or `repo: path:line`. "Not recorded" is
  not a source; quote one sentence instead. This is the answer to "the owner could not remember
  why we went this way".
- While `stage: discussing`, date, proposer and source may say `待確認` (not found). At
  `agreed` any `待確認` fails, the same as the purpose gate. A fork dropped with "later" must
  become a question.
- Carrying a predecessor's question goes in `carries`, not a log row; only declining needs a
  row (result 不承接, with the `<task-id>#Q<n>` named in the fork text and a reason).

Columns of ⑫: `ID | 問題 | 提出於 | 卡在哪 | 關閉路徑 | 狀態` with state `open`, `carried → <task>`
or `closed by <task>`. A frozen draft is never edited. `closes` declares a planned answer,
not a delivered one: keep the reference in `carries` as well, then record the answer and
closing evidence in the later report's delivery table and `research-lineage.md`. A question
without verified closing evidence remains unresolved, including one inherited by a predecessor.
The next draft **must** carry it or log 不承接 with its exact `<task-id>#Q<n>` and a reason.
Do not confuse `#Q1` with `#Q10`. The conservative validator keeps inherited questions visible;
when declining to carry an already answered question, cite its closing evidence in ⑪.
A predecessor without a draft has no addressable draft questions: inspect its report/lineage,
copy unresolved questions into this draft's ⑫, and record carry or decline with reason in ⑪.

## Title and headline consistency

Principle: the title and card promise no more than the main comparison, and secondary
results are marked 次要. `scripts/tests/test_direction_drafts.py` implements this for drafts:

| Rule | Check                                                                                                                                                                                                                                                                                     |
| ---- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| R1   | Extract outcome multiples from text (`N 倍`, lists with `／ / 、`, 一二兩三…十, 翻倍 = 2) after removing `condition_thresholds`. Ranges such as `2–10 倍` are rejected as ambiguous. Applies to `title`, same-folder `study.json` `question`/`answer`, and every ② headline.              |
| R1b  | 大漲 and 飆股 in the title or `question` need a definition in `title_outcome_terms`. The word list is short and known to be incomplete.                                                                                                                                                   |
| R2   | The title's extracted set equals `title_outcome_multiples`, which must be covered by `outcome_multiples`.                                                                                                                                                                                 |
| R3   | Extracted multiples must be primary, or sit inside one bracket that also says 次要 (a headline line may start with 次要) and be declared secondary.                                                                                                                                       |
| R4   | Every ⑩ row is 主要 or 次要; a 主要 row names a main cell; at least one row is 主要.                                                                                                                                                                                                      |
| R5   | At closeout (`agreed` plus `report.md`): `report.md` and `web-report/index.html` text contain `擁有者原話目的：` plus the verbatim `owner_purpose`; `report.md` has a `## 承諾 vs 交付` table with a non-empty 實際交付 for every ⑩ promise; the draft itself carries no 實際交付 column. |

Applied to PR113's real title, `…讓 2／3／5／10 倍機率下降？`, R3 fails (the main grid is 2x
only); the accepted form is `…讓 2 倍機率下降？（另附 3／5／10 倍，次要）`. PR61's "大漲" is
stopped by R1b. The "same bracket" test is deliberately crude; a bracketless secondary clause
fails and is worded into a bracket.

## Fake headline gate

Before any market computation, ② must hold one headline per outcome branch with every number as
`▢▢%` (no digits before `%`). The owner confirms "this is what I want" (his verified merge, or in conversation for Jean to relay) and the
direction PR is merged and `owner_confirmation` is recorded. Only then is `stage` set to `agreed` and the computation package opened.
A headline that is a real percentage fails the check. Both links, `owner_confirmation`, resolved choices and the manual
D2 check above are mandatory; a link an agent wrote without verifying the merge is not sufficient.

A **fourth shape** is a result that fits none of the three branches, for example the direction
reverses, only a secondary cell moves, one of two conditions holds, samples are too small, or the
signal is so common that "has signal" is almost everyone. The headline is held, and
`amendments/YYYY-MM-DD-headline-shape.md` names the shape, why three branches cannot hold it, and
the new fake headline (still `▢`). It changes presentation only, never the preregistered reading
of the main cell. The amendment goes in a draft PR containing only the amendment; the headline is
published only after the owner (or Jean, after confirming with the owner) merges it. Until then the report, card and PR
description must hold the proposed public headline. In `report.md`'s `## 頭條發布確認`, record
the chosen shape, supporting result location, and the amendment/owner-confirmation links when
applicable. A reviewer checks this before publication. Semantic fit is a manual gate; passing
the wording validator is not proof that the result fits an agreed shape.

## From draft to mission and report

| Draft                                 | Goes to                                                                                                                                             |
| ------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------- |
| ①, ②, ④                               | The mission's plain summary links the draft rather than rewriting it; decisions cite `← C2` / `← L4`.                                               |
| ②, ③                                  | After the publication gate, promote the optional `preview/index.html` to `web-report/index.html`, replace placeholders and remove the draft banner. |
| ⑩                                     | A `## 承諾 vs 交付` table in `report.md` (columns 承諾, 實際交付; one row per ⑩ promise) (R5).                                                      |
| ⑪, ⑫, `based_on`, `carries`, `closes` | The author maintains `research-lineage.md` from these and verified delivery evidence; no generator is provided by this PR.                          |

### Report links and delivery records

For a new study, keep `tasks/<task-id>/research-lineage.md` beside its report. For each predecessor,
record its question, established answer/limits, role (direct baseline or method source), reused
definition/data, additional question, denominator/clock differences, source version and publication
status. Link it from `report.md` and the research index. A partial or unpublished report stays labelled;
a later rerun does not become an earlier study's design basis. Missing sources stay unknown.

Use the existing report-link conventions without adding fields to `study-card.v2`:

- In HTML, link a readable predecessor with
  `<a data-related-report="<prior-task-id>" href="../../<prior-task-id>/web-report/index.html">…</a>`.
  Keep the real relative `href` for standalone reading. Some report work emits `rk:navigate`,
  but this branch's dashboard has no handler yet; the data attribute alone does not implement
  navigation. Verify the actual host adapter before claiming embedded cross-report navigation.
- In the report's JSON-LD `Report`, list actual dependencies under `isBasedOn`, with
  `identifier`, `name`, `description` (role and limits) and stable `url`. Link the lineage record
  using `citation: "../research-lineage.md"`. Future follow-ups are navigation links, not bases.
- Do not use preview ports, another session's worktree, or a pending report as a published source.
  When a web report is unavailable, link its stable mission/report record and label the status.
- In `report.md`, use each ⑩ promise verbatim as the `承諾` key. `實際交付` links to delivered
  evidence; an undelivered promise says `未交付` and links to its ⑫ question or a later amendment.
  Keep the original owner purpose verbatim in both report forms. None of these records changes
  the frozen draft, stored results, source pins or historical missions.

Before closeout, the reviewer must follow every delivery/evidence or unanswered-question link
and compare the claim with its source. R5 checks the table's coverage and non-empty cells, not
the truth of delivery, link availability or adequacy of an answer. Passing it cannot replace
this review or owner acceptance.

This aligns with the lineage conventions in the PR113/PR138 report work. It does not claim
their presentation has been accepted or modify those studies. The Dashboard direction entry
uses a separate read-only discovery and the shared renderer, preserving the report index and
study-card contract. With no actual task draft, it shows an empty state; it never promotes the
retrospective examples into real study directions or invents another approval flow.

## Worked examples

Both are retrospective demonstrations, validated by the same test as real drafts. They do not
edit PR61, PR87/91 or PR113. Dates, proposers and sources not found in the decision chain are
marked `待確認`; the owner's exact words were not recovered, so both drafts carry a summary and
stay `discussing` (they cannot be `agreed` until the owner supplies words and the direction PR is merged).

| Card | Study                                               | File                                                                       | What it shows                                                                                                           |
| ---- | --------------------------------------------------- | -------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------- |
| A    | PR61 `20261021-momentum-only-doubling`              | [example A](examples/direction-draft-20261021-momentum-only-doubling.md)   | The pattern-contribution question carried as Q1 with its blocker instead of one line "not evaluated".                   |
| B    | PR87/91 → PR113 `20261024-strength-weakening-flags` | [example B](examples/direction-draft-20261024-strength-weakening-flags.md) | Steps 3–5 to a stop-loss method left visible; the corrected title; the owner-asked 2/5/10x versus the 3x that appeared. |

Recorded gaps in the chain (the examples keep them as written, not as facts):

- The sentence "does not mean patterns are useless" was not found in PR113 files; it is not
  quoted. That the owner said "2x may be unrelated to patterns" has no evidence and is not
  attributed.
- Who decided PR61 would include higher multiples is not found; PR17's reason for 2x only is
  not found.
- "Do not approve stop-loss rules" was drafted by Claude and released with W1–W10, not
  confirmed word by word; "5/10x only secondary" in W6 was likewise not confirmed separately.
- The market-state comparison raised on 2026-10-05/12 is absent from W1–W10; whether it was
  excluded on purpose is not recorded.
- Whether the 6.1 GB of raw PR17 input was kept after cleanup was not found.
