"""XG2 point-in-time archive. Experimental collection only, no predictors.

One durable daily attempt (22h Lisbon), six fixed league-seasons, at most
20 logical paid requests: 6 catalogues + 14 detail batches of <=20 IDs.
All evidence is timestamped at receipt, never at the historic kickoff.
No provider retry, no official/R3/H database write, no odds.
"""
from collections import Counter, defaultdict, deque
from contextlib import closing
from datetime import datetime, timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
from time import monotonic

import requests

from fonte_api_football_shadow import TZ, _config, _pedir, _inteiro
from api_football_motor_shadow import _fixture, _fulltime
from api_football_xg_coverage_shadow import _complete, extract_xg, LEAGUES, SEASON

VERSION = "XG2-v1"
START = datetime(2026, 12, 9, tzinfo=TZ)
MAX_CALLS = 20
BATCH = 20
NEW_CAP = 240
RECHECK_CAP = 40
HISTORY_DAYS = 70
RESERVE = 100
MAX_SECONDS = 90
DB_NAME = "af_xg2_shadow.sqlite3"


def _db(path, write=False):
    if write:
        db = sqlite3.connect(str(path), timeout=5)
        db.executescript("""
        CREATE TABLE IF NOT EXISTS runs(
            day TEXT PRIMARY KEY, started REAL NOT NULL,
            state TEXT NOT NULL, calls INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS catalogues(
            day TEXT NOT NULL, league INTEGER NOT NULL, season INTEGER NOT NULL,
            state TEXT NOT NULL, eligible INTEGER NOT NULL, observed REAL NOT NULL,
            PRIMARY KEY(day,league,season));
        CREATE TABLE IF NOT EXISTS observations(
            day TEXT NOT NULL, fixture INTEGER NOT NULL, league INTEGER NOT NULL,
            season INTEGER NOT NULL, home INTEGER NOT NULL, away INTEGER NOT NULL,
            ko REAL NOT NULL, gh INTEGER NOT NULL, ga INTEGER NOT NULL,
            observed REAL NOT NULL, parser TEXT NOT NULL, status TEXT NOT NULL,
            xgh REAL, xga REAL, evidence_sha256 TEXT,
            PRIMARY KEY(day,fixture));
        CREATE INDEX IF NOT EXISTS obs_fixture_time ON observations(fixture,observed);
        """)
        db.commit()
    else:
        db = sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro", uri=True, timeout=5)
    db.row_factory = sqlite3.Row
    return db


def _window(now):
    return now >= START and now.hour == 22


def due(path, now):
    now = now.astimezone(TZ)
    if not _window(now):
        return False
    if not Path(path).is_file():
        return True
    with closing(_db(path)) as db:
        return not db.execute("SELECT 1 FROM runs WHERE day=?",
                              (now.date().isoformat(),)).fetchone()


def _hash(raw):
    if raw is None:
        return None
    try:
        return sha256(json.dumps(raw, sort_keys=True, ensure_ascii=False,
                                 allow_nan=False, separators=(",",":")).encode()).hexdigest()
    except (ValueError,TypeError):
        return None


def _catalogue(raw, league, now, season=SEASON):
    rows = _complete(raw)
    if rows is None or len(rows) > 1500:
        return None
    matches, duplicates, seen = {}, set(), set()
    earliest = (now-timedelta(days=HISTORY_DAYS)).timestamp()
    latest = now.timestamp()-86400
    for item in rows:
        f = _fixture(item)
        if f is None or f["liga_codigo"] != league or f["season"] != season:
            # An incomplete/contradictory league catalogue is not evidence.
            return None
        mid = f["event_id"]
        if mid in seen:
            duplicates.add(mid)
        seen.add(mid)
        m = _fulltime(f, now)
        if m is None or not earliest <= m["timestamp"] <= latest:
            continue
        mid = m["event_id"]
        matches[mid] = m
    return [m for mid,m in matches.items() if mid not in duplicates]


def _fair(groups, limit, leagues=LEAGUES):
    queues = [deque(groups.get(l,())) for l in leagues]
    selected = []
    while len(selected)<limit and any(queues):
        for q in queues:
            if q and len(selected)<limit:
                selected.append(q.popleft())
    return selected


def _select(db, matches, now, leagues=LEAGUES, new_cap=NEW_CAP, recheck_cap=RECHECK_CAP):
    """Unseen fixtures first, small independent allocation for re-observation."""
    latest = {}
    for r in db.execute("SELECT fixture,observed,status FROM observations ORDER BY observed,day"):
        latest[r["fixture"]] = r
    new, revisit = defaultdict(list), defaultdict(list)
    for m in sorted(matches,key=lambda m:(-m["timestamp"],m["event_id"])):
        old = latest.get(m["event_id"])
        if old is None:
            new[m["liga_codigo"]].append(m)
        else:
            days = 14 if old["status"]=="xG bilateral" else 7
            if now.timestamp()-old["observed"] >= days*86400:
                revisit[m["liga_codigo"]].append((old["observed"],m))
    revisits = {k:[m for _,m in sorted(v,key=lambda x:(x[0],x[1]["event_id"]))]
                for k,v in revisit.items()}
    review = _fair(revisits,recheck_cap,leagues)
    # Unused review capacity can serve the initial bootstrap.
    return _fair(new, new_cap+recheck_cap-len(review),leagues)+review


def _store(db, day, m, observed, state, values, evidence):
    # No observation with a fabricated timestamp or a pre-match FT.
    if observed.timestamp() < m["timestamp"]+86400:
        return False
    if evidence is None and state == "xG bilateral":
        state,values="evidência não serializável",None
    # Compare identity with earlier versions; never overwrite prior evidence.
    old = db.execute("""SELECT league,season,home,away,ko,gh,ga FROM observations
                        WHERE fixture=? ORDER BY observed,day LIMIT 1""",
                     (m["event_id"],)).fetchone()
    identity=(m["liga_codigo"],m["season"],m["casa_id"],m["fora_id"],m["timestamp"],
              m["golos_casa"],m["golos_fora"])
    if old is not None and tuple(old)!=identity:
        state,values="identidade/FT revista",None
    xh,xa=values if values is not None else (None,None)
    with db:
        return bool(db.execute("""INSERT OR IGNORE INTO observations
            (day,fixture,league,season,home,away,ko,gh,ga,observed,parser,status,xgh,xga,evidence_sha256)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (day,m["event_id"],*identity,observed.timestamp(),VERSION,state,xh,xa,evidence)).rowcount)


def collect(path, now=None, session=None, clock=None, *, league_seasons=None,
            max_calls=MAX_CALLS, new_cap=NEW_CAP, recheck_cap=RECHECK_CAP,
            max_seconds=MAX_SECONDS, title="🔬 XG2 — ARQUIVO TEMPORAL | OWNER SHADOW"):
    league_seasons=tuple(league_seasons if league_seasons is not None else ((l,SEASON) for l in LEAGUES))
    if (not league_seasons or len({l for l,_ in league_seasons})!=len(league_seasons)
            or len(league_seasons)>max_calls or new_cap+recheck_cap>(max_calls-len(league_seasons))*BATCH):
        raise ValueError("invalid archive collection policy")
    clock=clock or (lambda:datetime.now(TZ))
    now=(now or clock()).astimezone(TZ)
    day=now.date().isoformat()
    if not _window(now):
        return title+"\nFora da janela de recolha. Zero pedidos."
    if not Path(path).parent.is_dir():
        return title+"\nVolume indisponível. Zero pedidos."
    key=_config(os.environ.get("API_FOOTBALL_KEY"))
    if not key:
        return title+"\nCredencial indisponível. Zero pedidos."
    session=session or requests.Session()
    with closing(_db(path,True)) as db:
        with db:
            if not db.execute("INSERT OR IGNORE INTO runs(day,started,state) VALUES(?,?,'running')",
                              (day,clock().timestamp())).rowcount:
                return title+"\nDia já reclamado. Zero novos pedidos."
        final_state="partial"
        calls=0
        try:
            status,err=_pedir(session,"/status",key)
            d=status.get("response") if isinstance(status,dict) else None
            sub=d.get("subscription") if isinstance(d,dict) else None
            quota=d.get("requests") if isinstance(d,dict) else None
            used=_inteiro(quota.get("current")) if isinstance(quota,dict) else None
            cap=_inteiro(quota.get("limit_day")) if isinstance(quota,dict) else None
            if (err or not isinstance(sub,dict) or sub.get("active") is not True
                    or str(sub.get("plan") or "").lower() not in {"pro","ultra","mega"}
                    or used is None or cap is None or cap-used<max_calls+RESERVE):
                final_state="quota"
                return title+"\nConta/quota insuficiente; zero pedidos pagos."
            deadline=monotonic()+max_seconds
            def can_call():
                t=clock().astimezone(TZ)
                return (calls<max_calls and monotonic()<deadline and
                        t.date().isoformat()==day and t.hour==22)
            def call(params):
                nonlocal calls
                with db:
                    db.execute("UPDATE runs SET calls=calls+1 WHERE day=?",(day,))
                calls+=1
                return _pedir(session,"/fixtures",key,params)
            def stop(err):
                return err and any(s in err for s in ("limite","plano","HTTP 429"))
            catalogue=[]
            good=0
            for league,season in league_seasons:
                if not can_call():
                    break
                raw,err=call({"league":league,"season":season})
                observed=clock().astimezone(TZ)
                matches=None if err else _catalogue(raw,league,now,season)
                with db:
                    db.execute("INSERT INTO catalogues VALUES(?,?,?,?,?,?)",
                               (day,league,season,"ok" if matches is not None else "falha",
                                len(matches) if matches is not None else 0,observed.timestamp()))
                if matches is not None:
                    catalogue.extend(matches)
                    good+=1
                if stop(err):
                    return title+f"\nInterrompido por proteção de quota/plano; {calls}/{max_calls} pedidos."
            unique=Counter(m["event_id"] for m in catalogue)
            catalogue=[m for m in catalogue if unique[m["event_id"]]==1]
            targets=_select(db,catalogue,now,tuple(l for l,_ in league_seasons),new_cap,recheck_cap)
            processed=0
            batch_failures=0
            for i in range(0,len(targets),BATCH):
                if not can_call():
                    break
                batch=targets[i:i+BATCH]
                expected={m["event_id"]:m for m in batch}
                raw,err=call({"ids":"-".join(map(str,sorted(expected)))})
                observed=clock().astimezone(TZ)
                if observed.date().isoformat()!=day:
                    break
                items=_complete(raw) if not err else None
                details,dups={},set()
                if items is not None:
                    for item in items:
                        f=_fixture(item)
                        if f is None or f["event_id"] not in expected:
                            items=None
                            break
                        mid=f["event_id"]
                        if mid in details:
                            dups.add(mid)
                        details[mid]=item
                if items is None:
                    batch_failures+=1
                for mid,m in expected.items():
                    evidence=None
                    values=None
                    if items is None:
                        state="falha de lote"
                    elif mid in dups:
                        state="ID duplicado"
                    elif mid not in details:
                        state="jogo omitido"
                    else:
                        evidence=_hash(details[mid])
                        state,values=extract_xg(details[mid],m,observed)
                    processed+=int(_store(db,day,m,observed,state,values,evidence))
                if stop(err):
                    break
            if good==len(league_seasons) and processed==len(targets) and not batch_failures and not stop(locals().get("err")):
                final_state="complete"
            counts=dict(db.execute("SELECT status,count(*) FROM observations WHERE day=? GROUP BY status",(day,)))
            return (title+f"\nLigas consultadas {good}/{len(league_seasons)} | FT elegíveis {len(catalogue)}"
                    +f"\nAlvo {len(targets)} | observações {sum(counts.values())} | xG bilateral {counts.get('xG bilateral',0)}"
                    +f"\nPedidos {calls}/{max_calls} | estado {final_state}"
                    +"\nCaptura real; histórico não reconstruído. Sem alterações aos modelos.")
        finally:
            with db:
                db.execute("UPDATE runs SET state=? WHERE day=?",(final_state,day))


def report(path):
    title="🔬 XG2 — ESTADO DO ARQUIVO | OWNER SHADOW"
    if not Path(path).is_file():
        return title+"\nAinda sem recolhas. Consulta local, zero pedidos."
    with closing(_db(path)) as db:
        r=db.execute("SELECT * FROM runs ORDER BY day DESC LIMIT 1").fetchone()
        lines=[title]
        if r:
            lines.append(f"Última ronda {r['day']} | {r['state']} | pedidos {r['calls']}/{MAX_CALLS}")
        lines.append("Observações acumuladas (incluem revisões e falhas):")
        for league in LEAGUES:
            rows=db.execute("SELECT * FROM observations WHERE league=? ORDER BY observed,day",(league,)).fetchall()
            last={v["fixture"]:v for v in rows}
            valid=[v for v in last.values() if v["status"]=="xG bilateral"]
            teams={v[k] for v in valid for k in ("home","away")}
            lines.append(f"• Liga {league}: {len(valid)}/{len(last)} último xG bilateral | {len(teams)} equipas | {len(rows)} observações")
        counts=db.execute("SELECT status,count(*) FROM observations GROUP BY status ORDER BY status").fetchall()
        if counts:
            lines.append("Estados: "+", ".join(f"{r[0]} {r[1]}" for r in counts))
        lines.append("Sem inferência de disponibilidade histórica. Zero pedidos nesta consulta.")
        return "\n".join(lines)
