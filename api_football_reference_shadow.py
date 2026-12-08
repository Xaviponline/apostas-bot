"""Pinnacle reference research: one bounded pregame observation, never picks.
Account membership alone does not establish price coverage or truth.
"""
from math import isfinite
from datetime import datetime
import json

def listed_pinnacle(sub):
    if not isinstance(sub,dict) or sub.get("is_active") is not True:
        return None
    books,sports=sub.get("bookmakers"),sub.get("sport_ids")
    if not isinstance(books,dict) or not isinstance(sports,list):
        return None
    if 10 not in sports or "pinnacle" not in books:
        return False
    return True if isinstance(books["pinnacle"],dict) else None

def _family(market,j):
    from odds_identidade_guard import _normalizar
    if market in {"Vitória Casa","Vitória Fora","1X (Casa ou Empate)","X2 (Empate ou Fora)"}:
        labels={"home":{"1","home",_normalizar(j["casa"])},
                "draw":{"x","draw","empate"},"away":{"2","away",_normalizar(j["fora"])}}
        chosen={"Vitória Casa":("home",),"Vitória Fora":("away",),
                "1X (Casa ou Empate)":("home","draw"),"X2 (Empate ou Fora)":("draw","away")}[market]
        return {"full time result","match result","1x2"},None,labels,chosen
    if market=="Ambas Marcam":
        return {"both teams to score","both teams score","btts"},None,{"yes":{"yes","sim"},"no":{"no","nao"}},("yes",)
    if market.startswith(("Under ","Over ")):
        line=float(market.split()[1])
        if line not in (1.5,2.5,3.5):return None
        return {"over under full time","total goals","goals over under","match goals"},line,{"under":{"under",f"under {line}"},"over":{"over",f"over {line}"}},(market.split()[0].lower(),)
    return None

def observe(data,j,i,market,catalog,now):
    from odds_identidade_guard import _normalizar,_instante_iso
    from api_football_freshness_shadow import _identity
    from api_football_identidade_shadow import _par_controlado,_contexto_incompativel
    from api_football_r4_equivalences import names_match
    from odds_auditoria import AuditoriaOdds
    identity=_identity(i)
    if not isinstance(data,dict) or not all(identity) or identity[2]==identity[3] or _identity(data)!=identity:
        return "identidade payload não comprovada",None
    if _contexto_incompativel(j,data):return "contexto incompatível",None
    if data.get("sportId") not in (None,10):return "desporto incompatível",None
    if any(not _normalizar(i.get(k)) or _normalizar(i.get(k))!=_normalizar(data.get(k))
           for k in ("participant1Name","participant2Name")):
        return "nomes payload não comprovados",None
    if _par_controlado(j["casa"],j["fora"])!=_par_controlado(data.get("participant1Name"),data.get("participant2Name")) and not names_match(j,i,data):
        return "nomes AF/OP não comprovados",None
    if data.get("tournamentName") and _normalizar(data["tournamentName"])!=_normalizar(i.get("tournamentName")):
        return "liga payload divergente",None
    for item in (i,data):
        stamp=_instante_iso(item.get("startTime"))
        if stamp is None or abs(stamp-j["timestamp"])>300:return "horário divergente",None
    if now.timestamp()>=j["timestamp"]:return "jogo iniciado",None
    family=_family(market,j)
    if family is None:return "mercado fora da referência",None
    names,line,labels,chosen=family
    books=data.get("bookmakerOdds")
    book=books.get("pinnacle") if isinstance(books,dict) else None
    if not isinstance(book,dict):return "Pinnacle ausente",None
    if book.get("bookmakerIsActive") is not True or book.get("suspended") is True:return "Pinnacle inativa/estado desconhecido",None
    markets=book.get("markets")
    if not isinstance(markets,dict) or len(markets)>30000:return "mercados inválidos",None
    candidates=[]
    for mid,m in markets.items():
        meta=catalog.get(str(mid))
        if not isinstance(m,dict) or m.get("marketActive") is not True or not isinstance(meta,dict):continue
        if _normalizar(meta.get("name")) not in names or not meta.get("period") or not AuditoriaOdds._periodo_compativel(meta) or meta.get("playerProp"):continue
        if line is not None and AuditoriaOdds._linha_numero(meta.get("handicap"))!=line:continue
        if line is None and meta.get("handicap") not in (None,0,"0",""):continue
        candidates.append((str(mid),m,meta))
    if len(candidates)!=1:return "mercado ausente/ambíguo",None
    mid,m,meta=candidates[0]
    outcomes=m.get("outcomes")
    if not isinstance(outcomes,dict) or len(outcomes)>30:return "seleções inválidas",None
    prices={};stamps={}
    for oid,o in outcomes.items():
        label=_normalizar(meta.get("outcomes",{}).get(str(oid)))
        keys=[k for k,variants in labels.items() if label in variants]
        players=o.get("players") if isinstance(o,dict) else None
        if not isinstance(players,dict):return "seleções inválidas",None
        active=[p for p in players.values() if isinstance(p,dict) and p.get("active") is True]
        if not active:continue
        if len(active)!=1 or len(keys)!=1 or keys[0] in prices:return "seleções ambíguas",None
        p=active[0]
        if p.get("playerName") or isinstance(p.get("price"),bool):return "preço inválido",None
        try:price=float(p.get("price"))
        except (ValueError,TypeError,OverflowError):return "preço inválido",None
        stamp=_instante_iso(p.get("bookmakerChangedAt") or p.get("changedAt"))
        if not isfinite(price) or not 1<price<1000:return "preço inválido",None
        if stamp is None or not 0<=now.timestamp()-stamp<=3600:return "timestamp fora de 60 min",None
        prices[keys[0]]=price;stamps[keys[0]]=stamp
    if set(prices)!=set(labels):return "mercado incompleto",None
    total=sum(1/x for x in prices.values())
    if not 1<=total<=1.2:return "margem fora do intervalo de referência",None
    p=sum(1/prices[k] for k in chosen)/total
    return "observada",{"prob":p,"overround":total-1,"prices":prices,"changed":stamps,"mid":mid}

def probe(db,r,j,i,odds,catalog,clock,allowed,ctx):
    """Called only after the Betano attempt; one logical request per local day.
    Never changes that attempt, the paper cohort, or any model probability.
    """
    from contextlib import nullcontext
    if db.execute("SELECT 1 FROM reference_pinnacle WHERE day=?",(r["day"],)).fetchone():return
    if getattr(odds,"_papi_pinnacle_listed",None) is not True:return
    if not allowed():return
    if getattr(odds,"_papi_pinnacle_listed",None) is not True:return
    now=clock()
    if now.date().isoformat()!=r["day"] or not 1800<=r["ko"]-now.timestamp()<=3600:return
    with db:
        if not db.execute("INSERT OR IGNORE INTO reference_pinnacle(day,id,attempted,state) VALUES(?,?,?,'running')",
                          (r["day"],r["id"],now.timestamp())).rowcount:return
    state="erro técnico";result=None
    try:
        with (ctx("MANUAL") if callable(ctx) else nullcontext()):
            raw=odds._get_papi("/odds",{"fixtureId":str(i["fixtureId"]),"bookmakers":"pinnacle","oddsFormat":"decimal","language":"en","verbosity":3})
        now=clock()
        if now.date().isoformat()==r["day"] and 1800<=r["ko"]-now.timestamp()<=3600:
            state,result=observe(raw,j,i,r["market"],catalog,now)
        else:state="janela encerrada"
    except Exception:
        pass
    with db:
        db.execute("UPDATE reference_pinnacle SET state=?,observed=?,data=? WHERE day=? AND state='running'",
                   (state,now.timestamp() if result else None,json.dumps(result,allow_nan=False) if result else None,r["day"]))

def report(db,day):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='reference_pinnacle'").fetchone():return ""
    r=db.execute("SELECT id,state,data FROM reference_pinnacle WHERE day=?",(day,)).fetchone()
    if not r:return "Pinnacle: sem amostra nesta janela (acesso/quota/identidade ainda condicionam)."
    if r[1]!="observada":return f"Pinnacle — AF {r[0]}: {r[1]}."
    d=json.loads(r[2])
    return f"Pinnacle — AF {r[0]}: prob. de referência sem margem {d['prob']:.1%} | margem bruta {d['overround']:.1%}. Normalização proporcional; não é probabilidade real nem CLV."
