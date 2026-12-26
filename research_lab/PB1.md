# PB1 — independent reference, technical pilot only

Pinned upstream: Penaltyblog 1.13.2, MIT, https://github.com/martineastwood/penaltyblog/tree/v1.13.2.
Use a separate CPython 3.12 environment on Linux x86_64 with glibc 2.28 or newer.
The PB1 smoke job installs `requirements-pb1-build.txt` and `requirements-pb1.txt`
with `--require-hashes`. The runtime lock uses the exact versions and wheels from
the initial transport smoke run. The sole source artifact is `socks`, built with
the locked setuptools wheel and build isolation disabled. Keep these requirements
out of the bot and the Research Lab's existing environment. The calculation uses
no provider calls, credentials, exports or production volume writes.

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

Transport successor (still dormant): current-main reconciliation keeps SA1 before optional PB1 callback. A separate /pb1/evaluate endpoint reuses existing Lab authentication and shared experiment lock, disabled unless explicit PB1_TRANSPORT_ENABLED=1 and dedicated interpreter/archive/window are configured. PBClient requires a private Railway service hostname, rejects redirects/retries, bounds JSON and checks exact input digest, target/market/rank/probabilities and actual pre-game clock. The worker uses a separately installed Python 3.12 executable, minimal environment, temporary working directory, single-thread numerical libraries, CPU 20 seconds and wall timeout 25 seconds. Process separation is NOT a network/filesystem sandbox; no provider calls are implemented. The Lab archive claims each digest and event/rank before calculation, never replays failed/expired requests, caps 12 targets/day, 30 days, 32 MiB logical payload budget, and stores the sanitized packet and verified result separately. Nothing is wired to live R3, no date window chosen or activated, no new service or variables. Before activation, measure memory and cost with the worker running alongside the existing 1 CPU/1 GB Lab, verify filesystem/network isolation and private transport, choose prospective dates, and build the producer sink, settlement and coverage reporting, and end-to-end validation. No official model promotion.
