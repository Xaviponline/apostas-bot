"""Local W1 comparison; no backfill or new provider calls."""
from contextlib import closing
from pathlib import Path
import json
from api_football_recovery_auto_shadow import _connect,_outcome
from math import log

def _has(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='weighted_w1'").fetchone() is not None

def detail(db,r):
    if not _has(db):return ""
    w=db.execute("SELECT * FROM weighted_w1 WHERE id=? AND version='W1' AND captured=?",(r["id"],r["captured"])).fetchone()
    if not w:return ""
    p=json.loads(w["probs"]).get(r["market"])
    if p is None:return ""
    return f"🧠 W1 candidato: {p:.1%} (R3 {r['prob']:.1%}; diferença {(p-r['prob'])*100:+.1f} pp) | {w['n']} FT ponderados. Não substitui R3."

def details(path,day):
    if not Path(path).is_file():return {}
    with closing(_connect(path)) as db:
        return {r["id"]:d for r in db.execute("SELECT * FROM predictions WHERE day=?",(day,)) if (d:=detail(db,r))}

def report(path):
    if not Path(path).is_file():return "🧠 W1: ainda sem novas previsões."
    with closing(_connect(path)) as db:
        if not _has(db):return "🧠 W1: ainda sem novas previsões."
        rows=db.execute("""SELECT p.*,w.probs FROM predictions p JOIN weighted_w1 w
            ON p.id=w.id AND p.captured=w.captured WHERE w.version='W1'""").fetchall()
    paired=[]
    for r in rows:
        if r["state"]!="settled":continue
        p=json.loads(r["probs"])[r["market"]]
        paired.append((r["prob"],p,int(_outcome(r["market"],r["gh"],r["ga"]))))
    lines=[f"🧠 W1 — força + forma ponderada: {len(rows)} registos | {len(paired)} liquidados comparáveis."]
    if paired:
        def metrics(i):
            bs=sum((r[i]-r[2])**2 for r in paired)/len(paired)
            ll=-sum(log(max(1e-12,r[i] if r[2] else 1-r[i])) for r in paired)/len(paired)
            return f"{bs:.3f}/{ll:.3f}"
        lines.append("Brier/LogLoss, mesmos jogos e mercado R3: R3 "+metrics(0)+" | W1 "+metrics(1))
    lines.append("Sem promoção, sem reescrever previsões, sem conclusão financeira.")
    return "\n".join(lines)
