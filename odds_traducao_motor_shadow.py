"""C1 comparison of frozen V1.2 ranks on identical raw OddsPapi payloads.
No model change, production cache change, snapshots, price persistence or
commercial decision. Metadata-only B2 cache is read-only.
"""
from collections import Counter,defaultdict
from contextlib import closing,nullcontext
from datetime import datetime,timedelta,timezone
from math import isfinite
from pathlib import Path
from time import monotonic
from types import SimpleNamespace
import logging
import sqlite3

from fonte_api_football_shadow import TZ
from api_football_market_diag_shadow import load_cache
from api_football_mapa_shadow import _id
from api_football_identidade_shadow import _par_controlado,_contexto_incompativel
from api_football_betano_alargado_shadow import _inspect,TARGETS
from odds_identidade_guard import verificar_hora_fixture,classificar_frescura
from odds_betano import OddsBetano
from odds_auditoria import AuditoriaOdds

CAP=20
RESERVE=50
SECONDS=50

def _predictions(previsoes,day,now):
    groups=defaultdict(list)
    for p in previsoes:
        if not isinstance(p,dict) or p.get("data_jogo")!=day.isoformat() or p.get("modelo_versao")!="V1.2":continue
        rank=p.get("ranking_modelo")
        if type(rank) is int and 1<=rank<=CAP:groups[rank].append(p)
    out=[];skips=Counter()
    for rank,ps in sorted(groups.items()):
        if len(ps)!=1:skips["ranking repetido"]+=1;continue
        p=ps[0];ts=p.get("timestamp_jogo")
        if p.get("estado")!="pendente" or type(ts) not in (int,float) or not isfinite(ts) or ts<=now.timestamp():
            skips["não pendente/futuro"]+=1;continue
        if datetime.fromtimestamp(ts,TZ).date()!=day or not _par_controlado(p.get("casa"),p.get("fora")) or not p.get("mercado"):
            skips["snapshot inválido"]+=1;continue
        out.append(p)
    return out,len(groups),skips

def _pairs(ps,raw,day,now):
    ids=Counter(_id(i.get("fixtureId")) for i in raw if isinstance(i,dict))
    by_names=defaultdict(list)
    for i in raw:
        if not isinstance(i,dict):continue
        oid=_id(i.get("fixtureId"))
        if not oid:continue
        try:dt=datetime.fromisoformat(str(i.get("startTime") or "").replace("Z","+00:00"))
        except (ValueError,TypeError):continue
        if dt.utcoffset() is None or dt<=now or dt.astimezone(TZ).date()!=day:continue
        pair=_par_controlado(i.get("participant1Name"),i.get("participant2Name"))
        if pair:by_names[pair].append(i)
    proposed=[];skips=Counter()
    for p in ps:
        j=dict(p,timestamp=p["timestamp_jogo"])
        cand=[i for i in by_names.get(_par_controlado(p.get("casa"),p.get("fora")),[]) if verificar_hora_fixture(j["timestamp"],i.get("startTime"),True)[0]]
        if len(cand)!=1:
            skips["sem par inequívoco" if not cand else "ambíguo"]+=1;continue
        i=cand[0]
        if ids[_id(i.get("fixtureId"))]!=1 or _contexto_incompativel(j,i):
            skips["ID/contexto rejeitado"]+=1;continue
        proposed.append((j,i))
    uses=Counter(_id(i["fixtureId"]) for j,i in proposed)
    out=[]
    for j,i in proposed:
        if uses[_id(i["fixtureId"])]!=1:skips["fixture disputado"]+=1
        else:out.append((j,i))
    return out,skips

def _normal(data,cat):
    # Reuse the actual production normalizer with only a read-only metadata
    # adapter, never call the live object's normalizer/cache method.
    proxy=SimpleNamespace(papi_bookmaker="betano.pt",nome_fonte="shadow",_catalogo_papi=lambda:cat)
    return OddsBetano._normalizar_odds_papi(proxy,data)

def _legacy_cache(odds):
    # None is unknown, not an empty catalogue. The round may simulate the
    # old catalogue call once if the live cache has not been initialized.
    cat=getattr(odds,"_catalogo_mercados",None)
    return cat if isinstance(cat,dict) else None

def _status(normal,target,now):
    found,reason=AuditoriaOdds._extrair_odd_diagnostico(normal,target)
    if found is None:return reason or "sem seleção",None
    val,stamp=found
    if not isfinite(val) or val<=1:return "preço inválido",None
    return ("recente" if classificar_frescura(stamp,now) is None else "sem frescura comprovada"),found

def compare(data,j,i,now,old,new):
    target=j["mercado"]
    # B2 independent raw validator; strict freshness belongs to the individual
    # outcome, not the latest update of a different outcome in the market.
    state,c,f,a,r,amb=_inspect(data,j,i,now,new,diagnostic=True)
    if state not in {"ativo recente","ativo sem frescura comprovada","sem preço ativo explícito"}:
        return None,None,state,False
    after=_normal(data,new)
    current=_normal(data,old) if old is not None else None
    s0,v0=_status(current,target,now) if current is not None else ("baseline desconhecida",None)
    s1,v1=_status(after,target,now)
    # Strict corroboration only for the seven independently implemented B2
    # selections. Others still get a same-payload normalizer comparison.
    strict=target in TARGETS and target in r and s1=="recente" and v1 is not None
    if strict:
        # B2 tests individual outcomes. Ensure the production extractor's
        # exact (price,timestamp) is also that same unique raw outcome.
        from api_football_betano_alargado_shadow import _target_match
        matches=[]
        book=data["bookmakerOdds"]["betano.pt"]
        for mid,m in book["markets"].items():
            meta=new.get(str(mid))
            if not meta or not isinstance(m,dict) or m.get("marketActive") is not True:continue
            outcomes=m.get("outcomes")
            if not isinstance(outcomes,dict):continue
            for oid,o in outcomes.items():
                if not isinstance(o,dict) or not isinstance(o.get("players"),dict):continue
                if not _target_match(target,meta,meta.get("outcomes",{}).get(str(oid)),j):continue
                for p in o["players"].values():
                    if not isinstance(p,dict) or p.get("active") is not True or p.get("playerName"):continue
                    if isinstance(p.get("price"),bool):continue
                    try:price=float(p.get("price"))
                    except (ValueError,TypeError,OverflowError):continue
                    if not isfinite(price) or price<=1:continue
                    stamp=p.get("bookmakerChangedAt") or p.get("changedAt")
                    if classificar_frescura(stamp,now) is None:matches.append((price,stamp))
        strict=len(matches)==1 and matches[0]==v1
    return s0,s1,state,strict

def run(path,cache_path,previsoes,odds,permite,prioridade,alvo="amanha",agora=None,clock=None,mono=None):
    now=agora or datetime.now(TZ)
    if now.utcoffset() is None:return "⛔ Data sem fuso."
    now=now.astimezone(TZ);clock=clock or (lambda:datetime.now(TZ));mono=mono or monotonic
    day=now.date()+timedelta(days=1 if alvo=="amanha" else 0)
    ps,total,skips=_predictions(previsoes,day,now)
    lines=["🔬 C1 — TRADUÇÃO MOTOR V1.2 | SHADOW",f"📆 {day} | rankings existentes {total}/20 | pendentes elegíveis {len(ps)}",
        "🚫 Fora: "+(", ".join(f"{k} {v}" for k,v in sorted(skips.items())) or "nenhum")]
    if not ps:return "\n".join(lines+["ℹ️ Sem snapshots V1.2 elegíveis para esta data; zero pedidos."])
    if getattr(odds,"provider",None)!="oddspapi" or getattr(odds,"papi_bookmaker",None)!="betano.pt" or not getattr(odds,"configurada",False):
        return "\n".join(lines+["⛔ OddsPapi/Betano PT não configurada."])
    try:
        # Read only; never refresh or mutate B2 from C1.
        if not Path(cache_path).is_file():return "\n".join(lines+["⛔ Cache B2 ausente; zero pedidos."])
        with closing(sqlite3.connect(Path(cache_path).resolve().as_uri()+"?mode=ro",uri=True,timeout=5)) as cache:
            new,age=load_cache(cache,now)
        if not new:return "\n".join(lines+["⛔ Cache B2 sem metadados válidos (≤24h); zero pedidos."])
        old=_legacy_cache(odds)
        lines.append(f"📚 Catálogo atual em memória: {len(old) if old is not None else 'desconhecido'} | B2 validado: {len(new)} (há {age/3600:.1f}h)")
        if old is None:lines.append("ℹ️ Baseline não inicializada; tentativa isolada do pedido antigo, sujeita à quota.")
        with closing(sqlite3.connect(str(path),timeout=5)) as db:
            with db:db.execute("CREATE TABLE IF NOT EXISTS c1_runs(day TEXT PRIMARY KEY, target TEXT NOT NULL, report TEXT)")
            existing=db.execute("SELECT target,report FROM c1_runs WHERE day=?",(now.date().isoformat(),)).fetchone()
            if existing:return "ℹ️ C1 já tentado hoje ("+existing[0]+"); zero pedidos novos.\n"+(existing[1] or "Ronda interrompida.")
            if prioridade() or not permite("ODDS_AUTO",RESERVE):
                return "\n".join(lines+["⛔ CLV prioritário ou reserva de quota; zero pedidos de catálogo/odds."])
            with db:
                claim=db.execute("INSERT OR IGNORE INTO c1_runs VALUES(?,?,NULL)",(now.date().isoformat(),day.isoformat()))
            if claim.rowcount!=1:return "ℹ️ C1 já reclamado; zero pedidos novos."
            result=_round(lines,ps,day,now,old,new,odds,permite,prioridade,clock,mono)
            with db:db.execute("UPDATE c1_runs SET report=? WHERE day=?", (result,now.date().isoformat()))
            return result
    except Exception as exc:
        logging.warning("C1_SHADOW | falha tipo=%s",type(exc).__name__)
        return "\n".join(lines+["⚠️ C1 indisponível ("+type(exc).__name__+"); sem alterações oficiais."])

def _round(lines,ps,day,now,old,new,odds,permite,prioridade,clock,mono):
    start=mono()
    ctx=getattr(odds,"contexto_operacao",None)
    def get(endpoint,params):
        with (ctx("MANUAL") if callable(ctx) else nullcontext()):
            return odds._get_papi(endpoint,params)
    begin=datetime.combine(day,datetime.min.time(),tzinfo=TZ);end=begin+timedelta(days=1)
    raw=get("/fixtures",{"sportId":10,"from":begin.astimezone(timezone.utc).isoformat().replace("+00:00","Z"),
        "to":end.astimezone(timezone.utc).isoformat().replace("+00:00","Z"),"language":"en"})
    if not isinstance(raw,list) or len(raw)>20000:return "\n".join(lines+["⛔ Catálogo OP inválido; zero /odds."])
    pairs,skips=_pairs(ps,raw,day,now)
    lines.append(f"🔗 Candidatos únicos nomes/hora {len(pairs)}/{len(ps)} | catálogo OP {len(raw)}")
    if skips:lines.append("🚫 "+", ".join(f"{k}: {v}" for k,v in sorted(skips.items())))
    if pairs and old is None and mono()-start<SECONDS and not prioridade() and permite("ODDS_AUTO",RESERVE) and mono()-start<SECONDS:
        try:
            proxy=SimpleNamespace(_catalogo_mercados=None,_get_papi=get,_numero_ou_none=OddsBetano._numero_ou_none)
            old=OddsBetano._catalogo_papi(proxy)
            lines.append(f"📚 Baseline simulada pelo pedido antigo /markets sem sportId: {len(old)} IDs; cache oficial não alterada.")
        except Exception as exc:
            lines.append("⚠️ Baseline simulada indisponível ("+OddsBetano._motivo_excecao(exc)+"); não equivale a zero mercados.")
            return "\n".join(lines+["⛔ Ronda interrompida após erro; zero /odds."])
    before=Counter();after=Counter();states=Counter();gain=loss=both=neither=strict_n=attempted=paired=0;stop=""
    for j,i in pairs:
        if mono()-start>=SECONDS:stop="limite temporal entre pedidos";break
        if prioridade() or not permite("ODDS_AUTO",RESERVE):stop="CLV prioritário/reserva";break
        atual=clock()
        if mono()-start>=SECONDS or atual.astimezone(TZ).date()!=now.date() or atual.timestamp()>=j["timestamp"]:
            stop="tempo/data/kickoff";break
        attempted+=1
        try:
            data=get("/odds",{"fixtureId":str(i["fixtureId"]),"bookmakers":"betano.pt","oddsFormat":"decimal","language":"en","verbosity":3})
            s0,s1,state,strict=compare(data,j,i,clock(),old,new)
        except Exception as exc:
            states["erro "+OddsBetano._motivo_excecao(exc)]+=1;stop="erro; sem repetição";break
        states[state]+=1
        if s1 is None:continue
        paired+=1;before[s0]+=1;after[s1]+=1;strict_n+=int(strict)
        if old is not None:
            b=s0=="recente";a=s1=="recente"
            gain+=int(a and not b);loss+=int(b and not a);both+=int(a and b);neither+=int(not a and not b)
        lines.append(f"• #{j['ranking_modelo']} {str(j['mercado'])[:45]}: {s0} → {s1} | B2 estrito recente {'sim' if strict else 'não'}")
    lines.extend([f"📡 /odds {attempted}/{len(pairs)} | payloads ativos comparados {paired}",
        "📋 Estados fonte: "+(", ".join(f"{k} {v}" for k,v in sorted(states.items())) or "nenhum"),
        f"📊 Recente no extrator atual: {before['recente'] if old is not None else 'desconhecido'} | com tradução B2: {after['recente']}",
        f"✅ Corroboração B2 estrita recente (7 mercados suportados): {strict_n}"])
    if old is None:lines.append("⚠️ Baseline desconhecida; ganho não calculável.")
    if old is not None:lines.append(f"📈 Ganhos de frescura/extração {gain} | perdas {loss} | ambas recentes {both} | nenhuma {neither}")
    if stop:lines.append("⚠️ Interrompido: "+stop)
    lines.extend(["⚠️ Mesmos payloads, comparação de tradução, não desempenho comercial. Nomes/hora são candidatos; outros filtros oficiais não executados.",
        "🔒 Cache oficial e snapshots intactos; sem odds guardadas/publicadas, sem picks. Quota técnica mantida."])
    return "\n".join(lines)
