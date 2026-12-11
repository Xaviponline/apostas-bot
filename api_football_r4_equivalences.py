"""R4-only scoped name equivalences, not persisted provider-ID mappings.

Sources of nomenclature: official Liga Portugal (match/20262027/ligaportugalbetclic/13/1),
Lega Serie A (team/venezia/schedule), Venezia FC (news/presidenza-figc-nota-congiunta-di-cagliari-sassuolo-e-venezia),
Keuken Kampioen Divisie (nieuws/afgelaste-wedstrijden-keuken-kampioen-divisie-opnieuw-ingepland),
Vitesse (news/2026/licentiecommissie-verleent-goedkeuring-aan-sterkhouders-vitesse),
SPFL (league/premiership, clubs/rangers), LPF (categoria/primera), LaLiga (laliga-hypermotion/clubes).
Exact OP spellings are observed in the 2026-12-07 owner gap report, not provider ID proof.
Never change M1/A1/B2/P1, official aliases, or existing snapshot probabilities.
"""
from collections import Counter,defaultdict
from itertools import product
from pathlib import Path

from api_football_identidade_shadow import _par_controlado,_contexto_incompativel,categoria
from api_football_betano_alargado_shadow import _sample,SENIOR
from api_football_mapa_shadow import _id,_safe_pairs
from api_football_m1_review_shadow import ConflictIndex
from api_football_painel_aliases_shadow import _history,_evidence
from odds_identidade_guard import _normalizar,_instante_iso
from fonte_api_football_shadow import TZ
from datetime import datetime

# AF league ID, country, exact AF labels, exact OP labels, directional team variants.
# No wildcard suffix stripping; LaLiga alone is never a Segunda label.
RULES={
    128:("Argentina",("Liga Profesional Argentina","Primera Division"),("Primera LPF",),{}),
    140:("Spain",("La Liga",),("LaLiga",),{}),
    141:("Spain",("Segunda Division",),("LaLiga 2","La Liga 2","LaLiga Hypermotion"),{}),
    89:("Netherlands",("Eerste Divisie",),("Eerste Divisie",),{"Dordrecht":"FC Dordrecht","Vitesse":"Vitesse Arnhem"}),
    94:("Portugal",("Primeira Liga","Liga Portugal"),("Liga Portugal","Primeira Liga"),{"Alverca":"FC Alverca SAD","Moreirense":"Moreirense FC"}),
    135:("Italy",("Serie A",),("Serie A",),{"Venezia":"Venezia FC","Sassuolo":"Sassuolo Calcio"}),
    179:("Scotland",("Premiership",),("Premiership","Scottish Premiership"),{"Hibernian":"Hibernian FC","Rangers":"Glasgow Rangers"}),
}

def _rule(j):
    r=RULES.get(j.get("liga_codigo"))
    if not r:return None
    country,af,op,teams=r
    if _normalizar(j.get("pais"))!=_normalizar(country) or _normalizar(j.get("liga")) not in {_normalizar(x) for x in af}:return None
    if categoria(j) not in SENIOR:return None
    return {_normalizar(x) for x in op},{_normalizar(k):v for k,v in teams.items()}

def _variants(j):
    r=_rule(j)
    h,a=j["casa"],j["fora"]
    out={_par_controlado(h,a)}
    if r:
        _,names=r
        for x,y in product((h,names.get(_normalizar(h),h)),(a,names.get(_normalizar(a),a))):
            out.add(_par_controlado(x,y))
    return out-{None}

def _scoped(j,i):
    r=_rule(j)
    if not r or _contexto_incompativel(j,i):return False
    labels,teams=r
    if _normalizar(i.get("tournamentName")) not in labels:return False
    a=_par_controlado(j["casa"],j["fora"])
    b=_par_controlado(i.get("participant1Name"),i.get("participant2Name"))
    if not a or not b or a[2:]!=b[2:]:return False
    for k,(af,op) in enumerate(((j["casa"],i.get("participant1Name")),(j["fora"],i.get("participant2Name")))):
        if a[k]!=b[k] and _normalizar(teams.get(_normalizar(af)))!=_normalizar(op):return False
    return True

def names_match(j,i,data):
    """For an already accepted scoped pair only: OP payload must repeat the
    catalogue names exactly (normalized accents/case), in the same order."""
    if not _scoped(j,i) or not _scoped(j,data if data.get("tournamentName") else dict(data,tournamentName=i.get("tournamentName"))):return False
    if data.get("tournamentName") and _normalizar(data["tournamentName"])!=_normalizar(i.get("tournamentName")):return False
    return all(_normalizar(i.get(k)) and _normalizar(i.get(k))==_normalizar(data.get(k)) for k in ("participant1Name","participant2Name"))

def _historical_leagues(history,now):
    """Past distinct fixture pairs only; any observed league/fixture conflict vetoes.
    Require six pairs over three dates, at least two exact-name anchors.
    No name guessing or same-day evidence used to reach the threshold.
    """
    af,op,la,lo=defaultdict(set),defaultdict(set),defaultdict(set),defaultdict(set)
    for r in history:
        af[r["af"]].add(r["op"]);op[r["op"]].add(r["af"])
        la[r["af_liga"]].add(r["op_liga"]);lo[r["op_liga"]].add(r["af_liga"])
    groups=defaultdict(dict)
    for r in sorted(history,key=lambda r:(r.get("day",""),r.get("captured",""))):
        if r.get("day","")>=now.date().isoformat() or not r.get("day"):continue
        if len(af[r["af"]])!=1 or len(op[r["op"]])!=1:continue
        lid,tid=r["af_liga"],r["op_liga"]
        if len(la[lid])!=1 or len(lo[tid])!=1 or r.get("category") not in SENIOR:continue
        groups[lid,tid].setdefault((r["af"],r["op"]),r)
    return {k for k,rr in groups.items() if len(rr)>=6 and len({r["day"] for r in rr.values()})>=3
            and sum(r.get("exact")==1 for r in rr.values())>=2}

def pairs(jogos,fixtures,now,alvo,ids_af,m1path,veto=None):
    _,eligible,_,_,_=_sample(jogos,fixtures,now,alvo,ids_af)
    original={j["event_id"]:(j,i) for j,i in eligible}
    try:
        history=_history(m1path)
    except Exception:
        history=None
    # Without readable independent M1 history, retain original B2 only.
    if history is None:return original
    conflicts=ConflictIndex(history)
    def blocked(j,i):
        reason=conflicts.reason(j,i)
        if reason and veto is not None:veto[j['event_id']]=reason
        return bool(reason)
    safe,_=_safe_pairs(jogos,fixtures,now,alvo,ids_af)
    historical=_historical_leagues(history,now)
    raw_ids=Counter(_id(i.get("fixtureId")) for i in fixtures if isinstance(i,dict))
    index=defaultdict(list)
    for i in fixtures:
        if not isinstance(i,dict):continue
        key=_par_controlado(i.get("participant1Name"),i.get("participant2Name"))
        ts=_instante_iso(i.get("startTime"))
        if key and ts is not None and ts>now.timestamp() and datetime.fromtimestamp(ts,TZ).date()==alvo:
            index[key].append((i,ts))
    # Global candidate graph, including broader ±30m ambiguity window.
    # No scoped rule can hide an original name match, duplicate or reused ID.
    graph={};reverse=defaultdict(set)
    for j in jogos:
        aid=j["event_id"]
        edges=[]
        for key in _variants(j):
            for i,ts in index.get(key,[]):
                if abs(ts-j["timestamp"])>1800:continue
                oid=_id(i.get("fixtureId"))
                if not oid:continue
                if _par_controlado(j["casa"],j["fora"])==key or _scoped(j,i):
                    edges.append((i,ts));reverse[oid].add(aid)
        graph[aid]=edges
    proposals={}
    for j in jogos:
        aid=j["event_id"]
        edges=graph.get(aid,[])
        if aid in original or ids_af[aid]!=1 or len(edges)!=1:continue
        i,ts=edges[0]
        oid,tid,oh,oa=(_id(i.get(k)) for k in ("fixtureId","tournamentId","participant1Id","participant2Id"))
        if not all((oid,tid,oh,oa)) or oh==oa or raw_ids[oid]!=1 or len(reverse[oid])!=1:continue
        if abs(ts-j["timestamp"])>300:continue
        # A proven historical league anchor is usable only with both ordered
        # controlled names matching today and current context compatibility.
        historical_exact=((j["liga_codigo"],tid) in historical and categoria(j) in SENIOR
            and not _contexto_incompativel(j,i) and _par_controlado(j["casa"],j["fora"]) is not None
            and _par_controlado(j["casa"],j["fora"])==_par_controlado(i.get("participant1Name"),i.get("participant2Name")))
        if not (_scoped(j,i) or historical_exact):continue
        if blocked(j,i) or _evidence(history,j,i)[1]:continue
        proposals[aid]=(j,i)
    # League ID conflicts from the entire base and proposed batch veto new links.
    la,lo=defaultdict(set),defaultdict(set)
    ta,to=defaultdict(set),defaultdict(set)
    def team(scope,af,op):
        if af is not None and op is not None:
            ta[scope,af].add(op);to[scope,op].add(af)
    for r in safe:
        la[r[4]].add(r[5]);lo[r[5]].add(r[4])
        scope=(r[4],r[5],r[16])
        team(scope,r[6],r[8]);team(scope,r[7],r[9])
    for j,i in proposals.values():
        lid,tid=j["liga_codigo"],_id(i["tournamentId"])
        la[lid].add(tid);lo[tid].add(lid)
        scope=(lid,tid,categoria(j))
        team(scope,j["casa_id"],_id(i["participant1Id"]))
        team(scope,j["fora_id"],_id(i["participant2Id"]))
    out={}
    for aid,(j,i) in original.items():
        edges=graph.get(aid,[])
        oid=_id(i.get("fixtureId"))
        if len(edges)==1 and len(reverse[oid])==1 and not blocked(j,i):
            out[aid]=(j,i)
    for aid,(j,i) in proposals.items():
        lid,tid=j["liga_codigo"],_id(i["tournamentId"])
        scope=(lid,tid,categoria(j))
        consistent=all(len(ta[scope,af])==len(to[scope,op])==1 for af,op in (
            (j["casa_id"],_id(i["participant1Id"])),(j["fora_id"],_id(i["participant2Id"]))))
        if len(la[lid])==len(lo[tid])==1 and consistent:
            out[aid]=(j,i)
    return out
