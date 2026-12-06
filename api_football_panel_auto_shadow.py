"""P2 opt-in orchestration of existing P1 and B2 shadow research.
Only metadata renewal and existing P1 audit; no model, official odds or
selection changes. All paid requests use existing serial quota/CLV guards.
"""
from contextlib import closing,nullcontext
from datetime import datetime,timedelta
from pathlib import Path
import sqlite3,json

from fonte_api_football_shadow import TZ
from api_football_painel_shadow import _ro,_rows,_select,run as p1_run,RESERVE
from api_football_market_diag_shadow import cache_schema,load_cache,store_cache,parse,MAX_FOOTBALL
from api_football_freshness_shadow import due as f1_due
from odds_betano import OddsBetano

RENEW_AGE=18*3600
MIN_GAP=6*3600
MAX_ATTEMPTS=2

def _db(path):
    db=sqlite3.connect(str(path),timeout=5)
    db.execute("CREATE TABLE IF NOT EXISTS refreshes(stamp REAL PRIMARY KEY,state TEXT NOT NULL)")
    db.commit()
    return db

def activate(path):
    with closing(_db(path)):pass

def _cache_info(path,now):
    if not Path(path).is_file():return {},None,0
    with closing(_ro(path)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='b2_catalogue'").fetchone():return {},None,0
        catalog,age=load_cache(db,now)
        row=db.execute("SELECT metadata FROM b2_catalogue WHERE id=1").fetchone()
        old=json.loads(row[0]) if row else {}
        size=len(old) if isinstance(old,dict) and len(old)<=MAX_FOOTBALL else 0
        return catalog,age,size

def _refresh_allowed(db,now):
    stamp=now.timestamp()
    recent=db.execute("SELECT stamp FROM refreshes WHERE stamp>? ORDER BY stamp DESC",(stamp-86400,)).fetchall()
    return len(recent)<MAX_ATTEMPTS and (not recent or stamp-recent[0][0]>=MIN_GAP)

def refresh(control,b2path,odds,permite,prioridade,now,clock=None):
    """Metadata only. No /fixtures, /odds or B2 audit replay.
    Preserve previous metadata on incomplete or failed response.
    """
    clock=clock or (lambda:datetime.now(TZ))
    try:
        catalog,age,old_size=_cache_info(b2path,now)
        if catalog and age<RENEW_AGE:return "Cache B2 válida; renovação desnecessária."
        if prioridade() or not permite("ODDS_AUTO",RESERVE):return "CLV prioritário/reserva; renovação adiada."
        if getattr(odds,"provider",None)!="oddspapi" or getattr(odds,"papi_bookmaker",None)!="betano.pt" or not getattr(odds,"configurada",False):return "Fonte OddsPapi/Betano PT indisponível."
        with closing(_db(control)) as db:
            if not _refresh_allowed(db,now):return "Limite de renovação B2; sem novo pedido."
            with db:c=db.execute("INSERT OR IGNORE INTO refreshes VALUES(?,'reclamada')",(now.timestamp(),))
            if c.rowcount!=1:return "Renovação já reclamada."
            result="falhou"
            try:
                ctx=getattr(odds,"contexto_operacao",None)
                with (ctx("MANUAL") if callable(ctx) else nullcontext()):
                    raw=odds._get_papi("/markets",{"language":"en","sportId":10})
                data,_,d=parse(raw)
                # Full football-only response required for automatic replacement.
                # A large unexplained catalogue contraction is quarantined.
                bad=sum(d[k] for k in ("invalid","invalid outcomes","duplicates","other sport","missing sport","limit"))
                if not data or bad or len(data)!=d["rows"] or (old_size and len(data)<.8*old_size):
                    result="resposta incompleta/reduzida; cache anterior preservada"
                else:
                    with closing(sqlite3.connect(str(b2path),timeout=5)) as cache:
                        cache_schema(cache);store_cache(cache,clock(),data)
                    result=f"renovada: {len(data)} IDs"
            except Exception as exc:
                result="falha: "+OddsBetano._motivo_excecao(exc)
            finally:
                with db:db.execute("UPDATE refreshes SET state=? WHERE stamp=?",(result,now.timestamp()))
            return "📚 B2 /markets: "+result
    except Exception as exc:return "⚠️ B2 indisponível ("+type(exc).__name__+"); cache não substituída."

def panel_ready(hpath,panel_path,now):
    if now.hour<22 or not Path(hpath).is_file():return False
    day=now.date()+timedelta(days=1);key=day.isoformat()
    if Path(panel_path).is_file():
        with closing(_ro(panel_path)) as db:
            if db.execute("SELECT 1 FROM p1 WHERE day=?",(key,)).fetchone():return False
    with closing(_ro(hpath)) as db:
        r=db.execute("SELECT state FROM runs WHERE day=?",(now.date().isoformat(),)).fetchone()
        if not r or r[0] not in ("complete","complete_exclusions"):return False
        state=r[0]
    panel=_select(_rows(hpath,key),now,day)
    # Normal completed rounds retain the prior minimum. Exclusion rounds
    # may proceed only with a full, valid 20-game sample; unknown legacy
    # partial rounds and all technical failures remain blocked.
    return len(panel)>=20 if state=="complete_exclusions" else bool(panel)

def step(control,hpath,panel_path,b2path,f1path,odds,permite,prioridade,now=None,clock=None):
    """One bounded scheduler step. Existing F1 windows always precede P1.
    If no valid cache, leave panels unclaimed and allow later recovery.
    """
    now=now or datetime.now(TZ)
    clock=clock or (lambda:datetime.now(TZ))
    if not Path(control).is_file() or prioridade():return []
    messages=[]
    f_due=f1_due(f1path,panel_path,now)
    p_due=panel_ready(hpath,panel_path,now)
    if not f_due and not p_due:return messages
    catalog,age,_=_cache_info(b2path,now)
    if not catalog or age>=RENEW_AGE:
        message=refresh(control,b2path,odds,permite,prioridade,now,clock)
        if message.startswith("📚"):messages.append(message)
    # F1 already due: let the existing scheduler service it first.
    if f_due:return messages
    current=clock().astimezone(TZ)
    if current.date()!=now.date() or prioridade():return messages
    catalog,_,_=_cache_info(b2path,current)
    if p_due and catalog and panel_ready(hpath,panel_path,current):
        messages.append(p1_run(panel_path,hpath,b2path,odds,permite,prioridade,agora=current,clock=clock))
    return messages

def status(control,hpath,panel_path,b2path,now=None):
    now=now or datetime.now(TZ)
    title="🛠️ P2 — AUTOMAÇÃO P1/B2 | SHADOW"
    if not Path(control).is_file():return title+"\nℹ️ Ainda não ativado."
    try:
        catalog,age,_=_cache_info(b2path,now)
        key=(now.date()+timedelta(days=1)).isoformat()
        panel=0
        hstate="sem ronda"
        if Path(hpath).is_file():
            with closing(_ro(hpath)) as db:
                row=db.execute("SELECT state FROM runs WHERE day=?",(now.date().isoformat(),)).fetchone()
                if row:hstate=row[0]
        if Path(panel_path).is_file():
            with closing(_ro(panel_path)) as db:
                row=db.execute("SELECT panel FROM p1 WHERE day=?",(key,)).fetchone()
                if row:panel=len(json.loads(row[0]))
        with closing(_ro(control)) as db:
            last=db.execute("SELECT stamp,state FROM refreshes ORDER BY stamp DESC LIMIT 1").fetchone()
            n=db.execute("SELECT count(*) FROM refreshes WHERE stamp>?",(now.timestamp()-86400,)).fetchone()[0]
        return "\n".join([title,"✅ Ativo | verificação a cada 15 min",
            f"📆 Painel {key}: {panel}/20 | após 22h",
            f"🧪 H1 hoje: {hstate} | exclusões normais permitem P1 apenas com 20 válidos",
            f"📚 Cache B2: {len(catalog)} IDs válidos | idade "+(f"{age/3600:.1f}h" if age is not None else "desconhecida"),
            f"📡 Renovações automáticas tentadas nas últimas 24h: {n}/{MAX_ATTEMPTS}",
            "Última: "+(last[1] if last else "nenhuma"),
            "🔒 Renovação por necessidade a partir de 18h; TTL existente 24h; CLV prioritário. Sem novos modelos, preços persistidos ou picks."])
    except Exception as exc:return title+"\n⚠️ Estado indisponível ("+type(exc).__name__+")."
