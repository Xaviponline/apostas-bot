"""Telemetria segura dos dados usados pelo motor ESPN (não interfere nas previsões).

Todos os números são calculados a partir de partidas ESPN JÁ descarregadas para
a análise. Não faz pedidos, não altera os resultados e não usa placares do
jogo a prever. Força dos adversários = PPG dos adversários enfrentados nos
últimos jogos da equipa, calculado nos OUTROS jogos desses adversários na
competição, no histórico que já existe no momento da captura. Proxies
descritivas, não um ajustamento do lambda nem resultados garantidos.
"""
from collections import Counter
from math import isfinite


def _ppg_adversario(partidas_liga, adversario_id, excluir_id, max_jogos=6):
    """PPG do rival noutras partidas da competição disponíveis antes da previsão."""
    if type(adversario_id) is not int or adversario_id <= 0:
        return None
    amostra=[]
    for p in partidas_liga:
        if not isinstance(p,dict):
            continue
        casa=p.get("casa_id")
        fora=p.get("fora_id")
        if excluir_id in (casa,fora) or adversario_id not in (casa,fora):
            continue
        gc=p.get("golos_casa")
        gf=p.get("golos_fora")
        if type(gc) is not int or type(gf) is not int or min(gc,gf)<0:
            continue
        pontos=(3 if gc>gf else 1 if gc==gf else 0) if casa==adversario_id else (
            3 if gf>gc else 1 if gc==gf else 0)
        amostra.append(pontos)
        if len(amostra)>=max_jogos:
            break
    if len(amostra)<3:
        return None
    return sum(amostra)/len(amostra)


def _rivais_utilizados(partidas, time_id, usar_local, local):
    encontrados=[]
    for p in partidas:
        if not isinstance(p,dict):
            continue
        casa,fora=p.get("casa_id"),p.get("fora_id")
        if time_id not in (casa,fora) or casa==fora:
            continue
        if usar_local and (casa!=time_id if local=="casa" else fora!=time_id):
            continue
        rival=fora if casa==time_id else casa
        if type(rival) is int and rival>0:
            encontrados.append(rival)
        if len(encontrados)>= (6 if usar_local else 8):
            break
    return encontrados


def _resumo_oponentes(partidas_contexto, partidas_liga, time_id, usar_local, local):
    rivais=_rivais_utilizados(partidas_contexto,time_id,usar_local,local)
    valores=[]
    for rival in rivais:
        ppg=_ppg_adversario(partidas_liga,rival,time_id)
        if ppg is not None:
            valores.append(ppg)
    return {
        "rivais_usados":len(rivais),
        "rivais_ppg_validos":len(valores),
        "ppg_medio":round(sum(valores)/len(valores),4) if valores else None,
    }


def telemetria_analise(casa_id,fora_id,partidas_casa,partidas_fora,partidas_liga,
                      casa_usou_local=False,fora_usou_local=False):
    """Observação passiva com melhor esforço, sempre baseada em inputs existentes."""
    try:
        contexto_casa=list(partidas_casa or [])
        contexto_fora=list(partidas_fora or [])
        liga=list(partidas_liga or [])
        estados=Counter()
        ids=set()
        duplicados=0
        for p in liga:
            if not isinstance(p,dict):
                estados["registos_invalidos"]+=1
                continue
            id_jogo=p.get("id")
            if type(id_jogo) is int:
                if id_jogo in ids:
                    duplicados+=1
                ids.add(id_jogo)
            comprovado=p.get("final_regulamentar_shadow")
            if comprovado is True:
                estados["regulamentar_comprovado"]+=1
            elif comprovado is False:
                estados["regulamentar_nao_comprovado"]+=1
            else:
                estados["estado_sem_flag"]+=1
        return {
            "versao":1,
            "historico_liga_jogos":len(liga),
            "regulamentar_comprovado":estados["regulamentar_comprovado"],
            "regulamentar_nao_comprovado":estados["regulamentar_nao_comprovado"],
            "estado_sem_flag":estados["estado_sem_flag"],
            "ids_duplicados":duplicados,
            "registos_invalidos":estados["registos_invalidos"],
            "forca_oponentes_casa":_resumo_oponentes(
                contexto_casa,liga,casa_id,casa_usou_local,"casa"),
            "forca_oponentes_fora":_resumo_oponentes(
                contexto_fora,liga,fora_id,fora_usou_local,"fora"),
        }
    except (TypeError,KeyError,ValueError,OverflowError,AttributeError):
        return None
