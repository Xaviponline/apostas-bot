"""Diagnóstico OWNER: cobertura das fontes ESPN e força dos adversários.

Consulta exclusivamente snapshots locais já guardados. Telemetria opcional
introduzida em 30/11/2026; snapshots antigos nunca são preenchidos a
posteriori. Não altera modelos, scores, resultados, odds ou gate.
A medida de adversários é um proxy PPG dos rivais que foram enfrentados;
sem n suficiente e sem controle causal, não demonstra força verdadeira.
"""
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from lambda_cobertura_shadow import _captura_pre_jogo, _indices_independentes, _vetor
from lambda_golos_nb_shadow import PT
from lambda_resultados_shadow import identidade, ler

MIN_AMOSTRA_SEGMENTO=15
MAX_LIGAS=7


def _numero(v,limite=100000):
    if type(v) not in (int,float):
        return None
    numero=float(v)
    return numero if 0<=numero<=limite else None


def _bin(v):
    if v < -0.5:
        return "casa_enfrentou_mais_fracos"
    if v > 0.5:
        return "casa_enfrentou_mais_fortes"
    return "sem_diferenca_relevante"


def relatorio_lambda_dados(caminho_snapshots):
    """Auditar telemetria congelada sem HTTP nem escrita."""
    titulo=[
        "🔎 V1.4 — AUDITORIA DE DADOS ESPN E ADVERSÁRIOS | SHADOW",
        "🔒 Apenas leitura local; zero HTTP, odds, escrita ou novas apostas.",
        "ℹ️ Metadados disponíveis só em novas capturas; histórico anterior NÃO reconstruído.",
        "⚠️ Força dos adversários = PPG noutros jogos da liga, calculado pré-jogo.",
    ]
    caminho=Path(caminho_snapshots)
    if not caminho.is_file():
        return "\n".join(titulo+["📭 Sem histórico Lambda."])
    finais,conflitos=_indices_independentes(
        caminho.with_name("lambda_prospectivo_resultados.jsonl"))
    cont=Counter()
    vistos=set()
    dados=[]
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
            cont["prejogo"]+=1
            a=reg.get("auditoria_dados_v1")
            if not isinstance(a,dict):
                cont["sem_telemetria"]+=1
                continue
            espn=a.get("espn")
            if not isinstance(espn,dict) or espn.get("versao")!=1:
                cont["auditoria_invalida"]+=1
                continue
            cont["com_telemetria"]+=1
            dados.append({
                "dia":datetime.fromtimestamp(k[-1],PT).date().isoformat(),
                "liga":str(reg["liga_codigo"]),
                "reg":reg,"a":a,"espn":espn,"par":par,
            })
        except (ValueError,TypeError,KeyError,OverflowError,OSError):
            cont["registo_invalido"]+=1

    titulo.extend([
        f"📚 Previsões pré-jogo únicas: {cont['prejogo']}"
        f" | com auditoria nova: {cont['com_telemetria']}"
        f" | sem auditoria antiga: {cont['sem_telemetria']}",
    ])
    anomalias=[(k,v) for k,v in sorted(cont.items())
              if k not in ("prejogo","com_telemetria","sem_telemetria") and v]
    if anomalias:
        titulo.append("⚠️ Registos excluídos: "+"; ".join(f"{k}={v}" for k,v in anomalias))
    if not dados:
        return "\n".join(titulo+[
            "⏳ Ainda sem capturas novas com telemetria ESPN.",
            "ℹ️ Esperar pela próxima análise automática; não recalcular resultados antigos.",
            "🔒 Três experiências prospetivas intactas.",
        ])
    n=len(dados)
    dias=len({j["dia"] for j in dados})
    ligas=len({j["liga"] for j in dados})
    com_nao_confirmados=sum((_numero(j["espn"].get("regulamentar_nao_comprovado")) or 0)>0
                             for j in dados)
    sem_flag=sum((_numero(j["espn"].get("estado_sem_flag")) or 0)>0 for j in dados)
    ids_dup=sum((_numero(j["espn"].get("ids_duplicados")) or 0)>0 for j in dados)
    local_insuficiente=sum(
        _numero(j["a"].get("amostra_casa_local")) is not None
        and _numero(j["a"].get("amostra_casa_local")) <3
        or _numero(j["a"].get("amostra_fora_local")) is not None
        and _numero(j["a"].get("amostra_fora_local")) <3
        for j in dados
    )
    qualidades=[_numero(j["a"].get("qualidade"),100) for j in dados]
    qualidades=[v for v in qualidades if v is not None]
    titulo.extend([
        f"📅 Com telemetria: {n} snapshots | {dias} dias | {ligas} ligas",
        "🛡️ ESTADO DO HISTÓRICO USADO NO MODELO (contar snapshots, não jogos únicos):",
        f"• Contêm eventos sem final regulamentar comprovado: {com_nao_confirmados}/{n}",
        f"• Contêm eventos sem indicador de final: {sem_flag}/{n}",
        f"• Contêm IDs de eventos duplicados na fonte: {ids_dup}/{n}",
        f"• Local casa ou fora com menos de 3 jogos: {local_insuficiente}/{n}",
        f"• Qualidade da análise: média {sum(qualidades)/len(qualidades):.1f}/100"
        if qualidades else "• Qualidade da análise: indisponível",
    ])
    titulo.append("⚠️ 'Não comprovado' não implica que todos os jogos tenham prolongamento.")
    titulo.append("🏆 BASES ESPN POR COMPETIÇÃO (snapshots, não partidas únicas):")
    por_liga=defaultdict(list)
    for j in dados:
        por_liga[j["liga"]].append(j)
    for liga,grupo in sorted(por_liga.items(),key=lambda x:(-len(x[1]),x[0]))[:MAX_LIGAS]:
        afetados=sum((_numero(j["espn"].get("regulamentar_nao_comprovado")) or 0)>0
                     for j in grupo)
        titulo.append(f"• {liga}: {len(grupo)} snapshots | {afetados} com final não comprovado")

    emparelhados=[]
    rivais_em_falta=0
    for j in dados:
        a=j["espn"]
        casa=a.get("forca_oponentes_casa")
        fora=a.get("forca_oponentes_fora")
        if not isinstance(casa,dict) or not isinstance(fora,dict):
            rivais_em_falta+=1
            continue
        ph=_numero(casa.get("ppg_medio"),3)
        pa=_numero(fora.get("ppg_medio"),3)
        if ph is None or pa is None:
            rivais_em_falta+=1
            continue
        novo=dict(j)
        novo["ppg_casa_adversarios"]=ph
        novo["ppg_fora_adversarios"]=pa
        novo["diferenca"]=ph-pa
        emparelhados.append(novo)
    titulo.extend([
        "⚽ FORÇA DOS ADVERSÁRIOS NA FORMA RECENTE",
        f"• PPG médio dos adversários disponível para ambos os clubes:"
        f" {len(emparelhados)}/{n} | sem cobertura: {rivais_em_falta}",
    ])
    if emparelhados:
        hc=sum(j["ppg_casa_adversarios"] for j in emparelhados)/len(emparelhados)
        af=sum(j["ppg_fora_adversarios"] for j in emparelhados)/len(emparelhados)
        titulo.append(f"• Adversários anteriores: casa média PPG {hc:.2f}"
                      f" | fora média PPG {af:.2f}")
        grupos=defaultdict(list)
        for j in emparelhados:
            grupos[_bin(j["diferenca"])].append(j)
        linhas=[
            ("casa_enfrentou_mais_fracos","Casa enfrentou rivais mais fracos"),
            ("sem_diferenca_relevante","Rivais de força aproximada"),
            ("casa_enfrentou_mais_fortes","Casa enfrentou rivais mais fortes"),
        ]
        for chave,label in linhas:
            grupo=grupos[chave]
            if len(grupo)<MIN_AMOSTRA_SEGMENTO:
                titulo.append(f"• {label}: n={len(grupo)}"
                              f" | amostra insuficiente (<{MIN_AMOSTRA_SEGMENTO})")
                continue
            com_final=[x for x in grupo if x["par"] in finais and x["par"] not in conflitos]
            if not com_final:
                titulo.append(f"• {label}: n={len(grupo)} | finais ESPN exatos: 0")
                continue
            golos_prev=sum(float(x["reg"]["lambda_casa"])+
                            float(x["reg"]["lambda_fora"]) for x in com_final)/len(com_final)
            golos_real=sum(sum(finais[x["par"]]) for x in com_final)/len(com_final)
            titulo.append(f"• {label}: n={len(grupo)}"
                          f" | finais={len(com_final)} | λ {golos_prev:.2f}"
                          f" / golos reais {golos_real:.2f}")
    titulo.extend([
        "⚠️ PPG dos rivais é um proxy, não ajusta a qualidade intrínseca da equipa.",
        "⚠️ Segmentos retrospetivos sobrepõem-se; sem prova causal nem ROI.",
        "🔒 Nada modifica V1.2/SEL1/V1.3, ranking, CLV ou validações futuras.",
    ])
    return "\n".join(titulo)
