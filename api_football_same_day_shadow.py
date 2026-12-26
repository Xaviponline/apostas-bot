"""R2: same-day AF-only recovery rehearsal of the legacy league model/selector.
No official bot/analyser instance, ESPN IDs, odds, persistence or publications.
The original pure Poisson league calculation and V1.2 selection are reused;
this is not parity with the production multi-competition/ESPN history path.
"""
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from time import monotonic
import os
import requests

from fonte_api_football_shadow import TZ, _config, _pedir, _inteiro
from api_football_motor_shadow import _fixture, _historico, _analise, RESERVE
from api_football_forca_shadow import UNIVERSO
from api_football_identidade_shadow import chave_prioridade, categoria
from analisador_inteligente import AnalisadorInteligente
from api_football_weighted_strength import fit as weighted_fit, predict as weighted_predict
from api_football_r3_coverage import PANEL_CAP,EXTRA_CAP,VERSION as COVERAGE_VERSION,E2_VERSION,E2_START,policy_for,e2_identity,verified_keys,supported

MAX_LEAGUES = 30
MAX_SECONDS = 90
MIN_LEAD = 15 * 60
HISTORY_DAYS = 70
PRIORITY = (39, 140, 135, 78, 61, 94, 40)

def _unique(items):
    """Quarantine all copies of duplicate IDs, including malformed copies."""
    ids = Counter()
    for item in items:
        f = item.get("fixture") if isinstance(item, dict) else None
        if isinstance(f, dict):
            fid = _inteiro(f.get("id"))
            if fid is not None:
                ids[fid] += 1
    return [item for item in items if isinstance(item, dict)
            and isinstance(item.get("fixture"), dict)
            and ids[_inteiro(item["fixture"].get("id"))] == 1]

def _future(j, now, day):
    return (j is not None and j["status"] == "NS"
            and datetime.fromtimestamp(j["timestamp"], TZ).date() == day
            and j["timestamp"] - now.timestamp() >= MIN_LEAD)

def _candidates(items, now):
    groups = defaultdict(list)
    for item in _unique(items):
        j = _fixture(item)
        if not _future(j, now, now.date()):
            continue
        if j["liga_codigo"] not in UNIVERSO or categoria(j) not in {
                "ESPN candidata", "outras sénior/indeterminadas"}:
            continue
        groups[(j["liga_codigo"], j["season"])].append(j)
    return groups

def _priority(key, groups):
    return (PRIORITY.index(key[0]) if key[0] in PRIORITY else len(PRIORITY),
            chave_prioridade(key, groups[key]))

def report(agora=None, sessao=None, clock=None, capture=None, audit_capture=None, history_capture=None):
    lines = ["🛠️ R2 — RECUPERAÇÃO DO MOTOR DIÁRIO | OWNER SHADOW",
             "🔒 Ensaio de hoje: API-Football + cálculo base Poisson e filtros V1.2.",
             "Sem odds, picks publicadas, snapshots oficiais ou promoção H1/HC."]
    def finish(message):
        return "\n".join(lines + [message])
    now = agora or datetime.now(TZ)
    if now.utcoffset() is None:
        return finish("⛔ Hora sem fuso.")
    now = now.astimezone(TZ)
    clock = clock or (lambda: datetime.now(TZ))
    key = _config(os.environ.get("API_FOOTBALL_KEY"))
    if not key:
        return finish("⛔ Chave indisponível.")
    sessao = sessao or requests.Session()
    raw, err = _pedir(sessao, "/status", key)
    d = raw.get("response") if not err and isinstance(raw, dict) else None
    sub = d.get("subscription") if isinstance(d, dict) else None
    req = d.get("requests") if isinstance(d, dict) else None
    if not isinstance(sub, dict) or not isinstance(req, dict):
        return finish("⛔ Status/quota indisponível.")
    used, lim = _inteiro(req.get("current")), _inteiro(req.get("limit_day"))
    if (sub.get("active") is not True or str(sub.get("plan") or "").lower() not in
            {"pro", "ultra", "mega"} or None in (used, lim)
            or lim-used < MAX_LEAGUES+1+RESERVE):
        return finish("⛔ Plano/quota insuficiente; calendário não consultado.")
    deadline = monotonic()+MAX_SECONDS
    day = now.date()
    raw, err = _pedir(sessao, "/fixtures", key,
                      {"date":day.isoformat(), "timezone":"Europe/Lisbon"})
    if err:
        return finish("⛔ Calendário: "+err)
    items = raw.get("response")
    if not isinstance(items, list) or len(items)>2500:
        return finish("⛔ Calendário inválido.")
    groups = _candidates(items, now)
    choices = sorted(groups, key=lambda k:_priority(k, groups))[:MAX_LEAGUES]
    base_count=sum(len(js) for js in groups.values())
    extra_keys=set()
    extra_policies={}
    meta_calls=0
    if capture is not None:
        # Keep the original league groups first. Use spare capacity only;
        # the previous universe, H1, and all historical selections stay frozen.
        extra_groups=defaultdict(list)
        categories=Counter()
        outside=Counter()
        for item in _unique(items):
            j=_fixture(item)
            if not _future(j,now,day):continue
            categories[categoria(j)]+=1
            if j["liga_codigo"] not in UNIVERSO and policy_for(j,day):
                extra_groups[(j["liga_codigo"],j["season"])].append(j)
            elif (j["liga_codigo"],j["season"]) not in groups or categoria(j) not in {"ESPN candidata","outras sénior/indeterminadas"}:
                outside[(j["liga_codigo"],j["season"],j["pais"],j["liga"],categoria(j))]+=1
        lines.append("🌍 Futuros NS com antecedência suficiente: "+str(sum(categories.values()))+
                     " | universo original "+str(base_count)+" | candidatos de novas ligas "+str(sum(map(len,extra_groups.values()))))
        lines.append("🔎 Cobertura por categoria: "+", ".join(f"{k} {v}" for k,v in sorted(categories.items())))
        expansion_label="E1/E2" if day>=E2_START else "E1"
        lines.append(f"Fora do universo/candidatos {expansion_label}: {sum(outside.values())} jogos em {len({(k[0],k[1]) for k in outside})} ligas/épocas.")
        senior=[(k,n) for k,n in outside.items() if k[4] in {"ESPN candidata","outras sénior/indeterminadas"}]
        for (lid,season,country,name,cat),n in sorted(senior,key=lambda x:(-x[1],x[0]))[:6]:
            lines.append(f"• Candidata a auditoria (não aprovada): AF {lid}/{season} | {country[:25]} / {name[:40]} | {n} jogos")
        if extra_groups and len(choices)<MAX_LEAGUES and lim-used>=MAX_LEAGUES+2+RESERVE and monotonic()<deadline:
            meta_calls=1
            meta,meta_error=_pedir(sessao,"/leagues",key,{"type":"league","current":"true"})
            if meta_error and ("limite" in meta_error or "HTTP 429" in meta_error):
                return finish("⚠️ Quota/limite durante validação de novas ligas; ronda não congelada.")
            if not meta_error:
                verified=verified_keys(meta,extra_groups,day)
                extras=sorted(verified,key=lambda k:(policy_for(extra_groups[k][0],day)==E2_VERSION,_priority(k,extra_groups)))[:min(EXTRA_CAP,MAX_LEAGUES-len(choices))]
                extra_keys=set(extras)
                extra_policies={k:policy_for(extra_groups[k][0],day) for k in extras}
                groups.update({k:extra_groups[k] for k in extras})
                choices.extend(extras)
            lines.append(f"🌍 Expansão E1: {sum(v==COVERAGE_VERSION for v in extra_policies.values())} ligas/épocas verificadas | E2: {sum(v==E2_VERSION for v in extra_policies.values())} | /leagues {meta_calls} | metadados {'indisponíveis' if meta_error else 'recebidos'}")
    future = sum(len(js) for js in groups.values())
    lines.append(f"📆 {day} | calendário {len(items)} | futuros elegíveis {future} | ligas/épocas {len(groups)}")
    model = AnalisadorInteligente(estatisticas=object())
    min_history = (now-timedelta(days=HISTORY_DAYS)).timestamp()
    selected, analysed = [], []
    observed_histories = {} if history_capture is not None else None
    audit_analyses = {} if audit_capture is not None else None
    failures, exclusions = Counter(), Counter()
    extra_failures=Counter()
    calls = valid = 0
    weighted_errors = 0
    for lid, season in choices:
        expanded=(lid,season) in extra_keys
        policy=extra_policies.get((lid,season))
        errors=extra_failures if expanded else failures
        current = clock().astimezone(TZ)
        if monotonic()>=deadline or current.date()!=day:
            errors["tempo/data"] += 1
            break
        if not any(_future(j,current,day) for j in groups[(lid,season)]):
            continue
        calls += 1
        raw, err = _pedir(sessao, "/fixtures", key, {"league":lid,"season":season})
        if err:
            errors[err] += 1
            if "limite" in err or "plano" in err or "HTTP 429" in err:
                break
            continue
        rows = raw.get("response")
        if policy==E2_VERSION:
            paging=raw.get("paging")
            if (not isinstance(rows,list) or len(rows)>1500 or not isinstance(paging,dict)
                    or paging.get("current")!=1 or paging.get("total")!=1
                    or type(raw.get("results")) is not int or raw["results"]!=len(rows)
                    or len(_unique(rows))!=len(rows)
                    or any(j is None or j["liga_codigo"]!=lid or j["season"]!=season or not e2_identity(j)
                           for j in map(_fixture,rows))):
                errors["E2 histórico incompleto/identidade incompatível"]+=1
                continue
        hist = _historico(_unique(rows), lid, season, now) if isinstance(rows,list) and len(rows)<=1500 else None
        if hist is None:
            errors["histórico inválido"] += 1
            continue
        if policy==E2_VERSION:
            hist=[p for p in hist if categoria(p) in {"ESPN candidata","outras sénior/indeterminadas"}]
        if observed_histories is not None:
            observed_histories[(lid,season)]=(clock().astimezone(TZ),hist)
        # Reuse the same archive for W1, with a fixed maximum 180 days.
        wf = None
        if capture is not None:
            try:
                wf = weighted_fit(hist,now,lid,season)
            except (ValueError,TypeError,KeyError,ArithmeticError):
                weighted_errors += 1
        # The model sees only prior local days, within the legacy 70-day window.
        hist = [p for p in hist if p["timestamp"]>=min_history
                and datetime.fromtimestamp(p["timestamp"],TZ).date()<day]
        valid += 1
        for j in groups[(lid,season)]:
            if not _future(j,clock().astimezone(TZ),day):
                exclusions["janela pré-jogo"] += 1
                continue
            if expanded and not supported(j,hist):
                exclusions[("E2" if policy==E2_VERSION else "E1")+": mínimo 40 FT/8 por equipa"]+=1
                continue
            a = _analise(j,hist,exclusions)
            if a is None:
                continue
            analysed.append(j)
            if audit_analyses is not None:
                audit_analyses[j['event_id']] = a
            # Only the pure V1.2 ranking/filter function; no official instance.
            s = model._melhor_selecao(a)
            if s is not None:
                if wf is not None:
                    try:
                        candidate=weighted_predict(j,wf,now)
                        if candidate is not None:
                            s=dict(s,weighted_candidate=candidate)
                    except (ValueError,TypeError,KeyError,ArithmeticError):
                        weighted_errors += 1
                if expanded:
                    if "weighted_candidate" not in s:
                        exclusions[("E2" if policy==E2_VERSION else "E1")+": W1 sem suporte"]+=1
                        continue
                    s=dict(s,expanded_league=policy)
                selected.append((s,j))
    current = clock().astimezone(TZ)
    if current.date()!=day:
        return finish("⚠️ Dia mudou durante o ensaio; sem ranking.")
    analysed = [j for j in analysed if _future(j,current,day)]
    selected = [(s,j) for s,j in selected if _future(j,current,day)]
    selected.sort(key=lambda pair:({None:0,COVERAGE_VERSION:1,E2_VERSION:2}[pair[0].get("expanded_league")],-pair[0]["score"],-pair[0]["probabilidade_bruta"],pair[1]["event_id"]))
    cap=PANEL_CAP if capture is not None else model.MAX_SELECOES
    top=selected[:cap]
    lines += [f"📚 Históricos válidos {valid}/{calls} | jogos com dados {len(analysed)}",
              f"🎯 Passam filtros V1.2: {len(selected)} | capacidade de painel {len(top)}/{cap}",
              f"📡 /fixtures {1+calls}/{1+MAX_LEAGUES} | reserva {RESERVE}",
              "📊 Mercados no painel de teste: "+(", ".join(f"{m} {n}" for m,n in Counter(s["mercado"] for s,j in top).most_common()) or "nenhum")]
    if capture is not None:
        lines.append(f"Funil: {future} elegíveis | {len(analysed)} com dados | {len(selected)} passam seleção | {len(top)} no painel.")
    if exclusions:
        lines.append("ℹ️ Exclusões: "+", ".join(f"{k}: {v}" for k,v in exclusions.most_common()))
    if failures:
        lines.append("⚠️ Falhas: "+", ".join(f"{k}: {v}" for k,v in failures.most_common()))
    if extra_failures:
        lines.append("⚠️ Expansão E1/E2 parcial (base independente): "+", ".join(f"{k}: {v}" for k,v in extra_failures.most_common()))
    if capture is not None:
        lines.append(f"🌍 E1: {sum(s.get('expanded_league')==COVERAGE_VERSION for s,j in top)} no painel | E2: {sum(s.get('expanded_league')==E2_VERSION for s,j in top)} no painel | limite {cap}, sem mínimo forçado; original > E1 > E2.")
    if capture is not None and not failures:
        # Only a technically complete run may freeze an independent R3 panel.
        # Callback rechecks the actual clock and writes solely to its own DB.
        saved = capture(day, top, current)
        lines.append(f"🧾 R3: {saved} análises experimentais congeladas.")
        if history_capture is not None and not extra_failures and saved==len(top):
            try:
                history_capture(top,observed_histories,now,clock())
            except Exception:
                lines.append("PB1: produtor indisponível; R3 preservado.")
        # Optional research sink only. Never change selection or production capture.
        # A partial or expired panel cannot be described as a complete audit.
        if audit_capture is not None and not extra_failures and saved==len(top):
            try:
                from api_football_selection_audit import snapshot
                packet=snapshot(groups,audit_analyses,selected,top,model,now,clock())
                audit_capture(packet)
                lines.append("SA1: snapshot experimental entregue ao coletor.")
            except Exception:
                lines.append("SA1: snapshot indisponível; R3 preservado.")
        lines.append(f"🧠 W1: {sum('weighted_candidate' in s for s,j in top)}/{len(top)} candidatos calculados | erros isolados {weighted_errors}; sem substituir o R3.")
    if top:
        lines.append("📋 Exemplos de calendário elegível (sem indicação de aposta):")
        for _,j in top[:5]:
            lines.append(f"• {datetime.fromtimestamp(j['timestamp'],TZ):%H:%M} {j['casa']} vs {j['fora']} | AF {j['event_id']}")
    lines.append("⚠️ Teste de capacidade, não equivalência integral com o histórico multicompetição da produção, nem validação financeira.")
    return "\n".join(lines)
