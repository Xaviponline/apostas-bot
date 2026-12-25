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

def inspect(root,now,*,include_audit=False):
    now=now.astimezone(TZ)
    root=Path(root)
    rows=_history(root/"af_mapa_shadow.sqlite3")
    r3=root/"af_r3_recovery_shadow.sqlite3"
    if rows is None or not r3.is_file():return None
    review=analyse(rows,now,include_audit=True) if include_audit else analyse(rows,now)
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
    result=dict(results=results,missing=missing,sources=sources,start=start,end=end,
                teams=len(review["teams"]),leagues=len(review["leagues"]))
    if include_audit:result["audit"]=review["audit"]
    return result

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


def support(root,now):
    """Classify exact AF league/team evidence; never infer or approve aliases."""
    from api_football_mapa_shadow import _id
    s=inspect(root,now,include_audit=True)
    if s is None:return None
    targets=Counter()
    leagues=Counter()
    league_names={}
    eligible=set()
    for p,reasons,state,home,away in s["results"]:
        l=_id(p["liga"])
        leagues[l]+=1
        league_names.setdefault(l,_short(p["league"],42))
        for side,scopes in (("home",home),("away",away)):
            a=_id(p[side])
            targets[l,a]+=1
            if scopes:eligible.add((l,a))
    by_team=defaultdict(set)
    for l,a in targets:by_team[a].add(l)
    local=defaultdict(Counter)
    elsewhere=set()
    for row,status in s["audit"]:
        l=_id(row.get("af_liga"))
        for a in {_id(row.get("af_home")),_id(row.get("af_away"))}:
            for target_l in by_team.get(a,()):
                key=(target_l,a)
                if target_l!=l:
                    elsewhere.add(key)
                else:
                    local[key][status]+=1
    counts=Counter()
    entries=[]
    for key,n in targets.items():
        c=local[key]
        if key in eligible:state="elegível"
        elif c["accepted"]:state="suporte abaixo do gate"
        elif c:state="sem observação apta"
        elif key in elsewhere:state="só outra liga"
        else:state="sem observação M1"
        counts[state]+=1
        entries.append((key,n,state,c))
    entries.sort(key=lambda x:(-x[1],x[0]))
    return dict(s,entries=entries,counts=counts,league_counts=leagues,league_names=league_names)

def report_support(root,page=1,now=None):
    s=support(root,now or datetime.now(TZ))
    title="M1-R / R4 — suporte dirigido | OWNER SHADOW"
    if s is None:return title+"\nArquivo local indisponível. Zero pedidos."
    entries=s["entries"]
    pages=max(1,(len(entries)+PAGE_SIZE-1)//PAGE_SIZE)
    lines=[title,f"{s['start']} a {s['end']} | fontes {s['sources']}/2",
           f"Falhas com R3 {len(s['results'])} | sem R3 {s['missing']} | equipas/contexto AF distintos {len(entries)}",
           "Estados: "+(" | ".join(f"{k}: {v}" for k,v in sorted(s["counts"].items())) or "sem registos"),
           "Ligas mais frequentes (falhas):"]
    for l,n in s["league_counts"].most_common(6):
        lines.append(f"• AF {l} {s['league_names'][l]}: {n}")
    lines.append(f"Equipas por recorrência — página {page}/{pages}")
    for (l,a),n,state,c in entries[(page-1)*PAGE_SIZE:page*PAGE_SIZE]:
        lines.append(f"• AF {l}/{a} | {n} falhas | {state}")
        lines.append(f"  Observações M1: aptas {c['accepted']} | inválidas {c['invalid']} | conflito {c['conflict']} | repetidas {c['duplicate']}")
    lines.extend(["ID exato AF liga/equipa. Estados por equipa, não por evento.",
                  "Aptas = pares distintos aceites na revisão M1-R, não aprovação. Gate inclui contexto OP/categoria, dias e suporte de liga.",
                  "Inválidas inclui janela, contexto ou dados; a evidência é atual, não à data da tentativa.",
                  "Zero pedidos. Sem aprovações ou alterações ao R4."])
    return "\n".join(lines)
