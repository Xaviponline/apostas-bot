import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import Mock,patch

from api_football_r3_e2_audit_shadow import (
    START,END,ROSTER,collect,report,due,_meta,_analyse)
from main_competicoes import BotPremiumDiarioCompeticoes
from test_api_football_same_day_shadow import fixture,STATUS

NOW=START+timedelta(hours=1)

def payload(rows):
    return {"response":rows,"results":len(rows),"paging":{"current":1,"total":1}}

def meta(l,s,c,n):
    return {"league":{"id":l,"name":n,"type":"League"},"country":{"name":c},
            "seasons":[{"year":s,"current":True}]}

def fixtures(entry):
    l,s,c,n=entry
    rows=[fixture(i+1,ko=NOW-timedelta(days=i+1),status="FT",gh=2,ga=1,
                  home=1 if i%2 else 2,away=2 if i%2 else 1,lid=l,season=s)
          for i in range(45)]
    rows.append(fixture(100,lid=l,season=s,ko=NOW+timedelta(hours=3)))
    for r in rows:r["league"].update(country=c,name=n)
    return rows

class E2AuditTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.path=self.root/"af_r3_e2_audit_shadow.sqlite3"

    def test_exact_metadata(self):
        rows=[meta(*x) for x in ROSTER]
        self.assertEqual(len(_meta(payload(rows))),6)
        self.assertEqual(len(_meta(payload(rows+[rows[0]]))),5)
        rows[0]["league"]["type"]="Cup"
        self.assertEqual(len(_meta(payload(rows))),5)
        p=payload(rows);p["paging"]["total"]=2
        self.assertIsNone(_meta(p))

    def test_all_six_once_and_readonly_status(self):
        with patch.dict("os.environ",{"API_FOOTBALL_KEY":"never_echo"}),patch(
            "api_football_r3_e2_audit_shadow._pedir",side_effect=[
                (STATUS,None),(payload([meta(*x) for x in ROSTER]),None),
                *[(payload(fixtures(x)),None) for x in ROSTER]
            ]) as api:
            out=collect(self.path,NOW,Mock(),clock=lambda:NOW)
            self.assertIn("complete | pedidos 7/7",out)
            self.assertEqual(out.count("auditada | FT70d 45"),6)
            self.assertEqual(out.count("equipas ≥8 FT 2/2 | futuros 1 | suporte E1 1 | W1 1"),6)
            self.assertEqual(api.call_count,8)
            self.assertFalse(due(self.path,NOW))
            self.assertEqual(collect(self.path,NOW,Mock(),clock=lambda:NOW),out)
            self.assertEqual(api.call_count,8)
        before=self.path.read_bytes()
        self.assertEqual(report(self.path),out)
        self.assertEqual(self.path.read_bytes(),before)
        self.assertFalse((self.root/"af_r3_recovery_shadow.sqlite3").exists())

    def test_metadata_mismatch_and_duplicate_rejected(self):
        l,s,c,n=ROSTER[0]
        rows=fixtures(ROSTER[0])
        self.assertIn("duplicados",_analyse(rows+[rows[0]],l,s,c,n,NOW,lambda:NOW)[0])
        rows[0]["league"]["id"]=1
        self.assertEqual(_analyse(rows,l,s,c,n,NOW,lambda:NOW)[0],"identidade incompatível")

    def test_quota_and_window(self):
        self.assertFalse(due(self.path,START-timedelta(seconds=1)))
        self.assertFalse(due(self.path,END))
        low={"response":{"subscription":{"active":True,"plan":"pro"},"requests":{"current":7400,"limit_day":7500}}}
        with patch.dict("os.environ",{"API_FOOTBALL_KEY":"never_echo"}),patch(
            "api_football_r3_e2_audit_shadow._pedir",return_value=(low,None)) as api:
            self.assertIn("quota insuficiente | pedidos 0/7",collect(self.path,NOW,Mock(),clock=lambda:NOW))
            self.assertEqual(api.call_count,1)
            self.assertFalse(due(self.path,NOW))

    def test_private_status(self):
        b=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        b.owner_id=45;b.chat_id=-100123;b.username=None
        b.enviar_mensagem=Mock()
        b._h_shadow_path=Mock(return_value=self.root/"h")
        b.processar_comando(-100123,"/api_football_e2_status",user_id=45)
        b.enviar_mensagem.assert_not_called()
        b.processar_comando(45,"/api_football_e2_status",user_id=45)
        self.assertIn("E2 — AUDITORIA DE COBERTURA",b.enviar_mensagem.call_args.args[1])
