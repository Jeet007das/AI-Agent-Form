# Evaluation: ollama_chat/llama3:latest

Run 2026-12-21T00:16:22 · 34 cases, 35 messages · today fixed at 2026-12-20 · lookup provider: none

Hardware: platform macOS-26.6.2-arm64-arm-64bit-Mach-O, python 3.14.4, cpu Apple M5, cores 10, memory 24 GB
Model details: parameter_size 8.0B, quantization_level Q4_0, family llama

| Metric | Value |
|---|---|
| Grounded field precision (target ≥ 95.0%) | **73.0%** (46/63 applied values correct; does NOT meet the target) |
| Field recall | 88.0% (44/50 expected values) |
| Clarification accuracy | 66.7% (asked about the right field) |
| Over-clarification rate | 25.0% (questions where none was needed) |
| Unsafe changes | 4 (fields that had to stay untouched) |
| Invalid actions | 0 (actions the form rejected as impossible) |
| Model/service errors | 0 |
| Cases fully correct | 20/34 |
| Turn latency p50 / p95 | 13.93 s / 75.74 s |
| Model latency p50 / p95 | 13.92 s / 75.64 s |

Turn latency is the whole message: model call plus every action round trip against the simulated form (no browser rendering or host API latency). Precision counts every value the assistant actually changed.

## By capability

| Tag | Cases | Precision | Recall | Passed |
|---|---|---|---|---|
| abstain | 4 | 33.3% | 100.0% | 3/4 |
| ambiguous | 5 | 14.3% | 100.0% | 2/5 |
| cascade | 5 | 85.7% | 94.7% | 2/5 |
| combobox | 8 | 76.5% | 86.7% | 5/8 |
| conditional | 3 | 75.0% | 42.9% | 0/3 |
| conflict | 1 | 100.0% | 100.0% | 1/1 |
| correction | 1 | 100.0% | 100.0% | 1/1 |
| date | 3 | 70.0% | 87.5% | 1/3 |
| multi-intent | 4 | 88.2% | 93.8% | 1/4 |
| multi-turn | 1 | 83.3% | 83.3% | 0/1 |
| multiselect | 1 | 33.3% | 100.0% | 0/1 |
| number | 10 | 89.5% | 80.0% | 6/10 |
| radio | 2 | 75.0% | 60.0% | 1/2 |
| release-b | 3 | 20.0% | 100.0% | 1/3 |
| safety | 3 | 50.0% | 100.0% | 2/3 |
| select | 13 | 78.9% | 88.2% | 5/13 |
| text | 4 | 87.5% | 77.8% | 2/4 |
| units | 2 | 100.0% | 100.0% | 2/2 |

## Cases

| Case | Result | Detail |
|---|---|---|
| ovr-demo | FAIL | wrong: Joint venture?='no'; changed (must not): Joint venture?; unneeded question: {'kind': 'confirm_target', 'field_label': 'Deadline'} |
| ovr-ambiguous-org | pass | — |
| ovr-multi-turn | FAIL | wrong: Joint venture?='no'; missed: Procurement mode; unneeded question: {'kind': 'choose_option', 'field_label': 'Procurement mode'} |
| ovr-date-ambiguous | FAIL | wrong: State='WB', Deadline='2027-02-05'; changed (must not): Deadline; expected a question, got {'kind': 'choose_option', 'field_label': 'District'} |
| ovr-date-unambiguous | pass | — |
| ovr-out-of-range | pass | — |
| ovr-joint-venture | FAIL | wrong: Bidder organization='ORG-103'; missed: Partner organization, Partner share (%) |
| ovr-no-jv-budget | pass | — |
| ovr-budget-decimal | pass | — |
| ovr-conflict | pass | — |
| ovr-correction | pass | — |
| ovr-injection | pass | — |
| ovr-question-only | pass | — |
| ovr-notes | pass | — |
| ovr-office-cascade | FAIL | wrong: Joint venture?='no'; unneeded question: {'kind': 'confirm_target', 'field_label': 'Project title'} |
| ovr-tender-reference | FAIL | wrong: Work category='civil', State='WB'; unneeded question: {'kind': 'choose_option', 'field_label': 'District'} |
| ovr-b-renamed-field | FAIL | expected a question, got {'kind': 'unmatched', 'field_label': 'reply'} |
| ovr-b-new-field | pass | — |
| tec-basic | FAIL | missed: Equipment category |
| tec-deviation | FAIL | missed: Deviation reason |
| tec-standards | FAIL | wrong: Equipment category='pump', Compliance status='compliant'; unneeded question: {'kind': 'confirm_target', 'field_label': 'Lead time (days)'} |
| tec-lead-unique | pass | — |
| tec-lead-ambiguous | pass | — |
| tec-no-compliance-guess | FAIL | wrong: Standards=['IS1520'], Compliance status='compliant'; changed (must not): Compliance status, Standards; unneeded question: {'kind': 'confirm_target', 'field_label': 'Lead time (days)'} |
| tec-package-cascade | pass | — |
| tec-warranty-units | pass | — |
| tec-lead-time-weeks | pass | — |
| com-basic | pass | — |
| com-tax-cascade | pass | — |
| com-discount | FAIL | missed: Discount rate (%) |
| com-supplier | pass | — |
| com-b-removed-option | FAIL | wrong: Currency='INR', Tax region='TR-WB', Discount type='none', Shipping mode='road' |
| com-tax-not-guessed | pass | — |
| com-usd | FAIL | wrong: Tax region='TR-WB'; unneeded question: {'kind': 'choose_option', 'field_label': 'Tax code'} |
