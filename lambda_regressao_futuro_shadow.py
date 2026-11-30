"""V1.4 REGRESSAO 50/50: teste PROSPETIVO independente sobre golos.

HIPOTESE PRE-REGISTADA 30/11/2026, antes de novos jogos elegíveis:
lambda_casa_novo = 0.50*lambda_casa_original + 0.50*media_liga_casa
lambda_fora_novo = 0.50*lambda_fora_original + 0.50*media_liga_fora
Aplicar Poisson de golos do motor V1.2 e shrink probabilístico original .80.

Peso 50/50 foi escolhido APOS observar 249 jogos de 7 dias: a descoberta
historica NAO conta como validação. Apenas capturas e kickoffs desde
01/12/2026 00:00 Portugal, com ambas as previsões congeladas ANTES do
apito, entram na nova validação (>=200 jogos e >=20 dias).
Comando sem HTTP/escrita, sem aposta, odds, ROI ou mudança de produção.
O teste Poisson vs NB2 iniciado 30/11 fica absolutamente separado.
"""
from collections import Counter
from datetime import datetime
from math import isfinite
from pathlib import Path
from zoneinfo import ZoneInfo

from estatisticas_espn import EstatisticasESPN
from lambda_cobertura_shadow import _captura_pre_jogo, _indices_independentes, _vetor
from lambda_golos_nb_shadow import _ajustar
from lambda_resultados_shadow import identidade, ler
from lambda_robustez_shadow import _intervalo_clusters

PT = ZoneInfo("Europe/Lisbon")
INICIO = datetime(2026, 12, 1, 0, 0, tzinfo=PT)
VERSAO = "POISSON_LAMBDA_LIGA_5050_GOLOS_V1"
PESO_ORIGINAL = 0.50
META_JOGOS = 200
META_DIAS = 20
PRIMARIO = "Under 3.5 Golos"
SECUNDARIOS = ("Under 2.5 Golos", "Over 2.5 Golos")
MERCADOS = (PRIMARIO, *SECUNDARIOS)
MERCADOS_1X2 = ("Vitória Casa", "Empate", "Vitória Fora")


def _num(v):
    if type(v) not in (int,float):
        return None
    numero=float(v)
    return numero if isfinite(numero) else None


def congelar_regressao(lc, lf, bc, bf, probs):
    """Congela P(original) e P(50/50) sem consultar resultados.

    Só aceita probabilidades originais de golos CONSISTENTES com lambdas.
    Mantém probabilidades 1X2 brutas como secundário independente da odds.
    """
    nums=[_num(x) for x in (lc,lf,bc,bf)]
    if any(v is None or v<=0 or v>=10 for v in nums):
        return None
    lc,lf,bc,bf=nums
    if not isinstance(probs,dict):
        return None
    original=EstatisticasESPN._probabilidades(lc,lf)
    if original is None:
        return None
    for m in MERCADOS+MERCADOS_1X2:
        atual=_num(probs.get(m))
        if atual is None or abs(atual-original[m])>1e-4 or not 0<atual<1:
            return None
    hc=PESO_ORIGINAL*lc+(1-PESO_ORIGINAL)*bc
    af=PESO_ORIGINAL*lf+(1-PESO_ORIGINAL)*bf
    alt=EstatisticasESPN._probabilidades(hc,af)
    if alt is None:
        return None
    return {
        "versao":VERSAO, "peso_original":PESO_ORIGINAL,
        "lambdas_5050":{"casa":hc,"fora":af},
        "poisson_original":{m:_ajustar(original[m]) for m in MERCADOS},
        "poisson_5050":{m:_ajustar(alt[m]) for m in MERCADOS},
        "original_1x2":{m:original[m] for m in MERCADOS_1X2},
        "alternativa_1x2":{m:alt[m] for m in MERCADOS_1X2},
    }


def _confere(visto, esperado, eps=1e-8):
    if not isinstance(visto,dict) or not isinstance(esperado,dict):
        return False
    if set(visto)!=set(esperado):
        return False
    for k,v in esperado.items():
        valor=_num(visto.get(k))
        if valor is None or abs(valor-v)>eps:
            return False
    return True


def _verificar_congelado(snapshot):
    """Não recalcule candidatos se não houver bloco capturado e válido."""
    bloco=snapshot.get("comparador_regressao_golos_v1")
    if not isinstance(bloco,dict) or bloco.get("versao")!=VERSAO:
        return None
    if _num(bloco.get("peso_original"))!=PESO_ORIGINAL:
        return None
    lc,lf,bc,bf=(_num(snapshot.get(k)) for k in (
        "lambda_casa","lambda_fora","media_liga_casa","media_liga_fora"))
    if any(v is None for v in (lc,lf,bc,bf)):
        return None
    try:
        analise=EstatisticasESPN._probabilidades(lc,lf)
        if analise is None:
            return None
        if not _confere(snapshot.get("original_1x2"),
                        {m:analise[m] for m in MERCADOS_1X2},1e-4):
            return None
        esperado=congelar_regressao(lc,lf,bc,bf,analise)
        if esperado is None:
            return None
        if not _confere(bloco.get("lambdas_5050"),esperado["lambdas_5050"]):
            return None
        for nome in ("poisson_original","poisson_5050",
                     "original_1x2","alternativa_1x2"):
            if not _confere(bloco.get(nome),esperado[nome]):
                return None
        if abs(sum(bloco["original_1x2"].values())-1)>1e-7:
            return None
        if abs(sum(bloco["alternativa_1x2"].values())-1)>1e-7:
            return None
        return bloco
    except (ValueError,TypeError,KeyError,OverflowError,ZeroDivisionError):
        return None


def _amostra(caminho):
    finais,conflitos=_indices_independentes(
        Path(caminho).with_name("lambda_prospectivo_resultados.jsonl"))
    vistos=set()
    cont=Counter()
    jogos=[]
    for reg in ler(caminho):
        if reg.get("versao")!=1 or not _vetor(reg):
            cont["snapshot_invalido"]+=1
            continue
        try:
            k=identidade(reg["jogo"],reg["liga_codigo"])
            chave=reg["chave"]
            captura=datetime.fromisoformat(
                str(reg["capturado_em_utc"]).replace("Z","+00:00"))
            if (k is None or not isinstance(chave,str) or not chave
                    or captura.tzinfo is None or captura.utcoffset() is None):
                cont["identidade_invalida"]+=1
                continue
            partida=datetime.fromtimestamp(k[-1],PT)
            if captura<INICIO or partida<INICIO:
                cont["anterior_corte"]+=1
                continue
            par=(chave,k)
            if par in vistos:
                cont["duplicado"]+=1
                continue
            vistos.add(par)
            if not _captura_pre_jogo(reg,k):
                cont["captura_tardia"]+=1
                continue
            bloco=_verificar_congelado(reg)
            if bloco is None:
                cont["comparador_ausente_ou_invalido"]+=1
                continue
            cont["prejogo_congelado"]+=1
            if par in conflitos:
                cont["espn_conflito"]+=1
                continue
            if par not in finais:
                cont["sem_final_espn"]+=1
                continue
            gc,gf=finais[par]
            if type(gc) is not int or type(gf) is not int or min(gc,gf)<0:
                cont["final_invalido"]+=1
                continue
            total=gc+gf
            y={
                "Under 3.5 Golos":int(total<=3),
                "Under 2.5 Golos":int(total<=2),
                "Over 2.5 Golos":int(total>=3),
            }
            scores={}
            for m in MERCADOS:
                a=bloco["poisson_original"][m]
                b=bloco["poisson_5050"][m]
                scores[m]=((a-y[m])**2,(b-y[m])**2)
            v=(1,0,0) if gc>gf else ((0,1,0) if gc==gf else (0,0,1))
            bo=sum((bloco["original_1x2"][m]-v[i])**2
                   for i,m in enumerate(MERCADOS_1X2))/3
            bn=sum((bloco["alternativa_1x2"][m]-v[i])**2
                   for i,m in enumerate(MERCADOS_1X2))/3
            jogos.append({
                "dia":partida.date().isoformat(),
                "liga":str(reg["liga_codigo"]),
                "golos":total,
                "mu_original":float(reg["lambda_casa"])+float(reg["lambda_fora"]),
                "mu_5050":sum(bloco["lambdas_5050"].values()),
                "p":bloco["poisson_original"],"q":bloco["poisson_5050"],
                "y":y,"brier":scores,"brier_1x2":(bo,bn),
                "delta":scores[PRIMARIO][1]-scores[PRIMARIO][0],
            })
        except (KeyError,ValueError,TypeError,OverflowError,OSError):
            cont["snapshot_invalido"]+=1
    return jogos,cont


def relatorio_lambda_regressao_futura(caminho_snapshots):
    """Acompanhamento prospectivo emparelhado, nenhuma promoção automática."""
    linhas=[
        "🧪 V1.4 LAMBDA 50/50 — VALIDAÇÃO FUTURA | SHADOW",
        "🔒 Poisson original vs 50%λ+50%liga. Sem APIs, escrita, odds ou apostas.",
        "🔐 Início fixo: 01/12/2026 00:00 (Portugal). Captura E jogo após o corte.",
        "ℹ️ Peso 50/50 escolhido após backtest de 249 jogos/7 dias; amostra antiga EXCLUÍDA.",
        "🎯 Primário: Brier Under 3.5. Secundários: Under 2.5, Over 2.5 e 1X2.",
    ]
    caminho=Path(caminho_snapshots)
    if not caminho.is_file():
        return "\n".join(linhas+["📭 Ainda sem snapshots Lambda."])
    jogos,cont=_amostra(caminho)
    n=len(jogos)
    dias=len({j["dia"] for j in jogos})
    linhas.extend([
        f"📚 Previsões novas válidas pré-jogo: {cont['prejogo_congelado']}"
        f" | com final ESPN exato: {n} | sem final: {cont['sem_final_espn']}",
        f"📅 Dias com final: {dias}/{META_DIAS} | jogos: {n}/{META_JOGOS}",
    ])
    problemas=[(k,v) for k,v in sorted(cont.items())
              if k not in ("prejogo_congelado","sem_final_espn","anterior_corte") and v]
    if problemas:
        linhas.append("⚠️ Excluídos: "+"; ".join(f"{k}:{v}" for k,v in problemas))
    if n:
        p0=sum(j["mu_original"] for j in jogos)/n
        p1=sum(j["mu_5050"] for j in jogos)/n
        real=sum(j["golos"] for j in jogos)/n
        linhas.append(f"⚽ Golos totais: λ original {p0:.2f}"
                      f" | λ 50/50 {p1:.2f} | reais {real:.2f}")
        for m in MERCADOS:
            a=sum(j["brier"][m][0] for j in jogos)/n
            b=sum(j["brier"][m][1] for j in jogos)/n
            ca=sum(j["p"][m] for j in jogos)/n
            cb=sum(j["q"][m] for j in jogos)/n
            taxa=sum(j["y"][m] for j in jogos)/n
            linhas.append(f"• {m}: Brier original {a:.4f}"
                          f" / 50/50 {b:.4f} | Δ {b-a:+.4f}"
                          f" | previsto {ca*100:.1f}%/{cb*100:.1f}%"
                          f" | real {taxa*100:.1f}%")
        a=sum(j["brier_1x2"][0] for j in jogos)/n
        b=sum(j["brier_1x2"][1] for j in jogos)/n
        linhas.append(f"• 1X2 (Brier médio 3 classes, secundário):"
                      f" original {a:.4f} / 50/50 {b:.4f} | Δ {b-a:+.4f}")
        melhora=sum(j["delta"]< -1e-12 for j in jogos)
        piora=sum(j["delta"]>1e-12 for j in jogos)
        linhas.append(f"⚖️ Under 3.5: 50/50 melhor {melhora}"
                      f" | pior {piora} | igual {n-melhora-piora}")
    else:
        linhas.append("⏳ Ainda não há resultados de jogos com comparadores 50/50 congelados.")
    if n>=META_JOGOS and dias>=META_DIAS:
        ci_dia,nd=_intervalo_clusters(jogos,lambda j:j["dia"])
        ci_grupo,ng=_intervalo_clusters(jogos,lambda j:(j["dia"],j["liga"]))
        if ci_dia and ci_grupo:
            linhas.append(f"📐 IC95% Δ Under3.5 dia ({nd}):"
                          f" [{ci_dia[0]:+.4f}; {ci_dia[1]:+.4f}]")
            linhas.append(f"📐 IC95% Δ Under3.5 dia×liga ({ng}):"
                          f" [{ci_grupo[0]:+.4f}; {ci_grupo[1]:+.4f}]")
            if ci_dia[1]<0 and ci_grupo[1]<0:
                linhas.append("🔎 Menor Brier em ambas sensibilidades;"
                              " exige revisão humana e nova validação independente.")
            else:
                linhas.append("🔎 Superioridade NÃO confirmada em ambos os intervalos.")
        else:
            linhas.append("⚠️ Grupos insuficientes para IC.")
    else:
        linhas.append("🛡️ RECOLHA: mínimos não atingidos; sem interpretação de superioridade.")
    linhas.extend([
        "⚠️ Under/Over2.5 do mesmo jogo são dependentes, não são apostas separadas.",
        "⚠️ Sem odds nem ROI: Brier não prova edge, liquidez ou executabilidade.",
        "🔒 Sem promoção automática. V1.2, SEL1, V1.3, ranking, CLV,"
        " Lambda 60/40 e Poisson/NB2 existentes intactos.",
    ])
    return "\n".join(linhas)
