# Production publication contract

This document summarizes the executable contract. The canonical settings are `config/production_contract.yaml`, `config/selection_policy.yaml` and `config/mission_policy.yaml`; code and tests enforce the final behavior.

## One shared publication capacity

1. All news roles compete for one final news capacity: at most 8 successful news publications per run. People, Tier-0, Mind/Ideas/Voices, Technical Trend and Voices/Perspectives are selection roles, not extra publication quotas.
2. Education remains on its independent cadence and does not consume the news capacity.
3. `period_rank` is the global final-portfolio order. `normal_period_rank` is maintained separately for ordinary news; special-lane membership must not create an unbounded bypass.
4. The selector uses a bounded candidate window and replacement buffer. A candidate rejected by source, language, quality, duplicate or Telegram delivery gates must not advance publication state.

## Independent editorial roles and floors

- **Normal news:** must clear the absolute normal quality floor (currently 55), pass the final importance/evidence gate and remain inside the normal rank window.
- **People:** only substantive, topical expert interviews/voice items may use the People role. One regular People publication is allowed per run; bootstrap delivery is a separate, bounded process. A person already published in the same run cannot re-enter through lazy refill. Historical person rotation remains active.
- **Tier-0 / protected leader material:** must clear the independent protected quality floor (currently 55) and pass attribution, freshness, source and language checks. It is not a blanket exemption from quality.
- **Mind / Ideas / Voices:** must clear its independent score floor (50). The current candidate-role ceiling is 2 items per run, but both still compete within the shared 8-post capacity.
- **Technical Trend:** bounded to 2 candidate roles per run and competes in the shared portfolio; technical depth and AI/frontier relevance are required.
- **Voices / Perspectives:** bounded to 3 candidate roles per run and competes in the shared portfolio; identifiable expert voice, substantive topic relevance and source quality are required.

## Evidence, provenance and final delivery

1. Source identity, publisher, canonical URL and source tier must be traceable. An aggregator is a discovery transport, not the publisher; the underlying publisher must be verified before an aggregator result can enter a protected editorial lane.
2. The source text/evidence must support the published summary and “why it matters” section. Unsupported claims, generic filler and inaccurate attribution are rejected.
3. Persian language/naturalness, headline quality, source grounding and final importance are checked before publication.
4. Exact and semantic duplicate checks run against current candidates and publication history. Different coverage of the same person is not automatically a duplicate, but the same person cannot dominate a single run.
5. Telegram delivery must be confirmed before state advances. Transport failure stops further publication attempts for that run.
6. Photo-caption constraints must never truncate the canonical full-text message; the current single-message contract is authoritative.
7. No API/provider subscription or paid model may be added merely to improve editorial coverage. Free-plan confirmation, quotas, provider reset windows and fail-closed routing remain mandatory.
