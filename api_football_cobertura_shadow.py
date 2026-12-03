"""Read-only, bounded API-Football retrospective coverage audit by calendar date.

An explicit OWNER Telegram command makes N requests (7/14/30) at most.
Neither fixture identities nor any provider scores are ingested into V1.
It does not write files, request odds, or schedule itself.
"""
from collections import Counter, defaultdict
from datetime import datetime, timedelta
import os

import requests

from api_football_historicos_shadow import _placar_fim_regulamentar, LIGAS_AMOSTRA
from fonte_api_football_shadow import _pedir, _config, _inteiro, TZ

PERIODOS=(7,14,30)
RESERVA_QUOTA=15


def _dia_aceite(item, esperado, agora):
    """Time zone integrity and strict FT/90 minute suitability."""
    if not isinstance(item,dict):
        return None
    liga=item.get("league")
    fixture=item.get("fixture")
    if not isinstance(liga,dict) or not isinstance(fixture,dict):
        return None
    liga_id=_inteiro(liga.get("id"))
    season=_inteiro(liga.get("season"))
    if liga_id is None or season is None:
        return None
    valido=_placar_fim_regulamentar(item,liga_id,season,agora)
    if valido is None:
        return None
    dt=fixture.get("date")
    if not isinstance(dt,str):
        return None
    try:
        hora=datetime.fromisoformat(dt.replace("Z","+00:00"))
        if hora.utcoffset() is None or hora.astimezone(TZ).date().isoformat()!=esperado:
            return None
    except (ValueError,TypeError,OverflowError):
        return None
    return (liga_id,season,*valido)


def relatorio_api_football_cobertura(dias=14,agora=None,sessao=None):
    """No more than one fixtures request per date, with failure stop and quota reserve."""
    linhas=[
        "📚 API-FOOTBALL — COBERTURA HISTÓRICA POR DATAS | OWNER SHADOW",
        "🔒 Leitura isolada; não altera modelos, odds, IDs ESPN ou snapshots.",
    ]
    if type(dias) is not int or dias not in PERIODOS:
        return "\n".join(linhas+[
            "⚠️ Período inválido. Escolhe /api_football_cobertura 7, 14 ou 30.",
            "ℹ️ Um pedido por dia consultado, apenas por iniciativa do OWNER.",
        ])
    chave=_config(os.environ.get("API_FOOTBALL_KEY"))
    if chave is None:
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
        return "\n".join(linhas+["🔴 /status sem estrutura válida."])
    sub=dados.get("subscription")
    req=dados.get("requests")
    if not isinstance(sub,dict) or not isinstance(req,dict):
        return "\n".join(linhas+["🔴 Plano/quota indisponíveis."])
    usados=_inteiro(req.get("current"))
    limite=_inteiro(req.get("limit_day"))
    if sub.get("active") is not True:
        return "\n".join(linhas+["⛔ Conta inativa. Sem pedidos de calendário."])
    if usados is None or limite is None or limite-usados<dias+RESERVA_QUOTA:
        return "\n".join(linhas+[
            f"⛔ Reserva de quota: requer {dias} pedidos + {RESERVA_QUOTA} de margem.",
            f"ℹ️ Pedidos usados/limite: {usados if usados is not None else '?'}/"
            f"{limite if limite is not None else '?'}; nenhum histórico consultado.",
        ])

    # Ler primeiro os dias recentes: planos gratuitos podem bloquear datas
    # antigas. A ordenação de consulta nunca alimenta os modelos nem causa
    # lookahead: esta auditoria é apenas retrospetiva e não guarda dados.
    datas=[(instante.date()-timedelta(days=n)).isoformat() for n in range(1,dias+1)]
    ids=set()
    liga_jogos=defaultdict(list)
    totais=Counter()
    excluidos=Counter()
    erros=[]
    datas_lidas=[]
    linhas.extend([
        f"📅 Período solicitado: {datas[-1]} a {datas[0]} ({dias} dias anteriores)",
        f"📊 Quota inicial: {usados}/{limite}; máximo {dias} pedidos + /status gratuito",
        f"🛟 Reserva protegida: {RESERVA_QUOTA} pedidos",
    ])
    ids_prioritarios={lid for lid,_ in LIGAS_AMOSTRA}
    for data in datas:
        payload,erro=_pedir(sessao,"/fixtures",chave,{"date":data})
        totais["pedidos"]+=1
        if erro:
            erros.append(f"{data}: {erro}")
            # Stop after the first error: no retry loops that could waste quota.
            break
        jogos=payload.get("response")
        if not isinstance(jogos,list):
            erros.append(f"{data}: resposta de jogos inválida")
            break
        totais["dias_lidos"]+=1
        datas_lidas.append(data)
        totais["recebidos"]+=len(jogos)
        for item in jogos:
            if not isinstance(item,dict):
                excluidos["malformados"]+=1
                continue
            fixture=item.get("fixture") or {}
            estado=fixture.get("status") or {} if isinstance(fixture,dict) else {}
            codigo=estado.get("short") if isinstance(estado,dict) else None
            if codigo in {"AET","PEN"}:
                excluidos["extra/penaltis"]+=1
                continue
            if codigo!="FT":
                excluidos["não_FT"]+=1
                continue
            m=_dia_aceite(item,data,instante)
            if m is None:
                excluidos["FT_incompleto_ou_data"]+=1
                continue
            liga_id,season,fid,hid,aid=m
            if fid in ids:
                excluidos["duplicados"]+=1
                continue
            ids.add(fid)
            totais["FT_validos"]+=1
            if liga_id in ids_prioritarios and season==instante.year:
                liga_jogos[liga_id].append((fid,hid,aid))
                totais["FT_prioritarios"]+=1
    linhas.extend([
        f"📡 Dias consultados: {totais['dias_lidos']}/{dias} | pedidos gastos nesta ronda: até {totais['pedidos']}",
        f"⚽ Jogos recebidos: {totais['recebidos']} | FT completos e únicos: {totais['FT_validos']}",
        f"🎯 FT válidos nas 5 ligas prioritárias/época {instante.year}: {totais['FT_prioritarios']}",
        "🏆 Amostra por competição (apenas datas consultadas):",
    ])
    for lid,nome in LIGAS_AMOSTRA:
        jogos=liga_jogos[lid]
        casa=Counter()
        fora=Counter()
        for fid,hid,aid in jogos:
            casa[hid]+=1
            fora[aid]+=1
        equipas=set(casa)|set(fora)
        # Motor ESPN: >=4 por equipa; com 3+ jogos no local usa a forma local.
        elegiveis_home=sum(
            1 for tid in equipas if casa[tid]+fora[tid]>=4 and casa[tid]>=3
        )
        elegiveis_away=sum(
            1 for tid in equipas if casa[tid]+fora[tid]>=4 and fora[tid]>=3
        )
        linhas.append(
            f"• {nome}: {len(jogos)} FT | {len(equipas)} equipas |"
            f" casa 4+/3+: {elegiveis_home} | fora 4+/3+: {elegiveis_away}"
        )
    if excluidos:
        linhas.append(
            "🚫 Excluídos: "+", ".join(f"{k} {v}" for k,v in sorted(excluidos.items()))
        )
    if datas_lidas:
        linhas.append(
            f"🗓️ Datas efetivamente lidas: {min(datas_lidas)} a {max(datas_lidas)}"
        )
    if erros:
        linhas.append("⚠️ Leitura interrompida: "+erros[0])
    if totais["dias_lidos"]<dias:
        linhas.append("⛔ Amostra incompleta; não inferir cobertura de dias não lidos.")
    elif totais["FT_prioritarios"]<=0:
        linhas.append("⚠️ Sem amostra nas ligas alvo; integração por validar.")
    else:
        linhas.append(
            "✅ Histórico recente acessível por datas; cobertura da forma/local"
            " deve ser julgada por liga antes de qualquer integração."
        )
    linhas.extend([
        "ℹ️ Contagem não prova odds, correspondência ESPN, nem precisão do modelo.",
        "🔒 Nenhum dado gravado, nenhuma previsão ou alteração de produção.",
    ])
    return "\n".join(linhas)
