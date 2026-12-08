import tempfile
import unittest
from contextlib import closing
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock,patch

from fonte_api_football_shadow import TZ
from api_football_recovery_auto_shadow import _connect
from api_football_recovery_odds_shadow import _db
from owner_menu_shadow import ACTIONS,BUTTONS,keyboard,render
from main_competicoes import BotPremiumDiarioCompeticoes

NOW=datetime(2026,12,7,14,tzinfo=TZ)

class OwnerMenuTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.r3=self.root/"af_r3_recovery_shadow.sqlite3"
        self.r4=self.root/"af_r4_quotes_shadow.sqlite3"
        with closing(_connect(self.r3,True)) as db:
            with db:
                for n,state,gh,ga,delta in [(1,"pending",None,None,7200),(2,"settled",1,0,-86400),(3,"pending",None,None,3600),(4,"void",None,None,7200)]:
                    day=NOW.date().isoformat() if n!=2 else "2026-12-06"
                    db.execute("""INSERT INTO predictions(id,day,liga,season,home,away,ko,captured,name,league,market,prob,rank,sent,state,gh,ga)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                       (n,day,39,2026,n,n+10,NOW.timestamp()+delta,NOW.timestamp()+delta-10000,
                        f"Home {n} vs Away {n}","Premier League","Under 2.5 Golos",.65,n,0,state,gh,ga))
        with closing(_db(self.r4)) as db:
            with db:
                for n,age in [(1,100),(3,601),(4,100)]:
                    db.execute("""INSERT INTO quotes(id,day,attempted,state,observed,price,changed)
                        VALUES(?,?,?,'observada',?,?,?)""",
                        (n,NOW.date().isoformat(),NOW.timestamp()-age,NOW.timestamp()-age,1.95,NOW.timestamp()-age))

    def test_keyboard_allowlist(self):
        labels={b["text"] for row in keyboard()["keyboard"] for b in row}
        self.assertEqual(labels,set(ACTIONS))
        self.assertTrue(keyboard()["is_persistent"])
        self.assertTrue(keyboard()["resize_keyboard"])

    def test_views_are_read_only_and_exclude_stale_or_void_value(self):
        before=(self.r3.read_bytes(),self.r4.read_bytes())
        today=render(self.root,"today",NOW)
        self.assertIn("3/20 congeladas",today)
        self.assertIn("Home 4",today)
        top=render(self.root,"top",NOW)
        self.assertIn("Home 1",top)
        self.assertNotIn("Home 4",top)
        value=render(self.root,"value",NOW)
        self.assertIn("Home 1",value)
        self.assertNotIn("Home 3",value)
        self.assertNotIn("Home 4",value)
        self.assertIn("não confirmado no site",value)
        self.assertIn("✅ FT 1–0",render(self.root,"results",NOW))
        self.assertIn("1✅ 0❌",render(self.root,"performance",NOW))
        self.assertIn("Premier League",render(self.root,"leagues",NOW))
        self.assertEqual(before,(self.r3.read_bytes(),self.r4.read_bytes()))

    def test_private_owner_only_and_exact_labels(self):
        b=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        b.owner_id=45;b.chat_id=45;b.username=None
        b.api=Mock();b.enviar_mensagem=Mock()
        b._h_shadow_path=Mock(return_value=self.root/"h")
        b.processar_comando(45,"/menu",user_id=44)
        b.processar_comando(46,"/menu",user_id=45)
        b.processar_texto_menu(45,"📋 Análises de hoje",44)
        b.processar_texto_menu(46,"📋 Análises de hoje",45)
        b.processar_texto_menu(45,"unknown",45)
        b.api.assert_not_called();b.enviar_mensagem.assert_not_called()
        b.processar_comando(45,"/menu",user_id=45)
        self.assertIn("reply_markup",b.api.call_args.args[1])
        with patch("owner_menu_shadow.render",return_value="local") as r:
            b.processar_texto_menu(45,"📋 Análises de hoje",45)
            self.assertEqual(r.call_args.args,(self.root,"today"))
            b.enviar_mensagem.assert_called_with(45,"local")
            b.processar_comando(45,"/r3_hoje",user_id=45)
            self.assertEqual(r.call_count,2)

    def test_configured_group_and_private_owner_menu(self):
        b=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        b.owner_id=45;b.chat_id=-100123;b.username=None
        b.api=Mock();b.enviar_mensagem=Mock()
        b._h_shadow_path=Mock(return_value=self.root/"h")
        b.processar_comando(-100123,"/menu",user_id=44)
        b.processar_comando(44,"/menu",user_id=44)
        b.api.assert_not_called();b.enviar_mensagem.assert_not_called()
        b.processar_comando(-100123,"/menu",user_id=45)
        self.assertIn("conversa direta",b.enviar_mensagem.call_args.args[1])
        b.api.assert_not_called()
        b.processar_comando(45,"/menu",user_id=45)
        self.assertEqual(b.api.call_args.args[1]["chat_id"],45)
        self.assertIn("reply_markup",b.api.call_args.args[1])
        # The fixture date is fixed; exercise the real renderer with its clock frozen.
        with patch("owner_menu_shadow.datetime", wraps=datetime) as dt:
            dt.now.return_value=NOW
            b.processar_texto_menu(45,"📋 Análises de hoje",45)
        self.assertIn("3/20 congeladas",b.enviar_mensagem.call_args.args[1])
        b.processar_texto_menu(45,"💬 Estado das odds",45)
        self.assertIn("R4",b.enviar_mensagem.call_args.args[1])
        b.enviar_mensagem.reset_mock()
        b.processar_texto_menu(-100123,"📋 Análises de hoje",45)
        b.enviar_mensagem.assert_not_called()
        # No group privilege expansion, even for the owner's private menu.
        self.assertFalse(b._e_owner_admin(45,45))

    def test_keyboard_rejection_falls_back_to_text(self):
        b=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        b.owner_id=b.chat_id=45;b.username=None
        b.api=Mock(side_effect=RuntimeError("Telegram rejected"))
        b.enviar_mensagem=Mock()
        b.processar_comando(45,"/menu",user_id=45)
        self.assertIn("/r3_hoje",b.enviar_mensagem.call_args.args[1])

    def test_absent_db_not_created(self):
        p=self.root/"absent"
        self.assertIn("Sem análises",render(p,"today",NOW))
        self.assertFalse(p.exists())
