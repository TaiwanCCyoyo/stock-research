# Direction drafts

A direction draft is the reviewable artifact between "an idea came up in conversation" and
"market data is computed": what is asked, what the answer could look like, and what each
answer would change. It exists because four things went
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

New studies only. A study keeps its draft in `tasks/<task-id>/direction-draft.md`; that file is
the only record. Finished reports, cards and drafts are not rewritten.

## Who decides

The author and Jean decide research choices: the question, definitions, thresholds, what counts as
useful, and what comes next. The owner handed these over in conversation (2026-12-21, and
2026-12-25: 「那專案繼續推。這個就交給你了」) and is asked only about **spending money, deleting something that
cannot be recovered, or changing the long-term direction**. This only covers research choices.
Everything else that already needs the owner still does: studies put on hold and the other terms
of the [owner contract](research-owner-contract.md), visual and manual acceptance, scope and data
authorization, CI and branch protection, security settings, and anything irreversible. So:

- `owner_purpose` quotes something the owner already said, with its source. Do not ask for a new
  quote or a tick. With no quote on this exact question, quote the wider direction it serves and
  say so in ①; never fill one in.
- `owner_purpose_confirmed` and `fake_headline_approved` hold the link to the review that agreed
  the draft. They do not claim a new owner confirmation.
- When one of the three does apply, ask the owner one plain question. If comparing the options
  helps, use the [interactive kit](direction-discussion-ui.md)
  ([2026-11-02 clarification](decision-records/2026-11-02-interactive-direction-discussion.md)).
  Clicks are not approval. Between agents, a written draft is enough.

## Two routes

|                      | History already seen                                                                         | Confirmation on data nobody has read                                                                                           |
| -------------------- | -------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------ |
| Use it for           | Studies whose **whole outcome window** has already been read, inside work already authorized | A version already frozen, with enough matured new data                                                                         |
| Pull requests        | Two: the draft with its program, then the results with the report                            | Direction, registration with program, counts, results                                                                          |
| Rules live in        | The draft; no separate `mission.md`                                                          | `mission.md`                                                                                                                   |
| Steps                | One run: rows, unknowns and results come out together                                        | [Count first, read outcomes later](artifact-integrity.md#steps-of-one-study-count-first-read-outcomes-later), with its permits |
| What it may conclude | A description, or a candidate worth confirming later                                         | Whether the candidate held up                                                                                                  |

Go by the last day an outcome reads, not by its start day: today that means every outcome ends by
2026-10-12. A window that only partly overlaps, or that touches the forward log or a holdout,
takes the confirmation route.

The permits exist so nobody peeks. On history that has been read many times there is nothing
left to protect, so the short route drops them. It keeps what still changes an answer:

- The comparison, thresholds and what counts as useful are merged before the run and are not
  changed after it. One run; a correction afterwards is stated as one.
- **The first number is money:** buying as the rule says, after costs, against 0050 over the same
  days. Reuse saved trades when they fit. A hit rate or a difference between groups comes second.
  A question that is not about buying says so in ①.
- The draft says how small a difference the design could see. If that is larger than what would
  matter, describe only, or do not run.
- Every row stays in the denominator, with its unknowns; the program is tested on hand-made cases.
- One exposure event is committed to the registry before the first outcome is read, so the number
  of looks at this history stays countable. Saved results keep their final receipt and are frozen.

A merged `mission.md` or agreed draft stays in force. To shorten one, the author and Jean write
down what is dropped and why the answer still means the same, before exposure; the author does not
decide that alone.

<a id="github-discussion-and-confirmation"></a>

## Steps

1. Read the predecessors' reports and open questions, then write the draft from the
   [template](templates/direction-draft.md) with `stage: discussing`. Mark unknown wording or
   evidence `待確認`.
2. Open the PR with the [short body](templates/direction-draft-pr.md). The body links the draft
   and does not repeat it.
3. When Jean agrees, fill in the two links, record each ⑧ choice as `- C1 決定：…` and set
   `stage: agreed`. After the merge the draft is frozen and the run may start.
4. No market computation before that merge (D2). The tests check that a task with results has an
   agreed draft; they cannot see runs outside the repository, so the executing agent checks too.
5. If the result fits none of the headlines in ②, say so in `report.md`'s `## 頭條發布確認` and
   propose the wording in the results PR. Jean agrees it there before it is published. The
   reading of the main number does not change.
6. Every unresolved predecessor question is carried or declined with a reason. `closes` is a
   plan, not evidence.

## Draft contents

Front matter is YAML (the repository already depends on PyYAML). Tables stay in the body
because they read well on a phone and are parsed row by row.

| Key                                                 | Meaning                                                                                                                                                           |
| --------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `schema`, `task_id`, `stage`                        | `direction-draft.v1`; the task directory; `discussing` or `agreed`.                                                                                               |
| `owner_purpose`, `owner_purpose_source`             | The owner's own words, one sentence, and where they said it. Never a paraphrase presented as a quote.                                                             |
| `owner_purpose_confirmed`, `fake_headline_approved` | `null` while discussing; the link to the agreeing review when `agreed`.                                                                                           |
| `title`, `title_outcome_multiples`                  | The title and the outcome multiples it promises.                                                                                                                  |
| `outcome_multiples`, `condition_thresholds`         | Outcome targets (`primary`, `secondary`) and look-back condition thresholds, declared apart so thresholds never count.                                            |
| `title_outcome_terms`                               | Definitions of outcome words such as 大漲 or 飆股 when the title or card uses them.                                                                               |
| `based_on`, `carries`, `closes`, `open_choices`     | Predecessors; questions (`<task-id>#Q<n>`) carried or intended to close; choices C1… still to be made. `closes` must also be carried and is not closing evidence. |

Body sections, fixed order, headings `## ①` … `## ⑫`:

| #   | Section                        | Content                                                                                                                                             |
| --- | ------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------- |
| ①   | Purpose and decisions          | Verbatim purpose; what we do if the answer holds / does not hold / cannot be told; numbered table of steps still missing (or "0 步" with a reason). |
| ②   | Fake headline                  | One `>` line per branch, numbers as `▢▢%`.                                                                                                          |
| ③   | Report skeleton                | 3–5 main panels: sentence, chart, denominator, period, primary or secondary.                                                                        |
| ④   | Condition vs outcome legend    | The legend below when `outcome_multiples` has a value; always a one-line plain definition for each term.                                            |
| ⑤   | Predecessor → this → follow-up | Mermaid or table; whether the denominator is shared.                                                                                                |
| ⑥   | Data                           | Shared-data IDs; whether the period was already seen.                                                                                               |
| ⑦   | Not done / known traps         | Each "not done" that touches the purpose links to a Q in ⑫ or a step in ①.                                                                          |
| ⑧   | Choices                        | `- C1 …` with what changes if chosen; `- C1 決定：…` once decided (older: `- [x]` plus a link).                                                     |
| ⑨   | Size limit                     | Work packages, longest computation.                                                                                                                 |
| ⑩   | Promises                       | One row per promise in the title or card (承諾, 主要／次要, 對應主格). Frozen with the draft; delivery is written in `report.md`, never here.       |
| ⑪   | Fork log                       | One row per fork, kept even when dropped.                                                                                                           |
| ⑫   | Open questions                 | One row per question, with where it is stuck and how it closes.                                                                                     |

### Legend (in ④, only for studies with outcome multiples)

Condition numbers are **thresholds** with a stated base; outcome numbers are **targets** with
the price written out. "翻倍" always means outcome target 2x. Condition and outcome numbers carry
different small labels on the page. Use the same 100-yuan example. A study that asks about
returns or price moves in percent has no outcome multiple and leaves it out:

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
  `agreed` any `待確認` fails. A fork dropped with "later" must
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

## Fake headline

Before any market computation, ② holds one headline per outcome branch with every number as
`▢▢%` (no digits before `%`). Step 5 above covers a result that fits none of them.

## From draft to mission and report

| Draft                                 | Goes to                                                                                                                              |
| ------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------ |
| ①, ②, ④                               | A `mission.md`, where the study has one, links the draft rather than rewriting it.                                                   |
| ②, ③                                  | At closeout, promote the optional `preview/index.html` to `web-report/index.html`, replace placeholders and remove the draft banner. |
| ⑩                                     | A `## 承諾 vs 交付` table in `report.md` (columns 承諾, 實際交付; one row per ⑩ promise) (R5).                                       |
| ⑪, ⑫, `based_on`, `carries`, `closes` | The author maintains `research-lineage.md` from these and verified delivery evidence; no generator is provided by this PR.           |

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
the truth of delivery, link availability or adequacy of an answer.

This aligns with the lineage conventions in the PR113/PR138 report work. It does not claim
their presentation has been accepted or modify those studies. The Dashboard direction entry
uses a separate read-only discovery and the shared renderer, preserving the report index and
study-card contract. With no actual task draft, it shows an empty state; it never promotes the
retrospective examples into real study directions or invents another approval flow.

## Worked examples

Both are retrospective demonstrations, validated by the same test as real drafts. They do not
edit PR61, PR87/91 or PR113. Dates, proposers and sources not found in the decision chain are
marked `待確認`; the owner's exact words were not recovered, so both drafts carry a summary and
stay `discussing` (they cannot be `agreed` until the owner supplies words and ticks).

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
