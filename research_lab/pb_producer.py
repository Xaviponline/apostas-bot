"""PB1 producer: exact persisted R3/W1 pairs, no provider or model fit.

Use only the histories observed in the current R2 round. This module is
stdlib-only (pb_handoff imports Penaltyblog lazily in the consumer).
"""
from collections import defaultdict
from datetime import datetime
import json

from research_lab.pb_handoff import build_packet,validate_packet
from research_lab.pb_reference import TZ

def packets_from_frozen(db,top,histories,cutoff,now):
    """Create one packet per league; exclude any missing/unmatched W1 pair.

    histories[(league,season)] = (actual observation time, normalized FT rows).
    No reconstruction from a later DB result or fresh provider query.
    """
    if cutoff.utcoffset() is None or now.utcoffset() is None:
        raise ValueError("timezone required")
    cutoff,now=(t.astimezone(TZ) for t in (cutoff,now))
    if cutoff.date()!=now.date() or cutoff>now or len(top)>12:
        raise ValueError("invalid round")
    grouped=defaultdict(list)
    excluded=[]
    for rank,(s,j) in enumerate(top,1):
        fid=j["event_id"]
        row=db.execute("""SELECT p.id,p.liga,p.season,p.home,p.away,p.ko,
            p.market,p.prob,p.rank,p.captured,w.captured,w.version,w.probs
            FROM predictions p LEFT JOIN weighted_w1 w ON w.id=p.id
            WHERE p.id=? AND p.day=?""",(fid,cutoff.date().isoformat())).fetchone()
        expected=(fid,j["liga_codigo"],j["season"],j["casa_id"],j["fora_id"],
                  j["timestamp"],s["mercado"],s["probabilidade"],rank)
        if row is None or tuple(row[:9])!=expected or row[10]!=row[9] or row[11]!="W1":
            excluded.append((fid,"pair_not_persisted"));continue
        probs=json.loads(row[12])
        if s["mercado"] not in probs:
            excluded.append((fid,"market_not_persisted"));continue
        actual=datetime.fromtimestamp(row[9],TZ)
        key=(j["liga_codigo"],j["season"])
        if key not in histories:
            excluded.append((fid,"history_not_observed"));continue
        obs,_=histories[key]
        if not cutoff<=obs<=actual<=now:
            excluded.append((fid,"invalid_provenance"));continue
        grouped[key].append((actual,{"fixture":j,"market":s["mercado"],
            "r3":s["probabilidade"],"w1":probs[s["mercado"]],"rank":rank}))
    packets=[]
    for (league,season),pairs in sorted(grouped.items()):
        obs,hist=histories[league,season]
        captured=max(t for t,_ in pairs)
        try:
            packet=build_packet(hist,[row for _,row in pairs],league=league,
                season=season,cutoff=cutoff,observed=obs,captured=captured)
            validate_packet(packet,now)
        except (ValueError,TypeError,KeyError,OverflowError):
            excluded.extend((r["fixture"]["event_id"],"invalid_packet") for _,r in pairs)
            continue
        packets.append(packet)
    return packets,excluded
