import tempfile
import unittest
from contextlib import closing
from datetime import datetime,timedelta
from pathlib import Path
from unittest.mock import Mock,patch
import json
import sqlite3

from fonte_api_football_shadow import TZ
from api_football_alias_evidence_shadow import _stats,run as a2_run,due as a2_due,status as a2_status
from api_football_painel_aliases_shadow import _rules
from api_football_freshness_shadow import _db,_near,run as f1_run,status as f1_status,_observe
from api_football_market_diag_shadow import cache_schema,store_cache
from main_competicoes import BotPremiumDiarioCompeticoes

NOW=datetime(2026,12,4,22,30,tzinfo=TZ)
KO=NOW+timedelta(hours=16)
DAY=KO.date().isoformat()
P=dict(id=1,liga=39,season=2026,home=2,away=3,ko=KO.timestamp(),market=0,h=.4,hc=.4,captured=NOW.timestamp())
J=dict(event_id=1,liga_codigo=39,season=2026,casa_id=2,fora_id=3,timestamp=KO.timestamp(),casa="Home",fora="Away")
I=dict(fixtureId="op1",tournamentId="t1",participant1Id="h1",participant2Id="a1")

class EvidenceFreshnessTests(unittest.TestCase):
    def test_new_rules_and_origin_exclusion(self):
        self.assertIn(("morton","greenock morton fc"),_rules()[180][2])
        self.assertIn(("bolton","bolton wanderers"),_rules()[40][2])
        self.assertIn(("lille","lille osc"),_rules()[61][2])
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"a.db";odds=Mock()
            out=a2_run(p,Path(tmp)/"m.db",odds,lambda *a:True,lambda:False,activate=True,agora=NOW)
            self.assertIn("data de origem",out)
            self.assertFalse(a2_due(p,NOW))
            self.assertTrue(a2_due(p,NOW+timedelta(days=1)))
            self.assertIn("Observações 0",a2_status(p))
            odds._get_papi.assert_not_called()

    def test_a2_distinct_events_days_and_conflict(self):
        rows=[(str(i),f"op{i}",f"2026-12-{6+i}",39,"t","ESPN candidata",10,"h",11,"a") for i in range(3)]
        self.assertEqual(_stats(rows),(2,2,0))
        repeated=[("1","op1",f"2026-12-{6+i}",39,"t","ESPN candidata",10,"h",11,"a") for i in range(3)]
        self.assertEqual(_stats(repeated),(2,0,0))
        rows.append(("9","op9","2026-12-10",39,"t","ESPN candidata",10,"different",11,"a"))
        self.assertEqual(_stats(rows),(1,1,1))

    def test_f1_fixed_pair_two_windows_no_price_persistence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);p=root/"p.db";f=root/"f.db";b=root/"b.db"
            with closing(sqlite3.connect(p)) as db:
                db.execute("CREATE TABLE p1(day TEXT PRIMARY KEY,panel TEXT)")
                with db:db.execute("INSERT INTO p1 VALUES(?,?)",(DAY,json.dumps([P])))
            with closing(sqlite3.connect(b)) as db:
                cache_schema(db);store_cache(db,NOW,{"1":{"name":"x"}})
            odds=Mock(provider="oddspapi",configurada=True,papi_bookmaker="betano.pt")
            def wrapper(*args,**kw):
                return "\n".join(kw["recolher"]([J],[I],kw["agora"],kw["alvo_data"],{1:1}))
            args=(f,p,b,odds,lambda *a:True,lambda:False)
            later=KO-timedelta(minutes=90)
            with patch("api_football_freshness_shadow.relatorio_identidade_shadow",side_effect=wrapper) as call, \
                 patch("api_football_freshness_shadow._sample",return_value=([],[(J,I)],1,0,{})), \
                 patch("api_football_freshness_shadow._observe",side_effect=[("antigo",700,960),("recente",30,90)]) as observe:
                self.assertIn("/odds 1/1",f1_run(*args,activate=True,agora=NOW,clock=lambda:NOW))
                self.assertIn("Sem nova ronda",f1_run(*args,agora=NOW,clock=lambda:NOW))
                with closing(_db(f)) as db:self.assertEqual(len(_near(db,later)),1)
                self.assertIn("/odds 1/1",f1_run(*args,agora=later,clock=lambda:later))
                self.assertEqual(observe.call_count,2);self.assertEqual(call.call_count,2)
                self.assertIn("antigo → recente: 1",f1_status(f,later))
                with closing(_db(f)) as db:
                    r=db.execute("SELECT * FROM pairs").fetchone()
                    self.assertEqual(r["base_age"],700)
                    self.assertEqual(r["near_age"],30)
                    self.assertFalse(any("price" in k for k in r.keys()))

    def test_f1_unique_target_age_and_no_calls_when_cache_absent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);p=root/"p.db";f=root/"f.db";b=root/"b.db"
            with closing(sqlite3.connect(p)) as db:
                db.execute("CREATE TABLE p1(day TEXT PRIMARY KEY,panel TEXT)")
                with db:db.execute("INSERT INTO p1 VALUES(?,?)",(DAY,json.dumps([P])))
            odds=Mock(contexto_operacao=None)
            out=f1_run(f,p,b,odds,lambda *a:True,lambda:False,activate=True,agora=NOW)
            self.assertIn("cache B2 ausente",out);odds._get_papi.assert_not_called()
            def inspect(*args,**kw):
                kw["target_ages"]["Under 2.5 Golos"]=420
                return ("ativo recente",{},set(),{"Under 2.5 Golos"},set(),set())
            with patch("api_football_freshness_shadow._inspect",side_effect=inspect):
                self.assertEqual(_observe(odds,J,I,"Under 2.5 Golos",{},lambda:NOW),("antigo",420,960))

    def test_owner_only(self):
        bot=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        bot.username=None;bot.enviar_mensagem=Mock();bot._e_owner_admin=Mock(return_value=False)
        for c in ("/api_football_a2_iniciar","/api_football_a2_status","/api_football_f1_iniciar","/api_football_f1_status"):
            bot.processar_comando(45,c,user_id=44)
        bot.enviar_mensagem.assert_not_called()
