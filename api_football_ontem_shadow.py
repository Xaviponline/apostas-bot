"""Diagnóstico OWNER: pode o plano Free ler resultados da véspera por data?

Apenas /status e, se quota disponível, um GET /fixtures?date=AAAA-MM-DD.
Não há agendador, armazenamento, previsões, cache ou substituição da ESPN.
"""
from collections import Counter
from datetime import datetime, timedelta
import os

import requests

from api_football_historicos_shadow import _placar_fim_regulamentar, LIGAS_AMOSTRA
from fonte_api_football_shadow import _pedir, _config, _inteiro, TZ


def relatorio_api_football_ontem(agora=None, sessao=None):
    linhas=[
        "📆 API-FOOTBALL — HISTÓRICOS POR DATA | OWNER SHADOW",
        "🔒 Apenas leitura; zero alteração de modelos, IDs, odds e snapshots.",
    ]
    chave=_config(os.environ.get("API_FOOTBALL_KEY"))
    if not chave:
        return "\n".join(linhas+["🔴 Chave indisponível neste processo."])
    instante=agora or datetime.now(TZ)
    if instante.utcoffset() is None:
        return "\n".join(linhas+["🔴 Data sem fuso horário."])
    instante=instante.astimezone(TZ)
    dia=(instante.date()-timedelta(days=1)).isoformat()
    sessao=sessao or requests.Session()
    status,erro=_pedir(sessao,"/status",chave)
    if erro:
        return "\n".join(linhas+["🔴 /status indisponível: "+erro])
    dados=status.get("response")
    if not isinstance(dados,dict):
        return "\n".join(linhas+["🔴 /status inválido."])
    sub=dados.get("subscription")
    req=dados.get("requests")
    if not isinstance(sub,dict) or not isinstance(req,dict):
        return "\n".join(linhas+["🔴 Estrutura de quota inválida."])
    usados=_inteiro(req.get("current"))
    limite=_inteiro(req.get("limit_day"))
    if sub.get("active") is not True:
        return "\n".join(linhas+["⛔ Conta inativa. Consulta da véspera não feita."])
    if usados is None or limite is None or usados>=limite:
        return "\n".join(linhas+["⛔ Quota indisponível/esgotada. Consulta da véspera não feita."])
    linhas.append(f"📅 Dia solicitado: {dia} | 1 pedido da quota")
    linhas.append(f"📊 Quota antes do pedido: {usados}/{limite}")
    payload,erro=_pedir(sessao,"/fixtures",chave,{"date":dia})
    if erro:
        return "\n".join(linhas+[
            "🔴 Histórico por data indisponível: "+erro,
            "ℹ️ O calendário de hoje funcionar não prova acesso a datas anteriores.",
            "🔒 Nenhum dado foi guardado.",
        ])
    partidas=payload.get("response")
    if not isinstance(partidas,list):
        return "\n".join(linhas+["🔴 Resposta sem lista de jogos; não utilizada."])
    validos={}
    ligas=set()
    prioridade=Counter()
    estados=Counter()
    exemplos=[]
    prioritarias={codigo:nome for codigo,nome in LIGAS_AMOSTRA}
    fora_data=0
    for p in partidas:
        if not isinstance(p,dict):
            estados["malformados"]+=1
            continue
        liga=p.get("league")
        jogo=p.get("fixture")
        if not isinstance(liga,dict) or not isinstance(jogo,dict):
            estados["malformados"]+=1
            continue
        liga_id=_inteiro(liga.get("id"))
        temporada=_inteiro(liga.get("season"))
        codigo=(jogo.get("status") or {}).get("short") if isinstance(jogo.get("status"),dict) else None
        if liga_id is not None:
            ligas.add(liga_id)
        if codigo in ("AET","PEN"):
            estados["extra/penaltis"]+=1
            continue
        if codigo != "FT":
            estados["nao_FT"]+=1
            continue
        if liga_id is None or temporada is None:
            estados["sem_liga/epoca"]+=1
            continue
        m=_placar_fim_regulamentar(p, liga_id, temporada, instante)
        if m is None:
            estados["FT_incompleto"]+=1
            continue
        fid,_,_=m
        # A API tem um filtro calendarial, mas a data local do evento também
        # tem de corresponder à data consultada, sem aceitar eventos do futuro.
        try:
            dt=datetime.fromisoformat(jogo["date"].replace("Z","+00:00")).astimezone(TZ)
            if dt.date().isoformat()!=dia:
                fora_data+=1
                continue
        except (ValueError,TypeError,KeyError,AttributeError,OverflowError):
            estados["FT_data_invalida"]+=1
            continue
        if fid in validos:
            estados["duplicados"]+=1
            continue
        validos[fid]=p
        if liga_id in prioritarias:
            prioridade[liga_id]+=1
        if len(exemplos)<3:
            times=p.get("teams") or {}
            home=times.get("home") if isinstance(times,dict) else {}
            away=times.get("away") if isinstance(times,dict) else {}
            h=str(home.get("name") or "")[:37] if isinstance(home,dict) else ""
            a=str(away.get("name") or "")[:37] if isinstance(away,dict) else ""
            if h and a:
                exemplos.append(f"• {h} vs {a}")
    linhas.extend([
        f"✅ Jogos devolvidos: {len(partidas)} | ligas com ID: {len(ligas)}",
        f"🎯 Jogos FT com placar e IDs verificados: {len(validos)}",
        f"🚫 FT excluídos por data local diferente: {fora_data}",
        "🏆 Ligas prioritárias com FT nesta data:",
    ])
    for codigo,nome in LIGAS_AMOSTRA:
        linhas.append(f"• {nome}: {prioridade[codigo]}")
    if estados:
        linhas.append("⚠️ Outros estados/exclusões: "+", ".join(
            f"{k} {v}" for k,v in sorted(estados.items())
        ))
    if exemplos:
        linhas.append("📌 Exemplos de jogos históricos FT:")
        linhas.extend(exemplos)
    if validos:
        linhas.append(
            "✅ Há acesso por data a resultados anteriores. É necessário validar"
            " vários dias e amostras ANTES de usar no modelo."
        )
    else:
        linhas.append(
            "⚠️ Nenhum resultado histórico regulamentar validado nesta data;"
            " ainda não há prova de cobertura suficiente."
        )
    linhas.append("🔒 Sem gravação, previsões ou integração automática.")
    return "\n".join(linhas)
