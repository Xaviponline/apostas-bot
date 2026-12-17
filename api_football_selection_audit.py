"""SA1 prospective R3 selection audit, pure snapshot; no storage or API.

Capture only same-day eligible groups already available to R2. Outside-universe
fixtures are not scored. Panel positions describe the proposed frozen panel,
not proof of database persistence. Caller must verify the capture succeeded.
"""
from datetime import datetime
from hashlib import sha256
from math import isfinite
import json
from fonte_api_football_shadow import TZ

VERSION="SA1"
MAX_EVENTS=2500
MAX_BYTES=2_000_000

def _prob(p):
    return type(p) in (int,float) and isfinite(p) and 0<p<1

def snapshot(groups, analyses, selected, top, model, observed, captured):
    if any(t.utcoffset() is None for t in (observed,captured)):
        raise ValueError("timezone required")
    observed,captured=(t.astimezone(TZ) for t in (observed,captured))
    if observed>captured or observed.date()!=captured.date():
        raise ValueError("invalid capture time")
    candidates=[j for js in groups.values() for j in js]
    if len(candidates)>MAX_EVENTS:
        raise ValueError("too many eligible fixtures")
    ids=[j["event_id"] for j in candidates]
    if len(ids)!=len(set(ids)):
        raise ValueError("duplicate eligible identity")
    ranked={j["event_id"]:(i,s) for i,(s,j) in enumerate(selected,1)}
    panel={j["event_id"]:i for i,(_,j) in enumerate(top,1)}
    if len(ranked)!=len(selected) or len(panel)!=len(top) or not set(panel)<=set(ranked)<=set(ids):
        raise ValueError("invalid ranking membership")
    records=[]
    for j in candidates:
        fid=j["event_id"]
        if (j["status"]!="NS" or j["timestamp"]-captured.timestamp()<900 or
            datetime.fromtimestamp(j["timestamp"],TZ).date()!=captured.date()):
            # Never include an expired forecast, even if it was in memory.
            if fid in panel:
                raise ValueError("panel expired before audit")
            continue
        row={k:j[k] for k in ("event_id","liga_codigo","season","casa_id","fora_id","timestamp")}
        row["rank"]=panel.get(fid)
        row["candidate_rank"]=ranked[fid][0] if fid in ranked else None
        a=analyses.get(fid)
        if a is None:
            row.update(stage="not_scored",quality=None,markets={})
        else:
            q=int(a["qualidade"])
            markets={}
            for market in model.LIMITES:
                raw=a["probabilidades"].get(market)
                if _prob(raw):
                    p=model._probabilidade_conservadora(raw,q)
                    if not _prob(p):
                        raise ValueError("invalid adjusted probability")
                    markets[market]={"raw":float(raw),"adjusted":float(p)}
            row.update(stage=("panel" if fid in panel else
                              "ranked_not_panel" if fid in ranked else "scored_not_selected"),
                       quality=q,markets=markets)
        if fid in ranked:
            s=ranked[fid][1]
            m=s["mercado"]
            if m not in row["markets"] or not _prob(s["probabilidade"]):
                raise ValueError("missing selected market")
            if abs(row["markets"][m]["adjusted"]-s["probabilidade"])>1e-10:
                raise ValueError("selected probability mismatch")
            row["selected_market"]=m
            row["selected_probability"]=s["probabilidade"]
        records.append(row)
    payload={"version":VERSION,"observed":observed.isoformat(),
             "captured":captured.isoformat(),"scope":"R2-eligible-groups-only",
             "eligible_count":len(candidates),"records":sorted(records,key=lambda r:r["event_id"])}
    raw=json.dumps(payload,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode("utf-8")
    if len(raw)>MAX_BYTES:
        raise ValueError("audit too large")
    return {"payload":payload,"sha256":sha256(raw).hexdigest()}
