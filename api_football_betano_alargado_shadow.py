"""B1 manual descriptive Betano PT coverage audit, never writes official odds.
At most one round/day. Samples chosen before reading any prices; no estimate
of whole-catalogue coverage. Shared transport/quota stays on polling thread.
"""
from collections import Counter,defaultdict,deque
from contextlib import closing,nullcontext
from datetime import datetime
from math import isfinite
from pathlib import Path
from time import monotonic
import logging
import sqlite3

from fonte_api_football_shadow import TZ
from api_football_identidade_shadow import relatorio_identidade_shadow,categoria,_par_controlado,_contexto_incompativel
from api_football_mapa_shadow import _safe_pairs,_id
from odds_identidade_guard import _normalizar,verificar_hora_fixture,classificar_frescura
from odds_auditoria import AuditoriaOdds
from odds_mercados_shadow import _familia_mercado
from odds_betano import OddsBetano

CAP=12
RESERVE=44
SECONDS=45
TARGETS=("Under 2.5 Golos","Under 3.5 Golos","Over 1.5 Golos","Ambas Marcam","Vitória Casa","Empate","Vitória Fora")
FLAGS=("sim","não","ausente")
SENIOR={"ESPN candidata","outras sénior/indeterminadas"}

def _flag(i):
    return "sim" if i.get("hasOdds") is True else "não" if i.get("hasOdds") is False else "ausente"

def _short(x,n=42):
    return " ".join(str(x or "?").split())[:n]

def _sample(jogos,fixtures,now,alvo,ids_af):
    rows,rejected=_safe_pairs(jogos,fixtures,now,alvo,ids_af)
    af={_id(j.get("event_id")):j for j in jogos}
    op={_id(i.get("fixtureId")):i for i in fixtures if isinstance(i,dict)}
    leagues=defaultdict(set); reverse=defaultdict(set); supports=Counter()
    for r in rows:
        leagues[r[4]].add(r[5]);reverse[r[5]].add(r[4]);supports[r[4],r[5]]+=1
    groups=defaultdict(deque)
    eligible=[]
    blocked=Counter()
    for r in rows:
        j,i=af[r[0]],op[r[1]]
        lid,tid=r[4],r[5]
        if len(leagues[lid])!=1 or len(reverse[tid])!=1:
            blocked["liga em conflito"]+=1;continue
        if categoria(j) not in SENIOR:
            blocked["fora sénior/indeterminada"]+=1;continue
        a,b=_normalizar(j.get("liga")),_normalizar(i.get("tournamentName"))
        if not (a and a==b) and supports[lid,tid]<3:
            blocked["liga sem nome igual/âncora"]+=1;continue
        eligible.append((j,i))
    # Rotate flag strata, prefer one event per league across all strata.
    # No probabilities, prices or outcomes involved. Max two per league.
    for j,i in sorted(eligible,key=lambda p:(p[0]["timestamp"],p[0]["event_ref"])):
        groups[_flag(i)].append((j,i))
    selected=[];used=Counter();seen=set()
    for maximum in (1,2):
        while len(selected)<CAP:
            progress=False
            for flag in FLAGS:
                for j,i in groups[flag]:
                    key=j["event_ref"]
                    if key not in seen and used[j["liga_codigo"]]<maximum:
                        selected.append((j,i));seen.add(key);used[j["liga_codigo"]]+=1
                        progress=True;break
                if len(selected)==CAP:break
            if not progress:break
    return selected,eligible,len(rows),rejected,blocked

def _catalog(raw):
    if not isinstance(raw,list) or len(raw)>50000:return {}
    out={};dupes=set()
    for m in raw:
        if not isinstance(m,dict):continue
        mid=_id(m.get("marketId"))
        if not mid:continue
        if mid in out:dupes.add(mid);continue
        oo=m.get("outcomes")
        outcomes={};bad=set()
        if isinstance(oo,list):
            for o in oo:
                if not isinstance(o,dict):continue
                oid=_id(o.get("outcomeId"))
                if not oid:continue
                if oid in outcomes:bad.add(oid)
                outcomes[oid]=str(o.get("outcomeName") or "")
        for oid in bad:outcomes.pop(oid,None)
        out[mid]={"name":str(m.get("marketName") or ""),"period":str(m.get("period") or ""),
                  "handicap":m.get("handicap"),"playerProp":m.get("playerProp",False),
                  "outcomes":outcomes}
    for mid in dupes:out.pop(mid,None)
    return out

def _target_match(target,meta,label,j):
    if not label or meta.get("playerProp") or not meta.get("period") or not AuditoriaOdds._periodo_compativel(meta):return False
    if not AuditoriaOdds._mercado_compativel("Vitória Casa" if target=="Empate" else target,meta):return False
    name=_normalizar(label)
    if target=="Empate":return name in {"draw","x","empate"}
    if target.startswith(("Under ","Over ")):
        # Require explicit numerical handicap, not text substring or outcome ID.
        line=AuditoriaOdds._linha_numero(meta.get("handicap"))
        if line is None or line!=float(target.split()[1]):return False
        return name in {target.split()[0].lower(),_normalizar(" ".join(target.split()[:2]))}
    if target=="Ambas Marcam":return name in {"yes","sim"}
    if target=="Vitória Casa":return name in {"1","home",_normalizar(j["casa"])}
    if target=="Vitória Fora":return name in {"2","away",_normalizar(j["fora"])}
    if target=="1X (Casa ou Empate)":return name in {"1x","home or draw","home draw","1 or x","1 x"}
    if target=="X2 (Empate ou Fora)":return name in {"x2","draw or away","draw away","x or 2","x 2"}
    return False

def _inspect(data,j,i,now,catalog,diagnostic=False,target_ages=None,target_quotes=None,quote_targets=(),pair_check=None):
    counts=Counter();families=set();targets=defaultdict(list);ages=defaultdict(list);quotes=defaultdict(list)
    checked_targets=tuple(dict.fromkeys(TARGETS+tuple(quote_targets))) if target_quotes is not None else TARGETS
    def result(state):
        available={t for t,v in targets.items() if len(v)==1}
        fresh={t for t,v in targets.items() if len(v)==1 and v[0] is None}
        ambiguous={t for t,v in targets.items() if len(v)>1}
        if target_ages is not None:
            target_ages.update({k:v[0] for k,v in ages.items() if k in available and len(v)==1})
        if target_quotes is not None:
            target_quotes.update({k:v[0] for k,v in quotes.items() if k in available and len(v)==1})
        return state,counts,families,available,fresh,ambiguous
    if not isinstance(data,dict) or _id(data.get("fixtureId"))!=_id(i.get("fixtureId")):
        return result("ID/payload não comprovado")
    a=_par_controlado(j["casa"],j["fora"])
    b=_par_controlado(data.get("participant1Name"),data.get("participant2Name"))
    if not a or a!=b:
        if pair_check is None or not pair_check(j,i,data):return result("nomes não comprovados")
    if _contexto_incompativel(j,data):return result("contexto incompatível")
    for field in ("tournamentId","participant1Id","participant2Id"):
        if data.get(field) is not None and _id(data.get(field))!=_id(i.get(field)):
            return result("IDs de contexto incompatíveis")
    if data.get("startTime") and not verificar_hora_fixture(j["timestamp"],data["startTime"],True)[0]:
        return result("hora incompatível")
    if now.timestamp()>=j["timestamp"]:return result("jogo já iniciado")
    if not data.get("startTime"):counts["hora apenas catálogo"]+=1
    books=data.get("bookmakerOdds")
    if not isinstance(books,dict):
        if diagnostic:
            from api_football_market_diag_shadow import missing_books
            return result(missing_books(data))
        return result("estrutura desconhecida")
    if "betano.pt" not in books:return result("Betano ausente")
    book=books["betano.pt"]
    if not isinstance(book,dict):return result("estrutura Betano desconhecida")
    if book.get("suspended") is True or book.get("bookmakerIsActive") is False:return result("Betano suspensa")
    if book.get("bookmakerIsActive") is not True:return result("estado Betano não explícito")
    markets=book.get("markets")
    if not isinstance(markets,dict):return result("mercados desconhecidos")
    if len(markets)>30000:return result("mercados acima do limite")
    for mid,m in markets.items():
        if not isinstance(m,dict) or m.get("marketActive") is not True:continue
        outcomes=m.get("outcomes")
        if not isinstance(outcomes,dict):continue
        meta=catalog.get(str(mid))
        market_active=False
        for oid,o in outcomes.items():
            if not isinstance(o,dict) or not isinstance(o.get("players"),dict):continue
            for p in o["players"].values():
                if not isinstance(p,dict) or p.get("active") is not True:continue
                price=p.get("price")
                if isinstance(price,bool):continue
                try:price=float(price)
                except (TypeError,ValueError,OverflowError):continue
                if not isfinite(price) or price<=1:continue
                market_active=True;counts["preços ativos"]+=1
                freshness=classificar_frescura(p.get("bookmakerChangedAt") or p.get("changedAt"),now)
                counts[freshness or "recentes"]+=1
                if not meta or p.get("playerName"):continue
                label=meta.get("outcomes",{}).get(str(oid))
                for target in checked_targets:
                    if _target_match(target,meta,label,j):
                        targets[target].append(freshness)
                        if target_quotes is not None:
                            quotes[target].append((price,p.get("bookmakerChangedAt") or p.get("changedAt"),str(mid),str(oid)))
                        if target_ages is not None:
                            from odds_identidade_guard import _instante_iso
                            stamp=_instante_iso(p.get("bookmakerChangedAt") or p.get("changedAt"))
                            ages[target].append(round((now.timestamp()-stamp)/60,1) if stamp is not None else None)
        if market_active:
            counts["mercados ativos"]+=1
            if not meta or not meta.get("name"):
                counts["mercados sem tradução"]+=1
            else:families.add(_familia_mercado(meta["name"]))
    return result("ativo recente" if counts["recentes"] else "ativo sem frescura comprovada" if counts["preços ativos"] else "sem preço ativo explícito")

def auditar(jogos,fixtures,now,alvo,ids_af,odds,permite,clock=None,mono=None,b2_db=None):
    clock=clock or (lambda:datetime.now(TZ));mono=mono or monotonic
    start=mono()
    selected,eligible,base,rejected,blocked=_sample(jogos,fixtures,now,alvo,ids_af)
    lines=[f"📆 {alvo} | AF {len(jogos)} | OP {len(fixtures)} | base controlada {base}",
           f"🔗 Elegíveis para amostra {len(eligible)} | selecionados {len(selected)}/{CAP} | rejeições adicionais {rejected}",
           "🚫 Fora da amostra: "+(", ".join(f"{k}: {v}" for k,v in sorted(blocked.items())) or "nenhum"),
           "📊 Flags genéricos elegíveis: "+", ".join(f"{k} {sum(_flag(i)==k for j,i in eligible)}" for k in FLAGS)]
    if b2_db is not None:
        from api_football_market_diag_shadow import report_category
        evidence,_=_safe_pairs(jogos,fixtures,now,alvo,ids_af)
        lines.append(report_category(jogos,fixtures,evidence))
    if not selected:return lines+["⚠️ Sem amostra elegível; zero pedidos de preços."]
    if getattr(odds,"papi_bookmaker",None)!="betano.pt":return lines+["⛔ Fonte não configurada para Betano PT."]
    catalog={};ctx=getattr(odds,"contexto_operacao",None);market_calls=0
    # Independent catalogue, no production cache writes.
    if mono()-start>=SECONDS:return lines+["⚠️ Limite temporal; zero pedidos de mercados/preços."]
    if permite("ODDS_AUTO",RESERVE):
        if mono()-start>=SECONDS:return lines+["⚠️ Limite temporal; zero pedidos de mercados/preços."]
        market_calls=1
        try:
            with (ctx("MANUAL") if callable(ctx) else nullcontext()):
                if b2_db is None:
                    catalog=_catalog(odds._get_papi("/markets",{"language":"en"}))
                else:
                    from api_football_market_diag_shadow import parse,store_cache,load_cache
                    raw=odds._get_papi("/markets",{"language":"en","sportId":10})
                    catalog,form,stats=parse(raw)
                    lines.append("🧪 /markets sportId=10: "+form)
                    lines.append("📋 Linhas "+str(stats["rows"])+" | futebol "+str(stats["football"])+" | outros "+str(stats["other sport"])+" | sem sportId "+str(stats["missing sport"])+" | inválidas "+str(stats["invalid"]+stats["invalid outcomes"])+" | IDs duplicados "+str(stats["duplicates"])+" | acima do limite "+str(stats["limit"]))
                    if catalog:
                        store_cache(b2_db,clock(),catalog)
                        lines.append("💾 Metadados validados nesta ronda, cache B2 atualizada.")
                    else:
                        catalog,age=load_cache(b2_db,clock())
                        if catalog:
                            lines.append(f"⚠️ Resposta sem catálogo utilizável; cache B2 validada há {age/3600:.1f}h (≤24h), não confirma atualização atual.")
                        else:
                            lines.append("⚠️ Sem cache B2 válida; nenhuma tradução presumida.")
        except Exception as exc:
            return lines+["⚠️ Catálogo /markets falhou ("+OddsBetano._motivo_excecao(exc)+"); /markets tentado 1, /odds 0; sem repetição."]
    else:return lines+["⛔ Reserva CLV/quota: auditoria suspensa."]
    lines.append(f"📚 Catálogo de mercados: {len(catalog)} IDs traduzidos ("+("metadados B2" if b2_db is not None else "pedido independente")+").")
    if not catalog:lines.append("⚠️ Tradução indisponível: zero seleções identificadas não prova ausência de mercados.")
    states=Counter();counts=Counter();families=Counter();active=Counter();fresh=Counter();ambiguous=Counter()
    flags=defaultdict(Counter);leagues=defaultdict(Counter);attempted=0;stop=""
    for j,i in selected:
        if mono()-start>=SECONDS:stop="limite de tempo entre pedidos";break
        if not permite("ODDS_AUTO",RESERVE):stop="reserva CLV/quota";break
        if mono()-start>=SECONDS:stop="limite de tempo entre pedidos";break
        atual=clock()
        if atual.astimezone(TZ).date()!=now.date():stop="mudança de dia";break
        if atual.timestamp()>=j["timestamp"]:stop="jogo já iniciado";break
        attempted+=1
        try:
            with (ctx("MANUAL") if callable(ctx) else nullcontext()):
                data=odds._get_papi("/odds",{"fixtureId":str(i["fixtureId"]),"bookmakers":"betano.pt","oddsFormat":"decimal","language":"en","verbosity":3})
            state,c,f,a,r,amb=_inspect(data,j,i,clock(),catalog,diagnostic=b2_db is not None)
        except Exception as exc:
            state="erro de consulta ("+OddsBetano._motivo_excecao(exc)+")"
            states[state]+=1;flags[_flag(i)][state]+=1;leagues[(j["liga_codigo"],j["liga"])][state]+=1
            stop="erro de consulta; sem repetição";break
        states[state]+=1;counts.update(c);families.update(f);active.update(a);fresh.update(r);ambiguous.update(amb)
        flags[_flag(i)][state]+=1;leagues[(j["liga_codigo"],j["liga"])][state]+=1
    lines.extend([f"📡 /odds tentados {attempted}/{len(selected)} | /markets {market_calls} | ligas consultadas {len(leagues)}",
                  f"✅ Eventos ativos recentes {states['ativo recente']} | ativos sem frescura comprovada {states['ativo sem frescura comprovada']}",
                  "📋 Estados: "+(", ".join(f"{k}: {v}" for k,v in sorted(states.items())) or "sem consultas"),
                  f"🔎 Mercados ativos {counts['mercados ativos']} | sem tradução {counts['mercados sem tradução']} | hora apenas no catálogo {counts['hora apenas catálogo']}",
                  f"🕒 Preços ativos {counts['preços ativos']} | recentes {counts['recentes']} | antigos {counts['odd_desatualizada']} | sem data {counts['odd_sem_data_atualizacao']} | futuros {counts['odd_data_futura']}",
                  "📊 Flags (tentados / ativo / recente):"])
    for k in FLAGS:
        v=flags[k];lines.append(f"• {k}: {sum(v.values())} / {v['ativo recente']+v['ativo sem frescura comprovada']} / {v['ativo recente']}")
    lines.append("🎯 Seleções FT identificadas únicas / recentes / ambíguas (eventos):")
    for t in TARGETS:lines.append(f"• {t}: {active[t]} / {fresh[t]} / {ambiguous[t]}")
    lines.append("📚 Famílias por evento (aproximação pelo nome): "+(", ".join(f"{k} {v}" for k,v in sorted(families.items())) or "não identificadas"))
    lines.append("🏆 Ligas da amostra (tentados / ativos / recentes):")
    for (lid,name),v in sorted(leagues.items()):
        lines.append(f"• AF {lid} {_short(name,30)}: {sum(v.values())} / {v['ativo recente']+v['ativo sem frescura comprovada']} / {v['ativo recente']}")
    if stop:lines.append("⚠️ Interrompido: "+stop)
    lines.extend(["⚠️ Amostra dirigida; não estima toda a cobertura nem comprova preços no site. Frescura = regra existente (≤6h, tolerância futura 5 min).",
                  "🔒 Sem preços guardados/publicados, picks ou associações; quota técnica mantida. Transporte pode repetir HTTP 429; limite temporal entre pedidos."])
    return lines

def executar_b1(path,odds,permite,agora=None,sessao=None,clock=None,b2=False):
    now=agora or datetime.now(TZ)
    if now.utcoffset() is None:return "⛔ Data sem fuso."
    now=now.astimezone(TZ);day=now.date().isoformat()
    try:
        with closing(sqlite3.connect(str(path),timeout=5)) as db:
            with db:
                table="b2_runs" if b2 else "b1_runs"
                db.execute(f"CREATE TABLE IF NOT EXISTS {table}(day TEXT PRIMARY KEY,report TEXT)")
                if b2:
                    from api_football_market_diag_shadow import cache_schema
                    cache_schema(db)
                c=db.execute(f"INSERT OR IGNORE INTO {table} VALUES(?,NULL)",(day,))
            if c.rowcount!=1:
                r=db.execute(f"SELECT report FROM {table} WHERE day=?",(day,)).fetchone()
                return ("ℹ️ B2" if b2 else "ℹ️ B1")+" já tentado hoje; zero novos pedidos.\n"+(r[0] or "Ronda interrompida; sem nova tentativa hoje.")
            result=relatorio_identidade_shadow(odds,permite,agora=now,sessao=sessao,
                auditoria=lambda j,i,n,a,ids:auditar(j,i,n,a,ids,odds,permite,clock=clock,b2_db=db if b2 else None))
            if b2:result=result.replace("BETANO B1 SHADOW","BETANO B2 SHADOW",1)
            with db:db.execute(f"UPDATE {table} SET report=? WHERE day=?",(result,day))
            return result
    except Exception as exc:
        logging.warning("AF_B1_SHADOW | falha tipo=%s",type(exc).__name__)
        return "⚠️ B1 indisponível ("+type(exc).__name__+"). Sem alterações oficiais."
