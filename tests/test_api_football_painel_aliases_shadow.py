import unittest
from datetime import datetime,timedelta
from collections import Counter
from unittest.mock import Mock,patch
from pathlib import Path
import tempfile

from api_football_painel_aliases_shadow import _rules,_variant,_evidence,diagnose,run
from fonte_api_football_shadow import TZ
from main_competicoes import BotPremiumDiarioCompeticoes

NOW=datetime(2026,12,4,22,0,tzinfo=TZ)
DAY=NOW.date()+timedelta(days=1)
KO=NOW+timedelta(hours=16)

def game(n=1,home="Nacional",away="Benfica",lid=94,league="Liga Portugal",country="Portugal"):
    return dict(event_id=n,event_ref=f"af:v3:fixture:{n}",liga_codigo=lid,season=2026,casa_id=n*2,fora_id=n*2+1,
        casa=home,fora=away,liga=league,pais=country,timestamp=KO.timestamp(),status="NS")

def fixture(j,**kw):
    d=dict(fixtureId="op"+str(j["event_id"]),tournamentId="t"+str(j["liga_codigo"]),participant1Name=j["casa"],
        participant2Name=j["fora"],participant1Id=str(j["casa_id"]),participant2Id=str(j["fora_id"]),
        tournamentName=j["liga"],startTime=KO.isoformat(),hasOdds=True)
    d.update(kw);return d

def frozen(j):
    return dict(id=j["event_id"],liga=j["liga_codigo"],season=j["season"],home=j["casa_id"],away=j["fora_id"],ko=j["timestamp"])

def report(j,fs,rows=None):
    return "\n".join(diagnose([frozen(j)],[j],fs,NOW,DAY,Counter({j["event_id"]:1}),rows))

class AliasTests(unittest.TestCase):
    def test_scoped_name_variant_and_no_country_leak(self):
        j=game();i=fixture(j,participant1Name="Nacional da Madeira")
        self.assertTrue(_variant(j,i,_rules()[94]))
        self.assertIsNone(_variant(dict(j,pais="Brazil"),i,_rules()[94]))
        self.assertIsNone(_variant(j,dict(i,participant2Name="Other Club"),_rules()[94]))
        self.assertFalse(_variant(j,dict(i,tournamentName="Liga Portugal 2"),_rules()[94]))

    def test_contextual_not_approved_and_id_duplicates(self):
        j=game();i=fixture(j,participant1Name="Nacional da Madeira")
        out=report(j,[i],[])
        self.assertIn("hipóteses adicionais aptas para revisão 1",out)
        self.assertIn("alias contextual para revisão",out)
        self.assertIn("não constituem validação independente",out)
        self.assertIn("hipóteses adicionais aptas para revisão 0",report(j,[i,i],[]))

    def test_second_division_label_and_reserve_guard(self):
        j=game(home="Racing Santander",away="Deportivo La Coruna",lid=141,league="Segunda Division",country="Spain")
        i=fixture(j,participant2Name="RC Deportivo de A Coruna",tournamentName="LaLiga")
        self.assertIn("rótulo de liga não autorizado",report(j,[i],[]))
        j=game(home="FC Porto B",away="Academica",lid=95,league="Liga Portugal 2")
        i=fixture(j,participant2Name="Academica de Coimbra")
        self.assertIn("hipóteses adicionais aptas para revisão 0",report(j,[i],[]))
        self.assertIsNone(_variant(j,dict(i,participant1Name="FC Porto"),_rules()[95]))

    def test_independent_history_veto(self):
        j=game();i=fixture(j,participant1Name="Nacional da Madeira")
        rows=[dict(af="different",op="other",af_liga=94,op_liga="wrong")]
        self.assertTrue(_evidence(rows,j,i)[1])
        self.assertIn("alias com conflito M1",report(j,[i],rows))

    def test_missing_history_no_strong_support_and_owner(self):
        j=game();i=fixture(j,participant1Name="Nacional da Madeira")
        self.assertEqual(_evidence(None,j,i),("M1 indisponível",False,False))
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);odds=Mock()
            self.assertIn("Painel P1 inexistente",run(root/"a",root/"p",root/"m",odds,lambda *a:True,lambda:False,agora=NOW))
            odds._get_papi.assert_not_called()
        bot=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        bot.username=None;bot.enviar_mensagem=Mock();bot._e_owner_admin=Mock(return_value=False)
        bot.processar_comando(45,"/api_football_painel_aliases",user_id=44)
        bot.enviar_mensagem.assert_not_called()
