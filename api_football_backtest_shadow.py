"""Manual retrospective walk-forward API-Football audit; no odds or writes.

Fixed league universe, historical FT only. Last 30% of distinct local match
days per league form the evaluation period, with expanding earlier-day history.
No fitted parameters, selection by score, or claim of prospective validation.
"""
from collections import Counter, defaultdict
from datetime import datetime, timezone
from math import log, isfinite
from time import monotonic
import os
import requests

from fonte_api_football_shadow import _pedir, _config, _inteiro, TZ
from api_football_motor_shadow import _historico, _analise, RESERVE

# Predeclared sample; no selection based on backtest performance.
LIGAS=(39,40,140,141,135,78,61,94,88,179,203,144)
MERCADOS=("Under 2.5 Golos","Under 3.5 Golos","Ambas Marcam","Over 1.5 Golos",
          "Vitória Casa","Empate","Vitória Fora")
MAX_SECONDS=90
MIN_DIAS=20

def _dia(p):
    return datetime.fromtimestamp(p["timestamp"],timezone.utc).astimezone(TZ).date()

def _observados(p):
    h,a=p["golos_casa"],p["golos_fora"]
    return (int(h+a<3),int(h+a<4),int(h>0 and a>0),int(h+a>=2),
            int(h>a),int(h==a),int(h<a))

def _baseline(anteriores):
    totais=[0]*len(MERCADOS)
    for p in anteriores:
        for i,y in enumerate(_observados(p)):
            totais[i]+=y
    n=len(anteriores)
    # Laplace for binary and a coherent Dirichlet prior for 1X2.
    return tuple((v+1)/(n+(2 if i<4 else 3)) for i,v in enumerate(totais))

def _avaliar_liga(hist):
    dias=sorted({_dia(p) for p in hist})
    if len(dias)<MIN_DIAS:
        return [],0,None
    corte=dias[(7*len(dias))//10]
    # The source archive is sorted most recent first. Keep that order for
    # last-N team form, and never expose the target day's results to the model.
    grupos=defaultdict(list)
    for p in hist:
        grupos[_dia(p)].append(p)
    anteriores=[]
    linhas=[]
    tentados=0
    for d in dias:
        hoje=grupos[d]
        if d>=corte:
            baseline=_baseline(anteriores)
            for jogo in hoje:
                tentados+=1
                a=_analise(jogo,anteriores)
                if a is None:
                    continue
                ps=tuple(a["probabilidades"].get(m) for m in MERCADOS)
                if not all(isinstance(p,(int,float)) and isfinite(p) and 0<=p<=1 for p in ps):
                    continue
                linhas.append((ps,baseline,_observados(jogo)))
        anteriores=hoje+anteriores
    return linhas,tentados,corte

def _metricas(linhas,i):
    if not linhas:
        return None
    n=len(linhas)
    bs=sum((p[i]-y[i])**2 for p,b,y in linhas)/n
    ref=sum((b[i]-y[i])**2 for p,b,y in linhas)/n
    def loss(x,y):
        x=min(1-1e-12,max(1e-12,x))
        return -(y*log(x)+(1-y)*log(1-x))
    ll=sum(loss(p[i],y[i]) for p,b,y in linhas)/n
    lr=sum(loss(b[i],y[i]) for p,b,y in linhas)/n
    prev=sum(p[i] for p,b,y in linhas)/n
    real=sum(y[i] for p,b,y in linhas)/n
    return bs,ref,ll,lr,prev,real

def _bins(linhas,i):
    grupos=defaultdict(list)
    for p,b,y in linhas:
        grupos[min(4,int(p[i]*5))].append((p[i],y[i]))
    return [(k,len(v),sum(x for x,_ in v)/len(v),sum(y for _,y in v)/len(v))
            for k,v in sorted(grupos.items())]

def relatorio_backtest_af(agora=None,sessao=None):
    linhas=["🔬 API-FOOTBALL — BACKTEST HISTÓRICO | SHADOW",
            "🔒 Sem odds, picks, escrita, ajustes ou alterações V1.2–V1.4.",
            "📋 Época API 2025 | 12 ligas fixas | últimos 30% dos dias de cada liga.",
            "🧪 Walk-forward: só resultados de dias anteriores ao jogo; baseline frequência da liga."]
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
    usado,lim=_inteiro(req.get("current")),_inteiro(req.get("limit_day"))
    if sub.get("active") is not True or str(sub.get("plan") or "").lower() not in {"pro","ultra","mega"}:
        return "\n".join(linhas+["⛔ Plano pago ativo necessário."])
    if None in (usado,lim) or lim-usado<len(LIGAS)+RESERVE:
        return "\n".join(linhas+["⛔ Quota insuficiente (12 pedidos + reserva)."])
    todas=[]
    por_liga=[]
    erros=Counter()
    consultadas=ft=tentados=0
    deadline=monotonic()+MAX_SECONDS
    for lid in LIGAS:
        if monotonic()>=deadline:
            erros["tempo máximo"]+=1
            break
        consultadas+=1
        dados,err=_pedir(sessao,"/fixtures",chave,{"league":lid,"season":2025})
        if err:
            erros[err]+=1
            if "limite" in err or "plano" in err or "HTTP 429" in err:
                break
            continue
        hist=_historico(dados.get("response"),lid,2025,now)
        if hist is None:
            erros["histórico inválido"]+=1
            continue
        ft+=len(hist)
        rows,n,corte=_avaliar_liga(hist)
        tentados+=n
        if not rows:
            erros["liga sem amostra de teste"]+=1
            continue
        todas.extend(rows)
        nome=hist[0]["liga"][:28]
        m=_metricas(rows,0)
        por_liga.append((lid,nome,len(rows),n,corte,m[0],m[1]))
    linhas.extend([f"📡 Históricos: {consultadas}/{len(LIGAS)} | ligas avaliadas: {len(por_liga)} | FT: {ft}",
                  f"📊 Jogos teste elegíveis: {len(todas)}/{tentados} (restantes sem amostra/resultado válido)"])
    if erros:
        linhas.append("⚠️ "+", ".join(f"{k}: {v}" for k,v in sorted(erros.items())))
    if not todas:
        return "\n".join(linhas+["⛔ Sem amostra para avaliar."])
    linhas.append("📉 Brier e LogLoss (modelo / baseline, menor é melhor) | média prevista vs real:")
    curtos=("Under 2.5","Under 3.5","Ambas","Over 1.5","Casa","Empate","Fora")
    for i,m in enumerate(curtos):
        bs,ref,ll,lr,p,y=_metricas(todas,i)
        linhas.append(f"• {m}: B {bs:.3f}/{ref:.3f} | LL {ll:.3f}/{lr:.3f} | {p:.1%} vs {y:.1%}")
    linhas.append("📊 Under 3.5: calibração por faixa (n | previsto / real):")
    for k,n,p,y in _bins(todas,1):
        linhas.append(f"• {k*20}–{(k+1)*20}%: {n} | {p:.1%}/{y:.1%}")
    linhas.append("🏆 Under 2.5 por liga (n aptos/teste | Brier modelo/base):")
    for lid,nome,n,total,corte,bs,ref in por_liga:
        linhas.append(f"• {lid} {nome}: {n}/{total} | {bs:.3f}/{ref:.3f} | corte {corte:%m-%d}")
    linhas.extend(["⚠️ Estudo retrospetivo com arquivo atual, sujeito a revisões; não é validação prospetiva.",
                  "⚠️ Sem ROI, CLV ou odds. Sem calibração ajustada ou promoção de modelo."])
    return "\n".join(linhas)
