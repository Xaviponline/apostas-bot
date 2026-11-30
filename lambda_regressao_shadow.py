"""V1.4 Research: regressão dos lambdas à média da competição (HISTÓRICO).

Hipóteses exploratórias: manter 75% ou 50% do lambda original e usar
25% ou 50% da baseline pré-jogo respetiva da liga (casa/fora).
Todas as probabilidades são DERIVADAS DEPOIS da captura, nunca foram
congeladas nestes jogos; NÃO há validação prospetiva/OOS ou inferência
de rentabilidade. A experiência NB2 de 30/11/2026 continua intocada.

Relatório apenas leitura: zero HTTP, zero escrita, zero odds e zero apostas.
"""
from collections import defaultdict
from math import isfinite
from pathlib import Path

from estatisticas_espn import EstatisticasESPN
from lambda_backtest_historico_shadow import _amostra_historica
from lambda_golos_nb_shadow import _ajustar
from lambda_robustez_shadow import _intervalo_clusters

PESOS = (0.75, 0.50)  # λ original; restante é a baseline da liga
PRIMARIO = "Under 3.5 Golos"
SECUNDARIOS = ("Under 2.5 Golos", "Over 2.5 Golos")
MIN_GRUPO = 20


def _numero_baseline(v):
    if type(v) not in (int, float):
        return None
    numero = float(v)
    return numero if isfinite(numero) and 0 < numero < 10 else None


def _mix_lambdas(jogo, peso_original):
    """Trata casa e fora separadamente. Conserva total positivo e parâmetros fixos."""
    if peso_original not in PESOS:
        raise ValueError("Peso não autorizado no estudo")
    lc, lf = jogo["lc"], jogo["lf"]
    bc = _numero_baseline(jogo.get("base_casa"))
    bf = _numero_baseline(jogo.get("base_fora"))
    if bc is None or bf is None:
        return None
    if not (0 < lc < 10 and 0 < lf < 10 and isfinite(lc) and isfinite(lf)):
        return None
    casa = peso_original*lc + (1-peso_original)*bc
    fora = peso_original*lf + (1-peso_original)*bf
    probs = EstatisticasESPN._probabilidades(casa, fora)
    if not probs:
        return None
    return {
        "casa": casa, "fora": fora, "mu": casa+fora,
        "probs": {m: _ajustar(probs[m]) for m in (PRIMARIO,*SECUNDARIOS)},
    }


def _resumo(rows, modelo, mercado):
    probs = [x["modelos"][modelo]["probs"][mercado] for x in rows]
    reais = [x["y"][mercado] for x in rows]
    return (sum((p-y)**2 for p,y in zip(probs,reais))/len(rows),
            sum(probs)/len(rows),
            sum(reais)/len(rows))


def _comparar_grupos(rows):
    buckets = defaultdict(list)
    for r in rows:
        ratio = r["lambda"] / r["base_liga"]
        label = "<85%" if ratio < .85 else ("85–114%" if ratio < 1.15 else "≥115%")
        buckets[label].append(r)
    return buckets


def relatorio_lambda_regressao(caminho_snapshots):
    """Teste RETROSPETIVO de hipótese, sem reescrever nenhuma previsão."""
    saida = [
        "🔬 V1.4 — REGRESSÃO À MÉDIA DA LIGA | BACKTEST",
        "🔒 Apenas leitura; zero HTTP/odds/escrita; V1.2, V1.3 e NB2 futuro intactos.",
        "⛔ Só snapshots e jogos ANTERIORES a 30/11/2026 09:00 Portugal.",
        "⚠️ Candidatos DERIVADOS APÓS a captura: estudo histórico, NÃO OOS nem validação.",
        "🧪 Pré-comparação exploratória: 75%λ+25%liga e 50%λ+50%liga (casa/fora).",
    ]
    caminho = Path(caminho_snapshots)
    if not caminho.is_file():
        return "\n".join(saida+["📭 Histórico Lambda indisponível."])
    antigos, cnt = _amostra_historica(caminho)
    pares = []
    sem_baseline = 0
    invalido = 0
    for j in antigos:
        if j["base_liga"] is None:
            sem_baseline += 1
            continue
        modelos = {}
        for peso in PESOS:
            try:
                modelo = _mix_lambdas(j,peso)
            except (TypeError, ValueError, KeyError, OverflowError):
                modelo = None
            if modelo is None:
                break
            modelos[peso] = modelo
        if len(modelos) != len(PESOS):
            invalido += 1
            continue
        base = {
            "mu":j["lambda"], "casa":j["lc"], "fora":j["lf"],
            "probs":{m:j["p"]["poisson"][m] for m in (PRIMARIO,*SECUNDARIOS)},
        }
        novo = dict(j)
        novo["modelos"] = {"original":base,**modelos}
        novo["delta"] = ((modelos[0.75]["probs"][PRIMARIO]-j["y"][PRIMARIO])**2
                         -(base["probs"][PRIMARIO]-j["y"][PRIMARIO])**2)
        pares.append(novo)
    n = len(pares)
    dias = len({j["dia"] for j in pares})
    saida.extend([
        f"📚 Histórico: {len(antigos)} finais ESPN exatos | comparáveis {n}"
        f" | baselines ausentes {sem_baseline} | rejeitados {invalido}",
        f"📅 Dias com resultados comparáveis: {dias}",
    ])
    if not n:
        return "\n".join(saida+[
            "⚪ Sem pares com lambdas e baselines válidos; não calcular melhoria.",
        ])
    mu_orig=sum(j["lambda"] for j in pares)/n
    mu_real=sum(j["golos"] for j in pares)/n
    saida.extend([
        f"⚽ TOTAL DE GOLOS: λ original {mu_orig:.2f} | reais {mu_real:.2f}",
        "",
        "🎯 UNDER 3.5 — BRIER (menor é melhor; MESMOS jogos):",
    ])
    b0, p0, real = _resumo(pares,"original",PRIMARIO)
    for key,label in (("original","Poisson original"),
                      (0.75,"75% λ + 25% liga"),
                      (0.50,"50% λ + 50% liga")):
        b,p,y = _resumo(pares,key,PRIMARIO)
        mu=sum(j["modelos"][key]["mu"] for j in pares)/n
        saida.append(
            f"• {label}: Brier {b:.4f} | Δ vs original {b-b0:+.4f}"
            f" | λ médio {mu:.2f} | Under3.5 prev {100*p:.1f}% / real {100*y:.1f}%"
        )
    saida.append("📊 UNDER 2.5 / OVER 2.5 — BRIER P / 75%-25% / 50%-50%:")
    for mercado in SECUNDARIOS:
        bs = [_resumo(pares,key,mercado)[0] for key in ("original",0.75,0.50)]
        saida.append(f"• {mercado}: {bs[0]:.4f} / {bs[1]:.4f} / {bs[2]:.4f}")

    saida.append("📏 SEGMENTOS POR λ / BASE DA LIGA (≥20 jogos; sobrepostos com outros diagnósticos):")
    buckets = _comparar_grupos(pares)
    for tag in ("<85%","85–114%","≥115%"):
        x = buckets[tag]
        if len(x)<MIN_GRUPO:
            saida.append(f"• {tag}: n={len(x)} | insuficiente para tendência")
            continue
        b_orig=_resumo(x,"original",PRIMARIO)[0]
        b_a=_resumo(x,0.75,PRIMARIO)[0]
        b_b=_resumo(x,0.50,PRIMARIO)[0]
        saida.append(
            f"• {tag}: n={len(x)}"
            f" | λ {sum(j['lambda'] for j in x)/len(x):.2f}"
            f" / reais {sum(j['golos'] for j in x)/len(x):.2f}"
            f" | ΔBrier 75/25 {b_a-b_orig:+.4f} / 50/50 {b_b-b_orig:+.4f}"
        )
    if dias>=5 and n>=80:
        base_delta=[j["delta"] for j in pares]
        ci_dia, nd = _intervalo_clusters(pares,lambda j:j["dia"])
        ci_grupo, ng = _intervalo_clusters(pares,lambda j:(j["dia"],j["liga"]))
        if ci_dia and ci_grupo:
            saida.append(
                f"📐 IC exploratório Δ 75/25 vs original por dia ({nd}):"
                f" [{ci_dia[0]:+.4f}; {ci_dia[1]:+.4f}]"
            )
            saida.append(
                f"📐 IC por dia×liga ({ng}):"
                f" [{ci_grupo[0]:+.4f}; {ci_grupo[1]:+.4f}]"
            )
        leave=[]
        for dia in sorted({j["dia"] for j in pares}):
            subconjunto=[j for j in pares if j["dia"]!=dia]
            if not subconjunto:
                continue
            b0_ex=_resumo(subconjunto,"original",PRIMARIO)[0]
            b75_ex=_resumo(subconjunto,0.75,PRIMARIO)[0]
            leave.append((dia,len(pares)-len(subconjunto),b75_ex-b0_ex))
        if leave:
            saida.append(
                f"📆 Sem um dia (7 dias não fazem holdout robusto):"
                f" Δ mínimo {min(x[2] for x in leave):+.4f}"
                f" / máximo {max(x[2] for x in leave):+.4f}"
            )
    else:
        saida.append("📐 Sem intervalo por dia: exigir ≥80 jogos e ≥5 dias.")
    saida.extend([
        "⚠️ 75/25 e 50/50 foram examinados nos mesmos resultados conhecidos.",
        "⚠️ Qualquer peso escolhido aqui precisa de capturas NOVAS antes do jogo.",
        "⚠️ 7 dias não bastam para validar uma vantagem persistente.",
        "⚠️ Sem odds nem ROI; Brier não prova rentabilidade ou oportunidade real.",
        "🔒 V1.2/SEL1/V1.3, coorte, CLV e V1.4 NB2 prospetiva intactos.",
    ])
    return "\n".join(saida)
