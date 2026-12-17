"""PB1 offline pre-game handoff contract. No transport, API calls or live hook.

Only a trusted R2 producer observing the history in real time may construct
a packet. SHA256 detects mutation, not provenance or authentication. Never
send packets to GitHub or reconstruct them from later provider responses.
"""
from datetime import datetime
from hashlib import sha256
from math import isfinite
import json

from research_lab.pb_reference import TZ, PB_VERSION, MODELS, training_rows, fit, predict

SCHEMA = "PB1-handoff-1"
MAX_BYTES = 512_000
MAX_TARGETS = 12
HIST_KEYS = ("event_id","liga_codigo","season","casa_id","fora_id",
             "timestamp","status","golos_casa","golos_fora")
TARGET_KEYS = ("event_id","liga_codigo","season","casa_id","fora_id",
               "timestamp","status")
MARKETS = frozenset(("Vitória Casa","Empate","Vitória Fora","Ambas Marcam",
    "Over 2.5 Golos","Under 2.5 Golos","Under 3.5 Golos","Over 1.5 Golos",
    "1X (Casa ou Empate)","X2 (Empate ou Fora)"))

def _json(obj):
    raw = json.dumps(obj, sort_keys=True, separators=(",",":"),
                     ensure_ascii=False, allow_nan=False).encode("utf-8")
    if len(raw)>MAX_BYTES:
        raise ValueError("packet too large")
    return raw

def _date(value):
    dt = datetime.fromisoformat(value)
    if dt.utcoffset() is None:
        raise ValueError("timezone required")
    return dt.astimezone(TZ)

def _prob(p):
    return type(p) in (float,int) and isfinite(p) and 0<p<1

def _id(i):
    return type(i) is int and i>0

def _target(row, league, season, capture, historical_ids):
    j = row["fixture"]
    if (set(j)!=set(TARGET_KEYS) or
        not all(_id(j[k]) for k in ("event_id","liga_codigo","season","casa_id","fora_id")) or
        j["liga_codigo"]!=league or j["season"]!=season or
        j["casa_id"]==j["fora_id"] or j["event_id"] in historical_ids or
        j["status"]!="NS" or type(j["timestamp"]) not in (int,float) or
        not isfinite(j["timestamp"]) or j["timestamp"]-capture.timestamp()<900 or
        datetime.fromtimestamp(j["timestamp"],TZ).date()!=capture.date()):
        raise ValueError("invalid or expired target")
    if (row["market"] not in MARKETS or not _prob(row["r3"]) or
        not _prob(row["w1"]) or type(row["rank"]) is not int or
        not 1<=row["rank"]<=MAX_TARGETS):
        raise ValueError("invalid comparison target")

def build_packet(hist, targets, *, league, season, cutoff, observed, captured):
    """Sanitize R2 in-memory history and exact frozen R3/W1 selected markets.

    Caller provides actual observation and capture times; no late reconstruction.
    Targets are dicts fixture/market/r3/w1/rank. No names, raw payloads or odds.
    """
    if any(t.utcoffset() is None for t in (cutoff,observed,captured)):
        raise ValueError("timezone required")
    cut,obs,cap=(t.astimezone(TZ) for t in (cutoff,observed,captured))
    if not cut<=obs<=cap or cut.date()!=cap.date():
        raise ValueError("invalid provenance order")
    rows=training_rows(hist,cut,league,season)
    ids={r[0] for r in rows}
    cleaned=[dict(event_id=i,liga_codigo=league,season=season,casa_id=h,
                  fora_id=a,timestamp=ts,status="FT",golos_casa=gh,golos_fora=ga)
             for i,h,a,ts,gh,ga,_ in rows]
    if not 1<=len(targets)<=MAX_TARGETS:
        raise ValueError("invalid target count")
    chosen=[]
    for row in targets:
        item={k:row[k] for k in ("market","r3","w1","rank")}
        item["fixture"]={k:row["fixture"][k] for k in TARGET_KEYS}
        _target(item,league,season,cap,ids)
        chosen.append(item)
    if len({x["fixture"]["event_id"] for x in chosen})!=len(chosen) or len({x["rank"] for x in chosen})!=len(chosen):
        raise ValueError("duplicate target or rank")
    payload={"schema":SCHEMA,"version":PB_VERSION,"league":league,"season":season,
             "cutoff":cut.isoformat(),"observed":obs.isoformat(),
             "captured":cap.isoformat(),"history":cleaned,
             "targets":sorted(chosen,key=lambda x:x["rank"])}
    return {"payload":payload,"sha256":sha256(_json(payload)).hexdigest()}

def validate_packet(packet, now):
    if now.utcoffset() is None or set(packet)!={"payload","sha256"}:
        raise ValueError("invalid envelope")
    p=packet["payload"]
    if sha256(_json(p)).hexdigest()!=packet["sha256"]:
        raise ValueError("digest mismatch")
    if set(p)!={"schema","version","league","season","cutoff","observed","captured","history","targets"} or p["schema"]!=SCHEMA or p["version"]!=PB_VERSION:
        raise ValueError("invalid schema")
    cut,obs,cap=(_date(p[k]) for k in ("cutoff","observed","captured"))
    if not cut<=obs<=cap<=now.astimezone(TZ) or cut.date()!=cap.date() or cap.date()!=now.astimezone(TZ).date():
        raise ValueError("late or invalid provenance")
    if not isinstance(p["history"],list) or any(set(h)!=set(HIST_KEYS) for h in p["history"]):
        raise ValueError("unexpected historical fields")
    rows=training_rows(p["history"],cut,p["league"],p["season"])
    if len(rows)!=len(p["history"]):
        raise ValueError("history outside frozen window")
    ids={r[0] for r in rows}
    if not isinstance(p["targets"],list) or not 1<=len(p["targets"])<=MAX_TARGETS:
        raise ValueError("invalid target count")
    for item in p["targets"]:
        if set(item)!={"fixture","market","r3","w1","rank"}:
            raise ValueError("unexpected target fields")
        _target(item,p["league"],p["season"],now.astimezone(TZ),ids)
    if len({x["fixture"]["event_id"] for x in p["targets"]})!=len(p["targets"]) or len({x["rank"] for x in p["targets"]})!=len(p["targets"]):
        raise ValueError("duplicate target or rank")
    return p,cut

def evaluate(packet, clock=None):
    """Return exact-market paired probabilities only while still pre-game.
    Run in isolated PB1 worker; caller must enforce trusted transport and timeout.
    """
    clock=clock or (lambda:datetime.now(TZ))
    p,cut=validate_packet(packet,clock())
    fitted=fit(p["history"],cut,p["league"],p["season"])
    result=[]
    for item in p["targets"]:
        models=predict(item["fixture"],fitted)
        probs={m:models[m]["probabilities"][item["market"]] for m in MODELS}
        result.append({"event_id":item["fixture"]["event_id"],"market":item["market"],
                       "rank":item["rank"],"r3":item["r3"],"w1":item["w1"],
                       "pb":probs})
    done=clock()
    validate_packet(packet,done)
    return {"schema":SCHEMA,"input_sha256":packet["sha256"],
            "fit_sha256":fitted["digest"],"computed_at":done.isoformat(),
            "records":result}
