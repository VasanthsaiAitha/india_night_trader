# News quality evaluation (Phase 6.2)

## Replay

Replayed the same 245 sanitized rows from a read-only copy of the original SQLite journal into fresh isolated journals. The baseline checks out the news modules at c4473e5. Both runs replay provider IDs, item order, title, summary, URLs, publication times and observation clock through the normal refresh entry point using a saved-item fetcher. Five fresh-journal runs per version include SQLite persistence and browser/API-independent processing. The benchmark overlapped other local tests, so latency comparisons are descriptive. The replay driver, per-version JSON results and journal copies are retained in Git-ignored `output/news/verification`.

| Metric | v1 | v2 |
| --- | ---: | ---: |
| Stored articles | 245 | 245 |
| Neutral | 121 | 219 |
| Positive | 95 | 10 |
| Negative | 26 | 16 |
| Mixed | 3 | 0 |
| Explicitly tentative | unavailable | 14 |
| Articles grouped as duplicate coverage | 0 | 1 |
| Watchlist articles with any match | 12 | 12 |
| Watchlist symbols with any match | 10/14 | 10/14 |
| Market conflicting evidence | yes | yes |
| Symbols with conflict in the 168-hour replay summary | 0 | 0 |
| Median processing time across five runs | 8.89 s | 5.48 s |
| Processing range | 5.37–10.64 s | 5.12–6.90 s |

Labels changed on 119 articles and categories on seven. The 119 changes include 91 positive-to-neutral, 14 negative-to-neutral, seven neutral-to-positive, three mixed-to-neutral, three neutral-to-negative and one positive-to-negative. Three articles changed matched symbol sets and 17 changed primary assignment. The three symbol changes removed two Vedanta Aluminium-to-VEDL assignments and a publisher-disclosure-only Reliance assignment. V2 stored 47 matches, including 27 primary subjects, 16 secondary subjects, two counterparties, one parent company and one sector exposure. Watchlist coverage counts all mentions, including context roles.

Known development examples include HDFC Bank's price streak, Axis Bank's cyberattack, price recovery, stake acquisitions, and the two Premier Explosives stories. The Premier reports were both classified positive and grouped as one contract event with two source records. The ₹375 crore and ₹374.84 crore figures agree at the reported whole-crore precision, and both reports describe the same customer and countermeasures. HDFC moved to neutral business sentiment with reported reversal or recovery and separate governance context. Axis moved to negative with cybersecurity evidence. The Dr. Reddy price-recovery article records the rise and reversal separately from its negative business evidence, which is the reported CEO resignation. The Lloyds Metals stake acquisition moved to neutral. The ruleset also produces false positives when cybersecurity coverage describes a sector demand driver rather than an incident affecting the named companies.

## Text review sample

Four articles per provider were chosen by ordering SHA-256 of the event ID prefixed with `phase6.2-sample:` and taking the first four. Known development mentions were excluded by case-insensitive text matching for Premier Explosives, winning streak, cyberattack, Dr. Reddy, Vedanta Aluminium, Reliance Retail and Moneyboxx. The sample was selected after the replay and reviewed from title and excerpt before inspecting its prediction comparison. This is a retrospective diagnostic sample with assistant-applied labels. No independent human labeling or prospective holdout was available.

Directional labels require a concrete favorable or unfavorable business development. A price move alone, third-party opinion, routine securities auction or dividend record date is neutral by this rubric. Credible opposing business developments are mixed. An announced leadership exit is a negative management event under this rubric. Sparse context is flagged for human review, and company identities outside the curated universe are recorded as coverage gaps. The sample reflects four providers equally irrespective of feed size.

| Item (event ID suffix) | Reviewed label | v1 | v2 | Basis |
| --- | --- | --- | --- | --- |
| 2436 | neutral | positive | neutral | Enterprise pivot, growth expectation |
| 7d1b | negative | neutral | neutral | Announced CEO departure |
| f021 | neutral | positive | neutral | Currency movement and market explanation |
| 6243 | neutral | mixed | neutral | Oil price and macro risks |
| 1094 | neutral | neutral | neutral | US prices and proposed restrictions |
| 12ed | neutral | positive | neutral | Divergent market forecasts |
| 4caa | mixed | neutral | neutral | Opposing regional alcohol policy effects, sparse detail |
| f7b5 | neutral | neutral | neutral | Thematic rally and valuation question |
| f443bf (Aegis) | negative | neutral | neutral | Documented pipeline delays, sparse detail |
| 57060 (Indian Oil) | neutral | positive | neutral | Previously announced dividend mechanics |
| b1ec | neutral | positive | neutral | Retrospective stock-return rankings |
| 97a2 (Atomberg) | neutral | positive | neutral | IPO price movement |
| 441f1 | negative | negative | negative | Explicit RBI penalty |
| 2291 | neutral | neutral | neutral | Securities conversion auction |
| 1c71c | negative | neutral | neutral | Regulatory restrictions extended, scope needs review |
| bd33 | neutral | neutral | neutral | Government securities auction |

V1 agreed with 5 of the 16 review labels and v2 agreed with 12. The sample flags directional false positives in market commentary and false negatives in both versions for management departure, ongoing regulatory restrictions, operational delays and opposing policy evidence. The original and revised identity matches in this sample were identical. The universe missed named companies including the CEO's employer because of name-variant coverage and contains no profiles for several smaller issuers. The sample is too small and too closely related to development data for an accuracy claim.

## Limits and follow-up

Group detection targets contract awards. Matching needs an issuer anchor, amount, close publication time and shared descriptive terms. Follow-ups and cancellations need separate research evidence, and an updated article retains append-only correction snapshots. Close same-issuer awards with similar terms and ambiguous currencies can still be grouped incorrectly. Sparse amounts or divergent wording can leave coverage ungrouped. No retroactive reclassification of stored events was performed. Independent human adjudication on a newly collected, authorized dataset is required before readiness for broader use.

## Regression results

Phase 6.2 local verification passed 550 backend tests (751.621 s), 85 targeted news tests (22.887 s in the final targeted rerun), six standalone architecture checks (2.187 s), TypeScript and the production Vite build (68 modules), and 29 Edge Playwright tests (1.7 minutes). The three targeted News Intelligence browser cases also passed. Browser news regressions use mocked news responses. Receipt timing uses a mocked HTTP transport. The replay and test journals were disposable. The live observations are recorded separately in the [Phase 6.1 report](news-live-verification.md).
