"""A2 prospective alias hypothesis evidence (not confirmed identity).
Never feed observations back into M1 or eligibility. Exclude all source
sample dates; require distinct fixtures and dates, quarantine ID conflicts.
"""
from collections import defaultdict,Counter
from contextlib import closing
from datetime import datetime,date,timedelta
from pathlib import Path
import sqlite3

from fonte_api_football_shadow import TZ
from api_football_painel_aliases_shadow import diagnose,_history
from api_football_identidade_shadow import relatorio_identidade_shadow,categoria
from api_football_mapa_shadow import _id
from api_football_painel_shadow import _ro

ORIGIN=date(2026,12,5)
CAP=20000

def _db(path):
    db=sqlite3.connect(str(path),timeout=5)
    db.executescript("""CREATE TABLE IF NOT EXISTS runs(day TEXT PRIMARY KEY,report TEXT);
    CREATE TABLE IF NOT EXISTS obs(af TEXT,op TEXT,day TEXT,lid INTEGER,tid TEXT,
    category TEXT,ah INTEGER,ao TEXT,bh INTEGER,bo TEXT,PRIMARY KEY(af,op,day));""")
    return db

def _stats(rows):
    af,op,la,lo,ta,to=[defaultdict(set) for _ in range(6)]
    for a,o,d,l,t,c,h,x,b,y in rows:
        af[a].add(o);op[o].add(a);la[l].add(t);lo[t].add(l)
        for u,v in ((h,x),(b,y)):ta[l,t,c,u].add(v);to[l,t,c,v].add(u)
    groups=defaultdict(dict)
    for a,o,d,l,t,c,h,x,b,y in sorted(rows,key=lambda r:r[2]):
        if len(af[a])!=1 or len(op[o])!=1 or len(la[l])!=1 or len(lo[t])!=1:continue
        for u,v in ((h,x),(b,y)):
            if len(ta[l,t,c,u])==len(to[l,t,c,v])==1:
                groups[l,t,c,u,v].setdefault(a,d)
    review=sum(len(g)>=3 and len(set(g.values()))>=3 for g in groups.values())
    conflicts=sum(sum(len(v)>1 for v in m.values()) for m in (af,op,la,lo,ta,to))
    return len(groups),review,conflicts

def status(path):
    title="🧪 A2 — EVIDÊNCIAS PROSPETIVAS DE ALIASES"
    if not Path(path).is_file():return title+"\nℹ️ Ainda não ativado."
    try:
        with closing(_ro(path)) as db:
            rows=[tuple(r) for r in db.execute("SELECT * FROM obs")]
            n,review,conflicts=_stats(rows)
            count=db.execute("SELECT count(*) FROM runs").fetchone()[0]
        return "\n".join([title,f"📆 Jogos posteriores a {ORIGIN} | rondas {count}",
            f"📊 Observações {len(rows)} | eventos distintos {len({r[0] for r in rows})} | dias de jogos {len({r[2] for r in rows})}",
            f"🔗 Pares de equipas sem conflito {n} | ≥3 jogos e ≥3 dias: {review} | conflitos {conflicts}",
            "⚠️ Evidência prospetiva de hipóteses, não confirmação independente dos IDs. M1 continua separado; nenhuma promoção."])
    except Exception:return title+"\n⚠️ Base indisponível."

def due(path,now):
    if not Path(path).is_file() or now.date()+timedelta(days=1)<=ORIGIN:return False
    with closing(_ro(path)) as db:
        return db.execute("SELECT count(*) FROM obs").fetchone()[0]<CAP and not db.execute("SELECT 1 FROM runs WHERE day=?",(now.date().isoformat(),)).fetchone()

def run(path,m1path,odds,permite,prioridade,activate=False,agora=None,sessao=None):
    now=agora or datetime.now(TZ)
    if now.utcoffset() is None:return "⛔ Data sem fuso."
    now=now.astimezone(TZ);day=now.date().isoformat()
    if not activate and not Path(path).is_file():return "ℹ️ A2 não ativado."
    try:
        with closing(_db(path)) as db:
            if now.date()+timedelta(days=1)<=ORIGIN:return status(path)+"\nℹ️ Ativado; data de origem das hipóteses excluída."
            if db.execute("SELECT count(*) FROM obs").fetchone()[0]>=CAP:return status(path)
            if db.execute("SELECT 1 FROM runs WHERE day=?",(day,)).fetchone():return status(path)+"\n♻️ Ronda já reclamada."
            if prioridade() or not permite("ODDS_AUTO",44):return "⛔ A2: CLV prioritário/reserva."
            hist=_history(m1path)
            if hist is None:return "⛔ A2: M1 indisponível; sem recolha."
            with db:c=db.execute("INSERT OR IGNORE INTO runs VALUES(?,NULL)",(day,))
            if c.rowcount!=1:return status(path)
            def cb(jogos,fixtures,n,a,ids):
                obs=[]
                def collect(j,i,state):
                    if a<=ORIGIN:return
                    x,y=_id(i.get("participant1Id")),_id(i.get("participant2Id"))
                    if x and y and x!=y:
                        obs.append((_id(j["event_id"]),_id(i["fixtureId"]),a.isoformat(),j["liga_codigo"],_id(i["tournamentId"]),categoria(j),j["casa_id"],x,j["fora_id"],y))
                diagnose([],jogos,fixtures,n,a,ids,hist,collect=collect)
                before=db.execute("SELECT count(*) FROM obs").fetchone()[0]
                if before+len(obs)>CAP:return ["⛔ A2: limite de registos; ronda não gravada."]
                with db:db.executemany("INSERT OR IGNORE INTO obs VALUES(?,?,?,?,?,?,?,?,?,?)",obs)
                after=db.execute("SELECT count(*) FROM obs").fetchone()[0]
                return [f"📆 {a} | A2 novas observações {after-before} | zero odds."]
            report=relatorio_identidade_shadow(odds,lambda op,res:not prioridade() and permite(op,max(44,res)),agora=now,sessao=sessao,recolher=cb)
            with db:db.execute("UPDATE runs SET report=? WHERE day=?",(report,day))
            return report+"\n"+status(path)
    except Exception as exc:return "⚠️ A2 indisponível ("+type(exc).__name__+"); sem alterações oficiais."
