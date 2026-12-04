import tempfile
import unittest
from contextlib import closing
from datetime import datetime,timedelta
from pathlib import Path
import json
from unittest.mock import Mock

from api_football_recovery_shadow import report
from api_football_h_coorte import _connect,_ativar,MODELS
from fonte_api_football_shadow import TZ
from main_competicoes import BotPremiumDiarioCompeticoes

NOW=datetime(2026,12,4,20,0,tzinfo=TZ)

class RecoveryTests(unittest.TestCase):
    def test_inventory_read_only_and_validity(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"h.sqlite3"
            day=(NOW.date()+timedelta(days=1)).isoformat()
            ko=NOW+timedelta(hours=16)
            vector=[.4,.7,.5,.75,.4,.25,.35]
            probs=json.dumps({m:vector for m in MODELS})
            with closing(_connect(path,create=True)) as db:
                _ativar(db,NOW)
                with db:
                    db.execute("INSERT INTO runs VALUES(?,?)",(NOW.date().isoformat(),"complete"))
                    for i in range(1,23):
                        db.execute("""INSERT INTO predictions(id,liga,season,home,away,ko,day,captured,probs,state)
                            VALUES(?,?,?,?,?,?,?,?,?,?)""",
                            (i,39,2026,i,i+100,ko.timestamp(),day,NOW.timestamp(),probs if i!=22 else "{}", "pending" if i!=21 else "void"))
            before=path.read_bytes()
            official=[dict(data_jogo=day,modelo_versao="V1.2",estado="pendente",timestamp_jogo=ko.timestamp())]
            out=report(path,official,NOW)
            self.assertIn("V1.2 oficial: 1 registos, 1 pendentes futuros",out)
            self.assertIn("H1 congelados 22 | válidos 21 | pendentes futuros 20 | ligas 1 | capacidade bruta de 20: sim",out)
            self.assertIn("1 registos fora",out)
            self.assertEqual(path.read_bytes(),before)
            self.assertIn("sem promoção automática",out)

    def test_missing_and_invalid_db(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"h.sqlite3"
            self.assertIn("Coorte H inexistente",report(path,[],NOW))
            self.assertFalse(path.exists())
            path.write_bytes(b"invalid")
            self.assertIn("Base H indisponível",report(path,[],NOW))
            self.assertEqual(path.read_bytes(),b"invalid")

    def test_owner_only(self):
        bot=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        bot.username=None
        bot.enviar_mensagem=Mock()
        bot._e_owner_admin=Mock(side_effect=lambda cid,uid: cid==45 and uid==45)
        bot.processar_comando(45,"/api_football_recuperacao",user_id=44)
        bot.enviar_mensagem.assert_not_called()
        bot.processar_comando(45,"/api_football_recuperacao extra",user_id=45)
        self.assertIn("Formato:",bot.enviar_mensagem.call_args.args[1])
