"""XG3 preregistered prospective candidate, independent of production.

Half W1 goal intensities + half opponent-adjusted xG intensities, with an
identical-sample goal-only control. Inputs available before R3 capture;
actual candidate computation is separately timestamped before kickoff.
No HTTP, bets, odds, selection, promotion or modification of source stores.
"""
from collections import Counter,defaultdict
from contextlib import closing
from datetime import datetime
from dataclasses import dataclass
import json
from math import exp,log,isfinite
from pathlib import Path
import sqlite3

from fonte_api_football_shadow import TZ
from api_football_recovery_auto_shadow import _connect,_outcome,round_complete
from api_football_xg_archive_shadow import _db as archive_db,VERSION as ARCHIVE_VERSION,LEAGUES,SEASON
from api_football_forca_shadow import _lambdas,_score_probs
from api_football_backtest_shadow import MERCADOS
from api_football_consensus_shadow import MARKETS,_result

VERSION="XG3-50-v1"
DB_NAME="af_xg3_shadow.sqlite3"
START=datetime(2026,12,10,tzinfo=TZ)
END=datetime(2027,1,9,tzinfo=TZ)
REVIEW=datetime(2027,1,16,tzinfo=TZ)
MIN_FINAL=200
MIN_DAYS=20
MIN_LEAGUE=40
MIN_TEAM=4
MIN_WEIGHT=2.5
HALF_LIFE=45
DAYS=70
PSEUDO=8.
MIN_LEAD=900
CAP=12

@dataclass(frozen=True)
class Policy:
    version: str
    label: str
    start: datetime
    end: datetime
    review: datetime
    leagues: tuple
    seed: int

ORIGINAL=Policy(VERSION,"XG3",START,END,REVIEW,tuple((l,SEASON) for l in LEAGUES),240)


def _db(path,write=False):
    if write:
        db=sqlite3.connect(str(path),timeout=5)
        db.executescript("""
        CREATE TABLE IF NOT EXISTS candidates(
          fixture INTEGER PRIMARY KEY, version TEXT NOT NULL, day TEXT NOT NULL,
          league INTEGER NOT NULL, season INTEGER NOT NULL, home INTEGER NOT NULL,
          away INTEGER NOT NULL, ko REAL NOT NULL, cutoff REAL NOT NULL,
          observed REAL NOT NULL, market TEXT NOT NULL, state TEXT NOT NULL,
          r3 REAL,w1 REAL,control REAL,xg REAL,n INTEGER,nh INTEGER,na INTEGER,
          lh REAL,la REAL,evidence TEXT);
        """)
        db.commit()
    else:
        db=sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro",uri=True,timeout=5)
    db.row_factory=sqlite3.Row
    return db


def _num(v):
    return type(v) in (float,int) and isfinite(v)


def _positive_id(v):
    return type(v) is int and v>0


def _prob(v):
    return _num(v) and 0<=v<=1


def _unique_json(s):
    def pairs(xs):
        d={}
        for k,v in xs:
            if k in d:raise ValueError("duplicate key")
            d[k]=v
        return d
    return json.loads(s,object_pairs_hook=pairs)


def _rows(r3,path,now,policy=ORIGINAL):
    if not policy.start<=now<policy.end or not Path(r3).is_file() or not round_complete(r3,now):
        return []
    day=now.date().isoformat()
    with closing(_connect(r3)) as db:
        rows=[dict(r) for r in db.execute("""SELECT p.*, w.version AS w_version,
            w.captured AS w_capture,w.probs AS w_probs,w.lh AS w_lh,w.la AS w_la
            FROM predictions p LEFT JOIN weighted_w1 w ON p.id=w.id
            WHERE p.day=? AND p.state='pending' AND p.captured>=? AND p.captured<=?
            AND p.ko>=? AND p.ko<? ORDER BY p.rank,p.id""",
            (day,policy.start.timestamp(),now.timestamp(),now.timestamp()+MIN_LEAD,policy.end.timestamp()))]
    seen=set()
    if Path(path).is_file():
        with closing(_db(path)) as db:
            seen={r[0] for r in db.execute("SELECT fixture FROM candidates")}
    return [r for r in rows if r["id"] not in seen][:CAP]


def due(r3,path,now,policy=ORIGINAL):
    return bool(_rows(r3,path,now.astimezone(TZ),policy))


def _identity(r):
    return tuple(r[k] for k in ("league","season","home","away","ko","gh","ga"))


def _history(path,r):
    """As-of R3 cutoff, latest usable revision only, no imputation.

    A conflicting identity at or before cutoff excludes that fixture.
    Revisions after cutoff cannot affect the original candidate.
    """
    if not Path(path).is_file():
        return []
    cutoff=r["captured"]
    day=datetime.fromtimestamp(cutoff,TZ).date()
    latest={}
    identities=defaultdict(set)
    with closing(archive_db(path)) as db:
        rows=db.execute("""SELECT * FROM observations
            WHERE observed<? ORDER BY observed,day,fixture""",(cutoff,)).fetchall()
    for x in rows:
        if not _positive_id(x["fixture"]):
            continue
        identities[x["fixture"]].add(_identity(x))
        latest[x["fixture"]]=dict(x)
    out=[]
    for x in latest.values():
        if (x["fixture"]==r["id"] or len(identities[x["fixture"]])!=1 or
                (x["league"],x["season"])!=(r["liga"],r["season"]) or
                x["parser"]!=ARCHIVE_VERSION or x["status"]!="xG bilateral"):
            continue
        if (not all(_positive_id(x[k]) for k in ("home","away")) or x["home"]==x["away"]
                or not all(type(x[k]) is int and x[k]>=0 for k in ("gh","ga"))
                or not all(_num(x[k]) and 0<=x[k]<=20 for k in ("xgh","xga"))
                or not all(_num(x[k]) for k in ("ko","observed"))
                or not x["ko"]+86400<=x["observed"]<cutoff):
            continue
        try:
            age=(day-datetime.fromtimestamp(x["ko"],TZ).date()).days
            observed_day=datetime.fromtimestamp(x["observed"],TZ).date().isoformat()
        except (OverflowError,ValueError,OSError):
            continue
        digest=x["evidence_sha256"]
        if (not 1<=age<=DAYS or x["day"]!=observed_day or not isinstance(digest,str)
                or len(digest)!=64 or any(c not in "0123456789abcdef" for c in digest)):
            continue
        x["weight"]=exp(-log(2)*age/HALF_LIFE)
        out.append(x)
    return sorted(out,key=lambda x:(x["ko"],x["fixture"]))


def _fit(hist,fields):
    """Same fixed W1-style opponent adjustment on the same matched rows."""
    sw=sum(x["weight"] for x in hist)
    mh=max(.3,sum(x[fields[0]]*x["weight"] for x in hist)/sw)
    ma=max(.2,sum(x[fields[1]]*x["weight"] for x in hist)/sw)
    teams={x[k] for x in hist for k in ("home","away")}
    directed=[]
    totals=Counter();conceded=Counter()
    for x in hist:
        h,a,w=x["home"],x["away"],x["weight"]
        directed.extend(((h,a,x[fields[0]],mh,w),(a,h,x[fields[1]],ma,w)))
    for c,f,g,m,w in directed:
        totals[c]+=w*g
        conceded[f]+=w*g
    attack=dict.fromkeys(teams,1.)
    defence=dict.fromkeys(teams,1.)
    for _ in range(8):
        den=Counter()
        for c,f,g,m,w in directed:den[c]+=w*m*defence[f]
        attack={t:(totals[t]+PSEUDO)/(den[t]+PSEUDO) for t in teams}
        den=Counter()
        for c,f,g,m,w in directed:den[f]+=w*m*attack[c]
        defence={t:(conceded[t]+PSEUDO)/(den[t]+PSEUDO) for t in teams}
    return mh,ma,attack,defence


def _market(lh,la,market):
    p=_score_probs(lh,la)
    values=dict(zip(MERCADOS,p))
    values.update({"Over 2.5 Golos":1-p[0],"1X (Casa ou Empate)":p[4]+p[5],
                   "X2 (Empate ou Fora)":p[5]+p[6]})
    return values[market]


def candidate(archive,r,policy=ORIGINAL):
    """Pure local computation; return state, immutable evidence if eligible."""
    if (r["liga"],r["season"]) not in policy.leagues:
        return "liga/época fora XG2",None
    if r["market"] not in MARKETS or not _prob(r["prob"]):
        return "R3 inválido",None
    if (r["w_version"]!="W1" or r["w_capture"]!=r["captured"]
            or not all(_num(r[k]) and .2<=r[k]<=3.8 for k in ("w_lh","w_la"))):
        return "W1 não disponível",None
    try:
        w=_unique_json(r["w_probs"])[r["market"]]
    except (ValueError,TypeError,KeyError):
        return "W1 inválido",None
    if not _prob(w) or abs(w-_market(r["w_lh"],r["w_la"],r["market"]))>1e-8:
        return "W1 inválido",None
    hist=_history(archive,r)
    if len(hist)<MIN_LEAGUE:
        return "histórico xG insuficiente",None
    counts=Counter()
    weights=Counter()
    for x in hist:
        for t in (x["home"],x["away"]):
            counts[t]+=1
            weights[t]+=x["weight"]
    h,a=r["home"],r["away"]
    if h==a or any(counts[t]<MIN_TEAM or weights[t]<MIN_WEIGHT for t in (h,a)):
        return "amostra de equipa insuficiente",None
    j={"casa_id":h,"fora_id":a}
    gx=_lambdas(j,_fit(hist,("xgh","xga")))
    gg=_lambdas(j,_fit(hist,("gh","ga")))
    base=(r["w_lh"],r["w_la"])
    lx,la=((a+b)/2 for a,b in zip(base,gx))
    ch,ca=((a+b)/2 for a,b in zip(base,gg))
    control=_market(ch,ca,r["market"])
    xg=_market(lx,la,r["market"])
    if not _prob(control) or not _prob(xg):
        return "probabilidade inválida",None
    # Manifest references exact observed versions; not a replacement for raw
    # source evidence. All source rows remain append-only in XG2.
    manifest=json.dumps([[x["fixture"],x["observed"],x["evidence_sha256"]] for x in hist],
                        separators=(",",":"),allow_nan=False)
    return "observada",(r["prob"],w,control,xg,len(hist),counts[h],counts[a],lx,la,manifest)


def collect(r3,archive,path,now=None,clock=None,policy=ORIGINAL):
    clock=clock or (lambda:datetime.now(TZ))
    now=(now or clock()).astimezone(TZ)
    rows=_rows(r3,path,now,policy)
    title=f"🧠 {policy.label} — CANDIDATO xG | OWNER SHADOW"
    if not rows:
        return title+"\nSem jogos elegíveis. Zero pedidos."
    counts=Counter()
    lines=[title,"50% intensidades W1 + 50% xG; controlo de golos no mesmo histórico."]
    with closing(_db(path,True)) as db:
        for r in rows:
            before=clock().astimezone(TZ)
            if not policy.start<=before<policy.end or before.date()!=now.date():
                break
            if (not all(_num(r[k]) for k in ("captured","ko"))
                    or not policy.start.timestamp()<=r["captured"]<=before.timestamp()<r["ko"]
                    or r["ko"]-before.timestamp()<MIN_LEAD
                    or datetime.fromtimestamp(r["captured"],TZ).date().isoformat()!=r["day"]
                    or datetime.fromtimestamp(r["ko"],TZ).date().isoformat()!=r["day"]):
                continue
            try:
                state,values=candidate(archive,r,policy)
            except (ValueError,TypeError,KeyError,OverflowError,sqlite3.Error):
                state,values="erro técnico",None
            actual=clock().astimezone(TZ)
            if (actual.date()!=before.date() or not before.timestamp()<=actual.timestamp()<r["ko"]
                    or r["ko"]-actual.timestamp()<MIN_LEAD or not policy.start<=actual<policy.end):
                continue
            with db:
                saved=db.execute("""INSERT OR IGNORE INTO candidates(
                    fixture,version,day,league,season,home,away,ko,cutoff,observed,market,state,
                    r3,w1,control,xg,n,nh,na,lh,la,evidence) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (r["id"],policy.version,r["day"],r["liga"],r["season"],r["home"],r["away"],
                     r["ko"],r["captured"],actual.timestamp(),r["market"],state,
                     *(values if values is not None else (None,)*10))).rowcount
            if saved:
                counts[state]+=1
                lines.append(f"• AF {r['id']} | {r['market']} | {state}"+
                    (f" | R3 {values[0]:.1%} W1 {values[1]:.1%} controlo {values[2]:.1%} {policy.label} {values[3]:.1%} | {values[4]} FT" if values else ""))
    lines.append("Estados: "+(", ".join(f"{k} {v}" for k,v in sorted(counts.items())) or "sem novas capturas"))
    lines.append("Candidato isolado, sem alteração R3/W1, odds ou indicação de aposta. Zero pedidos.")
    return "\n".join(lines)


def _matches(q,r,now,policy=ORIGINAL):
    return (q["version"]==policy.version and q["state"]=="observada" and
            (q["league"],q["season"]) in policy.leagues and
            (q["fixture"],q["day"],q["league"],q["season"],q["home"],q["away"],q["ko"],q["cutoff"],q["market"])
            ==(r["id"],r["day"],r["liga"],r["season"],r["home"],r["away"],r["ko"],r["captured"],r["market"])
            and policy.start.timestamp()<=q["cutoff"]<=q["observed"]<=now.timestamp()
            and q["observed"]+MIN_LEAD<=q["ko"]<policy.end.timestamp()
            and datetime.fromtimestamp(q["cutoff"],TZ).date().isoformat()==q["day"]
            ==datetime.fromtimestamp(q["observed"],TZ).date().isoformat()
            ==datetime.fromtimestamp(q["ko"],TZ).date().isoformat()
            and r["market"] in MARKETS and q["r3"]==r["prob"]
            and all(_prob(q[k]) for k in ("r3","w1","control","xg")))


def report(r3,path,now=None,policy=ORIGINAL):
    now=(now or datetime.now(TZ)).astimezone(TZ)
    from datetime import timedelta
    lines=[f"🧠 {policy.label} — VALIDAÇÃO PROSPETIVA | OWNER SHADOW",
           f"Inclusão {policy.start:%d/%m/%Y}–{policy.end-timedelta(days=1):%d/%m/%Y}; revisão a partir de {policy.review:%d/%m}. Zero pedidos.",
           f"Ordem R3 / W1 / CW1 / controlo de golos / {policy.label}."]
    if not Path(path).is_file() or not Path(r3).is_file():
        return "\n".join(lines+["Ainda sem capturas."])
    with closing(_db(path)) as db:
        qs=[dict(q) for q in db.execute("SELECT * FROM candidates WHERE version=?",(policy.version,))]
    with closing(_connect(r3)) as db:
        rs={r["id"]:dict(r) for r in db.execute("SELECT * FROM predictions WHERE captured>=? AND captured<?",
                                                   (policy.start.timestamp(),policy.end.timestamp()))}
    states=Counter(q["state"] for q in qs)
    finals=[];pending=void=invalid=0
    for q in qs:
        if q["state"]!="observada":
            continue
        r=rs.get(q["fixture"])
        if r is None or not _matches(q,r,now,policy):
            invalid+=1
            continue
        y=_result(r,now)
        if y is not None:
            finals.append((r["day"],(q["r3"],q["w1"],(q["r3"]+q["w1"])/2,q["control"],q["xg"]),y))
        elif r["state"]=="void":void+=1
        elif r["state"]=="pending":pending+=1
        else:invalid+=1
    n=len(finals)
    days=len({d for d,_,_ in finals})
    lines.append(f"R3 no período {len(rs)} | estados {policy.label}: "+(", ".join(f"{k} {v}" for k,v in sorted(states.items())) or "nenhum"))
    lines.append(f"Finais pareados {n}/{MIN_FINAL} | dias {days}/{MIN_DAYS} | pendentes {pending} | anulados {void} | inválidos {invalid}")
    if n:
        b=[sum((p[i]-y)**2 for _,p,y in finals)/n for i in range(5)]
        ll=[-sum(log(max(1e-12,p[i] if y else 1-p[i])) for _,p,y in finals)/n for i in range(5)]
        gap=[sum(p[i]-y for _,p,y in finals)/n for i in range(5)]
        lines.extend(["Brier: "+" / ".join(f"{v:.3f}" for v in b),
                      "LogLoss: "+" / ".join(f"{v:.3f}" for v in ll),
                      "Gap (pp): "+" / ".join(f"{v*100:+.1f}" for v in gap)])
    ready=now>=policy.review and n>=MIN_FINAL and days>=MIN_DAYS and pending==invalid==0
    if ready:
        # Fixed day-block bootstrap of primary XG3-W1 Brier difference and
        # incremental xG effect versus the identical-history goals control.
        from random import Random
        groups=defaultdict(list)
        for day,p,y in finals:
            groups[day].append(((p[4]-y)**2-(p[1]-y)**2,(p[4]-y)**2-(p[3]-y)**2))
        blocks=[(len(v),sum(x[0] for x in v),sum(x[1] for x in v)) for _,v in sorted(groups.items())]
        rng=Random(policy.seed); samples=[[],[]]
        for _ in range(2000):
            draw=rng.choices(blocks,k=len(blocks))
            size=sum(x[0] for x in draw)
            for i in range(2):samples[i].append(sum(x[i+1] for x in draw)/size)
        for label,s in zip((f"{policy.label}−W1 (primário)",f"{policy.label}−controlo"),samples):
            s.sort()
            lines.append(f"IC95% Δ Brier {label}: [{s[49]:+.4f}, {s[1949]:+.4f}]")
    lines.append("Gate de amostra/data cumprido; revisão manual necessária." if ready else "Gate de amostra/data ainda não cumprido.")
    lines.append("Sem promoção, ROI, CLV ou conclusão financeira.")
    return "\n".join(lines)
