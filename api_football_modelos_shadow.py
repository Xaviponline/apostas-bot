"""Independent AF model comparison on a new, partial API season 2026.

Per league: first 40% of match days warm-up, next 30% fit blend weights,
last 30% evaluate. Earlier-day expanding histories only, including for baseline.
No use of 2025 reported test scores to fit weights; no production promotion.
"""
from collections import Counter, defaultdict
from datetime import datetime
from math import isfinite
from time import monotonic
import os
import requests

from fonte_api_football_shadow import _pedir,_config,_inteiro,TZ
from api_football_motor_shadow import _historico,_analise,RESERVE
from api_football_backtest_shadow import LIGAS,MERCADOS,_dia,_baseline,_observados,_metricas

PESOS=(0.,.25,.5,.75,1.)
GRUPOS=((0,1,2,3),(4,5,6))
MIN_CAL=30
SEASON=2026

def _mistura(p,b,w):
    return tuple(w[0 if i<4 else 1]*x+(1-w[0 if i<4 else 1])*b[i] for i,x in enumerate(p))

def _ajustar(rows):
    # One common weight for totals/BTTS, another for coherent 1X2.
    # Brier objective; tie favors simpler baseline. Insufficient data: fixed.
    if len(rows)<MIN_CAL:
        return (.5,.5),False
    pesos=[]
    for grupo in GRUPOS:
        def score(w):
            return sum((w*p[i]+(1-w)*b[i]-y[i])**2 for p,b,y in rows for i in grupo)
        pesos.append(min(PESOS,key=score))
    return tuple(pesos),True

def _comparar_liga(hist):
    dias=sorted({_dia(p) for p in hist})
    if len(dias)<20:
        return [],0,0,(.5,.5),False
    c1,c2=dias[4*len(dias)//10],dias[7*len(dias)//10]
    grupos=defaultdict(list)
    for p in sorted(hist,key=lambda p:p["timestamp"],reverse=True):
        grupos[_dia(p)].append(p)
    anteriores=[]
    treino=[]
    teste=[]
    pesos=None
    ajustado=False
    tentados=0
    for d in dias:
        hoje=grupos[d]
        if d>=c2 and pesos is None:
            pesos,ajustado=_ajustar(treino)
        if d>=c1:
            b=_baseline(anteriores)
            for jogo in hoje:
                if d>=c2:
                    tentados+=1
                a=_analise(jogo,anteriores)
                if a is None:
                    continue
                p=tuple(a["probabilidades"].get(m) for m in MERCADOS)
                if not all(isinstance(x,(int,float)) and isfinite(x) and 0<=x<=1 for x in p):
                    continue
                y=_observados(jogo)
                if d<c2:
                    treino.append((p,b,y))
                else:
                    teste.append((p,b,_mistura(p,b,(.5,.5)),_mistura(p,b,pesos),y))
        anteriores=hoje+anteriores
    return teste,tentados,len(treino),pesos or (.5,.5),ajustado

def relatorio_modelos_af(agora=None,sessao=None):
    linhas=["🧪 API-FOOTBALL — MODELOS ALTERNATIVOS | SHADOW",
            "🔒 Sem odds, picks, gravação ou mudanças V1.2–V1.4.",
            "📋 API 2026 (época em curso) | 12 ligas fixas | 40% histórico inicial / 30% ajuste / 30% teste por dias.",
            "A Poisson | B frequência liga | C mistura 50/50 | D mistura ajustada por liga (pesos fixos no teste)."]
    now=agora or datetime.now(TZ)
    if now.utcoffset() is None:
        return "\n".join(linhas+["⛔ Data sem fuso."])
    now=now.astimezone(TZ)
    chave=_config(os.environ.get("API_FOOTBALL_KEY"))
    if not chave:
        return "\n".join(linhas+["⛔ Chave indisponível."])
    sessao=sessao or requests.Session()
    status,err=_pedir(sessao,"/status",chave)
    if err:
        return "\n".join(linhas+["⛔ Status: "+err])
    d=status.get("response")
    if not isinstance(d,dict):
        return "\n".join(linhas+["⛔ Status inválido."])
    sub,req=d.get("subscription"),d.get("requests")
    if not isinstance(sub,dict) or not isinstance(req,dict):
        return "\n".join(linhas+["⛔ Plano/quota inválidos."])
    used,lim=_inteiro(req.get("current")),_inteiro(req.get("limit_day"))
    if sub.get("active") is not True or str(sub.get("plan") or "").lower() not in {"pro","ultra","mega"}:
        return "\n".join(linhas+["⛔ Plano pago ativo necessário."])
    if None in (used,lim) or lim-used<len(LIGAS)+RESERVE:
        return "\n".join(linhas+["⛔ Quota insuficiente (12 pedidos + reserva)."])
    todas=[]
    detalhes=[]
    erros=Counter()
    tentadas=ft=total=cal=0
    limite=monotonic()+90
    for lid in LIGAS:
        if monotonic()>=limite:
            erros["tempo máximo"]+=1
            break
        tentadas+=1
        raw,err=_pedir(sessao,"/fixtures",chave,{"league":lid,"season":SEASON})
        if err:
            erros[err]+=1
            if "limite" in err or "plano" in err or "HTTP 429" in err:
                break
            continue
        hist=_historico(raw.get("response"),lid,SEASON,now)
        if hist is None:
            erros["histórico inválido"]+=1
            continue
        ft+=len(hist)
        rows,n,c,w,ok=_comparar_liga(hist)
        total+=n
        cal+=c
        if not rows:
            erros["liga sem teste elegível"]+=1
            continue
        todas.extend(rows)
        detalhes.append((lid,len(rows),c,w,ok))
    linhas.append(f"📡 Históricos: {tentadas}/12 | ligas avaliadas: {len(detalhes)} | FT: {ft}")
    linhas.append(f"📊 Ajuste elegível: {cal} | teste elegível: {len(todas)}/{total}")
    if erros:
        linhas.append("⚠️ "+", ".join(f"{k}: {v}" for k,v in sorted(erros.items())))
    if not todas:
        return "\n".join(linhas+["⛔ Sem amostra de teste."])
    linhas.append("📉 Brier / LogLoss por modelo (menor é melhor; mesmos jogos):")
    nomes=("Under 2.5","Under 3.5","Ambas","Over 1.5","Casa","Empate","Fora")
    for i,nome in enumerate(nomes):
        ms=[_metricas([(r[k],r[1],r[4]) for r in todas],i) for k in range(4)]
        linhas.append(f"• {nome}: "+" | ".join(f"{'ABCD'[k]} {m[0]:.3f}/{m[2]:.3f}" for k,m in enumerate(ms)))
    linhas.append("🎚️ Peso Poisson D por liga (golos/1X2; ajuste/teste):")
    for lid,n,c,w,ok in detalhes:
        linhas.append(f"• {lid}: {w[0]:.0%}/{w[1]:.0%} | {c}/{n}"+("" if ok else " | fallback 50/50"))
    linhas.extend(["⚠️ Época parcial; resultados retrospetivos, não confirmação prospetiva.",
                  "⚠️ D é mistura ajustada, não calibração completa; sem seleção automática de vencedor."])
    return "\n".join(linhas)
