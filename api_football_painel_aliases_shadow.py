"""A1 scoped alias hypotheses; no new accepted mappings or odds requests.
Rules are derived from the owner P1 gap report, not external confirmation.
Independent M1 observations are read only; aliases never create evidence.
"""
from collections import Counter,defaultdict
from contextlib import closing
from pathlib import Path
from api_football_painel_shadow import _ro,_same,_short
from api_football_painel_lacunas_shadow import _time,_label,run as run_catalogue
from api_football_identidade_shadow import comparar_catalogos,_par_controlado,_contexto_incompativel,categoria
from api_football_mapa_shadow import _id,_safe_pairs,CAP as M1_CAP
from api_football_betano_alargado_shadow import _sample,SENIOR
from odds_identidade_guard import _normalizar,verificar_hora_fixture
from api_football_contexto_shadow import REGRAS as EARLIER
from fonte_api_football_shadow import TZ

# Country/AF competition ID/OP competition labels; directional name variants.
# LaLiga alone is deliberately NOT a Segunda Division label.
RULES={
 79:("Germany",("2. Bundesliga","Bundesliga 2"),(("SpVgg Greuther Fürth","Greuther Furth"),)),
 94:("Portugal",("Liga Portugal","Primeira Liga"),(("Nacional","Nacional da Madeira"),)),
 95:("Portugal",("Liga Portugal 2","Segunda Liga"),(("Academica","Academica de Coimbra"),)),
 119:("Denmark",("Superliga","Superligaen"),(("Aarhus","AGF Aarhus"),)),
 135:("Italy",("Serie A",),(("Monza","AC Monza"),("Como","Como 1907"))),
 136:("Italy",("Serie B",),(("Cesena","Cesena FC"),("Carrarese","Carrarese Calcio"))),
 141:("Spain",("LaLiga 2","La Liga 2","Segunda Division","LaLiga Hypermotion"),(
     ("Deportivo La Coruna","RC Deportivo de A Coruna"),("Real Sociedad II","Real Sociedad San Sebastian B"),("Leganes","CD Leganes"))),
 179:("Scotland",("Premiership","Scottish Premiership"),(("Aberdeen","Aberdeen FC"),("Dundee Utd","Dundee United"))),
 218:("Austria",("Bundesliga","Austrian Bundesliga"),(("Grazer AK","Grazer AK 1902"),)),
 41:("England",("League One","EFL League One"),(("Peterborough","Peterborough United"),)),
 180:("Scotland",("Championship","Scottish Championship"),(("Morton","Greenock Morton FC"),("Inverness CT","Inverness Caledonian Thistle FC"))),
 40:("England",("Championship","EFL Championship"),(("Bolton","Bolton Wanderers"),("Blackburn","Blackburn Rovers"))),
 61:("France",("Ligue 1",),(("Lille","Lille OSC"),("Auxerre","AJ Auxerre"))),
}
# Earlier scoped hypotheses, not confirmed mappings; union only within
# the identical AF league and country. No change to global canon rules.
def _rules():
    out={}
    for source in (EARLIER,RULES):
        for lid,(country,labels,aliases) in source.items():
            c=_normalizar(country)
            ls={_normalizar(x) for x in labels}
            aa={(_normalizar(x),_normalizar(y)) for x,y in aliases}
            if lid in out:
                pc,pl,pa=out[lid]
                if pc!=c:raise ValueError("rule country conflict")
                ls|=pl;aa|=pa
            out[lid]=(c,ls,aa)
    return out

def _variant(j,i,rule):
    c,labels,aliases=rule
    if _normalizar(j.get("pais"))!=c:return None
    a=_par_controlado(j.get("casa"),j.get("fora"))
    b=_par_controlado(i.get("participant1Name"),i.get("participant2Name"))
    if not a or not b or a[2:]!=b[2:]:return None
    raw=((j.get("casa"),i.get("participant1Name")),(j.get("fora"),i.get("participant2Name")))
    dif=[k for k in (0,1) if a[k]!=b[k]]
    if not dif or any((_normalizar(raw[k][0]),_normalizar(raw[k][1])) not in aliases for k in dif):return None
    return _normalizar(i.get("tournamentName")) in labels

def _history(path):
    if not Path(path).is_file():return None
    with closing(_ro(path)) as db:
        v=db.execute("SELECT v FROM meta WHERE k='version'").fetchone()
        if not v or v[0]!="M1":raise ValueError("M1 incompatible")
        rows=db.execute("SELECT * FROM observations LIMIT ?",(M1_CAP+1,)).fetchall()
        if len(rows)>M1_CAP:raise ValueError("M1 too large")
        return [dict(r) for r in rows]

def _evidence(rows,j,i):
    if rows is None:return "M1 indisponível",False,False
    aid,oid=_id(j["event_id"]),_id(i["fixtureId"])
    lid,tid=j["liga_codigo"],_id(i["tournamentId"])
    for r in rows:
        if ((r["af"]==aid and r["op"]!=oid) or (r["op"]==oid and r["af"]!=aid) or
            (r["af_liga"]==lid and r["op_liga"]!=tid) or (r["op_liga"]==tid and r["af_liga"]!=lid)):
            return "conflito M1 jogo/liga",True,False
    # Distinct AF/OP fixture pairs only; conflicting fixture IDs are excluded.
    af,op=defaultdict(set),defaultdict(set)
    for r in rows:af[r["af"]].add(r["op"]);op[r["op"]].add(r["af"])
    league=[r for r in rows if r["af_liga"]==lid and r["op_liga"]==tid and r["af"]!=aid and
            len(af[r["af"]])==len(op[r["op"]])==1]
    league_keys={(r["af"],r["op"]) for r in league}
    support=[]
    for a,o in ((j["casa_id"],_id(i.get("participant1Id"))),(j["fora_id"],_id(i.get("participant2Id")))):
        if not o:return "IDs equipas OP ausentes",False,False
        events={}
        for r in rows:
            if r["af_liga"]!=lid or r["op_liga"]!=tid or r["category"]!=categoria(j):continue
            for side in ("home","away"):
                x,y=r["af_"+side],r["op_"+side]
                if y and ((x==a and y!=o) or (y==o and x!=a)):return "conflito M1 equipa",True,False
                if x==a and y==o and (r["af"],r["op"]) in league_keys:
                    events.setdefault(r["af"],r["day"])
        support.append((len(events),len(set(events.values()))))
    unique={r["af"]:r for r in league}
    strong=len(unique)>=6 and len({r["day"] for r in unique.values()})>=3 and sum(r["exact"] for r in unique.values())>=2 and all(n>=3 and d>=3 for n,d in support)
    return "M1 equipas "+"/".join(f"{n} jogos/{d} dias" for n,d in support),False,strong

def _tokens(v):
    return set(_normalizar(v).split())-{"fc","cf","sc","ac","afc","fk","club","football","city","town","united","de","da","do","b","ii"}

def _clues(j,index):
    # Exploratory token hints only. Never used by alias validation.
    a,b=_tokens(j["casa"]),_tokens(j["fora"])
    found=[]
    for i,_,d in index:
        if not verificar_hora_fixture(j["timestamp"],i.get("startTime"),True)[0] or _contexto_incompativel(j,i):continue
        if a&_tokens(i.get("participant1Name")) and b&_tokens(i.get("participant2Name")):
            found.append(i)
    return found

def diagnose(panel,jogos,fixtures,now,alvo,ids_af,history,collect=None):
    rules=_rules()
    _,eligible,base,_,_=_sample(jogos,fixtures,now,alvo,ids_af)
    safe,_=_safe_pairs(jogos,fixtures,now,alvo,ids_af)
    controlled=[]
    comparar_catalogos(jogos,fixtures,now,alvo,controlado=True,pares=controlled)
    resolved={j["event_id"] for j,i in controlled}
    used={_id(i.get("fixtureId")) for j,i in controlled}
    eligible_ids={j["event_id"] for j,i in eligible}
    current={j["event_id"]:j for j in jogos}
    ids=Counter(_id(i.get("fixtureId")) for i in fixtures if isinstance(i,dict))
    leagues,reverse=defaultdict(set),defaultdict(set)
    anchors=Counter()
    for r in safe:leagues[r[4]].add(r[5]);reverse[r[5]].add(r[4]);anchors[r[4],r[5]]+=1
    index=[]
    for i in fixtures:
        if not isinstance(i,dict):continue
        d=_time(i)
        if d and d>now and d.astimezone(TZ).date()==alvo and _id(i.get("fixtureId")):
            index.append((i,_normalizar(i.get("tournamentName")),d))
    proposals={};blocked={}
    for j in jogos:
        aid=j["event_id"];rule=rules.get(j["liga_codigo"])
        if aid in resolved or not rule or ids_af[aid]!=1:continue
        cand=[];wrong=[]
        for i,label,d in index:
            if not verificar_hora_fixture(j["timestamp"],i.get("startTime"),True)[0] or _contexto_incompativel(j,i):continue
            result=_variant(j,i,rule)
            if result is True:cand.append(i)
            elif result is False:wrong.append(i)
        if len(cand)!=1:
            if cand:blocked[aid]=("alias ambíguo",f"{len(cand)} candidatos")
            elif wrong:blocked[aid]=("rótulo de liga não autorizado",_label(wrong[0]))
            continue
        i=cand[0];oid=_id(i["fixtureId"]);tid=_id(i.get("tournamentId"))
        if ids[oid]!=1 or oid in used or not tid:
            blocked[aid]=("ID inválido/duplicado/usado",_label(i));continue
        proposals[aid]=i
    reuse=Counter(_id(i["fixtureId"]) for i in proposals.values())
    proposed_leagues,proposed_reverse=defaultdict(set),defaultdict(set)
    for aid,i in proposals.items():
        lid=current[aid]["liga_codigo"];tid=_id(i["tournamentId"])
        proposed_leagues[lid].add(tid);proposed_reverse[tid].add(lid)
    def assess(j,i):
        lid,tid=j["liga_codigo"],_id(i["tournamentId"])
        if reuse[_id(i["fixtureId"])]!=1:return "alias com ID disputado","",False
        if len(leagues[lid]|proposed_leagues[lid])!=1 or len(reverse[tid]|proposed_reverse[tid])!=1:return "alias com conflito de liga","",False
        h,conflict,strong=_evidence(history,j,i)
        if conflict:return "alias com conflito M1",h,False
        if categoria(j) not in SENIOR:return "alias de equipa B/reservas; excluído B2",h,False
        if not _id(i.get("participant1Id")) or not _id(i.get("participant2Id")) or _id(i.get("participant1Id"))==_id(i.get("participant2Id")):
            return "alias sem IDs de equipas comprováveis",h,False
        equal=_normalizar(j.get("liga"))==_normalizar(i.get("tournamentName")) and bool(_normalizar(j.get("liga")))
        if not equal and anchors[lid,tid]<3 and not strong:return "alias sem âncora suficiente",h,False
        return ("alias com suporte M1" if strong else "alias contextual para revisão"),h,True
    if collect is not None:
        for aid,i in proposals.items():
            j=current[aid]
            state,h,ok=assess(j,i)
            if ok:collect(j,i,state)
    states=Counter();lines=[];potential=0
    for r in panel:
        aid=r["id"];j=current.get(aid);detail=""
        if not j or ids_af[aid]!=1 or not _same(r,j):state="AF não reconfirmado"
        elif aid in eligible_ids:state="elegível B2 original"
        elif aid in proposals:
            i=proposals[aid];state,h,ok=assess(j,i);potential+=int(ok)
            detail=_label(i)+("; "+h if h else "")
        elif aid in blocked:state,detail=blocked[aid]
        elif aid in resolved:state="base controlada; não elegível B2"
        else:
            clues=_clues(j,index)
            state="sem alias; pista textual" if clues else "sem alias nem pista textual"
            detail="; ".join(_label(i) for i in clues[:2])
            if len(clues)>2:detail+=f"; +{len(clues)-2} pistas"
        states[state]+=1
        lines.append(f"• {_short(j['casa'])+'–'+_short(j['fora']) if j else 'AF '+str(aid)}: {state}"+(" — "+detail if detail else ""))
    return [f"📆 {alvo} | painel {len(panel)} | base global {base} | elegíveis globais {len(eligible)}",
        f"📚 Regras contextuais {sum(len(r[2]) for r in rules.values())} em {len(rules)} ligas | M1 {'indisponível' if history is None else str(len(history))+' observações'}",
        f"🔗 B2 original {states['elegível B2 original']}/{len(panel)} | hipóteses adicionais aptas para revisão {potential} | potencial condicionado {states['elegível B2 original']+potential}/{len(panel)}",
        "📋 Estados: "+", ".join(f"{k}: {v}" for k,v in sorted(states.items())),*lines,
        "⚠️ Hipóteses testadas na amostra que originou as regras; não constituem validação independente nem novas correspondências elegíveis B2.",
        "🔒 Zero /odds ou /markets; nenhuma regra global, gravação M1 ou aprovação de IDs."]

def run(path,panel_path,m1path,odds,permite,prioridade,arg="",agora=None,sessao=None):
    try:history=_history(m1path)
    except Exception:return "⛔ M1 ilegível/incompatível; auditoria suspensa, zero pedidos."
    return run_catalogue(path,panel_path,odds,permite,prioridade,arg,agora,sessao,
                         diagnostic=lambda p,j,i,n,a,ids:diagnose(p,j,i,n,a,ids,history),
                         title="🧪 A1 — ALIASES CONTEXTUAIS P1 | SHADOW")
