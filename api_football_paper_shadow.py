"""Prospective 1-unit paper-only R4-N cohort. No bet placement or bank access.
Only the separate near-kickoff quote store created by #224 is eligible.
Fixed threshold 5% model margin; no recapture/backfill from the initial store.
"""
from collections import Counter
from contextlib import closing
from datetime import datetime
from pathlib import Path
from math import isfinite

from api_football_recovery_auto_shadow import _connect,_outcome
from api_football_painel_shadow import _ro
from api_football_recovery_odds_shadow import NEAR_MIN,NEAR_MAX,MAX_AGE,status
from fonte_api_football_shadow import TZ

def _read(path):
    if not Path(path).is_file():return {}
    with closing(_ro(path)) as db:
        return {r["id"]:dict(r) for r in db.execute("SELECT * FROM quotes")}

def _eligible(r,q):
    if not q or q["state"]!="observada" or q["day"]!=r["day"]:return False
    keys=("observed","changed","price","attempted")
    if not all(type(q[k]) in (float,int) and isfinite(q[k]) for k in keys):return False
    return (0<r["prob"]<1 and 1<q["price"]<1000
            and r["captured"]<=q["attempted"]<=q["observed"]
            and NEAR_MIN<=r["ko"]-q["observed"]<=NEAR_MAX
            and 0<=q["observed"]-q["changed"]<=MAX_AGE
            and all(q[k] for k in ("op","tid","oh","oa","mid","oid"))
            and q["oh"]!=q["oa"] and r["prob"]*q["price"]>=1.05)

def report(root,now=None):
    now=now or datetime.now(TZ);root=Path(root)
    r3=root/"af_r3_recovery_shadow.sqlite3"
    near=root/"af_r4_near_shadow.sqlite3";first=root/"af_r4_quotes_shadow.sqlite3"
    lines=["🧪 R4-N — SEGUNDA OBSERVAÇÃO / BANCA VIRTUAL",
           "Janela T-60 a T-30 min | regra fixa: margem teórica ≥5%, 1 unidade virtual por jogo.",
           "Preços do fornecedor, não confirmados no site. Sem apostas reais."]
    qs=_read(near);initial=_read(first)
    today=now.date().isoformat()
    states=Counter(q["state"] for q in qs.values() if q["day"]==today)
    lines.append("Segunda observação hoje: "+(", ".join(f"{k}: {v}" for k,v in sorted(states.items())) or "nenhuma"))
    if not r3.is_file():return "\n".join(lines+["Sem previsões R3."])
    with closing(_connect(r3)) as db:
        rows=[dict(r) for r in db.execute("SELECT * FROM predictions ORDER BY day,ko,rank")]
    paired=0;entry=[];moved=0
    for r in rows:
        q=qs.get(r["id"]);a=initial.get(r["id"])
        if q and a and q["state"]==a["state"]=="observada" and q["day"]==a["day"]==r["day"] and all(q[k]==a[k] for k in ("op","tid","oh","oa","mid","oid")):
            paired+=1;moved+=int(q["price"]!=a["price"])
        if _eligible(r,q):entry.append((r,q))
    wins=losses=void=pending=0;pl=0.0
    for r,q in entry:
        if r["state"]=="void":void+=1
        elif r["state"]=="settled":
            if _outcome(r["market"],r["gh"],r["ga"]):wins+=1;pl+=q["price"]-1
            else:losses+=1;pl-=1
        else:pending+=1
    n=wins+losses
    lines.extend([f"Comparações válidas primeira/segunda: {paired} | preços diferentes: {moved}",
                  f"Entradas virtuais: {len(entry)} | liquidadas: {n} | pendentes: {pending} | anuladas: {void}",
                  f"Acertos: {wins} | falhas: {losses} | P/L virtual: {pl:+.2f}u",
                  f"ROI virtual: {pl/n:+.1%}" if n else "ROI virtual: n/a (sem liquidadas)",
                  "Sem CLV de fecho; amostra inicial não prova vantagem ou rentabilidade."])
    return "\n".join(lines)
