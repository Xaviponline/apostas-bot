"""PB1 technical pilot: offline, isolated, no API or production writes.

Inputs are normalized AF histories as used by R2/W1, actually available at
the capture cutoff. The caller must attest their real pre-game provenance;
this adapter cannot reconstruct historical availability from a later export.
"""
from collections import Counter
from datetime import datetime
from hashlib import sha256
from importlib.metadata import version
from math import exp, isfinite, log
from zoneinfo import ZoneInfo
import json

TZ = ZoneInfo("Europe/Lisbon")
PB_VERSION = "1.13.2"
HALF_LIFE = 45
MAX_DAYS = 180
MIN_GAMES = 40
MIN_TEAM = 4
MIN_WEIGHT = 2.5
MAX_ROWS = 1500
MAX_GOALS = 20
MAX_TAIL = 1e-6
MODELS = ("PB-Poisson", "PB-Dixon-Coles")

def _id(x):
    return type(x) is int and x > 0

def _num(x):
    return type(x) in (float, int) and isfinite(x)

def training_rows(hist, cutoff, league, season):
    """Fixed W1 180-day/45-day decay policy; no capture-day outcomes."""
    if cutoff.utcoffset() is None or not _id(league) or not _id(season):
        raise ValueError("invalid scope/cutoff")
    if not isinstance(hist, list) or len(hist) > MAX_ROWS:
        raise ValueError("invalid history size")
    rows = []
    seen = set()
    for r in hist:
        if r["liga_codigo"] != league or r["season"] != season:
            raise ValueError("mixed league/season")
        fid, h, a, ts, gh, ga = (r[k] for k in (
            "event_id", "casa_id", "fora_id", "timestamp",
            "golos_casa", "golos_fora"))
        if not all(map(_id, (fid, h, a))) or h == a or fid in seen:
            raise ValueError("invalid/duplicate identity")
        seen.add(fid)
        if not _num(ts) or r["status"] != "FT" or any(
                type(g) is not int or not 0 <= g <= 20 for g in (gh, ga)):
            raise ValueError("invalid FT")
        age = (cutoff.astimezone(TZ).date() -
               datetime.fromtimestamp(ts, TZ).date()).days
        if ts >= cutoff.timestamp() or not 1 <= age <= MAX_DAYS:
            continue
        rows.append((fid, h, a, ts, gh, ga, exp(-log(2)*age/HALF_LIFE)))
    return sorted(rows)

def fit(hist, cutoff, league, season):
    if version("penaltyblog") != PB_VERSION:
        raise RuntimeError("unapproved Penaltyblog version")
    import numpy as np
    from penaltyblog.models import PoissonGoalsModel, DixonColesGoalModel
    rows = training_rows(hist, cutoff, league, season)
    counts, weights = Counter(), Counter()
    for _, h, a, _, _, _, w in rows:
        counts.update((h, a))
        weights[h] += w
        weights[a] += w
    if len(rows) < MIN_GAMES or sum(r[-1] for r in rows) < 10:
        raise ValueError("insufficient FT/weight")
    # Require support for EVERY fitted team, not just target teams.
    if any(counts[t] < MIN_TEAM or weights[t] < MIN_WEIGHT for t in counts):
        raise ValueError("weak league team support")
    if len(counts) < 4:
        raise ValueError("insufficient teams")
    # Reject disconnected fixture graphs: relative strength not identified.
    adj = {t:set() for t in counts}
    for _, h, a, *_ in rows:
        adj[h].add(a); adj[a].add(h)
    visited = set()
    todo = [next(iter(adj))]
    while todo:
        t = todo.pop()
        if t not in visited:
            visited.add(t); todo.extend(adj[t] - visited)
    if len(visited) != len(adj):
        raise ValueError("disconnected teams")
    gh = np.asarray([r[4] for r in rows], dtype=int)
    ga = np.asarray([r[5] for r in rows], dtype=int)
    home = np.asarray([str(r[1]) for r in rows])
    away = np.asarray([str(r[2]) for r in rows])
    w = np.asarray([r[-1] for r in rows])
    models = {}
    for label, cls in zip(MODELS, (PoissonGoalsModel, DixonColesGoalModel)):
        m = cls(gh, ga, home, away, weights=w)
        # Pinned upstream DC analytical gradient omits derivatives of log(tau).
        # Numerical gradient was validated on the unchanged PB1 synthetic history.
        # Keep identical objective, iteration limit, tolerance and fail-closed checks.
        m.fit(use_gradient=(label=="PB-Poisson"),
              minimizer_options={"maxiter":1000,"ftol":1e-9})
        # Pinned upstream raises on optimizer failure. Additionally validate.
        if not m.fitted or not isfinite(m.loglikelihood) or not np.isfinite(m.params_array).all():
            raise ValueError("unusable fit")
        models[label] = m
    manifest = json.dumps({"league":league,"season":season,"cutoff":cutoff.isoformat(),
        "rows":rows,"version":PB_VERSION,"half_life":HALF_LIFE,"max_days":MAX_DAYS,
        "solver":{"PB-Poisson":"analytic","PB-Dixon-Coles":"numeric",
                  "maxiter":1000,"ftol":1e-9}},
        sort_keys=True,separators=(",",":"),allow_nan=False)
    return dict(models=models, league=league, season=season, cutoff=cutoff,
                counts=counts, weights=weights, n=len(rows),
                ids={r[0] for r in rows}, manifest=manifest,
                digest=sha256(manifest.encode()).hexdigest())

def predict(j, fitted):
    import numpy as np
    if (j["liga_codigo"] != fitted["league"] or j["season"] != fitted["season"]
            or j["status"] != "NS" or not _id(j["event_id"])
            or j["event_id"] in fitted["ids"] or not _num(j["timestamp"])):
        raise ValueError("invalid target")
    cut = fitted["cutoff"]
    if (j["timestamp"] - cut.timestamp() < 900 or
            datetime.fromtimestamp(j["timestamp"], TZ).date() != cut.astimezone(TZ).date()):
        raise ValueError("target outside same-day pre-game window")
    h,a = j["casa_id"],j["fora_id"]
    if not _id(h) or not _id(a) or h == a or any(
            fitted["counts"][t] < MIN_TEAM or fitted["weights"][t] < MIN_WEIGHT for t in (h,a)):
        raise ValueError("unsupported target")
    out = {}
    for label,model in fitted["models"].items():
        raw = np.asarray(model.predict(str(h),str(a),max_goals=MAX_GOALS,
                                      normalize=False).grid,dtype=float)
        if (raw.ndim != 2 or raw.shape[0] != raw.shape[1] or raw.shape[0] < 4
                or not np.isfinite(raw).all() or (raw<0).any()):
            raise ValueError("invalid probability grid")
        mass = float(raw.sum())
        if not 1-MAX_TAIL <= mass <= 1+1e-9:
            raise ValueError("excessive grid truncation")
        g = raw/mass
        i,jj = np.indices(g.shape)
        masks = {"Vitória Casa":i>jj,"Empate":i==jj,"Vitória Fora":i<jj,
                 "Ambas Marcam":(i>0)&(jj>0),"Over 2.5 Golos":i+jj>2,
                 "Under 2.5 Golos":i+jj<3,"Under 3.5 Golos":i+jj<4,
                 "Over 1.5 Golos":i+jj>1,"1X (Casa ou Empate)":i>=jj,
                 "X2 (Empate ou Fora)":i<=jj}
        probs = {k:float(g[mask].sum()) for k,mask in masks.items()}
        if not all(isfinite(p) and 0 <= p <= 1 for p in probs.values()):
            raise ValueError("invalid market probabilities")
        out[label] = {"probabilities":probs,"raw_mass":mass}
    return out
