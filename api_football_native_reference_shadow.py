"""NR1: independent native price reference, not a VALUE/CLV source.

A bookmaker need not be Betano PT. Deterministic book priority, no selection
by highest price. The API-Football feed update is not a selection change time.
One durable claim per frozen R3 fixture, max 12 requests per local day.
No official/R4/model writes or simulated stakes.
"""
from collections import Counter
from contextlib import closing
from datetime import datetime
from math import isfinite
import os
from pathlib import Path
import sqlite3
from time import monotonic

import requests

from fonte_api_football_shadow import TZ,_config,_pedir,_inteiro
from api_football_direct_odds_shadow import inspect,NAMES,_hard_stop
from api_football_recovery_auto_shadow import _connect,round_complete

DB_NAME="af_native_reference_shadow.sqlite3"
MAX_CALLS=12
BATCH=6
RESERVE=100
MIN_LEAD=900
MAX_LEAD=9000
MAX_AGE=21600
MAX_SECONDS=60
START=datetime(2026,12,9,tzinfo=TZ)
PREFERRED=("bet365","pinnacle","betano","betclic")


def _db(path,write=False):
    if write:
        db=sqlite3.connect(str(path),timeout=5)
        db.executescript("""
        CREATE TABLE IF NOT EXISTS refs(
          fixture INTEGER PRIMARY KEY,day TEXT NOT NULL,league INTEGER NOT NULL,
          season INTEGER NOT NULL,home INTEGER NOT NULL,away INTEGER NOT NULL,
          ko REAL NOT NULL,market TEXT NOT NULL,captured REAL NOT NULL,
          claimed REAL NOT NULL,state TEXT NOT NULL,observed REAL,
          feed_update REAL,book_id INTEGER,book_name TEXT,price REAL);
        """)
        db.commit()
    else:
        db=sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro",uri=True,timeout=5)
    db.row_factory=sqlite3.Row
    return db


def _targets(r3,path,now):
    if now<START or not Path(r3).is_file() or not round_complete(r3,now):
        return []
    day=now.date().isoformat()
    with closing(_connect(r3)) as db:
        rows=[dict(r) for r in db.execute("""SELECT * FROM predictions
            WHERE day=? AND state='pending' AND captured<=? AND captured<ko
            AND ko>=? AND ko<=? ORDER BY ko,rank,id""",
            (day,now.timestamp(),now.timestamp()+MIN_LEAD,now.timestamp()+MAX_LEAD))]
    existing=set()
    n=0
    if Path(path).is_file():
        with closing(_db(path)) as db:
            existing={r[0] for r in db.execute("SELECT fixture FROM refs")}
            n=db.execute("SELECT count(*) FROM refs WHERE day=?",(day,)).fetchone()[0]
    return [r for r in rows if r["id"] not in existing and r["market"] in NAMES][:max(0,min(BATCH,MAX_CALLS-n))]


def due(r3,path,now):
    return bool(_targets(r3,path,now.astimezone(TZ)))


def _priority(item):
    bid,name=item
    normalized=name.strip().casefold()
    rank=next((i for i,n in enumerate(PREFERRED) if normalized==n),len(PREFERRED))
    return rank,bid


def reference(raw,row,observed):
    if row["market"] not in NAMES:
        return "mercado fora da referência",None
    quotes={}
    state,books,age=inspect(raw,row,None,observed,quotes=quotes)
    if state!="mercado identificado" or not books:
        return state,None
    if age is None or not isfinite(age) or not 0<=age<=MAX_AGE:
        return "feed sem data válida ou acima de 6h",None
    bid,name=min(books.items(),key=_priority)
    price=quotes[bid]
    return "observada",(observed,observed-age,bid,name,price)


def _valid_ref(q,r):
    return (q["state"]=="observada" and
            (q["fixture"],q["day"],q["league"],q["season"],q["home"],q["away"],q["ko"],q["market"],q["captured"])
            ==(r["id"],r["day"],r["liga"],r["season"],r["home"],r["away"],r["ko"],r["market"],r["captured"])
            and all(type(q[k]) in (float,int) and isfinite(q[k]) for k in ("observed","feed_update","price"))
            and q["captured"]<=q["observed"]<q["ko"] and 0<=q["observed"]-q["feed_update"]<=MAX_AGE
            and 1<q["price"]<=1000 and isinstance(q["book_name"],str) and 0<len(q["book_name"])<=80
            and q["book_name"].isprintable())


def describe(path,r,now):
    if not Path(path).is_file() or r["state"]!="pending" or now.timestamp()>=r["ko"]:
        return None
    with closing(_db(path)) as db:
        q=db.execute("SELECT * FROM refs WHERE fixture=?",(r["id"],)).fetchone()
    if q is None or not _valid_ref(q,r) or not q["observed"]<=now.timestamp():
        return None
    age=(now.timestamp()-q["feed_update"])/60
    if age>MAX_AGE/60:
        return None
    return (f"Referência {q['book_name']} @{q['price']:.2f} | feed {age:.0f} min"
            +(" (desatualizado)" if age>60 else "")+
            f" | observada {datetime.fromtimestamp(q['observed'],TZ):%H:%M}\n"
            "API-Football; versão regional/preço atual não confirmados. Sem VALUE/CLV.")


def collect(r3,path,now=None,session=None,clock=None):
    clock=clock or (lambda:datetime.now(TZ))
    now=(now or clock()).astimezone(TZ)
    day=now.date().isoformat()
    title="🔎 NR1 — ODDS DE REFERÊNCIA | OWNER SHADOW"
    targets=_targets(r3,path,now)
    key=_config(os.environ.get("API_FOOTBALL_KEY"))
    if not targets or not key or not Path(path).parent.is_dir():
        return title+"\nSem jogos elegíveis/credencial/volume. Zero pedidos."
    session=session or requests.Session()
    status,err=_pedir(session,"/status",key)
    d=status.get("response") if isinstance(status,dict) else None
    sub=d.get("subscription") if isinstance(d,dict) else None
    req=d.get("requests") if isinstance(d,dict) else None
    used=_inteiro(req.get("current")) if isinstance(req,dict) else None
    lim=_inteiro(req.get("limit_day")) if isinstance(req,dict) else None
    if (err or not isinstance(sub,dict) or sub.get("active") is not True
            or str(sub.get("plan") or "").lower() not in ("pro","ultra","mega")
            or used is None or lim is None or lim-used<RESERVE+len(targets)):
        return title+"\nConta/quota protegida. Zero pedidos de odds."
    deadline=monotonic()+MAX_SECONDS
    lines=[title]
    calls=0
    with closing(_db(path,True)) as db:
        for r in targets:
            t=clock().astimezone(TZ)
            if t.date().isoformat()!=day or monotonic()>=deadline:
                break
            if not MIN_LEAD<=r["ko"]-t.timestamp()<=MAX_LEAD:
                continue
            with db:
                if db.execute("SELECT count(*) FROM refs WHERE day=?",(day,)).fetchone()[0]>=MAX_CALLS:
                    break
                if not db.execute("""INSERT OR IGNORE INTO refs(fixture,day,league,season,home,away,ko,
                   market,captured,claimed,state) VALUES(?,?,?,?,?,?,?,?,?,?,'running')""",
                   (r["id"],day,r["liga"],r["season"],r["home"],r["away"],r["ko"],
                    r["market"],r["captured"],t.timestamp())).rowcount:
                    continue
            calls+=1
            state,q="erro técnico",None
            try:
                raw,err=_pedir(session,"/odds",key,{"fixture":r["id"]})
                observed=clock().timestamp()
                if not err and r["captured"]<=observed<r["ko"] and observed>=t.timestamp():
                    state,q=reference(raw,r,observed)
                elif not err:
                    state="janela encerrada"
                else:
                    state="falha de consulta"
            finally:
                with db:
                    if q is None:
                        db.execute("UPDATE refs SET state=? WHERE fixture=? AND state='running'",(state,r["id"]))
                    else:
                        db.execute("""UPDATE refs SET state=?,observed=?,feed_update=?,book_id=?,book_name=?,price=?
                                   WHERE fixture=? AND state='running'""",(state,*q,r["id"]))
            lines.append(f"• {str(r['name'])[:64]} | {r['market']}")
            detail=describe(path,r,clock().astimezone(TZ)) if q else None
            lines.append(detail or "Sem referência utilizável: "+state)
            if _hard_stop(err):
                break
        n=db.execute("SELECT count(*) FROM refs WHERE day=?",(day,)).fetchone()[0]
    lines.append(f"Pedidos nesta ronda {calls} | claims hoje {n}/{MAX_CALLS}.")
    lines.append("Referências informativas; não são cotações confirmadas nem entradas de aposta.")
    return "\n".join(lines)


def report(path,now=None):
    now=(now or datetime.now(TZ)).astimezone(TZ)
    title="🔎 NR1 — ESTADO DAS REFERÊNCIAS | OWNER SHADOW"
    if not Path(path).is_file():
        return title+"\nAinda sem recolhas. Zero pedidos."
    with closing(_db(path)) as db:
        rows=db.execute("SELECT state,count(*) FROM refs WHERE day=? GROUP BY state ORDER BY state",
                        (now.date().isoformat(),)).fetchall()
        total=db.execute("SELECT count(*) FROM refs WHERE state='observada'").fetchone()[0]
    return "\n".join([title,*([f"Hoje: {r[0]} {r[1]}" for r in rows] or ["Sem recolhas hoje."]),
                      f"Referências observadas acumuladas {total}.", "Zero pedidos nesta consulta. Sem VALUE/CLV."])
