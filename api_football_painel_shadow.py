"""P1 operational research panel; not a betting selection or commercial model.
Freeze a diversified sample of existing H1 rows, independent of odds/results.
H1 remains the sole source of settlement. No official records or joins written.
"""
from collections import Counter,defaultdict,deque
from contextlib import closing,nullcontext
from datetime import datetime,timedelta
from pathlib import Path
from time import monotonic
import json
import sqlite3

from fonte_api_football_shadow import TZ
from api_football_h_shadow import VERSION
from api_football_recovery_shadow import _valid
from api_football_backtest_shadow import MERCADOS,_observados
from api_football_market_diag_shadow import load_cache
from api_football_betano_alargado_shadow import _sample,_inspect
from api_football_identidade_shadow import relatorio_identidade_shadow
from odds_betano import OddsBetano

CAP=20
RESERVE=50
SECONDS=50

def _ro(path):
    db=sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro",uri=True,timeout=5)
    db.row_factory=sqlite3.Row
    return db

def _rows(path,day):
    with closing(_ro(path)) as db:
        v=db.execute("SELECT v FROM meta WHERE k='version'").fetchone()
        if not v or v[0]!=VERSION:raise ValueError("H incompatível")
        return [dict(r) for r in db.execute("SELECT * FROM predictions WHERE day=?",(day,))]

def _select(rows,now,day):
    # Fixed independent-of-probability sampling: one per league before
    # a second; rotate league and market order by target date.
    groups=defaultdict(deque)
    for r in sorted(rows,key=lambda x:(x["ko"],x["id"])):
        if _valid(r) and r["day"]==day.isoformat() and r["state"]=="pending" and r["captured"]<=now.timestamp()<r["ko"] and r["ko"]-now.timestamp()>=3600:
            groups[r["liga"]].append(r)
    keys=sorted(groups)
    if not keys:return []
    off=day.toordinal()%len(keys);keys=keys[off:]+keys[:off]
    out=[]
    while len(out)<CAP:
        added=False
        for k in keys:
            if not groups[k]:continue
            r=groups[k].popleft()
            idx=(day.toordinal()+len(out))%len(MERCADOS)
            p=json.loads(r["probs"])
            out.append(dict(id=r["id"],liga=r["liga"],season=r["season"],home=r["home"],away=r["away"],ko=r["ko"],
                captured=r["captured"],market=idx,h=p["H"][idx],hc=p["HC"][idx]))
            added=True
            if len(out)==CAP:break
        if not added:break
    return out

def _db(path):
    db=sqlite3.connect(str(path),timeout=5)
    db.execute("CREATE TABLE IF NOT EXISTS p1(day TEXT PRIMARY KEY, created TEXT NOT NULL, panel TEXT NOT NULL, report TEXT)")
    db.commit()
    return db

def _same(r,j):
    return (r["id"],r["liga"],r["season"],r["home"],r["away"],r["ko"])==(
        j["event_id"],j["liga_codigo"],j["season"],j["casa_id"],j["fora_id"],j["timestamp"])

def _short(v):
    return "".join(c for c in str(v) if c.isprintable())[:48]

def _audit(panel,jogos,fixtures,now,alvo,ids_af,odds,permite,prioridade,catalog,clock,mono):
    start=mono()
    # Full calendar is used for ambiguity and league anchor checks; never
    # select a match merely because it has odds. Panel was frozen first.
    _,eligible,base,rejected,blocked=_sample(jogos,fixtures,now,alvo,ids_af)
    by_af={j["event_id"]:(j,i) for j,i in eligible}
    current={j["event_id"]:j for j in jogos if ids_af[j["event_id"]]==1}
    lines=[f"🔗 Base controlada global {base} | candidatos elegíveis {len(eligible)}"]
    state=Counter();calls=available=fresh=ambiguous=0;stop=""
    ctx=getattr(odds,"contexto_operacao",None)
    for r in panel:
        j=current.get(r["id"])
        target=MERCADOS[r["market"]]
        prefix=f"• AF {r['id']} | {target} | H {r['h']:.0%} HC {r['hc']:.0%}"
        if not j or not _same(r,j):
            state["AF não reconfirmado"]+=1;lines.append(prefix+" | AF não reconfirmado");continue
        prefix=f"• {_short(j['casa'])}–{_short(j['fora'])} | {target} | H {r['h']:.0%} HC {r['hc']:.0%}"
        pair=by_af.get(r["id"])
        if not pair:
            state["sem candidato OP elegível"]+=1;lines.append(prefix+" | sem candidato OP");continue
        if stop or mono()-start>=SECONDS or prioridade() or not permite("ODDS_AUTO",RESERVE):
            stop=stop or "tempo/prioridade CLV/quota"
            state["não consultado"]+=1;lines.append(prefix+" | não consultado");continue
        atual=clock()
        if mono()-start>=SECONDS or atual.astimezone(TZ).date()!=now.date() or atual.timestamp()>=r["ko"]:
            stop="tempo/data/kickoff";state["não consultado"]+=1;lines.append(prefix+" | não consultado");continue
        calls+=1
        try:
            with (ctx("MANUAL") if callable(ctx) else nullcontext()):
                data=odds._get_papi("/odds",{"fixtureId":str(pair[1]["fixtureId"]),"bookmakers":"betano.pt","oddsFormat":"decimal","language":"en","verbosity":3})
            st,_,_,a,f,amb=_inspect(data,j,pair[1],clock(),catalog,diagnostic=True)
        except Exception as exc:
            stop="erro "+OddsBetano._motivo_excecao(exc)
            state["erro"]+=1;lines.append(prefix+" | erro técnico");continue
        state[st]+=1
        available+=int(target in a);fresh+=int(target in f);ambiguous+=int(target in amb)
        status="recente" if target in f else "ambíguo" if target in amb else "identificado, sem frescura" if target in a else "não identificado"
        lines.append(prefix+" | "+status)
    lines.extend([f"📡 /odds {calls}/{len(panel)} | mercado auditado identificado {available} | recente {fresh} | ambíguo {ambiguous}",
        "📋 Estados: "+(", ".join(f"{k}: {v}" for k,v in sorted(state.items())) or "nenhum")])
    if stop:lines.append("⚠️ Interrupção: "+stop)
    return lines

def run(path,hpath,b2path,odds,permite,prioridade,agora=None,clock=None,mono=None,sessao=None):
    now=(agora or datetime.now(TZ)).astimezone(TZ)
    clock=clock or (lambda:datetime.now(TZ));mono=mono or monotonic
    day=now.date()+timedelta(days=1);key=day.isoformat()
    title="🧪 P1 — PAINEL OPERACIONAL API-FOOTBALL | SHADOW"
    try:
        # Never create H or B2 data; do not claim a day with no eligible sample.
        if not Path(hpath).is_file():return title+"\n⛔ Coorte H inexistente."
        rows=_rows(hpath,key)
        panel=_select(rows,now,day)
        with closing(_db(path)) as db:
            prior=db.execute("SELECT panel,report FROM p1 WHERE day=?",(key,)).fetchone()
            if prior:return title+"\n♻️ Painel já congelado; zero pedidos adicionais.\n"+(prior[1] or "Auditoria interrompida; painel preservado.")
            if not panel:return title+"\n⚪ Sem jogos H1 elegíveis para amanhã; zero pedidos."
            if not Path(b2path).is_file():return title+"\n⚠️ Cache B2 ausente; painel não congelado."
            with closing(_ro(b2path)) as cache:
                catalog,age=load_cache(cache,now)
            if not catalog:return title+"\n⚠️ Cache B2 expirada/inválida; painel não congelado."
            if prioridade() or not permite("ODDS_AUTO",RESERVE):return title+"\n⛔ CLV prioritário/reserva; painel não congelado."
            if getattr(odds,"provider",None)!="oddspapi" or getattr(odds,"papi_bookmaker",None)!="betano.pt" or not getattr(odds,"configurada",False):
                return title+"\n⛔ OddsPapi/Betano PT não configurada."
            with db:
                claim=db.execute("INSERT OR IGNORE INTO p1 VALUES(?,?,?,NULL)",(key,now.isoformat(),json.dumps(panel,allow_nan=False)))
            if claim.rowcount!=1:return title+"\n♻️ Painel já congelado."
            counts=Counter(MERCADOS[r["market"]] for r in panel)
            lines=[f"📆 {key} | H1 registados {len(rows)} | painel congelado {len(panel)}/20 | ligas {len({r['liga'] for r in panel})}",
                "📊 Mercados de auditoria (rotação fixa): "+", ".join(f"{k}: {v}" for k,v in counts.items()),
                f"📐 Divergência média H/HC: {sum(abs(r['h']-r['hc']) for r in panel)/len(panel)*100:.2f}pp",
                f"📚 Cache B2: {len(catalog)} IDs | idade {age/3600:.1f}h",
                "ℹ️ Amostra de investigação, não ranking de apostas; escolhas feitas sem odds nem resultados."]
            def cb(j,i,n,a,ids):
                return _audit(panel,j,i,n,a,ids,odds,permite,prioridade,catalog,clock,mono)
            audit=relatorio_identidade_shadow(odds,lambda op,res: not prioridade() and permite(op,max(RESERVE,res)),agora=now,sessao=sessao,auditoria=cb)
            result="\n".join(lines+[audit,"🔒 Sem preços guardados/publicados, picks ou associações oficiais. Resultados via H1; sem promoção."])
            with db:db.execute("UPDATE p1 SET report=? WHERE day=?",(result,key))
            return title+"\n"+result
    except Exception as exc:
        return title+"\n⚠️ Erro técnico ("+type(exc).__name__+"); painel eventualmente congelado preservado. Sem alterações oficiais."

def status(path,hpath,agora=None):
    now=(agora or datetime.now(TZ)).astimezone(TZ)
    title="📊 P1 — RESULTADOS DO PAINEL | SHADOW"
    if not Path(path).is_file():return title+"\nℹ️ Ainda sem painéis."
    try:
        with closing(_ro(path)) as db:
            rr=db.execute("SELECT day,panel FROM p1 ORDER BY day DESC LIMIT 30").fetchall()
        counts=Counter();metrics=[];lines=[title,"🔒 Leitura dos resultados H1 existentes; não recalcula previsões."]
        for row in rr:
            panel=json.loads(row["panel"])
            actual={r["id"]:r for r in _rows(hpath,row["day"])}
            dayc=Counter()
            for p in panel:
                r=actual.get(p["id"])
                if not r or any(p[k]!=r[k] for k in ("liga","season","home","away","ko","captured")):
                    dayc["não reconciliado"]+=1;continue
                if r["state"]!="settled":
                    dayc[r["state"]]+=1;continue
                if type(r["gh"]) is not int or type(r["ga"]) is not int or min(r["gh"],r["ga"])<0:
                    dayc["não reconciliado"]+=1;continue
                y=_observados({"golos_casa":r["gh"],"golos_fora":r["ga"]})[p["market"]]
                metrics.append((p["h"],p["hc"],y));dayc["settled"]+=1
            counts.update(dayc)
            lines.append(f"• {row['day']}: {len(panel)} | liquidados {dayc['settled']} | pendentes {dayc['pending']} | outros {sum(dayc.values())-dayc['settled']-dayc['pending']}")
        lines.append(f"📈 Últimos 30 painéis: liquidados {counts['settled']} | pendentes {counts['pending']} | anulados {counts['void']} | expirados {counts['expired']} | não reconciliados {counts['não reconciliado']}")
        if metrics:
            lines.append("📉 Brier da amostra (menor é melhor): H %.4f | HC %.4f"%(sum((h-y)**2 for h,c,y in metrics)/len(metrics),sum((c-y)**2 for h,c,y in metrics)/len(metrics)))
        lines.append("⚠️ Amostra experimental, não taxa de acerto de apostas nem ROI; validação integral H1 continua separada.")
        return "\n".join(lines)
    except Exception as exc:
        return title+"\n⚠️ Consulta indisponível ("+type(exc).__name__+"); sem alterações."
