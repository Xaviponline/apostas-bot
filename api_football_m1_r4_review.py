"""Read-only diagnostic of M1-R evidence relevant to recent R4 identity failures.

No mapping approval, no matching-policy changes, no provider calls. Evidence
is as of the report clock, not necessarily available at the old R4 attempt.
"""
from collections import Counter,defaultdict
from contextlib import closing
from datetime import datetime,timedelta
from pathlib import Path
import sqlite3

from fonte_api_football_shadow import TZ
from api_football_m1_review_shadow import analyse
from api_football_painel_aliases_shadow import _history

PAGE_SIZE=6
DAYS=14

def _ro(path):
    db=sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro",uri=True,timeout=2)
    db.row_factory=sqlite3.Row
    return db

def _has(db,table):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone())

def _short(s,n=72):
    return " ".join(str(s or "?").split())[:n]

def inspect(root,now):
    now=now.astimezone(TZ)
    root=Path(root)
    rows=_history(root/"af_mapa_shadow.sqlite3")
    r3=root/"af_r3_recovery_shadow.sqlite3"
    if rows is None or not r3.is_file():return None
    review=analyse(rows,now)
    start=(now.date()-timedelta(days=DAYS-1)).isoformat()
    end=now.date().isoformat()
    events={}
    sources=0
    for name in ("af_r4_quotes_shadow.sqlite3","af_r4_near_shadow.sqlite3"):
        path=root/name
        if not path.is_file():continue
        with closing(_ro(path)) as db:
            if not _has(db,"identity_diagnostics"):continue
            sources+=1
            for row in db.execute("SELECT id,day,reason FROM identity_diagnostics WHERE day BETWEEN ? AND ?",(start,end)):
                events.setdefault((row["id"],row["day"]),set()).add(row["reason"])
    by_liga=defaultdict(set)
    by_team=defaultdict(set)
    for (l,t,cat),_ in review["leagues"]:
        by_liga[str(l)].add((str(l),str(t),cat))
    for (l,t,cat,a,o),n,d,an,on in review["teams"]:
        by_team[(str(l),str(a))].add((str(l),str(t),cat))
    results=[]
    missing=0
    with closing(_ro(r3)) as db:
        if not _has(db,"predictions"):return None
        for p in db.execute("SELECT id,day,liga,home,away,name,league FROM predictions WHERE day BETWEEN ? AND ? ORDER BY day DESC,rank,id",(start,end)):
            key=(p["id"],p["day"])
            if key not in events:continue
            l=str(p["liga"])
            scopes=by_liga[l]
            home=by_team[(l,str(p["home"]))]&scopes
            away=by_team[(l,str(p["away"]))]&scopes
            state=("both" if home&away else "one_or_separate" if home or away
                   else "league_only" if scopes else "none")
            results.append((dict(p),sorted(events[key]),state,home,away))
            del events[key]
    missing=len(events)
    return dict(results=results,missing=missing,sources=sources,start=start,end=end,
                teams=len(review["teams"]),leagues=len(review["leagues"]))

def report(root,page=1,now=None):
    now=now or datetime.now(TZ)
    s=inspect(root,now)
    title="M1-R / R4 — revisão dirigida | OWNER SHADOW"
    if s is None:return title+"\nArquivo local indisponível. Zero pedidos."
    rr=s["results"]
    c=Counter(x[2] for x in rr)
    labels={"both":"duas equipas no mesmo contexto","one_or_separate":"pista parcial/contextos distintos",
            "league_only":"só liga","none":"sem evidência elegível"}
    pages=max(1,(len(rr)+PAGE_SIZE-1)//PAGE_SIZE)
    lines=[title,f"{s['start']} a {s['end']} | fontes R4 {s['sources']}/2",
           f"Falhas com diagnóstico e R3 correspondente: {len(rr)} | sem R3 {s['missing']}",
           f"M1-R atual: {s['leagues']} contextos | {s['teams']} equipas",
           " | ".join(f"{labels[k]}: {c[k]}" for k in labels),
           f"Página {page}/{pages}"]
    for p,reasons,state,home,away in rr[(page-1)*PAGE_SIZE:page*PAGE_SIZE]:
        lines.append(f"• {p['day']} AF {p['id']} {_short(p['name'],55)} | liga {p['liga']} | {labels[state]}")
        lines.append("  "+_short("; ".join(reasons),110))
    if not rr:lines.append("Sem falhas cruzáveis nesta janela; não prova ausência de falhas.")
    lines.append("Evidência atual, não reconstituição à data da tentativa. Mesmo duas equipas não validam o evento, mercado ou preço.")
    lines.append("Zero pedidos. Sem aprovações, alterações ao R4 ou previsões.")
    return "\n".join(lines)
