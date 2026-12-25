"""M1 evidence review and R4 conflict veto. Local only, no approved mappings.

M1 counts are descriptive. This review requires prior match days, actual
pre-match observation time, both ordered controlled names, distinct team
IDs and <=5 minutes between kickoffs. Observed conflicts from the entire
archive veto hypotheses, even if the conflicting row is otherwise unusable.
"""
from collections import Counter,defaultdict
from datetime import datetime
from math import isfinite

from fonte_api_football_shadow import TZ
from api_football_mapa_shadow import _id
from api_football_identidade_shadow import _par_controlado,_par,categoria
from odds_identidade_guard import _instante_iso,_normalizar

SENIOR={"ESPN candidata","outras sénior/indeterminadas"}
PAGE_SIZE=10

class ConflictIndex:
    def __init__(self,rows):
        self.events=defaultdict(set);self.events_reverse=defaultdict(set)
        self.leagues=defaultdict(set);self.leagues_reverse=defaultdict(set)
        self.teams=defaultdict(set);self.teams_reverse=defaultdict(set)
        self.identities=defaultdict(set)
        for r in rows:
            a,o=_id(r.get("af")),_id(r.get("op"))
            l,t=_id(r.get("af_liga")),_id(r.get("op_liga"))
            if a and o:
                self.events[a].add(o);self.events_reverse[o].add(a)
            if l and t:
                self.leagues[l].add(t);self.leagues_reverse[t].add(l)
            scope=(l,t,r.get("category"))
            h,f,oh,of=(_id(r.get(k)) for k in ("af_home","af_away","op_home","op_away"))
            if a and o and all((l,t,h,f,oh,of)):
                self.identities[a,o].add((l,t,h,f,oh,of,scope[2]))
            if l and t and isinstance(scope[2],str):
                for x,y in ((h,oh),(f,of)):
                    if x and y:
                        self.teams[scope,x].add(y);self.teams_reverse[scope,y].add(x)

    @staticmethod
    def _contradicts(index,key,value):
        return bool(index.get(key,set())-{value})

    def event_conflict(self,a,o):
        return self._contradicts(self.events,a,o) or self._contradicts(self.events_reverse,o,a)

    def league_conflict(self,l,t):
        return self._contradicts(self.leagues,l,t) or self._contradicts(self.leagues_reverse,t,l)

    def team_conflict(self,scope,x,y):
        return self._contradicts(self.teams,(scope,x),y) or self._contradicts(self.teams_reverse,(scope,y),x)

    def reason(self,j,i):
        a,o=_id(j.get("event_id")),_id(i.get("fixtureId"))
        l,t=_id(j.get("liga_codigo")),_id(i.get("tournamentId"))
        h,f=_id(j.get("casa_id")),_id(j.get("fora_id"))
        oh,of=_id(i.get("participant1Id")),_id(i.get("participant2Id"))
        cat=categoria(j)
        if not all((a,o,l,t,h,f,oh,of)) or h==f or oh==of:
            return "IDs incompletos"
        if self.event_conflict(a,o):return "conflito M1 evento"
        if self.league_conflict(l,t):return "conflito M1 liga"
        if self._contradicts(self.identities,(a,o),(l,t,h,f,oh,of,cat)):
            return "conflito M1 identidade"
        if any(self.team_conflict((l,t,cat),x,y) for x,y in ((h,oh),(f,of))):
            return "conflito M1 equipa"
        return None

    def conflicts(self):
        for label,index in (("evento AF",self.events),("evento OP",self.events_reverse),
                            ("liga AF",self.leagues),("liga OP",self.leagues_reverse),
                            ("equipa AF",self.teams),("equipa OP",self.teams_reverse)):
            for k,values in sorted(index.items(),key=lambda x:str(x[0])):
                if len(values)>1:
                    if isinstance(k,tuple):
                        scope,team=k
                        key=f"{scope[0]}/{scope[1]} {team}"
                    else:key=k
                    yield label,str(key),", ".join(sorted(values)[:4]),len(values)
        for k,values in sorted(self.identities.items()):
            if len(values)>1:
                yield "identidade AF/OP",f"{k[0]}/{k[1]}","identidades diferentes",len(values)

def _valid(r,now):
    try:
        if r["category"] not in SENIOR:return False
        afcat=categoria({"liga":r["af_lname"],"casa":r["af_hname"],"fora":r["af_aname"]})
        opcat=categoria({"liga":r["op_lname"],"casa":r["op_hname"],"fora":r["op_aname"]})
        if afcat not in SENIOR or opcat not in SENIOR:return False
        ids=[_id(r[k]) for k in ("af","op","af_liga","op_liga","af_home","af_away","op_home","op_away")]
        if not all(ids) or ids[4]==ids[5] or ids[6]==ids[7]:return False
        ko=r["af_ko"];opko=_instante_iso(r["op_ko"]);capture=_instante_iso(r["captured"])
        if (type(ko) not in (int,float) or not isfinite(ko) or opko is None or capture is None
                or not capture<min(ko,opko) or abs(ko-opko)>300
                or ko>=now.timestamp() or opko>=now.timestamp() or capture>=now.timestamp()):
            return False
        if not (datetime.fromtimestamp(ko,TZ).date().isoformat()==r["day"]
                ==datetime.fromtimestamp(opko,TZ).date().isoformat()
                and r["day"]<now.date().isoformat()):
            return False
        a=_par_controlado(r["af_hname"],r["af_aname"])
        b=_par_controlado(r["op_hname"],r["op_aname"])
        return a is not None and a==b
    except (ValueError,TypeError,KeyError,OverflowError,OSError):
        return False

def _name(s):
    return " ".join(str(s or "?").split())[:36]

def analyse(rows,now,*,include_audit=False):
    idx=ConflictIndex(rows)
    unique={}
    rejected=Counter()
    audit=[] if include_audit else None
    for r in sorted(rows,key=lambda x:(str(x.get("day","")),str(x.get("captured","")))):
        if not _valid(r,now):
            if audit is not None:audit.append((r,"invalid"))
            rejected["fora da janela/contexto ou dados insuficientes"]+=1
            continue
        a,o,l,t,h,f,oh,of=(_id(r[k]) for k in
            ("af","op","af_liga","op_liga","af_home","af_away","op_home","op_away"))
        cat=r["category"];scope=(l,t,cat)
        if (idx.event_conflict(a,o) or idx.league_conflict(l,t)
                or idx._contradicts(idx.identities,(a,o),(l,t,h,f,oh,of,cat))
                or any(idx.team_conflict(scope,x,y) for x,y in ((h,oh),(f,of)))):
            if audit is not None:audit.append((r,"conflict"))
            rejected["conflito de identidade"]+=1
            continue
        if (a,o) in unique:
            if audit is not None:audit.append((r,"duplicate"))
            rejected["evento já observado"]+=1
            continue
        unique[a,o]=r
        if audit is not None:audit.append((r,"accepted"))
    leagues=defaultdict(list);teams=defaultdict(list)
    for (a,o),r in unique.items():
        l,t=_id(r["af_liga"]),_id(r["op_liga"])
        scope=(l,t,r["category"])
        leagues[scope].append(r)
        for side,an,on in (("home","af_hname","op_hname"),("away","af_aname","op_aname")):
            key=(*scope,_id(r["af_"+side]),_id(r["op_"+side]))
            teams[key].append((r, _name(r[an]),_name(r[on])))
    eligible={}
    for k,rr in leagues.items():
        days=len({r["day"] for r in rr})
        exact=sum(a is not None and a==b for a,b in ((_par(r["af_hname"],r["af_aname"]),_par(r["op_hname"],r["op_aname"])) for r in rr))
        if len(rr)>=6 and days>=3 and exact>=2:
            eligible[k]=(len(rr),days,exact,sum(r.get("country_equal")==1 for r in rr),rr[-1])
    team_review=[]
    for k,entries in teams.items():
        if k[:3] not in eligible:continue
        days=len({r["day"] for r,_,_ in entries})
        if len(entries)>=3 and days>=3:
            r,an,on=entries[-1]
            team_review.append((k,len(entries),days,an,on))
    league_review=sorted(eligible.items(),key=lambda x:(-x[1][0],x[0]))
    team_review.sort(key=lambda x:(-x[1],x[0]))
    result={"unique":len(unique),"rejected":rejected,"leagues":league_review,
            "teams":team_review,"conflicts":list(idx.conflicts())}
    if audit is not None:result["audit"]=audit
    return result

def report(path,view="resumo",page=1,now=None):
    # Local import avoids M1 module import cycles. _history is bounded/read-only.
    from api_football_painel_aliases_shadow import _history
    now=(now or datetime.now(TZ)).astimezone(TZ)
    rows=_history(path)
    lines=["🔎 M1-R — REVISÃO DE IDENTIDADE | OWNER SHADOW",
           "Histórico pré-jogo de dias anteriores, contexto sénior, hora ≤5 min.",
           "Evidência de catálogo, não aprovação de IDs ou odds."]
    if rows is None:return "\n".join(lines+["Arquivo M1 ainda indisponível. Zero pedidos."])
    s=analyse(rows,now)
    lines.append(f"Observações {len(rows)} | eventos aptos {s['unique']} | ligas/contextos {len(s['leagues'])} | equipas {len(s['teams'])} | conflitos {len(s['conflicts'])}")
    if s["rejected"]:
        lines.append("Não usados: "+", ".join(f"{k}: {v}" for k,v in sorted(s["rejected"].items())))
    if view=="resumo":
        explicit=sum(n[3] for _,n in s["leagues"])
        lines.append(f"País explicitamente igual nas evidências de ligas elegíveis: {explicit}.")
        lines.append("Detalhes: /api_football_mapa_revisao ligas 1 | equipas 1 | conflitos 1")
    else:
        entries=s[view]
        pages=max(1,(len(entries)+PAGE_SIZE-1)//PAGE_SIZE)
        lines.append(f"{ {'leagues':'Ligas','teams':'Equipas','conflicts':'Conflitos'}[view]} — página {page}/{pages}")
        if page>pages:lines.append("Página sem registos.")
        for item in entries[(page-1)*PAGE_SIZE:page*PAGE_SIZE]:
            if view=="leagues":
                (l,t,cat),(n,d,e,c,r)=item
                lines.append(f"• AF {l} {_name(r['af_lname'])} ↔ OP {t} {_name(r['op_lname'])}: {n} jogos/{d} dias/{e} exatos | país explícito {c} | {cat}")
            elif view=="teams":
                (l,t,cat,a,o),n,d,an,on=item
                lines.append(f"• Liga {l}/{t}: AF {a} {an} ↔ OP {o} {on} | {n} jogos/{d} dias | {cat}")
            else:
                label,key,values,n=item
                lines.append(f"• {label} {key}: {n} alternativas ({values[:100]})")
        if not entries:lines.append("Nenhum registo nesta vista.")
    lines.append("Zero pedidos. Sem associações aprovadas ou alteração a previsões.")
    return "\n".join(lines)
