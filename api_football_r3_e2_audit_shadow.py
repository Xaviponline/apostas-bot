"""E2 one-shot bounded audit of six leagues observed outside E1 on 11 Dec.

The roster is fixed before requesting history; no odds, predictions, model
writes, allowlist changes, retrospective selections or automatic promotion.
"""
from collections import Counter
from contextlib import closing
from datetime import datetime,timedelta
from pathlib import Path
from time import monotonic
import os
import sqlite3
import requests

from fonte_api_football_shadow import TZ,_config,_pedir,_inteiro
from api_football_motor_shadow import _fixture,_historico,_analise
from api_football_same_day_shadow import _unique,_future,HISTORY_DAYS
from api_football_r3_coverage import supported,SENIOR
from api_football_identidade_shadow import categoria
from api_football_weighted_strength import fit as weighted_fit,predict as weighted_predict
from odds_identidade_guard import _normalizar
from analisador_inteligente import AnalisadorInteligente

DB_NAME="af_r3_e2_audit_shadow.sqlite3"
START=datetime(2026,12,11,12,tzinfo=TZ)
END=datetime(2026,12,15,tzinfo=TZ)
ROSTER=((496,2026,"Israel","Liga Alef"),(187,2026,"Algeria","Ligue 2"),
        (790,2026,"Romania","Liga III - Serie 7"),(382,2026,"Israel","Liga Leumit"),
        (791,2026,"Romania","Liga III - Serie 8"),(887,2026,"Egypt","Second League"))
MAX_CALLS=7
RESERVE=100
MAX_SECONDS=60

def _db(path,write=False):
    if write:
        db=sqlite3.connect(str(path),timeout=5)
        db.executescript("""
        CREATE TABLE IF NOT EXISTS run(id INTEGER PRIMARY KEY CHECK(id=1),started REAL NOT NULL,
            state TEXT NOT NULL,calls INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS audit(league INTEGER PRIMARY KEY,season INTEGER NOT NULL,
            state TEXT NOT NULL,ft INTEGER NOT NULL,teams INTEGER NOT NULL,teams8 INTEGER NOT NULL,
            future INTEGER NOT NULL,support INTEGER NOT NULL,w1 INTEGER NOT NULL,selected INTEGER NOT NULL);
        """)
        db.commit()
    else:
        db=sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro",uri=True,timeout=5)
    db.row_factory=sqlite3.Row
    return db

def due(path,now):
    if not START<=now<END:
        return False
    if not Path(path).is_file():
        return True
    with closing(_db(path)) as db:
        return not db.execute("SELECT 1 FROM run WHERE id=1").fetchone()

def _complete(raw,cap):
    if not isinstance(raw,dict):return None
    paging=raw.get("paging")
    rows=raw.get("response")
    if (not isinstance(paging,dict) or paging.get("current")!=1 or paging.get("total")!=1
            or not isinstance(rows,list) or len(rows)>cap or raw.get("results")!=len(rows)):
        return None
    return rows

def _meta(raw):
    rows=_complete(raw,3500)
    if rows is None:return None
    by_id=Counter(_inteiro(r["league"].get("id")) for r in rows
                  if isinstance(r,dict) and isinstance(r.get("league"),dict))
    found=set()
    expected={l:(s,_normalizar(c),_normalizar(n)) for l,s,c,n in ROSTER}
    for r in rows:
        if not isinstance(r,dict):continue
        league,country,seasons=r.get("league"),r.get("country"),r.get("seasons")
        if not isinstance(league,dict) or not isinstance(country,dict) or not isinstance(seasons,list):continue
        l=_inteiro(league.get("id"))
        if l not in expected or by_id[l]!=1 or league.get("type")!="League":continue
        s,c,n=expected[l]
        if (_normalizar(country.get("name")),_normalizar(league.get("name")))!=(c,n):continue
        matches=[x for x in seasons if isinstance(x,dict) and _inteiro(x.get("year"))==s]
        if len(matches)==1 and matches[0].get("current") is True:found.add(l)
    return found

def _analyse(rows,league,season,country,name,now,clock):
    """Count eligible fixtures only; discard all estimated probabilities."""
    # A season payload must not silently mix league/season/country or labels.
    unique=_unique(rows)
    if len(unique)!=len(rows):return ("duplicados/linhas inválidas",0,0,0,0,0,0,0)
    fixtures=[_fixture(row) for row in unique]
    if any(j is None or j["liga_codigo"]!=league or j["season"]!=season
           or (_normalizar(j["pais"]),_normalizar(j["liga"]))!=(_normalizar(country),_normalizar(name))
           for j in fixtures):
        return ("identidade incompatível",0,0,0,0,0,0,0)
    hist=_historico(unique,league,season,now)
    if hist is None:return ("histórico inválido",0,0,0,0,0,0,0)
    hist=[p for p in hist if categoria(p) in SENIOR]
    recent=[p for p in hist if p["timestamp"]>=(now-timedelta(days=HISTORY_DAYS)).timestamp()
            and datetime.fromtimestamp(p["timestamp"],TZ).date()<now.date()]
    teams=Counter(t for p in recent for t in (p["casa_id"],p["fora_id"]))
    future=[j for j in fixtures if categoria(j) in SENIOR and _future(j,clock().astimezone(TZ),now.date())]
    model=AnalisadorInteligente(estatisticas=object())
    wf=weighted_fit(hist,now,league,season)
    support=w1=selected=0
    for j in future:
        if not supported(j,recent):continue
        support+=1
        candidate=weighted_predict(j,wf,now)
        if candidate is None:continue
        w1+=1
        a=_analise(j,recent)
        if a is not None and model._melhor_selecao(a) is not None:selected+=1
    return ("auditada",len(recent),len(teams),sum(n>=8 for n in teams.values()),
            len(future),support,w1,selected)

def report(path):
    lines=["🔎 E2 — AUDITORIA DE COBERTURA | OWNER SHADOW",
           "6 ligas/épocas fixas, não aprovadas. Zero pedidos nesta consulta."]
    if not Path(path).is_file():return "\n".join(lines+["Ainda sem auditoria."])
    with closing(_db(path)) as db:
        run=db.execute("SELECT * FROM run WHERE id=1").fetchone()
        if not run:return "\n".join(lines+["Ainda sem auditoria."])
        lines.append(f"Ronda {datetime.fromtimestamp(run['started'],TZ):%d/%m %H:%M} | {run['state']} | pedidos {run['calls']}/{MAX_CALLS}")
        found={r["league"]:r for r in db.execute("SELECT * FROM audit")}
    for l,s,c,n in ROSTER:
        r=found.get(l)
        if r is None:lines.append(f"• AF {l}/{s} {n}: não consultada");continue
        lines.append(f"• AF {l}/{s} {n}: {r['state']} | FT70d {r['ft']} | equipas ≥8 FT {r['teams8']}/{r['teams']} | futuros {r['future']} | suporte E1 {r['support']} | W1 {r['w1']} | filtros {r['selected']}")
    lines.append("Dados de hoje; sem previsões guardadas, odds ou alargamento automático. FT/seleção não demonstram qualidade.")
    return "\n".join(lines)

class _Stop(Exception):
    pass

def collect(path,now=None,session=None,clock=None):
    clock=clock or (lambda:datetime.now(TZ))
    now=(now or clock()).astimezone(TZ)
    if not due(path,now):return report(path)
    key=_config(os.environ.get("API_FOOTBALL_KEY"))
    # Claim once before any network call. No automatic repeat after interruption.
    with closing(_db(path,True)) as db:
        with db:
            if not db.execute("INSERT OR IGNORE INTO run VALUES(1,?,'running',0)",(now.timestamp(),)).rowcount:
                return report(path)
        state="partial"
        calls=0
        def get(endpoint,params):
            nonlocal calls
            calls+=1
            with db:db.execute("UPDATE run SET calls=? WHERE id=1",(calls,))
            return _pedir(session,endpoint,key,params)
        def save(l,s,values):
            with db:db.execute("INSERT INTO audit VALUES(?,?,?,?,?,?,?,?,?,?)",(l,s,*values))
        try:
            if not key:
                state="sem chave"
                raise _Stop
            session=session or requests.Session()
            deadline=monotonic()+MAX_SECONDS
            raw,err=_pedir(session,"/status",key)
            d=raw.get("response") if not err and isinstance(raw,dict) else None
            sub=d.get("subscription") if isinstance(d,dict) else None
            req=d.get("requests") if isinstance(d,dict) else None
            if (not isinstance(sub,dict) or not isinstance(req,dict) or sub.get("active") is not True
                    or str(sub.get("plan") or "").lower() not in {"pro","ultra","mega"}):
                state="plano/status indisponível"
                raise _Stop
            used,lim=_inteiro(req.get("current")),_inteiro(req.get("limit_day"))
            if None in (used,lim) or lim-used<MAX_CALLS+RESERVE:
                state="quota insuficiente"
                raise _Stop
            raw,err=get("/leagues",{"type":"league","current":"true"})
            meta=_meta(raw) if not err else None
            if meta is None:
                state="metadados indisponíveis/incompletos"
                raise _Stop
            for l,s,c,n in ROSTER:
                actual=clock().astimezone(TZ)
                if monotonic()>=deadline or actual.date()!=now.date() or not START<=actual<END:break
                if l not in meta:
                    save(l,s,("metadados não validados",0,0,0,0,0,0,0))
                    continue
                raw,err=get("/fixtures",{"league":l,"season":s})
                rows=_complete(raw,1500) if not err else None
                if rows is None:
                    save(l,s,("histórico indisponível/incompleto",0,0,0,0,0,0,0))
                    if err and ("limite" in err or "plano" in err or err in {"HTTP 401","HTTP 403","HTTP 429"}):break
                    continue
                try:values=_analyse(rows,l,s,c,n,now,clock)
                except (ValueError,TypeError,KeyError,ArithmeticError,OverflowError,OSError):
                    values=("dados inválidos",0,0,0,0,0,0,0)
                save(l,s,values)
            else:
                state="complete" if db.execute("SELECT COUNT(*) FROM audit WHERE state='auditada'").fetchone()[0]==len(ROSTER) else "complete com exclusões"
        except _Stop:
            pass
        finally:
            with db:db.execute("UPDATE run SET state=? WHERE id=1",(state,))
            # Return the persisted diagnostic, including early exits. Do not mask
            # unexpected exceptions: the shared worker reports those separately.
    return report(path)
