"""OWNER-only read-only probe of publicly published 2026/27 season CSVs.

Source: football-data.co.uk's free England, Spain and Portugal CSV archives.
Nothing enters ESPN or API-Football model inputs; name-based join is NOT attempted.
"""
import csv
from collections import Counter
from datetime import datetime
import io
import os
from zoneinfo import ZoneInfo
import requests
from urllib.parse import urljoin, urlsplit

TZ=ZoneInfo("Europe/Lisbon")
ARCHIVE="https://www.football-data.co.uk/mmz4281/2627/"
COMPETITIONS=(
    ("E0","Inglaterra • Premier League"),
    ("E1","Inglaterra • Championship"),
    ("E2","Inglaterra • League One"),
    ("P1","Portugal • Primeira Liga"),
    ("SP1","Espanha • La Liga"),
)
REQUIRED=("Date","HomeTeam","AwayTeam","FTHG","FTAG","FTR")
MAX_CSV_BYTES=2_000_000

ALLOWED_CSV_HOSTS=frozenset({"football-data.co.uk","www.football-data.co.uk"})
REDIRECT_CODES=frozenset({301,302,303,307,308})
MAX_REDIRECTS=2


def _csv_remoto(sessao,codigo):
    """Segue até 2 redirecionamentos HTTPS apenas para o MESMO CSV oficial.

    Desativa redirect automático; nunca transfere credenciais ou parâmetros
    para destinos desconhecidos; rejeita host, porta, caminho e query inesperados.
    """
    if codigo not in {c for c,_ in COMPETITIONS}:
        return None,"código de liga não autorizado",0
    caminho=f"/mmz4281/2627/{codigo}.csv"
    url=ARCHIVE+codigo+".csv"
    visitados=set()
    saltos=0
    for _ in range(MAX_REDIRECTS+1):
        try:
            destino=urlsplit(url)
            if (destino.scheme!="https" or destino.hostname not in ALLOWED_CSV_HOSTS
                    or destino.username is not None or destino.password is not None
                    or destino.port not in (None,443) or destino.path!=caminho
                    or destino.query or destino.fragment):
                return None,"redirecionamento bloqueado (destino fora do CSV oficial)",saltos
        except ValueError:
            return None,"redirecionamento inválido",saltos
        if url in visitados:
            return None,"redirecionamento repetido",saltos
        visitados.add(url)
        try:
            r=sessao.get(
                url,timeout=(4,12),allow_redirects=False,
                headers={"Accept":"text/csv, text/plain;q=0.9"},
            )
        except (requests.RequestException, OSError):
            return None,"erro ao descarregar CSV",saltos
        http=getattr(r,"status_code",None)
        if http==200:
            return getattr(r,"content",None),None,saltos
        if http not in REDIRECT_CODES:
            return None,f"HTTP {http if type(http) is int else 'indisponível'}",saltos
        if saltos>=MAX_REDIRECTS:
            return None,"redirecionamentos em excesso",saltos
        headers=getattr(r,"headers",None)
        if not isinstance(headers,dict):
            # requests.CaseInsensitiveDict inherits dict, and real headers work.
            try:
                local=headers.get("Location")
            except (AttributeError,TypeError):
                local=None
        else:
            local=headers.get("Location") or headers.get("location")
        if not isinstance(local,str) or not local.strip():
            return None,"HTTP de redirecionamento sem destino",saltos
        url=urljoin(url,local.strip())
        saltos+=1
    return None,"redirecionamentos em excesso",saltos



def _csv_data(valor):
    if not isinstance(valor,str):
        return None
    v=valor.strip().replace("-", "/")
    for pattern in ("%d/%m/%Y","%d/%m/%y","%Y/%m/%d"):
        try:
            return datetime.strptime(v,pattern).date()
        except ValueError:
            continue
    return None


def _int_score(valor):
    if not isinstance(valor,str) or not valor.strip().isdigit():
        return None
    n=int(valor.strip())
    return n if 0<=n<=12 else None


def _parse(csv_bytes,codigo,instante):
    """Schema gate: FT, unique teams/matches, current season, no future games."""
    if type(csv_bytes) is not bytes or len(csv_bytes)>MAX_CSV_BYTES:
        return None,"ficheiro grande ou formato inválido"
    try:
        try:
            texto=csv_bytes.decode("utf-8-sig")
        except UnicodeDecodeError:
            texto=csv_bytes.decode("cp1252")
        rd=csv.DictReader(io.StringIO(texto))
        if not rd.fieldnames:
            return None,"sem cabeçalho"
        campos={c.strip() for c in rd.fieldnames if isinstance(c,str)}
        if not set(REQUIRED).issubset(campos):
            return None,"colunas principais em falta"
        if len(campos)>300:
            return None,"demasiadas colunas"
        validos={}
        exclusoes=Counter()
        freq=Counter()
        equipes=set()
        hoje=instante.astimezone(TZ).date()
        for row_idx,row in enumerate(rd, start=1):
            if row_idx>1500:
                return None,"linhas em excesso"
            if not isinstance(row,dict):
                exclusoes["malformados"]+=1
                continue
            data=_csv_data(row.get("Date"))
            home=str(row.get("HomeTeam") or "").strip()[:100]
            away=str(row.get("AwayTeam") or "").strip()[:100]
            gf=_int_score(row.get("FTHG"))
            ga=_int_score(row.get("FTAG"))
            resultado=str(row.get("FTR") or "").strip().upper()
            div=str(row.get("Div") or "").strip().upper()
            if div and div!=codigo:
                exclusoes["divisão divergente"]+=1
                continue
            if (data is None or not datetime(2026,7,1).date()<=data<hoje or
                    not home or not away or home.casefold()==away.casefold() or
                    gf is None or ga is None or resultado not in {"H","D","A"}):
                exclusoes["incompletos/futuros/antigos"]+=1
                continue
            if (resultado=="H" and gf<=ga or resultado=="D" and gf!=ga
                    or resultado=="A" and gf>=ga):
                exclusoes["resultado incoerente"]+=1
                continue
            chave=(data.isoformat(),home.casefold(),away.casefold())
            if chave in validos:
                exclusoes["duplicados"]+=1
                continue
            validos[chave]=(data,home,away,gf,ga)
            equipes.update((home.casefold(),away.casefold()))
            freq[("home",home.casefold())]+=1
            freq[("away",away.casefold())]+=1
        if not validos:
            return None,"sem jogos FT regulamentares válidos na época 2026/27"
        por_equipa={e:freq["home",e]+freq["away",e] for e in equipes}
        casa_ok=sum(1 for e in equipes if por_equipa[e]>=4 and freq["home",e]>=3)
        fora_ok=sum(1 for e in equipes if por_equipa[e]>=4 and freq["away",e]>=3)
        return {
            "jogos":len(validos),
            "equipas":len(equipes),
            "casa_ok":casa_ok,
            "fora_ok":fora_ok,
            "ultimo":max(x[0] for x in validos.values()).isoformat(),
            "primeiro":min(x[0] for x in validos.values()).isoformat(),
            "exclusoes":exclusoes,
        },None
    except (csv.Error, TypeError, ValueError, UnicodeError, OverflowError):
        return None,"CSV inválido"


def relatorio_csv_historicos(agora=None,sessao=None):
    """At most five manual GETs, no keys/odds/persistence, strict host & size."""
    linhas=[
        "📂 CSV 2026/27 — HISTÓRICOS | OWNER SHADOW",
        "🔒 Apenas leitura; sem APIs pagas, odds, IDs/joins ou snapshots.",
    ]
    instante=agora or datetime.now(TZ)
    if instante.utcoffset() is None:
        return "\n".join(linhas+["⚠️ Data sem fuso horário."])
    instante=instante.astimezone(TZ)
    sessao=sessao or requests.Session()
    total=0
    sucessos=0
    for codigo,nome in COMPETITIONS:
        try:
            data,erro_obter,saltos=_csv_remoto(sessao,codigo)
            if erro_obter:
                linhas.append(f"⚠️ {nome}: {erro_obter}")
                continue
            info,erro=_parse(data,codigo,instante)
            if erro:
                linhas.append(f"⚠️ {nome}: {erro}")
                continue
            sucessos+=1
            total+=info["jogos"]
            linhas.append(
                f"✅ {nome}: {info['jogos']} jogos FT únicos | "
                f"{info['equipas']} equipas"
                f" | redirecionamentos seguros: {saltos}"
            )
            linhas.append(
                f"   ↳ casa >=4/3+: {info['casa_ok']} | fora >=4/3+: {info['fora_ok']}"
                f" | datas {info['primeiro']} a {info['ultimo']}"
            )
            if info["exclusoes"]:
                linhas.append("   ↳ Excluídos: "+", ".join(
                    f"{k} {v}" for k,v in sorted(info["exclusoes"].items())
                ))
        except (requests.RequestException, OSError, TypeError, ValueError):
            linhas.append(f"⚠️ {nome}: erro ao descarregar CSV")
    linhas.extend([
        f"📊 Ligas com dados válidos: {sucessos}/{len(COMPETITIONS)} | "
        f"FT totais somados: {total}",
        "⚠️ Os CSV não contêm os IDs ESPN/API-Football; falta "
        "reconciliação de equipas, horários e provas antes de usar no modelo.",
        "⚠️ Confirmar atualização, integridade e condições de utilização"
        " antes de integração em produção.",
        "🔒 Nada foi armazenado ou usado para gerar previsões.",
    ])
    return "\n".join(linhas)
