"""XG2E: independently archived expansion, roster frozen before enrollment.

Prioritize observed R3 league-seasons without using outcomes, then fill
from the established R3 universe. Never modify the six original leagues.
"""
from collections import Counter
from contextlib import closing
from datetime import datetime
from pathlib import Path

from fonte_api_football_shadow import TZ
from api_football_recovery_auto_shadow import _connect
from api_football_forca_shadow import UNIVERSO
from api_football_xg_archive_shadow import _db,collect as archive_collect,due as archive_due,LEAGUES,SEASON

DB_NAME="af_xg2e_shadow.sqlite3"
START=datetime(2026,12,10,22,tzinfo=TZ)
CUTOFF=datetime(2026,12,11,tzinfo=TZ)
CAP=14
MAX_CALLS=44
NEW_CAP=520
RECHECK_CAP=80


def _roster(db):
    exists=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='expansion_roster'").fetchone()
    if not exists:return ()
    return tuple((r["league"],r["season"]) for r in db.execute(
        "SELECT * FROM expansion_roster ORDER BY rank"))


def roster(path):
    if not Path(path).is_file():return ()
    with closing(_db(path)) as db:
        return _roster(db)


def _select_roster(r3):
    counts=Counter()
    if Path(r3).is_file():
        with closing(_connect(r3)) as db:
            rows=db.execute("""SELECT liga,season,count(*) AS n FROM predictions
                WHERE captured<? AND captured<ko AND captured>=?
                GROUP BY liga,season""",(START.timestamp(),START.timestamp()-14*86400))
            for r in rows:
                if type(r["liga"]) is int and r["liga"]>0 and r["liga"] not in LEAGUES and (
                        type(r["season"]) is int and 2024<=r["season"]<=2026):
                    counts[(r["liga"],r["season"])]=r["n"]
    result=[];seen=set(LEAGUES)
    for l,s in sorted(counts,key=lambda k:(-counts[k],k[0],-k[1]))+[(l,SEASON) for l in UNIVERSO]:
        if l not in seen:
            result.append((l,s))
            seen.add(l)
            if len(result)==CAP:break
    return tuple(result)


def due(r3,path,now):
    now=now.astimezone(TZ)
    return START<=now and now.hour==22 and (bool(roster(path)) or now<CUTOFF) and archive_due(path,now)


def collect(r3,path,now=None,session=None,clock=None):
    clock=clock or (lambda:datetime.now(TZ))
    now=(now or clock()).astimezone(TZ)
    title="🔬 XG2E — EXPANSÃO TEMPORAL | OWNER SHADOW"
    if not due(r3,path,now):
        return title+"\nFora da janela ou universo não congelado. Zero pedidos."
    with closing(_db(path,True)) as db:
        with db:
            db.execute("""CREATE TABLE IF NOT EXISTS expansion_roster(
                rank INTEGER PRIMARY KEY,league INTEGER UNIQUE NOT NULL,season INTEGER NOT NULL,
                frozen REAL NOT NULL)""")
            pairs=_roster(db)
            if not pairs:
                actual=clock().astimezone(TZ)
                if not START<=actual<CUTOFF:return title+"\nPrazo de pré-registo fechado. Zero pedidos."
                pairs=_select_roster(r3)
                if len(pairs)!=CAP:return title+"\nUniverso incompleto. Zero pedidos."
                db.executemany("INSERT INTO expansion_roster VALUES(?,?,?,?)",
                               [(i,l,s,actual.timestamp()) for i,(l,s) in enumerate(pairs,1)])
    if len(pairs)!=CAP or len({l for l,_ in pairs})!=CAP or any(l in LEAGUES for l,_ in pairs):
        return title+"\nUniverso inválido. Zero pedidos."
    return archive_collect(path,now,session,clock,league_seasons=pairs,max_calls=MAX_CALLS,
                           new_cap=NEW_CAP,recheck_cap=RECHECK_CAP,max_seconds=180,title=title)


def report(path):
    lines=["🔬 XG2E — ESTADO DA EXPANSÃO | OWNER SHADOW",
           "14 ligas adicionais; XG2 original separado. Zero pedidos nesta consulta."]
    if not Path(path).is_file():return "\n".join(lines+["Ainda sem recolhas."])
    with closing(_db(path)) as db:
        pairs=_roster(db)
        run=db.execute("SELECT * FROM runs ORDER BY day DESC LIMIT 1").fetchone()
        if run:lines.append(f"Última ronda {run['day']} | {run['state']} | pedidos {run['calls']}/{MAX_CALLS}")
        lines.append(f"Universo congelado: {len(pairs)}/{CAP}")
        for league,season in pairs:
            last={r["fixture"]:r for r in db.execute("""SELECT * FROM observations
                WHERE league=? AND season=? ORDER BY observed,day""",(league,season))}
            valid=[r for r in last.values() if r["status"]=="xG bilateral"]
            teams={r[k] for r in valid for k in ("home","away")}
            lines.append(f"• AF {league}/{season}: {len(valid)}/{len(last)} xG bilateral | {len(teams)} equipas")
        lines.append("Disponibilidade passada não inferida; cobertura não equivale a qualidade preditiva.")
    return "\n".join(lines)
