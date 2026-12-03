"""Diagnóstico manual OWNER da API-Football (API-Sports), sem integrar modelos.

Comandos: /api_football_status (endpoint /status, quota grátis)
          /api_football_teste (1 chamada /fixtures para a data portuguesa,
                               APENAS após /status válido).
Sem gravação, agendamento, odds, consumo de históricos ou migração de IDs.
Nunca expõe a chave API em logs, mensagens ou exceções.
"""
from datetime import datetime
import os
from zoneinfo import ZoneInfo
import requests

BASE="https://v3.football.api-sports.io"
TZ=ZoneInfo("Europe/Lisbon")


def _inteiro(v):
    if type(v) is int and v >= 0:
        return v
    if isinstance(v,str) and v.isdigit():
        return int(v)
    return None


def _pedir(sessao, path, chave, parametros=None):
    """Só GET ao host fixo; a credencial nunca entra na URL."""
    try:
        r=sessao.get(
            BASE+path, headers={"x-apisports-key":chave},
            params=parametros, timeout=(5,15),
        )
        http=getattr(r,"status_code",None)
        if http!=200:
            return None, f"HTTP {http if type(http) is int else 'indisponível'}"
        dados=r.json()
        if not isinstance(dados,dict):
            return None,"JSON inválido"
        erro=dados.get("errors")
        if erro and erro!=[] and erro!={}:
            # Nunca reemitir mensagens arbitrárias do fornecedor: poderiam
            # conter valores sensíveis. Expor apenas chaves tipadas conhecidas.
            if isinstance(erro,dict):
                if "plan" in erro:
                    return None,"plano não autoriza a consulta/época pedida"
                if "season" in erro or "league" in erro or "last" in erro:
                    return None,"parâmetros de época/liga/filtro rejeitados"
                if "rateLimit" in erro or "requests" in erro:
                    return None,"limite de pedidos atingido"
            return None,"API devolveu erro de acesso, quota ou parâmetros"
        return dados,None
    except (requests.RequestException,TypeError,ValueError,RuntimeError):
        return None,"falha na ligação/resposta"


def _config(chave):
    if not isinstance(chave,str) or not chave.strip():
        return None
    return chave.strip()


def relatorio_api_football(teste=False, agora=None, sessao=None):
    """Lê a credencial APENAS localmente. Não a devolve nem a regista."""
    linhas=[
        "🌐 API-FOOTBALL — TESTE DE ACESSO | OWNER SHADOW",
        "🔒 Sem alterações a V1.2, V1.3, modelos, odds, resultados ou ficheiros.",
    ]
    chave=_config(os.environ.get("API_FOOTBALL_KEY"))
    if chave is None:
        return "\n".join(linhas+[
            "🔴 Variável API_FOOTBALL_KEY não disponível no processo.",
            "ℹ️ Confirmar se a alteração foi aplicada/deploy no Railway.",
        ])
    sessao=sessao or requests.Session()
    status,erro=_pedir(sessao,"/status",chave)
    if erro:
        return "\n".join(linhas+[
            "🔴 /status indisponível: "+erro,
            "⚠️ Não foi feita qualquer consulta de calendário.",
        ])
    d=status.get("response") or {}
    if not isinstance(d,dict):
        return "\n".join(linhas+["🔴 Resposta /status inválida."])
    sub=d.get("subscription") or {}
    req=d.get("requests") or {}
    if not isinstance(sub,dict) or not isinstance(req,dict):
        return "\n".join(linhas+["🔴 Estrutura /status inválida."])
    ativo=sub.get("active") is True
    plano=str(sub.get("plan") or "não indicado")[:40]
    atual=_inteiro(req.get("current"))
    limite=_inteiro(req.get("limit_day"))
    linhas.extend([
        f"🔑 Chave configurada: sim (valor oculto)",
        f"📋 Plano: {plano} | conta ativa: {'sim' if ativo else 'não'}",
        f"📊 Pedidos hoje: {atual if atual is not None else '?'}"
        f" / {limite if limite is not None else '?'}",
        "ℹ️ Consulta /status não conta para a quota diária (documentação API-Sports).",
    ])
    if not teste:
        linhas.append("🔎 Para testar jogos reais: /api_football_teste (1 pedido da quota).")
        return "\n".join(linhas)
    if not ativo:
        return "\n".join(linhas+[
            "⛔ Conta inativa. Calendário não consultado."
        ])
    if limite is None or atual is None or atual>=limite:
        return "\n".join(linhas+[
            "⛔ Quota desconhecida ou esgotada. Calendário não consultado."
        ])
    data=(agora or datetime.now(TZ)).astimezone(TZ).date().isoformat()
    fixtures,erro=_pedir(sessao,"/fixtures",chave,{"date":data})
    linhas.append(f"⚽ Calendário da data portuguesa: {data} (1 chamada)")
    if erro:
        return "\n".join(linhas+[
            f"🔴 /fixtures indisponível: {erro}",
            "⚠️ A chave ativa NÃO prova cobertura da temporada atual.",
        ])
    respostas=fixtures.get("response")
    if not isinstance(respostas,list):
        return "\n".join(linhas+["🔴 Estrutura de fixtures inválida."])
    total=_inteiro(fixtures.get("results"))
    ligas=set()
    exemplos=[]
    completos=0
    for item in respostas:
        if not isinstance(item,dict):
            continue
        liga=item.get("league") or {}
        fixture=item.get("fixture") or {}
        times=item.get("teams") or {}
        if not isinstance(liga,dict) or not isinstance(fixture,dict) or not isinstance(times,dict):
            continue
        codigo=_inteiro(liga.get("id"))
        nome=str(liga.get("name") or "")[:55]
        pais=str(liga.get("country") or "")[:30]
        if codigo is not None:
            ligas.add((codigo,nome,pais))
        home=times.get("home") or {}
        away=times.get("away") or {}
        if all(isinstance(t,dict) and _inteiro(t.get("id")) is not None for t in (home,away)):
            completos+=1
        if len(exemplos)<3 and isinstance(home,dict) and isinstance(away,dict):
            h=str(home.get("name") or "")[:32]
            a=str(away.get("name") or "")[:32]
            if h and a:
                exemplos.append(f"• {h} vs {a} | {nome} ({pais})")
    linhas.extend([
        f"✅ Fixtures recebidos: {len(respostas)}"
        f" (total declarado: {total if total is not None else '?'})",
        f"🏆 Ligas distintas com ID: {len(ligas)}",
        f"🆔 Jogos com IDs de ambas as equipas: {completos}/{len(respostas)}",
    ])
    if exemplos:
        linhas.append("📌 Exemplos da resposta:")
        linhas.extend(exemplos)
    if not respostas:
        linhas.append(
            "⚠️ Sem jogos nesta data. Pode ser ausência de cobertura no plano/época;"
            " não significa que não existam jogos reais."
        )
    linhas.extend([
        "⚠️ IDs API-Football ≠ IDs ESPN: NÃO misturar snapshots.",
        "⏳ Apenas conectividade verificada; históricos e cobertura ainda não validados.",
    ])
    return "\n".join(linhas)
