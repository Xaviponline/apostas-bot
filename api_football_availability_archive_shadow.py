"""AV2: bounded automatic pre-match archive, not a probability model."""
from collections import Counter
from contextlib import closing
from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
from time import monotonic

import requests

from fonte_api_football_shadow import TZ,_config,_pedir,_inteiro
from api_football_motor_shadow import _fixture
from api_football_recovery_auto_shadow import _connect
from api_football_xg_coverage_shadow import _complete
from api_football_availability_shadow import _coverage,_identity,_lineup,_injuries

DB_NAME="af_av2_shadow.sqlite3"
VERSION="AV2-v1"
START=datetime(2026,12,9,tzinfo=TZ)
# Prospective timing pilot. Existing "late" records retain original meaning.
LATE25_START=datetime(2026,12,15,tzinfo=TZ)
WINDOWS=(("early",45*60,75*60),("late",15*60,40*60),("late25",15*60,25*60))
LATE_WINDOWS={"late","late25"}
MAX_CALLS=24
MAX_BATCH=6
RESERVE=100
MAX_SECONDS=60


def _db(path,write=False):
    if write:
        db=sqlite3.connect(str(path),timeout=5)
        db.executescript("""
        CREATE TABLE IF NOT EXISTS claims(
            fixture INTEGER NOT NULL,window TEXT NOT NULL,day TEXT NOT NULL,
            claimed REAL NOT NULL,PRIMARY KEY(fixture,window));
        CREATE TABLE IF NOT EXISTS calls(
            id INTEGER PRIMARY KEY,day TEXT NOT NULL,started REAL NOT NULL,
            endpoint TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS coverage(
            day TEXT NOT NULL,league INTEGER NOT NULL,season INTEGER NOT NULL,
            observed REAL NOT NULL,xi INTEGER,inj INTEGER,
            PRIMARY KEY(day,league,season));
        CREATE TABLE IF NOT EXISTS observations(
            fixture INTEGER NOT NULL,window TEXT NOT NULL,day TEXT NOT NULL,
            league INTEGER NOT NULL,season INTEGER NOT NULL,home INTEGER NOT NULL,
            away INTEGER NOT NULL,ko REAL NOT NULL,r3_captured REAL NOT NULL,
            parser TEXT NOT NULL,xi_time REAL,inj_time REAL,
            xi_state TEXT NOT NULL,inj_state TEXT NOT NULL,
            xi_json TEXT,inj_json TEXT,xi_hash TEXT,inj_hash TEXT,
            PRIMARY KEY(fixture,window));
        """)
        db.commit()
    else:
        db=sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro",uri=True,timeout=5)
    db.row_factory=sqlite3.Row
    return db


def _window(row,t):
    delta=row["ko"]-t
    late="late25" if row["ko"]>=LATE25_START.timestamp() else "late"
    return next((name for name,lo,hi in WINDOWS
                 if name in ("early",late) and lo<=delta<=hi),None)


def _targets(r3,path,now):
    if now<START or not Path(r3).is_file():
        return []
    day=now.date().isoformat()
    with closing(_connect(r3)) as db:
        rows=[dict(r) for r in db.execute("""SELECT * FROM predictions
            WHERE day=? AND state='pending' AND captured<ko AND captured<=?
              AND ko>=? AND ko<=? ORDER BY ko,rank,id""",
            (day,now.timestamp(),now.timestamp()+900,now.timestamp()+4500))]
    claimed=set()
    if Path(path).is_file():
        with closing(_db(path)) as db:
            if db.execute("SELECT count(*) FROM calls WHERE day=?",(day,)).fetchone()[0]>=MAX_CALLS:
                return []
            # Guard across days too: a rescheduled fixture cannot receive
            # both historical and new late-window claims.
            claimed={(r["fixture"],r["window"]) for r in db.execute("SELECT fixture,window FROM claims")}
    out=[]
    for row in rows:
        w=_window(row,now.timestamp())
        if (w is not None and (row["id"],w) not in claimed
                and not (w in LATE_WINDOWS and any((row["id"],v) in claimed for v in LATE_WINDOWS))):
            out.append((row,w))
    return out[:MAX_BATCH]


def due(r3,path,now):
    return bool(_targets(r3,path,now.astimezone(TZ)))


def _canonical(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False)


def _digest(value):
    try:
        return sha256(_canonical(value).encode()).hexdigest()
    except (TypeError,ValueError):
        return None


def _xi_data(raw,row,observed,w):
    if _window(row,observed)!=w or not _identity(raw,row,observed):
        return "identidade/janela não confirmada",None,None
    state=_lineup(raw,row)
    data=None
    if state=="dois XI observados":
        data=sorted((int(x["team"]["id"]),sorted(int(p["player"]["id"]) for p in x["startXI"]))
                    for x in raw["lineups"])
    return state,data,_digest(raw)


def _inj_data(values,row,observed,w):
    if values is None:
        return "não verificado",None,None
    if _window(row,observed)!=w:
        return "fora da janela",None,None
    state=_injuries(values,row,observed)
    selected=[v for v in values if _inteiro(v["fixture"]["id"])==row["id"]]
    data=None
    # Retain only public sporting availability type and IDs, not medical reasons/names.
    if state.startswith("ausências indicadas"):
        data=sorted((int(v["team"]["id"]),int(v["player"]["id"]),
                     v["player"]["type"] if v["player"].get("type") in ("Missing Fixture","Questionable") else "outro")
                    for v in selected)
    return state,data,_digest(selected)


def _xi_summary(rows):
    """Describe stored evidence, not the cause of an absent lineup."""
    lines=[]
    for w,lo,hi in WINDOWS:
        group=[r for r in rows if r["window"]==w]
        if not group:
            continue
        states=Counter(r["xi_state"] for r in group)
        state_text=", ".join(f"{state}: {n}" for state,n in sorted(states.items()))
        leads=[(r["ko"]-r["xi_time"])/60 for r in group
               if r["xi_time"] is not None]
        timing=(f"T-{min(leads):.1f}..{max(leads):.1f} min"
                if leads else "sem hora XI verificada")
        lines.append(f"T-{hi//60}..{lo//60}: {state_text} | {timing} | hora verificada {len(leads)}/{len(group)}")
    return lines


def collect(r3,path,now=None,session=None,clock=None):
    clock=clock or (lambda:datetime.now(TZ))
    now=(now or clock()).astimezone(TZ)
    day=now.date().isoformat()
    title="🔬 AV2 — ARQUIVO PRÉ-JOGO | OWNER SHADOW"
    targets=_targets(r3,path,now)
    key=_config(os.environ.get("API_FOOTBALL_KEY"))
    if not targets or not key or not Path(path).parent.is_dir():
        return title+"\nSem jogos elegíveis/credencial/volume. Zero pedidos."
    session=session or requests.Session()
    with closing(_db(path,True)) as db:
        with db:
            db.execute("BEGIN IMMEDIATE")
            claimed=[]
            for row,w in targets:
                t=clock().astimezone(TZ)
                if t.date().isoformat()==day and _window(row,t.timestamp())==w:
                    if w in LATE_WINDOWS and db.execute(
                            "SELECT 1 FROM claims WHERE fixture=? AND window IN ('late','late25')",
                            (row["id"],)).fetchone():
                        continue
                    if db.execute("INSERT OR IGNORE INTO claims VALUES(?,?,?,?)",
                                  (row["id"],w,day,t.timestamp())).rowcount:
                        claimed.append((row,w))
        if not claimed:
            return title+"\nSem novos jogos na janela."
        raw,err=_pedir(session,"/status",key)
        d=raw.get("response") if isinstance(raw,dict) else None
        sub=d.get("subscription") if isinstance(d,dict) else None
        q=d.get("requests") if isinstance(d,dict) else None
        used=_inteiro(q.get("current")) if isinstance(q,dict) else None
        limit=_inteiro(q.get("limit_day")) if isinstance(q,dict) else None
        if (err or not isinstance(sub,dict) or sub.get("active") is not True
                or str(sub.get("plan") or "").lower() not in ("pro","ultra","mega")
                or used is None or limit is None or limit-used<RESERVE+8):
            return title+"\nConta/quota protegida. Claims preservados; zero pedidos pagos."
        deadline=monotonic()+MAX_SECONDS
        exhausted=False
        def call(endpoint,params):
            nonlocal exhausted
            t=clock().astimezone(TZ)
            if exhausted or t.date().isoformat()!=day or monotonic()>=deadline:
                return None,"limite local"
            with db:
                n=db.execute("SELECT count(*) FROM calls WHERE day=?",(day,)).fetchone()[0]
                if n>=MAX_CALLS:
                    exhausted=True
                    return None,"limite diário"
                db.execute("INSERT INTO calls(day,started,endpoint) VALUES(?,?,?)",(day,t.timestamp(),endpoint))
            raw,err=_pedir(session,endpoint,key,params)
            if err and any(s in err for s in ("limite","plano","HTTP 429")):
                exhausted=True
            return raw,err
        coverage={}
        for pair in sorted({(row["liga"],row["season"]) for row,w in claimed}):
            cached=db.execute("SELECT xi,inj FROM coverage WHERE day=? AND league=? AND season=?",
                              (day,*pair)).fetchone()
            if cached is not None:
                coverage[pair]=tuple(cached)
                continue
            raw,err=call("/leagues",{"id":pair[0],"season":pair[1]})
            value=(None,None) if err else _coverage(raw,*pair)
            coverage[pair]=value
            with db:
                db.execute("INSERT OR IGNORE INTO coverage VALUES(?,?,?,?,?,?)",
                           (day,*pair,clock().timestamp(),*value))
        active=[(r,w) for r,w in claimed if _window(r,clock().timestamp())==w]
        details={}
        duplicates=set()
        xi_time=None
        if active:
            raw,err=call("/fixtures",{"ids":"-".join(str(r["id"]) for r,w in active)})
            xi_time=clock().timestamp()
            items=_complete(raw) if not err else None
            wanted={r["id"] for r,w in active}
            if items is not None:
                for item in items:
                    f=_fixture(item)
                    if f is None or f["event_id"] not in wanted:
                        details={}
                        break
                    mid=f["event_id"]
                    if mid in details:
                        duplicates.add(mid)
                    details[mid]=item
        verified=[(r,w) for r,w in active if r["id"] in details and r["id"] not in duplicates
                  and _window(r,xi_time)==w and _identity(details[r["id"]],r,xi_time)]
        injury_targets=[(r,w) for r,w in verified if coverage.get((r["liga"],r["season"]),(None,None))[1]==1
                        and _window(r,clock().timestamp())==w]
        injuries=None
        inj_time=None
        if injury_targets:
            raw,err=call("/injuries",{"ids":"-".join(str(r["id"]) for r,w in injury_targets)})
            inj_time=clock().timestamp()
            items=_complete(raw) if not err else None
            wanted={r["id"] for r,w in injury_targets}
            if items is not None and all(isinstance(v,dict) and isinstance(v.get("fixture"),dict)
                                       and _inteiro(v["fixture"].get("id")) in wanted for v in items):
                injuries=items
        eligible={r["id"] for r,w in verified}
        injury_ids={r["id"] for r,w in injury_targets}
        complete=0
        round_rows=[]
        for r,w in claimed:
            if r["id"] in eligible:
                xs,xd,xh=_xi_data(details[r["id"]],r,xi_time,w)
            else:
                xs,xd,xh="não verificado",None,None
            ins,ind,ih=_inj_data(injuries,r,inj_time,w) if r["id"] in injury_ids else ("não verificado",None,None)
            if xh is None and xd is not None:
                xs,xd="evidência inválida",None
            if ih is None and ind is not None:
                ins,ind="evidência inválida",None
            complete+=int(xd is not None)
            round_rows.append(dict(window=w,xi_state=xs,ko=r["ko"],
                                   xi_time=xi_time if r["id"] in eligible else None))
            with db:
                db.execute("INSERT OR IGNORE INTO observations VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                           (r["id"],w,day,r["liga"],r["season"],r["home"],r["away"],r["ko"],r["captured"],VERSION,
                            xi_time if r["id"] in eligible else None,inj_time if r["id"] in injury_ids else None,
                            xs,ins,_canonical(xd) if xd is not None else None,
                            _canonical(ind) if ind is not None else None,xh,ih))
        n=db.execute("SELECT count(*) FROM calls WHERE day=?",(day,)).fetchone()[0]
        return "\n".join([title,f"Observações {len(claimed)} | XI bilaterais {complete}",
                          f"Pedidos hoje {n}/{MAX_CALLS}",*_xi_summary(round_rows),
                          "Não observados não prova indisponibilidade; não verificado tem causa indeterminada.",
                          "Sem ajuste do modelo."])


def report(path):
    title="🔬 AV2 — ESTADO DO ARQUIVO | OWNER SHADOW"
    if not Path(path).is_file():
        return title+"\nAinda sem recolhas. Zero pedidos."
    with closing(_db(path)) as db:
        lines=[title]
        total=db.execute("SELECT count(*) FROM claims").fetchone()[0]
        rows=db.execute("SELECT * FROM observations").fetchall()
        lines.append(f"Claims {total} | observações {len(rows)} | sem observação {total-len(rows)}")
        for w,lo,hi in WINDOWS:
            group=[r for r in rows if r["window"]==w]
            lines.append(f"T-{hi//60}..{lo//60}: {len(group)} observações | XI completos {sum(r['xi_json'] is not None for r in group)} | ausências com registos válidos {sum(r['inj_json'] is not None for r in group)}")
        pairs={}
        conflicts=0
        for r in rows:
            if r["xi_json"] is not None:
                pairs.setdefault(r["fixture"],{})[r["window"]]=r["xi_json"]
                if r["inj_json"] is not None:
                    players={p for _,ps in json.loads(r["xi_json"]) for p in ps}
                    conflicts+=sum(p in players and k=="Missing Fixture" for _,p,k in json.loads(r["inj_json"]))
        both=[v for v in pairs.values() if set(v) in ({"early","late"},{"early","late25"})]
        different=sum(v["early"]!=v.get("late",v.get("late25")) for v in both)
        lines.append(f"XI completos nas duas janelas {len(both)} | XI diferentes {different} | conflitos titular/ausência {conflicts}")
        lines.append("Desde 15/12: segunda janela T-25..15, sem nova tentativa adicional.")
        # Same fixture, exact identity and verified receipt in both windows.
        # Missing/unverified observations are not negative lineup evidence.
        by_fixture={}
        for r in rows:
            by_fixture.setdefault(r["fixture"],{})[r["window"]]=r
        for late in ("late","late25"):
            paired=Counter()
            for group in by_fixture.values():
                if set(group)!={"early",late}:continue
                a,b=group["early"],group[late]
                if any(a[k]!=b[k] for k in ("day","league","season","home","away","ko","r3_captured")):continue
                if any(r["xi_time"] is None or r["xi_state"] not in
                       ("dois XI observados","não observados","incompletos","inválidos") for r in (a,b)):continue
                paired[(a["xi_json"] is not None,b["xi_json"] is not None)]+=1
            label="T-40..15" if late=="late" else "T-25..15"
            lines.append(f"Pares verificados {label}: {sum(paired.values())} | ambos {paired[True,True]} | só cedo {paired[True,False]} | só tarde {paired[False,True]} | nenhum {paired[False,False]}")
        lines.append("Comparação descritiva; dias/jogos diferentes, sem inferência causal.")
        day=db.execute("SELECT day,count(*) FROM calls GROUP BY day ORDER BY day DESC LIMIT 1").fetchone()
        if day:
            lines.append(f"Último dia com pedidos {day[0]}: {day[1]}/{MAX_CALLS}")
            lines.extend(_xi_summary([r for r in rows if r["day"]==day[0]]))
        lines.append("Não observados não prova indisponibilidade; não verificado tem causa indeterminada.")
        lines.append("Dados ausentes não significam zero lesões. Consulta local; sem previsões ou odds.")
        return "\n".join(lines)
