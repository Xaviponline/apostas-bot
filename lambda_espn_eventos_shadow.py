"""Diagnóstico de eventos ESPN de final não regulamentar comprovado, SHADOW.

Não altera a base de dados nem elimina jogos do modelo. Quando existe algum
evento suspeito na base de uma competição normal, calcula no mesmo instante
uma sensibilidade *contrafactual* excluindo-os, usando o motor V1.2 sem mudar
parâmetros. A experiência não é retrospectiva reconstruída e NÃO é modelo
alternativo pré-registado ou validação de rentabilidade.

Eventos com 'final_regulamentar_shadow is False' NÃO são necessariamente AET:
pode apenas faltar confirmação explícita na fonte.
"""
from collections import Counter
from datetime import datetime, timezone
from math import isfinite

MAX_EVENTOS_SNAPSHOT = 12


def _numero(v):
    if type(v) not in (int, float):
        return None
    numero=float(v)
    return numero if isfinite(numero) else None


def _evento(p):
    """Metadados de resultados já normalizados, sem pedidos à ESPN."""
    if not isinstance(p, dict) or p.get("final_regulamentar_shadow") is not False:
        return None
    raw_id=p.get("id")
    if type(raw_id) is not int or raw_id<=0:
        return None
    ts=_numero(p.get("timestamp"))
    if ts is None:
        return None
    try:
        data=datetime.fromtimestamp(ts, timezone.utc).date().isoformat()
    except (ValueError, OverflowError, OSError):
        return None
    estado=str(p.get("estado_nome_shadow") or "SEM_ESTADO")[:64]
    indicio=bool(p.get("estado_indicio_extra_shadow") is True
                or "AET" in estado.upper() or "EXTRA" in estado.upper())
    resultado_casa=p.get("golos_casa")
    resultado_fora=p.get("golos_fora")
    placar=(f"{resultado_casa}-{resultado_fora}"
            if type(resultado_casa) is int and type(resultado_fora) is int
            and min(resultado_casa,resultado_fora)>=0 else "?")
    return {
        "id":raw_id, "data":data,
        "casa":str(p.get("casa") or "")[:75],
        "fora":str(p.get("fora") or "")[:75],
        "placar":placar, "estado":estado,
        "indicio_extra":indicio,
    }


def auditar_eventos(self, jogo, partidas, lambda_casa, lambda_fora,
                    elegivel_comparacao=True):
    """Captura eventos e, se seguro, compara λ retirando-os da mesma base.

    Invoca o método base apenas na lista sem suspeitos. Essa invocação devolve
    rapidamente porque nela já não há eventos suspeitos: sem HTTP e sem
    recursão não terminante. As amostras e mínimos do motor são preservados.
    """
    try:
        candidatos=[_evento(p) for p in partidas]
        detalhes={x["id"]:x for x in candidatos if x is not None}
        ids_suspeitos={
            p["id"] for p in partidas
            if isinstance(p,dict) and p.get("final_regulamentar_shadow") is False
            and type(p.get("id")) is int
        }
        total=sum(
            isinstance(p,dict) and p.get("final_regulamentar_shadow") is False
            for p in partidas)
        if not total:
            return {
                "versao":1, "total_eventos_suspeitos":0,
                "eventos_relevantes":[],"eventos_sem_id":0,
                "simulacao":{"estado":"sem_eventos_suspeitos"},
            }
        lista=[detalhes[k] for k in sorted(detalhes,
              key=lambda k:(detalhes[k]["data"],k))][:MAX_EVENTOS_SNAPSHOT]
        info={
            "versao":1, "total_eventos_suspeitos":total,
            "eventos_unicos":len(ids_suspeitos),
            "eventos_relevantes":lista,
            "eventos_omitidos":max(0,len(detalhes)-len(lista)),
            "eventos_sem_id":total-len([
                p for p in partidas if isinstance(p,dict)
                and p.get("final_regulamentar_shadow") is False
                and type(p.get("id")) is int
            ]),
        }
        if not elegivel_comparacao:
            info["simulacao"]={"estado":"nao_comparavel_forma_multicompeticao"}
            return info
        # Excluir TODOS os False, inclusivamente os sem ID, sem alterar partidas.
        limpas=[p for p in partidas if p.get("final_regulamentar_shadow") is not False]
        if len(limpas)<10:
            info["simulacao"]={"estado":"amostra_insuficiente_sem_eventos"}
            return info
        # Chamada à versão-base original com input filtrado apenas em memória.
        # Ela usa as mesmas fórmulas oficiais (sem qualquer reconfiguração).
        from estatisticas_espn import EstatisticasESPN
        alternativo=EstatisticasESPN.analisar_jogo(self,jogo,limpas)
        if not isinstance(alternativo,dict):
            info["simulacao"]={"estado":"modelo_sem_amostra_suficiente"}
            return info
        lc,lf=_numero(lambda_casa),_numero(lambda_fora)
        hc,hf=_numero(alternativo.get("lambda_casa")),_numero(alternativo.get("lambda_fora"))
        if any(v is None or v<=0 for v in (lc,lf,hc,hf)):
            info["simulacao"]={"estado":"lambdas_invalidos"}
            return info
        original=EstatisticasESPN._probabilidades(lc,lf)
        sem=EstatisticasESPN._probabilidades(hc,hf)
        if original is None or sem is None:
            info["simulacao"]={"estado":"probabilidades_invalidas"}
            return info
        info["simulacao"]={
            "estado":"comparavel",
            "lambda_original_casa":lc, "lambda_original_fora":lf,
            "lambda_sem_eventos_casa":hc, "lambda_sem_eventos_fora":hf,
            "delta_lambda_total":hc+hf-lc-lf,
            "under35_original":original["Under 3.5 Golos"],
            "under35_sem_eventos":sem["Under 3.5 Golos"],
            "delta_under35":sem["Under 3.5 Golos"]-original["Under 3.5 Golos"],
            "historico_inicial":len(partidas),
            "historico_sem_suspeitos":len(limpas),
        }
        return info
    except (ValueError,TypeError,KeyError,OverflowError,OSError,AttributeError):
        return {"versao":1,"simulacao":{"estado":"indisponivel"}}
