"""SA1 prospective local archive. Never requests a provider or modifies R3.

Enroll 2026-12-18 through 2027-01-16 inclusive, only from the actual R2
round. Settle solely from already-requested R3 daily result responses.
Uncovered result days remain pending, never trigger another request.
"""
from collections import Counter
from contextlib import closing
from datetime import date, datetime
from hashlib import sha256
from math import isfinite, log
from pathlib import Path
import json
import sqlite3

from fonte_api_football_shadow import TZ
from api_football_selection_audit import VERSION,MAX_BYTES,MAX_EVENTS
from api_football_motor_shadow import _fulltime

START=date(2026,12,18)
END=date(2027,1,16)
STAGES=("panel","ranked_not_panel","scored_not_selected","not_scored")
VOID={"PST","CANC","ABD","AWD","WO","AET","PEN"}

def enabled(now):
    return now.utcoffset() is not None and START<=now.astimezone(TZ).date()<=END

def archive_path(r3_path):
    p=Path(r3_path)
    return p.with_name(p.name+".sa1.sqlite3")

def _connect(path,write=False):
    if write:
        db=sqlite3.connect(str(path),timeout=1)
        db.executescript("""
        CREATE TABLE IF NOT EXISTS rounds(day TEXT PRIMARY KEY,digest TEXT NOT NULL,
            captured REAL NOT NULL,eligible INTEGER NOT NULL,packet TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,day TEXT NOT NULL,
            liga INTEGER NOT NULL,season INTEGER NOT NULL,home INTEGER NOT NULL,
            away INTEGER NOT NULL,ko REAL NOT NULL,stage TEXT NOT NULL,
            markets TEXT NOT NULL,state TEXT NOT NULL DEFAULT 'pending',gh INTEGER,ga INTEGER);
        CREATE INDEX IF NOT EXISTS events_day_state ON events(day,state);
        """)
    else:
        db=sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro",uri=True,timeout=1)
    db.row_factory=sqlite3.Row
    return db

def _canonical(p):
    return json.dumps(p,ensure_ascii=False,sort_keys=True,separators=(",",":"),
                      allow_nan=False).encode("utf-8")

def save(path,packet,r3_db,now):
    if not enabled(now):return False
    if set(packet)!={"payload","sha256"}:raise ValueError("invalid envelope")
    p=packet["payload"]; raw=_canonical(p)
    if len(raw)>MAX_BYTES or sha256(raw).hexdigest()!=packet["sha256"]:
        raise ValueError("invalid digest/size")
    if p["version"]!=VERSION or p["scope"]!="R2-eligible-groups-only":
        raise ValueError("invalid schema")
    cap=datetime.fromisoformat(p["captured"])
    obs=datetime.fromisoformat(p["observed"])
    if cap.utcoffset() is None or obs.utcoffset() is None:
        raise ValueError("missing timezone")
    cap,obs,now=(t.astimezone(TZ) for t in (cap,obs,now))
    if not obs<=cap<=now or cap.date()!=now.date() or obs.date()!=cap.date():
        raise ValueError("late capture")
    day=cap.date().isoformat()
    rows=p["records"]
    if not 0<=len(rows)<=p["eligible_count"]<=MAX_EVENTS or len({r["event_id"] for r in rows})!=len(rows):
        raise ValueError("invalid event count")
    panel=[r for r in rows if r["stage"]=="panel"]
    frozen=r3_db.execute("SELECT id,liga,season,home,away,ko,market,prob,rank FROM predictions WHERE day=?",(day,)).fetchall()
    expected={tuple(r) for r in frozen}
    actual={(r["event_id"],r["liga_codigo"],r["season"],r["casa_id"],r["fora_id"],
             r["timestamp"],r["selected_market"],r["selected_probability"],r["rank"]) for r in panel}
    if expected!=actual:raise ValueError("audit panel differs from persisted R3")
    for r in rows:
        if (r["stage"] not in STAGES or r["timestamp"]-now.timestamp()<900 or
            datetime.fromtimestamp(r["timestamp"],TZ).date()!=cap.date() or
            any(type(r[k]) is not int or r[k]<=0 for k in ("event_id","liga_codigo","season","casa_id","fora_id")) or
            r["casa_id"]==r["fora_id"]):
            raise ValueError("invalid or expired event")
        if any(not (type(v[k]) in (int,float) and isfinite(v[k]) and 0<v[k]<1)
               for v in r["markets"].values() for k in ("raw","adjusted")):
            raise ValueError("invalid probability")
    with closing(_connect(path,True)) as db,db:
        old=db.execute("SELECT digest FROM rounds WHERE day=?",(day,)).fetchone()
        if old:
            if old[0]!=packet["sha256"]:raise ValueError("immutable round")
            return False
        db.execute("INSERT INTO rounds VALUES(?,?,?,?,?)",(day,packet["sha256"],cap.timestamp(),p["eligible_count"],raw.decode("utf-8")))
        db.executemany("INSERT INTO events(id,day,liga,season,home,away,ko,stage,markets) VALUES(?,?,?,?,?,?,?,?,?)",
            [(r["event_id"],day,r["liga_codigo"],r["season"],r["casa_id"],r["fora_id"],
              r["timestamp"],r["stage"],_canonical(r["markets"]).decode("utf-8")) for r in rows])
    return True

def settle(path,day,fixtures,now):
    """Reuse normalized response already fetched by R3. No retry or new calls."""
    if not Path(path).is_file() or now.utcoffset() is None:return 0
    now=now.astimezone(TZ)
    if date.fromisoformat(day)>=now.date():return 0
    count=0
    with closing(_connect(path,True)) as db,db:
        for r in db.execute("SELECT * FROM events WHERE day=? AND state='pending'",(day,)).fetchall():
            j=fixtures.get(r["id"])
            if not j or (j["liga_codigo"],j["season"],j["casa_id"],j["fora_id"])!=(r["liga"],r["season"],r["home"],r["away"]):continue
            if j["timestamp"]!=r["ko"] or j["status"] in VOID:
                db.execute("UPDATE events SET state='void' WHERE id=?",(r["id"],))
                continue
            if now.timestamp()-r["ko"]<10800:continue
            p=_fulltime(j,now)
            if p is None:continue
            h,a=p["golos_casa"],p["golos_fora"]
            if not 0<=h<=20 or not 0<=a<=20:continue
            db.execute("UPDATE events SET state='settled',gh=?,ga=? WHERE id=?",(h,a,r["id"]))
            count+=1
    return count

def metrics(path):
    """Read-only same-market descriptive results, no aggregate across markets."""
    if not Path(path).is_file():return None
    from api_football_recovery_auto_shadow import _outcome
    from analisador_inteligente import AnalisadorInteligente
    with closing(_connect(path)) as db:
        rows=db.execute("SELECT * FROM events").fetchall()
        rounds=db.execute("SELECT COUNT(*) FROM rounds").fetchone()[0]
    counts=Counter((r["stage"],r["state"]) for r in rows)
    stats={}
    scored_days=set();scored_events=0
    for r in rows:
        if r["state"]!="settled":continue
        probs=json.loads(r["markets"])
        if probs:scored_days.add(r["day"]);scored_events+=1
        for m,v in probs.items():
            if m not in AnalisadorInteligente.LIMITES:continue
            y=int(_outcome(m,r["gh"],r["ga"]))
            p=v["adjusted"];raw=v["raw"]
            k=(r["stage"],m)
            s=stats.setdefault(k,[0,0.,0.,0.,0.,0.])
            s[0]+=1;s[1]+=(p-y)**2;s[2]+=(raw-y)**2
            s[3]+=-log(p if y else 1-p);s[4]+=p;s[5]+=y
    return {"rounds":rounds,"counts":counts,"stats":stats,
            "scored_events":scored_events,"scored_days":len(scored_days)}

def summary(path):
    m=metrics(path)
    if m is None:return ""
    c=m["counts"]
    lines=["SA1 — auditoria seleção | SHADOW",
           f"Rondas {m['rounds']} | com probabilidades e FT {m['scored_events']}/200 | dias {m['scored_days']}/20"]
    for s,label in zip(STAGES,("Painel","Fora do painel","Rejeitados","Sem análise")):
        lines.append(f"{label}: FT {c[s,'settled']} | pend {c[s,'pending']} | void {c[s,'void']}")
    lines.append("Só resultados já consultados pelo R3; sem pedidos adicionais, sem promoção.")
    return "\n".join(lines)


def report(path):
    """OWNER descriptive audit: fixed market, distinct selection stages."""
    from analisador_inteligente import AnalisadorInteligente
    title="SA1 — diagnóstico por mercado | OWNER SHADOW"
    m=metrics(path)
    if m is None:
        return title+"\nArquivo indisponível. Zero pedidos."
    lines=[title,
           f"Rondas {m['rounds']} | jogos com probabilidades e FT {m['scored_events']}/200 | dias {m['scored_days']}/20",
           "Mesma definição de mercado, jogos distintos por grupo. Não é comparação pareada.",
           "n | Brier ajustado/bruto | LL ajustado | P/real | gap"]
    c=m["counts"]
    lines.append("FT/pend/void: "+"; ".join(
        f"{label} {c[s,'settled']}/{c[s,'pending']}/{c[s,'void']}"
        for s,label in zip(STAGES,("Painel","Fora","Rejeitados","Sem análise"))))
    for market in AnalisadorInteligente.LIMITES:
        lines.append(market)
        for stage,label in zip(STAGES[:3],("Painel","Fora","Rejeitados")):
            s=m["stats"].get((stage,market))
            if not s:
                lines.append(f"  {label}: n=0")
                continue
            n,adj,raw,ll,p,y=s
            lines.append(f"  {label}: {n} | {adj/n:.3f}/{raw/n:.3f} | {ll/n:.3f} | {100*p/n:.1f}/{100*y/n:.1f}% | {100*(p-y)/n:+.1f}pp")
    lines.extend(["Cada evento pode ter vários mercados; não somar n entre mercados.",
                  "Painel inclui todos os mercados calculados nesses jogos, não só a escolha R3.",
                  "Sem análise não tem probabilidades; pendentes/void excluídos das métricas.",
                  "Amostra descritiva, sem causalidade, ROI ou promoção. Zero pedidos."])
    return "\n".join(lines)
