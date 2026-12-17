# Sentiment labelling guide (v1.0)

- **Purpose:** ground-truth labels for evaluating Agent 2's sentiment model (Session 3–4).
- **Status:** v1.0, decisions settled by Bhanu on 2026-12-17, before any labelling.
- **Rule of this document:** it is fixed *before* labelling starts. Changes after that are dated
  amendments that say which rows were re-labelled. Same discipline as `reference_week_rules.md`.

---

## 1. What a label means

One label answers one question:

> **Reading only this headline, would an investor who holds this company's stock see it as good, bad or neither for their holding?**

| Label | Meaning |
|---|---|
| `positive` | Good news for a holder of *this* company |
| `negative` | Bad news for a holder of *this* company |
| `neutral` | Neither: routine, informational, or genuinely mixed (see §3) |

Plus one flag, not a class: `unsure = true` when you hesitated between two labels. It doesn't change the label; it marks the row as ambiguous for later analysis.

## 2. Three ground rules

1. **Headline only.** Don't open the article, and don't use what you know happened later (the next day's price move, later news). The model only sees the headline; using more information would make the labels unfair to it, and using later events is look-ahead bias in the labels themselves.
2. **Toward this company only.** Sentiment about the market, the sector or another company doesn't count, unless the headline says it affects *this* company.
3. **One row per company.** A `shared subject` headline gets a separate row and label for each company it's about. "SC orders HDFC, ICICI to sanction prosecution" is two rows.

## 3. Rules by headline type

| Type | Rule | Example (from the reference week) |
|---|---|---|
| Results | Compare to what the headline says. **If it mentions expectations/estimates, the comparison to expectations wins** over the raw change. | "Q2 profit rises 5% but misses estimates" → `negative` |
| Price move of this stock | Label the direction of the move, whatever the stated cause, and tag `market_move`. | "ICICI Bank rallies 4%, hits all-time high" → `positive` |
| Brokerage action | Upgrade / target raised / added to buy list → `positive`. Downgrade / target cut → `negative`. Rating maintained → `neutral`. | "PL Capital adds HUL… to high-conviction list" → `positive` |
| Legal / regulatory action against the company | `negative` unless the headline says it was resolved in the company's favour. | "SC orders HDFC, ICICI Bank to sanction prosecution" → `negative` |
| Regulatory status confirmed | `neutral` unless the headline frames it as a gain or loss. | "RBI retains SBI, HDFC Bank, ICICI Bank as systemically important" → `neutral` |
| Routine filing (ESOP allotment, meeting notice, intimation) | `neutral`. | "ICICI Bank… allotment of 907815 shares" → `neutral` |
| Product / pricing / customer change | `neutral` unless the headline states a business effect. | "ICICI Bank changes from December: credit card fees revised" → `neutral` |
| Question or opinion headline ("Time to buy?") | `neutral`, unless the headline itself answers it. | |
| Genuinely mixed, no expectations mentioned | `neutral`, tag `mixed`, set `unsure`. | "Profit up, margins down" |

## 4. What is NOT labelled here

- **Passing mentions** (market wraps, stock lists, group news). They're entity-matching test cases, not sentiment cases. They never enter this file.
- **Items about a different company** with a similar name (ICICI Prudential, ICICI Lombard).

## 5. Sampling: which headlines get labelled

- **Source:** the live poller's items about a company (after entity matching, before any model has scored them).
- **Size:** about 100 rows.
- **Per stock:** at most 10, so the most-covered stocks don't dominate.
- **Filings:** at least 15 NSE filings, and at most 25 routine filings in total (easy `neutral` rows would inflate agreement and model accuracy without testing anything hard).
- **Order:** shuffle before labelling so you don't label one stock's whole week in a row.
- **Blindness:** never look at any model's output for a headline before labelling it.

## 6. Consistency check (the ceiling)

1. Label all rows.
2. **At least 7 days later**, re-label 20 rows without looking at your first labels. The 20 are **stratified by the pass-1 label**: 7 `positive`, 7 `negative`, 6 `neutral`, shuffled together. If a class has fewer than 7 rows, take all of them and fill the remainder from `neutral`.
3. Compute agreement and Cohen's kappa between the two passes.
4. Read every disagreement. If a disagreement shows a gap in this guide, add a dated amendment and re-label the affected rows. If it's a genuinely ambiguous headline, set `unsure`.

**Gate:** kappa ≥ 0.7 before the labels are used to judge any model. Below that, fix the guide first and re-label.

**How to read the kappa:** the stratified sample over-represents `positive` and `negative`, so this is agreement on a sample weighted toward the harder classes, not agreement across the whole label set. Report it as "stratified kappa (7/7/6)", and don't compare it with kappa from a random sample.

## 7. File format

`evals/sentiment/labels.csv`:

```
item_id,symbol,headline,source,published_at_utc,label,unsure,tags,guide_version,labelled_at
```

- `tags`: `market_move`, `mixed`, `filing`, separated by "; ".
- `guide_version`: the version of this guide the row was labelled under.
- These rows are **evaluation-only**. They are never used to train or fine-tune a model.
