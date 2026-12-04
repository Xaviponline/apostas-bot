"""B2 shadow-only market metadata diagnostics. No odds or raw payload storage.
Use documented football sport filter; preserve last verified catalogue when
refresh fails, but never silently use stale metadata for fresh conclusions.
"""
from collections import Counter
from datetime import datetime
import json
from math import isfinite
import sqlite3

from api_football_mapa_shadow import _id
from odds_identidade_guard import _normalizar

MAX_ROWS=200000
MAX_FOOTBALL=50000
TTL=24*3600
SPORT=10
# Only recognised structural key names, never arbitrary keys/values or API errors.
KEYS=("markets","data","response","result","error","errors","message","marketId","marketName","sportId","outcomes","period","bookmakerOdds","fixtureId","hasOdds")

def shape(raw):
    kind=type(raw).__name__
    if isinstance(raw,list):
        first=next((x for x in raw[:10] if isinstance(x,dict)),{})
        return f"lista {len(raw)} | campos conhecidos: "+(",".join(k for k in KEYS if k in first) or "nenhum")
    if isinstance(raw,dict):
        return f"objeto {len(raw)} | campos conhecidos: "+(",".join(k for k in KEYS if k in raw) or "nenhum")
    return kind

def parse(raw):
    """Only documented list, or explicitly labelled single list envelope.
    Require positive football sport ID, labels and unique IDs. Unknown or
    missing sport is not assumed to be soccer even on filtered query."""
    diag=Counter()
    form=shape(raw)
    if isinstance(raw,dict):
        keys=[k for k in ("markets","data","response","result") if isinstance(raw.get(k),list)]
        if len(keys)!=1 or raw.get("error") or raw.get("errors"):
            return {},form,diag
        form+=" | envelope "+keys[0]
        raw=raw[keys[0]]
    if not isinstance(raw,list):return {},form,diag
    diag["rows"]=len(raw)
    if len(raw)>MAX_ROWS:
        diag["limit"]=1
        return {},form,diag
    out={};seen=set();dupes=set()
    for m in raw:
        if not isinstance(m,dict):
            diag["invalid"]+=1;continue
        sport=_id(m.get("sportId"))
        if sport!=str(SPORT):
            diag["other sport" if sport else "missing sport"]+=1
            continue
        diag["football"]+=1
        mid=_id(m.get("marketId"))
        if not mid:
            diag["invalid"]+=1;continue
        if mid in seen:dupes.add(mid)
        seen.add(mid)
        name=m.get("marketName")
        period=m.get("period")
        prop=m.get("playerProp")
        oo=m.get("outcomes")
        if not isinstance(name,str) or not name.strip() or len(name)>200 or not isinstance(period,str) or not period.strip() or len(period)>80 or type(prop) is not bool or not isinstance(oo,list) or not 1<=len(oo)<=100:
            diag["invalid"]+=1;continue
        outcomes={};bad=False
        for o in oo:
            if not isinstance(o,dict):bad=True;break
            oid=_id(o.get("outcomeId"));label=o.get("outcomeName")
            if not oid or oid in outcomes or not isinstance(label,str) or not label.strip() or len(label)>200:
                bad=True;break
            outcomes[oid]=label.strip()
        if bad:
            diag["invalid outcomes"]+=1;continue
        line=m.get("handicap")
        if type(line) not in (int,float,str) or isinstance(line,bool):line=None
        if line is not None:
            try:line=float(line)
            except (TypeError,ValueError,OverflowError):line=None
            if line is not None and not isfinite(line):line=None
        out[mid]={"name":name.strip(),"period":period.strip(),"playerProp":prop,"handicap":line,"outcomes":outcomes}
    for mid in dupes:out.pop(mid,None)
    diag["duplicates"]=len(dupes)
    if diag["football"]>MAX_FOOTBALL:
        diag["limit"]=1
        return {},form,diag
    return out,form,diag

def cache_schema(db):
    db.execute("CREATE TABLE IF NOT EXISTS b2_catalogue(id INTEGER PRIMARY KEY CHECK(id=1), captured TEXT NOT NULL, metadata TEXT NOT NULL)")

def load_cache(db,now):
    row=db.execute("SELECT captured,metadata FROM b2_catalogue WHERE id=1").fetchone()
    if not row:return {},None
    stamp=datetime.fromisoformat(row[0])
    age=(now-stamp).total_seconds()
    if not 0<=age<=TTL:return {},age
    data=json.loads(row[1])
    if not isinstance(data,dict) or len(data)>MAX_FOOTBALL:return {},age
    return data,age

def store_cache(db,now,data):
    if not data:return
    with db:
        db.execute("INSERT OR REPLACE INTO b2_catalogue VALUES(1,?,?)",(now.isoformat(),json.dumps(data,ensure_ascii=False,allow_nan=False)))

def report_category(jogos,fixtures,pairs):
    """Category name is not necessarily a country; only report equality
    with AF country as category evidence, no retrospective rewrites."""
    af={_id(j.get("event_id")):j for j in jogos}
    op={_id(i.get("fixtureId")):i for i in fixtures if isinstance(i,dict)}
    c=Counter()
    for r in pairs:
        j,i=af[r[0]],op[r[1]]
        a=_normalizar(j.get("pais"));b=_normalizar(i.get("categoryName"))
        if b:c["present"]+=1
        if a and a not in {"world","international","desconhecido"} and a==b:c["equal"]+=1
        elif b and a and a not in {"world","international","desconhecido"}:c["different"]+=1
    return f"🌍 Categoria OP: presente {c['present']}/{len(pairs)} | igual ao país AF {c['equal']} | diferente {c['different']} (categoria não é necessariamente país)."

def missing_books(data):
    if "bookmakerOdds" not in data:
        if data.get("hasOdds") is False:return "sem flag de odds e sem campo bookmakerOdds"
        return "campo bookmakerOdds ausente"
    if data["bookmakerOdds"] is None:return "bookmakerOdds nulo"
    return "bookmakerOdds tipo inesperado"
