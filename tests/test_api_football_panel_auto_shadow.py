import tempfile
import unittest
from contextlib import closing
from datetime import datetime,timedelta
from pathlib import Path
from unittest.mock import Mock,patch
import sqlite3

from fonte_api_football_shadow import TZ
from api_football_market_diag_shadow import cache_schema,store_cache
from api_football_panel_auto_shadow import activate,refresh,step,panel_ready,_cache_info,status
from main_competicoes import BotPremiumDiarioCompeticoes

NOW=datetime(2026,12,5,22,0,tzinfo=TZ)

def market(mid=1):
    return dict(marketId=mid,marketName="Match Winner",sportId=10,period="fulltime",playerProp=False,
                outcomes=[dict(outcomeId=1,outcomeName="Home")])

def odds_mock():
    return Mock(provider="oddspapi",configurada=True,papi_bookmaker="betano.pt",contexto_operacao=None)

class PanelAutoTests(unittest.TestCase):
    def test_metadata_refresh_only_and_fresh_skip(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);c=root/"p2";b=root/"b2";activate(c)
            o=odds_mock();o._get_papi.return_value=[market()]
            args=(c,b,o,lambda *a:True,lambda:False,NOW)
            self.assertIn("renovada: 1",refresh(*args,clock=lambda:NOW))
            self.assertIn("desnecessária",refresh(*args,clock=lambda:NOW))
            o._get_papi.assert_called_once_with("/markets",{"language":"en","sportId":10})
            self.assertEqual(len(_cache_info(b,NOW)[0]),1)

    def test_failure_preserves_cache_and_persistent_rate_limit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);c=root/"p2";b=root/"b2";activate(c)
            with closing(sqlite3.connect(b)) as db:
                cache_schema(db);store_cache(db,NOW-timedelta(hours=20),{"1":{"name":"old"},"2":{"name":"old"}})
            before=b.read_bytes();o=odds_mock();o._get_papi.return_value=[market()]
            self.assertIn("preservada",refresh(c,b,o,lambda *a:True,lambda:False,NOW,clock=lambda:NOW))
            self.assertEqual(before,b.read_bytes())
            self.assertIn("Limite",refresh(c,b,o,lambda *a:True,lambda:False,NOW+timedelta(hours=1)))
            self.assertIn("preservada",refresh(c,b,o,lambda *a:True,lambda:False,NOW+timedelta(hours=6)))
            self.assertIn("Limite",refresh(c,b,o,lambda *a:True,lambda:False,NOW+timedelta(hours=12)))
            self.assertEqual(o._get_papi.call_count,2)

    def test_panel_after_complete_h_only_and_no_duplicate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);h=root/"h";p=root/"p"
            with closing(sqlite3.connect(h)) as db:
                db.execute("CREATE TABLE runs(day TEXT PRIMARY KEY,state TEXT)")
                with db:db.execute("INSERT INTO runs VALUES(?,'partial')",(NOW.date().isoformat(),))
                self.assertFalse(panel_ready(h,p,NOW))
                with db:db.execute("UPDATE runs SET state='complete'")
            with patch("api_football_panel_auto_shadow._rows",return_value=[]),patch("api_football_panel_auto_shadow._select",return_value=[{"id":1}]):
                self.assertTrue(panel_ready(h,p,NOW))
                self.assertFalse(panel_ready(h,p,NOW-timedelta(hours=1)))
                with closing(sqlite3.connect(p)) as db:
                    db.execute("CREATE TABLE p1(day TEXT PRIMARY KEY,panel TEXT)")
                    with db:db.execute("INSERT INTO p1 VALUES(?,'[]')",((NOW.date()+timedelta(days=1)).isoformat(),))
                self.assertFalse(panel_ready(h,p,NOW))

    def test_quality_exclusions_require_full_valid_sample(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);h=root/"h";p=root/"p"
            with closing(sqlite3.connect(h)) as db:
                db.execute("CREATE TABLE runs(day TEXT PRIMARY KEY,state TEXT)")
                with db:db.execute("INSERT INTO runs VALUES(?,'complete_exclusions')",(NOW.date().isoformat(),))
                with patch("api_football_panel_auto_shadow._rows",return_value=[]), \
                     patch("api_football_panel_auto_shadow._select",return_value=[{"id":i} for i in range(19)]) as select:
                    self.assertFalse(panel_ready(h,p,NOW))
                    select.return_value=[{"id":i} for i in range(20)]
                    self.assertTrue(panel_ready(h,p,NOW))
                    self.assertFalse(panel_ready(h,p,NOW-timedelta(days=1)))
                    with db:db.execute("UPDATE runs SET state='partial'")
                    self.assertFalse(panel_ready(h,p,NOW))
                    with db:db.execute("UPDATE runs SET state='running'")
                    self.assertFalse(panel_ready(h,p,NOW))

    def test_opt_in_and_f1_priority(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);c=root/"c";h=root/"h";p=root/"p";b=root/"b";f=root/"f";o=odds_mock()
            args=(c,h,p,b,f,o,lambda *a:True,lambda:False)
            self.assertEqual(step(*args,now=NOW),[])
            activate(c)
            with patch("api_football_panel_auto_shadow.f1_due",return_value=True), \
                 patch("api_football_panel_auto_shadow.panel_ready",return_value=True), \
                 patch("api_football_panel_auto_shadow._cache_info",return_value=({"1":{}},3600,1)), \
                 patch("api_football_panel_auto_shadow.p1_run") as run:
                self.assertEqual(step(*args,now=NOW,clock=lambda:NOW),[])
                run.assert_not_called()
            with patch("api_football_panel_auto_shadow.f1_due",return_value=False), \
                 patch("api_football_panel_auto_shadow.panel_ready",return_value=True), \
                 patch("api_football_panel_auto_shadow._cache_info",return_value=({"1":{}},3600,1)), \
                 patch("api_football_panel_auto_shadow.p1_run",return_value="P1 frozen") as run:
                self.assertEqual(step(*args,now=NOW,clock=lambda:NOW),["P1 frozen"])
                run.assert_called_once()
            self.assertIn("Ativo",status(c,h,p,b,NOW))

    def test_clv_guard_and_owner(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);c=root/"c";b=root/"b";activate(c);o=odds_mock()
            self.assertIn("CLV prioritário",refresh(c,b,o,lambda *a:True,lambda:True,NOW))
            o._get_papi.assert_not_called()
        bot=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        bot.username=None;bot.enviar_mensagem=Mock();bot._e_owner_admin=Mock(return_value=False)
        for cmd in ("/api_football_p2_iniciar","/api_football_p2_status"):
            bot.processar_comando(45,cmd,user_id=44)
        bot.enviar_mensagem.assert_not_called()
