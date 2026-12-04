"""Frozen H candidate and a separately calibrated HC candidate.

Parameters are fitted only on archive days strictly before cohort activation.
D-style U3.5 weight: middle 30% of historical days; temperatures: last 30%.
Same-day outcomes never enter prediction. Updates to team strength and league
frequencies use prior observed results, not changes to the frozen parameters.
"""
from collections import defaultdict
from math import exp,log,isfinite
from api_football_backtest_shadow import MERCADOS,_dia,_baseline,_observados
from api_football_motor_shadow import _analise
from api_football_forca_shadow import _fit_forca,_lambdas,_score_probs
from api_football_modelos_shadow import _ajustar

VERSION="H1"
TEMPS=(1.,.75,1.25,1.5,2.)
MIN_CAL=30

def _vector(p):
    return len(p)==7 and all(type(x) in (float,int) and isfinite(x) and 0<=x<=1 for x in p)

def _clip(p):
    return min(1-1e-9,max(1e-9,p))

def _temperature(p,t):
    v=_clip(p)
    return 1/(1+exp(-log(v/(1-v))/t))

def _calibrar(p,temps):
    tg,tr=temps
    a=[_temperature(x,tg) for x in p[:4]]
    r=[_clip(x)**(1/tr) for x in p[4:]]
    return tuple(a+[x/sum(r) for x in r])

def _h(a,b,f,w):
    # Avoid inconsistent nested total probabilities.
    u35=max(b[0],w*a[1]+(1-w)*b[1])
    return (b[0],u35,b[2],b[3],*f[4:])

def _pred_base(j,prev,b=None,fit=None):
    a=_analise(j,prev)
    if a is None:
        return None
    p=tuple(a["probabilidades"].get(m) for m in MERCADOS)
    if not _vector(p):
        return None
    b=b if b is not None else _baseline(prev)
    fit=fit if fit is not None else _fit_forca(prev)
    if fit is None:
        return None
    f=_score_probs(*_lambdas(j,fit))
    return p,b,f

def _loss(p,y,i):
    v=_clip(p[i])
    return -(y[i]*log(v)+(1-y[i])*log(1-v))

def _temps(rows):
    if len(rows)<MIN_CAL:
        return (1.,1.)
    tg=min(TEMPS,key=lambda t:sum(_loss(_calibrar(p,(t,1.)),y,i)
                                 for p,y in rows for i in range(4)))
    tr=min(TEMPS,key=lambda t:sum(_loss(_calibrar(p,(1.,t)),y,i)
                                 for p,y in rows for i in range(4,7)))
    return tg,tr

def parametros(hist,cutoff):
    """cutoff is cohort activation local date, never rolling with the test."""
    hist=[p for p in hist if _dia(p)<cutoff]
    dias=sorted({_dia(p) for p in hist})
    if len(dias)<20:
        return {"w":.5,"temps":[1.,1.],"n_d":0,"n_cal":0}
    c1,c2=dias[4*len(dias)//10],dias[7*len(dias)//10]
    grupos=defaultdict(list)
    for p in sorted(hist,key=lambda p:p["timestamp"],reverse=True):
        grupos[_dia(p)].append(p)
    prev=[]
    treino=[]
    cal=[]
    w=None
    for d in dias:
        hoje=grupos[d]
        if d>=c2 and w is None:
            w=_ajustar(treino)[0][0]
        if d>=c1:
            b=_baseline(prev)
            fit=_fit_forca(prev) if d>=c2 else None
            for j in hoje:
                if d<c2:
                    a=_analise(j,prev)
                    if a is None: continue
                    p=tuple(a["probabilidades"].get(m) for m in MERCADOS)
                    if _vector(p): treino.append((p,b,_observados(j)))
                elif fit is not None:
                    r=_pred_base(j,prev,b,fit)
                    if r is not None: cal.append((_h(*r,w),_observados(j)))
        prev=hoje+prev
    return {"w":w if w is not None else .5,"temps":list(_temps(cal)),
            "n_d":len(treino),"n_cal":len(cal)}

def prever(j,hist,params,observado_ate):
    # Exclude target-day and capture-day games (including results whose actual
    # completion time may not be independently known in the archive).
    prev=[p for p in hist if _dia(p)<min(_dia(j),observado_ate)]
    r=_pred_base(j,prev)
    if r is None: return None
    a,b,f=r
    h=_h(a,b,f,params["w"])
    hc=_calibrar(h,params["temps"])
    return {"A":a,"B":b,"F":f,"H":h,"HC":hc}
