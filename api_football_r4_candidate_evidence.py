"""G2: candidate-level evidence from the live G1 catalogue. No ID approval."""
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path
import json
import sqlite3

from fonte_api_football_shadow import TZ
from api_football_identidade_shadow import _contexto_incompativel,categoria
from api_football_painel_aliases_shadow import _tokens
from api_football_mapa_shadow import _id
from api_football_m1_review_shadow import ConflictIndex
from odds_identidade_guard import _normalizar,_instante_iso,verificar_hora_fixture

START=date(2026,12,26)
END=date(2027,1,23)
MAX_BYTES=2000000
MAX_EVENTS=500
MAX_CANDIDATES=12
PAGE=3

def path_for(path):
    return Path(path).with_name("af_r4_candidate_evidence_shadow.sqlite3")

def _text(x,n=72):
    return " ".join(str(x or "").split())[:n]

def _jaccard(a,b):
    return round(len(a&b)/len(a|b),4) if a and b else 0.0

def _country(j,i):
    a=_normalizar(j.get("pais"))
    b=_normalizar(i.get("tournamentCountryName") or i.get("countryName"))
    unknown={"","desconhecido","world","international"}
    return "unknown" if a in unknown or b in unknown else "equal" if a==b else "different"

def build(jogos,fixtures,stamp,alvo,ids_af,safe_rows,g1,audit):
    """Freeze alternatives, including competition from all eligible AF games.
    M1 pairs are reference controls, not independently confirmed labels.
    """
    from api_football_r4_catalogue_gaps import _op_time,STATES
    if len(jogos)>2500 or len(fixtures)>20000 or len(audit)>60000:
        raise ValueError("G2 input cap")
    selected={x["id"]:x["state"] for x in g1["records"] if x["target"] and
              x["state"] in (STATES[0],STATES[6])}
    if len(selected)>MAX_EVENTS:raise ValueError("G2 event cap")
    history=[r for r,status in audit]
    idx=ConflictIndex(history)
    # Only prior-day accepted observations count as historical support.
    leagues=defaultdict(set);teams=defaultdict(set)
    for row,status in audit:
        if status!="accepted" or row["day"]>=stamp.date().isoformat():continue
        scope=(_id(row["af_liga"]),_id(row["op_liga"]),row["category"])
        event=(_id(row["af"]),_id(row["op"]),row["day"])
        leagues[scope].add(event)
        for side in ("home","away"):
            teams[scope,_id(row["af_"+side]),_id(row["op_"+side])].add(event)
    home=defaultdict(set);away=defaultdict(set);items={};by_op=defaultdict(set)
    op_counts=Counter(_id(i.get("fixtureId")) for i in fixtures if isinstance(i,dict))
    for n,i in enumerate(fixtures):
        if not isinstance(i,dict) or not _op_time(i,stamp,alvo):continue
        h=_tokens(i.get("participant1Name") or "")
        a=_tokens(i.get("participant2Name") or "")
        items[n]=(i,h,a)
        by_op[_id(i.get("fixtureId"))].add(n)
        for t in h:home[t].add(n)
        for t in a:away[t].add(n)
    safe={str(row[0]):_id(row[1]) for row in safe_rows}
    graph={};reverse=defaultdict(set);events={}
    for j in jogos:
        aid=str(j["event_id"])
        h=_tokens(j.get("casa") or "");a=_tokens(j.get("fora") or "")
        hp=set().union(*(home.get(t,set()) for t in h))
        ap=set().union(*(away.get(t,set()) for t in a))
        ns={n for n in hp&ap if verificar_hora_fixture(j["timestamp"],items[n][0].get("startTime"),True)[0]
            and not _contexto_incompativel(j,items[n][0])}
        if aid in safe:ns.update(by_op[safe[aid]])
        graph.setdefault(aid,set()).update(ns)
        events.setdefault(aid,(j,h,a))
        for n in ns:reverse[_id(items[n][0].get("fixtureId"))].add(aid)
    out=[]
    for aid,state in sorted(selected.items()):
        j,h,a=events[aid]
        candidates=graph[aid]
        detail=[]
        # Never silently pick one alternative if storage cap is exceeded.
        for n in sorted(candidates)[:MAX_CANDIDATES]:
            i,oh,oa=items[n]
            oid=_id(i.get("fixtureId"));lid=_id(i.get("tournamentId"))
            hid=_id(i.get("participant1Id"));tid=_id(i.get("participant2Id"))
            scope=(_id(j["liga_codigo"]),lid,categoria(j))
            gap=abs(j["timestamp"]-_instante_iso(i["startTime"]))
            veto=idx.reason(j,i)
            ids_ok=bool(oid and lid and hid and tid and hid!=tid and
                        ids_af[j["event_id"]]==1 and op_counts[oid]==1)
            hist=[len(leagues[scope]),len(teams[scope,_id(j["casa_id"]),hid]),
                  len(teams[scope,_id(j["fora_id"]),tid])]
            detail.append(dict(op=oid,league=lid,home=hid,away=tid,
                names=[_text(i.get("participant1Name")),_text(i.get("participant2Name"))],
                league_name=_text(i.get("tournamentName")),country=_text(i.get("tournamentCountryName") or i.get("countryName")),
                country_relation=_country(j,i),league_equal=bool(_normalizar(j.get("liga")) and
                    _normalizar(j.get("liga"))==_normalizar(i.get("tournamentName"))),
                seconds=round(gap,3),similarity=[_jaccard(h,oh),_jaccard(a,oa)],
                ids_ok=ids_ok,competitors=len(reverse[oid]),veto=veto,prior=hist,
                m1_control=bool(aid in safe and oid==safe[aid])))
        out.append(dict(af=aid,league=_id(j["liga_codigo"]),home=_id(j["casa_id"]),away=_id(j["fora_id"]),
            names=[_text(j.get("casa")),_text(j.get("fora"))],league_name=_text(j.get("liga")),
            country=_text(j.get("pais")),state=state,count=len(candidates),
            truncated=len(candidates)>MAX_CANDIDATES,candidates=detail))
    return out

def capture(path,jogos,fixtures,stamp,alvo,ids_af,safe_rows,g1,audit,now):
    if (now.utcoffset() is None or stamp.utcoffset() is None or
            not START<=stamp.astimezone(TZ).date()<=END or stamp>now or
            now.astimezone(TZ).date()!=stamp.astimezone(TZ).date() or
            alvo!=stamp.astimezone(TZ).date()+timedelta(days=1)):
        return False
    rows=build(jogos,fixtures,stamp,alvo,ids_af,safe_rows,g1,audit)
    payload=json.dumps({"captured":now.isoformat(),"rows":rows},ensure_ascii=False,separators=(",",":"),sort_keys=True)
    if len(payload.encode("utf-8"))>MAX_BYTES:raise ValueError("G2 archive cap")
    with closing(sqlite3.connect(path_for(path),timeout=1)) as db,db:
        db.execute("CREATE TABLE IF NOT EXISTS rounds(day TEXT PRIMARY KEY,payload TEXT NOT NULL)")
        cur=db.execute("INSERT OR IGNORE INTO rounds VALUES(?,?)",(alvo.isoformat(),payload))
        return cur.rowcount==1

def _summary(rows):
    c=Counter()
    for r in rows:
        c["events"]+=1
        if r["count"]==0:c["none"]+=1
        elif r["count"]>1:c["multiple"]+=1
        else:
            c["single"]+=1
            x=r["candidates"][0]
            if x["veto"]:c["veto"]+=1
            if (x["ids_ok"] and x["competitors"]==1 and x["seconds"]<=300 and not x["veto"]):
                c["screen"]+=1
                if x["country_relation"]=="equal":c["country"]+=1
                if x["prior"][0] and x["prior"][1] and x["prior"][2]:c["history"]+=1
        if r["truncated"]:c["truncated"]+=1
    return c

def report(path,page=0):
    title="G2 — candidatos de identidade | OWNER SHADOW"
    p=path_for(path)
    if not p.is_file():return title+"\nSem rondas recolhidas. Zero pedidos."
    with closing(sqlite3.connect(p.resolve().as_uri()+"?mode=ro",uri=True,timeout=1)) as db:
        rr=db.execute("SELECT day,payload FROM rounds ORDER BY day").fetchall()
    if not rr:return title+"\nSem rondas recolhidas. Zero pedidos."
    if len(rr)>29:raise ValueError("G2 round cap")
    day,data=rr[-1]
    latest=json.loads(data)["rows"]
    all_rows=[r for _,v in rr for r in json.loads(v)["rows"]]
    lines=[title,f"Rondas {len(rr)}/29 | última {day}"]
    for label,state in (("Pistas","pista dois nomes"),("Controlos M1","par M1")):
        s=_summary([r for r in all_rows if r["state"]==state])
        lines.append(f"{label}: {s['events']} | únicos {s['single']} | múltiplos {s['multiple']} | nenhum {s['none']} | truncados {s['truncated']}")
        lines.append(f"  Únicos com veto histórico/IDs {s['veto']} | triagem {s['screen']} | destes país explícito {s['country']} | suporte prévio liga+2 equipas {s['history']}")
    if page:
        rows=[r for r in latest if r["state"]=="pista dois nomes"]
        pages=max(1,(len(rows)+PAGE-1)//PAGE)
        lines.append(f"Pistas última ronda — página {page}/{pages}")
        for r in rows[(page-1)*PAGE:page*PAGE]:
            lines.append(f"• AF {r['af']} liga {r['league']} {_text(' vs '.join(r['names']),55)} | {r['count']} alternativas")
            # Full alternative details are archived; Telegram shows up to two.
            for x in r["candidates"][:2]:
                lines.append(f"  OP {x['op']} liga {x['league']} {_text(' vs '.join(x['names']),55)} | {x['seconds']/60:.1f}min | tokens {x['similarity']} | concorrentes {x['competitors']} | {x['veto'] or 'sem veto observado'}")
    lines.extend(["Triagem: candidato único, IDs válidos, não disputado, ≤5 min, sem veto histórico; não é aprovação nem validação independente.",
                  "Controlos M1 não são verdade de referência. País desconhecido não é igualdade; suporte não é gate. Contagens por ronda, possíveis revisitas.",
                  "Zero pedidos adicionais. Sem alterações aos mapeamentos, odds ou modelos."])
    return "\n".join(lines)
