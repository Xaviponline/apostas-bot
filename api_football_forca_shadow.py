"""AF-only experiment: regularised opponent-adjusted Poisson and low-score correction.
No external packages, prices, persistent training, or production predictions.
"""
from collections import Counter,defaultdict
from datetime import datetime
from math import exp,factorial,isfinite
from time import monotonic
import os
import requests

from fonte_api_football_shadow import _pedir,_config,_inteiro,TZ
from api_football_motor_shadow import _historico,_analise,RESERVE
from api_football_backtest_shadow import LIGAS,MERCADOS,_dia,_baseline,_observados,_metricas
from api_football_modelos_shadow import _mistura,_ajustar

EXTRA=(41,42,136,79,62,89,180,218,119,197,207,113,103,253,71,72,128,95)
UNIVERSO=LIGAS+EXTRA
PSEUDO=8.
RHO=-.08

def _fit_forca(hist):
    """Alternating penalised Poisson rate estimates.
    Separate league home/away intercepts; attack and concession multipliers.
    Gamma-like pseudo exposure/goal shrinkage to 1. No target-day matches.
    """
    if len(hist)<10:
        return None
    mh=max(.3,sum(p["golos_casa"] for p in hist)/len(hist))
    ma=max(.2,sum(p["golos_fora"] for p in hist)/len(hist))
    teams={p[k] for p in hist for k in ("casa_id","fora_id")}
    obs=[(p["casa_id"],p["fora_id"],p["golos_casa"],mh) for p in hist]
    obs.extend((p["fora_id"],p["casa_id"],p["golos_fora"],ma) for p in hist)
    ataque=dict.fromkeys(teams,1.)
    defesa=dict.fromkeys(teams,1.)
    gol_a=Counter()
    gol_d=Counter()
    for c,f,g,m in obs:
        gol_a[c]+=g
        gol_d[f]+=g
    for _ in range(8):
        den=Counter()
        for c,f,g,m in obs:
            den[c]+=m*defesa[f]
        ataque={t:(gol_a[t]+PSEUDO)/(den[t]+PSEUDO) for t in teams}
        den=Counter()
        for c,f,g,m in obs:
            den[f]+=m*ataque[c]
        defesa={t:(gol_d[t]+PSEUDO)/(den[t]+PSEUDO) for t in teams}
    return mh,ma,ataque,defesa

def _lambdas(j,fit):
    mh,ma,a,d=fit
    c,f=j["casa_id"],j["fora_id"]
    return (min(3.8,max(.2,mh*a.get(c,1.)*d.get(f,1.))),
            min(3.8,max(.2,ma*a.get(f,1.)*d.get(c,1.))))

def _score_probs(lh,la,rho=0.):
    """Truncated score distribution, renormalized; fixed DC-style rho.
    It is not a fitted full Dixon-Coles model.
    """
    ph=[exp(-lh)*lh**i/factorial(i) for i in range(13)]
    pa=[exp(-la)*la**i/factorial(i) for i in range(13)]
    result=[0.]*7
    z=0.
    for h,x in enumerate(ph):
        for a,y in enumerate(pa):
            tau=1.
            if (h,a)==(0,0): tau=1-lh*la*rho
            elif (h,a)==(0,1): tau=1+lh*rho
            elif (h,a)==(1,0): tau=1+la*rho
            elif (h,a)==(1,1): tau=1-rho
            p=x*y*tau
            z+=p
            for i,v in enumerate((h+a<3,h+a<4,h>0 and a>0,h+a>=2,h>a,h==a,h<a)):
                if v: result[i]+=p
    return tuple(v/z for v in result)

def _avaliar(hist):
    dias=sorted({_dia(p) for p in hist})
    if len(dias)<20:
        return [],0,0
    c1,c2=dias[4*len(dias)//10],dias[7*len(dias)//10]
    grupos=defaultdict(list)
    for p in sorted(hist,key=lambda p:p["timestamp"],reverse=True):
        grupos[_dia(p)].append(p)
    anteriores=[]
    treino=[]
    teste=[]
    pesos=None
    tentados=0
    for d in dias:
        hoje=grupos[d]
        if d>=c2 and pesos is None:
            pesos,_=_ajustar(treino)
        if d>=c1:
            b=_baseline(anteriores)
            fit=_fit_forca(anteriores) if d>=c2 else None
            for j in hoje:
                if d>=c2: tentados+=1
                a=_analise(j,anteriores)
                if a is None:
                    continue
                p=tuple(a["probabilidades"].get(m) for m in MERCADOS)
                if not all(isinstance(x,(int,float)) and isfinite(x) and 0<=x<=1 for x in p):
                    continue
                y=_observados(j)
                if d<c2:
                    treino.append((p,b,y))
                elif fit is not None:
                    c=_mistura(p,b,(.5,.5))
                    adapt=_mistura(p,b,pesos)
                    e=_mistura(p,b,(.5,1.)) # fixed after previous exploratory report
                    lh,la=_lambdas(j,fit)
                    f=_score_probs(lh,la)
                    g=_score_probs(lh,la,RHO)
                    teste.append((p,b,c,adapt,e,f,g,y))
        anteriores=hoje+anteriores
    return teste,tentados,len(treino)

def _resumo(rows):
    out=[]
    for i,nome in enumerate(("U2.5","U3.5","Ambas","O1.5","Casa","Empate","Fora")):
        m=[_metricas([(r[k],r[1],r[7]) for r in rows],i) for k in range(7)]
        out.append(f"• {nome}: "+" | ".join(f"{'ABCDEFG'[k]} {x[0]:.3f}/{x[2]:.3f}" for k,x in enumerate(m)))
    return out

def relatorio_forca_af(agora=None,sessao=None):
    linhas=["🧪 API-FOOTBALL — FORÇA E MULTIMODELO | SHADOW",
            "🔒 Sem odds, picks, gravação, promoção ou alterações V1.2–V1.4.",
            "📋 API 2026 parcial | 30 ligas fixas | divisão temporal 40/30/30 por liga.",
            "A Poisson atual | B liga | C 50/50 | D adaptativo | E C golos + A 1X2 | F força regularizada | G F + correção baixa pontuação rho=-0.08."]
    now=agora or datetime.now(TZ)
    if now.utcoffset() is None: return "\n".join(linhas+["⛔ Data sem fuso."])
    now=now.astimezone(TZ)
    chave=_config(os.environ.get("API_FOOTBALL_KEY"))
    if not chave: return "\n".join(linhas+["⛔ Chave indisponível."])
    sessao=sessao or requests.Session()
    status,err=_pedir(sessao,"/status",chave)
    if err: return "\n".join(linhas+["⛔ Status: "+err])
    d=status.get("response")
    if not isinstance(d,dict): return "\n".join(linhas+["⛔ Status inválido."])
    sub,req=d.get("subscription"),d.get("requests")
    if not isinstance(sub,dict) or not isinstance(req,dict): return "\n".join(linhas+["⛔ Plano/quota inválidos."])
    used,lim=_inteiro(req.get("current")),_inteiro(req.get("limit_day"))
    if sub.get("active") is not True or str(sub.get("plan") or "").lower() not in {"pro","ultra","mega"}:
        return "\n".join(linhas+["⛔ Plano pago ativo necessário."])
    if None in (used,lim) or lim-used<len(UNIVERSO)+RESERVE:
        return "\n".join(linhas+["⛔ Quota insuficiente (30 pedidos + reserva)."])
    # New leagues first so time cap does not systematically leave them out.
    antigos,novos=[],[]
    erros=Counter()
    tentadas=ft=cal=total=0
    grupos=Counter()
    deadline=monotonic()+120
    for lid in EXTRA+LIGAS:
        if monotonic()>=deadline:
            erros["tempo máximo"]+=1
            break
        tentadas+=1
        raw,err=_pedir(sessao,"/fixtures",chave,{"league":lid,"season":2026})
        if err:
            erros[err]+=1
            if "limite" in err or "plano" in err or "HTTP 429" in err: break
            continue
        hist=_historico(raw.get("response"),lid,2026,now)
        if hist is None:
            erros["histórico inválido"]+=1
            continue
        ft+=len(hist)
        rows,n,c=_avaliar(hist)
        total+=n
        cal+=c
        if not rows:
            erros["liga sem teste elegível"]+=1
            continue
        if lid in EXTRA:
            novos.extend(rows)
            grupos["novas"]+=1
        else:
            antigos.extend(rows)
            grupos["anteriores"]+=1
    linhas.append(f"📡 Históricos: {tentadas}/30 | FT: {ft} | ajuste elegível: {cal} | teste: {len(novos)+len(antigos)}/{total}")
    if erros: linhas.append("⚠️ "+", ".join(f"{k}: {v}" for k,v in sorted(erros.items())))
    linhas.append(f"📊 18 ligas adicionais: {grupos['novas']}/18 avaliadas | {len(novos)} jogos.")
    if novos: linhas.extend(_resumo(novos))
    linhas.append(f"📊 12 ligas anteriores (exploratório): {grupos['anteriores']}/12 avaliadas | {len(antigos)} jogos.")
    if antigos: linhas.extend(_resumo(antigos))
    linhas.extend(["ℹ️ Brier/LogLoss, menor é melhor; mesmas partidas dentro de cada grupo.",
                   "⚠️ E foi definido após o relatório anterior. Novas ligas são transferência retrospetiva, não teste prospetivo.",
                   "⚠️ F usa ajuste iterativo regularizado; G é correção Dixon-Coles com rho fixo, não ajuste completo."])
    return "\n".join(linhas)
