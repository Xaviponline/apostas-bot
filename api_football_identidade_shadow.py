"""Independent classification and fixture catalogue audit; never attaches odds."""
from collections import Counter, defaultdict
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
import os
import re
import requests

from fonte_api_football_shadow import _pedir, _config, _inteiro, TZ
from odds_identidade_guard import _normalizar, _categoria_equipa, verificar_hora_fixture

# Candidate league mapping, NOT proof of fixture identity. Validate against
# the observed country/name and the source catalogue before any integration.
ESPN_CANDIDATAS = {
    39:"eng.1",40:"eng.2",41:"eng.3",42:"eng.4",
    140:"esp.1",141:"esp.2",135:"ita.1",136:"ita.2",
    78:"ger.1",79:"ger.2",61:"fra.1",62:"fra.2",94:"por.1",
    88:"ned.1",89:"ned.2",144:"bel.1",203:"tur.1",
    179:"sco.1",180:"sco.2",218:"aut.1",119:"den.1",197:"gre.1",
    207:"sui.1",113:"swe.1",103:"nor.1",2:"uefa.champions",
    3:"uefa.europa",848:"uefa.europa.conf",5:"uefa.nations",1:"fifa.world",
    253:"usa.1",71:"bra.1",72:"bra.2",128:"arg.1",
}
ORDEM = {"ESPN candidata":0,"outras sénior/indeterminadas":1,
         "feminino":2,"formação/reservas":3,"amigáveis":4}

def categoria(jogo):
    liga=_normalizar(jogo.get("liga"))
    nomes=(jogo.get("casa"),jogo.get("fora"))
    cats=[_categoria_equipa(n) for n in nomes]
    if re.search(r"\b(?:friendly|friendlies|amigavel|amigaveis)\b",liga):
        return "amigáveis"
    if re.search(r"\b(?:u|under|sub)\s*(?:1[5-9]|2[0-3])\b|\b(?:youth|junior|primavera|reserve|reserves|academy)\b",liga) or any(c[0] or c[2] for c in cats):
        return "formação/reservas"
    if re.search(r"\b(?:women|womens|female|ladies|feminino|feminina|frauen|femenina)\b",liga) or any(c[1] for c in cats):
        return "feminino"
    if jogo.get("liga_codigo") in ESPN_CANDIDATAS:
        return "ESPN candidata"
    return "outras sénior/indeterminadas"

def chave_prioridade(key,jogos):
    classe=categoria(jogos[0])
    return (ORDEM[classe],-len(jogos),key[0],key[1])

def _par(casa,fora):
    c,f=_normalizar(casa),_normalizar(fora)
    return (c,f) if c and f and c!=f else None

def comparar_catalogos(jogos,fixtures,agora,alvo):
    """Exact ordered names + timezone-aware kickoff + one-to-one uniqueness.
    League labels are reported separately; even an exact label is not a
    verified cross-provider competition ID. No match is persisted or approved.
    """
    indice=defaultdict(list)
    ids=Counter()
    for item in fixtures:
        if not isinstance(item,dict):
            continue
        fid=str(item.get("fixtureId") or "").strip()
        par=_par(item.get("participant1Name"),item.get("participant2Name"))
        if not fid or par is None:
            continue
        try:
            dt=datetime.fromisoformat(str(item.get("startTime") or "").replace("Z","+00:00"))
            if dt.utcoffset() is None or dt<=agora or dt.astimezone(TZ).date()!=alvo:
                continue
        except (ValueError,TypeError,OverflowError):
            continue
        ids[fid]+=1
        indice[par].append(item)
    grupos=Counter()
    contagem=Counter()
    propostas=[]
    for jogo in jogos:
        par=_par(jogo.get("casa"),jogo.get("fora"))
        candidatos=indice.get(par,[])
        classe=categoria(jogo)
        grupos[classe]+=1
        if not candidatos:
            contagem["nomes sem par exato"]+=1
            continue
        possiveis=[i for i in candidatos if verificar_hora_fixture(
            jogo["timestamp"],i.get("startTime"),exigir_hora=True)[0]]
        if not possiveis:
            contagem["hora incompatível"]+=1
            continue
        if len(possiveis)!=1 or ids[str(possiveis[0]["fixtureId"]).strip()]!=1:
            contagem["ambíguo"]+=1
            continue
        propostas.append((jogo,possiveis[0]))
    usos=Counter(str(i["fixtureId"]).strip() for _,i in propostas)
    por_classe=Counter()
    exemplos=[]
    for jogo,item in propostas:
        if usos[str(item["fixtureId"]).strip()]!=1:
            contagem["ambíguo"]+=1
            continue
        contagem["candidato único"]+=1
        por_classe[categoria(jogo)]+=1
        a,b=_normalizar(jogo.get("liga")),_normalizar(item.get("tournamentName"))
        if a and a==b:
            contagem["nome de liga igual"]+=1
        if item.get("hasOdds") is True:
            contagem["hasOdds genérico"]+=1
        if len(exemplos)<4:
            exemplos.append(f"{jogo['casa'][:35]} vs {jogo['fora'][:35]} | {jogo['liga'][:35]}")
    return contagem,grupos,por_classe,exemplos

def relatorio_identidade_shadow(odds,permite,agora=None,sessao=None):
    """Manual owner-only handler; 1 AF calendar + 1 OddsPapi fixture lookup
    (existing transport may retry 429). Uses existing CLV quota protection.
    No price requests, model changes, snapshots or persisted ID mapping.
    """
    from api_football_motor_shadow import _fixture
    linhas=["🔎 API-FOOTBALL x ODDSPAPI — IDENTIDADE SHADOW",
            "🔒 Só catálogo; sem /odds, picks ou associações gravadas."]
    now=agora or datetime.now(TZ)
    if now.utcoffset() is None:
        return "\n".join(linhas+["⛔ Data sem fuso."])
    now=now.astimezone(TZ)
    alvo=now.date()+timedelta(days=1)
    if getattr(odds,"provider",None)!="oddspapi" or not getattr(odds,"configurada",False):
        return "\n".join(linhas+["⛔ OddsPapi não configurada."])
    if not callable(permite) or not permite("ODDS_AUTO",25):
        return "\n".join(linhas+["⛔ Reserva de quota/CLV: consulta suspensa."])
    chave=_config(os.environ.get("API_FOOTBALL_KEY"))
    if not chave:
        return "\n".join(linhas+["⛔ API-Football não configurada."])
    sessao=sessao or requests.Session()
    status,err=_pedir(sessao,"/status",chave)
    if err:
        return "\n".join(linhas+["⛔ API-Football: "+err])
    d=status.get("response")
    if not isinstance(d,dict):
        return "\n".join(linhas+["⛔ Status inválido."])
    sub,req=d.get("subscription"),d.get("requests")
    if not isinstance(sub,dict) or not isinstance(req,dict):
        return "\n".join(linhas+["⛔ Plano/quota indisponíveis."])
    used,lim=_inteiro(req.get("current")),_inteiro(req.get("limit_day"))
    if sub.get("active") is not True or None in (used,lim) or lim-used<21:
        return "\n".join(linhas+["⛔ Reserva API-Football insuficiente."])
    payload,err=_pedir(sessao,"/fixtures",chave,{"date":alvo.isoformat()})
    if err:
        return "\n".join(linhas+["⛔ Calendário API-Football: "+err])
    raw=payload.get("response")
    if not isinstance(raw,list) or len(raw)>2500:
        return "\n".join(linhas+["⛔ Calendário inválido."])
    jogos=[]
    vistos=set()
    for item in raw:
        j=_fixture(item)
        if j is None or j["status"]!="NS" or j["timestamp"]<=now.timestamp():
            continue
        if datetime.fromtimestamp(j["timestamp"],timezone.utc).astimezone(TZ).date()!=alvo:
            continue
        if j["event_ref"] in vistos:
            continue
        vistos.add(j["event_ref"])
        jogos.append(j)
    if not jogos:
        return "\n".join(linhas+["⚠️ Sem jogos AF elegíveis; zero pedidos de fixtures OddsPapi."])
    inicio=datetime.combine(alvo,datetime.min.time(),tzinfo=TZ)
    fim=inicio+timedelta(days=1)
    params={"sportId":10,"from":inicio.astimezone(timezone.utc).isoformat().replace("+00:00","Z"),
            "to":fim.astimezone(timezone.utc).isoformat().replace("+00:00","Z"),"language":"en"}
    ctx=getattr(odds,"contexto_operacao",None)
    try:
        with (ctx("MANUAL") if callable(ctx) else nullcontext()):
            fixtures=odds._get_papi("/fixtures",params)
    except (requests.RequestException,RuntimeError,ValueError,TypeError):
        return "\n".join(linhas+["⚠️ Catálogo OddsPapi indisponível. Sem conclusão de cobertura."])
    if not isinstance(fixtures,list) or len(fixtures)>20000:
        return "\n".join(linhas+["⛔ Catálogo OddsPapi inválido."])
    c,g,p,e=comparar_catalogos(jogos,fixtures,now,alvo)
    linhas.extend([f"📆 {alvo} | API-Football: {len(jogos)} | catálogo OddsPapi: {len(fixtures)}",
                  f"🔗 Candidatos únicos (nomes exatos + hora ±30 min): {c['candidato único']}/{len(jogos)}",
                  f"🏆 Nome de liga igual: {c['nome de liga igual']} | hasOdds genérico: {c['hasOdds genérico']}",
                  "🚫 "+", ".join(f"{k}: {c[k]}" for k in ("nomes sem par exato","hora incompatível","ambíguo")),
                  "📊 Candidatos / jogos por classe:"])
    for k in ORDEM:
        linhas.append(f"• {k}: {p[k]}/{g[k]}")
    linhas.extend("• "+x for x in e)
    linhas.extend(["⚠️ hasOdds não comprova disponibilidade Betano PT. Liga/IDs e aliases ainda por validar.",
                  "⚠️ Catálogo ≠ amostras aptas; sem odds nem integração em produção."])
    return "\n".join(linhas)
