"""Backtest EXPLORATÓRIO V1.4 em previsões Lambda pré-jogo anteriores ao corte.

Analisa lambdas guardados antes dos jogos e finais ESPN independentes, por
identidade estrita. Compara 4 hipóteses calculadas retrospetivamente:
Poisson e NB2(alpha=.25) com lambda original e lambda x1.10.
NÃO são previsões de golos pré-registadas, não são um novo gate e
NUNCA contam para a comparação prospetiva iniciada a 30/11/2026 09:00.

Comando apenas leitura, local, sem novas APIs, modelos ou apostas.
"""
from collections import Counter, defaultdict
from datetime import datetime
from math import exp, isfinite
from pathlib import Path

from lambda_cobertura_shadow import _captura_pre_jogo, _indices_independentes, _vetor
from lambda_golos_nb_shadow import INICIO, PT, MERCADOS, _ajustar, _negative_binomial_total
from lambda_golos_shadow import _probabilidades_congeladas
from lambda_resultados_shadow import identidade, ler
from lambda_robustez_shadow import _intervalo_clusters

MIN_POR_LIGA = 8
MAX_LIGAS = 8
PRIMARIO = "Under 3.5 Golos"


def _poisson_total(mu):
    p0 = exp(-mu)
    p1 = p0 * mu
    p2 = p1 * mu / 2
    p3 = p2 * mu / 3
    u25 = p0 + p1 + p2
    return {"Under 2.5 Golos": u25,
            "Under 3.5 Golos": u25 + p3,
            "Over 2.5 Golos": 1-u25}


def _as_probabilidades(lambda_total, base):
    """Baseline de golos coincide com o cálculo histórico congelado."""
    normal = {m: _ajustar(base[m]) for m in MERCADOS}
    nb = {m: _ajustar(_negative_binomial_total(lambda_total)[m]) for m in MERCADOS}
    p110 = _poisson_total(1.10 * lambda_total)
    nb110 = _negative_binomial_total(1.10 * lambda_total)
    return {
        "poisson": normal,
        "nb2_025": nb,
        "poisson_l110": {m: _ajustar(p110[m]) for m in MERCADOS},
        "nb2_l110": {m: _ajustar(nb110[m]) for m in MERCADOS},
    }


def _aceitar_pre_corte(reg, ident):
    try:
        cap = datetime.fromisoformat(str(reg["capturado_em_utc"]).replace("Z","+00:00"))
        if cap.tzinfo is None or cap.utcoffset() is None:
            return False
        return cap < INICIO and datetime.fromtimestamp(ident[-1], PT) < INICIO and _captura_pre_jogo(reg, ident)
    except (ValueError, KeyError, TypeError, OverflowError):
        return False


def _amostra_historica(caminho):
    caminho = Path(caminho)
    finais, conflitos = _indices_independentes(
        caminho.with_name("lambda_prospectivo_resultados.jsonl")
    )
    vistos = set()
    cont = Counter()
    linhas = []
    for reg in ler(caminho):
        if reg.get("versao") != 1 or not _vetor(reg):
            cont["vetor_invalido"] += 1
            continue
        try:
            k = identidade(reg["jogo"], reg["liga_codigo"])
            chave = reg["chave"]
            if k is None or not isinstance(chave, str) or not chave:
                cont["identidade_invalida"] += 1
                continue
            if not _aceitar_pre_corte(reg, k):
                cont["fora_do_historico_ou_tardio"] += 1
                continue
            par = (chave, k)
            if par in vistos:
                cont["duplicado"] += 1
                continue
            vistos.add(par)
            prob = _probabilidades_congeladas(reg)
            if prob is None:
                cont["lambda_nao_conciliado"] += 1
                continue
            cont["prejogo_historico_valido"] += 1
            if par in conflitos:
                cont["resultado_conflitante"] += 1
                continue
            if par not in finais:
                cont["sem_final_espn"] += 1
                continue
            gc, gf = finais[par]
            if type(gc) is not int or type(gf) is not int or min(gc, gf) < 0:
                cont["placar_invalido"] += 1
                continue
            lc = float(reg["lambda_casa"])
            lf = float(reg["lambda_fora"])
            mu = lc + lf
            if not (isfinite(mu) and mu > 0):
                cont["lambda_invalido"] += 1
                continue
            candidatos = _as_probabilidades(mu, prob[1])
            y = {
                "Under 2.5 Golos": int(gc+gf <= 2),
                "Under 3.5 Golos": int(gc+gf <= 3),
                "Over 2.5 Golos": int(gc+gf >= 3),
            }
            briers = {modelo: {m: (p[m]-y[m])**2 for m in MERCADOS}
                      for modelo, p in candidatos.items()}
            base_liga_casa = reg.get("media_liga_casa")
            base_liga_fora = reg.get("media_liga_fora")
            def _baseline(v):
                if type(v) not in (int, float):
                    return None
                v = float(v)
                return v if isfinite(v) and v > 0 else None
            bh = _baseline(base_liga_casa)
            ba = _baseline(base_liga_fora)
            linhas.append({
                "dia": datetime.fromtimestamp(k[-1], PT).date().isoformat(),
                "liga": str(reg["liga_codigo"]), "lambda": mu,
                "lc": lc, "lf": lf, "gc": gc, "gf": gf, "golos": gc+gf,
                "base_liga": bh+ba if bh is not None and ba is not None else None,
                # Baselines independentes casa/fora já guardados ANTES do jogo.
                # Apenas expor ao diagnóstico retrospetivo; sem recalcular históricos.
                "base_casa": bh, "base_fora": ba,
                "p": candidatos, "y": y, "brier": briers,
                "delta": briers["nb2_025"][PRIMARIO] - briers["poisson"][PRIMARIO],
            })
        except (ValueError, KeyError, TypeError, OverflowError, OSError):
            cont["registo_invalido"] += 1
    return linhas, cont


def _brier(jogos, modelo, mercado):
    return sum(j["brier"][modelo][mercado] for j in jogos)/len(jogos)


def _amostra_posterior(jogos):
    """Corte cronológico apenas para AUDITORIA, nunca para escolher parâmetros."""
    datas = sorted({j["dia"] for j in jogos})
    if len(datas) < 8 or len(jogos) < 100:
        return None
    n_treino = max(1, int(len(datas)*.70))
    dias_train = set(datas[:n_treino])
    treina = [j for j in jogos if j["dia"] in dias_train]
    testa = [j for j in jogos if j["dia"] not in dias_train]
    if len(treina) < 50 or len(testa) < 30:
        return None
    return treina, testa


def relatorio_lambda_backtest(caminho_snapshots):
    """Auditoria exploratória PRE-CORTE; nunca modifica ou valida o NB2 futuro."""
    linhas = [
        "🔬 V1.4 — BACKTEST HISTÓRICO DE GOLOS | SHADOW",
        "🔒 Apenas leitura local; zero HTTP, odds, apostas ou alterações de previsões.",
        "⛔ Inclui SÓ snapshots e kickoffs anteriores a 30/11/2026 09:00 Portugal.",
        "⚠️ Probabilidades de golos derivadas DEPOIS da captura; estudo retrospetivo, NÃO OOS.",
        "🧪 Candidatos exploratórios: Poisson, NB2 α=0,25 e sensibilidade λ×1,10.",
        "🔐 A V1.4 prospetiva permanece congelada (α=0,25, λ original).",
    ]
    caminho = Path(caminho_snapshots)
    if not caminho.is_file():
        return "\n".join(linhas + ["📭 Ficheiro Lambda ausente."])
    jogos, cnt = _amostra_historica(caminho)
    n = len(jogos)
    dias = len({j["dia"] for j in jogos})
    ligas = len({j["liga"] for j in jogos})
    linhas.extend([
        f"📚 Histórico pré-jogo válido: {cnt['prejogo_historico_valido']}"
        f" | finais ESPN exatos {n} | por confirmar {cnt['sem_final_espn']}",
        f"📅 Dias com finais: {dias} | competições: {ligas}",
    ])
    problemas = [(k,v) for k,v in sorted(cnt.items())
                 if k not in ("prejogo_historico_valido","sem_final_espn","fora_do_historico_ou_tardio") and v]
    if problemas:
        linhas.append("⚠️ Excluídos: " + "; ".join(f"{k}={v}" for k,v in problemas))
    if not n:
        linhas.append("⚪ Sem dados históricos ESPN confirmados; não comparar modelos.")
        return "\n".join(linhas)
    ml = sum(j["lambda"] for j in jogos)/n
    mg = sum(j["golos"] for j in jogos)/n
    mh = sum(j["lc"] for j in jogos)/n
    mf = sum(j["lf"] for j in jogos)/n
    rh = sum(j["gc"] for j in jogos)/n
    rf = sum(j["gf"] for j in jogos)/n
    linhas.extend([
        "",
        f"⚽ MÉDIAS (n={n}): λ total {ml:.2f} vs golos reais {mg:.2f}"
        f" | desvio real−λ {mg-ml:+.2f}",
        f"• Casa λ {mh:.2f} / real {rh:.2f} | Fora λ {mf:.2f} / real {rf:.2f}",
        "",
        "🎯 BRIER UNDER 3.5 — mesmos jogos (menor é melhor):",
    ])
    base = _brier(jogos,"poisson",PRIMARIO)
    for modelo, titulo in (
        ("poisson","Poisson original"),
        ("nb2_025","NB2 α=0,25, λ original"),
        ("poisson_l110","Poisson λ×1,10"),
        ("nb2_l110","NB2 α=0,25, λ×1,10"),
    ):
        b = _brier(jogos,modelo,PRIMARIO)
        previsto = sum(j["p"][modelo][PRIMARIO] for j in jogos)/n
        taxa = sum(j["y"][PRIMARIO] for j in jogos)/n
        linhas.append(f"• {titulo}: Brier {b:.4f} | Δ vs original {b-base:+.4f}"
                      f" | previsto {previsto*100:.1f}% | real {taxa*100:.1f}%")
    linhas.append("📊 MERCADOS SECUNDÁRIOS — Poisson / NB2 α=0,25 (λ original)")
    for mercado in (MERCADOS[0],MERCADOS[2]):
        bp = _brier(jogos,"poisson",mercado)
        bn = _brier(jogos,"nb2_025",mercado)
        linhas.append(f"• {mercado}: {bp:.4f} / {bn:.4f} | Δ {bn-bp:+.4f}")
    # Dispersão residual não é evidência causal: pode decorrer de mu errado.
    erro2 = sum((j["golos"]-j["lambda"])**2 for j in jogos)/n
    dispersao = sum(j["lambda"] for j in jogos)/n
    linhas.append(f"🧩 Erro quadrático médio E[(golos−λ)²]: {erro2:.2f}"
                  f" | média λ {dispersao:.2f}; diferenças também podem ser viés do λ.")

    grupos = defaultdict(list)
    for j in jogos:
        grupos[j["liga"]].append(j)
    linhas.append(f"🏆 POR LIGA (≥{MIN_POR_LIGA} jogos, até {MAX_LIGAS} ligas):")
    elegiveis = [(liga,x) for liga,x in grupos.items() if len(x)>=MIN_POR_LIGA]
    elegiveis.sort(key=lambda t:(-len(t[1]),t[0]))
    for liga, x in elegiveis[:MAX_LIGAS]:
        nliga=len(x)
        delta = _brier(x,"nb2_025",PRIMARIO)-_brier(x,"poisson",PRIMARIO)
        mu = sum(j["lambda"] for j in x)/nliga
        total = sum(j["golos"] for j in x)/nliga
        linhas.append(f"• {liga} n={nliga} | λ {mu:.2f} / real {total:.2f}"
                      f" | ΔBrier NB2−Poisson {delta:+.4f}")
    if not elegiveis:
        linhas.append("⚪ Sem ligas com 8 resultados exatos.")

    corte = _amostra_posterior(jogos)
    if corte is None:
        linhas.append("📆 HOLDOUT temporal exploratório: indisponível"
                      " (exige ≥8 dias, ≥100 jogos, treino≥50 e teste≥30).")
    else:
        treino, teste = corte
        dias_teste = len({j["dia"] for j in teste})
        bp = _brier(teste,"poisson",PRIMARIO)
        bn = _brier(teste,"nb2_025",PRIMARIO)
        linhas.append(f"📆 HOLDOUT diagnóstico por data (sem otimizar):"
                      f" treino {len(treino)} / teste {len(teste)}"
                      f" ({dias_teste} dias) | Under3.5 Brier Poisson {bp:.4f}"
                      f" / NB2 {bn:.4f} | Δ {bn-bp:+.4f}")
    if dias>=5 and n>=80:
        ci_dia,nd = _intervalo_clusters(jogos,lambda j:j["dia"])
        ci_grupo,ng = _intervalo_clusters(jogos,lambda j:(j["dia"],j["liga"]))
        if ci_dia and ci_grupo:
            linhas.append(f"📐 IC exploratório Δ NB2−Poisson dia ({nd}):"
                          f" [{ci_dia[0]:+.4f}; {ci_dia[1]:+.4f}]")
            linhas.append(f"📐 IC exploratório dia×liga ({ng}):"
                          f" [{ci_grupo[0]:+.4f}; {ci_grupo[1]:+.4f}]")
    else:
        linhas.append("📐 IC não calculado: menos de 5 dias ou 80 jogos.")
    linhas.extend([
        "⚠️ Escolher parâmetros/ligas com estes resultados seria otimização pós-hoc.",
        "⚠️ A sensibilidade λ×1,10 NÃO é mudança de produção nem previsão futura.",
        "⚠️ Sem odds e sem ROI: Brier histórico não valida rentabilidade.",
        "🔒 V1.2/SEL1/V1.3, coorte, CLV e V1.4 prospetiva intactos.",
    ])
    return "\n".join(linhas)
