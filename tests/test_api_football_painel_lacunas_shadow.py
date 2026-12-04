import tempfile
import sqlite3
import unittest
from contextlib import closing
from datetime import datetime,timedelta
from pathlib import Path
from unittest.mock import Mock,patch
import json
from collections import Counter

from api_football_painel_lacunas_shadow import diagnose,run
from fonte_api_football_shadow import TZ
from main_competicoes import BotPremiumDiarioCompeticoes

NOW=datetime(2026,12,4,20,0,tzinfo=TZ)
DAY=NOW.date()+timedelta(days=1)
KO=NOW+timedelta(hours=16)

def game(n=1,home="Alpha United",away="Beta Town",league="Premier League",lid=39):
    return dict(event_id=n,event_ref=f"af:v3:fixture:{n}",liga_codigo=lid,season=2026,
                casa_id=n*2,fora_id=n*2+1,casa=home,fora=away,liga=league,pais="England",
                timestamp=KO.timestamp(),status="NS")

def frozen(j):
    return dict(id=j["event_id"],liga=j["liga_codigo"],season=j["season"],home=j["casa_id"],away=j["fora_id"],ko=j["timestamp"])

def op(j,**kw):
    d=dict(fixtureId="op"+str(j["event_id"]),tournamentId="t"+str(j["liga_codigo"]),
           participant1Name=j["casa"],participant2Name=j["fora"],
           participant1Id=str(j["casa_id"]),participant2Id=str(j["fora_id"]),
           tournamentName=j["liga"],startTime=KO.isoformat(),hasOdds=True)
    d.update(kw);return d

def report(j,fs,ids=None,js=None):
    return "\n".join(diagnose([frozen(j)],js or [j],fs,NOW,DAY,ids or Counter({j["event_id"]:1})))

class GapTests(unittest.TestCase):
    def test_exact_eligible_and_weak_league(self):
        j=game()
        self.assertIn("elegível B2: 1",report(j,[op(j)]))
        out=report(j,[op(j,tournamentName="Different Competition")])
        self.assertIn("liga sem âncora suficiente: 1",out)
        self.assertIn("âncoras 1",out)

    def test_hour_context_and_duplicate(self):
        j=game()
        self.assertIn("hora incompatível: 1",report(j,[op(j,startTime=(KO+timedelta(hours=2)).isoformat())]))
        self.assertIn("contexto incompatível: 1",report(j,[op(j,tournamentCountryName="France")]))
        self.assertIn("ambiguidade/ID disputado: 1",report(j,[op(j),op(j)]))
        self.assertIn("ID AF duplicado: 1",report(j,[op(j)],Counter({1:2})))
        self.assertIn("ID OP de jogo/liga inválido: 1",report(j,[op(j,tournamentId="")]))

    def test_hint_never_approved(self):
        j=game()
        out=report(j,[op(j,participant2Name="Gamma City")])
        self.assertIn("pista de uma equipa: 1",out)
        self.assertIn("hipótese, não identidade",out)
        self.assertIn("sem par nem pista controlada: 1",report(j,[op(j,participant1Name="Gamma City",participant2Name="Delta Rovers")]))

    def test_new_catalogue_only_once_and_preserves_panel(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"p.db";g=Path(tmp)/"g.db";j=game()
            with closing(sqlite3.connect(p)) as db:
                db.execute("CREATE TABLE p1(day TEXT PRIMARY KEY,panel TEXT)")
                with db:db.execute("INSERT INTO p1 VALUES(?,?)",(DAY.isoformat(),json.dumps([frozen(j)])))
            original=p.read_bytes()
            odds=Mock()
            def wrapper(*args,**kw):
                self.assertEqual(kw["alvo_data"],DAY)
                return "\n".join(kw["recolher"]([j],[op(j)],NOW,DAY,Counter({1:1})))
            with patch("api_football_painel_lacunas_shadow.relatorio_identidade_shadow",side_effect=wrapper) as call:
                self.assertIn("elegível B2: 1",run(g,p,odds,lambda *a:True,lambda:False,agora=NOW))
                self.assertIn("zero pedidos adicionais",run(g,p,odds,lambda *a:True,lambda:False,agora=NOW))
                call.assert_called_once()
            self.assertEqual(original,p.read_bytes())
            odds._get_papi.assert_not_called()

    def test_missing_panel_priority_and_owner(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"p.db";g=Path(tmp)/"g.db";odds=Mock()
            self.assertIn("inexistente",run(g,p,odds,lambda *a:True,lambda:False,agora=NOW))
            self.assertFalse(g.exists())
            with closing(sqlite3.connect(p)) as db:
                db.execute("CREATE TABLE p1(day TEXT PRIMARY KEY,panel TEXT)")
                with db:db.execute("INSERT INTO p1 VALUES(?,?)",(DAY.isoformat(),json.dumps([frozen(game())])))
            self.assertIn("CLV prioritário",run(g,p,odds,lambda *a:True,lambda:True,agora=NOW))
        bot=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        bot.username=None;bot.enviar_mensagem=Mock()
        bot._e_owner_admin=Mock(return_value=False)
        bot.processar_comando(45,"/api_football_painel_lacunas",user_id=44)
        bot.enviar_mensagem.assert_not_called()
