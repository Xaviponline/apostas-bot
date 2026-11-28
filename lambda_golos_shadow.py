"""Auditoria exploratória de golos usando lambdas congelados antes dos jogos.

Deriva hoje probabilidades Under/Over dos inputs pré-jogo (NÃO eram mercados
pré-registados no ficheiro Lambda v1). Usa apenas finais ESPN independentes,
associados por ID, liga, equipas, kickoff e chave exatos. Sem rede/escrita,
seleção de apostas, ROI, alteração do modelo ou promoção.
"""
from collections import Counter, defaultdict
from datetime import datetime
from math import isfinite
from pathlib import Path
import unicodedata

from estatisticas_espn import EstatisticasESPN
from lambda_cobertura_shadow import _captura_pre_jogo, _indices_independentes, _vetor
from lambda_resultados_shadow import identidade, ler
from lambda_validacao_shadow import INICIO_LOCAL, PORTUGAL

MERCADOS = ("Under 2.5 Golos", "Under 3.5 Golos", "Over 2.5 Golos")
V12_SHRINK = 0.80  # fórmula já congelada da V1.2; não treinar aqui
MIN_LIGA = 10
MAX_LIGAS = 7


def _numero(valor):
    if isinstance(valor, bool):
        return None
    try:
        n = float(valor)
    except (TypeError, ValueError, OverflowError):
        return None
    return n if isfinite(n) else None


def _nome(valor):
    s = unicodedata.normalize("NFKD", str(valor or "")).casefold()
    return " ".join("".join(c for c in s if not unicodedata.combining(c)).split())


def _chave_comercial(liga, eid, timestamp, casa, fora, mercado):
    """Ligação conservadora a snapshots VALUE; nunca associar só por nomes."""
    ts = _numero(timestamp)
    try:
        eid = int(eid)
    except (ValueError, TypeError, OverflowError):
        return None
    if eid <= 0 or ts is None or not liga or not casa or not fora or mercado not in MERCADOS:
        return None
    return (str(liga), eid, ts, _nome(casa), _nome(fora), mercado)


def _coorte_value(registo):
    """Usa exclusivamente os índices oficiais já fixados; não reclassifica."""
    if registo is None:
        return set(), None
    metricas = registo.metricas_v13_comercial()
    originais = registo.dados.get("previsoes", [])
    chaves = set()
    for item in metricas.get("coorte", []):
        try:
            indice = int(item["snapshot"])
            if not 1 <= indice <= len(originais):
                continue
            p = originais[indice - 1]
            d = p.get("diagnostico_modelo")
            d = d if isinstance(d, dict) else {}
            chave = _chave_comercial(
                d.get("liga_codigo"), p.get("event_id"), p.get("timestamp_jogo"),
                p.get("casa"), p.get("fora"), p.get("mercado"),
            )
            if chave is not None:
                chaves.add(chave)
        except (KeyError, ValueError, TypeError, IndexError, OverflowError):
            continue
    return chaves, len(metricas.get("coorte", []))


def _probabilidades_congeladas(reg):
    """Reproduz Poisson 1X2 guardado antes de derivar mercados de golos."""
    casa = _numero(reg.get("lambda_casa"))
    fora = _numero(reg.get("lambda_fora"))
    if casa is None or fora is None or not (0 < casa <= 10 and 0 < fora <= 10):
        return None
    brutas = EstatisticasESPN._probabilidades(casa, fora)
    if not brutas:
        return None
    originais = reg["original_1x2"]
    for mercado in ("Vitória Casa", "Empate", "Vitória Fora"):
        guardado = _numero(originais.get(mercado))
        if guardado is None or abs(brutas[mercado] - guardado) > 0.0001:
            return None
    ajustadas = {
        nome: max(0.01, min(0.99, 0.5 + V12_SHRINK * (brutas[nome] - 0.5)))
        for nome in MERCADOS
    }
    return casa + fora, brutas, ajustadas


def _resumo(rows, mercado):
    n = len(rows)
    previsto = sum(r["ajustado"][mercado] for r in rows) / n
    real = sum(r["y"][mercado] for r in rows) / n
    brier = sum((r["ajustado"][mercado] - r["y"][mercado]) ** 2 for r in rows) / n
    brier_bruto = sum((r["bruto"][mercado] - r["y"][mercado]) ** 2 for r in rows) / n
    return (n, previsto, real, (real - previsto), brier, brier_bruto)


def _pct(valor):
    return f"{100 * valor:.1f}".replace(".", ",")


def _f(valor, casas=2):
    return f"{valor:.{casas}f}".replace(".", ",")


def relatorio_lambda_golos(caminho_snapshots, registo=None):
    """Avaliação só de leitura, emparelhada por final ESPN de identidade exata."""
    caminho = Path(caminho_snapshots)
    linhas = [
        "⚽ LAMBDA GOLOS — V1.4 SHADOW | AUDITORIA",
        "🔒 Apenas leitura; zero HTTP, zero escrita; V1.2 e V1.3 intactas.",
        "🔐 Corte pré-jogo: 28/11/2026 00:00 (Portugal); mesma base do /lambda_validacao.",
        "ℹ️ Under/Over DERIVADOS agora de lambdas pré-jogo; NÃO foram picks de golos pré-registadas.",
    ]
    if not caminho.is_file():
        return "\n".join(linhas + ["📭 Ficheiro Lambda ainda não disponível."])

    finais, conflitos = _indices_independentes(
        caminho.with_name("lambda_prospectivo_resultados.jsonl")
    )
    chaves_value, total_coorte = _coorte_value(registo)
    vistos = set()
    cont = Counter()
    rows = []
    for reg in ler(caminho):
        if reg.get("versao") != 1 or not _vetor(reg):
            cont["vetor_invalido"] += 1
            continue
        try:
            ident = identidade(reg["jogo"], reg["liga_codigo"])
            chave = reg["chave"]
            if ident is None or not isinstance(chave, str) or not chave:
                cont["identidade_invalida"] += 1
                continue
            instante = datetime.fromisoformat(
                str(reg["capturado_em_utc"]).replace("Z", "+00:00")
            )
            if instante.tzinfo is None or instante.utcoffset() is None:
                cont["captura_invalida"] += 1
                continue
            inicio = datetime.fromtimestamp(ident[-1], PORTUGAL)
            if instante < INICIO_LOCAL or inicio < INICIO_LOCAL:
                cont["anterior_corte"] += 1
                continue
            par = (chave, ident)
            if par in vistos:
                cont["duplicado"] += 1
                continue
            vistos.add(par)
            if not _captura_pre_jogo(reg, ident):
                cont["captura_tardia"] += 1
                continue
            prob = _probabilidades_congeladas(reg)
            if prob is None:
                cont["lambda_ou_poisson_divergente"] += 1
                continue
            cont["prejogo_valido"] += 1
            if par in conflitos:
                cont["final_conflitante"] += 1
                continue
            if par not in finais:
                cont["sem_final_espn"] += 1
                continue
            gc, gf = finais[par]
            if type(gc) is not int or type(gf) is not int or min(gc, gf) < 0:
                cont["final_invalido"] += 1
                continue
            t = gc + gf
            liga = str(reg["liga_codigo"])
            jogo = reg["jogo"]
            value = set()
            for mercado in MERCADOS:
                vch = _chave_comercial(liga, ident[1], ident[-1],
                                       jogo.get("casa"), jogo.get("fora"), mercado)
                if vch in chaves_value:
                    value.add(mercado)
            rows.append({
                "liga": liga,
                "dia": inicio.date().isoformat(),
                "lambda_total": prob[0],
                "golos_reais": t,
                "bruto": prob[1],
                "ajustado": prob[2],
                "y": {
                    "Under 2.5 Golos": int(t <= 2),
                    "Under 3.5 Golos": int(t <= 3),
                    "Over 2.5 Golos": int(t >= 3),
                },
                "value": value,
            })
        except (KeyError, ValueError, TypeError, OverflowError):
            cont["registo_invalido"] += 1

    n = len(rows)
    linhas.extend([
        f"📚 Previsões pré-jogo válidas: {cont['prejogo_valido']} | finais ESPN exatos: {n} | sem final: {cont['sem_final_espn']}",
        f"📅 Dias com resultados: {len({r['dia'] for r in rows})}"
        f" | competições com resultados: {len({r['liga'] for r in rows})}",
    ])
    anomalias = [(k, v) for k, v in sorted(cont.items())
                 if k not in {"prejogo_valido", "sem_final_espn"} and v]
    if anomalias:
        linhas.append("⚠️ Excluídos: " + "; ".join(f"{k}={v}" for k, v in anomalias))
    if not n:
        linhas.extend([
            "⏳ Ainda sem resultados ESPN independentes; não calcular acertos, Brier nem gaps.",
            f"🔗 Sobreposição VALUE V1.3: 0 pares avaliáveis"
            + (f" | coorte oficial {total_coorte}" if total_coorte is not None else ""),
            "⚠️ Sem apostas/odds neste universo; não estimar ROI ou executabilidade.",
        ])
        return "\n".join(linhas)

    medio_lambda = sum(r["lambda_total"] for r in rows) / n
    medio_real = sum(r["golos_reais"] for r in rows) / n
    linhas.extend([
        "",
        f"⚽ TOTAL DE GOLOS: lambda médio {_f(medio_lambda)}"
        f" | real {_f(medio_real)} | real − previsto {_f(medio_real - medio_lambda, 2)}",
        "",
        "🎯 CALIBRAÇÃO POR MERCADO — mesmos jogos, mercados dependentes",
    ])
    for mercado in MERCADOS:
        _, p, real, gap, brier, brier_bruto = _resumo(rows, mercado)
        linhas.append(
            f"• {mercado}: n={n} | previsto V1.2 {_pct(p)}% | real {_pct(real)}%"
            f" | gap {_f(100 * gap, 1)}pp | Brier {_f(brier, 4)}"
            f" (bruto {_f(brier_bruto, 4)})"
        )

    grupos = defaultdict(list)
    for r in rows:
        grupos[r["liga"]].append(r)
    maiores = sorted(grupos.items(), key=lambda x: (-len(x[1]), x[0]))
    linhas.extend(["", f"🏆 POR COMPETIÇÃO (mínimo {MIN_LIGA} jogos)"])
    mostradas = 0
    for liga, items in maiores:
        if len(items) < MIN_LIGA or mostradas >= MAX_LIGAS:
            continue
        _, p, real, gap, _, _ = _resumo(items, "Under 3.5 Golos")
        total_prev = sum(x["lambda_total"] for x in items) / len(items)
        total_real = sum(x["golos_reais"] for x in items) / len(items)
        linhas.append(
            f"• {liga} n={len(items)}: golos λ {_f(total_prev)} / reais {_f(total_real)}"
            f" | Under 3.5 gap {_f(100 * gap, 1)}pp"
        )
        mostradas += 1
    if not mostradas:
        linhas.append("⚪ Nenhuma competição tem ainda 10 resultados válidos.")
    if len(maiores) > mostradas:
        linhas.append(f"ℹ️ Outras competições sem detalhe: {len(maiores) - mostradas}.")

    coincidencias = {m: [r for r in rows if m in r["value"]] for m in MERCADOS}
    n_value = sum(len(v) for v in coincidencias.values())
    linhas.extend([
        "",
        f"🔗 CRUZAMENTO COM VALUE V1.3: {n_value} pares jogo×mercado com ligação exata"
        + (f" | coorte oficial {total_coorte}" if total_coorte is not None else ""),
    ])
    if n_value:
        for mercado, items in coincidencias.items():
            if not items:
                continue
            _, p, real, gap, _, _ = _resumo(items, mercado)
            linhas.append(f"• {mercado} VALUE n={len(items)}: previsto {_pct(p)}%"
                          f" | real {_pct(real)}% | gap {_f(100 * gap, 1)}pp")
    else:
        linhas.append("⚪ Sem sobreposição verificável. Não comparar universos diferentes.")
    linhas.extend([
        "⚠️ Derivação exploratória pós-captura; sem validação prospetiva pré-registada destes mercados.",
        "⚠️ Sem odds nem ROI; métricas de acerto não provam valor comercial.",
        "🔒 Sem novos filtros, apostas, alterações de coorte, CLV ou gate.",
    ])
    return "\n".join(linhas)
