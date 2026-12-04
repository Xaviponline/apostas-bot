"""Catalogue coverage audit: competition anchors, one-side clues, small bookmaker sample.
No automatic aliases, bets, prices in messages, or official snapshot changes.
"""
from collections import Counter,defaultdict
from contextlib import nullcontext
from datetime import datetime
from math import isfinite
import requests

from fonte_api_football_shadow import TZ
from odds_identidade_guard import _normalizar,verificar_hora_fixture,classificar_frescura
from api_football_identidade_shadow import comparar_catalogos,_par_controlado,_contexto_incompativel,categoria,ORDEM

def _fid(i):
    return str(i.get("fixtureId") or "").strip()

def _tid(i):
    return str(i.get("tournamentId") or "").strip()

def _base(jogos,fixtures,now,alvo,controlado=True):
    pares=[]
    comparar_catalogos(jogos,fixtures,now,alvo,controlado=controlado,pares=pares)
    return pares

def _catalogo_valido(fixtures,now,alvo):
    out=[]
    for i in fixtures:
        if not isinstance(i,dict) or not _fid(i):
            continue
        try:
            dt=datetime.fromisoformat(str(i.get("startTime") or "").replace("Z","+00:00"))
            if dt.utcoffset() is None or dt<=now or dt.astimezone(TZ).date()!=alvo:
                continue
        except (ValueError,TypeError,OverflowError):
            continue
        out.append(i)
    return out

def _ancoras(pares):
    # At least three different fixture pairs; mutual unique mapping in this
    # calendar only. Missing IDs and category conflicts are not evidence.
    suporte=Counter()
    for j,i in pares:
        if _tid(i) and not _contexto_incompativel(j,i):
            suporte[(j["liga_codigo"],_tid(i))]+=1
    af=defaultdict(set)
    op=defaultdict(set)
    for (lid,tid),n in suporte.items():
        af[lid].add(tid)
        op[tid].add(lid)
    return {(lid,tid):n for (lid,tid),n in suporte.items()
            if n>=3 and len(af[lid])==len(op[tid])==1}

def auditar_escala(jogos,fixtures,now,alvo):
    pares=_base(jogos,fixtures,now,alvo)
    ancoras=_ancoras(pares)
    mapa=dict(ancoras.keys())
    usados={_fid(i) for j,i in pares}
    resolvidos={j["event_ref"] for j,i in pares}
    validos=_catalogo_valido(fixtures,now,alvo)
    ids=Counter(_fid(i) for i in validos)
    indice=defaultdict(list)
    for i in validos:
        if _tid(i):
            indice[_tid(i)].append(i)
    propostas=[]
    motivos=Counter()
    for j in jogos:
        if j["event_ref"] in resolvidos:
            continue
        tid=mapa.get(j["liga_codigo"])
        if not tid:
            motivos["sem âncora de liga"]+=1
            continue
        a=_par_controlado(j.get("casa"),j.get("fora"))
        cand=[]
        if a is not None:
            for i in indice[tid]:
                b=_par_controlado(i.get("participant1Name"),i.get("participant2Name"))
                if b is None or a[2:]!=b[2:] or sum(a[k]==b[k] for k in (0,1))!=1:
                    continue
                if _contexto_incompativel(j,i) or not verificar_hora_fixture(j["timestamp"],i.get("startTime"),True)[0]:
                    continue
                cand.append(i)
        if not cand:
            motivos["sem pista na liga"]+=1
        elif len(cand)!=1 or ids[_fid(cand[0])]!=1 or _fid(cand[0]) in usados:
            motivos["conflito"]+=1
        else:
            propostas.append((j,cand[0]))
    usos=Counter(_fid(i) for j,i in propostas)
    unicas=[]
    for j,i in propostas:
        if usos[_fid(i)]==1: unicas.append((j,i))
        else: motivos["ID disputado"]+=1
    linhas=[f"📆 {alvo} | AF {len(jogos)} | OP {len(fixtures)}",
            f"🔗 Base controlada: {len(pares)} | âncoras de liga com ≥3 jogos e IDs exclusivos: {len(ancoras)}",
            f"🔍 Pistas de uma equipa + hora + âncora: {len(unicas)} (não somar à base como identidades).",
            "🚫 "+", ".join(f"{k}: {v}" for k,v in sorted(motivos.items())),
            "🏆 Âncoras com mais apoio:"]
    for (lid,tid),n in sorted(ancoras.items(),key=lambda x:-x[1])[:10]:
        linhas.append(f"• AF {lid} ↔ OP {tid}: {n}")
    linhas.append("📌 Pistas para revisão, não correspondências:")
    for j,i in sorted(unicas,key=lambda p:(ORDEM[categoria(p[0])],p[0]["timestamp"]))[:10]:
        linhas.append(f"• AF {j['liga_codigo']} / OP {_tid(i)}: {j['casa'][:24]} / {j['fora'][:24]} ↔ {str(i.get('participant1Name') or '')[:24]} / {str(i.get('participant2Name') or '')[:24]}")
    linhas.append("⚠️ Âncoras são evidência de um dia, não mapeamento aprovado; zero odds ou gravação.")
    return linhas

def _estado_book(dados,j,i,now):
    if not isinstance(dados,dict) or _fid(dados)!=_fid(i):
        return "payload/ID não comprovado"
    if _par_controlado(dados.get("participant1Name"),dados.get("participant2Name"))!=_par_controlado(j.get("casa"),j.get("fora")):
        return "nomes não comprovados"
    # Payload may omit kickoff; the already validated catalogue provides it.
    if dados.get("startTime") and not verificar_hora_fixture(j["timestamp"],dados["startTime"],True)[0]:
        return "hora incompatível"
    books=dados.get("bookmakerOdds")
    if not isinstance(books,dict):
        return "estrutura desconhecida"
    book=books.get("betano.pt")
    if not isinstance(book,dict):
        return "Betano ausente"
    if book.get("bookmakerIsActive") is False or book.get("suspended") is True:
        return "Betano suspensa"
    if book.get("bookmakerIsActive") is not True:
        return "estado Betano não explícito"
    markets=book.get("markets")
    if not isinstance(markets,dict):
        return "mercados desconhecidos"
    ativos=frescos=0
    for m in markets.values():
        if not isinstance(m,dict) or m.get("marketActive") is not True:
            continue
        outcomes=m.get("outcomes")
        if not isinstance(outcomes,dict): continue
        for o in outcomes.values():
            if not isinstance(o,dict) or not isinstance(o.get("players"),dict): continue
            for p in o["players"].values():
                if not isinstance(p,dict) or p.get("active") is not True: continue
                price=p.get("price")
                if isinstance(price,bool): continue
                try: price=float(price)
                except (ValueError,TypeError,OverflowError): continue
                if not isfinite(price) or price<=1: continue
                ativos+=1
                ts=p.get("bookmakerChangedAt") or p.get("changedAt")
                if classificar_frescura(ts,now) is None: frescos+=1
    if frescos: return "preço ativo e recente"
    if ativos: return "preço ativo; frescura não comprovada"
    return "sem preço ativo explícito"

def auditar_betano(jogos,fixtures,now,alvo,odds,permite):
    """Small descriptive sample, no selection by probability or price.
    Existing transport records technical quota usage and may retry 429.
    """
    linhas=[f"📆 {alvo} | amostra de catálogo Betano PT (máximo 3 eventos)."]
    if getattr(odds,"papi_bookmaker",None)!="betano.pt":
        return linhas+["⛔ Bookmaker configurada não é betano.pt."]
    pares=_base(jogos,fixtures,now,alvo,controlado=False)
    elegiveis=[(j,i) for j,i in pares
        if _normalizar(j.get("liga")) and _normalizar(j.get("liga"))==_normalizar(i.get("tournamentName"))
        and not _contexto_incompativel(j,i) and categoria(j) in {"ESPN candidata","outras sénior/indeterminadas"}]
    # One per league, sample chosen before reading any prices; generic flag
    # is NOT an eligibility filter, so false flags can be checked.
    amostra=[]
    ligas=set()
    for j,i in sorted(elegiveis,key=lambda p:(ORDEM[categoria(p[0])],p[0]["timestamp"],p[0]["event_ref"])):
        if j["liga_codigo"] in ligas: continue
        ligas.add(j["liga_codigo"])
        amostra.append((j,i))
        if len(amostra)==3: break
    linhas.append(f"🔗 Candidatos estritos com liga de nome igual: {len(elegiveis)} | amostra: {len(amostra)}")
    estados=Counter()
    tentadas=0
    ctx=getattr(odds,"contexto_operacao",None)
    for j,i in amostra:
        if not permite("ODDS_AUTO",40):
            linhas.append("⛔ Reserva reforçada de quota/CLV; amostra interrompida.")
            break
        tentadas+=1
        try:
            with (ctx("MANUAL") if callable(ctx) else nullcontext()):
                dados=odds._get_papi("/odds",{"fixtureId":_fid(i),"bookmakers":"betano.pt",
                    "oddsFormat":"decimal","language":"en","verbosity":3})
            estado=_estado_book(dados,j,i,datetime.now(TZ))
        except (requests.RequestException,RuntimeError,ValueError,TypeError):
            estado="consulta falhou"
            estados[estado]+=1
            linhas.append("⚠️ Consulta interrompida por erro; sem repetição nesta auditoria.")
            break
        estados[estado]+=1
        linhas.append(f"• {j['casa'][:26]} / {j['fora'][:26]}: {estado} | flag genérico {'sim' if i.get('hasOdds') is True else 'não/ausente'}")
    linhas.append(f"📡 Consultas lógicas /odds: {tentadas}/{len(amostra)} (transporte pode repetir 429).")
    linhas.append(f"✅ Eventos com preço ativo e recente explícito: {estados['preço ativo e recente']}")
    linhas.extend(["⚠️ Amostra pequena e não representativa; nem identidade definitiva nem disponibilidade no site comprovadas.",
                   "🔒 Sem preços publicados, picks, snapshots ou associações gravadas; contador técnico de quota mantido."])
    return linhas
