"""R3 automatic OWNER-only recovery, isolated from official forecasts/picks.
Uses R2 base league math, not a promotion of V1.2/H1. No prices or bets.
Durable claims, no retrospective predictions; old ESPN IDs never used here.
"""
from collections import Counter
from contextlib import closing
from datetime import datetime
from math import isfinite
from pathlib import Path
import json
import logging
import os
import sqlite3
import requests

from fonte_api_football_shadow import TZ,_pedir,_config,_inteiro
from api_football_same_day_shadow import report,_future,_unique,MIN_LEAD
from api_football_motor_shadow import _fixture,_fulltime
from api_football_forca_shadow import UNIVERSO
from api_football_r3_coverage import PANEL_CAP,VERSION as COVERAGE_VERSION,policy_for
from analisador_inteligente import AnalisadorInteligente

SLOTS=(9,10,13,16,19)
MAX_SETTLE=3
VOID={"PST","CANC","ABD","AWD","WO","AET","PEN"}

def _connect(path,write=False):
    if write:
        db=sqlite3.connect(str(path),timeout=5)
        db.executescript("""
        CREATE TABLE IF NOT EXISTS runs(day TEXT,slot INTEGER,state TEXT NOT NULL,PRIMARY KEY(day,slot));
        CREATE TABLE IF NOT EXISTS predictions(
            id INTEGER PRIMARY KEY,day TEXT NOT NULL,liga INTEGER NOT NULL,season INTEGER NOT NULL,
            home INTEGER NOT NULL,away INTEGER NOT NULL,ko REAL NOT NULL,captured REAL NOT NULL,
            name TEXT NOT NULL,league TEXT NOT NULL,market TEXT NOT NULL,prob REAL NOT NULL,
            rank INTEGER NOT NULL,sent INTEGER NOT NULL DEFAULT 0,state TEXT NOT NULL DEFAULT 'pending',
            gh INTEGER,ga INTEGER);
        CREATE TABLE IF NOT EXISTS weighted_w1(
            id INTEGER PRIMARY KEY, version TEXT NOT NULL, captured REAL NOT NULL,
            probs TEXT NOT NULL, lh REAL NOT NULL, la REAL NOT NULL,
            n INTEGER NOT NULL, weight REAL NOT NULL, home_weight REAL NOT NULL, away_weight REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS coverage_r3(
            id INTEGER PRIMARY KEY,policy TEXT NOT NULL,country TEXT NOT NULL,league TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS settle_runs(day TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS settle_dates(day TEXT PRIMARY KEY,last_attempt TEXT NOT NULL);
        """)
        db.commit()
    else:
        db=sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro",uri=True,timeout=5)
    db.row_factory=sqlite3.Row
    return db

def _slot(now):
    return max((h for h in SLOTS if h<=now.hour),default=None) if now.hour<22 else None

def _old_days(db,now):
    return [r[0] for r in db.execute("""SELECT DISTINCT p.day FROM predictions p
        LEFT JOIN settle_dates d ON d.day=p.day
        WHERE p.state='pending' AND p.day<? ORDER BY COALESCE(d.last_attempt,''),p.day LIMIT ?""",
        (now.date().isoformat(),MAX_SETTLE))]

def due(path,now,fallback):
    slot=_slot(now)
    if slot is None:return False,False
    if not Path(path).is_file():return bool(fallback),False
    day=now.date().isoformat()
    with closing(_connect(path)) as db:
        generate=bool(fallback and not db.execute(
            "SELECT 1 FROM runs WHERE day=? AND (state='complete' OR slot=?)",(day,slot)).fetchone())
        settle=bool(_old_days(db,now) and not db.execute("SELECT 1 FROM settle_runs WHERE day=?",(day,)).fetchone())
        return generate,settle

def _freeze(db,day,top,now,slot,clock):
    """Atomic panel + completion; at most twelve new immutable AF IDs."""
    with db:
        saved=0
        for rank,(s,j) in enumerate(top[:PANEL_CAP],1):
            actual=clock().astimezone(TZ)
            if actual.date()!=day or not _future(j,actual,day):continue
            expanded=j["liga_codigo"] not in UNIVERSO
            policy=policy_for(j,day) if expanded else None
            if expanded and (policy is None or s.get("expanded_league")!=policy
                             or not isinstance(s.get("weighted_candidate"),dict)):continue
            p=s.get("probabilidade")
            m=s.get("mercado")
            if m not in AnalisadorInteligente.LIMITES or type(p) not in (int,float) or not isfinite(p) or not 0<p<1:
                raise ValueError("invalid probability/market")
            c=db.execute("""INSERT OR IGNORE INTO predictions
                (id,day,liga,season,home,away,ko,captured,name,league,market,prob,rank)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (j["event_id"],day.isoformat(),j["liga_codigo"],j["season"],j["casa_id"],j["fora_id"],
                 j["timestamp"],actual.timestamp(),j["casa"]+" vs "+j["fora"],j["liga"],m,p,rank))
            saved+=c.rowcount
            if c.rowcount and expanded:
                db.execute("INSERT INTO coverage_r3 VALUES(?,?,?,?)",(j["event_id"],policy,j["pais"],j["liga"]))
            # Only a genuinely new pregame R3 record can carry a W1 candidate.
            candidate=s.get("weighted_candidate")
            if c.rowcount and candidate is not None:
                from api_football_weighted_strength import VERSION
                probs=candidate["probabilities"]
                numeric=("lh","la","weight","home_weight","away_weight")
                if (candidate["version"]==VERSION and m in probs and
                    all(type(v) in (float,int) and isfinite(v) and 0<=v<=1 for v in probs.values()) and
                    all(type(candidate[k]) in (float,int) and isfinite(candidate[k]) and candidate[k]>0 for k in numeric)
                    and type(candidate["n"]) is int and candidate["n"]>=20):
                    db.execute("""INSERT INTO weighted_w1(id,version,captured,probs,lh,la,n,weight,home_weight,away_weight) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                        (j["event_id"],VERSION,actual.timestamp(),json.dumps(probs,allow_nan=False),
                         candidate["lh"],candidate["la"],candidate["n"],candidate["weight"],
                         candidate["home_weight"],candidate["away_weight"]))
                elif expanded:
                    # Fail closed: the expanded cohort requires a valid W1 companion.
                    raise ValueError("invalid W1 for expanded league")
        if clock().astimezone(TZ).date()!=day:raise RuntimeError("day rollover")
        db.execute("UPDATE runs SET state='complete' WHERE day=? AND slot=?",(day.isoformat(),slot))
        return saved

def _outcome(m,h,a):
    return {"Vitória Casa":h>a,"Vitória Fora":a>h,"Ambas Marcam":h>0 and a>0,
            "Over 2.5 Golos":h+a>2,"Under 2.5 Golos":h+a<3,"Under 3.5 Golos":h+a<4,
            "Over 1.5 Golos":h+a>1,"1X (Casa ou Empate)":h>=a,"X2 (Empate ou Fora)":a>=h}[m]

def _settle(db,now,sessao,clock,audit_path=None):
    day=now.date().isoformat()
    days=_old_days(db,now)
    if not days:return ""
    with db:
        if not db.execute("INSERT OR IGNORE INTO settle_runs VALUES(?)",(day,)).rowcount:return ""
    key=_config(os.environ.get("API_FOOTBALL_KEY"))
    if not key:return "⚠️ R3 resultados: chave indisponível."
    raw,err=_pedir(sessao,"/status",key)
    d=raw.get("response") if not err and isinstance(raw,dict) else None
    sub=d.get("subscription") if isinstance(d,dict) else None
    req=d.get("requests") if isinstance(d,dict) else None
    if not isinstance(sub,dict) or not isinstance(req,dict):return "⚠️ R3 resultados: quota indisponível."
    used,lim=_inteiro(req.get("current")),_inteiro(req.get("limit_day"))
    if sub.get("active") is not True or str(sub.get("plan") or "").lower() not in {"pro","ultra","mega"} or None in (used,lim) or lim-used<len(days)+20:
        return "⚠️ R3 resultados: reserva de quota protegida."
    counts=Counter()
    for target in days:
        if clock().astimezone(TZ).date()!=now.date():break
        with db:db.execute("INSERT OR REPLACE INTO settle_dates VALUES(?,?)",(target,day))
        raw,err=_pedir(sessao,"/fixtures",key,{"date":target,"timezone":"Europe/Lisbon"})
        if err:
            counts["falhas"]+=1
            if "limite" in err or "plano" in err or "HTTP 429" in err:break
            continue
        items=raw.get("response")
        if not isinstance(items,list) or len(items)>10000:
            counts["falhas"]+=1;continue
        js={j["event_id"]:j for item in _unique(items) if (j:=_fixture(item)) is not None}
        current=clock().astimezone(TZ)
        with db:
            for r in db.execute("SELECT * FROM predictions WHERE day=? AND state='pending'",(target,)).fetchall():
                j=js.get(r["id"])
                if not j or (j["liga_codigo"],j["season"],j["casa_id"],j["fora_id"])!=(r["liga"],r["season"],r["home"],r["away"]):continue
                if j["timestamp"]!=r["ko"] or j["status"] in VOID:
                    db.execute("UPDATE predictions SET state='void' WHERE id=?",(r["id"],))
                    counts["anulados"]+=1;continue
                if current.timestamp()-r["ko"]<10800:continue
                p=_fulltime(j,current)
                if p is None:continue
                h,a=p["golos_casa"],p["golos_fora"]
                win=_outcome(r["market"],h,a)
                db.execute("UPDATE predictions SET state='settled',gh=?,ga=? WHERE id=?",(h,a,r["id"]))
                counts["acertos" if win else "falhas modelo"]+=1
        # The R3 result transaction has committed. Research failure cannot undo it.
        if audit_path is not None:
            try:
                from api_football_selection_store import settle as audit_settle
                audit_settle(audit_path,target,js,current)
            except Exception:
                logging.warning("SA1 | settlement unavailable; R3 preserved")
    return "📊 R3 — RESULTADOS EXPERIMENTAIS\n"+f"Acertos {counts['acertos']} | Falhas modelo {counts['falhas modelo']} | Anulados {counts['anulados']} | Falhas API {counts['falhas']}\nSem ROI ou valor confirmado."

def run(path,generate,settle,agora=None,sessao=None,clock=None,pb_capture=None):
    now=(agora or datetime.now(TZ)).astimezone(TZ)
    clock=clock or (lambda:datetime.now(TZ))
    slot=_slot(now)
    if slot is None:return "ℹ️ R3 fora da janela."
    day=now.date().isoformat()
    sessao=sessao or requests.Session()
    from api_football_selection_store import archive_path,enabled,save,summary
    audit_path=archive_path(path)
    with closing(_connect(path,True)) as db:
        messages=[]
        if generate:
            # Claim before network and never replay a completed day.
            with db:
                complete=db.execute("SELECT 1 FROM runs WHERE day=? AND state='complete'",(day,)).fetchone()
                claimed=not complete and db.execute("INSERT OR IGNORE INTO runs VALUES(?,?,'running')",(day,slot)).rowcount
            if claimed:
                try:
                    kwargs={}
                    if pb_capture is not None:
                        from research_lab.pb_producer import packets_from_frozen
                        def history_capture(top,histories,cutoff,actual):
                            packets,excluded=packets_from_frozen(db,top,histories,cutoff,actual)
                            pb_capture(packets,excluded)
                        kwargs["history_capture"]=history_capture
                    if enabled(now):
                        kwargs["audit_capture"]=lambda packet:save(audit_path,packet,db,clock())
                    messages.append(report(now,sessao,clock,
                        capture=lambda d,top,t:_freeze(db,d,top,t,slot,clock),**kwargs))
                finally:
                    with db:db.execute("UPDATE runs SET state='partial' WHERE day=? AND slot=? AND state='running'",(day,slot))
        if settle:
            settled=_settle(db,now,sessao,clock,audit_path=audit_path)
            messages.append(settled)
            if settled and settled.startswith("📊 R3 — RESULTADOS EXPERIMENTAIS"):
                try:
                    from api_football_r3_comparison_shadow import report as paired_report
                    comparison=paired_report(path,clock())
                    # Leave room for the worker's Telegram suffix; keep the
                    # original settlement result even when diagnostics are long.
                    combined="\n\n".join([*messages,comparison])
                    if len(combined.encode("utf-16-le"))//2<=3800:
                        messages.append(comparison)
                    else:
                        messages.append("📐 Comparação pareada disponível no privado: /r3_comparacao")
                except Exception:
                    logging.warning("AF_R3_COMPARE_SHADOW | comparação local indisponível")
        if audit_path.is_file():
            try:
                audit_summary=summary(audit_path)
                if len("\n\n".join([*messages,audit_summary]).encode("utf-16-le"))//2<=3800:
                    messages.append(audit_summary)
            except Exception:
                logging.warning("SA1 | summary unavailable")
        return "\n\n".join(x for x in messages if x) or "ℹ️ R3 já reclamado; sem novos pedidos."

def deliver(path,now,send,quote=None):
    """Polling thread; one pregame message per tick; no API/odds calls here.
    At-least-once on ambiguous Telegram failure, marked only after success.
    """
    if not Path(path).is_file():return False
    with closing(_connect(path)) as db:
        r=db.execute("""SELECT * FROM predictions WHERE day=? AND state='pending' AND sent=0
            AND ko>=? AND ko<=? ORDER BY ko,rank LIMIT 1""",
            (now.date().isoformat(),now.timestamp()+MIN_LEAD,now.timestamp()+9000)).fetchone()
        if not r:return False
        msg=("🔬 R3 — ANÁLISE EXPERIMENTAL | OWNER\n"
             f"#{r['rank']} • {r['name']}\n{r['league']} | {datetime.fromtimestamp(r['ko'],TZ):%H:%M}\n"
             f"Mercado em teste: {r['market']} | estimativa {r['prob']:.1%}\n"
             f"Congelada às {datetime.fromtimestamp(r['captured'],TZ):%H:%M} | AF {r['id']}\n"
             "Horário da captura; sem indicação de aposta.\n")
        try:
            from api_football_weighted_view import detail as weighted_detail
            comparison=weighted_detail(db,r)
            if comparison:msg+=comparison+"\n"
        except Exception:
            logging.warning("AF_W1_SHADOW | comparação local indisponível")
        detail=None
        if quote is not None:
            try:detail=quote(r,now)
            except Exception:logging.warning("AF_R4_SHADOW | consulta local indisponível")
        msg+=detail or "Sem odd Betano validada, sem VALUE, sem indicação de aposta. Horário da captura, não reconfirmado."
        send(msg)
    with closing(_connect(path,True)) as db:
        with db:db.execute("UPDATE predictions SET sent=1 WHERE id=?",(r["id"],))
    return True

def status(path,now=None):
    now=now or datetime.now(TZ)
    title="🛠️ R3 — RECUPERAÇÃO AUTOMÁTICA | OWNER SHADOW"
    if not Path(path).is_file():return title+"\nAinda sem rondas. Automático quando a análise antiga falha; 09h–22h."
    with closing(_connect(path)) as db:
        rows=db.execute("SELECT * FROM predictions").fetchall()
        today=[r for r in rows if r["day"]==now.date().isoformat()]
        done=[r for r in rows if r["state"]=="settled"]
        wins=sum(_outcome(r["market"],r["gh"],r["ga"]) for r in done)
        runs=db.execute("SELECT slot,state FROM runs WHERE day=? ORDER BY slot",(now.date().isoformat(),)).fetchall()
        return "\n".join([title,f"Hoje: {len(today)}/{max(PANEL_CAP,len(today))} congeladas | {sum(r['sent'] for r in today)} enviadas",
            f"Rondas hoje: "+(", ".join(f"{r['slot']:02d}h {r['state']}" for r in runs) or "nenhuma"),
            f"Total: {len(rows)} | liquidadas {len(done)} | acertos {wins} | falhas {len(done)-wins} | pendentes {sum(r['state']=='pending' for r in rows)} | anuladas {sum(r['state']=='void' for r in rows)}",
            "🔒 Separado do oficial; sem odds, VALUE, ROI ou promoção."])

def round_complete(path,now):
    """Read-only check of the actual daily R3 completion, not legacy markers."""
    if path is None or not Path(path).is_file():return False
    with closing(_connect(path)) as db:
        return bool(db.execute("SELECT 1 FROM runs WHERE day=? AND state='complete'",
                               (now.astimezone(TZ).date().isoformat(),)).fetchone())

def daily_summary(path,now=None):
    """Yesterday's immutable R3 results, separate from archived official history."""
    from datetime import timedelta
    now=(now or datetime.now(TZ)).astimezone(TZ)
    day=(now.date()-timedelta(days=1)).isoformat()
    title="📊 API-FOOTBALL R3 — "+day+" | OWNER experimental"
    if path is None or not Path(path).is_file():return title+"\nAinda sem registos."
    with closing(_connect(path)) as db:
        rows=db.execute("SELECT * FROM predictions WHERE day=?",(day,)).fetchall()
    done=[r for r in rows if r["state"]=="settled"]
    wins=sum(_outcome(r["market"],r["gh"],r["ga"]) for r in done)
    return "\n".join([title,
        f"Registadas {len(rows)} | enviadas {sum(r['sent'] for r in rows)} | liquidadas {len(done)}",
        f"✅ {wins} | ❌ {len(done)-wins} | pendentes {sum(r['state']=='pending' for r in rows)} | anuladas {sum(r['state']=='void' for r in rows)}",
        "Sem apostas reais; não misturar com V1.2–V1.4."])
