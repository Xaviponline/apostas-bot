import tempfile
import unittest
from contextlib import closing
from datetime import datetime,timedelta
from pathlib import Path
from unittest.mock import Mock,patch
import json

from api_football_painel_shadow import _select,_same,_audit,run,status
from api_football_h_coorte import _connect,_ativar,MODELS
from api_football_market_diag_shadow import cache_schema,store_cache
from fonte_api_football_shadow import TZ
from main_competicoes import BotPremiumDiarioCompeticoes

NOW=datetime(2026,12,4,20,0,tzinfo=TZ)
DAY=(NOW.date()+timedelta(days=1)).isoformat()

def row(i=1,lid=39):
    p=[.4,.7,.5,.75,.4,.25,.35]
    return dict(id=i,liga=lid,season=2026,home=i,away=i+100,
                ko=(NOW+timedelta(hours=16)).timestamp(),day=DAY,
                captured=NOW.timestamp(),probs=json.dumps({m:p for m in MODELS}),state="pending",gh=None,ga=None)

def setup(path):
    with closing(_connect(path,create=True)) as db:
        _ativar(db,NOW)
        with db:
            for i in range(1,24):
                r=row(i,39 if i<12 else 40)
                db.execute("INSERT INTO predictions VALUES(:id,:liga,:season,:home,:away,:ko,:day,:captured,:probs,:state,:gh,:ga)",r)

class PanelTests(unittest.TestCase):
    def test_selection_deterministic_balanced_and_independent(self):
        rows=[row(i,39 if i<12 else 40) for i in range(1,24)]
        a=_select(rows,NOW,NOW.date()+timedelta(days=1))
        self.assertEqual(len(a),20)
        self.assertNotEqual(a[0]["liga"],a[1]["liga"])
        self.assertEqual(len({p["market"] for p in a}),7)
        self.assertEqual(a,_select(list(reversed(rows)),NOW,NOW.date()+timedelta(days=1)))
        self.assertFalse(_select([dict(row(),state="settled")],NOW,NOW.date()+timedelta(days=1)))

    def test_frozen_panel_and_settlement(self):
        with tempfile.TemporaryDirectory() as tmp:
            import sqlite3
            root=Path(tmp);h=root/"h.db";b=root/"b.db";p=root/"p.db"
            setup(h)
            with closing(sqlite3.connect(b)) as db:
                cache_schema(db);store_cache(db,NOW,{"1":{"name":"x"}})
            odds=Mock(provider="oddspapi",configurada=True,papi_bookmaker="betano.pt")
            before=h.read_bytes()
            args=(p,h,b,odds,lambda *a:True,lambda:False)
            with patch("api_football_painel_shadow.relatorio_identidade_shadow",return_value="audit") as audit:
                self.assertIn("painel congelado 20/20",run(*args,agora=NOW))
                self.assertIn("zero pedidos adicionais",run(*args,agora=NOW))
                audit.assert_called_once()
            self.assertEqual(h.read_bytes(),before)
            self.assertIn("pendentes 20",status(p,h,NOW))
            with closing(_connect(h)) as db:
                with db:db.execute("UPDATE predictions SET state='settled',gh=2,ga=1 WHERE id=1")
            self.assertIn("liquidados 1",status(p,h,NOW))
            self.assertIn("Brier",status(p,h,NOW))

    def test_audit_rejects_changed_kickoff_and_respects_priority(self):
        panel=_select([row()],NOW,NOW.date()+timedelta(days=1))
        j=dict(event_id=1,liga_codigo=39,season=2026,casa_id=1,fora_id=101,timestamp=row()["ko"],casa="Home",fora="Away")
        odds=Mock(contexto_operacao=None)
        with patch("api_football_painel_shadow._sample",return_value=([],[(j,{"fixtureId":"x"})],1,0,{})):
            out=_audit(panel,[j],[],NOW,NOW.date()+timedelta(days=1),{1:1},odds,lambda *a:True,lambda:True,{},lambda:NOW,lambda:0)
            self.assertIn("não consultado","\n".join(out))
            out=_audit(panel,[dict(j,timestamp=j["timestamp"]+10)],[],NOW,NOW.date()+timedelta(days=1),{1:1},odds,lambda *a:True,lambda:False,{},lambda:NOW,lambda:0)
            self.assertIn("AF não reconfirmado","\n".join(out))
            odds._get_papi.assert_not_called()

    def test_no_paid_calls_without_h_or_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);h=root/"h.db";b=root/"b.db";p=root/"p.db"
            odds=Mock()
            args=(p,h,b,odds,lambda *a:True,lambda:False)
            self.assertIn("Coorte H inexistente",run(*args,agora=NOW))
            setup(h)
            self.assertIn("Cache B2 ausente",run(*args,agora=NOW))
            odds._get_papi.assert_not_called()

    def test_owner_only(self):
        bot=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        bot.username=None
        bot.enviar_mensagem=Mock()
        bot._e_owner_admin=Mock(side_effect=lambda cid,uid: cid==45 and uid==45)
        bot.processar_comando(45,"/api_football_painel",user_id=44)
        bot.enviar_mensagem.assert_not_called()
        bot.processar_comando(45,"/api_football_painel_status extra",user_id=45)
        self.assertIn("Formato:",bot.enviar_mensagem.call_args.args[1])
