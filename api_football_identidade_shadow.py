"""Independent classification and fixture catalogue audit; never attaches odds."""
from collections import Counter, defaultdict
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from time import monotonic
import os
import re
import requests

from fonte_api_football_shadow import _pedir, _config, _inteiro, TZ
from odds_identidade_guard import _normalizar, _categoria_equipa, verificar_hora_fixture
from odds_auditoria import AuditoriaOdds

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

def _par_controlado(casa,fora):
    # Reuse the established explicit aliases and club-token normalization.
    # Never use the legacy subset/fuzzy fallback for this cross-provider audit.
    c,f=AuditoriaOdds._canon_equipa(casa),AuditoriaOdds._canon_equipa(fora)
    if not c or not f or c==f:
        return None
    return (c,f,_categoria_equipa(casa),_categoria_equipa(fora))

def _contexto_incompativel(jogo,item):
    # Country may be absent from the catalogue. Unknown is not agreement.
    pais_af=_normalizar(jogo.get("pais"))
    pais_op=_normalizar(item.get("tournamentCountryName") or item.get("countryName"))
    if pais_af not in {"","desconhecido","world","international"} and pais_op not in {"","world","international"} and pais_af!=pais_op:
        return True
    especiais={"formação/reservas","feminino","amigáveis"}
    a=categoria(jogo)
    b=categoria({"liga":item.get("tournamentName"),"casa":item.get("participant1Name"),"fora":item.get("participant2Name")})
    return a!=b and (a in especiais or b in especiais)

def comparar_catalogos(jogos,fixtures,agora,alvo,controlado=False,pares=None):
    """Exact ordered names + timezone-aware kickoff + one-to-one uniqueness.
    League labels are reported separately; even an exact label is not a
    verified cross-provider competition ID. No match is persisted or approved.
    """
    indice=defaultdict(list)
    ids=Counter()
    par_fn=_par_controlado if controlado else _par
    for item in fixtures:
        if not isinstance(item,dict):
            continue
        fid=str(item.get("fixtureId") or "").strip()
        par=par_fn(item.get("participant1Name"),item.get("participant2Name"))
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
        par=par_fn(jogo.get("casa"),jogo.get("fora"))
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
        if controlado:
            possiveis_contexto=[i for i in possiveis if not _contexto_incompativel(jogo,i)]
            if not possiveis_contexto:
                contagem["contexto incompatível"]+=1
                continue
            # Do not resolve multiple plausible identities by context alone.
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
        if pares is not None:
            pares.append((jogo,item))
        por_classe[categoria(jogo)]+=1
        a,b=_normalizar(jogo.get("liga")),_normalizar(item.get("tournamentName"))
        if a and a==b:
            contagem["nome de liga igual"]+=1
        if item.get("hasOdds") is True:
            contagem["hasOdds genérico"]+=1
        if len(exemplos)<4:
            exemplos.append(f"{jogo['casa'][:35]} vs {jogo['fora'][:35]} | {jogo['liga'][:35]}")
    return contagem,grupos,por_classe,exemplos

def relatorio_identidade_shadow(odds,permite,agora=None,sessao=None,expandido=False,lacunas=False,contexto=False,escala=False,betano=False,recolher=None,auditoria=None,alvo_data=None):
    """Manual owner-only handler; 1 AF calendar + 1 OddsPapi fixture lookup
    (existing transport may retry 429). Uses existing CLV quota protection.
    No price requests, model changes, snapshots or persisted ID mapping.
    """
    from api_football_motor_shadow import _fixture
    titulo="BETANO B1" if auditoria is not None else "MAPA DE EVIDÊNCIAS" if recolher is not None else "BETANO" if betano else ("ESCALA" if escala else ("CONTEXTO" if contexto else ("LACUNAS" if lacunas else ("CRUZAMENTO" if expandido else "IDENTIDADE"))))
    linhas=[f"🔎 API-FOOTBALL x ODDSPAPI — {titulo} SHADOW",
            "🔒 Amostra /odds; sem picks ou associações gravadas." if betano else "🔒 Só catálogo; sem /odds, picks ou associações gravadas."]
    if recolher is not None:
        linhas[1]="🔒 Só catálogo; evidências em base SHADOW isolada, sem associações aprovadas ou /odds."
    if auditoria is not None:
        linhas[1]="🔒 Auditoria de disponibilidade; sem preços publicados, picks ou associações."
    now=agora or datetime.now(TZ)
    if now.utcoffset() is None:
        return "\n".join(linhas+["⛔ Data sem fuso."])
    now=now.astimezone(TZ)
    alvo=alvo_data if alvo_data is not None else now.date()+timedelta(days=1)
    if alvo not in (now.date(),now.date()+timedelta(days=1)):
        return "\n".join(linhas+["⛔ Data fora de hoje/amanhã."])
    if getattr(odds,"provider",None)!="oddspapi" or not getattr(odds,"configurada",False):
        return "\n".join(linhas+["⛔ OddsPapi não configurada."])
    if not callable(permite) or not permite("ODDS_AUTO",44 if auditoria is not None else 40 if betano else 25):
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
    if expandido and str(sub.get("plan") or "").strip().lower() not in {"pro","ultra","mega"}:
        return "\n".join(linhas+["⛔ Cruzamento histórico requer plano pago reconhecido."])
    payload,err=_pedir(sessao,"/fixtures",chave,{"date":alvo.isoformat(),"timezone":"Europe/Lisbon"})
    if err:
        return "\n".join(linhas+["⛔ Calendário API-Football: "+err])
    raw=payload.get("response")
    if not isinstance(raw,list) or len(raw)>2500:
        return "\n".join(linhas+["⛔ Calendário inválido."])
    jogos=[]
    vistos=set()
    ids_af=Counter()
    for item in raw:
        j=_fixture(item)
        if (recolher is not None or auditoria is not None) and isinstance(item,dict) and isinstance(item.get("fixture"),dict):
            fid=_inteiro(item["fixture"].get("id"))
            if fid is not None: ids_af[fid]+=1
        if j is None or j["status"]!="NS" or j["timestamp"]<=now.timestamp():
            continue
        if datetime.fromtimestamp(j["timestamp"],timezone.utc).astimezone(TZ).date()!=alvo:
            continue
        if j["event_ref"] in vistos and recolher is None and auditoria is None:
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
    if auditoria is not None:
        return "\n".join(linhas+auditoria(jogos,fixtures,now,alvo,ids_af))
    if recolher is not None:
        return "\n".join(linhas+recolher(jogos,fixtures,now,alvo,ids_af))
    if escala or betano:
        from api_football_cobertura_contextual_shadow import auditar_escala,auditar_betano
        resultado=auditar_betano(jogos,fixtures,now,alvo,odds,permite) if betano else auditar_escala(jogos,fixtures,now,alvo)
        return "\n".join(linhas+resultado)
    if contexto:
        from api_football_contexto_shadow import auditar_contexto
        return "\n".join(linhas+auditar_contexto(jogos,fixtures,now,alvo))
    if lacunas:
        return "\n".join(linhas+_relatorio_lacunas(jogos,fixtures,now,alvo))
    if expandido:
        return "\n".join(linhas+_relatorio_cruzamento(jogos,fixtures,now,alvo,sessao,chave,lim-used-1))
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


def _relatorio_cruzamento(jogos,fixtures,now,alvo,sessao,chave,quota_restante):
    """Same calendar, same 200-league selection as motor; only fetch histories
    for candidates. No claim about non-matched games or actual Betano odds.
    """
    from api_football_motor_shadow import _historico, _analise, MAX_RUN_SECONDS, RESERVE
    exatos=[]
    controlados=[]
    c0,_,_,_=comparar_catalogos(jogos,fixtures,now,alvo,pares=exatos)
    c,g,p,_=comparar_catalogos(jogos,fixtures,now,alvo,controlado=True,pares=controlados)
    def identidade(par):
        return (par[0]["event_ref"],str(par[1]["fixtureId"]).strip())
    base={identidade(par) for par in exatos}
    novo={identidade(par) for par in controlados}
    linhas=[
        f"📆 {alvo} | API-Football: {len(jogos)} | catálogo OddsPapi: {len(fixtures)}",
        f"🔗 Exatos originais: {len(base)} | normalização controlada: {len(novo)}",
        f"📈 Novos candidatos: {len(novo-base)} | anteriores não retidos: {len(base-novo)}",
        f"🏆 Nome de liga igual: {c['nome de liga igual']} | hasOdds genérico: {c['hasOdds genérico']}",
        "🚫 "+", ".join(f"{k}: {c[k]}" for k in ("nomes sem par exato","hora incompatível","ambíguo","contexto incompatível")),
        "📊 Candidatos / calendário por classe:",
    ]
    for k in ORDEM:
        linhas.append(f"• {k}: {p[k]}/{g[k]}")
    if not controlados:
        return linhas+["⚠️ Sem candidatos; zero consultas de históricos."]
    grupos=defaultdict(list)
    for j in jogos:
        grupos[(j["liga_codigo"],j["season"])].append(j)
    universo=set(sorted(grupos,key=lambda k:chave_prioridade(k,grupos[k]))[:200])
    por_liga=defaultdict(list)
    fora=0
    for j,item in controlados:
        key=(j["liga_codigo"],j["season"])
        if key in universo:
            por_liga[key].append((j,item))
        else:
            fora+=1
    linhas.append(f"🧪 Candidatos dentro do universo de 200 ligas: {len(controlados)-fora} | fora: {fora}")
    if quota_restante<len(por_liga)+RESERVE:
        return linhas+["⛔ Quota AF insuficiente para os históricos + reserva; cruzamento não concluído."]
    motivos=Counter()
    aptos=Counter()
    consultadas=0
    avaliados=0
    desconhecidos=fora
    deadline=monotonic()+MAX_RUN_SECONDS
    chaves=sorted(por_liga,key=lambda k:chave_prioridade(k,grupos[k]))
    for idx,(lid,season) in enumerate(chaves):
        if monotonic()>=deadline:
            desconhecidos+=sum(len(por_liga[k]) for k in chaves[idx:])
            break
        consultadas+=1
        jogos_liga=por_liga[(lid,season)]
        payload,erro=_pedir(sessao,"/fixtures",chave,{"league":lid,"season":season})
        if erro:
            desconhecidos+=len(jogos_liga)
            motivos["histórico com erro"]+=len(jogos_liga)
            if "limite" in erro or "plano" in erro or "HTTP 429" in erro:
                desconhecidos+=sum(len(por_liga[k]) for k in chaves[idx+1:])
                break
            continue
        hist=_historico(payload.get("response"),lid,season,now)
        if hist is None:
            desconhecidos+=len(jogos_liga)
            motivos["histórico inválido"]+=len(jogos_liga)
            continue
        for jogo,item in jogos_liga:
            avaliados+=1
            if _analise(jogo,hist,motivos) is None:
                continue
            aptos["total"]+=1
            aptos[categoria(jogo)]+=1
            if identidade((jogo,item)) in base:
                aptos["exato"]+=1
            if item.get("hasOdds") is True:
                aptos["hasOdds"]+=1
            if _normalizar(jogo.get("liga")) and _normalizar(jogo.get("liga"))==_normalizar(item.get("tournamentName")):
                aptos["liga igual"]+=1
    linhas.extend([
        f"📡 Históricos consultados: {consultadas}/{len(chaves)} | candidatos avaliados: {avaliados}",
        f"✅ Candidatos com amostra apta: {aptos['total']} | dos quais exatos originais: {aptos['exato']}",
        f"ℹ️ Aptos com nome de liga igual: {aptos['liga igual']} | hasOdds genérico: {aptos['hasOdds']}",
        f"🚫 Amostra insuficiente: {avaliados-aptos['total']} | histórico desconhecido/fora: {desconhecidos}",
        "📊 Aptos por classe: "+", ".join(f"{k} {aptos[k]}" for k in ORDEM),
    ])
    if motivos:
        linhas.append("🚫 Motivos: "+", ".join(f"{k} {v}" for k,v in sorted(motivos.items())))
    linhas.append("📌 Exemplos novos (hipóteses, não associações):")
    for j,i in [par for par in controlados if identidade(par) not in base][:4]:
        linhas.append(f"• {j['casa'][:28]} / {j['fora'][:28]} ↔ {str(i.get('participant1Name') or '')[:28]} / {str(i.get('participant2Name') or '')[:28]}")
    linhas.extend([
        "⚠️ Correspondência candidata não é identidade comprovada; liga e nomes ainda precisam de validação.",
        "⚠️ hasOdds genérico não comprova Betano PT; não foram consultados preços.",
        "🔒 Sem persistência, calibração, picks ou alterações V1.2–V1.4.",
    ])
    return linhas


def _relatorio_lacunas(jogos,fixtures,now,alvo):
    """Diagnostic hints only: exactly one corresponding side and kickoff.
    No fuzzy matches, automatic aliases, persisted mappings or price queries.
    """
    def curto(s,n=35):
        return " ".join(str(s or "").split())[:n]
    pares=[]
    c,_,_,_=comparar_catalogos(jogos,fixtures,now,alvo,controlado=True,pares=pares)
    resolvidos={j["event_ref"] for j,_ in pares}
    usados={str(i["fixtureId"]).strip() for _,i in pares}
    indice=defaultdict(list)
    ids=Counter()
    for i in fixtures:
        if not isinstance(i,dict):
            continue
        fid=str(i.get("fixtureId") or "").strip()
        par=_par_controlado(i.get("participant1Name"),i.get("participant2Name"))
        if not fid or par is None:
            continue
        try:
            dt=datetime.fromisoformat(str(i.get("startTime") or "").replace("Z","+00:00"))
            if dt.utcoffset() is None or dt<=now or dt.astimezone(TZ).date()!=alvo:
                continue
        except (ValueError,TypeError,OverflowError):
            continue
        ids[fid]+=1
        indice[(0,par[0],par[2])].append(i)
        indice[(1,par[1],par[3])].append(i)
    estados=Counter()
    classes=Counter()
    pistas=[]
    for j in jogos:
        if j["event_ref"] in resolvidos:
            continue
        par=_par_controlado(j.get("casa"),j.get("fora"))
        cand={}
        if par is not None:
            for lado in (0,1):
                for i in indice.get((lado,par[lado],par[lado+2]),[]):
                    fid=str(i["fixtureId"]).strip()
                    outro=_par_controlado(i.get("participant1Name"),i.get("participant2Name"))
                    if outro is None or sum(par[k]==outro[k] for k in (0,1))!=1:
                        continue
                    if par[2:]!=outro[2:] or _contexto_incompativel(j,i):
                        continue
                    if not verificar_hora_fixture(j["timestamp"],i.get("startTime"),exigir_hora=True)[0]:
                        continue
                    cand[fid]=i
        if not cand:
            estados["sem pista de um lado"]+=1
        elif len(cand)!=1:
            estados["múltiplas pistas"]+=1
        else:
            fid,i=next(iter(cand.items()))
            if ids[fid]!=1 or fid in usados:
                estados["ID duplicado/já usado"]+=1
            else:
                pistas.append((j,i))
    usos=Counter(str(i["fixtureId"]).strip() for _,i in pistas)
    unicas=[]
    for j,i in pistas:
        if usos[str(i["fixtureId"]).strip()]!=1:
            estados["ID disputado"]+=1
            continue
        unicas.append((j,i))
        classes[categoria(j)]+=1
    # Label differences in existing two-side candidates, NOT verified league IDs.
    ligas=Counter()
    for j,i in pares:
        a,b=_normalizar(j.get("liga")),_normalizar(i.get("tournamentName"))
        if a and b and a!=b:
            ligas[(j["liga_codigo"],curto(j.get("liga"),30),
                   curto(i.get("tournamentId"),18),curto(i.get("tournamentName"),30))]+=1
    linhas=[f"📆 {alvo} | AF {len(jogos)} | OddsPapi {len(fixtures)}",
            f"🔗 Candidatos controlados: {len(pares)} | não resolvidos: {len(jogos)-len(resolvidos)}",
            f"🔍 Pistas únicas (apenas uma equipa + hora): {len(unicas)}",
            "🚫 "+", ".join(f"{k}: {v}" for k,v in sorted(estados.items())),
            "📊 Pistas por classe: "+", ".join(f"{k} {classes[k]}" for k in ORDEM),
            "📌 Exemplos para revisão manual (NÃO correspondências):"]
    for j,i in sorted(unicas,key=lambda p:(ORDEM[categoria(p[0])],p[0]["timestamp"]))[:6]:
        linhas.append(f"• {curto(j['casa'],25)} / {curto(j['fora'],25)} ↔ {curto(i.get('participant1Name'),25)} / {curto(i.get('participant2Name'),25)}")
    linhas.append("🏆 Nomes de liga diferentes nos candidatos de duas equipas:")
    for (lid,a,oid,b),n in ligas.most_common(6):
        linhas.append(f"• AF {lid} {a} ↔ OP {oid} {b}: {n}")
    linhas.extend(["⚠️ Pista única não comprova identidade; não altera aliases nem liga IDs.",
                   "🔒 Só catálogo; sem históricos, odds ou gravação."])
    return linhas
