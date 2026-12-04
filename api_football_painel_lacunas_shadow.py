"""P1 identity gap audit, catalogue-only. No approved mappings or price calls.
Reuses existing eligibility gates and frozen P1 sample, never replaces games.
"""
from collections import Counter,defaultdict
from contextlib import closing
from datetime import datetime,timedelta
from pathlib import Path
import json
import sqlite3

from fonte_api_football_shadow import TZ
from api_football_painel_shadow import _ro,_same,_short,CAP
from api_football_identidade_shadow import (
    relatorio_identidade_shadow,comparar_catalogos,_par_controlado,_contexto_incompativel,categoria)
from api_football_mapa_shadow import _safe_pairs,_id
from api_football_betano_alargado_shadow import _sample,SENIOR
from odds_identidade_guard import _normalizar,verificar_hora_fixture

def _time(i):
    try:
        d=datetime.fromisoformat(str(i.get("startTime") or "").replace("Z","+00:00"))
        return d if d.utcoffset() is not None else None
    except (ValueError,TypeError,OverflowError):return None

def _label(i):
    return f"{_short(i.get('participant1Name'))}–{_short(i.get('participant2Name'))} | {_short(i.get('tournamentName'))}"

def diagnose(panel,jogos,fixtures,now,alvo,ids_af):
    _,eligible,base,rejected,blocked=_sample(jogos,fixtures,now,alvo,ids_af)
    safe,_=_safe_pairs(jogos,fixtures,now,alvo,ids_af)
    pairs=[]
    comparar_catalogos(jogos,fixtures,now,alvo,controlado=True,pares=pairs)
    controlled={j["event_id"]:i for j,i in pairs}
    used={_id(i.get("fixtureId")) for _,i in pairs}
    accepted={j["event_id"] for j,_ in eligible}
    current={j["event_id"]:j for j in jogos}
    op={_id(i.get("fixtureId")):i for i in fixtures if isinstance(i,dict)}
    raw_ids=Counter(_id(i.get("fixtureId")) for i in fixtures if isinstance(i,dict))
    by_af={r[0]:r for r in safe}
    leagues=defaultdict(set);reverse=defaultdict(set);support=Counter()
    for r in safe:
        leagues[r[4]].add(r[5]);reverse[r[5]].add(r[4]);support[r[4],r[5]]+=1
    indexed=[]
    for i in fixtures:
        if not isinstance(i,dict):continue
        p=_par_controlado(i.get("participant1Name"),i.get("participant2Name"))
        if p:indexed.append((p,i,_time(i)))
    states=Counter();lines=[]
    for r in panel:
        aid=r["id"];j=current.get(aid);detail=""
        if ids_af[aid]>1:
            state="ID AF duplicado"
        elif not j:
            state="AF não consta como futuro NS"
        elif not _same(r,j):
            state="AF mudou identidade/horário"
        elif aid in accepted:
            state="elegível B2"
        elif _id(aid) in by_af:
            sr=by_af[_id(aid)];i=op[sr[1]];lid,tid=sr[4],sr[5]
            a,b=_normalizar(j.get("liga")),_normalizar(i.get("tournamentName"))
            detail=f"AF {_short(j['liga'])} / OP {_short(i.get('tournamentName'))}; âncoras {support[lid,tid]}"
            if len(leagues[lid])!=1 or len(reverse[tid])!=1:state="conflito de liga"
            elif categoria(j) not in SENIOR:state="categoria fora da amostra B2"
            elif not (a and a==b) and support[lid,tid]<3:state="liga sem âncora suficiente"
            else:state="bloqueio B2 não discriminado"
        elif aid in controlled:
            i=controlled[aid]
            if not _id(i.get("fixtureId")) or not _id(i.get("tournamentId")):state="ID OP de jogo/liga inválido"
            elif raw_ids[_id(i.get("fixtureId"))]!=1:state="ID OP duplicado no catálogo"
            else:state="rejeitado na validação adicional"
            detail=_label(i)
        else:
            p=_par_controlado(j.get("casa"),j.get("fora"))
            same=[(i,d) for q,i,d in indexed if p and p==q]
            valid=[i for i,d in same if d and d>now and d.astimezone(TZ).date()==alvo and str(i.get("fixtureId") or "").strip()]
            timed=[i for i in valid if verificar_hora_fixture(j["timestamp"],i.get("startTime"),True)[0]]
            compatible=[i for i in timed if not _contexto_incompativel(j,i)]
            if same:
                if not valid:state="par presente; data/hora/ID inválido"
                elif not timed:state="par presente; hora incompatível"
                elif not compatible:state="par presente; contexto incompatível"
                else:state="par presente; ambiguidade/ID disputado"
                detail=f"pares {len(same)}; horário compatível {len(timed)}; contexto compatível {len(compatible)}"
                if len(same)==1:detail+="; "+_label(same[0][0])
            else:
                hints=[]
                for q,i,d in indexed:
                    if not p or not d or d<=now or d.astimezone(TZ).date()!=alvo:continue
                    if p[2:]!=q[2:] or sum(p[k]==q[k] for k in (0,1))!=1:continue
                    if _contexto_incompativel(j,i) or not verificar_hora_fixture(j["timestamp"],i.get("startTime"),True)[0]:continue
                    hints.append(i)
                clean=[i for i in hints if _id(i.get("fixtureId")) and raw_ids[_id(i.get("fixtureId"))]==1 and _id(i.get("fixtureId")) not in used]
                if len(hints)==len(clean)==1:
                    state="pista de uma equipa"
                    detail=_label(clean[0])+" (hipótese, não identidade)"
                elif hints:
                    state="pistas múltiplas/ID indisponível"
                    detail=f"{len(hints)} pistas; {len(clean)} sem conflito básico"
                else:
                    state="sem par nem pista controlada"
        states[state]+=1
        name=f"{_short(j['casa'])}–{_short(j['fora'])}" if j else f"AF {aid}"
        lines.append(f"• {name}: {state}"+(f" — {detail}" if detail else ""))
    return [f"📆 {alvo} | painel original {len(panel)} | AF futuro NS {len(jogos)} | catálogo OP {len(fixtures)}",
        f"🔗 Base global {base} | elegíveis globais {len(eligible)} | rejeições adicionais {rejected}",
        "📋 Motivos exclusivos: "+", ".join(f"{k}: {v}" for k,v in sorted(states.items())),
        *lines,
        "⚠️ Nova fotografia do catálogo, não reconstrução da ronda P1 anterior. Sem par/pista não prova ausência do evento; pistas não comprovam identidade.",
        "🔒 Zero /odds ou /markets; nenhuma associação aprovada, alteração de regras ou preço guardado."]

def run(path,panel_path,odds,permite,prioridade,arg="",agora=None,sessao=None,diagnostic=None,title="🔍 P1 — LACUNAS DE IDENTIDADE | SHADOW"):
    diagnostic=diagnostic or diagnose
    now=agora or datetime.now(TZ)
    if now.utcoffset() is None:return title+"\n⛔ Data sem fuso."
    now=now.astimezone(TZ)
    if arg not in ("","hoje","amanha","amanhã"):return title+"\nFormato: /api_football_painel_lacunas [hoje|amanha]"
    alvo=now.date()+timedelta(days=0 if arg=="hoje" else 1);key=alvo.isoformat()
    try:
        if not Path(panel_path).is_file():return title+"\n⚪ Painel P1 inexistente."
        with closing(_ro(panel_path)) as db:
            row=db.execute("SELECT panel FROM p1 WHERE day=?",(key,)).fetchone()
        if not row:return title+"\n⚪ Sem painel congelado para "+key+"; zero pedidos."
        panel=json.loads(row["panel"])
        if not isinstance(panel,list) or not 1<=len(panel)<=CAP or len({r["id"] for r in panel})!=len(panel):
            return title+"\n⛔ Painel inválido."
        with closing(sqlite3.connect(str(path),timeout=5)) as db:
            db.execute("CREATE TABLE IF NOT EXISTS gap_runs(day TEXT PRIMARY KEY,report TEXT)")
            prior=db.execute("SELECT report FROM gap_runs WHERE day=?",(key,)).fetchone()
            if prior:return title+"\n♻️ Ronda já reclamada; zero pedidos adicionais.\n"+(prior[0] or "Consulta interrompida.")
            if prioridade() or not permite("ODDS_AUTO",44):return title+"\n⛔ CLV prioritário/reserva."
            with db:c=db.execute("INSERT OR IGNORE INTO gap_runs VALUES(?,NULL)",(key,))
            if c.rowcount!=1:return title+"\n♻️ Ronda já reclamada."
            result=[]
            def collect(j,i,n,a,ids):
                result.extend(diagnostic(panel,j,i,n,a,ids))
                return result
            raw=relatorio_identidade_shadow(odds,lambda op,res:not prioridade() and permite(op,max(44,res)),agora=now,sessao=sessao,recolher=collect,alvo_data=alvo)
            report="\n".join(result) if result else raw
            with db:db.execute("UPDATE gap_runs SET report=? WHERE day=?",(report,key))
            return title+"\n"+report
    except Exception as exc:
        return title+"\n⚠️ Consulta indisponível ("+type(exc).__name__+"); sem alterações oficiais."
