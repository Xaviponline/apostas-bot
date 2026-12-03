"""API-Football multi-league MODEL SHADOW: independent fixtures & FT histories.

Explicit OWNER Telegram request ONLY. No odds or writes. Uses API-Football
league/team/fixture IDs in an isolated namespace: never feeds ESPN records,
official snapshots, selections or historic V1.3/V1.4 cohorts.

Once a PAID plan is confirmed via free /status, retrieve tomorrow's fixtures
(one call) and up to 60 leagues' full current-season histories (one call each).
Keep scores at FT 90', rule out extra time, and ensure history predates each
match. Reuse the *pure mathematical functions* from the original ESPN model,
without invoking its ESPN-specific audit paths or persistence.
"""
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import os
import re
from zoneinfo import ZoneInfo
import requests

from estatisticas_espn import EstatisticasESPN
from fonte_api_football_shadow import _pedir, _config, _inteiro, TZ

VALID_CAPS=(10,30,60)
RESERVE=20
PRIORITY=(39,40,41,94,140)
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


def _analise(jogo,historico):
    """Use only the original Poisson/match-form math; independent namespace.

    No telemetry, probabilities or predictions are written to official files.
    """
    if jogo is None or jogo["provider"]!="API-FOOTBALL-V3":
        return None
    if not isinstance(historico,list):
        return None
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
        return None
    c=jogo["casa_id"]
    f=jogo["fora_id"]
    base=EstatisticasESPN
    casa_all=base._ultimos_time(partidas,c,limite=8)
    fora_all=base._ultimos_time(partidas,f,limite=8)
    if len(casa_all)<4 or len(fora_all)<4:
        return None
    casa_home=base._ultimos_time(partidas,c,local="casa",limite=6)
    fora_away=base._ultimos_time(partidas,f,local="fora",limite=6)
    ch=casa_home if len(casa_home)>=3 else casa_all
    fa=fora_away if len(fora_away)>=3 else fora_all
    lh=base._media([p["golos_casa"] for p in partidas])
    la=base._media([p["golos_fora"] for p in partidas])
    if lh<0.3 or la<0.2:
        return None
    cg=base._shrink(sum(z["gf"] for z in ch),len(ch),lh)
    ca=base._shrink(sum(z["ga"] for z in ch),len(ch),la)
    fg=base._shrink(sum(z["gf"] for z in fa),len(fa),la)
    fga=base._shrink(sum(z["ga"] for z in fa),len(fa),lh)
    lc=min(3.8,max(0.20,cg*fga/lh))
    lf=min(3.8,max(0.20,fg*ca/la))
    probs=base._probabilidades(lc,lf)
    if not probs:
        return None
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
        return "\n".join(linhas+["⚠️ Escolhe 10, 30 ou 60 ligas. Zero pedidos."])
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
    for item in eventos:
        jogo=_fixture(item)
        if (jogo is None or jogo["status"] not in {"NS","TBD"}
                or jogo["timestamp"]<=now.timestamp()):
            continue
        if jogo["event_ref"] in refs:
            continue
        refs.add(jogo["event_ref"])
        candidatos[(jogo["liga_codigo"],jogo["season"])].append(jogo)
    escolhas=sorted(
        candidatos,
        key=lambda key: (0 if key[0] in PRIORITY else 1,
                         PRIORITY.index(key[0]) if key[0] in PRIORITY else 99,
                         -len(candidatos[key]),key[0],key[1]),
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
    for league_id,season in escolhas:
        fixtures,err=_pedir(sessao,"/fixtures",chave,{
            "league":league_id, "season":season,
        })
        if err:
            erros[err]+=1
            if "limite" in err or "plano" in err or "HTTP 429" in err:
                break
            continue
        historico=_historico(fixtures.get("response"),league_id,season,now)
        if historico is None:
            erros["histórico inválido"]+=1
            continue
        jogos_ft+=len(historico)
        for jogo in candidatos[(league_id,season)]:
            a=_analise(jogo,historico)
            if a is not None:
                resultados.append(a)
                avaliacoes+=1
    linhas.extend([
        f"📆 Data de calendário: {alvo} | {len(refs)} jogos futuros com IDs",
        f"🏆 Competições no calendário: {len(candidatos)}",
        f"📡 Históricos solicitados: até {len(escolhas)} ligas distintas (máximo {max_ligas})",
        f"📚 Partidas FT válidas nas ligas consultadas: {jogos_ft}",
        f"🧪 Jogos com amostras aptas para o cálculo: {avaliacoes}",
        "ℹ️ Classificação abaixo é de qualidade da amostra; NÃO de valor de aposta.",
    ])
    for a in sorted(resultados,key=lambda a:(-a["qualidade"],a["timestamp"]))[:6]:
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
