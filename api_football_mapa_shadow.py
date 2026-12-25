"""Persistent catalogue evidence ONLY. Never supplies IDs to production.
One serial owner-activated round per Lisbon day, tomorrow's catalogue.
Two ordered team names, context and time are necessary; missing IDs are not
inferred. One-side hints and historic aliases do not create observations.
"""
from collections import Counter,defaultdict
from contextlib import closing
from datetime import datetime
from pathlib import Path
import logging
import re
import sqlite3

from fonte_api_football_shadow import TZ
from api_football_identidade_shadow import (
    comparar_catalogos,_contexto_incompativel,_par,categoria,
    relatorio_identidade_shadow)
from odds_identidade_guard import _normalizar

VERSION="M1"
CAP=60000
MIN_FIXTURES=6
MIN_DAYS=3
MIN_EXACT=2

def _id(x):
    if type(x) not in (str,int): return None
    s=str(x).strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}",s) or s=="0": return None
    return s

def _name(x):
    return " ".join(str(x or "").split())[:160]

def _db(path,create=False):
    if not create and not Path(path).is_file(): return None
    db=sqlite3.connect(str(path),timeout=5)
    db.row_factory=sqlite3.Row
    if create:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY,v TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS runs(day TEXT PRIMARY KEY,state TEXT NOT NULL,
            af INTEGER,op INTEGER,accepted INTEGER,rejected INTEGER);
        CREATE TABLE IF NOT EXISTS observations(
            af TEXT NOT NULL, op TEXT NOT NULL, day TEXT NOT NULL,
            captured TEXT NOT NULL, af_liga INTEGER NOT NULL, op_liga TEXT NOT NULL,
            af_home INTEGER NOT NULL, af_away INTEGER NOT NULL,
            op_home TEXT, op_away TEXT, af_hname TEXT, af_aname TEXT,
            op_hname TEXT, op_aname TEXT, af_lname TEXT, op_lname TEXT,
            category TEXT NOT NULL, exact INTEGER NOT NULL, country_equal INTEGER NOT NULL,
            af_ko REAL NOT NULL, op_ko TEXT NOT NULL,
            PRIMARY KEY(af,op,day));
        CREATE INDEX IF NOT EXISTS obs_op ON observations(op);
        CREATE INDEX IF NOT EXISTS obs_ligas ON observations(af_liga,op_liga);
        """)
        db.commit()
    return db

def _version(db):
    r=db.execute("SELECT v FROM meta WHERE k='version'").fetchone()
    return r[0] if r else None

def _safe_pairs(jogos,fixtures,now,alvo,ids_af):
    pares=[]
    comparar_catalogos(jogos,fixtures,now,alvo,controlado=True,pares=pares)
    ids_op=Counter(_id(i.get("fixtureId")) for i in fixtures if isinstance(i,dict))
    out=[]
    rejected=0
    for j,i in pares:
        aid=_id(j.get("event_id"))
        oid=_id(i.get("fixtureId"))
        tid=_id(i.get("tournamentId"))
        if not aid or not oid or not tid or ids_af[j["event_id"]]!=1 or ids_op[oid]!=1 or _contexto_incompativel(j,i):
            rejected+=1
            continue
        pa,pb=_par(j["casa"],j["fora"]),_par(i.get("participant1Name"),i.get("participant2Name"))
        country_a=_normalizar(j.get("pais"))
        country_b=_normalizar(i.get("tournamentCountryName") or i.get("countryName"))
        country_equal=bool(country_a and country_a not in {"desconhecido","world","international"} and country_a==country_b)
        ph,pf=_id(i.get("participant1Id")),_id(i.get("participant2Id"))
        if ph==pf: ph=pf=None
        out.append((aid,oid,alvo.isoformat(),now.isoformat(),j["liga_codigo"],tid,
            j["casa_id"],j["fora_id"],ph,pf,_name(j["casa"]),_name(j["fora"]),
            _name(i.get("participant1Name")),_name(i.get("participant2Name")),
            _name(j["liga"]),_name(i.get("tournamentName")),categoria(j),int(pa is not None and pa==pb),
            int(country_equal),j["timestamp"],str(i["startTime"])[:80]))
    return out,rejected

def _unique_pairs(rows,left,right):
    a,b=defaultdict(set),defaultdict(set)
    for r in rows:
        x,y=r[left],r[right]
        if x is not None and y is not None:
            a[x].add(y); b[y].add(x)
    return a,b

def _stats(db):
    rows=db.execute("SELECT * FROM observations ORDER BY day,af,op").fetchall()
    # Quarantine conflicting fixture IDs globally. For a repeated fixture pair
    # use only its first observation; rescheduling cannot inflate day support.
    af,op=_unique_pairs(rows,"af","op")
    unique={}
    for r in rows:
        if len(af[r["af"]])!=1 or len(op[r["op"]])!=1: continue
        unique.setdefault((r["af"],r["op"]),r)
    evidence=list(unique.values())
    # Conflicts in any stored observation veto a league hypothesis, even if
    # the fixture itself was later quarantined.
    la,lo=_unique_pairs(rows,"af_liga","op_liga")
    groups=defaultdict(list)
    for r in evidence: groups[(r["af_liga"],r["op_liga"])].append(r)
    review=[]
    for (a,o),rr in groups.items():
        days=len({r["day"] for r in rr})
        exact=sum(r["exact"] for r in rr)
        if len(la[a])==len(lo[o])==1 and len(rr)>=MIN_FIXTURES and days>=MIN_DAYS and exact>=MIN_EXACT:
            review.append((a,o,len(rr),days,exact))
    review.sort(key=lambda r:(-r[2],r[0],r[1]))
    # Team evidence scoped to the league pair: never merge team IDs or
    # transfer aliases to another league, sex or age category.
    teams=defaultdict(list)
    for r in rows:
        scope=(r["af_liga"],r["op_liga"],r["category"])
        for side in ("home","away"):
            if r["op_"+side]:
                teams[scope].append((r["af_"+side],r["op_"+side],r["af"],r["day"],
                                     r["af_hname" if side=="home" else "af_aname"],
                                     r["op_hname" if side=="home" else "op_aname"],(r["af"],r["op"]) in unique))
    team_review=team_conflict=0
    for scope,tt in teams.items():
        ta,to=defaultdict(set),defaultdict(set)
        pairs=defaultdict(dict)
        for a,o,f,d,an,on,eligible in sorted(tt,key=lambda t:t[3]):
            ta[a].add(o);to[o].add(a)
            if eligible: pairs[(a,o)].setdefault(f,d)
        team_conflict+=sum(len(v)>1 for v in ta.values())+sum(len(v)>1 for v in to.values())
        if len(la[scope[0]])!=1 or len(lo[scope[1]])!=1: continue
        for (a,o),events in pairs.items():
            if len(ta[a])==len(to[o])==1 and len(events)>=3 and len(set(events.values()))>=MIN_DAYS:
                team_review+=1
    return {"observations":len(rows),"unique":len(evidence),
        "fixture_conflict":sum(len(v)>1 for v in af.values())+sum(len(v)>1 for v in op.values()),
        "league_pairs":len(groups),"league_conflict":sum(len(v)>1 for v in la.values())+sum(len(v)>1 for v in lo.values()),
        "review":review,"team_review":team_review,"team_conflict":team_conflict,
        "exact":sum(r["exact"] for r in evidence),"country_equal":sum(r["country_equal"] for r in evidence),
        "team_ids":sum(bool(r["op_home"] and r["op_away"]) for r in evidence)}

def _report(db):
    s=_stats(db)
    runs=Counter({r[0]:r[1] for r in db.execute("SELECT state,count(*) FROM runs GROUP BY state")})
    lines=["📚 MAPA M1 — EVIDÊNCIAS ACUMULADAS | SHADOW",
        f"📅 Rondas completas {runs['complete']} | incompletas {runs['running']+runs['failed']}",
        f"🔗 Observações {s['observations']}/{CAP} | pares de eventos únicos sem conflito {s['unique']} | nomes exatos {s['exact']}",
        f"🌍 País explicitamente igual {s['country_equal']} | com ambos IDs OP de equipas {s['team_ids']}",
        f"🏆 Pares de liga observados {s['league_pairs']} | elegíveis para revisão {len(s['review'])}",
        f"👥 Pares de equipa elegíveis para revisão (por contexto) {s['team_review']}",
        f"🚫 IDs em conflito AF/OP: eventos {s['fixture_conflict']} | ligas {s['league_conflict']} | equipas {s['team_conflict']}",
        "📋 Revisão liga: ≥6 eventos distintos, ≥3 dias distintos, ≥2 nomes exatos, sem alternativas observadas.",
        "📋 Revisão equipa: ≥3 eventos e ≥3 dias, IDs exclusivos dentro do contexto de liga/categoria.",
        "⚠️ Evidência de catálogo, não identidade comprovada; nenhum mapeamento aprovado."]
    for a,o,n,d,e in s["review"][:10]:
        lines.append(f"• AF {a} ↔ OP {o}: {n} jogos | {d} dias | {e} exatos")
    if s["observations"]>=CAP or db.execute("SELECT 1 FROM meta WHERE k='cap_reached'").fetchone(): lines.append("⛔ Limite de armazenamento atingido; recolha suspensa.")
    return "\n".join(lines)

def relatorio_mapa(path):
    if not Path(path).is_file(): return "ℹ️ Mapa M1 não ativado. Usa /api_football_mapa_iniciar."
    with closing(_db(path)) as db:
        if _version(db)!=VERSION: return "⛔ Base M1 incompatível."
        return _report(db)

def devido_mapa(path,now):
    if not Path(path).is_file(): return False
    with closing(_db(path)) as db:
        return (_version(db)==VERSION and
            not db.execute("SELECT 1 FROM meta WHERE k='cap_reached'").fetchone() and
            db.execute("SELECT count(*) FROM observations").fetchone()[0]<CAP and
            not db.execute("SELECT 1 FROM runs WHERE day=?",(now.date().isoformat(),)).fetchone())

def executar_mapa(path,odds,permite,ativar=False,agora=None,sessao=None):
    now=agora or datetime.now(TZ)
    if now.utcoffset() is None: return "⛔ Data sem fuso."
    now=now.astimezone(TZ)
    if not ativar and not Path(path).is_file(): return "ℹ️ Mapa M1 não ativado."
    try:
        with closing(_db(path,create=ativar)) as db:
            if ativar:
                with db: db.execute("INSERT OR IGNORE INTO meta VALUES('version',?)",(VERSION,))
            if _version(db)!=VERSION: return "⛔ Base M1 incompatível."
            if db.execute("SELECT count(*) FROM observations").fetchone()[0]>=CAP or db.execute("SELECT 1 FROM meta WHERE k='cap_reached'").fetchone(): return _report(db)
            dia=now.date().isoformat()
            with db:
                c=db.execute("INSERT OR IGNORE INTO runs(day,state) VALUES(?,'running')",(dia,))
            if c.rowcount!=1: return "ℹ️ Ronda M1 já tentada hoje; zero pedidos repetidos.\n"+_report(db)
            def recolher(jogos,fixtures,stamp,alvo,ids_af):
                rows,rejected=_safe_pairs(jogos,fixtures,stamp,alvo,ids_af)
                before=db.execute("SELECT count(*) FROM observations").fetchone()[0]
                if before+len(rows)>CAP:
                    with db: db.execute("INSERT OR IGNORE INTO meta VALUES('cap_reached','1')")
                    return ["⛔ Limite de armazenamento; ronda não gravada."]
                with db:
                    db.executemany("INSERT OR IGNORE INTO observations VALUES("+",".join("?" for _ in range(21))+")",rows)
                    after=db.execute("SELECT count(*) FROM observations").fetchone()[0]
                    db.execute("UPDATE runs SET state='complete',af=?,op=?,accepted=?,rejected=? WHERE day=?",
                               (len(jogos),len(fixtures),after-before,rejected,dia))
                lines=[f"📆 {alvo} | AF {len(jogos)} | OP {len(fixtures)} | novas observações {after-before}",
                        f"🚫 Candidatos rejeitados adicionalmente por IDs/contexto: {rejected}"]
                try:
                    from api_football_r4_catalogue_gaps import capture
                    if capture(path,jogos,fixtures,stamp,alvo,ids_af,rows):
                        lines.append("G1: auditoria dirigida recolhida; zero pedidos adicionais.")
                except Exception:
                    logging.warning("AF_MAPA_SHADOW | auditoria G1 indisponível; M1 preservado")
                return lines
            try:
                result=relatorio_identidade_shadow(odds,permite,agora=now,sessao=sessao,recolher=recolher)
            finally:
                with db: db.execute("UPDATE runs SET state='failed' WHERE day=? AND state='running'",(dia,))
            summary=_report(db)
            try:
                from api_football_m1_review_shadow import analyse
                review=analyse([dict(r) for r in db.execute("SELECT * FROM observations")],now)
                summary+=f"\n🔎 M1-R (dias anteriores, hora ≤5 min): {len(review['leagues'])} ligas/contextos | {len(review['teams'])} equipas | {len(review['conflicts'])} conflitos."
                summary+="\nRevisão privada: /api_football_mapa_revisao. Zero pedidos adicionais."
            except Exception:
                logging.warning("AF_MAPA_SHADOW | revisão local indisponível")
            return result+"\n"+summary
    except Exception as exc:
        logging.warning("AF_MAPA_SHADOW | falha tipo=%s",type(exc).__name__)
        return "⚠️ Mapa M1 indisponível ("+type(exc).__name__+"). Registos anteriores preservados; sem alterações oficiais."
