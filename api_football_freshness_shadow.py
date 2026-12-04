"""F1 paired freshness audit: same frozen P1 fixture/market at D-1 and T-120..30.
Original B2 eligibility only. No prices stored or displayed; max four pairs/day.
One baseline claim and one follow-up claim per event, even after restart.
"""
from collections import Counter
from contextlib import closing,nullcontext
from datetime import datetime,timedelta
from pathlib import Path
from time import monotonic
import sqlite3,json

from fonte_api_football_shadow import TZ
from api_football_painel_shadow import _ro,_same,_short
from api_football_backtest_shadow import MERCADOS
from api_football_identidade_shadow import relatorio_identidade_shadow
from api_football_betano_alargado_shadow import _sample,_inspect
from api_football_market_diag_shadow import load_cache
from api_football_mapa_shadow import _id
from odds_betano import OddsBetano

CAP=4
RESERVE=50
def _db(path):
    db=sqlite3.connect(str(path),timeout=5);db.row_factory=sqlite3.Row
    db.executescript("""CREATE TABLE IF NOT EXISTS baseline(day TEXT PRIMARY KEY,report TEXT);
    CREATE TABLE IF NOT EXISTS pairs(day TEXT,af INTEGER,op TEXT,tid TEXT,oh TEXT,oa TEXT,
      fixture TEXT NOT NULL,base TEXT,base_age REAL,base_lead REAL,near TEXT,near_age REAL,near_lead REAL,
      PRIMARY KEY(day,af));""")
    return db

def _panel(path,day):
    if not Path(path).is_file():return []
    with closing(_ro(path)) as db:
        r=db.execute("SELECT panel FROM p1 WHERE day=?",(day,)).fetchone()
        return json.loads(r[0]) if r else []

def _near(db,now):
    day=now.date().isoformat()
    return [dict(r) for r in db.execute("SELECT * FROM pairs WHERE day=? AND near IS NULL ORDER BY af",(day,))
        if 1800<=json.loads(r["fixture"])["ko"]-now.timestamp()<=7200]

def due(path,panel_path,now):
    if not Path(path).is_file():return False
    with closing(_ro(path)) as db:
        if _near(db,now):return True
        day=(now.date()+timedelta(days=1)).isoformat()
        return now.hour>=22 and bool(_panel(panel_path,day)) and not db.execute("SELECT 1 FROM baseline WHERE day=?",(day,)).fetchone()

def status(path,agora=None):
    if not Path(path).is_file():return "ℹ️ F1 ainda não ativado."
    now=agora or datetime.now(TZ)
    with closing(_ro(path)) as db:
        rows=db.execute("SELECT * FROM pairs ORDER BY day DESC,af LIMIT 120").fetchall()
        rounds=db.execute("SELECT count(*) FROM baseline").fetchone()[0]
    both=[r for r in rows if r["base"] in ("recente","antigo","sem data","data futura","ambíguo","não identificado") and
        r["near"] in ("recente","antigo","sem data","data futura","ambíguo","não identificado")]
    transitions=Counter((r["base"],r["near"]) for r in both)
    pending=sum(r["near"] is None and json.loads(r["fixture"])["ko"]-now.timestamp()>=1800 for r in rows)
    expired=sum(r["near"] is None and json.loads(r["fixture"])["ko"]-now.timestamp()<1800 for r in rows)
    lines=["🕒 F1 — FRESCURA EMPARELHADA | SHADOW",
        f"📊 Rondas D-1 {rounds} | últimos {len(rows)} pares registados | comparáveis {len(both)} | próximos {pending} | janela perdida {expired}",
        f"📈 Recentes D-1 {sum(r['base']=='recente' for r in both)}/{len(both)} | T-120..30 {sum(r['near']=='recente' for r in both)}/{len(both)}",
        "📋 Transições: "+(", ".join(f"{a} → {b}: {v}" for (a,b),v in sorted(transitions.items())) or "ainda sem pares comparáveis")]
    for r in rows[:8]:
        def age(v):return f" ({v:.0f} min)" if v is not None else ""
        lines.append(f"• {r['day']} AF {r['af']}: {r['base'] or 'não consultado'}{age(r['base_age'])} → {r['near'] or 'pendente'}{age(r['near_age'])}")
    return "\n".join(lines+["⚠️ Comparação observacional; frescura não demonstra preço no site nem vantagem financeira. Sem preços gravados."])

def _identity(i):
    return tuple(_id(i.get(k)) for k in ("fixtureId","tournamentId","participant1Id","participant2Id"))

def _observe(odds,j,i,market,catalog,clock):
    ctx=getattr(odds,"contexto_operacao",None)
    with (ctx("MANUAL") if callable(ctx) else nullcontext()):
        data=odds._get_papi("/odds",{"fixtureId":str(i["fixtureId"]),"bookmakers":"betano.pt","oddsFormat":"decimal","language":"en","verbosity":3})
    n=clock();ages={}
    st,_,_,a,f,amb=_inspect(data,j,i,n,catalog,diagnostic=True,target_ages=ages)
    age=ages.get(market)
    if market in f:state="recente"
    elif market in amb:state="ambíguo"
    elif market in a:state="sem data" if age is None else "data futura" if age < -5 else "antigo"
    elif st in {"ativo recente","ativo sem frescura comprovada","sem preço ativo explícito","Betano ausente","Betano suspensa","hasOdds=false; bookmakerOdds ausente"}:state="não identificado"
    else:state="não comparável: "+st
    return state,age,round((j["timestamp"]-n.timestamp())/60,1)

def run(path,panel_path,b2path,odds,permite,prioridade,activate=False,agora=None,clock=None,sessao=None):
    now=agora or datetime.now(TZ)
    if now.utcoffset() is None:return "⛔ Data sem fuso."
    now=now.astimezone(TZ);clock=clock or (lambda:datetime.now(TZ))
    if not activate and not Path(path).is_file():return "ℹ️ F1 não ativado."
    try:
        with closing(_db(path)) as db:
            near=_near(db,now)
            day=now.date() if near else now.date()+timedelta(days=1)
            key=day.isoformat()
            panel=[] if near else _panel(panel_path,key)
            if not near and (not panel or db.execute("SELECT 1 FROM baseline WHERE day=?",(key,)).fetchone()):
                return status(path,now)+"\nℹ️ Sem nova ronda de base; painel P1 de amanhã necessário."
            if not Path(b2path).is_file():return "⚠️ F1: cache B2 ausente; zero pedidos."
            with closing(_ro(b2path)) as cache:catalog,age=load_cache(cache,now)
            if not catalog:return "⚠️ F1: cache B2 expirada; zero pedidos."
            if prioridade() or not permite("ODDS_AUTO",RESERVE):return "⛔ F1: CLV prioritário/reserva."
            if getattr(odds,"provider",None)!="oddspapi" or getattr(odds,"papi_bookmaker",None)!="betano.pt" or not getattr(odds,"configurada",False):return "⛔ F1: fonte não configurada."
            if not near:
                with db:c=db.execute("INSERT OR IGNORE INTO baseline VALUES(?,NULL)",(key,))
                if c.rowcount!=1:return status(path,now)
            else:
                # Claim before catalogue: no repeated round on failures or restart.
                with db:db.executemany("UPDATE pairs SET near='ronda reclamada' WHERE day=? AND af=? AND near IS NULL",[(key,r["af"]) for r in near])
            def cb(jogos,fixtures,n,a,ids):
                _,eligible,_,_,_=_sample(jogos,fixtures,n,a,ids)
                by={j["event_id"]:(j,i) for j,i in eligible}
                if near:
                    work=[(json.loads(r["fixture"]),r) for r in near]
                else:
                    work=[]
                    for p in panel:
                        pair=by.get(p["id"])
                        if not pair or not _same(p,pair[0]):continue
                        ident=_identity(pair[1])
                        if not all(ident) or ident[2]==ident[3]:continue
                        if p["ko"]-n.timestamp()<10800:continue
                        work.append((p,None))
                        if len(work)>=CAP:break
                    with db:
                        for p,_ in work:
                            ident=_identity(by[p["id"]][1])
                            db.execute("INSERT OR IGNORE INTO pairs(day,af,op,tid,oh,oa,fixture,base) VALUES(?,?,?,?,?,?,?,'ronda reclamada')",(key,p["id"],*ident,json.dumps(p)))
                calls=0;started=monotonic();lines=[f"📆 {a} | {'T-120..30' if near else 'D-1'} | amostra fixa {len(work)}"]
                for p,r in work:
                    pair=by.get(p["id"]);field="near" if near else "base"
                    result="não reconfirmado";age=None;lead=None
                    if pair and _same(p,pair[0]) and (not r or _identity(pair[1])==(r["op"],r["tid"],r["oh"],r["oa"])):
                        cur=clock();delta=p["ko"]-cur.timestamp()
                        if cur.astimezone(TZ).date()==n.date() and (1800<=delta<=7200 if near else delta>=10800) and monotonic()-started<40 and not prioridade() and permite("ODDS_AUTO",RESERVE):
                            calls+=1
                            try:result,age,lead=_observe(odds,*pair,MERCADOS[p["market"]],catalog,clock)
                            except Exception as exc:result="erro "+OddsBetano._motivo_excecao(exc)
                            if lead is not None and not (30<=lead<=120 if near else lead>=180):result="fora da janela";age=None
                        else:result="quota/CLV/tempo/janela"
                    with db:db.execute(f"UPDATE pairs SET {field}=?,{field}_age=?,{field}_lead=? WHERE day=? AND af=?",(result,age,lead,key,p["id"]))
                    lines.append(f"• AF {p['id']} | {MERCADOS[p['market']]} | {result}"+(f" | idade {age:.0f} min" if age is not None else ""))
                return lines+[f"📡 /odds {calls}/{len(work)} | sem preços persistidos."]
            report=relatorio_identidade_shadow(odds,lambda op,res:not prioridade() and permite(op,max(RESERVE,res)),agora=now,sessao=sessao,recolher=cb,alvo_data=day)
            report=report.replace("MAPA DE EVIDÊNCIAS SHADOW","F1 FRESCURA SHADOW",1).replace("🔒 Só catálogo; evidências em base SHADOW isolada, sem associações aprovadas ou /odds.","🔒 Catálogo e /odds limitados; apenas estados e idades guardados em SHADOW.",1)
            if not near:
                with db:db.execute("UPDATE baseline SET report=? WHERE day=?",(report,key))
            return report+"\n"+status(path,now)
    except Exception as exc:return "⚠️ F1 indisponível ("+type(exc).__name__+"); sem alterações oficiais."
