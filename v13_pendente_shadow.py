"""Diagnóstico da entrada pendente da coorte fixa V1.3, sem liquidar.

A opção 'verificar' consulta só a ESPN pública (máx. 2 competições/datas),
mas NUNCA altera snapshots, resultados, odds, CLV, coorte ou regras do gate.
"""
from datetime import datetime, timezone
from math import isfinite
from pathlib import Path
import re
from zoneinfo import ZoneInfo

from estatisticas_espn import EstatisticasESPN

PORTUGAL = ZoneInfo("Europe/Lisbon")
LIGA_SEGURA = re.compile(r"^[A-Za-z0-9._]+$")
DATA_SEGURA = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MAX_CONSULTAS = 2


def _numero(valor):
    if isinstance(valor, bool):
        return None
    try:
        n = float(valor)
    except (TypeError, ValueError, OverflowError):
        return None
    return n if isfinite(n) else None


def _texto(valor, limite=95):
    return str(valor or "?").replace("\n", " ").replace("\r", " ")[:limite]


def _jogo(p, entrada):
    """Metadados estritamente do snapshot oficial, não reconstruídos."""
    ts = _numero(p.get("timestamp_jogo"))
    hora = "sem timestamp"
    try:
        if ts is not None and 0 < ts < 4102444800:
            hora = datetime.fromtimestamp(ts, PORTUGAL).strftime("%d/%m/%Y %H:%M")
    except (ValueError, OverflowError, OSError):
        ts = None
    diag = p.get("diagnostico_modelo")
    diag = diag if isinstance(diag, dict) else {}
    liga = str(diag.get("liga_codigo") or "").strip()
    if not liga:
        nome_liga = str(p.get("liga") or "").strip().casefold()
        liga = EstatisticasESPN.LIGAS.get(nome_liga, "")
    if liga and not LIGA_SEGURA.fullmatch(liga):
        liga = ""
    evento = p.get("event_id")
    try:
        evento = int(evento)
        if evento <= 0:
            evento = None
    except (TypeError, ValueError, OverflowError):
        evento = None
    data = str(p.get("data_jogo") or "")
    if not DATA_SEGURA.fullmatch(data):
        data = ""
    return {"ts": ts, "hora": hora, "liga": liga,
            "evento": evento, "data": data, "entrada": entrada}


def _verificar_espn(info, sessao):
    """Uma GET, apenas consulta. Sem inferir resultado por equipa/odd."""
    if not info["liga"]:
        return "⚠️ Liga ESPN não guardada/identificável; não consultar por aproximação."
    if not info["data"] or info["evento"] is None:
        return "⚠️ Falta data ISO ou ID do evento; não consultar por aproximação."
    try:
        resposta = sessao.get(
            f"{EstatisticasESPN.BASE}/{info['liga']}/scoreboard",
            params={"dates": info["data"].replace("-", ""), "limit": 500},
            timeout=(5, 25),
        )
        resposta.raise_for_status()
        dados = resposta.json()
        eventos = dados.get("events") if isinstance(dados, dict) else None
        if not isinstance(eventos, list):
            return "⚠️ ESPN devolveu um formato sem lista de jogos; não inferir resultado."
        encontrados = [
            e for e in eventos
            if isinstance(e, dict) and str(e.get("id")) == str(info["evento"])
        ]
        if len(encontrados) != 1:
            return (f"⚠️ ID {info['evento']} na ESPN: {len(encontrados)} correspondências "
                    "nesta data/liga. Não inferir resultado nem efetuar liquidação.")
        evento = encontrados[0]
        st = ((evento.get("status") or {}).get("type") or {})
        nome, estado = _texto(st.get("name"), 50), _texto(st.get("state"), 20)
        terminou = st.get("completed") is True
        linha = f"🌐 ESPN ID exato: {nome} | state={estado} | completed={terminou}"
        normalizado = EstatisticasESPN._normalizar_resultado(evento, info["liga"])
        if normalizado is None:
            return linha + "\n⚠️ Evento não normalizado; sem resultado fiável para este diagnóstico."
        hora_espn = _numero(normalizado.get("timestamp"))
        ts_original = info["ts"]
        if ts_original is None or hora_espn is None or abs(hora_espn - ts_original) >= 1:
            return linha + "\n⚠️ Hora de início ESPN diferente da do snapshot; NÃO associar placar."
        if normalizado.get("final_regulamentar_shadow") is not True:
            return linha + "\n⏳ Sem final regulamentar ESPN confirmado; não liquidar."
        placar = f"{normalizado['golos_casa']}-{normalizado['golos_fora']}"
        equipas = _texto(normalizado.get("casa"), 50) + " vs " + _texto(normalizado.get("fora"), 50)
        return (linha + f"\n✅ Placar regulamentar ESPN: {placar} | {equipas}"
                "\n⚠️ ID e kickoff coincidem; conferir também os clubes. "
                "Consulta informativa, NÃO é liquidação oficial.")
    except (OSError, RuntimeError, TypeError, ValueError, KeyError, OverflowError) as exc:
        return f"⚠️ Consulta ESPN indisponível ({type(exc).__name__}); sem alterações."


def relatorio_v13_pendente(previsoes, argumento="", sessao=None):
    """Consulta estado dos pendentes da coorte fixa; resultado imutável."""
    arg = str(argumento or "").strip().casefold()
    if arg not in ("", "verificar"):
        return "Formato: /v13_pendente [verificar]"
    verificacao = arg == "verificar"
    m = previsoes.metricas_v13_comercial()
    linhas = [
        "🔎 V1.3 COORTE FIXA — ENTRADA(S) PENDENTE(S)",
        "🔒 Diagnóstico de leitura: sem liquidação, reclassificação, odds ou gate.",
        f"💼 Coorte {m['coorte_tamanho']}/{m['alvo']} | liquidadas {m['liquidadas']}"
        f" | pendentes {m['pendentes']}",
    ]
    pendentes = [item for item in m["coorte"]
                 if item.get("resultado_binario") not in (0, 1)]
    if not pendentes:
        return "\n".join(linhas + [
            "✅ Nenhuma entrada pendente. Confirmar gate em /v13_comercial."
        ])
    consultar = 0
    for item in pendentes:
        try:
            indice = int(item["snapshot"])
            previsao = previsoes.dados["previsoes"][indice-1]
            if indice < 1 or not isinstance(previsao, dict):
                raise ValueError("Snapshot inválido")
        except (IndexError, ValueError, TypeError, KeyError):
            linhas.append("⚠️ Não foi possível associar um índice de snapshot oficial.")
            continue
        info = _jogo(previsao, item)
        entrada = _numero(item.get("odd_entrada"))
        entrada_txt = f"{entrada:.2f}".replace(".", ",") if entrada is not None else "?"
        linhas.extend([
            "",
            f"🎯 Snapshot #{indice} | ESPN event_id {info['evento'] or '—'}",
            f"⚽ {_texto(previsao.get('casa'))} vs {_texto(previsao.get('fora'))}",
            f"🏆 {_texto(previsao.get('liga'))} | código ESPN {info['liga'] or 'ausente'}",
            f"📅 Jogo: {info['hora']} (Portugal) | data original {info['data'] or 'ausente'}",
            f"🎲 {_texto(previsao.get('mercado'))} | odd VALUE inicial @{entrada_txt}",
            f"🧾 Estado do histórico: {_texto(previsao.get('estado'))}"
            f" | resultado_binario={previsao.get('resultado_binario')!r}",
        ])
        if verificacao:
            if consultar >= MAX_CONSULTAS:
                linhas.append("⏸️ Limite de 2 verificações ESPN atingido.")
                continue
            if not info["liga"] or not info["data"] or not info["evento"]:
                linhas.append("⚠️ Falta liga/data/ID seguro para verificação ESPN.")
                continue
            if sessao is None:
                import requests
                sessao = requests.Session()
            consultar += 1
            linhas.append(_verificar_espn(info, sessao))
    linhas.extend([
        "",
        f"🌐 Pedidos ESPN nesta consulta: {consultar} (máx. {MAX_CONSULTAS}).",
        ("ℹ️ Para consultar o estado ESPN sem liquidar: /v13_pendente verificar"
         if not verificacao else
         "ℹ️ Mesmo com final confirmado na ESPN, esta consulta NÃO altera o registo oficial."),
        "🔒 Sem recalcular a coorte, CLV, ROI, snapshots ou critérios de promoção.",
    ])
    return "\n".join(linhas)
