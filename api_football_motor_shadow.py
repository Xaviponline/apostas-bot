"""API-Football multi-league MODEL SHADOW: independent fixtures & FT histories.

Explicit OWNER Telegram request ONLY. No odds or writes. Uses API-Football
league/team/fixture IDs in an isolated namespace: never feeds ESPN records,
official snapshots, selections or historic V1.3/V1.4 cohorts.

Once a PAID plan is confirmed via free /status, retrieve tomorrow's fixtures
(one call) and up to 200 league-season histories (one call each).
Keep scores at FT 90', rule out extra time, and ensure history predates each
match. Reuse the *pure mathematical functions* from the original ESPN model,
without invoking its ESPN-specific audit paths or persistence.
"""
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import os
import re
from time import monotonic
from zoneinfo import ZoneInfo
import requests

from estatisticas_espn import EstatisticasESPN
from fonte_api_football_shadow import _pedir, _config, _inteiro, TZ
from api_football_identidade_shadow import categoria, chave_prioridade, ORDEM

VALID_CAPS=(10,30,60,100,150,200)
MAX_RUN_SECONDS=90
RESERVE=20
MAX_SOURCE_ROWS=1500


def _safe_name(value):
    if not isinstance(value,str):
        return ""
    return re.sub(r"[\x00-\x1f\x7f]+", " ",value).strip()[:60]


def _fixture(raw):
    """Normaliza ID, hora e liga sem utilizar identificadores ESPN."""
    if not isinstance(raw,dict):
        return None
    f=raw.get("fixture")
    league=raw.get("league")
    teams=raw.get("teams")
    if not all(isinstance(z,dict) for z in (f,league,teams)):
        return None
    home=teams.get("home")
    away=teams.get("away")
    status=f.get("status")
    if not all(isinstance(z,dict) for z in (home,away,status)):
        return None
    event_id=_inteiro(f.get("id"))
    league_id=_inteiro(league.get("id"))
    season=_inteiro(league.get("season"))
    hid=_inteiro(home.get("id"))
    aid=_inteiro(away.get("id"))
    if (None in (event_id,league_id,season,hid,aid) or
            min(event_id,league_id,season,hid,aid)<=0 or hid==aid):
        return None
    try:
        date_value=f.get("date")
        if not isinstance(date_value,str):
            return None
        dt=datetime.fromisoformat(date_value.replace("Z","+00:00"))
        if dt.utcoffset() is None:
            return None
        dt=dt.astimezone(timezone.utc)
    except (ValueError,TypeError,OverflowError):
        return None
    code=status.get("short")
    if not isinstance(code,str):
        return None
    return {
        "provider":"API-FOOTBALL-V3",
        "event_ref":f"af:v3:fixture:{event_id}",
        "event_id":event_id,
        "liga_codigo":league_id,
        "season":season,
        "liga":_safe_name(league.get("name")) or f"Liga {league_id}",
        "pais":_safe_name(league.get("country")) or "Desconhecido",
        "casa_id":hid,
        "fora_id":aid,
        "casa":_safe_name(home.get("name")) or f"Equipa {hid}",
        "fora":_safe_name(away.get("name")) or f"Equipa {aid}",
        "timestamp":dt.timestamp(),
        "status":code,
        "golos_casa":None,
        "golos_fora":None,
        "raw":raw,
    }


def _fulltime(base,now):
    if base is None or base["status"]!="FT" or base["timestamp"]>=now.timestamp():
        return None
    raw=base["raw"]
    score=raw.get("score")
    if not isinstance(score,dict):
        return None
    fulltime=score.get("fulltime")
    if not isinstance(fulltime,dict):
        return None
    gh=_inteiro(fulltime.get("home"))
    ga=_inteiro(fulltime.get("away"))
    if gh is None or ga is None or gh>20 or ga>20:
        return None
    p={k:v for k,v in base.items() if k!="raw"}
    p["golos_casa"]=gh
    p["golos_fora"]=ga
    return p


def _historico(jogos,league_id,season,now):
    """Nunca aceitar AET/PEN, duplicados ou competições/épocas cruzadas."""
    if not isinstance(jogos,list) or len(jogos)>MAX_SOURCE_ROWS:
        return None
    ids=set()
    out=[]
    for raw in jogos:
        b=_fixture(raw)
        if b is None or b["liga_codigo"]!=league_id or b["season"]!=season:
            continue
        p=_fulltime(b,now)
        if p is None or p["event_id"] in ids:
            continue
        ids.add(p["event_id"])
        out.append(p)
    out.sort(key=lambda x:x["timestamp"],reverse=True)
    return out


def _analise(jogo,historico,motivos=None):
    """Use only the original Poisson/match-form math; independent namespace.

    No telemetry, probabilities or predictions are written to official files.
    """
    def rejeitar(motivo):
        if motivos is not None:
            motivos[motivo]+=1
        return None

    if jogo is None or jogo["provider"]!="API-FOOTBALL-V3":
        return rejeitar("fixture inválido")
    if not isinstance(historico,list):
        return rejeitar("histórico inválido")
    ts=jogo["timestamp"]
    liga=jogo["liga_codigo"]
    season=jogo["season"]
    # Omit all events on the calendar day of target fixture to avoid same-day
    # contamination or unobserved timing uncertainties.
    kickoff_day=datetime.fromtimestamp(ts,timezone.utc).astimezone(TZ).date()
    partidas=[
        p for p in historico
        if p["liga_codigo"]==liga and p["season"]==season
        and p["timestamp"]<ts
        and datetime.fromtimestamp(p["timestamp"],timezone.utc).astimezone(TZ).date()<kickoff_day
    ]
    if len(partidas)<10:
        return rejeitar("base FT inferior a 10")
    c=jogo["casa_id"]
    f=jogo["fora_id"]
    base=EstatisticasESPN
    casa_all=base._ultimos_time(partidas,c,limite=8)
    fora_all=base._ultimos_time(partidas,f,limite=8)
    if len(casa_all)<4 or len(fora_all)<4:
        return rejeitar("equipa com menos de 4 FT")
    casa_home=base._ultimos_time(partidas,c,local="casa",limite=6)
    fora_away=base._ultimos_time(partidas,f,local="fora",limite=6)
    ch=casa_home if len(casa_home)>=3 else casa_all
    fa=fora_away if len(fora_away)>=3 else fora_all
    lh=base._media([p["golos_casa"] for p in partidas])
    la=base._media([p["golos_fora"] for p in partidas])
    if lh<0.3 or la<0.2:
        return rejeitar("média de golos insuficiente")
    cg=base._shrink(sum(z["gf"] for z in ch),len(ch),lh)
    ca=base._shrink(sum(z["ga"] for z in ch),len(ch),la)
    fg=base._shrink(sum(z["gf"] for z in fa),len(fa),la)
    fga=base._shrink(sum(z["ga"] for z in fa),len(fa),lh)
    lc=min(3.8,max(0.20,cg*fga/lh))
    lf=min(3.8,max(0.20,fg*ca/la))
    probs=base._probabilidades(lc,lf)
    if not probs:
        return rejeitar("probabilidades indisponíveis")
    q=round(100*(
        0.4*min(1.0,min(len(casa_all),len(fora_all))/8.0)
        +0.35*min(1.0,min(len(casa_home),len(fora_away))/5.0)
        +0.25*min(1.0,len(partidas)/35.0)
    ))
    return {
        "event_ref":jogo["event_ref"],
        "liga":jogo["liga"],
        "casa":jogo["casa"],
        "fora":jogo["fora"],
        "timestamp":ts,
        "probabilidades":probs,
        "qualidade":q,
        "lambda_casa":lc,
        "lambda_fora":lf,
        "historicos":len(partidas),
        "amostra_casa":len(casa_all),
        "amostra_fora":len(fora_all),
        "amostra_casa_local":len(casa_home),
        "amostra_fora_local":len(fora_away),
        "provider":"API-FOOTBALL-V3",
    }


def relatorio_motor_shadow(max_ligas=30,agora=None,sessao=None):
    """Manual ONE-SHOT; capped quota, no scheduled work, no data persistence."""
    linhas=[
        "🧠 API-FOOTBALL — MOTOR MULTILIGAS | OWNER SHADOW",
        "🔒 Probabilidades de teste, SEM odds/apostas, snapshots ou alterações V1.2–V1.4.",
    ]
    if type(max_ligas) is not int or max_ligas not in VALID_CAPS:
        return "\n".join(linhas+["⚠️ Escolhe 10, 30, 60, 100, 150 ou 200 ligas. Zero pedidos."])
    chave=_config(os.environ.get("API_FOOTBALL_KEY"))
    if chave is None:
        return "\n".join(linhas+["⛔ Chave API_FOOTBALL_KEY indisponível."])
    now=agora or datetime.now(TZ)
    if now.utcoffset() is None:
        return "\n".join(linhas+["⛔ Data sem fuso horário."])
    now=now.astimezone(TZ)
    sessao=sessao or requests.Session()
    status,err=_pedir(sessao,"/status",chave)
    if err:
        return "\n".join(linhas+["⛔ /status indisponível: "+err])
    response=status.get("response")
    if not isinstance(response,dict):
        return "\n".join(linhas+["⛔ Status do plano inválido."])
    sub=response.get("subscription")
    req=response.get("requests")
    if not isinstance(sub,dict) or not isinstance(req,dict):
        return "\n".join(linhas+["⛔ Status/quota inválidos."])
    tier=str(sub.get("plan") or "").strip().lower()
    used=_inteiro(req.get("current"))
    limit=_inteiro(req.get("limit_day"))
    linhas.append(f"📋 Plano: {tier[:24] if tier else 'desconhecido'}"
                 " | consulta /status sem quota")
    if sub.get("active") is not True:
        return "\n".join(linhas+["⛔ Conta inativa. Zero pedidos a /fixtures."])
    if tier=="free":
        return "\n".join(linhas+[
            "⛔ Free não permite históricos da época atual por liga.",
            "ℹ️ O motor multiliguas está preparado em SHADOW, mas não gera"
            " previsões sem histórico real. Zero pedidos a /fixtures.",
            "🔒 A passagem a plano pago é uma decisão tua; nenhuma compra foi feita.",
        ])
    if tier not in {"pro","ultra","mega"}:
        return "\n".join(linhas+["⛔ Plano não reconhecido; não consumir quota."])
    # Max requests: one tomorrow calendar + one season archive per selected league.
    if used is None or limit is None or limit-used<max_ligas+1+RESERVE:
        return "\n".join(linhas+[
            f"⛔ Quota insuficiente: precisamos de {max_ligas+1}"
            f" pedidos + {RESERVE} de reserva.",
            f"📊 Quota disponível: {limit-used if None not in (used,limit) else '?'}",
        ])
    alvo=(now.date()+timedelta(days=1)).isoformat()
    raw,err=_pedir(sessao,"/fixtures",chave,{"date":alvo})
    if err:
        return "\n".join(linhas+[f"⛔ Calendário de {alvo}: {err}"])
    eventos=raw.get("response")
    if not isinstance(eventos,list) or len(eventos)>2500:
        return "\n".join(linhas+["⛔ Resposta de calendário inválida."])
    candidatos=defaultdict(list)
    refs=set()
    excl_calendario=Counter()
    for item in eventos:
        jogo=_fixture(item)
        if jogo is None:
            excl_calendario["fixture inválido"]+=1
            continue
        if jogo["status"]!="NS" or jogo["timestamp"]<=now.timestamp():
            excl_calendario["estado/horário não elegível"]+=1
            continue
        if datetime.fromtimestamp(jogo["timestamp"],timezone.utc).astimezone(TZ).date().isoformat()!=alvo:
            excl_calendario["fora da data local"]+=1
            continue
        if jogo["event_ref"] in refs:
            excl_calendario["duplicado"]+=1
            continue
        refs.add(jogo["event_ref"])
        candidatos[(jogo["liga_codigo"],jogo["season"])].append(jogo)
    escolhas=sorted(
        candidatos,
        key=lambda key: chave_prioridade(key,candidatos[key]),
    )[:max_ligas]
    if not escolhas:
        return "\n".join(linhas+[
            f"📆 {alvo}: nenhum jogo futuro válido no calendário consultado.",
            "ℹ️ Não foram pedidos históricos.",
        ])
    resultados=[]
    erros=Counter()
    avaliacoes=0
    jogos_ft=0
    tentadas=0
    validas=0
    motivos=Counter()
    paises=Counter()
    ligas=Counter()
    classes_calendario=Counter(categoria(j) for js in candidatos.values() for j in js)
    classes_aptas=Counter()
    deadline=monotonic()+MAX_RUN_SECONDS
    for league_id,season in escolhas:
        if monotonic()>=deadline:
            erros["tempo máximo de execução"]+=1
            break
        tentadas+=1
        jogos_liga=candidatos[(league_id,season)]
        fixtures,err=_pedir(sessao,"/fixtures",chave,{
            "league":league_id, "season":season,
        })
        if err:
            erros[err]+=1
            motivos["consulta histórica com erro"]+=len(jogos_liga)
            if "limite" in err or "plano" in err or "HTTP 429" in err:
                break
            continue
        historico=_historico(fixtures.get("response"),league_id,season,now)
        if historico is None:
            erros["histórico inválido"]+=1
            motivos["histórico inválido"]+=len(jogos_liga)
            continue
        validas+=1
        jogos_ft+=len(historico)
        for jogo in jogos_liga:
            a=_analise(jogo,historico,motivos)
            if a is not None:
                classe=categoria(jogo)
                a["categoria"]=classe
                a["liga_chave"]=(league_id,season)
                classes_aptas[classe]+=1
                resultados.append(a)
                avaliacoes+=1
                paises[jogo["pais"]]+=1
                ligas[(league_id,season,jogo["pais"],jogo["liga"])]+=1
    nao_consultados=sum(len(candidatos[k]) for k in escolhas[tentadas:])
    fora_cap=len(refs)-sum(len(candidatos[k]) for k in escolhas)
    linhas.extend([
        f"📆 Data de calendário: {alvo} | {len(refs)} jogos futuros com IDs",
        f"🏆 Competições no calendário: {len(candidatos)}",
        f"📡 Históricos solicitados: até {len(escolhas)} ligas distintas (máximo {max_ligas})",
        f"📡 Consultas tentadas: {tentadas} | históricas válidas: {validas} | pedidos nesta ronda: até {tentadas+1}",
        f"📚 Partidas FT válidas nas ligas consultadas: {jogos_ft}",
        f"🧪 Jogos com amostras aptas para o cálculo: {avaliacoes}",
        "ℹ️ Classificação abaixo é de qualidade da amostra; NÃO de valor de aposta.",
    ])
    linhas.append(f"🌍 Cobertura apta: {len(paises)} países/áreas | {len(ligas)} ligas-épocas")
    linhas.append("📊 Classes (aptos/calendário; heurística, não exclusão):")
    for classe in ORDEM:
        linhas.append(f"• {classe}: {classes_aptas[classe]}/{classes_calendario[classe]}")
    linhas.append(f"🚫 Fora do limite: {fora_cap} | não consultados (interrupção): {nao_consultados}")
    if motivos:
        linhas.append("🚫 Jogos excluídos após consulta: "+", ".join(
            f"{k} {v}" for k,v in sorted(motivos.items())
        ))
    if excl_calendario:
        linhas.append("🚫 Exclusões de calendário: "+", ".join(
            f"{k} {v}" for k,v in sorted(excl_calendario.items())
        ))
    if paises:
        linhas.append("🌍 Países/áreas com mais jogos aptos: "+", ".join(
            f"{k[:25]} {v}" for k,v in paises.most_common(8)
        ))
    if ligas:
        linhas.append("🏆 Ligas-épocas com mais jogos aptos:")
        for (lid,season,pais,nome),n in ligas.most_common(8):
            linhas.append(f"• {pais[:25]} / {nome[:35]} ({lid}/{season}): {n}")
    exemplos=[]
    vistas=set()
    for a in sorted(resultados,key=lambda a:(ORDEM[a["categoria"]],-a["qualidade"],a["timestamp"])):
        if a["liga_chave"] in vistas:
            continue
        vistas.add(a["liga_chave"])
        exemplos.append(a)
        if len(exemplos)>=6:
            break
    linhas.append("📌 Exemplos diversificados por liga (não são picks):")
    for a in exemplos:
        pr=a["probabilidades"]
        linhas.append(
            f"• {a['casa']} vs {a['fora']} | {a['liga']}\n"
            f"  qualidade {a['qualidade']}/100 | Under 3.5"
            f" {round(pr['Under 3.5 Golos']*100)}% | Ambas"
            f" {round(pr['Ambas Marcam']*100)}%"
        )
    if erros:
        linhas.append("⚠️ Consultas com erro (categorias): "+", ".join(
            f"{e} {n}" for e,n in sorted(erros.items())
        ))
    if not resultados:
        linhas.append("⚠️ Ainda sem análise válida; nenhuma previsão oficial gerada.")
    linhas.extend([
        "⚠️ Probabilidades não calibradas nem comparadas prospectivamente nesta fonte.",
        "🔒 IDs API-Football isolados; zero integração de picks, odds ou snapshots.",
    ])
    return "\n".join(linhas)
