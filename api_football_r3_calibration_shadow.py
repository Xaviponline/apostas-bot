"""RC1: one immutable intercept fit, prospective same-market validation.

Fixed preregistered dates and math from readiness module. No source writes,
odds, new selection, retrospective predictions or automatic promotion.
"""
from collections import Counter,defaultdict
from contextlib import closing
from datetime import datetime
from hashlib import sha256
import json
from math import isfinite,log
from pathlib import Path
from random import Random
import sqlite3

from fonte_api_football_shadow import TZ
from api_football_recovery_auto_shadow import _connect,round_complete
from api_football_consensus_shadow import MARKETS,_result
from api_football_r3_calibration_readiness import (
    VERSION,TRAIN_START,TRAIN_END,FIT_START,VALID_START,VALID_END,REVIEW,
    MIN_FINAL,MIN_DAYS,MIN_CLASS,RIDGE,MAX_SHIFT,sample,gate,fit_intercept,apply)

DB_NAME="af_r3_rc1_shadow.sqlite3"
MIN_LEAD=900
FIELDS=("id","day","liga","season","home","away","ko","captured","market","prob","rank")
MAX_ROWS=1000

def _db(path,write=False):
    if write:
        db=sqlite3.connect(str(path),timeout=5)
        db.executescript("""
        CREATE TABLE IF NOT EXISTS fit(
          id INTEGER PRIMARY KEY CHECK(id=1),version TEXT NOT NULL,
          fitted REAL NOT NULL,shift REAL NOT NULL,manifest TEXT NOT NULL,digest TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS candidates(
          fixture INTEGER PRIMARY KEY,version TEXT NOT NULL,observed REAL NOT NULL,
          digest TEXT NOT NULL,source TEXT NOT NULL,prob REAL NOT NULL);
        """)
        db.commit()
    else:
        db=sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro",uri=True,timeout=5)
    db.row_factory=sqlite3.Row
    return db

def _json(v):
    return json.dumps(v,sort_keys=True,separators=(",",":"),allow_nan=False)

def _digest(s):
    return sha256(s.encode("utf-8")).hexdigest()

def _source(r):
    return {k:r[k] for k in FIELDS}

def _num(v):
    return type(v) in (float,int) and isfinite(v)

def _identity(r,start,end):
    try:
        if not all(type(r[k]) is int and r[k]>0 for k in ("id","liga","season","home","away","rank")):
            return False
        if r["home"]==r["away"] or r["market"] not in MARKETS:
            return False
        if not all(_num(r[k]) for k in ("prob","ko","captured")) or not 0<r["prob"]<1:
            return False
        if not start.timestamp()<=r["captured"]<r["ko"]<end.timestamp():
            return False
        return (datetime.fromtimestamp(r["captured"],TZ).date().isoformat()==r["day"]
                ==datetime.fromtimestamp(r["ko"],TZ).date().isoformat())
    except (ValueError,TypeError,KeyError,OverflowError,OSError):
        return False

def _load_fit(path):
    if not Path(path).is_file():return None
    with closing(_db(path)) as db:
        row=db.execute("SELECT * FROM fit WHERE id=1").fetchone()
    if row is None:return None
    f=dict(row)
    if (f["version"]!=VERSION or not _num(f["fitted"]) or
            not FIT_START.timestamp()<=f["fitted"]<VALID_START.timestamp()
            or not _num(f["shift"]) or abs(f["shift"])>MAX_SHIFT
            or _digest(f["manifest"])!=f["digest"]):
        raise ValueError("invalid frozen fit")
    m=json.loads(f["manifest"])
    rr=m["training"]
    if (m["version"]!=VERSION or m["fitted"]!=f["fitted"] or m["shift"]!=f["shift"]
            or m["ridge"]!=RIDGE or m["max_shift"]!=MAX_SHIFT
            or not MIN_FINAL<=len(rr)<=MAX_ROWS
            or len({r["id"] for r in rr})!=len(rr)
            or len({r["day"] for r in rr})<MIN_DAYS):
        raise ValueError("invalid training manifest")
    fitted=datetime.fromtimestamp(f["fitted"],TZ)
    for r in rr:
        if not _identity(r,TRAIN_START,TRAIN_END) or type(r["y"]) is not int or r["y"] not in (0,1) or _result(r,fitted)!=r["y"]:
            raise ValueError("invalid training row")
    positives=sum(r["y"] for r in rr)
    if min(positives,len(rr)-positives)<MIN_CLASS or m["counts"].get("finais")!=len(rr):
        raise ValueError("invalid training counts")
    return f

def _train(r3,path,clock):
    now=clock().astimezone(TZ)
    if not FIT_START<=now<VALID_START or _load_fit(path) is not None:return False
    counts,rows=sample(r3,now)
    if not gate(counts,now) or len(rows)>MAX_ROWS:return False
    if not all(_identity(r,TRAIN_START,TRAIN_END) for r,y in rows):return False
    shift=fit_intercept([(r["prob"],y) for r,y in rows])
    actual=clock().astimezone(TZ)
    if not now<=actual<VALID_START:return False
    manifest=_json({"version":VERSION,"fitted":actual.timestamp(),"shift":shift,
        "ridge":RIDGE,"max_shift":MAX_SHIFT,"counts":dict(counts),
        "training":[dict(_source(r),state=r["state"],gh=r["gh"],ga=r["ga"],y=y)
                    for r,y in rows]})
    with closing(_db(path,True)) as db,db:
        return bool(db.execute("INSERT OR IGNORE INTO fit VALUES(1,?,?,?,?,?)",
            (VERSION,actual.timestamp(),shift,manifest,_digest(manifest))).rowcount)

def _rows(r3,start,end):
    if not Path(r3).is_file():return []
    with closing(_connect(r3)) as db:
        rows=[dict(r) for r in db.execute("""SELECT * FROM predictions
            WHERE (day>=? AND day<?) OR (captured>=? AND captured<?)
            ORDER BY day,rank,id LIMIT ?""",(start.date().isoformat(),end.date().isoformat(),
            start.timestamp(),end.timestamp(),MAX_ROWS+1))]
    if len(rows)>MAX_ROWS:raise ValueError("cohort exceeds safety bound")
    return rows

def _pending(r3,path,now):
    if not VALID_START<=now<VALID_END or not Path(r3).is_file() or not round_complete(r3,now):return []
    rows=_rows(r3,VALID_START,VALID_END)
    with closing(_db(path)) as db:
        seen={r[0] for r in db.execute("SELECT fixture FROM candidates")}
    return [r for r in rows if r["id"] not in seen and r["day"]==now.date().isoformat()
            and r["state"]=="pending" and _identity(r,VALID_START,VALID_END)
            and r["captured"]<=now.timestamp()<=r["ko"]-MIN_LEAD]

def due(r3,path,now):
    now=now.astimezone(TZ)
    if not FIT_START<=now<VALID_END:return False
    f=_load_fit(path)
    if now<VALID_START:
        if f is not None:return False
        counts,rows=sample(r3,now)
        return gate(counts,now) and len(rows)<=MAX_ROWS and all(_identity(r,TRAIN_START,TRAIN_END) for r,y in rows)
    return bool(f is not None and _pending(r3,path,now))

def collect(r3,path,clock=None):
    clock=clock or (lambda:datetime.now(TZ))
    now=clock().astimezone(TZ)
    title="🎚 RC1 — CALIBRAÇÃO PROSPETIVA | OWNER SHADOW"
    if FIT_START<=now<VALID_START:
        saved=_train(r3,path,clock)
        f=_load_fit(path)
        if saved and f:
            return title+f"\nAjuste único congelado: {f['shift']:+.6f} logit | treino {len(json.loads(f['manifest'])['training'])} | manifesto {f['digest'][:16]}.\nValidação só a partir de 25/01. Zero pedidos; R3 inalterado."
        return title+"\nSem novo ajuste. Zero pedidos."
    if not VALID_START<=now<VALID_END:
        return title+"\nFora da janela. Zero pedidos."
    f=_load_fit(path)
    if f is None:return title+"\nSem ajuste congelado; validação não iniciada."
    rows=_pending(r3,path,now)
    saved=0
    with closing(_db(path,True)) as db:
        for r in rows:
            p=apply(r["prob"],f["shift"])
            actual=clock().astimezone(TZ)
            if (not VALID_START<=actual<VALID_END or actual.date().isoformat()!=r["day"]
                    or not f["fitted"]<r["captured"]<=actual.timestamp()<=r["ko"]-MIN_LEAD):
                continue
            with db:
                saved+=db.execute("INSERT OR IGNORE INTO candidates VALUES(?,?,?,?,?,?)",
                    (r["id"],VERSION,actual.timestamp(),f["digest"],_json(_source(r)),p)).rowcount
    return title+f"\nNovas capturas pré-jogo {saved}/{len(rows)}. R3 e seleção inalterados. Zero pedidos."

def _matches(q,r,f,now):
    try:
        return (_identity(r,VALID_START,VALID_END) and q["version"]==VERSION
                and q["digest"]==f["digest"] and q["source"]==_json(_source(r))
                and _num(q["observed"]) and f["fitted"]<r["captured"]<=q["observed"]<=r["ko"]-MIN_LEAD
                and q["observed"]<=now.timestamp()
                and datetime.fromtimestamp(q["observed"],TZ).date().isoformat()==r["day"]
                and _num(q["prob"]) and 0<q["prob"]<1
                and abs(q["prob"]-apply(r["prob"],f["shift"]))<=1e-12)
    except (ValueError,TypeError,KeyError,OverflowError,OSError):
        return False

def evaluate(r3,path,now,f):
    rows=_rows(r3,VALID_START,VALID_END)
    with closing(_db(path)) as db:
        q={r["fixture"]:dict(r) for r in db.execute("SELECT * FROM candidates")}
    counts=Counter()
    finals=[]
    for r in rows:
        counts["registadas"]+=1
        c=q.pop(r["id"],None)
        if not _identity(r,VALID_START,VALID_END):
            counts["inválidas"]+=1
            continue
        if c is None:
            counts["sem captura"]+=1
            continue
        if not _matches(c,r,f,now):
            counts["inválidas"]+=1
            continue
        counts["pares"]+=1
        if r["state"]=="void":counts["anuladas"]+=1
        elif r["state"]=="pending":counts["pendentes"]+=1
        else:
            y=_result(r,now)
            if y is None:counts["inválidas"]+=1
            else:finals.append((r["day"],r["prob"],c["prob"],y))
    counts["órfãs"]=len(q)
    counts["finais"]=len(finals)
    counts["dias"]=len({d for d,*_ in finals})
    return counts,finals

def ready(c,now):
    return (now>=REVIEW and c["finais"]>=MIN_FINAL and c["dias"]>=MIN_DAYS
            and not any(c[k] for k in ("pendentes","inválidas","sem captura","órfãs")))

def _metrics(rows):
    n=len(rows)
    b=[sum((r[i]-r[3])**2 for r in rows)/n for i in (1,2)]
    ll=[-sum(log(max(1e-12,r[i] if r[3] else 1-r[i])) for r in rows)/n for i in (1,2)]
    gap=[sum(r[i]-r[3] for r in rows)/n for i in (1,2)]
    return b,ll,gap

def _bootstrap(rows):
    blocks=defaultdict(list)
    for d,p,q,y in rows:blocks[d].append((q-y)**2-(p-y)**2)
    stats=[(len(v),sum(v)) for _,v in sorted(blocks.items())]
    rng=Random(247)
    draws=[]
    for _ in range(2000):
        s=rng.choices(stats,k=len(stats))
        draws.append(sum(b for _,b in s)/sum(n for n,_ in s))
    draws.sort()
    return draws[49],draws[1949]

def report(r3,path,now=None):
    now=(now or datetime.now(TZ)).astimezone(TZ)
    lines=["🎚 RC1 — PRONTIDÃO DA CALIBRAÇÃO | OWNER SHADOW",
           "Treino 11/12–09/01; ajuste único 17–24/01; validação 25/01–23/02; revisão ≥03/03.",
           "Intercepto logit global: ridge 20, limite ±0,5. Sem seleção nova ou promoção."]
    f=_load_fit(path)
    if f is None:
        c,_=sample(r3,now)
        lines.append(f"Treino: finais {c['finais']}/{MIN_FINAL} | dias {c['dias']}/{MIN_DAYS} | acertos {c['positivos']}/{MIN_CLASS} | falhas {c['negativos']}/{MIN_CLASS}")
        lines.append(f"Pendentes {c['pendentes']} | anuladas {c['anuladas']} | inválidas {c['inválidas']}")
        lines.append("Janela encerrada sem ajuste; não reconstruir." if now>=VALID_START else
                     "Gate temporal e amostra cumpridos; ajuste automático ainda não registado." if gate(c,now) else "Gate de treino ainda não cumprido.")
    else:
        lines.append(f"Ajuste congelado {f['shift']:+.6f} | {datetime.fromtimestamp(f['fitted'],TZ):%d/%m %H:%M} | manifesto {f['digest'][:16]}")
        c,rows=evaluate(r3,path,now,f)
        lines.append(f"Validação: registadas {c['registadas']} | pares {c['pares']} | finais {c['finais']}/{MIN_FINAL} | dias {c['dias']}/{MIN_DAYS}")
        lines.append(f"Pendentes {c['pendentes']} | anuladas {c['anuladas']} | sem captura {c['sem captura']} | inválidas {c['inválidas']} | órfãs {c['órfãs']}")
        if rows:
            b,ll,gap=_metrics(rows)
            lines.extend([f"Brier R3 / RC1: {b[0]:.4f} / {b[1]:.4f}",
                          f"LogLoss: {ll[0]:.4f} / {ll[1]:.4f}",
                          f"Gap (pp): {gap[0]*100:+.2f} / {gap[1]*100:+.2f}"])
        if ready(c,now):
            lo,hi=_bootstrap(rows)
            lines.append(f"Δ Brier RC1−R3 {b[1]-b[0]:+.4f} | IC95 por dias [{lo:+.4f}; {hi:+.4f}]")
            lines.append("Gate de avaliação cumprido; revisão humana, sem promoção automática.")
        else:lines.append("Progresso descritivo; sem conclusão antes de cumprir janela e mínimos.")
    lines.append("Zero pedidos. Sem odds, ROI ou alteração R3.")
    return "\n".join(lines)
