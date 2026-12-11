"""R4: one prospective Betano PT observation per frozen R3 fixture.
Uses serial shared transport, strict B2 identity/market checks and existing
P2 metadata renewal limits. No official odds, picks, snapshots or bets.
"""
from contextlib import closing,nullcontext
from collections import Counter
from datetime import datetime
from math import isfinite
from pathlib import Path
from time import monotonic
import sqlite3

from fonte_api_football_shadow import TZ
from api_football_recovery_auto_shadow import _connect,MIN_LEAD
from api_football_painel_shadow import _same,_ro
from api_football_betano_alargado_shadow import _inspect
from api_football_r4_equivalences import pairs as eligible_pairs,names_match
from api_football_identidade_shadow import _par_controlado,_contexto_incompativel
from api_football_freshness_shadow import _identity
from api_football_identidade_shadow import relatorio_identidade_shadow
from api_football_panel_auto_shadow import _cache_info,refresh
from odds_identidade_guard import _instante_iso,_normalizar

RESERVE=50
BATCH=4
MAX_AGE=3600
SEND_AGE=600
SECONDS=40
NEAR_MIN=1800
NEAR_MAX=3600
NEAR_BATCH=2
# Explicit full-match market labels, on top of existing strict B2 checks.
NAMES={
    "Vitória Casa":{"full time result","match result","1x2"},
    "Vitória Fora":{"full time result","match result","1x2"},
    "Ambas Marcam":{"both teams to score","both teams score","btts"},
    "1X (Casa ou Empate)":{"double chance"},
    "X2 (Empate ou Fora)":{"double chance"},
}
TOTALS={"over under full time","total goals","goals over under","match goals"}

def _db(path):
    db=sqlite3.connect(str(path),timeout=5)
    db.row_factory=sqlite3.Row
    db.execute("""CREATE TABLE IF NOT EXISTS quotes(
        id INTEGER PRIMARY KEY,day TEXT NOT NULL,attempted REAL NOT NULL,state TEXT NOT NULL,
        observed REAL,price REAL,changed REAL,op TEXT,tid TEXT,oh TEXT,oa TEXT,mid TEXT,oid TEXT)""")
    db.execute("""CREATE TABLE IF NOT EXISTS identity_diagnostics(
        id INTEGER PRIMARY KEY,day TEXT NOT NULL,reason TEXT NOT NULL,detail TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS reference_pinnacle(
        day TEXT PRIMARY KEY,id INTEGER NOT NULL,attempted REAL NOT NULL,state TEXT NOT NULL,observed REAL,data TEXT)""")
    db.commit()
    return db

def _identity_diagnostic(r,jogos,fixtures,ids_af,now):
    """Explain a rejected link without approving a new association.
    Uses only the catalogues already fetched by this R4 batch.
    """
    def short(s,n=70):
        return " ".join(str(s or "").split())[:n]
    current=[j for j in jogos if j["event_id"]==r["id"]]
    if ids_af[r["id"]]>1:return "ID AF duplicado",""
    if len(current)!=1:return "AF não consta como futuro NS",""
    j=current[0]
    if not _same(r,j):return "AF diverge da previsão congelada",""
    pair=_par_controlado(j["casa"],j["fora"])
    if pair is None:return "nomes AF inválidos",""
    exact=[];timed=[];near=[];hints=[]
    for i in fixtures:
        if not isinstance(i,dict):continue
        p=_par_controlado(i.get("participant1Name"),i.get("participant2Name"))
        ts=_instante_iso(i.get("startTime"))
        if p is None:continue
        if p==pair:
            exact.append(i)
            if ts is not None and ts>now.timestamp() and abs(ts-j["timestamp"])<=1800:
                near.append(i)
                if abs(ts-j["timestamp"])<=300:timed.append(i)
        elif (p[2:]==pair[2:] and sum(p[k]==pair[k] for k in (0,1))==1 and ts is not None
              and ts>now.timestamp() and abs(ts-j["timestamp"])<=300 and not _contexto_incompativel(j,i)):
            hints.append(i)
    def label(i):
        return short(i.get("participant1Name"))+" / "+short(i.get("participant2Name"))+" | "+short(i.get("tournamentName"))
    if len(near)>1:return "pares ambíguos na janela de 30 min",f"{len(near)} candidatos"
    if timed:
        i=timed[0]
        if _contexto_incompativel(j,i):return "contexto incompatível",label(i)
        identity=_identity(i)
        if not all(identity) or identity[2]==identity[3]:return "IDs OP incompletos",label(i)
        if sum(1 for x in fixtures if isinstance(x,dict) and str(x.get("fixtureId")).strip()==str(i.get("fixtureId")).strip())!=1:
            return "ID OP duplicado",label(i)
        return "par presente; liga/identidade sem prova",short(j["liga"])+" ↔ "+label(i)
    if exact:return "par presente; horário não comprovado",label(exact[0]) if len(exact)==1 else f"{len(exact)} pares"
    if len(hints)==1:return "pista de uma equipa; não validada",label(hints[0])
    if hints:return "pistas múltiplas; não validadas",f"{len(hints)} candidatos"
    return "sem par ou pista controlada no catálogo",""

def _quote(data,j,i,market,catalog,now):
    identity=_identity(i)
    if not all(identity) or identity[2]==identity[3]:return "IDs não comprovados",None
    if not isinstance(data,dict) or _identity(data)!=identity:return "IDs payload não comprovados",None
    for item in (i,data):
        t=_instante_iso(item.get("startTime"))
        if t is None or abs(t-j["timestamp"])>300:return "hora não comprovada",None
    if _par_controlado(j['casa'],j['fora'])!=_par_controlado(i.get('participant1Name'),i.get('participant2Name')):
        if not names_match(j,i,data):return "nomes payload não comprovados",None
    prices={}
    st,_,_,available,fresh,amb=_inspect(data,j,i,now,catalog,diagnostic=True,
        target_quotes=prices,quote_targets=(market,),pair_check=names_match)
    if market in amb:return "mercado ambíguo",None
    if market not in available:return "mercado não identificado",None
    if market not in fresh:return "timestamp não recente",None
    price,stamp,mid,oid=prices[market]
    meta=catalog.get(mid,{})
    names=TOTALS if market.startswith(("Under ","Over ")) else NAMES.get(market,set())
    if _normalizar(meta.get("name")) not in names:return "rótulo de mercado não comprovado",None
    changed=_instante_iso(stamp)
    if changed is None or not 0<=now.timestamp()-changed<=MAX_AGE:
        return "timestamp fora de 60 min",None
    if not isfinite(price) or not 1<price<1000:return "preço inválido",None
    return "observada",(now.timestamp(),price,changed,*identity,mid,oid)

def _pending(r3,path,now,near=False):
    if not Path(r3).is_file():return []
    with closing(_connect(r3)) as db:
        rows=[dict(r) for r in db.execute("""SELECT * FROM predictions WHERE day=? AND state='pending' AND sent=?
            AND ko>=? AND ko<=? ORDER BY ko,rank""",
            (now.date().isoformat(),int(near),now.timestamp()+(NEAR_MIN if near else MIN_LEAD),now.timestamp()+(NEAR_MAX if near else 9000)))]
    if Path(path).is_file():
        with closing(_ro(path)) as db:
            attempted={r[0] for r in db.execute("SELECT id FROM quotes WHERE day=?",(now.date().isoformat(),))}
        rows=[r for r in rows if r["id"] not in attempted]
    return rows[:NEAR_BATCH if near else BATCH]

def _finish(db,r,state,quote=None):
    with db:
        if quote is None:
            db.execute("UPDATE quotes SET state=? WHERE id=? AND state='running'",(state,r["id"]))
        else:
            db.execute("""UPDATE quotes SET state=?,observed=?,price=?,changed=?,op=?,tid=?,oh=?,oa=?,mid=?,oid=?
                WHERE id=? AND state='running'""",(state,*quote,r["id"]))

def step(r3,path,b2,p2,odds,permite,prioridade,now=None,clock=None,mono=None,sessao=None,first_path=None):
    # A separate database is mandatory for the second capture. Never overwrite
    # a first observation or reconstruct a missed first observation.
    near=first_path is not None
    if near and Path(path).resolve()==Path(first_path).resolve():raise ValueError("near requires separate storage")
    def in_window(r,t):
        lead=r["ko"]-t.timestamp()
        return t.date()==now.date() and (NEAR_MIN<=lead<=NEAR_MAX if near else MIN_LEAD<=lead<=9000)
    first={}
    if near and Path(first_path).is_file():
        with closing(_ro(first_path)) as db:
            first={r["id"]:dict(r) for r in db.execute("SELECT * FROM quotes WHERE day=? AND state='observada'",(now.date().isoformat() if now else datetime.now(TZ).date().isoformat(),))}
    now=now or datetime.now(TZ);clock=clock or (lambda:datetime.now(TZ));mono=mono or monotonic
    pending=_pending(r3,path,now,near)
    if not pending or prioridade():return
    if getattr(odds,"provider",None)!="oddspapi" or getattr(odds,"papi_bookmaker",None)!="betano.pt" or not getattr(odds,"configurada",False):return
    if not permite("ODDS_AUTO",RESERVE):return
    start=mono()
    catalog,_,_=_cache_info(b2,now)
    if not catalog and Path(p2).is_file():
        refresh(p2,b2,odds,permite,prioridade,now,clock)
        catalog,_,_=_cache_info(b2,clock())
    if not catalog:return
    current=clock()
    if current.date()!=now.date() or prioridade() or mono()-start>=SECONDS:return
    with closing(_db(path)) as db:
        claimed=[]
        with db:
            for r in pending:
                if not in_window(r,current):continue
                if db.execute("INSERT OR IGNORE INTO quotes(id,day,attempted,state) VALUES(?,?,?,'running')",
                              (r["id"],r["day"],current.timestamp())).rowcount:claimed.append(r)
        if not claimed:return
        def cb(jogos,fixtures,n,a,ids):
            veto={}
            pairs=eligible_pairs(jogos,fixtures,n,a,ids,Path(r3).parent / "af_mapa_shadow.sqlite3",veto=veto)
            ctx=getattr(odds,"contexto_operacao",None)
            for r in claimed:
                pair=pairs.get(r["id"])
                if not pair or not _same(r,pair[0]):
                    _finish(db,r,"identidade não comprovada")
                    try:
                        reason,detail=(veto[r["id"]],"evidência histórica incompatível") if r["id"] in veto else _identity_diagnostic(r,jogos,fixtures,ids,n)
                        with db:db.execute("INSERT OR IGNORE INTO identity_diagnostics VALUES(?,?,?,?)",(r["id"],r["day"],reason,detail))
                    except Exception:
                        pass
                    continue
                j,i=pair
                if not all(_identity(i)) or _identity(i)[2]==_identity(i)[3]:
                    _finish(db,r,"IDs não comprovados");continue
                old=first.get(r["id"])
                if old and _identity(i)!=tuple(old[k] for k in ("op","tid","oh","oa")):
                    _finish(db,r,"identidade divergente da primeira");continue
                cur=clock()
                if not in_window(r,cur) or mono()-start>=SECONDS or prioridade() or not permite("ODDS_AUTO",RESERVE):
                    _finish(db,r,"janela/quota/CLV");continue
                try:
                    with (ctx("MANUAL") if callable(ctx) else nullcontext()):
                        data=odds._get_papi("/odds",{"fixtureId":str(i["fixtureId"]),"bookmakers":"betano.pt","oddsFormat":"decimal","language":"en","verbosity":3})
                    cur=clock()
                    if not in_window(r,cur):
                        _finish(db,r,"janela encerrada");continue
                    st,q=_quote(data,j,i,r["market"],catalog,cur)
                    if old and q and tuple(q[-2:])!=(old["mid"],old["oid"]):
                        st,q="seleção divergente da primeira",None
                    _finish(db,r,st,q)
                except Exception:
                    _finish(db,r,"erro técnico")
                    break
                # A separate, bounded research sample. No additional call if
                # account membership is unknown or the Betano attempt failed.
                if near and q and st=="observada":
                    try:
                        from api_football_reference_shadow import probe
                        probe(db,r,j,i,odds,catalog,clock,
                              lambda:mono()-start<SECONDS-5 and not prioridade() and permite("ODDS_AUTO",RESERVE),ctx)
                    except Exception:
                        pass
            return ["R4 auditoria de preços isolada."]
        try:
            relatorio_identidade_shadow(odds,lambda op,res:not prioridade() and permite(op,max(RESERVE,res)),
                agora=current,sessao=sessao,recolher=cb,alvo_data=now.date())
        finally:
            for r in claimed:_finish(db,r,"catálogo/consulta interrompida")

def describe(path,r,now):
    if not Path(path).is_file():return None
    with closing(_ro(path)) as db:
        q=db.execute("SELECT * FROM quotes WHERE id=? AND day=?",(r["id"],r["day"])).fetchone()
    if not q:return None
    if q["state"]!="observada":
        extra=""
        if q["state"]=="identidade não comprovada":
            with closing(_ro(path)) as db:
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='identity_diagnostics'").fetchone():
                    d=db.execute("SELECT reason FROM identity_diagnostics WHERE id=? AND day=?",(r["id"],r["day"])).fetchone()
                    if d:extra=" ["+d[0]+"]"
        return "Odd Betano PT não validada: "+q["state"]+extra+". Sem VALUE."
    if (not 0<=now.timestamp()-q["observed"]<=SEND_AGE or
            not 0<=now.timestamp()-q["changed"]<=MAX_AGE):
        return "Observação Betano PT fora da janela de frescura; sem VALUE."
    p=r["prob"];price=q["price"]
    ev=p*price-1
    minimum=1.05/p
    return (f"Betano PT via OddsPapi: {price:.2f} | observada {datetime.fromtimestamp(q['observed'],TZ):%H:%M}\n"
            f"Última alteração indicada: {(now.timestamp()-q['changed'])/60:.0f} min | odd mínima teórica {minimum:.3f}\n"
            f"Margem estimada pelo modelo: {ev:+.1%} | {'atinge limiar teórico de 5%' if price>=minimum else 'abaixo do limiar teórico de 5%'}\n"
            "Preço observado no fornecedor, não confirmado no site. Modelo experimental; sem indicação de aposta.")

def status(path,now=None):
    now=now or datetime.now(TZ)
    title="💬 R4 — ODDS BETANO | OWNER SHADOW"
    if not Path(path).is_file():return title+"\nAinda sem consultas R4."
    with closing(_ro(path)) as db:
        rows=db.execute("SELECT state,count(*) FROM quotes WHERE day=? GROUP BY state",(now.date().isoformat(),)).fetchall()
        details=[]
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='identity_diagnostics'").fetchone():
            details=db.execute("SELECT id,reason,detail FROM identity_diagnostics WHERE day=? ORDER BY id LIMIT 20",(now.date().isoformat(),)).fetchall()
        from api_football_reference_shadow import report as reference_report
        reference=reference_report(db,now.date().isoformat())
    lines=[title,*([f"• {r[0]}: {r[1]}" for r in rows] or ["Sem consultas hoje."])]
    if details:
        lines.append("🔎 Diagnóstico de liga/identidade (catálogo da tentativa):")
        lines.extend(f"• AF {r[0]}: {r[1]}"+(" — "+r[2] if r[2] else "") for r in details)
    if reference:lines.append(reference)
    return "\n".join(lines+["🔒 Observações independentes; sem ROI/CLV ou promoção."])
