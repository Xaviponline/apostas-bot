"""Comando OWNER /lambda_espn_eventos: IDs e sensibilidade pré-jogo ESPN.

Apenas lê snapshots já guardados em disco. É proibido reconstituir eventos
antigos com ESPN atual: IDs/status só são conhecidos quando efetivamente
congelados no snapshot. Não altera modelos, coortes, resultado ou odds.
"""
from collections import Counter, defaultdict
from datetime import datetime
from math import isfinite
from pathlib import Path

from lambda_cobertura_shadow import _captura_pre_jogo, _vetor
from lambda_golos_nb_shadow import PT
from lambda_resultados_shadow import identidade, ler

MAX_LIGAS=8
MAX_EVENTOS=12


def _numero(v):
    if type(v) not in (int,float):
        return None
    numero=float(v)
    return numero if isfinite(numero) else None


def relatorio_lambda_espn_eventos(caminho_snapshots):
    linhas=[
        "🔍 V1.4 — EVENTOS ESPN SUSPEITOS | SHADOW",
        "🔒 Leitura local, zero HTTP, escrita, odds ou novas apostas.",
        "ℹ️ IDs só estão disponíveis nos snapshots capturados COM a nova auditoria.",
        "⚠️ Flag false = SEM prova explícita de final regulamentar; NÃO significa AET confirmado.",
        "⚙️ Sensibilidade: retirar eventos false da BASE ESPN sem tocar no modelo real.",
    ]
    caminho=Path(caminho_snapshots)
    if not caminho.is_file():
        return "\n".join(linhas+["📭 Sem snapshots Lambda."])
    cont=Counter()
    vistos=set()
    eventos={}
    uso=defaultdict(set)
    afetados=Counter()
    deltas=[]
    por_liga=defaultdict(list)
    for reg in ler(caminho):
        if reg.get("versao")!=1 or not _vetor(reg):
            cont["vetor_invalido"]+=1
            continue
        try:
            k=identidade(reg["jogo"],reg["liga_codigo"])
            chave=reg["chave"]
            captura=datetime.fromisoformat(
                str(reg["capturado_em_utc"]).replace("Z","+00:00"))
            if (k is None or type(chave) is not str or not chave
                    or captura.tzinfo is None or captura.utcoffset() is None):
                cont["identidade_invalida"]+=1
                continue
            par=(chave,k)
            if par in vistos:
                cont["duplicado"]+=1
                continue
            vistos.add(par)
            if not _captura_pre_jogo(reg,k):
                cont["captura_tardia"]+=1
                continue
            a=reg.get("auditoria_dados_v1")
            if not isinstance(a,dict):
                cont["sem_auditoria"]+=1
                continue
            espn=a.get("espn")
            if not isinstance(espn,dict):
                cont["sem_auditoria"]+=1
                continue
            novo=espn.get("eventos_espn_v1")
            if not isinstance(novo,dict) or novo.get("versao")!=1:
                cont["auditoria_contagem_sem_ids"]+=1
                if _numero(espn.get("regulamentar_nao_comprovado")):
                    cont["antigos_com_alerta"]+=1
                continue
            cont["com_auditoria_eventos"]+=1
            liga=str(reg["liga_codigo"])
            total=_numero(novo.get("total_eventos_suspeitos"))
            if total is None:
                cont["total_invalido"]+=1
                continue
            if total<=0:
                cont["snapshots_sem_suspeitos"]+=1
                continue
            cont["snapshots_com_suspeitos"]+=1
            afetados[liga]+=1
            lista=novo.get("eventos_relevantes")
            if isinstance(lista,list):
                for event in lista:
                    if not isinstance(event,dict) or type(event.get("id")) is not int:
                        continue
                    ident=(liga,event["id"])
                    eventos[ident]=event
                    uso[ident].add(par)
            omitidos=_numero(novo.get("eventos_omitidos"))
            if omitidos:
                cont["ids_omitidos"]+=int(omitidos)
            s=novo.get("simulacao")
            if not isinstance(s,dict):
                cont["simulacao_invalida"]+=1
                continue
            estado=s.get("estado")
            if estado!="comparavel":
                cont[str(estado or "sem_estado")]+=1
                continue
            delta_l=_numero(s.get("delta_lambda_total"))
            delta_u=_numero(s.get("delta_under35"))
            if delta_l is None or delta_u is None or abs(delta_l)>10 or abs(delta_u)>1:
                cont["simulacao_invalida"]+=1
                continue
            deltas.append((liga,delta_l,delta_u))
            por_liga[liga].append((delta_l,delta_u))
        except (ValueError,TypeError,KeyError,OverflowError,OSError):
            cont["registo_invalido"]+=1

    linhas.append(
        f"📚 Auditorias com IDs: {cont['com_auditoria_eventos']}"
        f" | antigas apenas com contagem: {cont['auditoria_contagem_sem_ids']}"
        f" | anteriores sem auditoria: {cont['sem_auditoria']}"
    )
    if cont["antigos_com_alerta"]:
        linhas.append(f"⚠️ Nas auditorias antigas: {cont['antigos_com_alerta']} snapshots"
                      " com alerta, mas evento original NÃO identificável sem nova captura.")
    linhas.append(
        f"🎯 Novos snapshots com eventos suspeitos: {cont['snapshots_com_suspeitos']}"
        f" | sem suspeitos: {cont['snapshots_sem_suspeitos']}"
        f" | IDs únicos capturados: {len(eventos)}"
    )
    if cont["ids_omitidos"]:
        linhas.append(
            f"⚠️ {cont['ids_omitidos']} referências omitidas pelo limite de IDs"
            " por snapshot; não somar como eventos únicos."
        )
    if not cont["com_auditoria_eventos"]:
        linhas.extend([
            "⏳ Ainda não existem capturas com o nível de detalhe novo.",
            "ℹ️ A análise diária seguinte começará a congelar os IDs e eventuais deltas.",
            "🔒 V1.2/SEL1/V1.3, NB2, 50/50 e 60/40 intocados.",
        ])
        return "\n".join(linhas)

    if eventos:
        linhas.append("🆔 EVENTOS NA BASE ESPN (ID único; referências repetidas são contadas):")
        ranking=sorted(eventos,key=lambda z:(-len(uso[z]),z[0],z[1]))
        for liga,ident in ranking[:MAX_EVENTOS]:
            e=eventos[(liga,ident)]
            tipo="AET/extra indicado" if e.get("indicio_extra") is True else "sem prova regulamentar"
            casa=str(e.get("casa") or "?")[:45]
            fora=str(e.get("fora") or "?")[:45]
            linhas.append(
                f"• {liga} #{ident} | {e.get('data') or '?'}"
                f" | {casa}–{fora} {e.get('placar') or '?'}"
                f" | {e.get('estado') or '?'} | {tipo}"
                f" | em {len(uso[(liga,ident)])} snapshots"
            )
        if len(ranking)>MAX_EVENTOS:
            linhas.append(f"… mais {len(ranking)-MAX_EVENTOS} IDs únicos não apresentados.")
    else:
        linhas.append("🆔 Nenhum ID suspeito preservado nas auditorias detalhadas atuais.")

    linhas.append("📐 SENSIBILIDADE DE λ, retirando todos os eventos sem prova:")
    if deltas:
        n=len(deltas)
        dm=sum(t[1] for t in deltas)/n
        du=sum(t[2] for t in deltas)/n
        linhas.append(
            f"• Reanálises comparáveis: {n}"
            f" | Δ λ total médio {dm:+.3f}"
            f" | Δ prob. Under3.5 médio {du*100:+.2f} pp"
        )
        linhas.append(
            f"• Δ λ total mínimo {min(t[1] for t in deltas):+.3f}"
            f" / máximo {max(t[1] for t in deltas):+.3f}"
        )
        for liga,grupo in sorted(por_liga.items(),key=lambda z:(-len(z[1]),z[0]))[:MAX_LIGAS]:
            linhas.append(
                f"• {liga}: n={len(grupo)}"
                f" | Δλ {sum(x[0] for x in grupo)/len(grupo):+.3f}"
                f" | ΔUnder3.5 {sum(x[1] for x in grupo)/len(grupo)*100:+.2f} pp"
            )
    else:
        linhas.append("• Sem reanálises comparáveis ainda.")
    sem_delta=[
        (s,cont[s]) for s in (
            "amostra_insuficiente_sem_eventos","modelo_sem_amostra_suficiente",
            "nao_comparavel_forma_multicompeticao","probabilidades_invalidas",
            "simulacao_invalida","indisponivel","sem_estado"
        ) if cont[s]
    ]
    if sem_delta:
        linhas.append("⚠️ Sem simulação: "+ "; ".join(f"{n}={v}" for n,v in sem_delta))
    linhas.extend([
        "⚠️ Delta é apenas um cenário sobre os mesmos inputs, NÃO Brier, ROI ou novo modelo.",
        "⚠️ O mesmo evento pode contribuir para várias previsões; amostras dependentes.",
        "🔒 Nenhum evento foi eliminado. Modelos e três validações intactos.",
    ])
    return "\n".join(linhas)
