# Current owner constraints

Recorded 2026-09-06; objective wording reconciled on 2026-09-08 at the owner's request.
Latest prospective direction/manual-execution clarification: 2026-10-04, below;
the revised App goal was applied and resumed on 2026-10-05.
Precision standard for shape formulas and corporate actions: 2026-12-20, below.
This is prospective research authority, not a revision of past preregistrations or a
claim that a strategy passed. Read the current [goal text](research-goal.md), the
[research foundation](research-foundation.md), historical `research-objective.md`,
and the next task's mission. The new goal preserves the remaining numerical demands;
measurement definitions still need prospective finalization before evaluation.

## Precision where the judgment is made — 2026-12-20

The owner set this standard for backtests and descriptive studies.

- **Shape formulas must be exact.** The mathematical definitions of the candlestick
  shapes a study tests (patterns, turns, price bands, entry and stop lines) must be
  written out precisely and tested, because small definition changes move the
  judgment a lot. Review them at that level of detail.
- **Corporate actions are simplified by default.** Unless a study is about corporate
  actions, it does not reconstruct their announcement history action by action (when
  each factor became known, which announcement version stood, rebuild checks between
  ex-dates). Use the maintained adjusted prices, record the generation read, and
  disclose the approximation and its plausible impact.
- **Check before relying on it where it could matter.** When concrete evidence or a
  reasonable concern shows the simplification could change the shapes found, the
  sample, feasibility or a main conclusion (for example, a band and the prices
  compared with it ending up on different scales across a split), first run the
  smallest sufficient impact check. A material problem found that way can still block
  the study.
- **Registered rules stand until amended.** This standard does not change any
  study's registered rules or thresholds by itself; a study adopts it through its own
  amendment.
- **Unchanged.** Decision timing of prices, survivor and membership coverage and
  truthful missingness still apply. Account backtests still carry the economic
  effect of corporate actions through adjusted prices or the cash model (the
  "corporate economic effects" of the 2026-09-09 update below); only proving when
  each factor was known is relaxed.

## Goal resumption and artifact reuse — 2026-10-05

The owner applied the proposed goal after the feature-atlas / 0050-context handoff
and resumed the App goal. Continue with a new bounded, preregistered interaction
batch using those preserved artifacts. The handoff's historical stop-and-wait
instruction is fulfilled, not a renewed blocker. Do not reactivate a paused
automation, expand stock outcome dates, or open confirmation / holdout implicitly.
The current [goal text](research-goal.md) records the applied wording; this event
does not retroactively approve old results or resolve unknown historical PIT data.

## Method-by-environment research and continuity — 2026-10-04

The owner approved broad method discovery with bounded experiments: investigate
price/volume and chart methods beyond momentum, moving averages and 2B, including
interactions with industry/role, peer-relative strength and market regime. 0050
may be a market-state reference and comparable-return benchmark, not a required
holding or an exception to the pure-stock portfolio. Do not assume an industry
or regime makes a method effective before testing it.

Use hindsight wave/phase labels for descriptive outcomes, separately from features
available at the decision time. Include unsuccessful and ordinary eligible cases
in feature comparisons, not just curated winners. Definitions, observation horizon,
sample unit, overlapping episodes and comparison count precede each evaluation.
Incomplete classification does not require a whole-market backfill before bounded
exploration on an explicitly covered scope. A stock's later rise is not an account hit.

The owner wants one review after each close. The primary manual-resilience scenario
is **miss an operation opportunity, then resume from the latest available information
and the actual holdings/cash**. Expired advice is not replayed mechanically. Missed
buys, missed exits and the exposure retained during absence all count. A permanently
shifted old-order queue or an extra confirmation day is a different scenario, not a
substitute. Freeze absence sampling/unit/seeds, day-length, outstanding-order handling,
resume/cancel/replace rules and risk-order exceptions before the relevant run.

This changes scenario semantics, not historical verdicts. The owner has not waived
the existing nonnegative/70%-profit-retention demands or best-attempt stress. Their
mapping to the new absence/resumption scenarios must be settled before those tests;
10% of signals must not silently become 10% of calendar days. Do not choose the
mapping after outcomes. These later stress definitions need not block a bounded
feature-discovery batch under the staged-research rules.

Maintain the [research program](research-program.md), task-level method/hypothesis
records and result links so another session can distinguish source-reviewed,
proposed, registered, executed and independently confirmed work. Record unsuccessful
comparisons and revisions as well as positive results. Reuse the existing task
catalog, run receipts and exposure/correction registry; do not create a second
exposure database. Chat and disposable `.tmp` handbacks cannot be the only record
of a decision needed by future sessions.

## Account and execution

- Initial account: NT$2,000,000; at most five simultaneous Taiwanese stock holdings.
  Five is a capacity ceiling, not an obligation to remain invested. A broader research
  universe does not authorize a portfolio holding more than five names.
- Begin with manual execution for several months. Missed sessions, late orders, meetings,
  and oversleeping are part of the execution problem. Automation is a later decision.
- The owner wants runaway participation, manageable losses when wrong, and the option to
  remain largely in cash in poor conditions. These are design requirements, not guarantees.
- Model executable order sizes, cash, round lots and odd lots, actual next-open execution,
  all fees/tax/slippage, suspensions and unfilled orders. Do not reuse NT$10m sizing or
  same-close/no-slippage results as evidence that the NT$2m account is viable.

## Updated cost preference and remaining gates

The owner directed Codex to review Claude's handoff
`.tmp/handoff-to-codex-20260906.md`, which records withdrawal of the previous absolute
annual turnover <= 3 and direct-cost drag <= 2% rejection rules. For the next contract,
report these quantities and judge returns after complete costs; frequent trading must
also survive manual-execution and behavioral tests. Do not silently enforce the old
cost ceilings against the new mandate or silently rewrite old experiment verdicts.

Retain the previously requested stress demands subject to the 2026-10-04
absence/resumption clarification above, and retain best-trade removal.
On resumption, the owner clarified the non-hit requirement (below);
do not keep enforcing the superseded full-account 20% drawdown interpretation.
Report underwater duration, maximum losing streak, non-hit loss, waiting-time distribution,
per-slot turnover, profit concentration, holding periods, order burden and odd-lot share.
No new numerical cutoff for underwater time or odd-lot share has been approved; define
the next preregistration before evaluating those outcomes. Removing an entire winning
symbol is not identical to removing its best single trade.

## Non-hit clarification after resumption — 2026-09-08

The owner confirmed that an **account hit must actually earn the large return**.
A stock rising after it was sold is selection opportunity evidence only, not a hit
that pays for losses or interrupts the account's non-hit sequence. The exact return
threshold and observation/settlement horizon remain to be fixed before evaluation.

The owner did **not** approve letting profits on other holdings offset the failure
budget. Their clarification: repeated non-hits' small wins and losses must not
accumulate into a large loss; a large winner elsewhere must not excuse that loss.
The stated 20% was approximate, not an exact mathematical cutoff already settled.

Therefore measure non-hit PnL attribution separately from actual full-account equity.
Keep small profitable non-hits, retain actual quantities/timing/costs, and exclude hit
profits from the non-hit attribution series. Report the complete account in parallel.
Call the first measure **non-hit capital erosion/attribution**, never actual account
drawdown or an executable misses-only counterfactual. Twenty attempts/about 20% is
an owner warning reference pending calibration, not a newly approved exact veto.
Do not silently reinstate that hard gate or invent another threshold after results.
See the measurement draft for proposed denominators and chronological conventions.

## Evidence and current work boundary

Claude's five-slot `all` candidate is an exploratory lead, not independent confirmation.
Its stated 2024-2026 holdout has already been inspected and used in comparisons; preserve
that exposure history. A replication cannot make that period unseen again. Design and
disclose any subsequent confirmation period and multiplicity controls before running it.
The reported same-close returns, ideal odd-lot fills and synthetic chart incident require
artifact-based verification before any conclusion is adopted.

The owner explicitly resumed work with **開始研究** on 2026-09-08, after applying
the new App goal. This supersedes the earlier stop-for-compression instruction,
including the historical pause paragraph copied into the App objective. Ordinary
authorized research preparation no longer needs another resume confirmation.

Resume with the [measurement contract draft](research-measurement-contract.md).
It is not a sealed acceptance rule. The staged-research update below permits
development evaluation under preregistered provisional definitions; final acceptance
still requires owner agreement on the loss budget. Use the current main checkout for shared
measurement work; the older `kline-sizing` worktree remains unsynchronized and its
dirty backfill script must be preserved. A later execution checkout needs an explicit
version/input check. No historical mission, acceptance code, sealed input or result
is changed; resumption alone did not authorize downloads (the later grant below does),
open confirmation or holdout, or reactivate an automation.

## Acquisition authority update — 2026-09-09

The owner explicitly authorizes Codex to resolve research-required data acquisition
issues directly: source verification, downloads, backfills and downloader fixes.
There is no mandatory Claude handoff or wait. This supersedes Claude-only acquisition
assignments in the earlier App objective and handoffs without rewriting those records.

Prefer verified local reuse before acquisition. Pipeline changes still belong in
`stock-data-downloader`; read the acquisition skill before acquisition implementation
or backfill, preserve raw evidence and PIT timing, and obey existing backup,
scheduled-writer coordination and cache-protection rules. Do not overwrite existing
data or silently revise sealed inputs/results. Paid access, expanded credential
permissions, destructive changes and new schedules still require separate authority.
Document reproducible gaps when external assistance or a new owner decision is needed.
Bounded research workers return data blockers to the parent; this grant does not
expand their packet scope or approve unresolved metrics or sealed-period access.

## Staged research and materiality update — 2026-09-09

The updated App objective explicitly permits development exploration on already
exposed periods under definitions and execution assumptions sealed before that
run. Unapproved final hit/loss definitions no longer block such exploration.
Provisional definitions, advancement rules and comparison counts must be explicit;
they are not owner-approved final gates. Preserve changes and exposure history;
agree the final definitions before independent validation and obtain the owner's
loss-budget approval before final acceptance. Existing sealed studies are unchanged.

Validate only the core measurement paths the selected experiment uses, reusing
unchanged passing evidence. Evaluate one reasoned candidate before completing
full behavioral/statistical acceptance work. Stop weak candidates rather than
perfect their supporting infrastructure. Do not require universal event, venue
or historical coverage before a bounded candidate can be evaluated.

PIT membership, survivor coverage, decision timing, cash/capacity, complete costs,
corporate economic effects and truthful missingness remain mandatory. Distinguish
observed opening prices from simulated fill allocation. For unobservable queue,
slippage or personal dividend-credit timing, preregister plausible scenarios and
rerun the full adaptive account. Material sensitivity means insufficient evidence;
apparently pessimistic inputs are not a proven return lower bound. Stop precision
work that cannot change the decision. Never erase an unresolved holding, right or
untradable position. Final manual-stress and independent-evidence demands remain.
