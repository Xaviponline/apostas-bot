"""R3 candidate W1: opponent-adjusted Poisson with fixed temporal decay.
Same archived FT results, no extra API requests; no change to legacy R3 or H1.
The candidate is not yet a validated replacement for the frozen selection.
"""
from collections import Counter
from math import exp,log,isfinite
from datetime import datetime
from fonte_api_football_shadow import TZ
from api_football_forca_shadow import _lambdas,_score_probs
from api_football_backtest_shadow import MERCADOS

HALF_LIFE=45
MAX_DAYS=180
PSEUDO=8.
VERSION="W1"
MIN_GAMES=20
MIN_TEAM=4
MIN_WEIGHT=2.5

def fit(hist,now,league,season):
    """Fit one shared league model, excluding all capture-day outcomes.
    Decay each fixture by elapsed days; penalise attack and defence toward 1.
    """
    day=now.astimezone(TZ).date()
    obs=[]
    seen=set()
    for p in hist:
        if p["liga_codigo"]!=league or p["season"]!=season:continue
        d=datetime.fromtimestamp(p["timestamp"],TZ).date()
        age=(day-d).days
        if not 1<=age<=MAX_DAYS or p["timestamp"]>=now.timestamp():continue
        if p["event_id"] in seen:raise ValueError("duplicate history")
        seen.add(p["event_id"])
        h,a=p["casa_id"],p["fora_id"]
        gh,ga=p["golos_casa"],p["golos_fora"]
        if h==a or not all(type(g) is int and g>=0 for g in (gh,ga)):raise ValueError("invalid FT")
        w=exp(-log(2)*age/HALF_LIFE)
        obs.append((h,a,gh,ga,w))
    if len(obs)<MIN_GAMES:return None
    sw=sum(r[4] for r in obs)
    if sw<10:return None
    mh=max(.3,sum(gh*w for h,a,gh,ga,w in obs)/sw)
    ma=max(.2,sum(ga*w for h,a,gh,ga,w in obs)/sw)
    teams={t for h,a,gh,ga,w in obs for t in (h,a)}
    matches=Counter();weight=Counter();goals=Counter();conceded=Counter()
    directed=[]
    for h,a,gh,ga,w in obs:
        for t in (h,a):matches[t]+=1;weight[t]+=w
        directed.extend(((h,a,gh,mh,w),(a,h,ga,ma,w)))
    for c,f,g,m,w in directed:goals[c]+=w*g;conceded[f]+=w*g
    attack=dict.fromkeys(teams,1.);defence=dict.fromkeys(teams,1.)
    for _ in range(8):
        den=Counter()
        for c,f,g,m,w in directed:den[c]+=w*m*defence[f]
        attack={t:(goals[t]+PSEUDO)/(den[t]+PSEUDO) for t in teams}
        den=Counter()
        for c,f,g,m,w in directed:den[f]+=w*m*attack[c]
        defence={t:(conceded[t]+PSEUDO)/(den[t]+PSEUDO) for t in teams}
    return {"fit":(mh,ma,attack,defence),"matches":matches,"weight":weight,
            "league":league,"season":season,"day":day,"n":len(obs),"sw":sw}

def predict(j,fitted,now):
    if not fitted or j["liga_codigo"]!=fitted["league"] or j["season"]!=fitted["season"]:return None
    if now.astimezone(TZ).date()!=fitted["day"] or j["timestamp"]<=now.timestamp():return None
    h,a=j["casa_id"],j["fora_id"]
    if h==a or any(fitted["matches"][t]<MIN_TEAM or fitted["weight"][t]<MIN_WEIGHT for t in (h,a)):return None
    lh,la=_lambdas(j,fitted["fit"])
    p=_score_probs(lh,la)
    if len(p)!=7 or not all(isfinite(x) and 0<=x<=1 for x in p):raise ValueError("invalid probabilities")
    probs=dict(zip(MERCADOS,p))
    probs.update({"Over 2.5 Golos":1-p[0],"1X (Casa ou Empate)":p[4]+p[5],"X2 (Empate ou Fora)":p[5]+p[6]})
    return {"version":VERSION,"probabilities":probs,"lh":lh,"la":la,"n":fitted["n"],"weight":fitted["sw"],
            "home_weight":fitted["weight"][h],"away_weight":fitted["weight"][a]}
