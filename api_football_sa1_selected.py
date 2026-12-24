"""Read-only SA1 audit of the actual pregame selected market, no reselection."""
from collections import defaultdict, Counter
from contextlib import closing
from hashlib import sha256
from math import isfinite, log
from pathlib import Path
import json

from api_football_selection_store import _connect, _canonical, VERSION
from api_football_recovery_auto_shadow import _outcome
from analisador_inteligente import AnalisadorInteligente

GROUPS=("panel","ranked_not_panel")
BANDS=((0.,.60),(.60,.70),(.70,1.))

def _band(p):
    return next(i for i,(lo,hi) in enumerate(BANDS) if lo<=p<hi)

def _prob(p):
    return type(p) in (float,int) and isfinite(p) and 0<p<1

def inspect(path):
    if not Path(path).is_file():
        return None
    with closing(_connect(path)) as db:
        db.execute("BEGIN")
        rounds=db.execute("SELECT day,digest,packet FROM rounds").fetchall()
        events=db.execute("SELECT * FROM events WHERE stage IN (?,?)",GROUPS).fetchall()
    manifests={}
    for rd in rounds:
        p=json.loads(rd["packet"])
        if (sha256(_canonical(p)).hexdigest()!=rd["digest"] or p["version"]!=VERSION or
                p["scope"]!="R2-eligible-groups-only"):
            raise ValueError("invalid round")
        rows=p["records"]
        if len({x["event_id"] for x in rows})!=len(rows):
            raise ValueError("duplicate manifest event")
        for x in rows:
            if x["stage"] in GROUPS:
                manifests[(rd["day"],x["event_id"])]=x
    if set(manifests)!={(r["day"],r["id"]) for r in events}:
        raise ValueError("selection membership mismatch")
    stats=defaultdict(list)
    strata=defaultdict(lambda:defaultdict(list))
    counts=Counter()
    for r in events:
        s=r["stage"]
        counts[s,r["state"]]+=1
        x=manifests[r["day"],r["id"]]
        probs=json.loads(r["markets"])
        if (x["stage"],x["liga_codigo"],x["season"],x["casa_id"],x["fora_id"],x["timestamp"],x["markets"])!=(s,r["liga"],r["season"],r["home"],r["away"],r["ko"],probs):
            raise ValueError("event manifest mismatch")
        m=x["selected_market"]
        p=x["selected_probability"]
        raw=probs[m]["raw"]
        if (m not in AnalisadorInteligente.LIMITES or not _prob(p) or not _prob(raw)
                or p!=probs[m]["adjusted"] or type(x["candidate_rank"]) is not int
                or x["candidate_rank"]<1 or (s=="panel")!=(x["rank"] is not None)):
            raise ValueError("invalid frozen selection")
        if r["state"]!="settled":
            continue
        if any(type(r[k]) is not int or not 0<=r[k]<=20 for k in ("gh","ga")):
            raise ValueError("invalid result")
        y=int(_outcome(m,r["gh"],r["ga"]))
        row=(p,raw,y)
        stats[m,s].append(row)
        strata[m,r["liga"],r["season"],_band(p)][s].append(row)
    return {"stats":stats,"strata":strata,"counts":counts,"rounds":len(rounds)}

def _scores(rows):
    n=len(rows)
    return (sum((p-y)**2 for p,raw,y in rows)/n,
            sum((raw-y)**2 for p,raw,y in rows)/n,
            sum(-log(p if y else 1-p) for p,raw,y in rows)/n,
            sum(p for p,raw,y in rows)/n,
            sum(y for p,raw,y in rows)/n)

def overlap(data,market):
    """Descriptive standardization using shared league/season/probability bins.
    Equal stratum weights across stages (min count); not matched event pairs.
    No inference, and no combining markets.
    """
    totals=[0.,0.]
    support=[0,0]
    weight=0
    cells=0
    for key,groups in data["strata"].items():
        if key[0]!=market or not all(groups.get(s) for s in GROUPS):
            continue
        rows=[groups[s] for s in GROUPS]
        w=min(map(len,rows))
        weight+=w
        cells+=1
        for i,rs in enumerate(rows):
            support[i]+=len(rs)
            totals[i]+=w*_scores(rs)[0]
    return (cells,support,weight,[v/weight for v in totals] if weight else None)

def report(path):
    title="SA1 — escolha congelada | OWNER SHADOW"
    d=inspect(path)
    if d is None:
        return title+"\nArquivo indisponível. Zero pedidos."
    c=d["counts"]
    lines=[title,f"Rondas {d['rounds']}",
           "FT/pend/void: "+"; ".join(f"{label} {c[s,'settled']}/{c[s,'pending']}/{c[s,'void']}" for s,label in zip(GROUPS,("Painel","Fora"))),
           "Só o mercado escolhido antes do jogo; rejeitados sem escolha excluídos.",
           "n | Brier ajustado/bruto | LL | P/real | gap"]
    for m in AnalisadorInteligente.LIMITES:
        lines.append(m)
        for s,label in zip(GROUPS,("Painel","Fora")):
            rows=d["stats"].get((m,s),[])
            if not rows:
                lines.append(f"  {label}: n=0")
                continue
            b,raw,ll,p,y=_scores(rows)
            lines.append(f"  {label}: {len(rows)} | {b:.3f}/{raw:.3f} | {ll:.3f} | {100*p:.1f}/{100*y:.1f}% | {100*(p-y):+.1f}pp")
        cells,support,w,bs=overlap(d,m)
        if bs is None:
            lines.append("  Estratos comuns: 0")
        else:
            lines.append(f"  Comuns {cells} | n {support[0]}/{support[1]} | peso {w} | Brier {bs[0]:.3f}/{bs[1]:.3f}")
    lines.extend(["Estratos: mesmo mercado, liga/época e faixa <60, 60–<70 ou ≥70%. Peso por estrato = menor n dos dois grupos.",
                  "Jogos distintos, dias podem diferir; sem causalidade, significância ou promoção. Zero pedidos."])
    return "\n".join(lines)
