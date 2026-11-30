"""Registo prospetivo SHADOW de TODOS os jogos com análise estatística.

Apenas dados calculados na análise existente; não faz pedidos externos,
não altera seleção, odds, probabilidades, CLV ou histórico oficial.
"""
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from estatisticas_espn import EstatisticasESPN


def _chave(jogo):
    # IDs estáveis: evitar colisões entre equipas e datas.
    return "|".join(str(jogo.get(k, "")) for k in
                    ("id", "timestamp", "casa_id", "fora_id", "liga_codigo"))


def criar_registo(analise):
    jogo = analise.get("jogo") or {}
    if not isinstance(jogo, dict):
        return None
    campos = ("lambda_casa", "lambda_fora", "media_liga_casa", "media_liga_fora", "probabilidades")
    if any(analise.get(campo) is None for campo in campos):
        return None
    lc, lf = float(analise["lambda_casa"]), float(analise["lambda_fora"])
    bc, bf = float(analise["media_liga_casa"]), float(analise["media_liga_fora"])
    if min(lc, lf, bc, bf) <= 0:
        return None
    atual = analise["probabilidades"]
    if not isinstance(atual, dict) or any(k not in atual for k in ("Vitória Casa", "Empate", "Vitória Fora")):
        return None
    novo = EstatisticasESPN._probabilidades(.6*lc+.4*bc, .6*lf+.4*bf)
    registo = {
        "versao": 1,
        "capturado_em_utc": datetime.now(timezone.utc).isoformat(),
        "chave": str(analise.get("liga_codigo") or "") + "|" + _chave(jogo),
        "jogo": {k: jogo.get(k) for k in ("id","timestamp","horario","casa_id","fora_id","casa","fora","liga_codigo")},
        "liga_codigo": analise.get("liga_codigo"),
        "lambda_casa": lc, "lambda_fora": lf,
        "media_liga_casa": bc, "media_liga_fora": bf,
        "original_1x2": {k: atual[k] for k in ("Vitória Casa","Empate","Vitória Fora")},
        "alternativa_1x2": {k: novo[k] for k in ("Vitória Casa","Empate","Vitória Fora")},
        "resultado": None,
    }
    # Snapshot apenas de telemetria calculada ANTES do jogo; não serve para
    # escolher apostas, alterar comparadores ou reescrever histórico.
    auditoria_espn = analise.get("auditoria_dados")
    if isinstance(auditoria_espn, dict) and auditoria_espn.get("versao") == 1:
        campos_int = (
            "qualidade", "amostra_casa", "amostra_fora", "amostra_casa_local",
            "amostra_fora_local", "amostra_liga",
        )
        dados = {
            k: analise[k] for k in campos_int
            if type(analise.get(k)) is int and 0 <= analise[k] <= 10000
        }
        for k in ("ppg_casa", "ppg_fora"):
            v = analise.get(k)
            if type(v) in (int,float) and 0 <= v <= 3:
                dados[k] = float(v)
        if analise.get("forma_fonte") == "multicompeticao":
            dados["forma_fonte"] = "multicompeticao"
        # Auditoria ESPN de qualidade: números, não payloads externos nem IDs.
        dados["espn"] = auditoria_espn
        registo["auditoria_dados_v1"] = dados
    # Challenger GOLOS exclusivo de snapshots NOVOS. O original 1X2
    # e o comparador Lambda 60/40 permanecem idênticos.
    try:
        from lambda_golos_nb_shadow import congelar_comparador
        comparador = congelar_comparador(lc, lf, atual)
        if comparador is not None:
            registo["comparador_golos_v1"] = comparador
    except (ValueError, TypeError, KeyError, OverflowError, ArithmeticError):
        # Best-effort: falhas experimentais não bloqueiam snapshots existentes.
        logging.warning("LAMBDA_GOLOS_NB | candidato indisponível, base intacta")
    # Experiência REGRESSÃO GOLOS isolada: congelar SOMENTE capturas novas
    # E kickoffs desde 01/12/2026 00:00 Portugal. NUNCA reescrever snapshots.
    # O 50/50 é diferente do comparador 60/40 já existente para 1X2.
    try:
        from lambda_regressao_futuro_shadow import INICIO as INICIO_5050, congelar_regressao
        captura = datetime.fromisoformat(registo["capturado_em_utc"])
        ts_jogo = jogo.get("timestamp")
        if (type(ts_jogo) in (float, int)
                and captura >= INICIO_5050
                and datetime.fromtimestamp(ts_jogo, timezone.utc) >= INICIO_5050):
            comparador = congelar_regressao(lc, lf, bc, bf, atual)
            if comparador is not None:
                registo["comparador_regressao_golos_v1"] = comparador
    except (ValueError, TypeError, KeyError, OverflowError, ArithmeticError):
        logging.warning("LAMBDA_REGRESSAO_5050 | candidato indisponível, base intacta")
    return registo


def guardar_registos(caminho, analises):
    """Append-only, deduplicado; falhas são isoladas da análise principal."""
    destino = Path(caminho)
    from collections import Counter
    motivos = Counter()
    novos = []
    for a in analises:
        try:
            r = criar_registo(a)
            if r is not None:
                novos.append(r)
                continue
            ausentes = [k for k in ("lambda_casa", "lambda_fora", "media_liga_casa", "media_liga_fora", "probabilidades") if a.get(k) is None]
            motivo = "ausentes:" + ",".join(ausentes) if ausentes else "dados_invalidos"
        except (ValueError, TypeError, KeyError, OverflowError, AttributeError):
            motivo = "formato_invalido"
        motivos[motivo] += 1
    if motivos:
        logging.info("LAMBDA_SHADOW | motivos_incompletos=%s", dict(sorted(motivos.items())))
    ignorados = len(analises) - len(novos)
    if ignorados:
        logging.info("LAMBDA_SHADOW | snapshots_incompletos_ignorados=%s | validos=%s", ignorados, len(novos))
    if not novos:
        logging.info("LAMBDA_SHADOW | recebidos=%s | validos=0 | incompletos=%s | duplicados=0 | gravados=0", len(analises), ignorados)
        return 0
    destino.parent.mkdir(parents=True, exist_ok=True)
    existentes = set()
    if destino.exists():
        with destino.open(encoding="utf-8") as f:
            for linha in f:
                try:
                    obj=json.loads(linha)
                    existentes.add(obj.get("chave"))
                except (ValueError,TypeError):
                    continue
    gravados=0
    duplicados=0
    with destino.open("a",encoding="utf-8") as f:
        for reg in novos:
            if reg["chave"] in existentes:
                duplicados += 1
                continue
            f.write(json.dumps(reg,ensure_ascii=False,allow_nan=False)+"\n")
            existentes.add(reg["chave"])
            gravados+=1
    logging.info("LAMBDA_SHADOW | recebidos=%s | validos=%s | incompletos=%s | duplicados=%s | gravados=%s | destino=%s", len(analises), len(novos), ignorados, duplicados, gravados, destino)
    return gravados


def registar_seguro(caminho, analises):
    try:
        return guardar_registos(caminho, analises)
    except (OSError,ValueError,TypeError,KeyError,OverflowError):
        logging.exception("LAMBDA_SHADOW | falha isolada na telemetria")
        return 0
