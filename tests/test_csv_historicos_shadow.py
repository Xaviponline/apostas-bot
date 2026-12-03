"""CSV historical availability probe: read-only, strict schema and owner access."""
import os
import unittest
from datetime import datetime
from unittest.mock import Mock,patch
from zoneinfo import ZoneInfo
from csv_historicos_shadow import _parse,_csv_data,relatorio_csv_historicos,COMPETITIONS
from main_competicoes import BotPremiumDiarioCompeticoes

AGORA=datetime(2026,12,3,14,0,tzinfo=ZoneInfo("Europe/Lisbon"))

def csv_bytes(codigo):
    return (
        f"Div,Date,HomeTeam,AwayTeam,FTHG,FTAG,FTR\n"
        f"{codigo},30/11/2026,Home Team,Away Team,2,1,H\n"
        f"{codigo},01/12/2026,Away Team,Home Team,2,2,D\n"
        f"{codigo},02/12/2026,Home Team,Away Team,1,1,D\n"
        f"{codigo},29/11/2026,Away Team,Home Team,1,3,A\n"
        f"{codigo},28/11/2026,Home Team,Away Team,2,0,H\n"
        f"{codigo},27/11/2026,Away Team,Home Team,0,1,A\n"
        f"{codigo},30/11/2026,Home Team,Away Team,2,1,H\n"
        f"{codigo},04/12/2026,Home Team,Away Team,,,,\n"
    ).encode()

def mock_resp(contents,status=200):
    m=Mock(status_code=status,content=contents)
    return m

class CsvHistoricalShadowTests(unittest.TestCase):
    def setUp(self):
        self.sess=Mock()

    def test_parser_realistic_schema_and_dedup(self):
        d,err=_parse(csv_bytes("E0"),"E0",AGORA)
        self.assertIsNone(err)
        self.assertEqual(d["jogos"],6)
        self.assertEqual(d["equipas"],2)
        self.assertEqual(d["casa_ok"],2)
        self.assertEqual(d["fora_ok"],2)
        self.assertEqual(d["ultimo"],"2026-12-02")
        self.assertEqual(d["exclusoes"]["duplicados"],1)
        self.assertEqual(d["exclusoes"]["incompletos/futuros/antigos"],1)

    def test_no_future_or_old_dates_and_invalid_result(self):
        src=(
            "Div,Date,HomeTeam,AwayTeam,FTHG,FTAG,FTR\n"
            "E0,28/11/2026,Home,Away,2,0,A\n"
            "E0,28/11/2026,Home,Away,2,1,H\n"
            "E0,28/11/2025,Home,Away,0,0,D\n"
            "E0,04/12/2026,Home,Away,2,0,H\n"
            "E1,27/11/2026,Home,Away,1,0,H\n"
        ).encode()
        d,err=_parse(src,"E0",AGORA)
        self.assertIsNone(err)
        self.assertEqual(d["jogos"],1)
        self.assertEqual(d["exclusoes"]["resultado incoerente"],1)
        self.assertEqual(d["exclusoes"]["divisão divergente"],1)
        self.assertEqual(d["exclusoes"]["incompletos/futuros/antigos"],2)

    def test_dates_and_schema_rejection(self):
        self.assertEqual(_csv_data("30/11/26").isoformat(),"2026-11-30")
        self.assertEqual(_csv_data("2026/11/30").isoformat(),"2026-11-30")
        self.assertIsNone(_csv_data("javascript:alert(1)"))
        d,err=_parse(b"a,b,c\n1,2,3\n","E0",AGORA)
        self.assertIsNone(d)
        self.assertIn("colunas principais",err)
        d,err=_parse(b"x" * (2_000_000+1),"E0",AGORA)
        self.assertIsNone(d)
        self.assertIn("grande",err)

    def test_one_file_per_league_no_api_and_no_persistence(self):
        self.sess.get.side_effect=[
            mock_resp(csv_bytes(code)) for code,_ in COMPETITIONS
        ]
        texto=relatorio_csv_historicos(agora=AGORA,sessao=self.sess)
        self.assertEqual(self.sess.get.call_count,5)
        self.assertIn("Ligas com dados válidos: 5/5",texto)
        self.assertIn("FT totais somados: 30",texto)
        self.assertIn("CSV não contêm os IDs ESPN/API-Football",texto)
        for args,kwargs in self.sess.get.call_args_list:
            self.assertTrue(args[0].startswith("https://www.football-data.co.uk/mmz4281/2627/"))
            self.assertFalse(kwargs["allow_redirects"])
        self.assertIn("Inglaterra • League One: 6 jogos FT únicos",texto)

    def test_http_block_and_partial_failure_no_fabricated_rows(self):
        self.sess.get.side_effect=[
            mock_resp(b"",403),
            mock_resp(csv_bytes("E1")),
            mock_resp(b"oops",200),
            mock_resp(b"",404),
            mock_resp(csv_bytes("SP1")),
        ]
        texto=relatorio_csv_historicos(agora=AGORA,sessao=self.sess)
        self.assertEqual(self.sess.get.call_count,5)
        self.assertIn("Premier League: HTTP 403",texto)
        self.assertIn("Championship: 6 jogos FT únicos",texto)
        self.assertIn("Ligas com dados válidos: 2/5",texto)
        self.assertIn("FT totais somados: 12",texto)

    def test_no_api_keys_exposed_or_needed(self):
        with patch.dict(os.environ,{"API_FOOTBALL_KEY":"never-show-this"},clear=False):
            self.sess.get.side_effect=[
                mock_resp(csv_bytes(code)) for code,_ in COMPETITIONS
            ]
            texto=relatorio_csv_historicos(agora=AGORA,sessao=self.sess)
            self.assertNotIn("never-show-this",texto)
            for args,kw in self.sess.get.call_args_list:
                self.assertNotIn("x-apisports-key",str(kw).lower())
                self.assertNotIn("authorization",str(kw).lower())

    def test_non_owner_cannot_run(self):
        bot=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        bot.username=None
        bot.enviar_mensagem=Mock()
        bot._e_owner_admin=Mock(side_effect=lambda cid,uid: cid==44 and uid==44)
        with patch("csv_historicos_shadow.requests.Session",return_value=self.sess):
            bot.processar_comando(45,"/csv_historicos_teste",user_id=45)
            bot.processar_comando(44,"/csv_historicos_teste",user_id=45)
            bot.enviar_mensagem.assert_not_called()
            self.sess.get.assert_not_called()
            self.sess.get.side_effect=[mock_resp(b"",403)]*5
            bot.processar_comando(44,"/csv_historicos_teste",user_id=44)
            bot.enviar_mensagem.assert_called_once()
            self.assertIn("Ligas com dados válidos: 0/5",bot.enviar_mensagem.call_args.args[1])
            self.assertEqual(self.sess.get.call_count,5)

if __name__=="__main__":
    unittest.main()
