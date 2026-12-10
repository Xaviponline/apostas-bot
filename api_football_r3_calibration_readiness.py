"""RC1 preregistered calibration readiness, local and read-only.

No fit is run by this report. Actual fit must be frozen before validation,
with an immutable training manifest and recorded fit time. Historical
settlement timestamps are not stored; do not reconstruct past readiness.
"""
from collections import Counter
from contextlib import closing
from datetime import datetime
from math import exp,isfinite,log
from pathlib import Path

from fonte_api_football_shadow import TZ
from api_football_recovery_auto_shadow import _connect
from api_football_consensus_shadow import MARKETS,_result

VERSION="RC1-intercept-v1"
TRAIN_START=datetime(2026,12,11,tzinfo=TZ)
TRAIN_END=datetime(2027,1,10,tzinfo=TZ)
FIT_START=datetime(2027,1,17,tzinfo=TZ)
VALID_START=datetime(2027,1,25,tzinfo=TZ)
VALID_END=datetime(2027,2,24,tzinfo=TZ)
REVIEW=datetime(2027,3,3,tzinfo=TZ)
MIN_FINAL=200
MIN_DAYS=20
MIN_CLASS=30
RIDGE=20.
MAX_SHIFT=.5

def _numeric(v):
    return type(v) in (int,float) and isfinite(v)

def _valid_capture(r,now):
    if (r["market"] not in MARKETS or not _numeric(r["prob"]) or not 0<r["prob"]<1
            or not all(_numeric(r[k]) for k in ("captured","ko"))
            or not TRAIN_START.timestamp()<=r["captured"]<r["ko"]<TRAIN_END.timestamp()
            or r["captured"]>now.timestamp()):
        return False
    return (datetime.fromtimestamp(r["captured"],TZ).date().isoformat()==r["day"]
            ==datetime.fromtimestamp(r["ko"],TZ).date().isoformat())

def sample(path,now):
    """Fixed training interval, actual current database state only."""
    counts=Counter()
    valid=[]
    if path is None or not Path(path).is_file():
        return counts,valid
    with closing(_connect(path)) as db:
        rows=db.execute("""SELECT * FROM predictions WHERE day>=? AND day<?
            ORDER BY captured,id""",(TRAIN_START.date().isoformat(),TRAIN_END.date().isoformat())).fetchall()
    for r in rows:
        counts["registadas"]+=1
        try:
            if not _valid_capture(r,now):
                counts["inválidas"]+=1
            elif r["state"]=="void":
                counts["anuladas"]+=1
            elif r["state"]=="pending":
                counts["pendentes"]+=1
            else:
                y=_result(r,now)
                if y is None:
                    counts["inválidas"]+=1
                else:
                    valid.append((dict(r),y))
        except (TypeError,ValueError,OverflowError,OSError):
            counts["inválidas"]+=1
    counts["finais"]=len(valid)
    counts["dias"]=len({r["day"] for r,y in valid})
    counts["positivos"]=sum(y for r,y in valid)
    counts["negativos"]=len(valid)-counts["positivos"]
    return counts,valid

def gate(counts,now):
    return (FIT_START<=now<VALID_START and counts["finais"]>=MIN_FINAL
            and counts["dias"]>=MIN_DAYS
            and min(counts["positivos"],counts["negativos"])>=MIN_CLASS
            and counts["pendentes"]==counts["inválidas"]==0)

def _logit(p):
    if not _numeric(p) or not 0<p<1:
        raise ValueError("invalid probability")
    return log(p)-log(1-p)

def _sigmoid(z):
    if z>=0:return 1/(1+exp(-z))
    v=exp(z)
    return v/(1+v)

def apply(p,shift):
    if not _numeric(shift) or abs(shift)>MAX_SHIFT:
        raise ValueError("invalid calibration shift")
    return _sigmoid(_logit(p)+shift)

def fit_intercept(rows):
    """Pure mathematical prototype, NOT called by the live readiness report.
    Fixed ridge penalty and bounded logit intercept. No per-market tuning.
    """
    if len(rows)<MIN_FINAL or any(type(y) is not int or y not in (0,1) for p,y in rows):
        raise ValueError("insufficient or invalid training sample")
    npos=sum(y for p,y in rows)
    if min(npos,len(rows)-npos)<MIN_CLASS:
        raise ValueError("insufficient outcome balance")
    logits=[(_logit(p),y) for p,y in rows]
    def gradient(b):
        return sum(_sigmoid(z+b)-y for z,y in logits)+RIDGE*b
    lo,hi=-MAX_SHIFT,MAX_SHIFT
    for _ in range(60):
        mid=(lo+hi)/2
        if gradient(mid)>0:hi=mid
        else:lo=mid
    return (lo+hi)/2

def report(path,now=None):
    now=(now or datetime.now(TZ)).astimezone(TZ)
    c,_=sample(path,now)
    lines=["🎚 RC1 — PRONTIDÃO DA CALIBRAÇÃO | OWNER SHADOW",
           "Protocolo fixo; ainda sem treino automático ou previsões RC1.",
           "Treino: 11/12/2026–09/01/2027. Janela de eventual ajuste: 17–24/01.",
           "Validação futura: 25/01–23/02/2027; revisão a partir de 03/03.",
           f"Finais {c['finais']}/{MIN_FINAL} | dias {c['dias']}/{MIN_DAYS}",
           f"Acertos {c['positivos']}/{MIN_CLASS} | falhas {c['negativos']}/{MIN_CLASS} (mínimos de cada classe)",
           f"Registadas {c['registadas']} | pendentes {c['pendentes']} | anuladas {c['anuladas']} | inválidas {c['inválidas']}",
           "Ajuste global no logit R3, penalização fixa 20, limite ±0,5; nenhum ajuste por mercado."]
    if now>=VALID_START:
        lines.append("Janela de ajuste encerrada; não reconstruir treino nem iniciar retroativamente.")
    elif gate(c,now):
        lines.append("Gate de treino cumprido neste instante; ajuste e arquivo ainda requerem implementação validada.")
    else:
        lines.append("Gate de treino ainda não cumprido.")
    lines.append("Consulta local. Zero pedidos, sem alterar modelos, odds ou seleção.")
    return "\n".join(lines)
