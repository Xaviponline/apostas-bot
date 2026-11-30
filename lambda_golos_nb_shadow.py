"""V1.4 GOLOS: comparador prospetivo de caudas (Poisson vs NB2).

Hipótese fixada ANTES da validação: uma Negative Binomial para o TOTAL
de golos, com dispersão alpha=0.25, pode representar melhor caudas
elevadas do que Poisson. Mantém EXATAMENTE o mesmo lambda total e o mesmo
shrink conservador V1.2 de 0.80. Não ajusta parâmetros a resultados.

São congeladas as duas probabilidades no momento da captura do snapshot
Lambda v1. A avaliação usa apenas finais ESPN independentes, por identidade
completa, capturados a partir de 30/11/2026 09:00 em Portugal. Zero HTTP,
zero escrita na leitura, zero seleção de apostas/odds.
"""
from collections import Counter
from datetime import datetime
from math import isfinite
from pathlib import Path
from zoneinfo import ZoneInfo

from estatisticas_espn import EstatisticasESPN
from lambda_cobertura_shadow import _captura_pre_jogo, _indices_independentes, _vetor
from lambda_resultados_shadow import identidade, ler
from lambda_robustez_shadow import _intervalo_clusters

PT = ZoneInfo("Europe/Lisbon")
INICIO = datetime(2026, 11, 30, 9, 0, tzinfo=PT)
VERSAO = "NB2_TOTAL_ALPHA025_V1"
ALPHA = 0.25
SHRINK_V12 = 0.80
META_JOGOS = 200
META_DIAS = 20
MERCADOS = ("Under 2.5 Golos", "Under 3.5 Golos", "Over 2.5 Golos")
MERCADO_PRIMARIO = "Under 3.5 Golos"


def _num(v):
    if type(v) not in (int, float):
        return None
    numero = float(v)
    return numero if isfinite(numero) else None


def _ajustar(p):
    return max(0.01, min(0.99, 0.50 + SHRINK_V12 * (p - 0.50)))


def _negative_binomial_total(mu):
    """NB2: Var(golos)=mu + alpha*mu²; probabilidade até 2 e até 3 golos.

    Recorrência da PMF estável para apenas k=0..3, sem SciPy.
    """
    r = 1.0 / ALPHA
    p0 = (r / (r + mu)) ** r
    probs = [p0]
    for k in range(1, 4):
        probs.append(probs[-1] * (k - 1 + r) / k * mu / (r + mu))
    u25 = sum(probs[:3])
    u35 = sum(probs)
    return {"Under 2.5 Golos": u25,
            "Under 3.5 Golos": u35,
            "Over 2.5 Golos": 1.0 - u25}


def congelar_comparador(lam_casa, lam_fora, probabilidades):
    """Congela Champion e Challenger APENAS na criação de novo snapshot."""
    lc, lf = _num(lam_casa), _num(lam_fora)
    if lc is None or lf is None or not 0 < lc < 10 or not 0 < lf < 10:
        return None
    if not isinstance(probabilidades, dict):
        return None
    referencia = EstatisticasESPN._probabilidades(lc, lf)
    if not referencia:
        return None
    originais = {}
    for mercado in MERCADOS:
        p = _num(probabilidades.get(mercado))
        if p is None or not 0 < p < 1 or abs(p - referencia[mercado]) > 0.0001:
            return None
        originais[mercado] = _ajustar(p)
    nb = _negative_binomial_total(lc + lf)
    return {
        "versao": VERSAO, "alpha": ALPHA, "lambda_total": lc + lf,
        "poisson": originais,
        "nb": {mercado: _ajustar(nb[mercado]) for mercado in MERCADOS},
    }


def _verificar_congelado(snapshot):
    """Recusa candidatos reconstruídos, adulterados ou sem contrapartida Poisson."""
    bloco = snapshot.get("comparador_golos_v1")
    if not isinstance(bloco, dict) or bloco.get("versao") != VERSAO:
        return None
    if _num(bloco.get("alpha")) != ALPHA:
        return None
    try:
        # Usa lambdas congelados no MESMO registo; não lê resultados aqui.
        analise = EstatisticasESPN._probabilidades(
            float(snapshot["lambda_casa"]), float(snapshot["lambda_fora"])
        )
        if analise is None:
            return None
        # A previsão original 1X2 também tem de corresponder aos lambdas
        # congelados. Nunca aceitar entradas com probabilidades incompatíveis.
        originais = snapshot.get("original_1x2")
        if not isinstance(originais, dict):
            return None
        for mercado in ("Vitória Casa", "Empate", "Vitória Fora"):
            p1 = _num(originais.get(mercado))
            if p1 is None or abs(p1 - analise[mercado]) > 0.0001:
                return None
        expected = congelar_comparador(
            snapshot["lambda_casa"], snapshot["lambda_fora"], analise
        )
        total = _num(bloco.get("lambda_total"))
        if expected is None or total is None or abs(total - expected["lambda_total"]) > 1e-9:
            return None
        base, cand = bloco["poisson"], bloco["nb"]
        if not isinstance(base, dict) or not isinstance(cand, dict):
            return None
        p, q = {}, {}
        for mercado in MERCADOS:
            a, b = _num(base.get(mercado)), _num(cand.get(mercado))
            if (a is None or b is None or not 0 < a < 1 or not 0 < b < 1
                    or abs(a - expected["poisson"][mercado]) > 1e-8
                    or abs(b - expected["nb"][mercado]) > 1e-8):
                return None
            p[mercado], q[mercado] = a, b
        if abs(p["Under 2.5 Golos"] + p["Over 2.5 Golos"] - 1) > 1e-8:
            return None
        if abs(q["Under 2.5 Golos"] + q["Over 2.5 Golos"] - 1) > 1e-8:
            return None
        return p, q
    except (ValueError, KeyError, TypeError, OverflowError, ZeroDivisionError):
        return None


def _amostra(caminho):
    finais, conflitos = _indices_independentes(
        Path(caminho).with_name("lambda_prospectivo_resultados.jsonl")
    )
    vistos = set()
    cont = Counter()
    jogos = []
    for reg in ler(caminho):
        if reg.get("versao") != 1 or not _vetor(reg):
            cont["snapshot_invalido"] += 1
            continue
        try:
            k = identidade(reg["jogo"], reg["liga_codigo"])
            chave = reg["chave"]
            captura = datetime.fromisoformat(
                str(reg["capturado_em_utc"]).replace("Z", "+00:00")
            )
            if (k is None or not isinstance(chave, str) or not chave
                    or captura.tzinfo is None or captura.utcoffset() is None):
                cont["identidade_invalida"] += 1
                continue
            inicio = datetime.fromtimestamp(k[-1], PT)
            if inicio < INICIO or captura < INICIO:
                cont["anterior_corte"] += 1
                continue
            par = (chave, k)
            if par in vistos:
                cont["duplicado"] += 1
                continue
            vistos.add(par)
            if not _captura_pre_jogo(reg, k):
                cont["captura_tardia"] += 1
                continue
            probs = _verificar_congelado(reg)
            if probs is None:
                cont["sem_candidato_original_valido"] += 1
                continue
            cont["prejogo_congelado"] += 1
            if par in conflitos:
                cont["final_espn_conflitante"] += 1
                continue
            if par not in finais:
                cont["sem_final_espn"] += 1
                continue
            gc, gf = finais[par]
            if type(gc) is not int or type(gf) is not int or min(gc, gf) < 0:
                cont["final_invalido"] += 1
                continue
            p, q = probs
            dia = inicio.date().isoformat()
            golos = gc + gf
            y = {"Under 2.5 Golos": int(golos <= 2),
                 "Under 3.5 Golos": int(golos <= 3),
                 "Over 2.5 Golos": int(golos >= 3)}
            briers = {m: ((p[m] - y[m]) ** 2, (q[m] - y[m]) ** 2) for m in MERCADOS}
            jogos.append({
                "dia": dia, "liga": str(reg["liga_codigo"]),
                "golos": golos, "lambda_total": float(reg["lambda_casa"]) + float(reg["lambda_fora"]),
                "p": p, "q": q, "y": y, "brier": briers,
                "delta": briers[MERCADO_PRIMARIO][1] - briers[MERCADO_PRIMARIO][0],
            })
        except (KeyError, ValueError, TypeError, OverflowError, OSError):
            cont["snapshot_invalido"] += 1
    return jogos, cont


def relatorio_lambda_golos_nb(caminho_snapshots):
    """Resultados prospectivos emparelhados (não ROI), para OWNER."""
    linhas = [
        "🧪 V1.4 GOLOS — POISSON VS NB2 | SHADOW",
        "🔒 Challenger alpha=0,25 congelado pré-jogo. Zero APIs, escrita ou apostas.",
        "🔐 Início emendado: 30/11/2026 09:00 (Portugal). Registos anteriores excluídos.",
        "ℹ️ Aditamento pré-resultados solicitado pelo OWNER antes das 09:00 de 30/11.",
        "🎯 Primário: Brier Under 3.5. Secundários: Under 2.5 / Over 2.5.",
        "⚠️ A hipótese da dispersão não foi demonstrada; α não será ajustado a estes jogos.",
    ]
    caminho = Path(caminho_snapshots)
    if not caminho.is_file():
        return "\n".join(linhas + ["📭 Ainda sem snapshots Lambda."])
    jogos, cont = _amostra(caminho)
    n = len(jogos)
    dias = len({j["dia"] for j in jogos})
    linhas.extend([
        f"📚 Previsões novas válidas pré-jogo: {cont['prejogo_congelado']}"
        f" | com final ESPN exato: {n} | sem final: {cont['sem_final_espn']}",
        f"📅 Dias com final: {dias}/{META_DIAS} | jogos: {n}/{META_JOGOS}",
    ])
    problemas = [(k, v) for k, v in sorted(cont.items())
                 if k not in ("prejogo_congelado", "sem_final_espn", "anterior_corte") and v]
    if problemas:
        linhas.append("⚠️ Excluídos: " + "; ".join(f"{k}:{v}" for k, v in problemas))
    if n:
        media_lam = sum(j["lambda_total"] for j in jogos) / n
        media_real = sum(j["golos"] for j in jogos) / n
        linhas.append(f"⚽ Golos totais: λ médio {media_lam:.2f} | reais {media_real:.2f}")
        for m in MERCADOS:
            a = sum(j["brier"][m][0] for j in jogos) / n
            b = sum(j["brier"][m][1] for j in jogos) / n
            prev_a = sum(j["p"][m] for j in jogos) / n
            prev_b = sum(j["q"][m] for j in jogos) / n
            taxa = sum(j["y"][m] for j in jogos) / n
            linhas.append(
                f"• {m}: n={n} | Brier Poisson {a:.4f} / NB2 {b:.4f}"
                f" | Δ {b-a:+.4f} | previsto {prev_a*100:.1f}%/{prev_b*100:.1f}%"
                f" | real {taxa*100:.1f}%"
            )
        melhor = sum(j["delta"] < -1e-12 for j in jogos)
        pior = sum(j["delta"] > 1e-12 for j in jogos)
        linhas.append(f"⚖️ Under 3.5: NB2 melhor {melhor} | pior {pior} | igual {n-melhor-pior}")
    else:
        linhas.append("⏳ Ainda não há resultados de novos jogos com modelos congelados.")
    if n >= META_JOGOS and dias >= META_DIAS:
        ci_dia, nd = _intervalo_clusters(jogos, lambda j: j["dia"])
        ci_grupo, ng = _intervalo_clusters(jogos, lambda j: (j["dia"], j["liga"]))
        if ci_dia and ci_grupo:
            linhas.append(f"📐 IC95% Δ Under3.5 dia ({nd}): [{ci_dia[0]:+.4f}; {ci_dia[1]:+.4f}]")
            linhas.append(f"📐 IC95% Δ Under3.5 dia×liga ({ng}): [{ci_grupo[0]:+.4f}; {ci_grupo[1]:+.4f}]")
            if ci_dia[1] < 0 and ci_grupo[1] < 0:
                linhas.append("🔎 Menor Brier em ambas sensibilidades; requer revisão humana e nova validação.")
            else:
                linhas.append("🔎 Superioridade NÃO confirmada em ambos os intervalos.")
        else:
            linhas.append("⚠️ Grupos insuficientes para IC.")
    else:
        linhas.append("🛡️ RECOLHA: mínimos não atingidos; sem interpretação de superioridade.")
    linhas.extend([
        "⚠️ Mercados de golos do mesmo jogo são dependentes; não contar como apostas distintas.",
        "⚠️ Sem odds nem ROI, não prova edge, liquidez ou executabilidade.",
        "🔒 Sem promoção automática; V1.2, SEL1, V1.3, ranking, CLV e gate intactos.",
    ])
    return "\n".join(linhas)
