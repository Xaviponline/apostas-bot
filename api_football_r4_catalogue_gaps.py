"""G1: prospective catalogue-gap audit; no mappings or provider calls."""
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path
import json
import sqlite3

from fonte_api_football_shadow import TZ
from api_football_identidade_shadow import _par_controlado,_contexto_incompativel
from api_football_painel_aliases_shadow import _tokens
from api_football_mapa_shadow import _id
from odds_identidade_guard import verificar_hora_fixture

START=date(2026,12,25)
END=date(2027,1,23)
MAX_BYTES=1000000
MAX_TARGETS=1000
STATES=("par M1","par M1 sem IDs equipas","ID AF duplicado/inválido",
        "par controlado sem hora/dia compatível","contexto incompatível",
        "ambiguidade/IDs/veto M1","pista dois nomes","pista um nome","sem pista controlada")

def archive_path(m1_path):
    p=Path(m1_path)
    return p.with_name("af_r4_catalogue_gaps_shadow.sqlite3")

def _op_time(item,now,alvo):
    try:
        dt=datetime.fromisoformat(str(item.get("startTime") or "").replace("Z","+00:00"))
        return dt.utcoffset() is not None and dt>now and dt.astimezone(TZ).date()==alvo
    except (TypeError,ValueError,OverflowError):
        return False

def classify(jogos,fixtures,stamp,alvo,ids_af,safe_rows,targets):
    """Same catalogue, ordered names; token clues never establish identity."""
    if len(jogos)>2500 or len(fixtures)>20000 or len(targets)>MAX_TARGETS:
        raise ValueError("G1 bounds")
    leagues={l for l,a in targets}
    exact=defaultdict(list)
    home=defaultdict(set)
    away=defaultdict(set)
    items={}
    for n,i in enumerate(fixtures):
        if not isinstance(i,dict):continue
        par=_par_controlado(i.get("participant1Name"),i.get("participant2Name"))
        if par is not None:exact[par].append(i)
        if not _op_time(i,stamp,alvo):continue
        items[n]=i
        for t in _tokens(i.get("participant1Name") or ""):home[t].add(n)
        for t in _tokens(i.get("participant2Name") or ""):away[t].add(n)
    safe={str(row[0]):row for row in safe_rows}
    seen={}
    present=set()
    records=[]
    for j in jogos:
        l=str(j["liga_codigo"])
        if l not in leagues:continue
        a=str(j["event_id"])
        keys={(l,str(j["casa_id"])),(l,str(j["fora_id"]))}&targets
        present.update(keys)
        if a in seen:
            if keys:seen[a]["target"]=True
            continue
        if not _id(j["event_id"]) or ids_af[j["event_id"]]!=1:
            state=STATES[2]
        elif a in safe:
            row=safe[a]
            state=STATES[0] if row[8] and row[9] else STATES[1]
        else:
            par=_par_controlado(j.get("casa"),j.get("fora"))
            cand=exact.get(par,[]) if par is not None else []
            if cand:
                timely=[i for i in cand if _op_time(i,stamp,alvo) and
                        verificar_hora_fixture(j["timestamp"],i.get("startTime"),True)[0]]
                state=(STATES[3] if not timely else STATES[4] if
                       not any(not _contexto_incompativel(j,i) for i in timely) else STATES[5])
            else:
                h=set().union(*(home.get(t,set()) for t in _tokens(j.get("casa") or "")))
                f=set().union(*(away.get(t,set()) for t in _tokens(j.get("fora") or "")))
                def plausible(n):
                    i=items[n]
                    return (verificar_hora_fixture(j["timestamp"],i.get("startTime"),True)[0]
                            and not _contexto_incompativel(j,i))
                if any(plausible(n) for n in h&f):state=STATES[6]
                elif any(plausible(n) for n in h|f):state=STATES[7]
                else:state=STATES[8]
        record={"id":a,"liga":l,"target":bool(keys),"state":state}
        records.append(record)
        seen[a]=record
    return {"targets":len(targets),"present":len(present),"records":records}

def capture(m1_path,jogos,fixtures,stamp,alvo,ids_af,safe_rows,now=None):
    """Called after the original M1 commit. Separate bounded archive."""
    now=now or datetime.now(TZ)
    if now.utcoffset() is None or stamp.utcoffset() is None:return False
    now=now.astimezone(TZ);stamp=stamp.astimezone(TZ)
    if not START<=stamp.date()<=END or not stamp<=now or now.date()!=stamp.date() or alvo!=stamp.date()+timedelta(days=1):
        return False
    from api_football_m1_r4_review import support
    s=support(Path(m1_path).parent,now)
    if s is None:return False
    targets={k for k,n,state,c in s["entries"] if state!="elegível"}
    # A complete round with no targets is still informative.
    payload=classify(jogos,fixtures,stamp,alvo,ids_af,safe_rows,targets)
    payload.update({"source_af":len(jogos),"source_op":len(fixtures),"captured":now.isoformat()})
    raw=json.dumps(payload,ensure_ascii=False,separators=(",",":"),sort_keys=True)
    if len(raw.encode("utf-8"))>MAX_BYTES:raise ValueError("G1 archive cap")
    with closing(sqlite3.connect(str(archive_path(m1_path)),timeout=1)) as db,db:
        db.execute("CREATE TABLE IF NOT EXISTS rounds(day TEXT PRIMARY KEY,payload TEXT NOT NULL)")
        cur=db.execute("INSERT OR IGNORE INTO rounds VALUES(?,?)",(alvo.isoformat(),raw))
        inserted=cur.rowcount==1
    if inserted:
        try:
            from api_football_r4_candidate_evidence import capture as capture_g2
            capture_g2(m1_path,jogos,fixtures,stamp,alvo,ids_af,safe_rows,payload,s["audit"],now)
        except Exception:
            import logging
            logging.warning("AF_MAPA_SHADOW | auditoria G2 indisponível; G1 preservado")
    return inserted

def report(m1_path):
    path=archive_path(m1_path)
    title="G1 — lacunas de catálogo dirigidas | OWNER SHADOW"
    if not path.is_file():return title+"\nSem rondas recolhidas. Zero pedidos."
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=1)) as db:
        rounds=db.execute("SELECT day,payload FROM rounds ORDER BY day").fetchall()
    if not rounds:return title+"\nSem rondas recolhidas. Zero pedidos."
    if len(rounds)>30:raise ValueError("G1 rounds cap")
    day,raw=rounds[-1]
    latest=json.loads(raw)
    total=Counter()
    target_total=Counter()
    for _,data in rounds:
        for x in json.loads(data)["records"]:
            total[x["state"]]+=1
            if x["target"]:target_total[x["state"]]+=1
    current=Counter(x["state"] for x in latest["records"] if x["target"])
    lines=[title,f"Rondas {len(rounds)}/30 | última {day}",
           f"Catálogo última: AF elegíveis {latest['source_af']} | OP recebidos {latest['source_op']}",
           f"Equipas/contextos alvo presentes AF {latest['present']}/{latest['targets']} | ausentes do conjunto AF elegível {latest['targets']-latest['present']}",
           "Eventos com equipas alvo: última / acumulado; todos eventos em ligas alvo acumulado"]
    for state in STATES:
        lines.append(f"• {state}: {current[state]}/{target_total[state]} | {total[state]}")
    lines.extend(["Alvos móveis: equipas/liga AF de falhas R4 recentes sem suporte elegível; contagens por ronda, possíveis revisitas.",
                  "Ausente AF = não elegível no catálogo recebido; sem pista não prova ausência OP. Pistas por tokens ordenados/hora/contexto, não identidade.",
                  "Par M1 = candidato de catálogo, não aprovação. Sem alterações a odds, M1, R4 ou modelos. Zero pedidos adicionais."])
    return "\n".join(lines)
