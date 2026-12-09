"""OD1 direct API-Football odds audit of the frozen P1 panel.

No cross-provider fixture join, no price output/storage, no betting signal.
The pre-match feed is documented as updating every three hours; its update
timestamp is not a per-bookmaker/selection change time or availability proof.
"""
from collections import Counter
from datetime import datetime
from math import isfinite
import os
from pathlib import Path
from time import monotonic

import requests

from fonte_api_football_shadow import TZ,_pedir,_config,_inteiro
from api_football_xg_coverage_shadow import _complete
from api_football_freshness_shadow import _panel
from api_football_backtest_shadow import MERCADOS

MAX_FIXTURES=20
MAX_CALLS=MAX_FIXTURES+1
RESERVE=100
MAX_SECONDS=90
NAMES={
    "Vitória Casa":("Match Winner","Home"),
    "Empate":("Match Winner","Draw"),
    "Vitória Fora":("Match Winner","Away"),
    "Under 1.5 Golos":("Goals Over/Under","Under 1.5"),
    "Over 2.5 Golos":("Goals Over/Under","Over 2.5"),
    "Over 3.5 Golos":("Goals Over/Under","Over 3.5"),
    "1X (Casa ou Empate)":("Double Chance","Home/Draw"),
    "X2 (Empate ou Fora)":("Double Chance","Draw/Away"),
    "Under 2.5 Golos":("Goals Over/Under","Under 2.5"),
    "Under 3.5 Golos":("Goals Over/Under","Under 3.5"),
    "Over 1.5 Golos":("Goals Over/Under","Over 1.5"),
    "Ambas Marcam":("Both Teams Score","Yes"),
}


def _stamp(value):
    if not isinstance(value,str):
        return None
    try:
        dt=datetime.fromisoformat(value.replace("Z","+00:00"))
        return dt.timestamp() if dt.utcoffset() is not None else None
    except (ValueError,TypeError,OverflowError):
        return None


def _odds_rows(raw):
    """Accept documented complete envelopes, including explicitly empty pages."""
    rows=_complete(raw)
    if rows is not None:
        return rows
    if not isinstance(raw,dict) or raw.get("response")!=[] or _inteiro(raw.get("results"))!=0:
        return None
    paging=raw.get("paging")
    if isinstance(paging,dict) and _inteiro(paging.get("total"))==0 and _inteiro(paging.get("current")) in (0,1):
        return []
    return None


def _catalog(raw):
    rows=_odds_rows(raw)
    if rows is None or len(rows)>1000:
        return None
    out={}
    names=set()
    for r in rows:
        if not isinstance(r,dict):
            return None
        i=_inteiro(r.get("id"))
        n=r.get("name")
        if (i is None or i<=0 or i in out or not isinstance(n,str)
                or not n.strip() or len(n)>80 or not n.isprintable() or n.strip().casefold() in names):
            return None
        out[i]=n.strip()
        names.add(n.strip().casefold())
    return out


def _catalog_reason(raw,err):
    """Only safe structural diagnostics; never emit the raw supplier payload."""
    if err:
        return err
    rows=_odds_rows(raw)
    if rows is None:
        return "envelope/paginação não completa"
    if not rows:
        return "catálogo vazio"
    if len(rows)>1000:
        return "catálogo acima do limite local"
    ids,names=set(),set()
    for r in rows:
        if not isinstance(r,dict):
            return "linha inválida"
        i,n=_inteiro(r.get("id")),r.get("name")
        if i is None or i<=0 or not isinstance(n,str) or not n.strip() or len(n)>80 or not n.isprintable():
            return "ID/nome inválido"
        if i in ids:
            return "ID duplicado"
        if n.strip().casefold() in names:
            return "nome duplicado"
        ids.add(i);names.add(n.strip().casefold())
    return "catálogo válido"


def _hard_stop(err):
    return bool(err and any(x in err for x in ("limite","plano","HTTP 429","HTTP 401","HTTP 403")))


def _interesting(name):
    return any(s in name.casefold() for s in ("betano","betclic","pinnacle"))


def _price(value):
    if type(value) not in (int,float,str):
        return False
    try:
        x=float(value)
        return isfinite(x) and 1<x<=1000
    except (ValueError,TypeError,OverflowError):
        return False


def inspect(raw,row,catalog,observed,quotes=None):
    rows=_odds_rows(raw)
    if rows is None:
        return "resposta incompleta",{},None
    if not rows:
        return "sem odds devolvidas",{},None
    if len(rows)!=1 or not isinstance(rows[0],dict):
        return "evento ambíguo",{},None
    data=rows[0]
    f,lg=data.get("fixture"),data.get("league")
    if (not isinstance(f,dict) or not isinstance(lg,dict)
            or _inteiro(f.get("id"))!=row["id"]
            or _inteiro(lg.get("id"))!=row["liga"]
            or _inteiro(lg.get("season"))!=row["season"]
            or _stamp(f.get("date"))!=row["ko"]
            or observed>=row["ko"]):
        return "identidade/horário divergente",{},None
    # The update is for the response, not an individual bookmaker price.
    update=_stamp(data.get("update"))
    age=observed-update if update is not None and update<=observed else None
    books=data.get("bookmakers")
    if not isinstance(books,list):
        return "bookmakers inválidos",{},age
    # If catalogue validation failed, use only the self-described IDs/names
    # of this exact fixture as unverified coverage evidence, never as PT proof.
    if catalog is None:
        catalog=_catalog({"response":books,"results":len(books),"paging":{"current":1,"total":1}})
        if catalog is None:
            return "casas locais ambíguas/inválidas",{},age
    market,label=NAMES[row["market"]]
    result={}
    seen=set()
    for b in books:
        if not isinstance(b,dict):
            return "bookmakers inválidos",{},age
        bid=_inteiro(b.get("id"))
        if bid is None or bid in seen:
            return "bookmaker ambíguo",{},age
        seen.add(bid)
        if bid not in catalog or b.get("name")!=catalog[bid]:
            continue
        bets=b.get("bets")
        if not isinstance(bets,list):
            continue
        targets=[x for x in bets if isinstance(x,dict) and x.get("name")==market]
        if len(targets)!=1 or not isinstance(targets[0].get("values"),list):
            continue
        values=[x for x in targets[0]["values"] if isinstance(x,dict) and x.get("value")==label]
        if len(values)==1 and _price(values[0].get("odd")):
            result[bid]=catalog[bid]
            if quotes is not None:
                quotes[bid]=float(values[0]["odd"])
    return "mercado identificado" if result else "mercado não identificado",result,age


def _sample(path,now):
    rows=_panel(path,now.date().isoformat())
    out=[]
    seen=set()
    if not isinstance(rows,list):
        return []
    for r in rows:
        if not isinstance(r,dict):
            continue
        mid=r.get("market")
        if (type(mid) is not int or not 0<=mid<len(MERCADOS)
                or any(type(r.get(k)) is not int or r[k]<=0 for k in ("id","liga","season"))
                or any(type(r.get(k)) not in (int,float) or not isfinite(r[k]) for k in ("ko","captured"))
                or not r["captured"]<=now.timestamp()<r["ko"]
                or r["id"] in seen):
            continue
        seen.add(r["id"])
        target=MERCADOS[mid]
        if target in NAMES:
            out.append(dict(r,market=target))
    return out[:MAX_FIXTURES]


def audit(path,now=None,session=None,clock=None):
    clock=clock or (lambda:datetime.now(TZ))
    now=(now or clock()).astimezone(TZ)
    title="🔎 OD1 — ODDS NATIVAS API-FOOTBALL | OWNER SHADOW"
    lines=[title,"Painel P1 congelado de hoje; IDs AF diretos, sem OddsPapi.",
           "Sem preços publicados, VALUE ou alterações oficiais."]
    key=_config(os.environ.get("API_FOOTBALL_KEY"))
    if not key:
        return "\n".join(lines+["Sem credencial."])
    session=session or requests.Session()
    status,err=_pedir(session,"/status",key)
    d=status.get("response") if isinstance(status,dict) else None
    sub=d.get("subscription") if isinstance(d,dict) else None
    q=d.get("requests") if isinstance(d,dict) else None
    used=_inteiro(q.get("current")) if isinstance(q,dict) else None
    cap=_inteiro(q.get("limit_day")) if isinstance(q,dict) else None
    if (err or not isinstance(sub,dict) or sub.get("active") is not True
            or str(sub.get("plan") or "").lower() not in ("pro","ultra","mega")
            or used is None or cap is None or cap-used<MAX_CALLS+RESERVE):
        return "\n".join(lines+["Quota/conta não verificadas. Zero pedidos pagos."])
    start=monotonic()
    raw,err=_pedir(session,"/odds/bookmakers",key)
    catalog=None if err else _catalog(raw)
    if _hard_stop(err):
        return "\n".join(lines+["Catálogo: "+_catalog_reason(raw,err)+". Paragem por acesso/quota; zero pedidos de odds."])
    if not catalog:
        lines.append("Catálogo não validado: "+_catalog_reason(raw,err)+". Consulta direta em modo diagnóstico; nomes apenas declarados pelo jogo.")
        catalog=None
    else:
        interesting={i:n for i,n in catalog.items() if _interesting(n)}
        lines.append(f"Casas no catálogo: {len(catalog)}; Betano/Betclic/Pinnacle: "+
                     (", ".join(f"{n} ({i})" for i,n in sorted(interesting.items())) or "nenhuma listada"))
    if catalog is None:
        lines.append("Sem validação global do catálogo. Nenhuma ausência ou identidade PT poderá ser concluída.")
    lines.append("Uma designação genérica não comprova a versão Portugal.")
    rows=_sample(path,now) if path is not None and Path(path).is_file() else []
    calls=1
    counts=Counter()
    by_book=Counter()
    fresh_book=Counter()
    fresh=0
    for r in rows:
        t=clock().astimezone(TZ)
        if monotonic()-start>=MAX_SECONDS or t.date()!=now.date():
            break
        if t.timestamp()>=r["ko"]:
            counts["janela perdida"]+=1
            continue
        calls+=1
        data,err=_pedir(session,"/odds",key,{"fixture":r["id"]})
        observed=clock().timestamp()
        state,books,age=("falha técnica",{},None) if err else inspect(data,r,catalog,observed)
        counts[state]+=1
        by_book.update(books.items())
        recent=age is not None and age<=3600
        if recent and books:
            fresh+=1
            fresh_book.update(books.items())
        named=[n for n in books.values() if _interesting(n)]
        lines.append(f"• AF {r['id']} | {r['market']} | {state} ({len(books)} casas)"
                     +(" | "+", ".join(named) if named else "")
                     +(f" | feed {age/60:.0f} min" if age is not None else " | feed sem data válida"))
        if _hard_stop(err):
            break
    lines.append(f"Painel futuro {len(rows)} | odds consultadas {calls-1} | mercado em ≥1 casa {counts['mercado identificado']} | feed ≤60 min {fresh}")
    interesting={(i,n) for i,n in (catalog or {}).items() if _interesting(n)}
    interesting.update((i,n) for i,n in by_book if _interesting(n))
    if interesting:
        lines.append("Casas de interesse: mercado identificado / feed ≤60 min"+ (" (nomes locais não validados):" if catalog is None else ":"))
        lines.extend(f"• {name}: {by_book[i,name]}/{len(rows)} | {fresh_book[i,name]}/{len(rows)}"
                     for i,name in sorted(interesting))
    if catalog is None:
        ids={i for i,n in by_book}
        conflicts=sum(len({n for j,n in by_book if j==i})>1 for i in ids)
        lines.append(f"IDs locais observados {len(ids)} | IDs com nomes divergentes {conflicts}. Evidência não validada globalmente.")
    if counts:
        lines.append("Estados: "+", ".join(f"{k} {v}" for k,v in sorted(counts.items())))
    lines.append(f"Pedidos pagos lógicos {calls}/{MAX_CALLS}; reserva inicial {RESERVE}.")
    lines.append("Atualização do feed não é confirmação do preço ativo, da variante PT ou de frescura por seleção. Sem promoção.")
    return "\n".join(lines)
