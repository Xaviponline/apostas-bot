# PB1 — independent reference, technical pilot only

Pinned upstream: Penaltyblog 1.13.2, MIT, https://github.com/martineastwood/penaltyblog/tree/v1.13.2.
Run in a separate Python 3.12 environment. Install requirements-pb1.txt only there;
never add to bot requirements or current Railway service. No network during calculations;
no credentials, provider calls, exports or writes to production volumes.

The adapter uses the existing normalized AF FT data format, same league and season,
up to 180 days before the local capture day and fixed 45-day half-life, matching W1's
time window/decay (R3 uses a shorter 70-day history). Stricter minimum support (40 FT,
all fitted teams >=4 FT, weighted support >=2.5, connected graph), so compare on the
intersection; record missing/failed candidates. Both independent Poisson and Dixon-Coles
must converge. All markets use the same validated score grid; require raw mass near one.
No changes to R3/W1/RC1 or existing cohorts.

First test only checks real library installation, fitting and market consistency on
synthetic history, never model superiority. This branch is not wired to live collection,
nor does it receive real histories. The live Research Lab has a separate volume; a
sanitized prospective R2 history handoff must be designed and tested first. No upload of
private datasets to GitHub. Existing old R3 forecasts must not be reconstructed.

Proposed prospective design, not yet active: compare R3/W1/PB-Poisson/PB-Dixon-Coles on
the identical frozen R3 fixture/market, exact pregame historical manifest and capture
time, no reselection. Declare future dates and sample gate before enrollment; >=200
paired settled events and >=20 distinct days, report coverage/exclusions and separate
market composition, Brier primary, LogLoss/gap secondary, whole-day bootstrap. No ROI,
prices, promotion or claim of financial edge. Budget and production integration require
review of actual runtime, dependency locks and isolation. No added API quota.


Integration branch: PB1 technical smoke approved; offline handoff contract and optional R2 producer capture are implemented. The producer uses the exact persisted R3/W1 pair and prior-day history from the same real collection, not retrospective reconstruction. No live sink, authenticated transport, worker deployment or prospective cohort is active. SA1 remains unchanged. Do not merge until these are reviewed and tested.
