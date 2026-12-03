"""Auditoria manual e isolada da profundidade histórica API-Football.

OWNER usa /api_football_historicos (no máximo 5 pedidos de fixtures + /status).
Não calcula picks, não grava ficheiros e não reutiliza IDs ESPN.
Critério conservador: FT explícito, equipas/competição, placar 90', data anterior.
"""
from collections import Counter
from datetime import datetime
import os
from zoneinfo import ZoneInfo
import requests

from fonte_api_football_shadow import _pedir, _config, _inteiro, TZ

# Identificadores oficiais da API-Football; nunca confundir com códigos ESPN.
LIGAS_AMOSTRA=(
    (39, "Inglaterra • Premier League"),
    (40, "Inglaterra • Championship"),
    (41, "Inglaterra • League One"),
    (94, "Portugal • Primeira Liga"),
    (140, "Espanha • La Liga"),
)


def _placar_fim_regulamentar(item, liga_id, temporada, agora):
    """Só FT; AET/PEN não são placares automaticamente válidos aos 90'."""
    if not isinstance(item,dict):
        return None
    liga=item.get("league")
    jogo=item.get("fixture")
    times=item.get("teams")
    score=item.get("score")
    if not all(isinstance(z,dict) for z in (liga,jogo,times,score)):
        return None
    if _inteiro(liga.get("id")) != liga_id or _inteiro(liga.get("season")) != temporada:
        return None
    estado=jogo.get("status")
    if not isinstance(estado,dict) or estado.get("short")!="FT":
        return None
    s=score.get("fulltime")
    h=times.get("home")
    a=times.get("away")
    if not all(isinstance(z,dict) for z in (s,h,a)):
        return None
    hid=_inteiro(h.get("id"))
    aid=_inteiro(a.get("id"))
    hc=_inteiro(s.get("home"))
    ac=_inteiro(s.get("away"))
    fixture_id=_inteiro(jogo.get("id"))
    if (None in (hid,aid,hc,ac,fixture_id)
            or not fixture_id or not hid or not aid or hid==aid):
        return None
    stamp=jogo.get("date")
    if not isinstance(stamp,str):
        return None
    try:
        instante=datetime.fromisoformat(stamp.replace("Z","+00:00"))
        if instante.utcoffset() is None or instante >= agora:
            return None
    except (ValueError,TypeError,OverflowError):
        return None
    return fixture_id,hid,aid


def relatorio_historicos_api_football(agora=None,sessao=None):
    """No máximo 5 pedidos com quota; recusa se não houver 5 disponíveis."""
    linhas=[
        "🧪 API-FOOTBALL — HISTÓRICOS | OWNER SHADOW",
        "🔒 Só leitura, sem previsões, odds, backfills ou alterações V1.2–V1.4.",
    ]
    chave=_config(os.environ.get("API_FOOTBALL_KEY"))
    if not chave:
        return "\n".join(linhas+["🔴 Chave indisponível neste processo."])
    instante=agora or datetime.now(TZ)
    if instante.utcoffset() is None:
        return "\n".join(linhas+["🔴 Data sem fuso horário."])
    instante=instante.astimezone(TZ)
    sessao=sessao or requests.Session()
    status,erro=_pedir(sessao,"/status",chave)
    if erro:
        return "\n".join(linhas+["🔴 /status indisponível: "+erro])
    dados=status.get("response")
    if not isinstance(dados,dict):
        return "\n".join(linhas+["🔴 Estrutura /status inválida."])
    subs=dados.get("subscription")
    quotas=dados.get("requests")
    if not isinstance(subs,dict) or not isinstance(quotas,dict):
        return "\n".join(linhas+["🔴 Dados do plano/quota inválidos."])
    usados=_inteiro(quotas.get("current"))
    limite=_inteiro(quotas.get("limit_day"))
    custo_max=len(LIGAS_AMOSTRA)
    if subs.get("active") is not True:
        return "\n".join(linhas+["⛔ Conta inativa. Sem pedidos de históricos."])
    if usados is None or limite is None or limite-usados<custo_max:
        return "\n".join(linhas+[
            "⛔ Quota insuficiente ou desconhecida para executar o teste completo.",
            f"ℹ️ O teste reserva {custo_max} pedidos; ainda não foi gasto nenhum.",
        ])
    temporada=instante.year
    if str(subs.get("plan") or "").strip().lower()=="free" and temporada>instante.year-2:
        return "\n".join(linhas+[
            "⛔ O plano Free não disponibiliza consulta por época da temporada atual.",
            "ℹ️ O calendário por data funcionou; testar agora /api_football_ontem.",
            "🔒 Não foram feitos pedidos pagos de histórico nesta execução.",
        ])
    linhas.extend([
        f"📅 Época {temporada} | 5 ligas selecionadas, amostra de até 99 jogos por liga",
        f"📊 Quota inicial: {usados}/{limite} | máximo 5 chamadas faturáveis",
        "ℹ️ Apenas resultados anteriores à consulta, com estado FT explícito.",
    ])
    for liga_id,nome in LIGAS_AMOSTRA:
        dados,erro=_pedir(sessao,"/fixtures",chave,{
            "league":liga_id,"season":temporada,"last":99,
        })
        if erro:
            linhas.append(f"⚠️ {nome}: {erro}; cobertura não demonstrada")
            continue
        fixtures=dados.get("response")
        if not isinstance(fixtures,list):
            linhas.append(f"⚠️ {nome}: resposta sem lista de jogos")
            continue
        saida={}
        casa=Counter()
        fora=Counter()
        exclusoes=Counter()
        for item in fixtures:
            if not isinstance(item,dict):
                exclusoes["malformados"]+=1
                continue
            jogo=item.get("fixture") or {}
            estado=jogo.get("status") or {} if isinstance(jogo,dict) else {}
            codigo=estado.get("short") if isinstance(estado,dict) else None
            if codigo in {"AET","PEN"}:
                exclusoes["apos_90"]+=1
                continue
            if codigo!="FT":
                exclusoes["nao_FT"]+=1
                continue
            valido=_placar_fim_regulamentar(item,liga_id,temporada,instante)
            if valido is None:
                exclusoes["FT_incompleto"]+=1
                continue
            id_jogo,hid,aid=valido
            if id_jogo in saida:
                exclusoes["duplicados"]+=1
                continue
            saida[id_jogo]=(hid,aid)
            casa[hid]+=1
            fora[aid]+=1
        equipas=set(casa)|set(fora)
        amostras=sum(1 for tid in equipas
                    if casa[tid]+fora[tid]>=4 and casa[tid]>=3 and fora[tid]>=3)
        linhas.append(
            f"🏆 {nome} (ID {liga_id}): {len(saida)}/{len(fixtures)}"
            f" FT com placar 90' e IDs válidos | equipas com amostra 4+/3+ casa/fora:"
            f" {amostras}/{len(equipas)}"
        )
        if exclusoes:
            linhas.append(
                "   ↳ Excluídos: "+", ".join(
                    f"{chave} {n}" for chave,n in sorted(exclusoes.items())
                )
            )
        if not saida:
            linhas.append(
                "   ⚠️ Sem histórico FT válido nesta época/plano; não utilizar no modelo."
            )
    linhas.extend([
        "⚠️ Este teste NÃO valida todas as ligas nem a forma multicompetição.",
        "⚠️ IDs API-Football e ESPN são sistemas distintos; não misturar.",
        "⏳ Nenhuma previsão foi gerada; integração depende de cobertura validada.",
    ])
    return "\n".join(linhas)
