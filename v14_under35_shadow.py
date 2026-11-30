"""Auditoria exploratória dos inputs CONGELADOS da coorte V1.3 Under 3.5.

OWNER / SHADOW: zero HTTP, zero escrita. Nunca reconstrói lambdas,
amostras, médias ou proveniência histórica em falta. Só lê a coorte
comercial oficial e o diagnóstico que foi guardado no respetivo snapshot.
"""
from collections import Counter
from math import isfinite

MERCADO = "Under 3.5 Golos"
PAGE_SIZE = 7
FLOATS = (
    "lambda_casa", "lambda_fora", "ppg_casa", "ppg_fora",
    "media_liga_casa", "media_liga_fora",
    "media_modelo_casa_gf", "media_modelo_casa_ga",
    "media_modelo_fora_gf", "media_modelo_fora_ga",
)
AMOSTRAS = (
    "amostra_casa", "amostra_fora", "amostra_casa_local",
    "amostra_fora_local", "amostra_liga",
    "amostra_casa_efetiva", "amostra_fora_efetiva",
)


def _n(valor):
    if type(valor) not in (int, float):
        return None
    numero = float(valor)
    return numero if isfinite(numero) else None


def _positivo_lambda(valor):
    numero = _n(valor)
    return numero if numero is not None and 0 < numero < 10 else None


def _amostra(valor):
    return valor if type(valor) is int and valor >= 0 else None


def _gol(valor):
    return valor if type(valor) is int and 0 <= valor <= 99 else None


def _texto(valor, limite=40):
    return str(valor or "?").replace("\n", " ").replace("\r", " ")[:limite]


def _valor(valor, decimais=2):
    return f"{valor:.{decimais}f}".replace(".", ",") if valor is not None else "?"


def _percent(valor):
    return _valor(valor * 100, 1) + "%" if valor is not None else "?"


def _pares(r):
    """Só compara λ e golos reais quando ambos são válidos neste snapshot."""
    return r["lambda_total"] is not None and r["golos_total"] is not None


def _extrair(registo):
    m = registo.metricas_v13_comercial()
    coorte = m.get("coorte")
    dados = registo.dados.get("previsoes") if isinstance(registo.dados, dict) else None
    if not isinstance(coorte, list) or not isinstance(dados, list):
        raise ValueError("Coorte V1.3 ou snapshots indisponíveis")
    vistos = set()
    casos = []
    for entrada in coorte:
        if not isinstance(entrada, dict):
            raise ValueError("Entrada comercial inválida")
        i = entrada.get("snapshot")
        if type(i) is not int or not 1 <= i <= len(dados) or i in vistos:
            raise ValueError("Referência de snapshot inválida/repetida")
        vistos.add(i)
        p = dados[i - 1]
        if (not isinstance(p, dict) or p.get("modelo_versao") != "V1.2"
                or str(p.get("mercado") or "") != str(entrada.get("mercado") or "")):
            raise ValueError("Coorte e previsão original divergentes")
        if p.get("mercado") != MERCADO:
            continue
        y = entrada.get("resultado_binario")
        if type(y) is not int or y not in (0, 1):
            y = None
        if type(p.get("resultado_binario")) is int and p.get("resultado_binario") in (0, 1):
            if y != p["resultado_binario"]:
                raise ValueError("Resultado da coorte difere do snapshot")
        diag = p.get("diagnostico_modelo")
        diag = diag if isinstance(diag, dict) else {}
        valores = {chave: _n(diag.get(chave)) for chave in FLOATS}
        for chave in ("ppg_casa", "ppg_fora"):
            n = valores[chave]
            if n is not None and not 0 <= n <= 3:
                valores[chave] = None
        for chave in ("media_liga_casa", "media_liga_fora",
                      "media_modelo_casa_gf", "media_modelo_casa_ga",
                      "media_modelo_fora_gf", "media_modelo_fora_ga"):
            n = valores[chave]
            if n is not None and not 0 <= n <= 20:
                valores[chave] = None
        valores["lambda_casa"] = _positivo_lambda(diag.get("lambda_casa"))
        valores["lambda_fora"] = _positivo_lambda(diag.get("lambda_fora"))
        amostras = {chave: _amostra(diag.get(chave)) for chave in AMOSTRAS}
        lc, lf = valores["lambda_casa"], valores["lambda_fora"]
        gc, gf = _gol(p.get("golos_casa")), _gol(p.get("golos_fora"))
        golos = (gc + gf) if gc is not None and gf is not None else None
        if y is not None and golos is not None and (int(golos <= 3) != y):
            raise ValueError("Golos finais incoerentes com o resultado Under 3.5")
        prob = _n(p.get("probabilidade"))
        if prob is not None and not 0 < prob < 1:
            prob = None
        bruta = _n(p.get("probabilidade_bruta"))
        if bruta is not None and not 0 < bruta < 1:
            bruta = None
        qualidade = _n(p.get("qualidade"))
        fonte = (diag.get("forma_fonte")
                 if diag.get("forma_fonte") == "multicompeticao" else None)
        casos.append({
            "idx": i, "data": str(p.get("data_jogo") or ""),
            "casa": _texto(p.get("casa"), 36),
            "fora": _texto(p.get("fora"), 36),
            "liga": _texto(p.get("liga"), 45),
            "liga_codigo": _texto(diag.get("liga_codigo"), 36)
            if diag.get("liga_codigo") else None,
            "y": y, "prob": prob, "bruta": bruta, "qualidade": qualidade,
            "lambda_total": lc + lf if lc is not None and lf is not None else None,
            "golos_total": golos, "gc": gc, "gf": gf,
            "forma": fonte, "valores": valores, "amostras": amostras,
        })
    return m, sorted(casos, key=lambda x: x["idx"])


def _media(numeros):
    return sum(numeros) / len(numeros) if numeros else None


def _resumo_grupo(casos, rotulo):
    concluidos = [c for c in casos if c["y"] in (0, 1)]
    pares = [c for c in concluidos if _pares(c)]
    return (
        f"• {rotulo}: {len(concluidos)} liquidadas"
        f" | λ total {_valor(_media([c['lambda_total'] for c in pares]))}"
        f" vs golos reais {_valor(_media([c['golos_total'] for c in pares]))}"
        f" (pares {len(pares)}/{len(concluidos)})"
    )


def _resumo(m, casos):
    n = len(casos)
    liq = [c for c in casos if c["y"] in (0, 1)]
    ganhos = [c for c in liq if c["y"] == 1]
    perdas = [c for c in liq if c["y"] == 0]
    lambdas = [c for c in casos if c["lambda_total"] is not None]
    locais = [c for c in casos if all(c["amostras"][k] is not None
                                     for k in ("amostra_casa_local", "amostra_fora_local"))]
    origens = [c for c in casos if c["forma"] is not None]
    ppg = [c for c in casos if c["valores"]["ppg_casa"] is not None
           and c["valores"]["ppg_fora"] is not None]
    inputs = [c for c in casos if all(c["valores"][k] is not None for k in (
        "media_liga_casa", "media_liga_fora",
        "media_modelo_casa_gf", "media_modelo_casa_ga",
        "media_modelo_fora_gf", "media_modelo_fora_ga",
    ))]
    ligas = Counter(c["liga_codigo"] for c in casos if c["liga_codigo"])
    probs = [c["prob"] for c in liq if c["prob"] is not None]
    linhas = [
        "🔬 V1.4 UNDER 3.5 — INPUTS ORIGINAIS | SHADOW",
        "🔒 Mesma coorte fixa V1.3, apenas leitura; sem APIs, odds ou novas previsões.",
        f"📚 Under 3.5: {n} entradas da coorte {len(m['coorte'])}/{m.get('alvo', 50)}",
        f"🎯 Liquidadas {len(liq)}/{n} | ✅ {len(ganhos)} | ❌ {len(perdas)}",
        f"📈 Prob. selecionada gravada (média): {_percent(_media(probs))} | n={len(probs)}",
        "",
        "🧩 COBERTURA DA TELEMETRIA HISTÓRICA",
        f"• Lambda casa+fora: {len(lambdas)}/{n} | PPG ambos: {len(ppg)}/{n}",
        f"• Amostras locais casa/fora: {len(locais)}/{n} | médias GF/GA+liga: {len(inputs)}/{n}",
        f"• Origem explicitamente 'multicompeticao': {len(origens)}/{n}",
        "  Ausência da origem ≠ prova de outra fonte.",
        "",
        "⚽ LAMBDA VS GOLOS FINAIS (SÓ PARES VÁLIDOS)",
        _resumo_grupo(ganhos, "Vencedoras"),
        _resumo_grupo(perdas, "Perdedoras"),
        _resumo_grupo(liq, "Todas"),
    ]
    if ligas:
        linhas.append("🏆 Códigos guardados: " + ", ".join(
            f"{k}:{v}" for k, v in ligas.most_common(5)))
    linhas.extend([
        "",
        "ℹ️ λ é do snapshot pré-jogo; golos finais são posteriores e apenas avaliação.",
        "⚠️ Comparação retrospectiva de 13 seleções; NÃO prova causalidade nem melhoria.",
        "⚠️ Dados antigos ausentes não são reconstituídos; qualidade mede cobertura.",
        "🔒 Não recalcula probabilidades, filtros, coorte, CLV, ROI ou gate.",
        "🔎 Detalhe: /v14_under35 1 | /v14_under35 2 | /v14_under35 208",
    ])
    return "\n".join(linhas)


def _pagina(casos, numero):
    total_paginas = max(1, (len(casos) + PAGE_SIZE - 1) // PAGE_SIZE)
    if numero > total_paginas:
        return f"⚪ Só existem {total_paginas} página(s). Usa /v14_under35 {total_paginas}."
    subconjunto = casos[(numero - 1) * PAGE_SIZE: numero * PAGE_SIZE]
    linhas = [
        f"🔬 UNDER 3.5 — λ HISTÓRICO | PÁGINA {numero}/{total_paginas}",
        "🔒 Coorte fixa V1.3; só campos realmente gravados; zero HTTP/escrita.",
    ]
    for c in subconjunto:
        s = "✅" if c["y"] == 1 else "❌" if c["y"] == 0 else "⏳"
        dia = c["data"][8:10] + "/" + c["data"][5:7] if len(c["data"]) == 10 else "?"
        linhas.extend([
            f"#{c['idx']} {dia} {c['casa']} vs {c['fora']} {s}",
            f"  λ casa {_valor(c['valores']['lambda_casa'])} | fora {_valor(c['valores']['lambda_fora'])}"
            f" | total {_valor(c['lambda_total'])} | golos reais {_valor(c['golos_total'], 0)}",
            f"  PPG {_valor(c['valores']['ppg_casa'])}/{_valor(c['valores']['ppg_fora'])}"
            f" | amostra local {c['amostras']['amostra_casa_local'] if c['amostras']['amostra_casa_local'] is not None else '?'}"
            f"/{c['amostras']['amostra_fora_local'] if c['amostras']['amostra_fora_local'] is not None else '?'}"
            f" | fonte {c['forma'] or 'não registada'}",
        ])
    linhas.extend([
        "",
        "ℹ️ Fonte não registada: não inferir origem. λ em falta: não recuperar retroativamente.",
        "🔎 Para todos os inputs de um caso: /v14_under35 NÚMERO_SNAPSHOT",
        "⚠️ Comparação exploratória, não prova edge. Gate V1.3 inalterado.",
    ])
    return "\n".join(linhas)


def _individual(c):
    v, a = c["valores"], c["amostras"]
    linhas = [
        f"🔬 UNDER 3.5 — SNAPSHOT ORIGINAL #{c['idx']}",
        f"⚽ {c['casa']} vs {c['fora']} | {c['data']}",
        f"🏆 {c['liga']} | código {_texto(c['liga_codigo'])}",
        f"🎯 Resultado {'✅ ganhou' if c['y'] == 1 else '❌ perdeu' if c['y'] == 0 else '⏳ pendente'}"
        f" | golos finais {_valor(c['gc'], 0)}-{_valor(c['gf'], 0)}",
        f"📈 Prob. V1.2 gravada {_percent(c['prob'])}"
        f" | prob. bruta gravada {_percent(c['bruta'])}"
        f" | qualidade {_valor(c['qualidade'], 0)}",
        f"⚽ λ casa {_valor(v['lambda_casa'], 3)} | fora {_valor(v['lambda_fora'], 3)}"
        f" | λ total {_valor(c['lambda_total'], 3)}",
        f"📉 PPG casa {_valor(v['ppg_casa'], 3)} | fora {_valor(v['ppg_fora'], 3)}",
        f"📡 Forma: {c['forma'] or 'não registada (NÃO inferir origem)'}",
        "📚 AMOSTRAS GRAVADAS:",
        f"• geral casa/fora: {_valor(a['amostra_casa'], 0)}/{_valor(a['amostra_fora'], 0)}",
        f"• local casa/fora: {_valor(a['amostra_casa_local'], 0)}/{_valor(a['amostra_fora_local'], 0)}",
        f"• efetiva casa/fora: {_valor(a['amostra_casa_efetiva'], 0)}/{_valor(a['amostra_fora_efetiva'], 0)}",
        f"• liga: {_valor(a['amostra_liga'], 0)}",
        "📏 MÉDIAS GRAVADAS (GF=golos marcados; GA=sofridos):",
        f"• casa GF/GA {_valor(v['media_modelo_casa_gf'], 3)}/{_valor(v['media_modelo_casa_ga'], 3)}",
        f"• fora GF/GA {_valor(v['media_modelo_fora_gf'], 3)}/{_valor(v['media_modelo_fora_ga'], 3)}",
        f"• baseline liga casa/fora {_valor(v['media_liga_casa'], 3)}/{_valor(v['media_liga_fora'], 3)}",
        "",
        "⚠️ '?' = não registado/invalidado; NÃO equivale a zero e não é recalculado.",
        "⚠️ O resultado final é posterior ao prognóstico, não prova a sua causa.",
        "🔒 Zero HTTP / zero escrita; ROI, CLV, coorte, motor e gate intactos.",
    ]
    return "\n".join(linhas)


def relatorio_v14_under35(registo, argumento=""):
    """Resumo da coorte ou detalhe paginado/individual, sem efeitos externos."""
    arg = str(argumento or "").strip().lower() or "resumo"
    individual = arg.startswith("snapshot ")
    numero_txt = arg[len("snapshot "):].strip() if individual else arg
    if arg not in ("resumo", "1", "2") and not (
        numero_txt.isascii() and numero_txt.isdecimal()
        and 1 <= len(numero_txt) <= 7 and int(numero_txt) >= 1
    ):
        return "Formato: /v14_under35 [resumo|1|2|SNAPSHOT|snapshot N] — OWNER."
    m, casos = _extrair(registo)
    if arg == "resumo":
        return _resumo(m, casos)
    if not individual and arg in ("1", "2"):
        return _pagina(casos, int(arg))
    numero = int(numero_txt)
    encontrado = next((c for c in casos if c["idx"] == numero), None)
    if encontrado is None:
        return (f"⚪ Snapshot #{numero} não pertence ao Under 3.5 da coorte fixa V1.3."
                " Sem alteração de dados.")
    return _individual(encontrado)
