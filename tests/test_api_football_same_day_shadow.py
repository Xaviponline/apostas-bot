import unittest
from datetime import datetime,timedelta
from unittest.mock import Mock,patch

from fonte_api_football_shadow import TZ
from api_football_same_day_shadow import report,_candidates
from main_competicoes import BotPremiumDiarioCompeticoes

NOW=datetime(2026,12,6,13,0,tzinfo=TZ)
KO=NOW+timedelta(hours=2)
STATUS={"response":{"subscription":{"active":True,"plan":"pro"},"requests":{"current":1,"limit_day":7500}}}

def fixture(i=1,ko=KO,status="NS",gh=None,ga=None,home=1,away=2,lid=39,season=2026):
    return {"fixture":{"id":i,"date":ko.isoformat(),"status":{"short":status}},
            "league":{"id":lid,"season":season,"name":"Premier League","country":"England"},
            "teams":{"home":{"id":home,"name":"Home FC" if home==1 else "Away FC"},
                     "away":{"id":away,"name":"Away FC" if away==2 else "Home FC"}},
            "score":{"fulltime":{"home":gh,"away":ga}}}

class SameDayRecoveryTests(unittest.TestCase):
    def test_calendar_rejects_duplicate_started_wrong_day_and_unsupported(self):
        items=[fixture(),fixture(2),fixture(2),fixture(3,ko=NOW-timedelta(minutes=1)),
               fixture(4,ko=NOW+timedelta(minutes=14)),fixture(5,status="FT"),
               fixture(6,ko=KO+timedelta(days=1)),fixture(7,lid=99999)]
        groups=_candidates(items,NOW)
        self.assertEqual(list(groups),[(39,2026)])
        self.assertEqual([j["event_id"] for j in groups[(39,2026)]],[1])

    def test_real_math_and_filters_today_only(self):
        history=[fixture(100+i,ko=NOW-timedelta(days=i+1),status="FT",
                         gh=1+i%2,ga=i%2,home=1 if i%2 else 2,away=2 if i%2 else 1)
                 for i in range(40)]
        history += [fixture(500,ko=NOW-timedelta(hours=4),status="FT",gh=10,ga=10),
                    fixture(501,ko=NOW-timedelta(days=1),status="AET",gh=10,ga=10)]
        with patch.dict("os.environ",{"API_FOOTBALL_KEY":"never_echo"}),patch(
            "api_football_same_day_shadow._pedir",side_effect=[
                (STATUS,None),({"response":[fixture()]},None),({"response":history},None)
            ]) as call:
            out=report(NOW,Mock(),clock=lambda:NOW)
        self.assertIn("futuros elegíveis 1",out)
        self.assertIn("jogos com dados 1",out)
        self.assertIn("/fixtures 2/31",out)
        self.assertIn("sem indicação de aposta",out)
        self.assertNotIn("never_echo",out)
        self.assertEqual(call.call_args_list[1].args[3],{"date":"2026-12-06","timezone":"Europe/Lisbon"})
        self.assertEqual(call.call_args_list[2].args[3],{"league":39,"season":2026})

    def test_quota_fail_closed_and_no_history_for_started(self):
        low={"response":{"subscription":{"active":True,"plan":"pro"},"requests":{"current":7499,"limit_day":7500}}}
        with patch.dict("os.environ",{"API_FOOTBALL_KEY":"never_echo"}),patch(
            "api_football_same_day_shadow._pedir",return_value=(low,None)) as call:
            self.assertIn("quota insuficiente",report(NOW,Mock(),clock=lambda:NOW))
            self.assertEqual(call.call_count,1)
        with patch.dict("os.environ",{"API_FOOTBALL_KEY":"never_echo"}),patch(
            "api_football_same_day_shadow._pedir",side_effect=[
                (STATUS,None),({"response":[fixture(ko=NOW-timedelta(hours=1))]},None)
            ]) as call:
            self.assertIn("capacidade de painel 0/20",report(NOW,Mock(),clock=lambda:NOW))
            self.assertEqual(call.call_count,2)

    def test_owner_only_and_shared_worker(self):
        b=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        b.username=None
        b.enviar_mensagem=Mock()
        b._e_owner_admin=Mock(side_effect=lambda cid,uid: cid==45 and uid==45)
        b._iniciar_af_shadow=Mock()
        b.processar_comando(45,"/api_football_recuperacao_teste",user_id=44)
        b._iniciar_af_shadow.assert_not_called()
        b.processar_comando(45,"/api_football_recuperacao_teste",user_id=45)
        b._iniciar_af_shadow.assert_called_once_with(45,"R2 recuperação diária SHADOW",report)
