"""Prospective H1 research cohort, independent SQLite database.

One daily attempt, tomorrow NS fixtures only, one immutable prediction per AF ID,
fixed league-season params, final FT only, no odds or official state access.
Failed runs are reported, not silently replayed; no historical predictions.
"""
from collections import Counter,defaultdict
from contextlib import closing
from datetime import datetime,timedelta
from pathlib import Path
from time import monotonic
import json
import logging
import os
import sqlite3
import requests

from fonte_api_football_shadow import _pedir,_config,_inteiro,TZ
from api_football_motor_shadow import _fixture,_fulltime,_historico,RESERVE
from api_football_forca_shadow import UNIVERSO
from api_football_backtest_shadow import _dia,_observados,_metricas
from api_football_h_shadow import VERSION,parametros,prever

GOAL=1000
MIN_DAYS=30
CAP=4000
MAX_SETTLE_DAYS=8
MIN_LEAD=3600
MODELS=("A","B","F","H","HC")
VOID={"PST","CANC","ABD","AWD","WO","AET","PEN"}

def _connect(path,create=False):
    p=Path(path)
    if not create and not p.is_file():
        return None
    db=sqlite3.connect(str(p),timeout=5)
    db.row_factory=sqlite3.Row
    if create:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY,v TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS runs(day TEXT PRIMARY KEY,state TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS retry_claims(day TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS params(liga INTEGER,season INTEGER,p TEXT NOT NULL,
            PRIMARY KEY(liga,season));
        CREATE TABLE IF NOT EXISTS predictions(
            id INTEGER PRIMARY KEY,liga INTEGER NOT NULL,season INTEGER NOT NULL,
            home INTEGER NOT NULL,away INTEGER NOT NULL,ko REAL NOT NULL,day TEXT NOT NULL,
            captured REAL NOT NULL,probs TEXT NOT NULL,
            state TEXT NOT NULL DEFAULT 'pending', gh INTEGER, ga INTEGER);
        CREATE TABLE IF NOT EXISTS settle_days(day TEXT PRIMARY KEY,last_attempt TEXT NOT NULL);
        """)
        db.commit()
    return db

def _get(db,k):
    r=db.execute("SELECT v FROM meta WHERE k=?",(k,)).fetchone()
    return r[0] if r else None

def _meta(db,k,v):
    db.execute("INSERT OR IGNORE INTO meta(k,v) VALUES(?,?)",(k,v))

def _ativar(db,now):
    with db:
        _meta(db,"version",VERSION)
        _meta(db,"start",now.date().isoformat())
    if _get(db,"version")!=VERSION:
        raise ValueError("coorte de outra versão")
    return datetime.fromisoformat(_get(db,"start")).date()

def _counts(db):
    c=Counter({r[0]:r[1] for r in db.execute("SELECT state,count(*) FROM predictions GROUP BY state")})
    return c,sum(c.values())

def _objetivo(db,start,now):
    c,n=_counts(db)
    return c["settled"]>=GOAL and (now.date()-start).days>=MIN_DAYS

def _guardar(db,j,probs,now,alvo):
    if (j["status"]!="NS" or _dia(j)!=alvo or now.date()+timedelta(days=1)!=alvo or
        j["timestamp"]-now.timestamp()<MIN_LEAD or j["liga_codigo"] not in UNIVERSO):
        return False
    if set(probs)!=set(MODELS) or not all(
        len(p)==7 and all(type(x) in (float,int) and 0<=x<=1 for x in p) for p in probs.values()):
        return False
    if db.execute("SELECT count(*) FROM predictions").fetchone()[0]>=CAP:
        return False
    with db:
        c=db.execute("""INSERT OR IGNORE INTO predictions
        (id,liga,season,home,away,ko,day,captured,probs)
        VALUES(?,?,?,?,?,?,?,?,?)""",
        (j["event_id"],j["liga_codigo"],j["season"],j["casa_id"],j["fora_id"],
         j["timestamp"],alvo.isoformat(),now.timestamp(),json.dumps(probs,allow_nan=False)))
    return c.rowcount==1

def _liquidar(db,raw,now,day):
    if not isinstance(raw,list) or len(raw)>10000: return 0
    grupos=defaultdict(list)
    for x in raw:
        j=_fixture(x)
        if j: grupos[j["event_id"]].append(j)
    n=0
    rows=db.execute("SELECT * FROM predictions WHERE state='pending' AND day=?",(day,)).fetchall()
    with db:
        for r in rows:
            js=grupos.get(r["id"],[])
            if len(js)!=1: continue
            j=js[0]
            if (j["liga_codigo"],j["season"],j["casa_id"],j["fora_id"])!=(r["liga"],r["season"],r["home"],r["away"]):
                continue
            if j["status"] in VOID or j["timestamp"]!=r["ko"]:
                db.execute("UPDATE predictions SET state='void' WHERE id=? AND state='pending'",(r["id"],))
                continue
            # At least 3 hours after kickoff; FT fulltime only, immutable.
            if now.timestamp()-r["ko"]<10800: continue
            p=_fulltime(j,now)
            if p is None: continue
            db.execute("UPDATE predictions SET state='settled',gh=?,ga=? WHERE id=? AND state='pending'",
                       (p["golos_casa"],p["golos_fora"],r["id"]))
            n+=1
    return n

def _dias_pendentes(db,now):
    # Oldest least recently attempted first; rotate incomplete provider dates.
    return [r[0] for r in db.execute("""SELECT DISTINCT p.day
        FROM predictions p LEFT JOIN settle_days s ON p.day=s.day
        WHERE p.state='pending' AND p.day<? ORDER BY COALESCE(s.last_attempt,''),p.day LIMIT ?""",
        (now.date().isoformat(),MAX_SETTLE_DAYS))]

def _resumo(db,now):
    start=datetime.fromisoformat(_get(db,"start")).date()
    c,n=_counts(db)
    dias=db.execute("SELECT count(DISTINCT day) FROM predictions").fetchone()[0]
    ligas=db.execute("SELECT count(DISTINCT liga) FROM predictions").fetchone()[0]
    estados=Counter({r[0]:r[1] for r in db.execute("SELECT state,count(*) FROM runs GROUP BY state")})
    pcounts=[json.loads(r[0]) for r in db.execute("SELECT p FROM params")]
    linhas=[f"📊 MODELO {VERSION} — COORTE PROSPETIVA SHADOW",
        f"📅 Início {start} | dias decorridos {(now.date()-start).days}/{MIN_DAYS} | dias de jogos {dias}",
        f"📈 Registados {n} | liquidados {c['settled']}/{GOAL} | pendentes {c['pending']} | anulados {c['void']} | sem resultado {c['expired']}",
        f"🌍 Ligas {ligas}/30 | rondas completas {estados['complete']+estados['complete_exclusions']} (com exclusões {estados['complete_exclusions']}) | incompletas {estados['partial']+estados['running']}",
        f"🎚️ Parâmetros congelados {len(pcounts)} | calibração com ≥30 jogos {sum(p['n_cal']>=30 for p in pcounts)}",
        "🔒 Previsões congeladas antes do jogo; parâmetros por liga/época imutáveis nesta coorte."]
    rows=[]
    for r in db.execute("SELECT probs,gh,ga FROM predictions WHERE state='settled'"):
        p=json.loads(r["probs"])
        y=_observados({"golos_casa":r["gh"],"golos_fora":r["ga"]})
        rows.append((p,y))
    if rows:
        linhas.append("📉 Brier / LogLoss (mesmos jogos, menor é melhor):")
        for i,nome in enumerate(("U2.5","U3.5","Ambas","O1.5","Casa","Empate","Fora")):
            ms=[_metricas([(p[k],p["B"],y) for p,y in rows],i) for k in MODELS]
            linhas.append(f"• {nome}: "+" | ".join(f"{k} {x[0]:.3f}/{x[2]:.3f}" for k,x in zip(MODELS,ms)))
    if _objetivo(db,start,now):
        linhas.append("🏁 Mínimo de 1.000 liquidados e 30 dias atingido; revisão manual, sem promoção.")
    elif n>=CAP:
        linhas.append("⚠️ Teto de registos atingido; só liquidação, revisão manual.")
    else:
        linhas.append("🧪 Coorte em curso; nenhuma conclusão de vantagem financeira.")
    linhas.append("🔒 Sem odds, picks, ROI, CLV ou alterações V1.2–V1.4.")
    return "\n".join(linhas)

def devido_h(path,now):
    if not Path(path).is_file(): return False
    with closing(_connect(path)) as db:
        if _get(db,"version")!=VERSION: return False
        start=datetime.fromisoformat(_get(db,"start")).date()
        if db.execute("SELECT 1 FROM runs WHERE day=?",(now.date().isoformat(),)).fetchone():
            return False
        c,n=_counts(db)
        return bool(c["pending"] or (not _objetivo(db,start,now) and n<CAP))

def relatorio_h(path,agora=None):
    if not Path(path).is_file():
        return "ℹ️ Coorte H ainda não ativada. Usa /api_football_h_iniciar."
    now=(agora or datetime.now(TZ)).astimezone(TZ)
    with closing(_connect(path)) as db:
        if _get(db,"version")!=VERSION:
            return "⛔ Coorte H incompatível; sem alterações."
        return _resumo(db,now)

def executar_h(path,ativar=False,agora=None,sessao=None,clock=None):
    """Report a safe technical cause instead of the generic worker failure."""
    try:
        return _executar_h(path,ativar,agora,sessao,clock)
    except Exception as exc:
        # Never log exception strings, payloads, credentials or official paths.
        logging.warning("AF_H_SHADOW | execução falhou tipo=%s",type(exc).__name__)
        return ("⚠️ Coorte H: erro técnico ("+type(exc).__name__+
                "). Registos já confirmados preservados; sem alterações oficiais. "
                "Consulta /api_football_h_status.")

def _executar_h(path,ativar=False,agora=None,sessao=None,clock=None):
    now=agora or datetime.now(TZ)
    if now.utcoffset() is None: return "⛔ Data sem fuso."
    now=now.astimezone(TZ)
    clock=clock or (lambda:datetime.now(TZ))
    if not ativar and not Path(path).is_file(): return "ℹ️ Coorte H não ativada."
    # Idempotent schema migration only for an existing, activated database
    # or explicit owner activation. No deletion/reset of existing records.
    with closing(_connect(path,create=True)) as db:
        if ativar: start=_ativar(db,now)
        elif _get(db,"version")==VERSION: start=datetime.fromisoformat(_get(db,"start")).date()
        else: return "⛔ Coorte H incompatível."
        dia=now.date().isoformat()
        # Claim before any HTTP request; durable duplicate protection.
        with db:
            c=db.execute("INSERT OR IGNORE INTO runs(day,state) VALUES(?,'running')",(dia,))
        if c.rowcount!=1:
            estado=db.execute("SELECT state FROM runs WHERE day=?",(dia,)).fetchone()[0]
            # One explicit OWNER retry only for interrupted/partial rounds.
            # Normal automatic collection remains once per day; no second
            # attempt after a completed round. Existing predictions and
            # parameters remain immutable.
            if not ativar or estado not in {"running","partial"}:
                return "ℹ️ Ronda H já tentada hoje; sem pedidos repetidos.\n"+_resumo(db,now)
            with db:
                retry=db.execute("INSERT OR IGNORE INTO retry_claims(day) VALUES(?)",(dia,))
                if retry.rowcount!=1:
                    return "ℹ️ Repetição manual H já utilizada hoje.\n"+_resumo(db,now)
                db.execute("UPDATE runs SET state='running' WHERE day=?",(dia,))
        erros=Counter()
        exclusoes=Counter()
        novos=liquidados=0
        consultadas=0
        chave=_config(os.environ.get("API_FOOTBALL_KEY"))
        def finalizar():
            with db:
                estado="partial" if erros else "complete_exclusions" if exclusoes else "complete"
                db.execute("UPDATE runs SET state=? WHERE day=?",(estado,dia))
            info=f"📡 Históricos consultados: {consultadas} | novos registos: {novos} | novas liquidações: {liquidados}"
            if exclusoes: info+="\nℹ️ Exclusões por qualidade: "+", ".join(f"{k}: {v}" for k,v in sorted(exclusoes.items()))
            if erros: info+="\n⚠️ Falhas técnicas/proteções: "+", ".join(f"{k}: {v}" for k,v in sorted(erros.items()))
            return info+"\n"+_resumo(db,now)
        if not chave:
            erros["chave indisponível"]+=1
            return finalizar()
        sessao=sessao or requests.Session()
        raw,err=_pedir(sessao,"/status",chave)
        d=raw.get("response") if not err and isinstance(raw,dict) else None
        sub,req=(d.get("subscription"),d.get("requests")) if isinstance(d,dict) else (None,None)
        if not isinstance(sub,dict) or not isinstance(req,dict):
            erros["status/quota indisponível"]+=1
            return finalizar()
        used,lim=_inteiro(req.get("current")),_inteiro(req.get("limit_day"))
        if sub.get("active") is not True or str(sub.get("plan") or "").lower() not in {"pro","ultra","mega"} or None in (used,lim) or lim-used<1+len(UNIVERSO)+MAX_SETTLE_DAYS+RESERVE:
            erros["plano/quota insuficiente"]+=1
            return finalizar()
        deadline=monotonic()+120
        # First settle, including rotation of past unresolved dates.
        for day in _dias_pendentes(db,now):
            if monotonic()>=deadline:
                erros["tempo máximo"]+=1
                break
            with db:
                db.execute("INSERT OR REPLACE INTO settle_days(day,last_attempt) VALUES(?,?)",(day,dia))
            raw,err=_pedir(sessao,"/fixtures",chave,{"date":day,"timezone":"Europe/Lisbon"})
            if err:
                erros["liquidação "+err]+=1
                return finalizar()
            resposta=raw.get("response")
            if not isinstance(resposta,list) or len(resposta)>10000:
                erros["liquidação inválida"]+=1
                return finalizar()
            liquidados+=_liquidar(db,resposta,clock(),day)
        # Exclude old unresolved outcomes only after their pending dates received
        # at least one post-expiry attempt. Never silently call them losses.
        with db:
            db.execute("""UPDATE predictions SET state='expired' WHERE state='pending'
                AND day<? AND day IN (SELECT day FROM settle_days WHERE last_attempt=?)""",
                ((now.date()-timedelta(days=14)).isoformat(),dia))
        if _objetivo(db,start,now) or _counts(db)[1]>=CAP:
            return finalizar()
        if monotonic()>=deadline:
            erros["tempo máximo"]+=1
            return finalizar()
        alvo=now.date()+timedelta(days=1)
        raw,err=_pedir(sessao,"/fixtures",chave,{"date":alvo.isoformat(),"timezone":"Europe/Lisbon"})
        if err:
            erros["calendário "+err]+=1
            return finalizar()
        dados=raw.get("response")
        if not isinstance(dados,list) or len(dados)>10000:
            erros["calendário inválido"]+=1
            return finalizar()
        grupos=defaultdict(list)
        counts=Counter()
        for item in dados:
            j=_fixture(item)
            if j is None: continue
            counts[j["event_id"]]+=1
            if j["liga_codigo"] in UNIVERSO and _dia(j)==alvo and j["status"]=="NS":
                grupos[(j["liga_codigo"],j["season"])].append(j)
        if len(grupos)>len(UNIVERSO):
            erros["mais de 30 liga/época no calendário"]+=1
            return finalizar()
        for (lid,season),js in sorted(grupos.items()):
            # Skip already frozen IDs when resuming an incomplete round.
            js=[j for j in js if not db.execute("SELECT 1 FROM predictions WHERE id=?",(j["event_id"],)).fetchone()]
            if not js: continue
            if monotonic()>=deadline:
                erros["tempo máximo"]+=1
                break
            consultadas+=1
            raw,err=_pedir(sessao,"/fixtures",chave,{"league":lid,"season":season})
            if err:
                erros[err]+=1
                if "limite" in err or "plano" in err or "HTTP 429" in err: break
                continue
            hist=_historico(raw.get("response"),lid,season,now)
            if hist is None:
                erros["histórico inválido"]+=1
                continue
            par=db.execute("SELECT p FROM params WHERE liga=? AND season=?",(lid,season)).fetchone()
            if par:
                params=json.loads(par[0])
            else:
                try:
                    params=parametros(hist,start)
                except (ValueError,TypeError,KeyError,ArithmeticError) as exc:
                    erros["ajuste "+type(exc).__name__]+=1
                    continue
                with db:
                    db.execute("INSERT OR IGNORE INTO params(liga,season,p) VALUES(?,?,?)",(lid,season,json.dumps(params,allow_nan=False)))
            for j in js:
                if counts[j["event_id"]]!=1: continue
                try:
                    probs=prever(j,hist,params,now.date())
                except (ValueError,TypeError,KeyError,ArithmeticError) as exc:
                    erros["previsão "+type(exc).__name__]+=1
                    continue
                if probs is None:
                    exclusoes["amostra insuficiente"]+=1
                    continue
                # Actual clock at write; a delayed request must not backdate capture.
                if _guardar(db,j,probs,clock(),alvo): novos+=1
                else: erros["registo rejeitado pela proteção"]+=1
        return finalizar()
