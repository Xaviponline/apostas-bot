"""Read-only, descriptive R3/W1/mean comparison of captured forecasts.

No retroactive fitting, model selection, odds or change to the CW1 cohort.
The rolling interval is an operational view, not an evaluation gate.
"""
from collections import defaultdict
from contextlib import closing
from datetime import datetime,timedelta
from math import isfinite,log
import json
from pathlib import Path

from fonte_api_football_shadow import TZ
from api_football_recovery_auto_shadow import _connect
from api_football_consensus_shadow import MARKETS,_result

DAYS=14

def _prob(v):
    return type(v) in (float,int) and isfinite(v) and 0<=v<=1

def _pairs(items):
    out={}
    for k,v in items:
        if k in out:raise ValueError("duplicate key")
        out[k]=v
    return out

def _valid(row,now):
    if (row["market"] not in MARKETS or row["w_version"]!="W1"
            or row["captured"]!=row["w_capture"] or not _prob(row["prob"])
            or not all(type(row[k]) in (float,int) and isfinite(row[k]) for k in ("captured","ko"))
            or not row["captured"]<row["ko"]<=now.timestamp()):
        return None
    if not datetime.fromtimestamp(row["captured"],TZ).date().isoformat()==row["day"]==datetime.fromtimestamp(row["ko"],TZ).date().isoformat():
        return None
    try:
        w=json.loads(row["w_probs"],object_pairs_hook=_pairs)[row["market"]]
    except (ValueError,TypeError,KeyError):
        return None
    if not _prob(w):
        return None
    y=_result(row,now)
    if y is None:return None
    p=row["prob"]
    return (p,w,(p+w)/2),y

def _metrics(rows):
    n=len(rows)
    b=[sum((p[i]-y)**2 for p,y in rows)/n for i in range(3)]
    ll=[-sum(log(max(1e-12,p[i] if y else 1-p[i])) for p,y in rows)/n for i in range(3)]
    gap=[sum(p[i]-y for p,y in rows)/n*100 for i in range(3)]
    return b,ll,gap

def report(path,now=None):
    now=(now or datetime.now(TZ)).astimezone(TZ)
    end=now.date()
    start=end-timedelta(days=DAYS)
    title="📐 R3 — COMPARAÇÃO PAREADA | OWNER SHADOW"
    lines=[title,f"Últimos {DAYS} dias de jogos anteriores a {end:%d/%m}. Ordem R3 / W1 / média 50-50.",
           "Descritivo, não gate CW1; menor Brier/LogLoss é melhor."]
    if path is None or not Path(path).is_file():
        return "\n".join(lines+["Ainda sem registos. Zero pedidos."])
    with closing(_connect(path)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='weighted_w1' AND type='table'").fetchone():
            return "\n".join(lines+["W1 ainda sem arquivo. Zero pedidos."])
        rows=db.execute("""SELECT p.*,w.version AS w_version,w.captured AS w_capture,w.probs AS w_probs
            FROM predictions p LEFT JOIN weighted_w1 w ON p.id=w.id
            WHERE p.day>=? AND p.day<? ORDER BY p.day,p.id""",(start.isoformat(),end.isoformat())).fetchall()
    pairs=[];by_day=defaultdict(list);by_market=defaultdict(list)
    settled=sum(r["state"]=="settled" for r in rows)
    for r in rows:
        try:
            v=_valid(r,now)
        except (ValueError,TypeError,OverflowError,OSError):
            v=None
        if v is not None:
            pairs.append(v);by_day[r["day"]].append(v);by_market[r["market"]].append(v)
    lines.append(f"R3 registadas {len(rows)} | liquidadas {settled} | pares válidos {len(pairs)} | liquidadas sem par válido {settled-len(pairs)}")
    if pairs:
        fmt=lambda vs:" / ".join(f"{v:.3f}" for v in vs)
        b,ll,gap=_metrics(pairs)
        lines.extend(["Brier: "+fmt(b),"LogLoss: "+fmt(ll),
                      "Gap (pp): "+" / ".join(f"{v:+.1f}" for v in gap)])
        yesterday=(end-timedelta(days=1)).isoformat()
        last=by_day.get(yesterday,[])
        if last:
            lines.append(f"Ontem {yesterday}: {len(last)} pares | Brier "+fmt(_metrics(last)[0]))
        for m,g in sorted(by_market.items(),key=lambda x:(-len(x[1]),x[0]))[:6]:
            lines.append(f"• {m}: n={len(g)} | Brier {fmt(_metrics(g)[0])}")
    lines.append("Não escolher modelos por esta amostra. Sem promoção, ROI ou CLV. Zero pedidos.")
    return "\n".join(lines)
