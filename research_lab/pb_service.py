"""Durable bounded PB1 Lab claims; optional, disabled by deployment config.

No claim replay or retrospective execution. The only persisted payload is the
validated sanitized packet and verified worker result, in a separate archive.
"""
from contextlib import closing
from datetime import date,datetime,timedelta
from pathlib import Path
import sqlite3

from research_lab.pb_reference import TZ
from research_lab.pb_handoff import validate_packet
from research_lab.pb_transport import encode,MAX_ENVELOPE,MAX_REPLY,validate_result
from research_lab.pb_worker import run_worker

MAX_TARGETS_DAY=12
MAX_ROUNDS=30
MAX_ARCHIVE_BYTES=32*1024*1024

class ClaimRejected(RuntimeError):
    pass

def _connect(path):
    if not Path(path).is_absolute() or not Path(path).parent.is_dir():
        raise RuntimeError("PB1 durable directory unavailable")
    db=sqlite3.connect(path,timeout=1)
    db.executescript("""
        CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS claims(
            digest TEXT PRIMARY KEY,day TEXT NOT NULL,packet BLOB NOT NULL,
            state TEXT NOT NULL,result BLOB);
        CREATE TABLE IF NOT EXISTS targets(
            id INTEGER PRIMARY KEY,day TEXT NOT NULL,rank INTEGER NOT NULL,
            digest TEXT NOT NULL,UNIQUE(day,rank));
    """)
    return db

def execute(packet,path,python,start,end,clock=None,worker=None):
    clock=clock or (lambda:datetime.now(TZ))
    worker=worker or run_worker
    now=clock()
    p,_=validate_packet(packet,now)
    day=now.astimezone(TZ).date()
    if type(start) is not date or type(end) is not date or end-start!=timedelta(days=MAX_ROUNDS-1) or not start<=day<=end:
        raise ClaimRejected("PB1 outside fixed pilot window")
    raw=encode(packet,MAX_ENVELOPE)
    digest=packet["sha256"]
    with closing(_connect(path)) as db:
        with db:
            db.execute("BEGIN IMMEDIATE")
            window=start.isoformat()+"/"+end.isoformat()
            db.execute("INSERT OR IGNORE INTO meta VALUES('window',?)",(window,))
            if db.execute("SELECT value FROM meta WHERE key='window'").fetchone()[0]!=window:
                raise ClaimRejected("PB1 immutable window")
            if db.execute("SELECT 1 FROM claims WHERE digest=?",(digest,)).fetchone():
                raise ClaimRejected("PB1 already claimed")
            count=db.execute("SELECT COUNT(*) FROM targets WHERE day=?",(day.isoformat(),)).fetchone()[0]
            reserved=db.execute("SELECT COALESCE(SUM(length(packet)+?),0) FROM claims",(MAX_REPLY,)).fetchone()[0]
            if count+len(p["targets"])>MAX_TARGETS_DAY or reserved+len(raw)+MAX_REPLY>MAX_ARCHIVE_BYTES:
                raise ClaimRejected("PB1 quota")
            for x in p["targets"]:
                fid=x["fixture"]["event_id"]
                if db.execute("SELECT 1 FROM targets WHERE id=? OR (day=? AND rank=?)",(fid,day.isoformat(),x["rank"])).fetchone():
                    raise ClaimRejected("PB1 target already claimed")
            db.execute("INSERT INTO claims VALUES(?,?,?,'running',NULL)",(digest,day.isoformat(),raw))
            db.executemany("INSERT INTO targets VALUES(?,?,?,?)",[(x["fixture"]["event_id"],day.isoformat(),x["rank"],digest) for x in p["targets"]])
        try:
            result=validate_result(packet,worker(packet,python,clock),clock())
            result_raw=encode(result,MAX_REPLY)
            with db:
                db.execute("UPDATE claims SET state='complete',result=? WHERE digest=?",(result_raw,digest))
            return result
        except Exception:
            with db:
                db.execute("UPDATE claims SET state='failed' WHERE digest=?",(digest,))
            raise
