"""CW1: preregistered, read-only R3/W1 arithmetic consensus.
No prices, picks, provider calls, database writes, or historical backfill.
The rule is fixed before the enrollment window; probabilities are derived
only from immutable, same-capture R3/W1 inputs, never from outcomes.
"""
from collections import defaultdict
from contextlib import closing
from datetime import datetime
import json
from math import isfinite, log
from pathlib import Path
from random import Random

from fonte_api_football_shadow import TZ
from api_football_recovery_auto_shadow import _connect, _outcome

VERSION = "CW1-50"
START = datetime(2026, 12, 9, tzinfo=TZ)
END = datetime(2027, 1, 8, tzinfo=TZ)
REVIEW = datetime(2027, 1, 15, tzinfo=TZ)
MIN_FINAL = 200
MIN_DAYS = 20
MARKETS = frozenset(("Vitória Casa", "Vitória Fora", "Ambas Marcam",
                     "Over 2.5 Golos", "Under 2.5 Golos", "Under 3.5 Golos",
                     "Over 1.5 Golos", "1X (Casa ou Empate)", "X2 (Empate ou Fora)"))


def _number(p):
    return type(p) in (int, float) and isfinite(p)


def _window(row, now):
    c, ko = row["captured"], row["ko"]
    if not (_number(c) and _number(ko) and START.timestamp() <= c < END.timestamp()
            and c <= now.timestamp() and c < ko < END.timestamp()):
        return False
    return (datetime.fromtimestamp(c, TZ).date().isoformat() == row["day"]
            == datetime.fromtimestamp(ko, TZ).date().isoformat())


def probabilities(row, now):
    """Return a triple from the exact selected market; absence is not zero."""
    if not _window(row, now) or row["market"] not in MARKETS:
        return None
    if row["w_version"] != "W1" or row["w_capture"] != row["captured"]:
        return None
    try:
        # Reject malformed or duplicate keys rather than silently selecting one.
        def unique(items):
            result = {}
            for k, v in items:
                if k in result:
                    raise ValueError("duplicate key")
                result[k] = v
            return result
        w = json.loads(row["w_probs"], object_pairs_hook=unique)
        a, b = row["prob"], w[row["market"]]
    except (TypeError, ValueError, KeyError):
        return None
    if not (_number(a) and 0 < a < 1 and _number(b) and 0 <= b <= 1):
        return None
    return a, b, (a + b) / 2


def _result(row, now):
    h, a = row["gh"], row["ga"]
    if (row["state"] != "settled" or row["ko"] + 10800 > now.timestamp()
            or type(h) is not int or type(a) is not int or min(h, a) < 0):
        return None
    return int(_outcome(row["market"], h, a))


def _scores(rows):
    n = len(rows)
    if not n:
        return None
    actual = sum(y for _, _, y in rows) / n
    brier = [sum((p[i]-y)**2 for _, p, y in rows)/n for i in range(3)]
    ll = [-sum(log(max(1e-12, p[i] if y else 1-p[i])) for _, p, y in rows)/n
          for i in range(3)]
    gap = [sum(p[i] for _, p, _ in rows)/n - actual for i in range(3)]
    return brier, ll, gap


def _bootstrap(rows):
    """Paired Brier differences, resampling whole Lisbon match days."""
    by_day = defaultdict(list)
    for r, p, y in rows:
        by_day[r["day"]].append(((p[2]-y)**2-(p[0]-y)**2,
                                 (p[2]-y)**2-(p[1]-y)**2))
    blocks = [by_day[k] for k in sorted(by_day)]
    stats = [(len(b), sum(v[0] for v in b), sum(v[1] for v in b)) for b in blocks]
    rng = Random(232)
    samples = [[], []]
    for _ in range(2000):
        draw = rng.choices(stats, k=len(stats))
        n = sum(b[0] for b in draw)
        for i in range(2):
            samples[i].append(sum(b[i+1] for b in draw)/n)
    return [(sorted(s)[49], sorted(s)[1949]) for s in samples]


def report(path, now=None):
    now = (now or datetime.now(TZ)).astimezone(TZ)
    lines = ["🧠 CONSENSO CW1 — SHADOW",
             "50% R3 + 50% W1, mesmo jogo e mercado. Pesos fixos; sem seleção nova.",
             "Capturas futuras 09/12/2026–07/01/2027; revisão a partir de 15/01.",
             "Ordem das métricas: R3 / W1 / CW1. Menor Brier/LogLoss é melhor."]
    if not Path(path).is_file():
        return "\n".join(lines + ["Ainda sem registos. Sem promoção."])
    with closing(_connect(path)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='predictions'").fetchone():
            return "\n".join(lines + ["Ainda sem registos. Sem promoção."])
        has_w = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='weighted_w1'").fetchone()
        companion = ("w.version AS w_version,w.captured AS w_capture,w.probs AS w_probs"
                     if has_w else "NULL AS w_version,NULL AS w_capture,NULL AS w_probs")
        join = (" LEFT JOIN weighted_w1 w ON p.id=w.id AND p.captured=w.captured AND w.version='W1'"
                if has_w else "")
        rows = db.execute("SELECT p.*,"+companion+" FROM predictions p"+join+
                          " WHERE p.captured>=? AND p.captured<? ORDER BY p.captured,p.id",
                          (START.timestamp(), END.timestamp())).fetchall()
    pairs, finals, missing, excluded = [], [], 0, 0
    pending = void = invalid_final = 0
    for r in rows:
        if not _window(r, now):
            excluded += 1
            continue
        p = probabilities(r, now)
        if p is None:
            missing += 1
            continue
        pairs.append((r, p))
        y = _result(r, now)
        if y is not None:
            finals.append((r, p, y))
        elif r["state"] == "void":
            void += 1
        elif r["state"] == "pending":
            pending += 1
        else:
            invalid_final += 1
    n = len(pairs)
    days = len({r["day"] for r, _, _ in finals})
    lines.append(f"Pares válidos {n} | sem par válido {missing} | fora da regra {excluded}")
    lines.append(f"Finais {len(finals)}/{MIN_FINAL} | dias com finais {days}/{MIN_DAYS} | pendentes {pending} | anulados {void} | finais inválidos {invalid_final}")
    if n:
        avg = sum(abs(p[0]-p[1]) for _, p in pairs)/n
        lines.append(f"Divergência média absoluta R3/W1: {avg*100:.1f} pp ({n} pares).")
    metrics = _scores(finals)
    if metrics:
        b, ll, gap = metrics
        fmt = lambda values: " / ".join(f"{x:.3f}" for x in values)
        lines.extend(["Brier: "+fmt(b), "LogLoss: "+fmt(ll),
                      "Gap p − real (pp): "+" / ".join(f"{x*100:+.1f}" for x in gap)])
        for field, title, limit in (("market", "Mercados", 9), ("league", "Ligas (6 com mais finais)", 6)):
            groups = defaultdict(list)
            for x in finals:
                groups[x[0][field]].append(x)
            lines.append(title+" — n | Brier | divergência:")
            for name, g in sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0]))[:limit]:
                d = sum(abs(p[0]-p[1]) for _, p, _ in g)/len(g)
                lines.append(f"• {str(name)[:45]}: {len(g)} | {fmt(_scores(g)[0])} | {d*100:.1f} pp")
    ready = (now >= REVIEW and len(finals) >= MIN_FINAL and days >= MIN_DAYS
             and not pending and not invalid_final)
    if ready:
        a, b = _bootstrap(finals)
        lines.append(f"IC95 descritivo Δ Brier CW1−R3 [{a[0]:+.4f}; {a[1]:+.4f}]")
        lines.append(f"IC95 descritivo Δ Brier CW1−W1 [{b[0]:+.4f}; {b[1]:+.4f}]")
    else:
        lines.append("Progresso descritivo; sem conclusão antes da revisão, mínimos e liquidação dos pares.")
    lines.append("Apenas subset selecionado R3; ausências excluídas, sem ROI/CLV, novas apostas ou promoção.")
    return "\n".join(lines)
