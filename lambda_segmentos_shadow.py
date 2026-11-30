"""Diagnóstico das causas plausíveis dos erros de golos no histórico Lambda.

Segmentos definidos EXCLUSIVAMENTE por dados pré-jogo (lambdas e média da
competição). Não seleciona filtros para apostas, não reconstitui novas
previsões, não modifica parâmetros, não consulta APIs nem grava resultados.
Uma linha de cada segmento pode ter poucos jogos; não inferir causas.
"""
from collections import defaultdict
from math import exp
from pathlib import Path

from lambda_backtest_historico_shadow import _amostra_historica, _brier, PRIMARIO
from lambda_golos_nb_shadow import ALPHA

MIN_SEGMENTO = 15
MIN_DIAS = 5


def _poisson_cauda_5(mu):
    p = exp(-mu)
    total = p
    for k in range(1, 5):
        p *= mu/k
        total += p
    return max(0.0, min(1.0, 1-total))


def _nb_cauda_5(mu):
    r = 1.0/ALPHA
    p = (r/(r+mu))**r
    total = p
    for k in range(1, 5):
        p *= (r+k-1)/k * mu/(r+mu)
        total += p
    return max(0.0, min(1.0, 1-total))


def _bucket(val, edges, titles):
    for i,edge in enumerate(edges):
        if val < edge:
            return titles[i]
    return titles[-1]


def _dimensoes(j):
    mu = j["lambda"]
    diff = abs(j["lc"]-j["lf"])/mu
    res = {
        "lambda_total": _bucket(mu,(2.5,3.3),("<2,50","2,50–3,29","≥3,30")),
        "desequilibrio": _bucket(diff,(.25,.50),("<25%","25–49%","≥50%")),
        "prob_under": _bucket(j["p"]["poisson"][PRIMARIO],
                             (.55,.70),("<55%","55–69%","≥70%")),
    }
    base = j["base_liga"]
    if base is not None and base>0:
        res["relacao_liga"] = _bucket(mu/base,(.85,1.15),
                                       ("<85%","85–114%","≥115%"))
    return res


def _relatorio_grupo(items):
    n = len(items)
    media_lambda = sum(j["lambda"] for j in items)/n
    media_real = sum(j["golos"] for j in items)/n
    previsto_u = sum(j["p"]["poisson"][PRIMARIO] for j in items)/n
    real_u = sum(j["y"][PRIMARIO] for j in items)/n
    delta = _brier(items,"nb2_025",PRIMARIO)-_brier(items,"poisson",PRIMARIO)
    return (f"n={n} | λ {media_lambda:.2f} / real {media_real:.2f}"
            f" | Under3.5 prev {100*previsto_u:.1f}% / real {100*real_u:.1f}%"
            f" | ΔBrier NB2−P {delta:+.4f}")


def relatorio_lambda_segmentos(caminho_snapshots):
    """Diagnóstico posterior ao resultado, local; não constitui validação."""
    linhas = [
        "🔍 V1.4 — DIAGNÓSTICO POR SEGMENTOS | HISTÓRICO",
        "🔒 Leitura local, zero HTTP, zero escrita; V1.2/V1.3 e NB2 futuro intactos.",
        "📚 Só snapshots pré-jogo com kickoff ANTES de 30/11/2026 09:00 Portugal.",
        "⚠️ Análise retrospectiva; grupos sobrepõem-se. NÃO são filtros comerciais.",
    ]
    caminho = Path(caminho_snapshots)
    if not caminho.is_file():
        return "\n".join(linhas+["📭 Sem histórico Lambda."])
    jogos, cnt = _amostra_historica(caminho)
    n = len(jogos)
    if not n:
        return "\n".join(linhas+[
            f"📭 Sem resultados ESPN exatos. Pré-jogo válido: {cnt['prejogo_historico_valido']}.",
        ])

    dias = len({j["dia"] for j in jogos})
    eventos_cauda = sum(j["golos"]>=5 for j in jogos)
    poisson_cauda = sum(_poisson_cauda_5(j["lambda"]) for j in jogos)
    nb_cauda = sum(_nb_cauda_5(j["lambda"]) for j in jogos)
    linhas.extend([
        f"📊 Jogos com final ESPN exato: {n} | dias: {dias}",
        f"⚽ 5+ GOLOS: reais {eventos_cauda}/{n} ({100*eventos_cauda/n:.1f}%)"
        f" | Poisson {poisson_cauda:.1f}/{n} ({100*poisson_cauda/n:.1f}%)"
        f" | NB2 {nb_cauda:.1f}/{n} ({100*nb_cauda/n:.1f}%)",
        "ℹ️ Caudas estimadas retrospetivamente: não eram mercados pré-registados.",
    ])

    dimensoes = (
        ("lambda_total","INTENSIDADE ESPERADA (λ total)"),
        ("desequilibrio","DIFERENÇA RELATIVA ENTRE λ CASA/FORA"),
        ("relacao_liga","λ TOTAL / MÉDIA BASE DA COMPETIÇÃO"),
        ("prob_under","PROBABILIDADE ESTIMADA UNDER 3.5"),
    )
    ordem = {
        "lambda_total": ("<2,50","2,50–3,29","≥3,30"),
        "desequilibrio": ("<25%","25–49%","≥50%"),
        "relacao_liga": ("<85%","85–114%","≥115%"),
        "prob_under": ("<55%","55–69%","≥70%"),
    }
    grupos = {dim: defaultdict(list) for dim,_ in dimensoes}
    sem_base = 0
    for j in jogos:
        d = _dimensoes(j)
        if "relacao_liga" not in d:
            sem_base += 1
        for dim,tag in d.items():
            grupos[dim][tag].append(j)
    for dim,nome in dimensoes:
        linhas.append("")
        if dim=="relacao_liga":
            linhas.append(f"📏 {nome} | sem baseline válido: {sem_base}")
        else:
            linhas.append(f"📏 {nome}")
        for tag in ordem[dim]:
            items = grupos[dim].get(tag,[])
            if not items:
                linhas.append(f"• {tag}: n=0")
            elif len(items)<MIN_SEGMENTO:
                linhas.append(f"• {tag}: n={len(items)} | amostra reduzida (<{MIN_SEGMENTO}); não interpretar tendência")
            else:
                linhas.append(f"• {tag}: {_relatorio_grupo(items)}")

    if dias>=MIN_DIAS:
        linhas.append("")
        linhas.append("📆 SENSIBILIDADE DIA-A-DIA, Under3.5 (não independente)")
        sem_dia=[]
        for dia in sorted({j["dia"] for j in jogos}):
            excluindo=[j for j in jogos if j["dia"]!=dia]
            if not excluindo:
                continue
            delta = (_brier(excluindo,"nb2_025",PRIMARIO)
                     -_brier(excluindo,"poisson",PRIMARIO))
            sem_dia.append((dia,len(jogos)-len(excluindo),delta))
        if sem_dia:
            positivos=sum(delta>0 for _,_,delta in sem_dia)
            negativos=sum(delta<0 for _,_,delta in sem_dia)
            linhas.append(f"• Dias excluídos individualmente: {len(sem_dia)}"
                          f" | Δ NB2−P melhora {negativos}, piora {positivos},"
                          f" igual {len(sem_dia)-negativos-positivos}")
            pior=max(sem_dia,key=lambda x:x[2])
            melhor=min(sem_dia,key=lambda x:x[2])
            linhas.append(f"• Δ mínimo {melhor[2]:+.4f} ao excluir {melhor[0]}"
                          f" ({melhor[1]} jogos); máximo {pior[2]:+.4f}"
                          f" ao excluir {pior[0]} ({pior[1]} jogos)")
    else:
        linhas.append("📆 Menos de 5 dias com finais; não avaliar sensibilidade por dia.")

    linhas.extend([
        "⚠️ 249 jogos em poucos dias não equivalem a 249 experiências independentes.",
        "⚠️ Calibração aparente por liga/segmento pode ser ruído e viés de seleção.",
        "⚠️ Sem odds, ROI ou CLV: este diagnóstico não valida rentabilidade.",
        "🔒 Os 11+ jogos da experiência iniciada hoje ficam fora deste relatório.",
    ])
    return "\n".join(linhas)
