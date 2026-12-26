"""Arranque de produção com cobertura V1 e histórico híbrido de competições."""
import logging
import time
import os

import requests
from collections import Counter
from pathlib import Path
from datetime import datetime
from math import isfinite

from acessos_premium import GestorAcessosPremium
from estatisticas_forma_web import EstatisticasFormaWeb
from main_diario import RegistoPrevisoesDiario, TZ_PORTUGAL
from main_enriquecido import (
    AnalisadorInteligenteEnriquecido,
    BotPremiumDiarioDiagnostico,
    BuscadorJogosEnriquecido,
)
from odds_auditoria import AuditoriaOdds
from research_export import ResearchLabClient
from clv_observatorio import ObservatorioCLV
from odds_verificacao import VerificacaoOdds
from backups_locais import CopiasSeguranca
from monitor_operacional import MonitorOperacional
from odds_rastreio import RastreioOdds
from backup_externo import BackupExterno
from vigilancia_externa import VigilanciaExterna
from rotinas_diarias import RotinasDiarias
from alertas_prejogo import AlertasPreJogo
from publicacao_faseada_owner import PublicacaoFaseadaOwner
from resultados_publicados_owner import ResultadosPublicadosOwner
from scout_shadow import ScoutShadow
from fixture_guard_shadow import juventude_confirmada_hoje


class BotPremiumDiarioCompeticoes(BotPremiumDiarioDiagnostico):
    def __init__(self, *args, acessos=None, research_lab=None, legacy_auto=True, **kwargs):
        super().__init__(*args, **kwargs)
        self._legacy_auto = bool(legacy_auto)
        self.acessos = acessos or GestorAcessosPremium()
        # Limite por processo: o OWNER não repete pesquisas pagas por ranking/dia.
        self._investigacoes_dirigidas_cache = {}
        self._nomes_odds_cache = {}
        self.research_lab = research_lab or ResearchLabClient()
        caminho_previsoes = getattr(self.previsoes, 'path', None)
        marcador = Path(caminho_previsoes).with_name('clv_avisos.json') if caminho_previsoes else None
        self._observatorio_clv = ObservatorioCLV(marcador)
        self._proximo_check_alertas_clv = 0.0
        self._auditoria_verificacao = VerificacaoOdds(
            Path(caminho_previsoes).with_name("odds_verificacoes.json") if caminho_previsoes else None
        )
        pasta_estado = Path(caminho_previsoes).parent if caminho_previsoes else None
        self._backups = CopiasSeguranca(pasta_estado)
        self._monitor = MonitorOperacional(
            pasta_estado / "monitor_estado.json" if pasta_estado else None
        )
        self._proximo_check_operacional = 0.0
        self._rastreio_odds = RastreioOdds(
            pasta_estado / "odds_rastreio.jsonl" if pasta_estado else None
        )
        self._backup_externo = BackupExterno(self._backups)
        self._vigilancia_externa = VigilanciaExterna(
            pasta_estado / "healthchecks_ping.json" if pasta_estado else None
        )
        self._vigilancia_backup = VigilanciaExterna(
            pasta_estado / "healthchecks_backup.json" if pasta_estado else None
        )
        self._proximo_backup_externo = 0.0
        self._rotinas_diarias = RotinasDiarias(
            pasta_estado / "rotinas_diarias_estado.json" if pasta_estado else None
        )
        self._alertas_prejogo = AlertasPreJogo(
            pasta_estado / "alertas_prejogo_owner.json" if pasta_estado else None,
            rastreio=self._rastreio_odds,
        )
        self._proximo_check_prejogo = 0.0
        self._publicacao_faseada_owner = PublicacaoFaseadaOwner(
            pasta_estado / "publicacoes_owner_faseadas.json" if pasta_estado else None
        )
        self._proximo_check_publicacoes_faseadas = 0.0
        self._resultados_publicados_owner = ResultadosPublicadosOwner(
            pasta_estado / "resultados_owner_enviados.json" if pasta_estado else None
        )
        self._proximo_check_resultados_owner = 0.0
        self._scout_shadow = ScoutShadow(pasta_estado / "scout_shadow.json" if pasta_estado else None)
        self._proximo_scout_check = 0.0

    def _executar_analise(self, tecnica=False):
        """Analise normal intacta; export SHADOW best-effort depois do registo.

        O export usa dados já congelados e nunca paga chamadas OddsPapi.
        Primeira exportação do processo, registos adicionais ou checkpoint a
        cada 6h; falhas externas não alteram a resposta ou os snapshots.
        """
        resposta = super()._executar_analise(tecnica=tecnica)
        lab = getattr(self, "research_lab", None)
        if tecnica or lab is None or not lab.configurado:
            return resposta
        previsoes = self.previsoes.dados.get("previsoes", [])
        agora = time.monotonic()
        anterior = getattr(self, "_platt_lab_ultimo_total", -1)
        proxima = getattr(self, "_platt_lab_proximo_export", 0)
        if len(previsoes) <= anterior and agora < proxima:
            return resposta
        try:
            lab.exportar(previsoes)
            self._platt_lab_ultimo_total = len(previsoes)
            self._platt_lab_proximo_export = agora + 6 * 3600
            logging.info("PLATT_SHADOW | export de snapshots aceite pelo Research Lab")
        except (requests.RequestException, RuntimeError, ValueError, TypeError, OSError):
            logging.warning("PLATT_SHADOW | export indisponível; produção intacta")
        return resposta

    def _publicar_analises_faseadas_se_devido(self):
        """Publicações T-150m, até vinte/dia, isoladas das rotinas de odds."""
        if not getattr(self, "owner_id", 0) or not getattr(self, "chat_id", 0):
            return 0
        publicador = getattr(self, "_publicacao_faseada_owner", None)
        if publicador is None:
            return 0
        agora = time.monotonic()
        if agora < getattr(self, "_proximo_check_publicacoes_faseadas", 0):
            return 0
        self._proximo_check_publicacoes_faseadas = agora + 30
        try:
            n = publicador.avisar(
                self.previsoes.dados.get("previsoes", []),
                lambda msg: self.api("sendMessage", {"chat_id": self.chat_id, "text": msg}),
            )
            if n:
                logging.info("PUBLICACAO_FASEADA | %s analise(s) publicadas ao OWNER", n)
            return n
        except (OSError, RuntimeError, ValueError, TypeError, KeyError, requests.RequestException):
            logging.warning("PUBLICACAO_FASEADA | envio indisponivel; historico e coorte intactos")
            return 0

    def _avisar_resultados_owner_se_devido(self):
        """Resultados de previsões publicadas, apenas após liquidação já registada."""
        if not getattr(self, "owner_id", 0) or not getattr(self, "chat_id", 0):
            return 0
        monitor = getattr(self, "_resultados_publicados_owner", None)
        publicador = getattr(self, "_publicacao_faseada_owner", None)
        if monitor is None or publicador is None:
            return 0
        agora = time.monotonic()
        if agora < getattr(self, "_proximo_check_resultados_owner", 0):
            return 0
        self._proximo_check_resultados_owner = agora + 60
        try:
            n = monitor.avisar(
                self.previsoes.dados.get("previsoes", []),
                publicador,
                lambda msg: self.api("sendMessage", {"chat_id": self.chat_id, "text": msg}),
            )
            if n:
                logging.info("RESULTADOS_OWNER | %s resultado(s) comunicados", n)
            return n
        except (OSError, RuntimeError, ValueError, TypeError, KeyError, requests.RequestException):
            logging.warning("RESULTADOS_OWNER | entrega indisponivel; snapshots e V1.3 intactos")
            return 0

    def _avisar_prejogo_se_devido(self):
        """Avisos OWNER T-60m, sem consultar fornecedores, a cada 30s."""
        if not self.owner_id or not self.chat_id:
            return 0
        # Testes/migrações podem construir um bot sem chamar __init__.
        alertas = getattr(self, "_alertas_prejogo", None)
        if alertas is None:
            return 0
        agora = time.monotonic()
        if agora < getattr(self, "_proximo_check_prejogo", 0.0):
            return 0
        self._proximo_check_prejogo = agora + 30
        try:
            enviados = alertas.avisar(
                self.previsoes.dados.get("previsoes", []),
                lambda msg: self.enviar_mensagem(self.chat_id, msg),
            )
            if enviados:
                logging.info("ALERTA_PREJOGO | %s selecao(oes) enviada(s) ao OWNER", enviados)
            return enviados
        except (OSError, RuntimeError, ValueError, TypeError, KeyError, requests.RequestException):
            logging.warning("ALERTA_PREJOGO | envio indisponivel; previsoes/odds intactas")
            return 0

    def _legacy_automatico(self):
        return getattr(self,"_legacy_auto",True)

    def _executar_analise_auto_se_devida(self, agora=None):
        if not self._legacy_automatico():
            return False
        return super()._executar_analise_auto_se_devida(agora)

    def _monitor_r3_kwargs(self):
        if self._legacy_automatico():
            return {}
        path=self._h_shadow_path()
        return {"r3_primary":True,"r3_path":path.with_name("af_r3_recovery_shadow.sqlite3") if path else None}

    def _resumo_diario_com_r3(self,mensagem):
        if self._legacy_automatico():
            return mensagem
        try:
            from api_football_recovery_auto_shadow import daily_summary
            path=self._h_shadow_path()
            return ("📁 HISTÓRICO LEGADO — análise/ESPN automáticas suspensas.\n"+mensagem+
                    "\n\n"+daily_summary(path.with_name("af_r3_recovery_shadow.sqlite3") if path else None))
        except Exception:
            return mensagem+"\n⚠️ Resumo R3 local indisponível."

    def _rotinas_diarias_se_devido(self):
        """Keep old records, stop legacy automatic provider traffic in AF mode."""
        if self._legacy_automatico():
            try:
                total = self._rotinas_diarias.liquidar_se_devido(self.previsoes)
                if total:
                    logging.info("LIQUIDACAO_AUTO | %s previsao(oes) com resultado ESPN final", total)
            except Exception:
                logging.warning("LIQUIDACAO_AUTO | tentativa indisponivel; motor e CLV intactos")
        if self.owner_id and self.chat_id:
            try:
                if self._rotinas_diarias.enviar_relatorio_se_devido(
                    self.previsoes, lambda mensagem: self.enviar_mensagem(self.chat_id, self._resumo_diario_com_r3(mensagem))
                ):
                    logging.info("RELATORIO_AUTO | resumo diario OWNER enviado")
            except Exception:
                logging.warning("RELATORIO_AUTO | entrega indisponivel; nenhuma odd alterada")

        # Independente da liquidação e do relatório diário: após polling
        # Telegram, o aviso é avaliado mesmo que a rotina ESPN falhe.
        self._publicar_analises_faseadas_se_devido()
        self._avisar_prejogo_se_devido()
        self._avisar_resultados_owner_se_devido()
        if self._legacy_automatico():
            self._scout_auto_se_devido()
            self._fonte_alt_auto_se_devido()
        self._r3_recovery_se_devido()
        self._h_auto_se_devido()
        self._nr1_auto_se_devido()
        self._mapa_auto_se_devido()
        self._a2_f1_auto_se_devido()
        self._xg2_auto_se_devido()
        self._av2_auto_se_devido()
        self._xg3_auto_se_devido()
        self._xg2e_auto_se_devido()
        self._xg3e_auto_se_devido()
        self._e2_audit_auto_se_devido()
        self._rc1_auto_se_devido()

    def _rc1_auto_se_devido(self):
        """Fixed future RC1 windows; local only, no source changes."""
        try:
            if self._legacy_automatico() or not getattr(self,"owner_id",None) or not getattr(self,"chat_id",None):
                return
            if os.getenv("RC1_AUTO_ENABLED","1")!="1" or self._af_shadow_ocupado():
                return
            now=datetime.now(TZ_PORTUGAL)
            from api_football_r3_calibration_readiness import FIT_START,VALID_END
            if not FIT_START<=now<VALID_END:
                return
            tick=time.monotonic()
            if tick<getattr(self,"_rc1_next_check",0):
                return
            self._rc1_next_check=tick+120
            root=self._h_shadow_path()
            if root is None:
                return
            from api_football_r3_calibration_shadow import DB_NAME,due,collect
            r3=root.with_name("af_r3_recovery_shadow.sqlite3")
            path=root.with_name(DB_NAME)
            if due(r3,path,now):
                self._iniciar_af_shadow(self.owner_id,"Calibração prospetiva (RC1)",lambda: collect(r3,path))
        except Exception:
            logging.warning("AF_RC1_SHADOW | calibração isolada indisponível")

    def _e2_audit_auto_se_devido(self):
        """One low-priority audit, no new model or selection changes."""
        try:
            if self._legacy_automatico() or not getattr(self,"owner_id",None) or not getattr(self,"chat_id",None):
                return
            if os.getenv("E2_AUDIT_AUTO_ENABLED","1")!="1" or self._af_shadow_ocupado():
                return
            now=datetime.now(TZ_PORTUGAL)
            if not 12<=now.hour<17:
                return
            tick=time.monotonic()
            if tick<getattr(self,"_e2_audit_next_check",0):
                return
            self._e2_audit_next_check=tick+120
            root=self._h_shadow_path()
            if root is None:
                return
            from api_football_recovery_auto_shadow import round_complete
            from api_football_r3_e2_audit_shadow import DB_NAME,due,collect
            path=root.with_name(DB_NAME)
            r3=root.with_name("af_r3_recovery_shadow.sqlite3")
            if round_complete(r3,now) and due(path,now):
                self._iniciar_af_shadow(self.owner_id,"Auditoria das seis ligas (E2)",lambda: collect(path))
        except Exception:
            logging.warning("AF_R3_E2_AUDIT | auditoria isolada indisponível")

    def _xg2e_auto_se_devido(self):
        """Expansion is lower priority, separate archive, no model writes."""
        try:
            if self._legacy_automatico() or not getattr(self,"owner_id",None) or not getattr(self,"chat_id",None):
                return
            if os.getenv("XG2E_AUTO_ENABLED","1") != "1" or self._af_shadow_ocupado():
                return
            now=datetime.now(TZ_PORTUGAL)
            if now.hour!=22:
                return
            tick=time.monotonic()
            if tick<getattr(self,"_xg2e_next_check",0):
                return
            self._xg2e_next_check=tick+300
            root=self._h_shadow_path()
            if root is None:
                return
            from api_football_recovery_auto_shadow import round_complete
            from api_football_xg_expansion_shadow import DB_NAME,due,collect
            r3=root.with_name("af_r3_recovery_shadow.sqlite3")
            path=root.with_name(DB_NAME)
            if round_complete(r3,now) and due(r3,path,now):
                self._iniciar_af_shadow(self.owner_id,"Expansão xG (XG2E)",lambda: collect(r3,path))
        except Exception:
            logging.warning("AF_XG2E_SHADOW | recolha isolada indisponível")

    def _xg3e_auto_se_devido(self):
        """Independent expanded-universe validation; local only."""
        try:
            if self._legacy_automatico() or not getattr(self,"owner_id",None) or not getattr(self,"chat_id",None):
                return
            if os.getenv("XG3E_AUTO_ENABLED","1") != "1" or self._af_shadow_ocupado():
                return
            tick=time.monotonic()
            if tick<getattr(self,"_xg3e_next_check",0):
                return
            self._xg3e_next_check=tick+120
            root=self._h_shadow_path()
            if root is None:
                return
            now=datetime.now(TZ_PORTUGAL)
            if any(p.get("data_jogo")==now.date().isoformat() and p.get("modelo_versao")=="V1.2"
                   for p in self.previsoes.dados.get("previsoes",[]) if isinstance(p,dict)):
                return
            from api_football_xg_expansion_shadow import DB_NAME as ARCHIVE
            from api_football_xg_expanded_candidate_shadow import DB_NAME,due,collect
            r3=root.with_name("af_r3_recovery_shadow.sqlite3")
            archive=root.with_name(ARCHIVE)
            path=root.with_name(DB_NAME)
            if due(r3,archive,path,now):
                self._iniciar_af_shadow(self.owner_id,"Candidato xG alargado (XG3E)",lambda: collect(r3,archive,path))
        except Exception:
            logging.warning("AF_XG3E_SHADOW | candidato isolado indisponível")

    def _xg3_auto_se_devido(self):
        """Prospective local xG companion, never delays or replaces R3."""
        try:
            if self._legacy_automatico() or not getattr(self,"owner_id",None) or not getattr(self,"chat_id",None):
                return
            if os.getenv("XG3_AUTO_ENABLED","1") != "1" or self._af_shadow_ocupado():
                return
            tick=time.monotonic()
            if tick < getattr(self,"_xg3_next_check",0):
                return
            self._xg3_next_check=tick+120
            root=self._h_shadow_path()
            if root is None:
                return
            now=datetime.now(TZ_PORTUGAL)
            if any(p.get("data_jogo")==now.date().isoformat() and p.get("modelo_versao")=="V1.2"
                   for p in self.previsoes.dados.get("previsoes",[]) if isinstance(p,dict)):
                return
            from api_football_xg_candidate_shadow import DB_NAME,due,collect
            from api_football_xg_archive_shadow import DB_NAME as ARCHIVE
            r3=root.with_name("af_r3_recovery_shadow.sqlite3")
            path=root.with_name(DB_NAME)
            if due(r3,path,now):
                self._iniciar_af_shadow(self.owner_id,"Candidato xG (XG3)",lambda: collect(r3,root.with_name(ARCHIVE),path))
        except Exception:
            logging.warning("AF_XG3_SHADOW | candidato isolado indisponível")

    def _nr1_auto_se_devido(self):
        """Independent informational native odds, never R4 or VALUE."""
        try:
            if self._legacy_automatico() or not getattr(self,"owner_id",None) or not getattr(self,"chat_id",None):
                return
            if os.getenv("NR1_AUTO_ENABLED","1") != "1" or self._af_shadow_ocupado():
                return
            tick=time.monotonic()
            if tick < getattr(self,"_nr1_next_check",0):
                return
            self._nr1_next_check=tick+120
            root=self._h_shadow_path()
            if root is None:
                return
            now=datetime.now(TZ_PORTUGAL)
            if any(p.get("data_jogo")==now.date().isoformat() and p.get("modelo_versao")=="V1.2"
                   for p in self.previsoes.dados.get("previsoes",[]) if isinstance(p,dict)):
                return
            from api_football_native_reference_shadow import DB_NAME,due,collect
            r3=root.with_name("af_r3_recovery_shadow.sqlite3")
            path=root.with_name(DB_NAME)
            if due(r3,path,now):
                self._iniciar_af_shadow(self.chat_id,"Referências de odds (NR1)",lambda: collect(r3,path))
        except Exception:
            logging.warning("AF_NR1_SHADOW | recolha isolada indisponível")

    def _av2_auto_se_devido(self):
        """Low-priority, time-windowed research, never updates R3."""
        try:
            if self._legacy_automatico() or not getattr(self,"owner_id",None) or not getattr(self,"chat_id",None):
                return
            if os.getenv("AV2_AUTO_ENABLED","1") != "1" or self._af_shadow_ocupado():
                return
            tick=time.monotonic()
            if tick < getattr(self,"_av2_next_check",0):
                return
            self._av2_next_check=tick+60
            now=datetime.now(TZ_PORTUGAL)
            root=self._h_shadow_path()
            if root is None:
                return
            from api_football_recovery_auto_shadow import round_complete
            from api_football_availability_archive_shadow import DB_NAME,due,collect
            r3=root.with_name("af_r3_recovery_shadow.sqlite3")
            if not round_complete(r3,now):
                return
            path=root.with_name(DB_NAME)
            if due(r3,path,now):
                self._iniciar_af_shadow(self.owner_id,"Arquivo de disponibilidade (AV2)",lambda: collect(r3,path))
        except Exception:
            logging.warning("AF_AV2_SHADOW | recolha isolada indisponível")

    def _xg2_auto_se_devido(self):
        """Low-priority archive after the R3/H and existing AF workers."""
        try:
            if self._legacy_automatico() or not getattr(self,"owner_id",None) or not getattr(self,"chat_id",None):
                return
            if os.getenv("XG2_AUTO_ENABLED","1") != "1" or self._af_shadow_ocupado():
                return
            now = datetime.now(TZ_PORTUGAL)
            if now.hour != 22:
                return
            tick=time.monotonic()
            if tick < getattr(self,"_xg2_next_check",0):
                return
            self._xg2_next_check=tick+300
            root=self._h_shadow_path()
            if root is None:
                return
            from api_football_recovery_auto_shadow import round_complete
            from api_football_xg_archive_shadow import DB_NAME,due,collect
            if not round_complete(root.with_name("af_r3_recovery_shadow.sqlite3"),now):
                return
            path=root.with_name(DB_NAME)
            if due(path,now):
                self._iniciar_af_shadow(self.owner_id,"Arquivo xG (XG2)",lambda: collect(path))
        except Exception:
            logging.warning("AF_XG2_SHADOW | recolha isolada indisponível")

    def _a2_f1_auto_se_devido(self):
        """Opt-in research only, serialized after official tasks."""
        try:
            if not getattr(self, "owner_id", None) or not getattr(self, "chat_id", None) or self._af_shadow_ocupado():
                return
            atual = time.monotonic()
            if atual < getattr(self, "_a2_f1_next_check", 0):
                return
            self._a2_f1_next_check = atual + 900
            root = self._h_shadow_path()
            if root is None:
                return
            root = root.parent
            prioridade = lambda: bool(self._selecoes_clv_proximas() or self._selecoes_clv_proximas(tardio=True))
            if prioridade():
                return
            from api_football_freshness_shadow import due as f1_due, run as f1_run
            from api_football_alias_evidence_shadow import due as a2_due, run as a2_run
            agora = datetime.now(TZ_PORTUGAL)
            f1 = root / "af_f1_shadow.sqlite3"
            painel = root / "af_p1_shadow.sqlite3"
            try:
                from api_football_panel_auto_shadow import step as p2_step
                for resposta in p2_step(root / "af_p2_shadow.sqlite3", root / "af_h_shadow.sqlite3",
                                        painel, root / "af_b1_shadow.sqlite3", f1,
                                        self.odds, self._quota_permite_captura, prioridade, now=agora):
                    self.enviar_mensagem(self.chat_id, resposta)
            except Exception:
                logging.warning("AF_P2_SHADOW | automação indisponível; F1/A2 continuam independentes")
            agora = datetime.now(TZ_PORTUGAL)
            if f1_due(f1, painel, agora):
                resposta = f1_run(f1, painel, root / "af_b1_shadow.sqlite3", self.odds, self._quota_permite_captura, prioridade, agora=agora)
                if not resposta.startswith(("⚠️", "⛔", "ℹ️")):
                    self.enviar_mensagem(self.chat_id, resposta)
            agora = datetime.now(TZ_PORTUGAL)
            a2 = root / "af_a2_shadow.sqlite3"
            if agora.hour >= 22 and not prioridade() and a2_due(a2, agora):
                resposta = a2_run(a2, root / "af_mapa_shadow.sqlite3", self.odds, self._quota_permite_captura, prioridade, agora=agora)
                if not resposta.startswith(("⚠️", "⛔", "ℹ️")):
                    self.enviar_mensagem(self.chat_id, resposta)
        except Exception:
            logging.warning("AF_A2_F1_SHADOW | ronda automática indisponível; produção intacta")

    def _mapa_shadow_path(self):
        caminho = getattr(getattr(self, "previsoes", None), "path", None)
        return Path(caminho).parent / "af_mapa_shadow.sqlite3" if caminho else None

    def _mapa_auto_se_devido(self):
        """Serial catalogue read: shared OddsPapi quota/session stays on polling thread."""
        try:
            if not getattr(self, "owner_id", None) or not getattr(self, "chat_id", None):
                return
            agora = datetime.now(TZ_PORTUGAL)
            if agora.hour < 22 or self._af_shadow_ocupado():
                return
            atual = time.monotonic()
            if atual < getattr(self, "_mapa_next_check", 0):
                return
            self._mapa_next_check = atual + 900
            path = self._mapa_shadow_path()
            if path is None or not path.is_file():
                return
            from api_football_mapa_shadow import devido_mapa, executar_mapa
            if devido_mapa(path, agora):
                resposta = executar_mapa(path, self.odds, self._quota_permite_captura, agora=agora)
                self.enviar_mensagem(self.chat_id, resposta)
        except Exception:
            logging.warning("AF_MAPA_SHADOW | ronda automática indisponível; produção intacta")

    def _r3_recovery_se_devido(self):
        """Automatic fallback after an attempted but unavailable official analysis.
        Never mark the official scheduler successful or merge AF/ESPN IDs.
        """
        try:
            if not getattr(self, "owner_id", None) or not getattr(self, "chat_id", None):
                return
            path = self._h_shadow_path()
            if path is None:
                return
            path = path.with_name("af_r3_recovery_shadow.sqlite3")
            now = datetime.now(TZ_PORTUGAL)
            from api_football_recovery_auto_shadow import due, run, deliver
            today = now.date().isoformat()
            official = any(p.get("data_jogo") == today and p.get("modelo_versao") == "V1.2"
                           for p in self.previsoes.dados.get("previsoes", []) if isinstance(p, dict))
            # Do not deliver a second, experimental stream once production recovers.
            if not official:
                from api_football_recovery_odds_shadow import step as odds_step, describe
                root = path.parent
                quote_path = root / "af_r4_quotes_shadow.sqlite3"
                # Never share the AF worker's session or compete with official CLV.
                # A failed odds lookup must not stop pregame R3 delivery.
                if path.is_file() and not self._af_shadow_ocupado():
                    try:
                        prioridade = lambda: bool(self._selecoes_clv_proximas() or self._selecoes_clv_proximas(tardio=True))
                        odds_step(path, quote_path, root / "af_b1_shadow.sqlite3",
                                  root / "af_p2_shadow.sqlite3", self.odds,
                                  self._quota_permite_captura, prioridade, now=now)
                    except Exception:
                        logging.warning("AF_R4_SHADOW | odds indisponíveis; R3 continua")
                now = datetime.now(TZ_PORTUGAL)
                today = now.date().isoformat()
                delivered = deliver(path, now, lambda msg: self.enviar_mensagem(self.chat_id, msg),
                        quote=lambda r,t: describe(quote_path,r,t))
                # First-stream delivery has priority over the extra observation.
                if not delivered and path.is_file() and not self._af_shadow_ocupado():
                    try:
                        prioridade = lambda: bool(self._selecoes_clv_proximas() or self._selecoes_clv_proximas(tardio=True))
                        odds_step(path, root / "af_r4_near_shadow.sqlite3", root / "af_b1_shadow.sqlite3",
                                  root / "af_p2_shadow.sqlite3", self.odds, self._quota_permite_captura,
                                  prioridade, now=datetime.now(TZ_PORTUGAL), first_path=quote_path)
                    except Exception:
                        logging.warning("AF_R4_NEAR_SHADOW | segunda observação indisponível")
            if self._af_shadow_ocupado():
                return
            tick = time.monotonic()
            if tick < getattr(self, "_r3_next_check", 0):
                return
            self._r3_next_check = tick + 60
            fallback = not official
            if self._legacy_automatico():
                agenda = self._agenda_analise_diaria
                tried = bool(agenda._ler_tentativas(now))
                completed = agenda._ler_estado().get("data") == today
                stats = getattr(getattr(self, "analisador", None), "estatisticas", None)
                hist_failed = bool(getattr(stats, "ultimo_erros", None))
                fallback = fallback and tried and (not completed or hist_failed)
            generate, settle = due(path, now, fallback)
            if generate or settle:
                self._iniciar_af_shadow(self.chat_id, "R3 recuperação automática SHADOW",
                    lambda: run(path, generate, settle))
        except Exception:
            logging.warning("AF_R3_SHADOW | recuperação isolada indisponível; produção intacta")

    def _h_shadow_path(self):
        caminho = getattr(getattr(self, "previsoes", None), "path", None)
        return Path(caminho).parent / "af_h_shadow.sqlite3" if caminho else None

    def _h_auto_se_devido(self):
        """Opt-in via owner command; separate SQLite, no OddsPapi."""
        try:
            if not getattr(self, "owner_id", None) or not getattr(self, "chat_id", None):
                return
            agora = datetime.now(TZ_PORTUGAL)
            if agora.hour < 21 or self._af_shadow_ocupado():
                return
            atual = time.monotonic()
            if atual < getattr(self, "_h_next_check", 0):
                return
            self._h_next_check = atual + 900
            path = self._h_shadow_path()
            if path is None or not path.is_file():
                return
            from api_football_h_coorte import devido_h, executar_h
            if devido_h(path, agora):
                self._iniciar_af_shadow(self.chat_id, "Coorte H automática", lambda: executar_h(path))
        except Exception:
            logging.warning("AF_H_SHADOW | ronda automática indisponível; produção intacta")

    def _fonte_alt_auto_se_devido(self):
        """Uma ronda SHADOW por dia, sem alterar pipeline de apostas."""
        if os.getenv("FONTE_ALT_AUTO", "0") != "1":
            return
        agora = datetime.now(TZ_PORTUGAL)
        if agora.hour != 11:
            return
        atual = time.monotonic()
        if atual < getattr(self, "_fonte_alt_auto_next_check", 0):
            return
        self._fonte_alt_auto_next_check = atual + 900
        try:
            from shadow_auto_collector import executar
            fez, texto = executar()
            if fez and self.owner_id and self.chat_id:
                self.enviar_mensagem(self.chat_id, texto)
        except Exception:
            logging.warning("FONTE_ALT_AUTO | erro isolado; producao intacta")

    def _scout_auto_se_devido(self):
        """Uma ronda diaria 10h–11h, se opt-in; isolada das rotinas oficiais."""
        if os.getenv("SCOUT_SHADOW_AUTO", "0") != "1":
            return
        if not self.owner_id or not self.chat_id:
            return
        scout = getattr(self, "_scout_shadow", None)
        if scout is None:
            return
        agora = datetime.now(TZ_PORTUGAL)
        if agora.hour != 10:
            return
        atual = time.monotonic()
        if atual < getattr(self, "_proximo_scout_check", 0):
            return
        self._proximo_scout_check = atual + 600
        try:
            fez, texto = scout.executar(self.previsoes.dados.get("previsoes", []))
            if fez:
                self.enviar_mensagem(self.chat_id, texto)
        except (OSError, RuntimeError, ValueError, TypeError, KeyError, requests.RequestException):
            logging.warning("SCOUT_SHADOW | tentativa falhou; protocolo original intacto")

    def _executar_scout_agora(self):
        """OWNER-only: inicia a ronda limitada ou mostra estado se ja executou."""
        scout = getattr(self, "_scout_shadow", None)
        if scout is None:
            return "SCOUT indisponivel neste processo."
        _, resposta = scout.executar(self.previsoes.dados.get("previsoes", []))
        return resposta

    def _executar_scout_hoje(self):
        """Leitura local, zero rede."""
        return self._scout_shadow.hoje()

    def _executar_scout_performance(self):
        """Leitura da carteira de teste e das liquidacoes ja guardadas."""
        return self._scout_shadow.desempenho(self.previsoes.dados.get("previsoes", []))

    def _ping_externo_se_devido(self):
        """So e chamado depois de polling Telegram e tarefas sem excecao."""
        try:
            self._vigilancia_externa.ping()
        except (OSError, RuntimeError, TypeError, ValueError, requests.RequestException):
            logging.warning("MONITOR_EXTERNO | envio de heartbeat falhou; token oculto")

    def _capturar_clv_tardio_se_devido(self):
        """Mantem CLV normal e verifica avisos admin de fechos em falta."""
        resultado = super()._capturar_clv_tardio_se_devido()
        agora = time.monotonic()
        if agora >= getattr(self, "_proximo_check_operacional", float("inf")):
            self._proximo_check_operacional = agora + 300
            try:
                if self._backups.executar_se_devido():
                    logging.info("BACKUP_LOCAL | copia diaria verificada por SHA-256")
            except (OSError, ValueError, TypeError, KeyError, RuntimeError):
                logging.warning("BACKUP_LOCAL | copia nao criada; historico original intacto")
            # Upload externo so antes das 18h; falhas nunca interrompem CLV.
            if agora >= getattr(self, "_proximo_backup_externo", float("inf")):
                self._proximo_backup_externo = agora + 3600
                try:
                    if self._backup_externo.executar_se_devido():
                        logging.info("BACKUP_OFFSITE | upload cifrado e restauracao em memoria verificados")
                        try:
                            self._vigilancia_backup.ping(
                                var="BACKUP_HEALTHCHECKS_PING_URL", forcar=True
                            )
                        except (OSError, ValueError, TypeError, RuntimeError, requests.RequestException):
                            logging.warning("BACKUP_OFFSITE | aviso externo nao confirmado")
                except Exception:
                    # botocore ClientError, BadZipFile, InvalidTag e dependencias
                    # opcionais podem nao herdar dos erros listados acima.
                    # Nunca registar str(exc): URLs S3 podem conter identificadores.
                    logging.warning("BACKUP_OFFSITE | falha isolada; snapshots intactos; verificar config e /backup_externo_status")
            try:
                avisos = self._monitor.verificar(
                    self._agenda_analise_diaria, self._backups,
                    lambda msg: self.enviar_mensagem(self.chat_id, msg)
                    if self.owner_id and self.chat_id else None,
                    **self._monitor_r3_kwargs(),
                )
                if avisos:
                    logging.warning("MONITOR | %s alertas administrativos", avisos)
            except (OSError, ValueError, TypeError, KeyError, RuntimeError, requests.RequestException):
                logging.warning("MONITOR | verificacao interna indisponivel; motor intacto")
        if agora < self._proximo_check_alertas_clv:
            return resultado
        self._proximo_check_alertas_clv = agora + 120
        if not self.owner_id or not self.chat_id:
            return resultado
        try:
            enviados = self._observatorio_clv.avisar_fechos_em_falta(
                self.previsoes,
                lambda mensagem: self.enviar_mensagem(self.chat_id, mensagem),
            )
            if enviados:
                logging.info("CLV_ALERTA | %s entradas sem fecho notificadas ao admin", enviados)
        except (OSError, ValueError, TypeError, KeyError, RuntimeError, requests.RequestException):
            # A impossibilidade de enviar alerta nunca para Telegram, odds ou CLV.
            logging.warning("CLV_ALERTA | diagnostico ou envio indisponivel")
        try:
            avisados_odds = self._auditoria_verificacao.avisar(
                self.previsoes,
                lambda mensagem: self.enviar_mensagem(self.chat_id, mensagem),
            )
            if avisados_odds:
                logging.info("ODDS_VERIFICACAO | %s sinal(is) enviados ao admin", avisados_odds)
        except (OSError, ValueError, TypeError, KeyError, RuntimeError, requests.RequestException):
            logging.warning("ODDS_VERIFICACAO | alertas indisponiveis; producao intacta")
        return resultado

    def _executar_painel(self):
        """Centro de controlo admin sem novas consultas de odds."""
        m = self.previsoes.metricas_v13_comercial()
        clv = self._observatorio_clv.dados(self.previsoes)
        t = clv["totais"]
        hoje = datetime.now(TZ_PORTUGAL)
        snapshots = [
            p for p in self.previsoes.dados.get("previsoes", [])
            if p.get("data_jogo") == hoje.strftime("%Y-%m-%d")
        ]
        pendentes = sum(
            p.get("estado") == "pendente"
            and isinstance(p.get("timestamp_jogo"), (int, float))
            and p["timestamp_jogo"] > hoje.timestamp()
            for p in snapshots
        )
        auto = self._agenda_analise_diaria.relatorio()
        linha_auto = next((l for l in auto.splitlines() if l.startswith("Estado:")), "Estado: indisponivel")
        quota = "indisponivel"
        status_fn = getattr(self.odds, "status_conta", None)
        if callable(status_fn):
            try:
                s = status_fn()
                if isinstance(s, dict) and s.get("request_limit"):
                    quota = f"{s.get('request_count', '?')}/{s['request_limit']} usados (restam {s.get('remaining', '?')})"
            except (OSError, RuntimeError, ValueError, TypeError, requests.RequestException):
                quota = "consulta de conta temporariamente indisponivel"
        integ = self.previsoes.verificar_integridade()
        try:
            alertas_odds = len(self._auditoria_verificacao.verificacoes(self.previsoes))
        except (AttributeError, OSError, RuntimeError, ValueError, TypeError):
            alertas_odds = None
        try:
            r_quota = self.odds._quota_local.resumo()
            quota_hoje = f"{r_quota['total']} pedidos do bot hoje"
        except (AttributeError, OSError, RuntimeError, ValueError, TypeError):
            quota_hoje = "contador local indisponivel"
        linhas = [
            "🧭 PAINEL DE CONTROLO — ADMIN",
            f"📅 {hoje.strftime('%d/%m/%Y')} · Hora de Portugal",
            f"🤖 Analise diaria: {linha_auto.replace('Estado: ', '')}",
            f"🎯 Previsoes registadas hoje: {len(snapshots)} | Por iniciar: {pendentes}",
            "",
            "💼 V1.3 COMERCIAL — COORTE FIXA",
            f"Entradas VALUE: {m['coorte_tamanho']}/{m['alvo']} | Liquidadas: {m['liquidadas']}",
            f"Dias: {m['dias']}/{m['min_dias']} | CLV: {m['clv_amostras']}/{m['min_clv_amostras']} minimo",
            f"Fechos em falta apos inicio: {t['sem_fecho']} | Em janela T-30m: {t['em_janela']}",
            "",
            f"📡 OddsPapi: {quota}",
            f"📊 Atividade API: {quota_hoje}",
            f"🔎 Sinais odds a rever (7 dias): {alertas_odds if alertas_odds is not None else '?'}",
            f"🛡️ Integridade: {integ['divergentes']} divergencia(s) em {integ['protegidos']} snapshots selados",
            "",
            "ℹ️ /clv_diagnostico — detalhes de fechos em falta",
            "ℹ️ /consistencia — snapshots do dia, rankings e odds invulgares",
            "ℹ️ /auditoria_fixture — ligar snapshots a metadados da fonte, sem novas consultas",
            "ℹ️ /alertas_prejogo — avisos OWNER T-60m, anti-duplicados",
            "ℹ️ /lab_platt_prospectivo — teste da calibração pré-registada",
            "ℹ️ /odds_verificacao — EV/fixtures invulgares; /quota_plano — consumo diario",
            "ℹ️ /odds_rastreio_detalhe Estudiantes — origem do preço observado",
            "ℹ️ /odds_rastreio_evento AAAA-MM-DD Casa vs Fora | Mercado — histórico por evento exato",
            "ℹ️ /odds_confronto — verificar fixture+odds de um jogo visivel na Betano",
            "ℹ️ /odds_payload_audit ID — motivos de exclusao no payload bruto",
            "ℹ️ /fonte_alt — fonte alternativa manual em SHADOW (sem Betano PT)",
            "ℹ️ /mercado_ref — referencia multi-casa + minima ja congelada (SHADOW)",
            "ℹ️ /mercado_ref_diag — motivo da falta de ligacao ao modelo (zero HTTP)",
            "ℹ️ /scout_agora — avaliacao multi-casa SHADOW, max 2 ligas/dia",
            "ℹ️ /scout_hoje e /scout_performance — carteira prospetiva, zero HTTP",
            "ℹ️ /odds_validade — preços históricos sem reconfirmação posterior",
            "ℹ️ /v14_alertas [coorte|futuros|399] — divergencias de probabilidade e odds (SHADOW)",
            "ℹ️ /v14_favoritismo [coorte|631] — PPG vs golos esperados em vitórias (SHADOW)",
            "ℹ️ /lambda_validacao — acompanhar apenas novos jogos desde 28/11/2026 (SHADOW)",
            "ℹ️ /lambda_robustez — Brier emparelhado, IC bootstrap e sensibilidade por liga (SHADOW)",
            "ℹ️ /lambda_cobertura — motivos de faltarem resultados independentes 1X2 (SHADOW)",
            "ℹ️ /lambda_recuperar [N] — plano local; executar N: até 6 consultas ESPN só SHADOW",
            "ℹ️ /v13_comercial — gate completo; /v13_calibracao — probabilidades vs acertos",
            "ℹ️ /v13_mercados — ROI, Brier e CLV por mercado da mesma coorte (SHADOW)",
            "ℹ️ /v13_cruzamento [under35] — mercado × idade odd, CLV e casos (SHADOW)",
            "ℹ️ /v13_qualidade — integridade da coorte",
            "ℹ️ /v13_idade_odds — comparar ultima mudanca e captura de preços (SHADOW)",
            "ℹ️ /v13_prova_preco SNAPSHOT — odd entrada, fecho CLV e rastreio (SHADOW)",
            "ℹ️ /v13_impacto_frescura — ROI e CLV por idade da ultima alteracao (SHADOW)",
            "ℹ️ /odds_status — quota",
            "🔒 Somente leitura: nao altera previsoes, odds ou regras comerciais.",
            "ℹ️ A consulta de conta nao desconta pedidos OddsPapi.",
        ]
        return "\n".join(linhas)

    def _e_owner_admin(self, chat_id, user_id):
        return bool(
            self.owner_id
            and self.chat_id
            and user_id == self.owner_id
            and chat_id == self.chat_id
        )

    def _cliente_ativo(self, chat_id, user_id):
        if user_id == self.owner_id and self.owner_id:
            return True
        if user_id is None or chat_id != user_id:
            return False
        return bool(self.acessos.estado(user_id).get("ativo"))

    @staticmethod
    def _formatar_validade_premium(validade):
        if validade is None:
            return "sem validade ativa"
        try:
            return validade.astimezone(TZ_PORTUGAL).strftime("%d/%m/%Y %H:%M")
        except (AttributeError, ValueError):
            return str(validade)

    def _executar_plano(self, user_id):
        if self.owner_id and user_id == self.owner_id:
            return (
                "👤 ACESSO PREMIUM\n\n"
                "🟣 Estado: OWNER / ADMIN\n"
                f"🆔 ID: {user_id}\n"
                "📅 Validade: permanente\n\n"
                "Comandos: /picks • /plano"
            )

        estado = self.acessos.estado(user_id)
        if not estado.get("ativo"):
            return (
                "👤 ACESSO PREMIUM\n\n"
                "🔴 Estado: inativo ou expirado\n"
                f"🆔 ID: {user_id}\n\n"
                "Para ativar o acesso, envia este ID ao responsável do serviço."
            )

        validade = self._formatar_validade_premium(estado.get("validade_ate"))
        dias = float(estado.get("segundos_restantes") or 0) / 86400.0
        return (
            "👤 ACESSO PREMIUM\n\n"
            "🟢 Estado: ATIVO\n"
            f"🆔 ID: {user_id}\n"
            f"📅 Válido até: {validade}\n"
            f"⏳ Tempo restante: {dias:.1f} dias\n\n"
            "Comandos: /picks • /plano"
        ).replace(".", ",")

    def _executar_picks_cliente(self):
        """Vitrine Premium: destaca VALUE, sem esconder as restantes previsoes.

        Apenas leitura dos snapshots; sem consultas de odds, alteracao de
        ranking, novos VALUE ou mudancas no protocolo comercial V1.3.
        """
        agora = datetime.now(TZ_PORTUGAL)
        data_iso = agora.strftime("%Y-%m-%d")
        agora_ts = agora.timestamp()
        previsoes = []
        suspensas_u19 = 0

        def odd_valida(valor):
            try:
                valor = float(valor)
            except (TypeError, ValueError, OverflowError):
                return None
            return valor if isfinite(valor) and valor > 1.0 else None

        for p in self.previsoes.dados.get("previsoes", []):
            if not isinstance(p, dict):
                continue
            if p.get("data_jogo") != data_iso or p.get("estado") != "pendente":
                continue
            if juventude_confirmada_hoje(p):
                suspensas_u19 += 1
                continue
            ts = p.get("timestamp_jogo")
            if not isinstance(ts, (int, float)) or not isfinite(float(ts)) or ts <= agora_ts:
                continue
            try:
                prob = float(p["probabilidade"])
                odd_minima = float(p["odd_minima"])
            except (KeyError, TypeError, ValueError, OverflowError):
                continue
            if not isfinite(prob) or not 0 < prob <= 1 or not isfinite(odd_minima) or odd_minima <= 1:
                continue
            try:
                ranking = int(p.get("ranking_modelo") or 999)
            except (TypeError, ValueError, OverflowError):
                ranking = 999
            previsoes.append((float(ts), ranking, p, prob, odd_minima))

        previsoes.sort(key=lambda item: (item[0], item[1]))
        if not previsoes:
            return (
                f"🎯 PREMIUM PICKS — {agora.strftime('%d/%m/%Y')}\n\n"
                "Ainda não existem picks Premium congeladas e por começar para hoje.\n"
                "Quando forem publicadas, aparecerão aqui sem alterar o modelo."
                + (f"\n⚠️ {suspensas_u19} previsao(oes) U19 confirmada(s) "
                   "ocultada(s) da vitrine Premium." if suspensas_u19 else "")
            )

        grupos = {"value": [], "aguarda": [], "sem_valor": []}
        for ts, ranking, p, prob, minima in previsoes:
            estado = str(p.get("valor_estado") or "")
            odd_atual = odd_valida(p.get("odd_mercado_atual"))
            odd_conf = odd_valida(p.get("odd_valor_confirmado"))
            if odd_conf is None:
                odd_conf = odd_valida(p.get("odd_real"))
            item = (ts, ranking, p, prob, minima, odd_atual, odd_conf, estado)
            if estado == "confirmado" and odd_conf is not None and odd_conf >= minima:
                grupos["value"].append(item)
            elif estado == "expirado" or (estado == "sem_valor" and odd_atual is not None):
                grupos["sem_valor"].append(item)
            else:
                grupos["aguarda"].append(item)

        n_value = len(grupos["value"])
        n_aguarda = len(grupos["aguarda"])
        n_sem_valor = len(grupos["sem_valor"])
        nome_selecoes = "seleção" if len(previsoes) == 1 else "seleções"
        linhas = [
            f"💎 PREMIUM PICKS — {agora.strftime('%d/%m/%Y')}",
            "━━━━━━━━━━━━━━━━━━━━",
            f"📊 {len(previsoes)} {nome_selecoes} ainda por começar",
            f"🟢 {n_value} com VALUE registado  ·  🟡 {n_aguarda} sem odd válida",
            f"🔴 {n_sem_valor} sem VALUE / expiradas",
            "🔒 Previsões já congeladas pelo modelo",
        ]

        if suspensas_u19:
            linhas.append(
                f"⚠️ {suspensas_u19} previsao(oes) U19 TFF ocultada(s) da vitrine; "
                "snapshots e coorte V1.3 intactos."
            )

        def cabecalho(texto, total):
            linhas.extend(["", "━━━━━━━━━━━━━━━━━━━━", f"{texto}  ({total})", "━━━━━━━━━━━━━━━━━━━━"])

        if n_value:
            cabecalho("💎 VALUE REGISTADO", n_value)
            for ts, ranking, p, prob, minima, _, odd_conf, _ in grupos["value"]:
                hora = self._hora_portugal(ts)
                rank = f"#{ranking}" if 1 <= ranking < 999 else "#—"
                confianca = str(p.get("confianca_modelo") or "").strip()
                linhas.extend([
                    "",
                    f"🟢 {hora}  ·  Ranking {rank}  ·  {confianca or 'MODELO'}",
                    f"⚽ {p.get('casa') or '?'}  vs  {p.get('fora') or '?'}",
                    f"🎯 {p.get('mercado') or 'Mercado'}",
                    f"📈 Modelo {prob*100:.1f}%  ·  Odd mínima ≥ {minima:.2f}".replace(".", ","),
                    f"💰 Valor confirmado @ {odd_conf:.2f} (registado)".replace(".", ","),
                ])

        if n_aguarda:
            cabecalho("🟡 A AGUARDAR ODD VÁLIDA", n_aguarda)
            for ts, ranking, p, prob, minima, _, _, _ in grupos["aguarda"]:
                rank = f"#{ranking}" if 1 <= ranking < 999 else "#—"
                linhas.extend([
                    f"⏰ {self._hora_portugal(ts)}  ·  Ranking {rank}  {p.get('casa') or '?'} vs {p.get('fora') or '?'}",
                    (f"   🎯 {p.get('mercado') or 'Mercado'}  ·  {prob*100:.1f}%  ·  Odd mínima ≥ {minima:.2f}").replace(".", ","),
                    "",
                ])

        if n_sem_valor:
            cabecalho("🔴 SEM VALUE / EXPIRADAS", n_sem_valor)
            for ts, ranking, p, prob, minima, odd_atual, _, estado in grupos["sem_valor"]:
                rank = f"#{ranking}" if 1 <= ranking < 999 else "#—"
                situacao = "⛔ Expirada" if estado == "expirado" else "🔴 Sem valor"
                info_odd = (
                    f"última odd {odd_atual:.2f} < mínima {minima:.2f}"
                    if odd_atual is not None and odd_atual < minima
                    else f"mínima {minima:.2f} (preço não validado)"
                )
                linhas.extend([
                    f"⏰ {self._hora_portugal(ts)}  ·  Ranking {rank}  {p.get('casa') or '?'} vs {p.get('fora') or '?'}",
                    (f"   🎯 {p.get('mercado') or 'Mercado'}  ·  {situacao}  ·  {info_odd}").replace(".", ","),
                    "",
                ])

        linhas.extend([
            "━━━━━━━━━━━━━━━━━━━━",
            "ℹ️ Odds apresentadas são registos históricos, não cotações em direto.",
            "⚠️ VALUE = odd registada acima do mínimo do modelo; não prova vantagem real.",
            "🛡️ Probabilidades e confiança são estimativas, não garantias de acerto.",
        ])
        return "\n".join(linhas)

    def _executar_clientes_admin(self):
        estados = self.acessos.listar()
        ativos = [e for e in estados if e.get("ativo")]
        inativos = [e for e in estados if not e.get("ativo")]
        linhas = [
            "👥 CLIENTES PREMIUM",
            f"🟢 Ativos: {len(ativos)} | ⚪ Inativos/expirados: {len(inativos)}",
        ]
        if not estados:
            linhas.extend(["", "Ainda não existem clientes registados."])
            return "\n".join(linhas)

        for estado in ativos + inativos:
            icone = "🟢" if estado.get("ativo") else "⚪"
            validade = self._formatar_validade_premium(estado.get("validade_ate"))
            linhas.append(f"• {icone} {estado.get('user_id')} — até {validade}")
        return "\n".join(linhas)

    def _executar_valor(self):
        """Compara previsões congeladas futuras com odds atuais sem persistir nada."""
        if not self.odds.configurada:
            return (
                "💎 VALOR AGORA\n\n"
                "Odds atuais indisponíveis: a fonte Betano não está configurada.\n"
                "As previsões congeladas não foram alteradas."
            )

        agora = datetime.now(TZ_PORTUGAL)
        agora_ts = agora.timestamp()
        data_iso = agora.strftime("%Y-%m-%d")
        selecoes = []

        for p in self.previsoes.dados.get("previsoes", []):
            if p.get("data_jogo") != data_iso or p.get("estado") != "pendente":
                continue
            ts = p.get("timestamp_jogo")
            if not isinstance(ts, (int, float)) or float(ts) <= agora_ts:
                continue
            try:
                prob = float(p["probabilidade"])
                odd_minima = float(p["odd_minima"])
                odd_justa = float(p["odd_justa"])
                qualidade = int(p["qualidade"])
            except (KeyError, TypeError, ValueError):
                continue

            selecoes.append(
                {
                    "jogo": {
                        "id": p.get("event_id"),
                        "casa": p.get("casa") or "?",
                        "fora": p.get("fora") or "?",
                        "liga": p.get("liga") or "Competição",
                        "timestamp": ts,
                    },
                    "mercado": p.get("mercado") or "Mercado desconhecido",
                    "probabilidade": prob,
                    "qualidade": qualidade,
                    "odd_justa": odd_justa,
                    "odd_minima": odd_minima,
                    "ranking_modelo": p.get("ranking_modelo"),
                }
            )

        selecoes.sort(
            key=lambda s: (
                int(s.get("ranking_modelo") or 999),
                float((s.get("jogo") or {}).get("timestamp") or 0),
            )
        )

        if not selecoes:
            return (
                f"💎 VALOR AGORA — {agora.strftime('%d/%m/%Y')}\n\n"
                "Não existem previsões congeladas ainda por começar hoje.\n"
                "O histórico não foi alterado."
            )

        atuais = AuditoriaOdds(self.odds).enriquecer(
            selecoes,
            fallback_individual_ausentes=True,
            max_fallback_individual=5,
        )
        atuais.sort(
            key=lambda s: (
                float((s.get("jogo") or {}).get("timestamp") or 0),
                str(s.get("mercado") or ""),
            )
        )

        confirmadas = abaixo = indisponiveis = 0
        linhas = [
            f"💎 VALOR AGORA — {agora.strftime('%d/%m/%Y')}",
            "📌 Odds atuais vs previsão V1 congelada",
            "",
        ]

        for s in atuais:
            jogo = s.get("jogo") or {}
            mercado = str(s.get("mercado") or "Mercado desconhecido")
            hora = self._hora_portugal(jogo.get("timestamp"))
            odd_minima = float(s.get("odd_minima") or 0)
            prob = float(s.get("probabilidade") or 0)
            odd_atual = s.get("odd_real")
            linhas.append(f"⏰ {hora} — {jogo.get('casa') or '?'} vs {jogo.get('fora') or '?'}")
            linhas.append(f"   💰 {mercado} | mínima {odd_minima:.2f}".replace(".", ","))

            try:
                odd_atual = float(odd_atual)
            except (TypeError, ValueError):
                odd_atual = None

            if odd_atual is None or odd_atual <= 1.0:
                indisponiveis += 1
                motivo = str(s.get("_odds_diag") or "odd atual indisponível")
                linhas.append(f"   ⚪ Odd atual indisponível — {motivo}")
            else:
                ev_atual = (prob * odd_atual) - 1.0
                if odd_atual >= odd_minima:
                    confirmadas += 1
                    estado = "🟢 VALOR AGORA"
                else:
                    abaixo += 1
                    estado = "🔴 ABAIXO DA MÍNIMA"
                linha = (
                    f"   {estado} — atual {odd_atual:.2f} | EV {ev_atual*100:+.1f}%"
                ).replace(".", ",")
                linhas.append(linha)
                if odd_minima > 0 and odd_atual >= odd_minima * 1.25:
                    linhas.append(
                        "   ⚠️ Diferença elevada face à odd mínima — confirmar evento/mercado."
                    )
            linhas.append("")

        linhas.extend(
            [
                f"📊 Agora: {confirmadas} com valor | {abaixo} abaixo da mínima | {indisponiveis} sem odd",
                "🔒 Esta consulta não altera a previsão nem a odd congelada para auditoria.",
            ]
        )
        return "\n".join(linhas).rstrip()

    def _selecoes_futuras_para_mercado(self):
        agora = datetime.now(TZ_PORTUGAL)
        agora_ts = agora.timestamp()
        data_iso = agora.strftime("%Y-%m-%d")
        selecoes = []
        for p in self.previsoes.dados.get("previsoes", []):
            if p.get("data_jogo") != data_iso or p.get("estado") != "pendente":
                continue
            ts = p.get("timestamp_jogo")
            if not isinstance(ts, (int, float)) or float(ts) <= agora_ts:
                continue
            try:
                prob = float(p["probabilidade"])
                odd_minima = float(p["odd_minima"])
                odd_justa = float(p["odd_justa"])
                qualidade = int(p["qualidade"])
            except (KeyError, TypeError, ValueError):
                continue
            selecoes.append(
                {
                    "jogo": {
                        "id": p.get("event_id"),
                        "casa": p.get("casa") or "?",
                        "fora": p.get("fora") or "?",
                        "liga": p.get("liga") or "Competição",
                        "timestamp": ts,
                    },
                    "mercado": p.get("mercado") or "Mercado desconhecido",
                    "probabilidade": prob,
                    "qualidade": qualidade,
                    "odd_justa": odd_justa,
                    "odd_minima": odd_minima,
                }
            )
        return selecoes

    def _executar_sync_valor(self):
        """Atualiza estado comercial/CLV sem tocar na odd inicial nem no modelo."""
        if not self.odds.configurada:
            return (
                "🔄 SYNC VALOR\n\n"
                "Fonte de odds não configurada. Nenhum snapshot foi alterado."
            )
        selecoes = self._selecoes_futuras_para_mercado()
        if not selecoes:
            return (
                "🔄 SYNC VALOR\n\n"
                "Não existem previsões futuras para sincronizar hoje."
            )
        atuais = AuditoriaOdds(self.odds).enriquecer(
            selecoes,
            fallback_individual_ausentes=True,
            max_fallback_individual=8,
        )
        resumo = self.previsoes.atualizar_estado_mercado(atuais)
        diagnosticos = Counter()
        detalhes_diag = []
        for s in atuais:
            if s.get("odd_real") is not None:
                continue
            motivo = str(s.get("_odds_diag") or "odd_nao_associada")
            diagnosticos[motivo] += 1
            jogo = s.get("jogo") or {}
            detalhes_diag.append(
                (
                    f"{jogo.get('casa') or '?'} vs {jogo.get('fora') or '?'}",
                    str(s.get("mercado") or "Mercado"),
                    motivo,
                )
            )

        estados = Counter(
            str(p.get("valor_estado") or "sem_estado")
            for p in self.previsoes.dados.get("previsoes", [])
            if p.get("data_jogo") == datetime.now(TZ_PORTUGAL).strftime("%Y-%m-%d")
            and p.get("estado") == "pendente"
            and isinstance(p.get("timestamp_jogo"), (int, float))
            and float(p.get("timestamp_jogo")) > datetime.now(TZ_PORTUGAL).timestamp()
        )
        linhas = [
            "🔄 SYNC VALOR — CAMADA COMERCIAL",
            f"• Odds atuais associadas: {resumo['alterados']}",
            f"• Novos valores confirmados: {resumo['confirmados_novos']}",
            f"• Picks que expiraram agora: {resumo['expirados_novos']}",
            f"• Closing lines capturadas: {resumo['fechos_capturados']}",
            "",
            f"🟢 Confirmados: {estados.get('confirmado', 0)}",
            f"⛔ Expirados: {estados.get('expirado', 0)}",
            f"🔴 Sem valor: {estados.get('sem_valor', 0)}",
            f"⚪ Sem odd: {estados.get('sem_odd', 0) + estados.get('sem_estado', 0)}",
        ]
        if diagnosticos:
            linhas.extend(["", "🔎 DIAGNÓSTICO DAS ODDS"])
            nomes = {
                "evento_nao_encontrado": "evento não encontrado na fonte",
                "evento_ambiguo": "evento ambíguo",
                "betano_sem_odds_no_evento": "Betano sem odds nesse fixture",
                "odds_evento_sem_resposta": "fixture sem resposta de odds",
                "linha_ou_selecao_nao_disponivel": "mercado/linha não disponível",
                "odds_payload_evento_divergente": "payload do evento divergente",
                "odd_nao_extraida": "odd não extraída",
                "odds_quota_esgotada": "quota esgotada",
                "fixture_omitido_no_lote": "evento omitido da resposta em lote",
                "mercado_nao_disponivel": "mercado não disponível na fonte",
                "horario_recuperacao_nao_validado": "hora do evento recuperado incompatível ou indisponível",
            }
            for motivo, total in diagnosticos.most_common():
                linhas.append(f"• {total}× {nomes.get(motivo, motivo)}")
            for jogo_nome, mercado, motivo in detalhes_diag[:8]:
                linhas.append(
                    f"  - {jogo_nome} | {mercado} → {nomes.get(motivo, motivo)}"
                )
        linhas.extend(
            [
                "",
                "🔒 Probabilidade, ranking, seleção e odd inicial congelada não foram alterados.",
                "ℹ️ Este comando consulta a fonte de odds e pode consumir quota.",
            ]
        )
        return "\n".join(linhas)

    def _executar_v13_robustez(self):
        """Leitura estatística da MESMA coorte fixa, sem recalcular seleções."""
        from v13_robustez_shadow import relatorio_robustez_v13
        return relatorio_robustez_v13(self.previsoes.metricas_v13_comercial())

    def _executar_v13_comercial(self):
        m = self.previsoes.metricas_v13_comercial()
        linhas = [
            "💼 V1.3 COMERCIAL — TOP5 + VALUE",
            "🔒 Teste prospetivo pré-registado • V1.2 e SEL1 inalteradas",
            "",
            "🧪 REGRA FIXA",
            f"• Início: snapshot #{m['inicio_snapshot']} (09/10/2026)",
            "• Apenas ranking #1–5",
            "• Entrada só quando a primeira odd confirmada ≥ odd mínima",
            "• Stake fixa: 1u",
            f"• Coorte fixa: primeiras {m['alvo']} entradas elegíveis",
            f"• Dias mínimos: {m['min_dias']}",
            f"• CLV mínimo para avaliação: {m['min_clv_amostras']}/{m['alvo']} fechos",
            "• Gate: ROI > 0% E CLV médio > 0%",
            "• Sem substituição, extensão oportunista ou promoção automática",
            "",
            "📊 PROGRESSO",
            f"• Top5 monitorizadas desde o início: {m['top5_monitorizadas']}",
            f"• Entradas VALUE confirmadas: {m['coorte_tamanho']}/{m['alvo']}",
            f"• Liquidadas: {m['liquidadas']} | Pendentes: {m['pendentes']}",
            f"• Dias representados na coorte: {m['dias']}/{m['min_dias']}",
        ]
        if m["liquidadas"]:
            sinal = "+" if m["lucro_unidades"] >= 0 else ""
            sinal_roi = "+" if m["roi"] is not None and m["roi"] >= 0 else ""
            linhas.extend(
                [
                    f"• ✅ {m['ganhos']} | ❌ {m['perdas']}",
                    f"• P/L: {sinal}{m['lucro_unidades']:.2f}u".replace(".", ","),
                    f"• ROI: {sinal_roi}{m['roi']*100:.1f}%".replace(".", ","),
                    f"• Drawdown máximo: {m['max_drawdown']:.2f}u".replace(".", ","),
                    f"• Maior sequência de perdas: {m['max_streak_perdas']}",
                ]
            )
        if m["clv_amostras"]:
            sinal_clv = "+" if m["clv_media"] is not None and m["clv_media"] >= 0 else ""
            linhas.extend(
                [
                    f"• CLV: {m['clv_amostras']}/{m['coorte_tamanho']} amostras",
                    f"• CLV médio: {sinal_clv}{m['clv_media']*100:.1f}%".replace(".", ","),
                    f"• CLV positivo: {m['clv_positivos']}/{m['clv_amostras']}",
                ]
            )
        else:
            linhas.append("• CLV: ainda sem fechos capturados")

        if m["estado"] == "RECOLHA":
            linhas.extend(
                [
                    "",
                    f"⏳ EM RECOLHA — faltam {m['alvo']-m['coorte_tamanho']} entradas VALUE Top5 para fechar a coorte.",
                    "🛡️ Métricas intermédias são apenas acompanhamento e não permitem decisão.",
                ]
            )
        elif m["estado"] == "AGUARDA_LIQUIDACAO":
            linhas.extend(
                [
                    "",
                    "⏳ COORTE FECHADA — aguardar liquidação das 50 entradas antes da decisão.",
                ]
            )
        else:
            regras = m["regras"]
            linhas.extend(
                [
                    "",
                    "🧭 GATE FINAL",
                    f"• 50 entradas fixas: {'✅' if regras['coorte_50'] else '❌'}",
                    f"• ≥20 dias: {'✅' if regras['dias_20'] else '❌'}",
                    f"• 50 liquidadas: {'✅' if regras['liquidacao_completa'] else '❌'}",
                    f"• ROI > 0%: {'✅' if regras['roi_positivo'] else '❌'}",
                    f"• CLV ≥40/50: {'✅' if regras['clv_cobertura'] else '❌'}",
                    f"• CLV médio > 0%: {'✅' if regras['clv_positivo'] else '❌'}",
                    (
                        "✅ PASSOU — pode ir a auditoria final; nunca é promovida automaticamente."
                        if m["estado"] == "PASSOU"
                        else "❌ NÃO PASSOU — não alterar nem prolongar esta coorte para procurar outro resultado."
                    ),
                ]
            )
        return "\n".join(linhas)

    def _executar_carteira_shadow(self):
        m = self.previsoes.metricas_carteira_valor()
        linhas = [
            "💼 CARTEIRA SHADOW — VALUE",
            "🧪 Pré-oficial: não altera a V1.2 nem a SEL1.",
            "Regra: 1u apenas quando a odd capturada atingiu a odd mínima.",
            "",
            f"Entradas elegíveis: {m['elegiveis']}",
            f"Liquidadas: {m['liquidadas']} | Pendentes: {m['pendentes']}",
        ]
        if not m["liquidadas"]:
            linhas.append("Ainda não há entradas liquidadas suficientes para ROI.")
            return "\n".join(linhas)
        sinal = "+" if m["lucro_unidades"] >= 0 else ""
        sinal_roi = "+" if m["roi"] is not None and m["roi"] >= 0 else ""
        linhas.extend(
            [
                f"✅ {m['ganhos']} | ❌ {m['perdas']}",
                f"Resultado: {sinal}{m['lucro_unidades']:.2f}u".replace(".", ","),
                f"ROI: {sinal_roi}{m['roi']*100:.1f}%".replace(".", ","),
                f"Drawdown máximo: {m['max_drawdown']:.2f}u".replace(".", ","),
                f"Maior sequência de perdas: {m['max_streak_perdas']}",
                "",
                "⚠️ É uma auditoria shadow; só passa a carteira oficial após validação pré-definida.",
                "📋 Usa /carteira_detalhe para auditar cada entrada (sem gastar quota).",
            ]
        )
        return "\n".join(linhas)

    def _executar_carteira_detalhe(self, argumentos=""):
        """Livro de entradas VALUE, paginado, sem consultas externas nem mutações."""
        argumentos = str(argumentos or "").strip()
        if argumentos:
            partes = argumentos.split()
            if len(partes) != 1:
                return "Formato: /carteira_detalhe [PÁGINA]. Exemplo: /carteira_detalhe 2"
            try:
                pagina = int(partes[0])
            except ValueError:
                return "Formato: /carteira_detalhe [PÁGINA]. Exemplo: /carteira_detalhe 2"
        else:
            pagina = 1
        if pagina < 1:
            return "A página tem de ser 1 ou superior. Exemplo: /carteira_detalhe 1"

        entradas = self.previsoes.entradas_carteira_valor()
        if not entradas:
            return "📋 CARTEIRA VALUE — DETALHE\n\nAinda não existem entradas elegíveis."
        tamanho = 8
        paginas = (len(entradas) + tamanho - 1) // tamanho
        if pagina > paginas:
            return f"Só existem {paginas} página(s). Usa /carteira_detalhe {paginas}."

        linhas = [
            "📋 CARTEIRA VALUE — DETALHE",
            f"Entradas: {len(entradas)} | Página {pagina}/{paginas}",
            "🔒 Apenas leitura • odds congeladas preservadas",
            "",
        ]
        for item in entradas[(pagina - 1) * tamanho:pagina * tamanho]:
            data = item["data_jogo"]
            data_legivel = f"{data[8:10]}/{data[5:7]}" if len(data) == 10 else (data or "?")
            rank = item["ranking_modelo"]
            rank_txt = f"#{rank}" if rank not in (None, "") else "—"
            fecho = item["odd_fecho"]
            minima = item["odd_minima"]
            linhas.append(
                f"⚽ {data_legivel} — {item['casa']} vs {item['fora']}"
            )
            linhas.append(f"  {item['mercado']} | Ranking {rank_txt}")
            texto_odds = f"  Entrada {item['odd_entrada']:.2f}"
            if minima is not None:
                texto_odds += f" | Mín {minima:.2f}"
            texto_odds += f" | Fecho {fecho:.2f}" if fecho is not None else " | Fecho —"
            linhas.append(texto_odds.replace(".", ","))
            resultado = item["resultado_binario"]
            if resultado == 1:
                estado = "✅ GANHOU"
            elif resultado == 0:
                estado = "❌ PERDEU"
            else:
                estado = "⏳ PENDENTE"
            pnl = item["lucro_unidades"]
            texto_final = f"  {estado}"
            if pnl is not None:
                texto_final += f" | P/L {pnl:+.2f}u"
            clv = item["clv"]
            texto_final += f" | CLV {clv*100:+.1f}%" if clv is not None else " | CLV sem fecho"
            linhas.append(texto_final.replace(".", ","))
            tardio = item.get("odd_fecho_tardio")
            if tardio is not None:
                clv_tardio = item["odd_entrada"] / tardio - 1
                linhas.append(
                    (f"  Diagnóstico T-10m {tardio:.2f} | CLV tardio {clv_tardio*100:+.1f}%").replace(".", ",")
                )
            linhas.append("")

        linhas.append("ℹ️ CLV usa a odd efetivamente capturada perto do início; sem fecho não há CLV.")
        if pagina < paginas:
            linhas.append(f"➡️ Página seguinte: /carteira_detalhe {pagina+1}")
        return "\n".join(linhas)

    def _executar_clv(self):
        m = self.previsoes.metricas_clv()
        tardio = self.previsoes.metricas_clv_tardio()
        linhas = [
            "📉 CLV — CLOSING LINE VALUE",
            "Entrada = primeira odd com valor confirmado; fecho = odd capturada nos 30 min anteriores ao jogo.",
            "",
            f"Amostras com entrada + fecho: {m['total']}",
        ]
        if not m["total"]:
            linhas.extend(
                [
                    "Ainda não existem closing lines suficientes.",
                    "A captura automática tenta recolher a odd de fecho nos últimos 30 minutos antes do jogo.",
                    "O /sync_valor fica apenas como opção manual de auditoria.",
                ]
            )
            return "\n".join(linhas)
        sinal = "+" if m["media"] >= 0 else ""
        linhas.extend(
            [
                f"CLV médio: {sinal}{m['media']*100:.1f}%".replace(".", ","),
                f"CLV positivo: {m['positivos']}/{m['total']} ({m['positivos']/m['total']*100:.1f}%)".replace(".", ","),
                "",
                "ℹ️ CLV positivo significa que a odd de entrada foi melhor que a odd capturada perto do fecho.",
            ]
        )
        amostras = [
            p for p in self.previsoes.entradas_carteira_valor()
            if p["clv"] is not None
        ]
        if amostras:
            linhas.extend(["", "📋 FECHOS INDIVIDUAIS (mais recentes)"])
            for p in amostras[:6]:
                data = p["data_jogo"]
                data_legivel = f"{data[8:10]}/{data[5:7]}" if len(data) == 10 else (data or "?")
                linhas.append(
                    f"• {data_legivel} {p['casa']} vs {p['fora']} | {p['mercado']}"
                )
                linhas.append(
                    (f"  {p['odd_entrada']:.2f} → {p['odd_fecho']:.2f}"
                     f" | CLV {p['clv']*100:+.1f}%").replace(".", ",")
                )
            if len(amostras) > 6:
                linhas.append(f"• Mais {len(amostras)-6} amostra(s): ver /carteira_detalhe.")
        linhas.extend(["", "🧪 CLV T-10m — DIAGNÓSTICO SEPARADO", f"Amostras: {tardio['total']}"])
        if tardio["total"]:
            sinal_tardio = "+" if tardio["media"] >= 0 else ""
            linhas.append(f"CLV tardio médio: {sinal_tardio}{tardio['media']*100:.1f}%".replace(".", ","))
            linhas.append(f"CLV tardio positivo: {tardio['positivos']}/{tardio['total']}")
        linhas.append("ℹ️ A cotação T-10m não substitui o fecho original nem entra no gate V1.3.")
        linhas.append("📋 Todas as entradas VALUE: /carteira_detalhe")
        return "\n".join(linhas)

    def _executar_integridade(self):
        m = self.previsoes.verificar_integridade()
        estado = "✅ SEM DIVERGÊNCIAS" if m["divergentes"] == 0 else "🚨 DIVERGÊNCIA DETETADA"
        return "\n".join(
            [
                "🛡️ INTEGRIDADE DOS SNAPSHOTS",
                f"Estado: {estado}",
                f"Total histórico: {m['total']}",
                f"Selados por hash: {m['protegidos']}",
                f"Hashes válidos: {m['validos']}",
                f"Divergentes: {m['divergentes']}",
                f"Legados sem hash: {m['legados_sem_hash']}",
                "",
                "ℹ️ Apenas snapshots criados após esta função são selados; históricos anteriores não são retro-selados.",
            ]
        )

    @staticmethod
    def _formatar_instante_quota(valor):
        if not valor:
            return "não indicado pela API"
        try:
            dt = datetime.fromisoformat(str(valor).replace("Z", "+00:00"))
            if dt.tzinfo is not None:
                dt = dt.astimezone(TZ_PORTUGAL)
            return dt.strftime("%d/%m/%Y %H:%M")
        except (TypeError, ValueError):
            return str(valor)

    def _executar_estudo_jogo(self, argumentos=""):
        """Relatório offline normal; 'N forma' consulta até 2 rotas ESPN."""
        from estudo_jogo_shadow import gerar_estudo_jogo
        agora = datetime.now(TZ_PORTUGAL)
        previsoes = self.previsoes.dados.get("previsoes", [])
        partes = str(argumentos or "").strip().split()
        if len(partes) == 2 and partes[1].lower() in {"forma", "completo"}:
            ranking_str = partes[0]
            if not ranking_str.isascii() or not ranking_str.isdecimal():
                return "Formato: /estudo_jogo 1 forma ou /estudo_jogo 1 completo."
            ranking = int(ranking_str)
            hoje = agora.strftime("%Y-%m-%d")
            correspondentes = [
                p for p in previsoes
                if isinstance(p, dict)
                and p.get("data_jogo") == hoje
                and str(p.get("modelo_versao") or "") == "V1.2"
                and p.get("ranking_modelo") == ranking
            ]
            if len(correspondentes) != 1:
                return "⚪ Ranking inexistente ou ambíguo. Consulta /estudo_jogo."
            if partes[1].lower() == "forma":
                from estudo_forma_espn import contexto_espn
                return contexto_espn(correspondentes[0])
            from estudo_completo_shadow import gerar_estudo_completo
            return gerar_estudo_completo(correspondentes[0], ranking, agora=agora)

        return gerar_estudo_jogo(previsoes, argumentos, agora=agora)

    def _executar_odds_falhas(self, argumentos=""):
        """Painel local por ranking; não acede a OddsPapi nem modifica dados."""
        from odds_falhas_shadow import gerar_painel_falhas
        path = getattr(self.previsoes, "path", None)
        rastreio = Path(path).with_name("odds_rastreio.jsonl") if path else None
        return gerar_painel_falhas(
            self.previsoes.dados.get("previsoes", []),
            rastreio, argumento=argumentos, agora=datetime.now(TZ_PORTUGAL),
        )

    def _executar_odds_mercados(self, argumentos=""):
        """Diagnóstico OWNER por ranking: apenas um fixture e metadados."""
        from odds_mercados_shadow import diagnosticar_mercado
        arg = str(argumentos or "").strip()
        if not arg.isascii() or not arg.isdecimal() or not 1 <= len(arg) <= 2 or not 1 <= int(arg) <= 20:
            return "Formato: /odds_mercados 1 (ranking de hoje, 1–20; OWNER)."
        dia = datetime.now(TZ_PORTUGAL).date().isoformat()
        chave = (dia, int(arg))
        cache = getattr(self, "_diagnosticos_mercados_cache", None)
        if not isinstance(cache, dict):
            cache = {}
            self._diagnosticos_mercados_cache = cache
        if chave in cache:
            return "♻️ Resultado da primeira consulta neste processo; zero pedidos adicionais.\n\n" + cache[chave]
        try:
            resposta = diagnosticar_mercado(
                self.previsoes.dados.get("previsoes", []),
                self.odds,
                arg,
                self._quota_permite_captura,
                agora=datetime.now(TZ_PORTUGAL),
            )
        except (requests.RequestException, RuntimeError, OSError, ValueError,
                TypeError, KeyError, ArithmeticError):
            resposta = (
                "⚠️ Diagnóstico de mercados indisponível. Nenhum snapshot, "
                "odds congelada ou decisão comercial foi modificado."
            )
        # Guardar inclusive falhas para impedir repetição involuntária da API.
        cache[chave] = resposta
        return resposta

    def _executar_odds_confronto(self, argumentos=""):
        """Consulta OWNER por fixture anunciado na Betano; apenas diagnostico."""
        from odds_confronto_betano import confrontar_betano
        arg = str(argumentos or "").strip()
        cache = getattr(self, "_odds_confronto_cache", None)
        if not isinstance(cache, dict):
            cache = {}
            self._odds_confronto_cache = cache
        if arg in cache:
            return "♻️ Resultado em cache — zero pedidos adicionais.\n\n" + cache[arg]
        try:
            resposta = confrontar_betano(
                self.odds, arg, self._quota_permite_captura,
                agora=datetime.now(TZ_PORTUGAL),
            )
        except (requests.RequestException, OSError, RuntimeError, ValueError,
                TypeError, KeyError, ArithmeticError) as exc:
            from odds_betano import OddsBetano
            resposta = (
                "⚠️ Confronto OddsPapi indisponivel: "
                + OddsBetano._motivo_excecao(exc)
                + ". Sem alterar previsoes, odds ou CLV."
            )
        # Guardar inclusive falhas, para nao voltar a gastar quota por repeticao.
        cache[arg] = resposta
        return resposta

    def _executar_mercado_ref_diag(self, argumentos=""):
        """Diagnostico de snapshots locais, sem HTTP nem mutacoes."""
        from mercado_ref_diagnostico import diagnosticar_snapshot_mercado
        dados = getattr(getattr(self, "previsoes", None), "dados", None)
        snapshots = dados.get("previsoes", []) if isinstance(dados, dict) else []
        return diagnosticar_snapshot_mercado(argumentos, snapshots)

    def _executar_mercado_ref(self, argumentos=""):
        """Comparador apenas OWNER. Zero efeito sobre registos e picks Premium."""
        from odds_referencia_shadow import comparar_odds_referencia
        arg = str(argumentos or "").strip()
        cache = getattr(self, "_mercado_ref_cache", None)
        if not isinstance(cache, dict):
            cache = {}
            self._mercado_ref_cache = cache
        if arg in cache:
            return "♻️ Mercado em cache — zero chamadas externas.\n\n" + cache[arg]
        if any("Creditos consumidos na chamada:" in txt for txt in cache.values()):
            return "⛔ Limite de uma comparacao de odds por processo; sem novo gasto."
        if len(cache) >= 4:
            return "⛔ Limite de quatro tentativas manuais por processo; zero chamadas."
        store = getattr(self, "previsoes", None)
        dados = getattr(store, "dados", None)
        snapshots = dados.get("previsoes", []) if isinstance(dados, dict) else []
        resposta = comparar_odds_referencia(arg, snapshots=snapshots)
        cache[arg] = resposta
        return resposta

    def _executar_fonte_alt(self, argumentos=""):
        """Teste manual separado da fonte produtiva e de VALUE/CLV."""
        from odds_alternativa_shadow import testar_fonte_alternativa
        arg = str(argumentos or "").strip()
        cache = getattr(self, "_fonte_alt_cache", None)
        if not isinstance(cache, dict):
            cache = {}
            self._fonte_alt_cache = cache
        if arg == "auto_estado":
            from shadow_auto_collector import estado
            return estado()
        if arg == "historico":
            from shadow_coverage_store import historico_cobertura
            return historico_cobertura()
        if arg == "cobertura":
            # Apenas diagnostico da cache em memoria; sem HTTP, nem mutacoes.
            linhas = [(k, v) for k, v in cache.items() if k.startswith("linhas ")]
            validas = [v for _, v in linhas if "🎯 LINHAS EXATAS" in v]
            mercados = ("Under 2.5", "Over 2.5", "Under 3.5", "Over 3.5")
            resumo = [
                "📊 COBERTURA THE ODDS API — SHADOW (CACHE LOCAL)",
                f"• Consultas de linhas na cache: {len(linhas)}",
                f"• Jogos com resposta de linhas: {len(validas)}",
            ]
            for mercado in mercados:
                import re
                contagens = [
                    int(m.group(1)) for v in validas
                    if (m := re.search(r"(?m)^• " + re.escape(mercado)
                                      + r": (\d+) casas$", v))
                ]
                resumo.append(f"• {mercado}: {sum(n > 0 for n in contagens)}/{len(validas)} jogos com cotacoes")
            resumo.extend([
                "ℹ️ Apenas testes manuais deste processo; reinicios apagam a cache.",
                "🔒 Zero pedidos externos, zero creditos, sem alterar picks/CLV.",
            ])
            return "\n".join(resumo)
        if arg in cache:
            return "♻️ Fonte alternativa em cache — zero novos pedidos.\n\n" + cache[arg]
        # Consultas pagas SHADOW: no maximo UMA por processo, incluindo
        # linhas e mercados. Impede gastos repetidos durante diagnosticos.
        def _paga(comando):
            return comando.startswith(("odds ", "linhas ", "mercados "))
        if _paga(arg) and any(_paga(k) for k in cache):
            return "⛔ Limite de um teste pago SHADOW por processo. Zero pedidos."
        # Catalogo e eventos nao descontam creditos; evitar chamadas repetidas.
        if len(cache) >= 8:
            return "⛔ Limite de testes manuais neste processo. Zero pedidos."
        resposta = testar_fonte_alternativa(arg)
        cache[arg] = resposta
        if arg.startswith("linhas ") and "🎯 LINHAS EXATAS" in resposta:
            try:
                from shadow_coverage_store import registar_linhas
                registar_linhas(arg, resposta)
            except Exception:
                # Falha no registo nao pode afetar o comando nem o bot.
                pass
        return resposta

    def _executar_odds_payload_audit(self, argumentos=""):
        """Diagnostico manual do /odds bruto; sem guardar ou divulgar precos."""
        from odds_payload_audit import auditar_payload_bruto
        arg = str(argumentos or "").strip()
        cache = getattr(self, "_odds_payload_audit_cache", None)
        if not isinstance(cache, dict):
            cache = {}
            self._odds_payload_audit_cache = cache
        if arg in cache:
            return "♻️ Auditoria em cache — zero novos pedidos.\n\n" + cache[arg]
        if len(cache) >= 2:
            return "⛔ Limite local de 2 fixtures distintos por processo; sem consulta."
        try:
            resposta = auditar_payload_bruto(self.odds, arg, self._quota_permite_captura)
        except (requests.RequestException, RuntimeError, OSError, ValueError,
                TypeError, KeyError, ArithmeticError) as exc:
            from odds_betano import OddsBetano
            resposta = (
                "⚠️ Auditoria de payload indisponivel: "
                + OddsBetano._motivo_excecao(exc)
                + ". Sem alterar registos."
            )
        cache[arg] = resposta
        return resposta

    def _executar_odds_nomes(self, argumentos=""):
        """Diagnóstico de catálogo OWNER, uma consulta por ranking/dia/processo."""
        from odds_nomes_shadow import diagnosticar_nomes
        arg = str(argumentos or "").strip()
        partes = arg.split()
        formato = "Formato: /odds_nomes 3 ou /odds_nomes 2026-10-16 3 (OWNER)."
        if not arg.isascii() or len(partes) not in (1, 2):
            return formato
        dia = datetime.now(TZ_PORTUGAL).strftime("%Y-%m-%d")
        if len(partes) == 2:
            try:
                dia = datetime.strptime(partes[0], "%Y-%m-%d").date().isoformat()
            except ValueError:
                return formato
            if dia != partes[0]:
                return formato
        ranking_txt = partes[-1]
        if not ranking_txt.isdecimal() or not 1 <= len(ranking_txt) <= 3 or int(ranking_txt) < 1:
            return formato
        chave = (dia, int(ranking_txt))
        cache = getattr(self, "_nomes_odds_cache", None)
        if not isinstance(cache, dict):
            cache = {}
            self._nomes_odds_cache = cache
        if chave in cache:
            return "♻️ Resultado em cache — zero pedidos adicionais.\n\n" + cache[chave]
        try:
            resposta = diagnosticar_nomes(
                self.previsoes.dados.get("previsoes", []),
                self.odds, arg, self._quota_permite_captura,
                agora=datetime.now(TZ_PORTUGAL),
            )
        except (requests.RequestException, RuntimeError, OSError, ValueError,
                TypeError, KeyError, ArithmeticError):
            resposta = (
                "⚠️ Diagnóstico de nomes indisponível. "
                "Nenhuma odd consultada nem snapshot ou modelo alterado."
            )
        cache[chave] = resposta
        return resposta

    def _executar_odds_investigar(self, argumentos=""):
        """Pesquisa explícita OWNER com no máximo uma query dirigida por ranking/dia."""
        from odds_investigacao_dirigida import investigar_fixture_por_equipa
        arg = str(argumentos or "").strip()
        if not arg.isascii() or not arg.isdecimal() or not 1 <= len(arg) <= 3:
            return "Formato: /odds_investigar 3 (ranking de hoje; OWNER)."
        dia = datetime.now(TZ_PORTUGAL).strftime("%Y-%m-%d")
        chave = (dia, int(arg))
        cache = getattr(self, "_investigacoes_dirigidas_cache", None)
        if not isinstance(cache, dict):
            cache = {}
            self._investigacoes_dirigidas_cache = cache
        if chave in cache:
            return (
                "♻️ Relatório da primeira consulta deste processo (sem novos pedidos).\n\n"
                + cache[chave]
            )
        # Guardar resultado, inclusive erros, para nunca desencadear repetições
        # involuntárias por reenvio do mesmo comando.
        try:
            resposta = investigar_fixture_por_equipa(
                self.previsoes.dados.get("previsoes", []),
                self.odds, arg, self._quota_permite_captura,
                agora=datetime.now(TZ_PORTUGAL),
            )
        except (requests.RequestException, RuntimeError, OSError, ValueError,
                TypeError, KeyError, ArithmeticError):
            resposta = (
                "⚠️ Pesquisa dirigida temporariamente indisponível. "
                "Sem odds consultadas, sem alteração ao modelo ou snapshots."
            )
        cache[chave] = resposta
        return resposta

    def _executar_odds_cobertura(self):
        """Relatorio offline; nunca consulta OddsPapi nem modifica previsoes."""
        from odds_cobertura import ObservatorioCobertura
        caminho = getattr(self.previsoes, "path", None)
        if caminho is None:
            return "🧭 COBERTURA ODDS — historico local indisponivel."
        destino = Path(caminho).with_name("odds_cobertura.json")
        return ObservatorioCobertura(destino).relatorio(
            snapshots=self.previsoes.dados.get("previsoes", [])
        )

    @staticmethod
    def _diagnostico_erro_conta_odds(exc):
        """So devolve classe/codigo HTTP. Nunca serializar excecao ou URL com apiKey."""
        from odds_betano import OddsBetano
        codigo = OddsBetano._motivo_excecao(exc)
        if codigo == "odds_http_401":
            detalhe = "A API recusou a autenticacao. Confirmar chave no painel da OddsPapi."
        elif codigo == "odds_http_403":
            detalhe = "Acesso proibido pelo fornecedor. Confirmar conta e permissoes na OddsPapi."
        elif codigo in {"odds_http_429", "odds_rate_limit_429"}:
            detalhe = "Limite temporario de pedidos. Evitar repeticoes manuais."
        elif codigo == "odds_quota_esgotada":
            detalhe = "O fornecedor declarou quota esgotada. Consultar a subscricao."
        elif codigo in {"odds_timeout", "odds_ligacao_indisponivel", "odds_rede_indisponivel"}:
            detalhe = "Falha de comunicacao com a API. Pode ser temporaria."
        elif codigo.startswith("odds_http_5"):
            detalhe = "Erro do servidor da OddsPapi. Tentar novamente mais tarde."
        elif codigo == "odds_resposta_invalida":
            detalhe = "Resposta inesperada do fornecedor."
        else:
            detalhe = "Causa nao determinada; consultar logs tecnicos do Railway."
        return (
            "📡 ODDS STATUS — DIAGNOSTICO DE FALHA\n"
            f"Codigo seguro: {codigo}\n"
            f"Interpretacao: {detalhe}\n"
            "🔒 Nenhuma chave ou resposta privada foi exposta.\n"
            "🛡️ Capturas automaticas suspensas enquanto a quota nao for verificavel.\n"
            "ℹ️ /account nao consome pedidos mensais de odds."
        )

    def _executar_odds_status(self):
        """Mostra uso da quota sem consumir a quota mensal do OddsPapi."""
        if not self.odds.configurada:
            return (
                "📡 ODDS STATUS\n\n"
                "Fonte de odds não configurada."
            )
        status_fn = getattr(self.odds, "status_conta", None)
        if not callable(status_fn):
            return (
                "📡 ODDS STATUS\n\n"
                f"Fonte: {self.odds.nome_fonte}\n"
                "Esta fonte não disponibiliza diagnóstico de quota."
            )

        dados = status_fn()
        if not isinstance(dados, dict):
            return (
                "📡 ODDS STATUS\n\n"
                "Não foi possível obter o estado da quota."
            )

        usados = int(dados.get("request_count") or 0)
        limite = int(dados.get("request_limit") or 0)
        restante = dados.get("remaining")
        restante = int(restante) if isinstance(restante, (int, float)) else None
        percentagem = ((usados / limite) * 100.0) if limite > 0 else 0.0

        if limite > 0 and restante == 0:
            estado = "🔴 QUOTA ESGOTADA"
        elif limite > 0 and percentagem >= 80:
            estado = "🟠 QUOTA BAIXA"
        else:
            estado = "🟢 QUOTA DISPONÍVEL"

        linhas = [
            "📡 ODDS STATUS",
            f"Fonte: {self.odds.nome_fonte}",
            f"Estado: {estado}",
            f"Pedidos usados: {usados}/{limite}" if limite > 0 else f"Pedidos usados: {usados}",
        ]
        if restante is not None:
            linhas.append(f"Restantes: {restante}")
        if limite > 0:
            linhas.append(f"Utilização: {percentagem:.1f}%".replace(".", ","))
        linhas.extend(
            [
                f"Último pedido: {self._formatar_instante_quota(dados.get('last_request'))}",
                f"Fim/renovação indicada: {self._formatar_instante_quota(dados.get('valid_until'))}",
                "",
                "ℹ️ Consultar este estado não desconta pedidos da quota mensal.",
            ]
        )
        return "\n".join(linhas)

    def _executar_lab_export(self):
        if not self.research_lab.configurado:
            return (
                "🧪 RESEARCH LAB\n\n"
                "⚪ Ainda não está configurado no Railway. "
                "A produção não foi alterada."
            )
        resposta = self.research_lab.exportar(
            self.previsoes.dados.get("previsoes", [])
        )
        total = int(resposta.get("records") or 0)
        digest = str(resposta.get("sha256") or "")
        estado = "✅ ACEITE" if resposta.get("accepted") else "⚠️ NÃO CONFIRMADO"
        return "\n".join(
            [
                "🧪 RESEARCH LAB — EXPORT",
                f"Estado: {estado}",
                f"Snapshots enviados: {total}",
                f"Dataset: {digest[:16] or '—'}",
                "Análise: agendada em shadow",
                "",
                "🔒 Só foram enviados campos desportivos/modelo.",
                "🛡️ V1.2, SEL1, V1.3 comercial e snapshots de produção não foram alterados.",
            ]
        )

    def _executar_lab_status(self):
        if not self.research_lab.configurado:
            return (
                "🧪 RESEARCH LAB\n\n"
                "⚪ Ainda não está configurado no Railway."
            )
        dados = self.research_lab.status()
        dataset = dados.get("dataset") if isinstance(dados.get("dataset"), dict) else {}
        report = dados.get("report") if isinstance(dados.get("report"), dict) else None
        linhas = [
            "🧠 RESEARCH LAB — CHAMPION vs CHALLENGERS",
            "🔒 Totalmente shadow • sem promoção automática",
            "",
            f"Dataset: {int(dataset.get('records') or 0)} snapshots",
            f"Execução em curso: {'sim' if dados.get('analysis_running') else 'não'}",
        ]
        if not report:
            linhas.extend(["", "⏳ Ainda não existe relatório concluído."])
            return "\n".join(linhas)

        coorte_relatorio = (report.get("dataset") or {}).get("coorte")
        if coorte_relatorio == "V1.2_exclusiva":
            excluidas = int((report.get("dataset") or {}).get("versoes_anteriores_excluidas") or 0)
            linhas.extend([
                f"Coorte Research: V1.2 exclusiva | versões anteriores excluídas: {excluidas}",
                "⚠️ Resultados deste Lab não são diretamente comparáveis aos relatórios multiversão anteriores.",
            ])
        else:
            linhas.append("⚠️ Relatório multiversão antigo: executa /lab_export para recalcular só V1.2.")

        champion = report.get("champion") or {}
        total = champion.get("total") or {}
        top5 = champion.get("top5") or {}
        linhas.extend(
            [
                "",
                "🏆 CHAMPION — V1.2",
                (
                    f"• Total: n={int(total.get('n') or 0)} | "
                    f"Brier {float(total['brier']):.4f} | "
                    f"Gap {float(total['gap_pp']):+.1f}pp"
                ).replace(".", ",")
                if total.get("brier") is not None
                else "• Sem amostra suficiente",
                (
                    f"• Top5: n={int(top5.get('n') or 0)} | "
                    f"Brier {float(top5['brier']):.4f} | "
                    f"Gap {float(top5['gap_pp']):+.1f}pp"
                ).replace(".", ",")
                if top5.get("brier") is not None
                else "• Top5 sem amostra suficiente",
                "",
                "🧪 CHALLENGERS WALK-FORWARD",
            ]
        )
        challengers = report.get("challengers") or {}
        for nome, item in challengers.items():
            if not isinstance(item, dict):
                continue
            estado = str(item.get("estado") or "?")
            n = int(item.get("oos_n") or 0)
            ch = item.get("challenger") or {}
            delta = item.get("delta_brier")
            if ch.get("brier") is None:
                linhas.append(f"• {nome}: {estado} | OOS n={n}")
                continue
            delta_txt = f"{float(delta):+.4f}" if delta is not None else "—"
            linhas.append(
                (
                    f"• {nome}: {estado} | OOS n={n} | "
                    f"Brier {float(ch['brier']):.4f} | Δ {delta_txt} | "
                    f"Gap {float(ch['gap_pp']):+.1f}pp"
                ).replace(".", ",")
            )

        drift = report.get("drift") or {}
        linhas.extend(
            [
                "",
                f"📡 Drift: {str(drift.get('estado') or '—')}",
            ]
        )
        mlflow = report.get("mlflow") or {}
        if mlflow.get("logged"):
            linhas.append(f"🧬 MLflow run: {str(mlflow.get('run_id') or '')[:12]}")
        elif mlflow.get("error"):
            linhas.append("⚠️ MLflow não registou esta execução; relatório local preservado.")
        linhas.extend(
            [
                "",
                "🛡️ Um challenger nunca entra em produção automaticamente.",
                "Qualquer vencedor terá de passar um teste prospetivo pré-registado.",
            ]
        )
        return "\n".join(linhas)

    @staticmethod
    def _lab_drift_icone(estado):
        return {
            "ALTO": "🔴",
            "MODERADO": "🟠",
            "ESTAVEL": "🟢",
            "AMOSTRA_INSUFICIENTE": "⚪",
        }.get(str(estado or ""), "⚪")

    def _executar_lab_drift(self):
        if not self.research_lab.configurado:
            return "🧪 RESEARCH LAB\n\n⚪ Ainda não está configurado no Railway."
        dados = self.research_lab.status()
        report = dados.get("report") if isinstance(dados.get("report"), dict) else None
        if not report:
            return "📡 RESEARCH LAB — DRIFT\n\n⏳ Ainda não existe relatório concluído."

        drift = report.get("drift") if isinstance(report.get("drift"), dict) else {}
        estado = str(drift.get("estado") or "AMOSTRA_INSUFICIENTE")
        base = drift.get("base") if isinstance(drift.get("base"), dict) else {}
        recente = drift.get("recente") if isinstance(drift.get("recente"), dict) else {}
        linhas = [
            "📡 RESEARCH LAB — DRIFT DETALHADO",
            "🔒 Diagnóstico shadow • não altera o modelo",
            "",
            f"Estado: {self._lab_drift_icone(estado)} {estado}",
            f"Amostra com telemetria: {int(drift.get('n') or 0)}",
        ]
        if base or recente:
            linhas.extend(
                [
                    (
                        f"Base: n={int(base.get('n') or 0)} | "
                        f"snapshots #{base.get('snapshot_min') or '—'}–#{base.get('snapshot_max') or '—'}"
                    ),
                    (
                        f"Recente: n={int(recente.get('n') or 0)} | "
                        f"snapshots #{recente.get('snapshot_min') or '—'}–#{recente.get('snapshot_max') or '—'}"
                    ),
                ]
            )

        labels = {
            "probabilidade": "Probabilidade calibrada",
            "probabilidade_bruta": "Probabilidade bruta",
            "lambda_total": "Lambda total",
            "lambda_diff": "Diferença de lambda",
            "ppg_diff": "Diferença PPG",
            "margem_limite": "Margem sobre threshold",
            "amostra_local_min": "Amostra local mínima",
            "media_liga_total": "Média de golos da liga",
        }
        detalhes = drift.get("numeric_details") if isinstance(drift.get("numeric_details"), dict) else {}
        if detalhes:
            linhas.extend(["", "🔬 VARIÁVEIS NUMÉRICAS — PSI"])
            ordenados = sorted(
                detalhes.items(),
                key=lambda kv: float((kv[1] or {}).get("psi") or 0.0),
                reverse=True,
            )
            for nome, item in ordenados:
                if not isinstance(item, dict) or item.get("psi") is None:
                    continue
                psi = float(item["psi"])
                est = str(item.get("estado") or "")
                b = item.get("base_media")
                r = item.get("recente_media")
                if b is None or r is None:
                    media = ""
                else:
                    media = f" | média {float(b):.3f}→{float(r):.3f}"
                linhas.append(
                    (
                        f"• {self._lab_drift_icone(est)} {labels.get(nome, nome)}: "
                        f"PSI {psi:.3f}{media}"
                    ).replace(".", ",")
                )

        categorico = drift.get("categorical") if isinstance(drift.get("categorical"), dict) else {}
        if categorico:
            linhas.extend(["", "🧩 COMPOSIÇÃO — DISTÂNCIA TOTAL"])
            cat_labels = {"mercado": "Mercados", "liga": "Ligas"}
            for nome, item in categorico.items():
                if not isinstance(item, dict) or item.get("tv_distance") is None:
                    continue
                tv = float(item["tv_distance"])
                est = str(item.get("estado") or "")
                linhas.append(
                    (
                        f"• {self._lab_drift_icone(est)} {cat_labels.get(nome, nome)}: "
                        f"{tv:.3f}"
                    ).replace(".", ",")
                )
                for mudanca in (item.get("top_mudancas") or [])[:3]:
                    if not isinstance(mudanca, dict):
                        continue
                    categoria = str(mudanca.get("categoria") or "?")
                    base_pct = f"{float(mudanca.get('base_pct') or 0):.1f}".replace(".", ",")
                    recente_pct = f"{float(mudanca.get('recente_pct') or 0):.1f}".replace(".", ",")
                    delta_pp = f"{float(mudanca.get('delta_pp') or 0):+.1f}".replace(".", ",")
                    linhas.append(
                        f"   ↳ {categoria}: {base_pct}%→{recente_pct}% ({delta_pp}pp)"
                    )

        linhas.extend(
            [
                "",
                "ℹ️ PSI/distância <0,10 = estável; 0,10–0,25 = moderado; ≥0,25 = alto.",
                "⚠️ Drift não significa automaticamente que o modelo piorou; indica mudança na distribuição dos dados.",
            ]
        )
        return "\n".join(linhas)

    def _executar_lab_drift_segmentado(self):
        """Só apresenta relatório já calculado pelo Research Lab; não reanalisa picks."""
        if not self.research_lab.configurado:
            return "🧪 RESEARCH LAB\n\n⚪ Ainda não está configurado no Railway."
        dados = self.research_lab.status()
        report = dados.get("report") if isinstance(dados.get("report"), dict) else {}
        rel = report.get("drift_segmentado") if isinstance(report.get("drift_segmentado"), dict) else None
        if not rel:
            return (
                "🧩 RESEARCH LAB — DRIFT SEGMENTADO\n\n"
                "Ainda não há relatório desta versão. Executa /lab_export e confirma /lab_status."
            )
        if rel.get("estado") != "DESCRITIVO":
            return (
                "🧩 RESEARCH LAB — DRIFT SEGMENTADO\n\n"
                "⚪ Amostra insuficiente ou campos em falta para comparar períodos."
            )

        base = rel["resumo"]["base"]
        recente = rel["resumo"]["recente"]
        boot = rel["resumo"]["bootstrap_brier"]
        fmt = lambda v, n=4: f"{float(v):+.{n}f}".replace(".", ",")
        linhas = [
            "🧩 RESEARCH LAB — DRIFT SEGMENTADO",
            "🔒 Apenas leitura • nenhuma promoção automática",
            f"Telemetria liquidada: n={int(rel['n'])}",
            f"Base: n={base['n']} | #{base['snapshot_min']}–#{base['snapshot_max']}",
            f"Recente: n={recente['n']} | #{recente['snapshot_min']}–#{recente['snapshot_max']}",
            "",
            "📊 CHAMPION — PERÍODOS (SEM AJUSTE)",
            (
                f"Brier {float(base['metricas']['brier']):.4f}→"
                f"{float(recente['metricas']['brier']):.4f} | "
                f"Δ {fmt(boot['delta_brier'])}"
            ).replace(".", ","),
            (
                f"Gap {float(base['metricas']['gap_pp']):+.1f}pp→"
                f"{float(recente['metricas']['gap_pp']):+.1f}pp"
            ).replace(".", ","),
        ]
        if boot.get("ci95_low") is not None and boot.get("ci95_high") is not None:
            linhas.append(
                f"IC95 bootstrap/dia: [{fmt(boot['ci95_low'])}, {fmt(boot['ci95_high'])}] "
                f"({boot['dias_base']} / {boot['dias_recente']} dias)"
            )
        else:
            linhas.append("⚪ Bootstrap inconclusivo: poucos dias ou previsões.")

        labels = {
            "por_mercado": "MERCADOS IGUAIS",
            "por_liga": "LIGAS IGUAIS",
            "por_liga_mercado": "MESMA LIGA + MERCADO",
        }
        feat_labels = {
            "media_liga_total": "Média golos liga",
            "lambda_total": "Lambda total",
            "probabilidade": "Probabilidade",
            "margem_limite": "Margem",
        }
        for chave, titulo in labels.items():
            bloco = rel.get(chave) or {}
            linhas.extend([
                "",
                f"🔬 {titulo}",
                (
                    f"Grupos válidos: {int(bloco.get('n_segmentos_elegiveis') or 0)} | "
                    f"Cobertura base {float(bloco.get('base_coberta_pct') or 0):.0f}% / "
                    f"recente {float(bloco.get('recente_coberta_pct') or 0):.0f}%"
                ),
            ])
            ajustado = bloco.get("brier_mix_base")
            if ajustado:
                linhas.append(f"Brier mix-base (suporte comum): Δ {fmt(ajustado['delta'])}")
            else:
                linhas.append("⚪ Sem segmentos com ≥8 previsões em ambos os períodos.")
            for item in (bloco.get("segmentos") or [])[:2]:
                linhas.append(
                    f"• {item['segmento']} (n={item['base_n']}→{item['recente_n']}) "
                    f"Δ Brier {fmt(item['brier_recente'] - item['brier_base'])}"
                )
                for feature in ("media_liga_total", "lambda_total", "probabilidade", "margem_limite"):
                    detalhe = (item.get("features") or {}).get(feature)
                    if detalhe:
                        linhas.append(f"   ↳ {feat_labels[feature]} Δ média {fmt(detalhe['delta_media'],3)}")
        linhas.extend([
            "",
            "⚠️ Estimativas descritivas, com grupos pequenos e cobertura parcial.",
            "⚠️ Mix-base não prova causalidade nem substitui validação prospetiva.",
            "🛡️ V1.2, SEL1 e /v13_comercial permanecem intactos.",
        ])
        return "\n".join(linhas)

    def _executar_lab_platt_prospectivo(self):
        """Leitura da experiência Platt congelada, sem recalcular previsões."""
        if not self.research_lab.configurado:
            return "🧪 PLATT PROSPETIVA\n\n⚪ Research Lab não configurado."
        dados = self.research_lab.status()
        p = dados.get("platt_prospectivo") if isinstance(
            dados.get("platt_prospectivo"), dict
        ) else {}
        estado = str(p.get("estado") or "NÃO_INICIADO")
        linhas = [
            "🧪 PLATT TOP5 — TESTE PROSPETIVO SHADOW",
            "🔒 Probabilidades congeladas antes dos jogos; V1.2 e V1.3 intactas",
            f"Estado: {estado}",
        ]
        if estado == "NÃO_INICIADO":
            linhas.extend([
                "⚪ Ainda não há calibrador congelado.",
                "ℹ️ Executa /lab_export para iniciar o protocolo com dados atuais.",
            ])
            return "\n".join(linhas)
        if estado == "AGUARDA_TREINO":
            linhas.extend([
                f"Histórico elegível: {p.get('treino_candidatos', 0)}/80",
                f"Dias de treino: {p.get('treino_dias', 0)}/10",
                "ℹ️ Aguarda amostra suficiente; nenhum prognóstico foi pré-registado.",
            ])
            return "\n".join(linhas)
        if estado == "INDISPONÍVEL":
            linhas.append("⚠️ Estado inacessível; não assumir que houve pré-registo.")
            return "\n".join(linhas)
        if estado not in {"AVALIAÇÃO_DESCRITIVA", "CHECKPOINT_ATINGIDO"}:
            linhas.append("⚠️ Estado desconhecido; sem inferências.")
            return "\n".join(linhas)
        linhas.extend([
            f"📅 Calibrador congelado: {p.get('congelado_em') or '—'}",
            f"📚 Treino histórico: {p.get('treino_n', '?')} previsões | "
            f"{p.get('treino_dias', '?')} dias",
            f"🔐 Digest treino: {p.get('treino_digest') or '—'}",
            "",
            f"🎯 Inscritas: {p.get('previsoes', 0)}/{p.get('alvo', 100)} | "
            f"Total armazenado: {p.get('inscritas_total', 0)}",
            f"✅ Liquidadas: {p.get('liquidadas', 0)} | "
            f"Dias inscritos: {p.get('dias', 0)}/20",
            f"⚠️ Inconsistências: {p.get('avisos', 0)}",
        ])
        if p.get("delta_brier") is not None:
            b1 = float(p["brier_champion"])
            b2 = float(p["brier_platt"])
            delta = float(p["delta_brier"])
            linhas.extend([
                "",
                "📊 MESMOS JOGOS FUTUROS CONGELADOS",
                f"Brier Champion {b1:.4f} → Platt {b2:.4f} | Δ {delta:+.4f}".replace(".", ","),
                f"Gap Champion {float(p['gap_champion_pp']):+.1f}pp → "
                f"Platt {float(p['gap_platt_pp']):+.1f}pp".replace(".", ","),
            ])
        if p.get("ic95_delta"):
            lim = p["ic95_delta"]
            linhas.append(
                f"IC95 bootstrap/dia Δ Brier: [{float(lim[0]):+.4f}, "
                f"{float(lim[1]):+.4f}]".replace(".", ",")
            )
            linhas.append("Checkpoint shadow: " + str(p.get("conclusao_shadow") or "INCONCLUSIVO"))
            linhas.append("🔒 Mesmo com melhoria, promoção exige decisão humana separada.")
        else:
            linhas.append("⏳ Sem decisão: esperar 100 liquidadas e 20 dias distintos.")
        linhas.extend([
            "⚠️ Brier melhor não garante apostas rentáveis.",
            "🔒 Sem impacto nos mercados, odds mínimas, SEL1 ou coorte V1.3.",
        ])
        return "\n".join(linhas)

    def _executar_lab_top5(self):
        if not self.research_lab.configurado:
            return "🧪 RESEARCH LAB\n\n⚪ Ainda não está configurado no Railway."
        dados = self.research_lab.status()
        report = dados.get("report") if isinstance(dados.get("report"), dict) else None
        if not report:
            return "🏅 RESEARCH LAB — TOP5\n\n⏳ Ainda não existe relatório concluído."

        champion = report.get("champion") if isinstance(report.get("champion"), dict) else {}
        champ_hist = champion.get("top5") if isinstance(champion.get("top5"), dict) else {}
        linhas = [
            "🏅 RESEARCH LAB — TOP5 OOS",
            "🔒 Comparação apenas fora da amostra",
            "",
        ]
        if champ_hist.get("brier") is not None:
            linhas.append(
                (
                    f"🏆 Champion V1.2 histórico Top5: n={int(champ_hist.get('n') or 0)} | "
                    f"Brier {float(champ_hist['brier']):.4f} | "
                    f"Gap {float(champ_hist.get('gap_pp') or 0):+.1f}pp"
                ).replace(".", ",")
            )

        challengers = report.get("challengers") if isinstance(report.get("challengers"), dict) else {}
        linhas.extend(["", "🧪 CHALLENGERS — MESMA COORTE TOP5"])
        for nome, item in challengers.items():
            if not isinstance(item, dict):
                continue
            cc = item.get("top5_champion") if isinstance(item.get("top5_champion"), dict) else {}
            ch = item.get("top5_challenger") if isinstance(item.get("top5_challenger"), dict) else {}
            n = int(item.get("top5_oos_n") or ch.get("n") or 0)
            if ch.get("brier") is None or cc.get("brier") is None:
                linhas.append(f"• {nome}: Top5 OOS n={n} | amostra insuficiente")
                continue

            delta = item.get("top5_delta_brier")
            if delta is None:
                delta = float(ch["brier"]) - float(cc["brier"])
            delta = float(delta)
            boot = item.get("top5_bootstrap_delta_brier") if isinstance(
                item.get("top5_bootstrap_delta_brier"), dict
            ) else {}
            ci_low = boot.get("ci95_low")
            ci_high = boot.get("ci95_high")

            if delta <= -0.005 and ci_high is not None and float(ci_high) < 0:
                sinal = "🟢 melhoria consistente"
            elif delta < 0:
                sinal = "🟡 melhoria pequena/inconclusiva"
            else:
                sinal = "🔴 não melhora o Champion"

            linhas.extend(
                [
                    f"• {nome} — Top5 OOS n={n}",
                    (
                        f"   Champion {float(cc['brier']):.4f} → "
                        f"Challenger {float(ch['brier']):.4f} | Δ {delta:+.4f}"
                    ).replace(".", ","),
                    (
                        f"   Gap challenger {float(ch.get('gap_pp') or 0):+.1f}pp | {sinal}"
                    ).replace(".", ","),
                ]
            )
            if ci_low is not None and ci_high is not None:
                linhas.append(
                    (
                        f"   Bootstrap 95% Δ Brier: "
                        f"[{float(ci_low):+.4f}, {float(ci_high):+.4f}]"
                    ).replace(".", ",")
                )

        linhas.extend(
            [
                "",
                "ℹ️ Δ Brier negativo é melhor; positivo é pior.",
                "🛡️ Estes resultados são exploratórios. Não promovem nem alteram V1.2/SEL1.",
            ]
        )
        return "\n".join(linhas)

    def _af_shadow_ocupado(self):
        job = getattr(self, "_af_shadow_job", None)
        return bool(job is not None and job.ocupado)

    def _entregar_af_shadow(self):
        job = getattr(self, "_af_shadow_job", None)
        if job is not None:
            job.entregar(self.enviar_mensagem)

    def _iniciar_af_shadow(self, chat_id, nome, funcao):
        from af_shadow_job import AFShadowJob
        job = getattr(self, "_af_shadow_job", None)
        if job is None:
            job = self._af_shadow_job = AFShadowJob()
        job.iniciar(chat_id, nome, funcao, self.enviar_mensagem)

    def _owner_menu_private(self, chat_id, user_id):
        # The configured admin destination may be a group/channel. The menu
        # is exclusively a private view for the same authenticated owner.
        return bool(self.owner_id and self.chat_id and user_id == self.owner_id and chat_id == user_id)

    def _owner_menu_action(self, chat_id, user_id, action):
        if not self._owner_menu_private(chat_id, user_id):
            return
        from owner_menu_shadow import keyboard, intro, render
        if action == "menu":
            try:
                self.api("sendMessage", {"chat_id":chat_id, "text":intro(), "reply_markup":keyboard()})
                logging.info("OWNER_MENU | teclado enviado")
            except (requests.RequestException, RuntimeError, ValueError):
                logging.warning("OWNER_MENU | envio do teclado recusado; alternativa textual")
                self.enviar_mensagem(chat_id, intro()+"\n/menu • /r3_hoje • /r3_top5 • /r3_value • /r3_resultados • /r3_performance • /r3_ligas")
            return
        try:
            path = self._h_shadow_path()
            if action == "system":
                resposta = self._monitor.relatorio(self._agenda_analise_diaria, self._backups, **self._monitor_r3_kwargs())
                from monitor_operacional import inventario_volume
                resposta += "\n\n" + inventario_volume(path.parent if path else None)
            elif path is None:
                resposta = "⛔ Volume persistente indisponível."
            elif action == "odds":
                from api_football_recovery_auto_shadow import status
                from api_football_recovery_odds_shadow import status as odds_status
                resposta = status(path.with_name("af_r3_recovery_shadow.sqlite3")) + "\n\n" + odds_status(path.with_name("af_r4_quotes_shadow.sqlite3"))
                near=path.with_name("af_r4_near_shadow.sqlite3")
                if near.is_file():
                    resposta += "\n\n🔎 Segunda observação (T-60 a T-30)\n"+odds_status(near)
            elif action == "paper":
                from api_football_paper_shadow import report
                resposta = report(path.parent)
            elif action == "h1":
                from api_football_h_coorte import relatorio_h
                resposta = relatorio_h(path)
            else:
                resposta = render(path.parent, action)
        except Exception:
            logging.warning("OWNER_MENU | consulta local indisponível")
            resposta = "⚠️ Consulta local indisponível; nenhum histórico foi alterado."
        self.enviar_mensagem(chat_id, resposta)

    def processar_texto_menu(self, chat_id, texto, user_id=None):
        if not self._owner_menu_private(chat_id, user_id):
            return
        from owner_menu_shadow import ACTIONS
        action = ACTIONS.get(texto)
        if action:
            self._owner_menu_action(chat_id, user_id, action)

    def processar_comando(self, chat_id, texto, user_id=None, update_id=None):
        comando_original, _, argumentos = texto.strip().partition(" ")
        comando = comando_original
        if "@" in comando:
            base, alvo = comando.split("@", 1)
            if self.username is None or alvo.lower() != self.username.lower():
                return
            comando = base

        owner_admin = self._e_owner_admin(chat_id, user_id)

        if comando == "/r3_sa1_selecao":
            if not self._owner_menu_private(chat_id,user_id):
                return
            if argumentos.strip():
                self.enviar_mensagem(chat_id,"Formato: /r3_sa1_selecao.")
                return
            from api_football_selection_store import archive_path
            from api_football_sa1_selected import report
            root=self._h_shadow_path()
            try:
                resposta=report(archive_path(root.with_name("af_r3_recovery_shadow.sqlite3"))) if root else "Volume indisponível."
            except Exception:
                resposta="Arquivo SA1 indisponível. Sem alterações aos modelos."
            self.enviar_mensagem(chat_id,resposta)
            return

        if comando == "/r3_sa1":
            if not self._owner_menu_private(chat_id,user_id):
                return
            if argumentos.strip():
                self.enviar_mensagem(chat_id,"Formato: /r3_sa1.")
                return
            from api_football_selection_store import archive_path,report
            root=self._h_shadow_path()
            try:
                resposta=report(archive_path(root.with_name("af_r3_recovery_shadow.sqlite3"))) if root else "Volume indisponível."
            except Exception:
                resposta="Arquivo SA1 indisponível. Sem alterações aos modelos."
            self.enviar_mensagem(chat_id,resposta)
            return

        if comando == "/menu" or comando.startswith("/r3_"):
            if self._owner_menu_private(chat_id, user_id):
                from owner_menu_shadow import COMMANDS
                action = COMMANDS.get(comando)
                if action and not argumentos.strip():
                    self._owner_menu_action(chat_id, user_id, action)
                else:
                    self.enviar_mensagem(chat_id, "Usa /menu para escolher uma opção.")
            elif owner_admin:
                self.enviar_mensagem(chat_id, "🔒 O painel pessoal é privado. Abre a conversa direta com o bot e envia /menu.")
            return

        if comando in {"/start", "/ajuda"} and not owner_admin:
            if chat_id != user_id:
                self.enviar_mensagem(
                    chat_id,
                    "🔒 Por privacidade, abre uma conversa privada com o bot e usa /start.",
                )
                return
            if self.owner_id and user_id == self.owner_id:
                resposta = (
                    "🎯 PREMIUM PICKS\n\n"
                    "🟣 Acesso OWNER / ADMIN.\n"
                    "/picks — Ver picks congeladas ainda por começar\n"
                    "/plano — Ver estado do acesso\n"
                    "/id — Ver o teu ID"
                )
                self.enviar_mensagem(chat_id, resposta)
                return
            estado = self.acessos.estado(user_id)
            if estado.get("ativo"):
                resposta = (
                    "🎯 PREMIUM PICKS\n\n"
                    "🟢 Acesso ativo.\n"
                    "/picks — Ver picks congeladas ainda por começar\n"
                    "/plano — Ver validade do acesso\n"
                    "/id — Ver o teu ID"
                )
            else:
                resposta = (
                    "🎯 PREMIUM PICKS\n\n"
                    "🔴 Acesso Premium não ativo.\n"
                    f"🆔 O teu ID é: {user_id}\n\n"
                    "Envia este ID ao responsável do serviço para ativação."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando in {"/picks", "/plano"}:
            if not self._cliente_ativo(chat_id, user_id):
                self.enviar_mensagem(
                    chat_id,
                    "🔒 Acesso Premium inativo. Usa /start para veres o teu ID.",
                )
                return
            try:
                resposta = (
                    self._executar_picks_cliente()
                    if comando == "/picks"
                    else self._executar_plano(user_id)
                )
            except (ValueError, TypeError, KeyError, ArithmeticError):
                resposta = (
                    "Não foi possível gerar esta área Premium neste momento. "
                    "O histórico e o modelo não foram alterados."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/odds_validade":
            if not owner_admin:
                return
            try:
                resposta = self._rastreio_odds.relatorio_disponibilidade(self.previsoes)
            except (OSError, ValueError, TypeError, KeyError, RuntimeError, ArithmeticError):
                resposta = (
                    "⚠️ Auditoria de validade temporariamente indisponível. "
                    "Nenhuma odd ou previsão foi alterada."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/odds_rastreio_evento":
            if not owner_admin:
                return
            try:
                from odds_rastreio_evento import relatorio_rastreio_evento
                resposta = relatorio_rastreio_evento(self._rastreio_odds, argumentos)
            except (OSError, ValueError, TypeError, KeyError, RuntimeError,
                    ArithmeticError, OverflowError):
                resposta = (
                    "⚠️ Pesquisa exata do rastreio indisponível. "
                    "Nenhum histórico, odd, modelo ou coorte foi alterado."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/odds_rastreio_detalhe":
            if not owner_admin:
                return
            try:
                resposta = self._rastreio_odds.detalhe(argumentos)
            except (OSError, ValueError, TypeError, KeyError, RuntimeError, ArithmeticError):
                resposta = (
                    "⚠️ Detalhe do rastreio indisponível. "
                    "Não alterou snapshots, odds ou modelo."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando in {"/backup_status", "/monitor_status", "/odds_rastreio",
                       "/backup_externo_status", "/vigilancia_externa_status",
                       "/rotinas_status"}:
            if not owner_admin:
                return
            try:
                if comando == "/backup_status":
                    resposta = self._backups.relatorio()
                elif comando == "/monitor_status":
                    resposta = self._monitor.relatorio(self._agenda_analise_diaria, self._backups, **self._monitor_r3_kwargs())
                elif comando == "/backup_externo_status":
                    resposta = self._backup_externo.relatorio()
                elif comando == "/vigilancia_externa_status":
                    resposta = self._vigilancia_externa.relatorio()
                elif comando == "/rotinas_status":
                    resposta = self._rotinas_diarias.relatorio_estado(self.previsoes)
                    if not self._legacy_automatico():
                        resposta = "⚠️ Modo atual: API-Football experimental. Liquidação automática ESPN suspensa; pendências antigas preservadas.\n"+resposta
                else:
                    resposta = self._rastreio_odds.relatorio()
            except (OSError, ValueError, TypeError, KeyError, RuntimeError, ArithmeticError):
                resposta = "⚠️ Auditoria operacional indisponivel. Nao alterou snapshots, modelo ou odds."
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando in {"/odds_verificacao", "/quota_plano"}:
            if not owner_admin:
                return
            try:
                if comando == "/odds_verificacao":
                    resposta = self._auditoria_verificacao.relatorio(self.previsoes)
                else:
                    auditoria = getattr(self.odds, "_quota_local", None)
                    status_fn = getattr(self.odds, "status_conta", None)
                    if auditoria is None:
                        resposta = "📊 QUOTA — contador local ainda indisponivel."
                    else:
                        status = status_fn() if callable(status_fn) else None
                        resposta = auditoria.relatorio(status)
            except (OSError, RuntimeError, ValueError, TypeError, KeyError, requests.RequestException):
                resposta = "⚠️ Auditoria de odds/quota temporariamente indisponivel."
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/auditoria_fixture":
            if not owner_admin:
                return
            try:
                from auditoria_fixture_shadow import relatorio_auditoria_fixture
                path = getattr(self.previsoes, "path", None)
                rastreio = Path(path).with_name("odds_rastreio.jsonl") if path else None
                resposta = relatorio_auditoria_fixture(
                    self.previsoes.dados.get("previsoes", []), rastreio,
                    argumento=argumentos,
                )
            except (OSError, RuntimeError, ValueError, TypeError, KeyError, ArithmeticError):
                resposta = (
                    "🧭 Auditoria de fixtures indisponivel. "
                    "Zero pedidos OddsPapi; previsoes e odds intactas."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/consistencia":
            if not owner_admin:
                return
            try:
                from auditoria_consistencia_shadow import relatorio_consistencia
                resposta = relatorio_consistencia(
                    self.previsoes.dados.get("previsoes", [])
                )
            except (OSError, RuntimeError, ValueError, TypeError, KeyError, ArithmeticError):
                resposta = (
                    "🛡️ Auditoria de consistência indisponível. "
                    "Nenhum snapshot, modelo ou odd foi modificado."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/resultados_previsoes":
            if not owner_admin:
                return
            try:
                monitor = getattr(self, "_resultados_publicados_owner", None)
                publicador = getattr(self, "_publicacao_faseada_owner", None)
                resposta = (
                    monitor.relatorio(self.previsoes.dados.get("previsoes", []), publicador)
                    if monitor is not None and publicador is not None
                    else "🏁 Balanços de jogos ainda não configurados."
                )
            except (OSError, RuntimeError, ValueError, TypeError, KeyError):
                resposta = "⚠️ Balanços indisponíveis; sem alterar previsões."
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/publicacoes_prejogo":
            if not owner_admin:
                return
            try:
                publicador = getattr(self, "_publicacao_faseada_owner", None)
                resposta = (
                    publicador.relatorio(self.previsoes.dados.get("previsoes", []))
                    if publicador is not None
                    else "📨 Publicações faseadas ainda não configuradas."
                )
            except (OSError, RuntimeError, ValueError, TypeError, KeyError):
                resposta = "⚠️ Estado das publicações indisponível; sem alterar previsões."
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/alertas_prejogo":
            if not owner_admin:
                return
            try:
                resposta = self._alertas_prejogo.relatorio(
                    self.previsoes.dados.get("previsoes", [])
                )
            except (OSError, RuntimeError, ValueError, TypeError, KeyError):
                resposta = (
                    "🔔 Alertas pré-jogo temporariamente indisponíveis. "
                    "Sem alterações a odds ou previsões."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando in {"/painel", "/clv_diagnostico"}:
            if not owner_admin:
                return
            try:
                resposta = (
                    self._executar_painel()
                    if comando == "/painel"
                    else self._observatorio_clv.relatorio(self.previsoes)
                )
            except (OSError, RuntimeError, ValueError, TypeError, KeyError, ArithmeticError):
                resposta = (
                    "🔎 Diagnostico CLV/painel temporariamente indisponivel. "
                    "Sem alteracoes aos snapshots ou a V1.3."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/modelo_lab":
            if not owner_admin:
                return
            try:
                resposta = self.previsoes.relatorio_modelo_lab()
            except (ValueError, TypeError, KeyError, ArithmeticError):
                resposta = (
                    "Não foi possível executar o laboratório do modelo. "
                    "O histórico e a V1.2 não foram alterados."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/v13_audit":
            if not owner_admin:
                return
            try:
                resposta = self.previsoes.relatorio_auditoria_v13()
            except (ValueError, TypeError, KeyError, ArithmeticError):
                resposta = (
                    "Não foi possível executar a auditoria V1.3. "
                    "O histórico e a V1.2 não foram alterados."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/v13_shadow":
            if not owner_admin:
                return
            try:
                resposta = self.previsoes.relatorio_v13_shadow()
            except (ValueError, TypeError, KeyError, ArithmeticError):
                resposta = (
                    "Não foi possível executar a V1.3 Shadow. "
                    "O histórico e a V1.2 não foram alterados."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/v13_top5":
            if not owner_admin:
                return
            try:
                resposta = self.previsoes.relatorio_v13_shadow_top5()
            except (ValueError, TypeError, KeyError, ArithmeticError):
                resposta = (
                    "Não foi possível executar a Shadow Top 5. "
                    "O histórico e a V1.2 não foram alterados."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando in {"/api_football_p2_iniciar", "/api_football_p2_status"}:
            if not owner_admin:
                return
            if argumentos.strip():
                self.enviar_mensagem(chat_id, "Formato: " + comando + " (sem argumentos).")
                return
            hpath = self._h_shadow_path()
            if hpath is None:
                self.enviar_mensagem(chat_id, "⛔ Volume persistente indisponível.")
                return
            from api_football_panel_auto_shadow import activate, status
            root = hpath.parent
            control = root / "af_p2_shadow.sqlite3"
            if comando.endswith("_iniciar"):
                activate(control)
                self._a2_f1_next_check = 0
            self.enviar_mensagem(chat_id, status(control, hpath, root / "af_p1_shadow.sqlite3", root / "af_b1_shadow.sqlite3"))
            return

        if comando in {"/api_football_a2_iniciar", "/api_football_a2_status", "/api_football_f1_iniciar", "/api_football_f1_status"}:
            if not owner_admin:
                return
            if argumentos.strip():
                self.enviar_mensagem(chat_id, "Formato: " + comando + " (sem argumentos).")
                return
            hpath = self._h_shadow_path()
            if hpath is None:
                self.enviar_mensagem(chat_id, "⛔ Volume persistente indisponível.")
                return
            root = hpath.parent
            prioridade = lambda: bool(self._selecoes_clv_proximas() or self._selecoes_clv_proximas(tardio=True))
            if comando.endswith("_iniciar") and self._af_shadow_ocupado():
                self.enviar_mensagem(chat_id, "⏳ Teste API-Football em curso; aguarda o resultado.")
                return
            if "_a2_" in comando:
                from api_football_alias_evidence_shadow import run, status
                path = root / "af_a2_shadow.sqlite3"
                resposta = status(path) if comando.endswith("_status") else run(path, root / "af_mapa_shadow.sqlite3", self.odds, self._quota_permite_captura, prioridade, activate=True)
            else:
                from api_football_freshness_shadow import run, status
                path = root / "af_f1_shadow.sqlite3"
                resposta = status(path) if comando.endswith("_status") else run(path, root / "af_p1_shadow.sqlite3", root / "af_b1_shadow.sqlite3", self.odds, self._quota_permite_captura, prioridade, activate=True)
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/api_football_painel_aliases":
            if not owner_admin:
                return
            if argumentos.strip().lower() not in ("", "hoje", "amanha", "amanhã"):
                self.enviar_mensagem(chat_id, "Formato: /api_football_painel_aliases [hoje|amanha]")
                return
            hpath = self._h_shadow_path()
            if hpath is None:
                self.enviar_mensagem(chat_id, "⛔ Volume persistente indisponível.")
                return
            if self._af_shadow_ocupado():
                self.enviar_mensagem(chat_id, "⏳ Teste API-Football em curso; aguarda o resultado.")
                return
            from api_football_painel_aliases_shadow import run
            inicio = time.monotonic()
            resposta = run(hpath.parent / "af_p1_aliases_shadow.sqlite3",
                           hpath.parent / "af_p1_shadow.sqlite3",
                           hpath.parent / "af_mapa_shadow.sqlite3",
                           self.odds, self._quota_permite_captura,
                           lambda: bool(self._selecoes_clv_proximas() or self._selecoes_clv_proximas(tardio=True)),
                           argumentos.strip().lower())
            self.enviar_mensagem(chat_id, resposta + f"\n⏱️ Tempo da consulta: {time.monotonic()-inicio:.1f}s")
            return

        if comando == "/api_football_painel_lacunas":
            if not owner_admin:
                return
            hpath = self._h_shadow_path()
            if hpath is None:
                self.enviar_mensagem(chat_id, "⛔ Volume persistente indisponível.")
                return
            if self._af_shadow_ocupado():
                self.enviar_mensagem(chat_id, "⏳ Teste API-Football em curso; aguarda o resultado.")
                return
            from api_football_painel_lacunas_shadow import run
            inicio = time.monotonic()
            resposta = run(hpath.parent / "af_p1_lacunas_shadow.sqlite3",
                           hpath.parent / "af_p1_shadow.sqlite3",
                           self.odds, self._quota_permite_captura,
                           lambda: bool(self._selecoes_clv_proximas() or self._selecoes_clv_proximas(tardio=True)),
                           argumentos.strip().lower())
            self.enviar_mensagem(chat_id, resposta + f"\n⏱️ Tempo da consulta: {time.monotonic()-inicio:.1f}s")
            return

        if comando in {"/api_football_painel", "/api_football_painel_status"}:
            if not owner_admin:
                return
            if argumentos.strip():
                self.enviar_mensagem(chat_id, "Formato: " + comando + " (sem argumentos).")
                return
            hpath = self._h_shadow_path()
            if hpath is None:
                self.enviar_mensagem(chat_id, "⛔ Volume persistente indisponível.")
                return
            from api_football_painel_shadow import run, status
            painel = hpath.parent / "af_p1_shadow.sqlite3"
            if comando == "/api_football_painel_status":
                self.enviar_mensagem(chat_id, status(painel, hpath))
                return
            if self._af_shadow_ocupado():
                self.enviar_mensagem(chat_id, "⏳ Teste API-Football em curso; aguarda o resultado.")
                return
            self.enviar_mensagem(chat_id, "⏳ P1: amostra diversificada H1/HC e auditoria de cobertura Betano PT.")
            inicio = time.monotonic()
            resposta = run(painel, hpath, hpath.parent / "af_b1_shadow.sqlite3",
                           self.odds, self._quota_permite_captura,
                           lambda: bool(self._selecoes_clv_proximas() or self._selecoes_clv_proximas(tardio=True)))
            self.enviar_mensagem(chat_id, resposta + f"\n⏱️ Tempo da consulta: {time.monotonic()-inicio:.1f}s")
            return

        if comando == "/api_football_recuperacao_auto_status":
            if not owner_admin:
                return
            if argumentos.strip():
                self.enviar_mensagem(chat_id, "Formato: /api_football_recuperacao_auto_status (sem argumentos).")
                return
            path = self._h_shadow_path()
            if path is None:
                self.enviar_mensagem(chat_id, "⛔ Volume persistente indisponível.")
                return
            from api_football_recovery_auto_shadow import status
            from api_football_recovery_odds_shadow import status as odds_status
            self.enviar_mensagem(chat_id, status(path.with_name("af_r3_recovery_shadow.sqlite3")) +
                                "\n\n" + odds_status(path.with_name("af_r4_quotes_shadow.sqlite3")))
            return

        if comando == "/api_football_recuperacao_teste":
            if not owner_admin:
                return
            if argumentos.strip():
                self.enviar_mensagem(chat_id, "Formato: /api_football_recuperacao_teste (sem argumentos).")
                return
            from api_football_same_day_shadow import report
            self._iniciar_af_shadow(chat_id, "R2 recuperação diária SHADOW", report)
            return

        if comando == "/api_football_recuperacao":
            if not owner_admin:
                return
            if argumentos.strip():
                self.enviar_mensagem(chat_id, "Formato: /api_football_recuperacao (sem argumentos).")
                return
            path = self._h_shadow_path()
            if path is None:
                self.enviar_mensagem(chat_id, "⛔ Volume persistente indisponível.")
                return
            from api_football_recovery_shadow import report
            self.enviar_mensagem(chat_id, report(path, self.previsoes.dados.get("previsoes", [])))
            return

        if comando == "/odds_traducao_motor_shadow":
            if not owner_admin:
                return
            alvo = argumentos.strip() or "amanha"
            if alvo not in {"hoje", "amanha"}:
                self.enviar_mensagem(chat_id, "Formato: /odds_traducao_motor_shadow [hoje|amanha].")
                return
            if self._af_shadow_ocupado():
                self.enviar_mensagem(chat_id, "⏳ Teste API-Football em curso; aguarda o resultado.")
                return
            caminho = getattr(getattr(self, "previsoes", None), "path", None)
            if not caminho:
                self.enviar_mensagem(chat_id, "⛔ Volume persistente indisponível.")
                return
            self.enviar_mensagem(chat_id, "⏳ C1: comparar tradução dos rankings congelados; sem modificar odds.")
            inicio = time.monotonic()
            from odds_traducao_motor_shadow import run
            pasta = Path(caminho).parent
            resposta = run(pasta / "odds_traducao_c1_shadow.sqlite3", pasta / "af_b1_shadow.sqlite3",
                           self.previsoes.dados.get("previsoes", []), self.odds, self._quota_permite_captura,
                           lambda: bool(self._selecoes_clv_proximas() or self._selecoes_clv_proximas(tardio=True)), alvo)
            self.enviar_mensagem(chat_id, resposta + f"\n⏱️ Tempo da consulta: {time.monotonic()-inicio:.1f}s")
            return

        if comando in {"/api_football_betano_alargado", "/api_football_betano_b2"}:
            if not owner_admin:
                return
            if argumentos.strip():
                self.enviar_mensagem(chat_id, "Formato: /api_football_betano_b2 (sem argumentos).")
                return
            if self._af_shadow_ocupado():
                self.enviar_mensagem(chat_id, "⏳ Teste API-Football em curso. Aguarda o resultado.")
                return
            caminho = getattr(getattr(self, "previsoes", None), "path", None)
            if not caminho:
                self.enviar_mensagem(chat_id, "⛔ Volume persistente indisponível. Auditoria B2 suspensa.")
                return
            # Protect imminent official CLV; catalogue and odds transport are
            # serial and a slow HTTP request may exceed the soft time limit.
            if self._selecoes_clv_proximas():
                self.enviar_mensagem(chat_id, "⛔ CLV oficial prioritário. B2 não iniciada; tenta mais tarde.")
                return
            self.enviar_mensagem(chat_id, "⏳ Auditoria B2: diagnóstico de mercados de futebol, até 12 eventos, sem preços publicados.")
            inicio = time.monotonic()
            from api_football_betano_alargado_shadow import executar_b1
            resposta = executar_b1(Path(caminho).parent / "af_b1_shadow.sqlite3", self.odds, self._quota_permite_captura, b2=True)
            self.enviar_mensagem(chat_id, resposta + f"\n⏱️ Tempo da consulta: {time.monotonic()-inicio:.1f}s")
            return

        if comando in {"/api_football_mapa_iniciar", "/api_football_mapa_status"}:
            if not owner_admin:
                return
            if argumentos.strip():
                self.enviar_mensagem(chat_id, "Formato: " + comando + " (sem argumentos).")
                return
            path = self._mapa_shadow_path()
            if path is None:
                self.enviar_mensagem(chat_id, "⛔ Volume persistente indisponível. Mapa M1 não iniciado.")
                return
            from api_football_mapa_shadow import executar_mapa, relatorio_mapa
            if comando == "/api_football_mapa_iniciar":
                if self._af_shadow_ocupado():
                    self.enviar_mensagem(chat_id, "⏳ Teste API-Football em curso. Aguarda o resultado.")
                    return
                self.enviar_mensagem(chat_id, "⏳ Mapa M1: consulta de catálogos, sem preços.")
                resposta = executar_mapa(path, self.odds, self._quota_permite_captura, ativar=True)
                self.enviar_mensagem(chat_id, resposta)
            else:
                try:
                    self.enviar_mensagem(chat_id, relatorio_mapa(path))
                except Exception:
                    self.enviar_mensagem(chat_id, "⚠️ Estado M1 indisponível. Sem alterações oficiais.")
            return

        if comando in {"/api_football_h_iniciar", "/api_football_h_status"}:
            if not owner_admin:
                return
            if argumentos.strip():
                self.enviar_mensagem(chat_id, "Formato: " + comando + " (sem argumentos).")
                return
            path = self._h_shadow_path()
            if path is None:
                self.enviar_mensagem(chat_id, "⛔ Volume persistente indisponível. Coorte H não iniciada.")
                return
            from api_football_h_coorte import executar_h, relatorio_h
            if comando == "/api_football_h_iniciar":
                self._iniciar_af_shadow(chat_id, "Coorte H", lambda: executar_h(path, ativar=True))
            else:
                try:
                    self.enviar_mensagem(chat_id, relatorio_h(path))
                except Exception:
                    self.enviar_mensagem(chat_id, "⚠️ Estado H indisponível. Sem alterações oficiais.")
            return

        if comando == "/api_football_disponibilidade_shadow":
            if not self._owner_menu_private(chat_id, user_id):
                return
            if argumentos.strip():
                self.enviar_mensagem(chat_id, "Formato: /api_football_disponibilidade_shadow (sem argumentos).")
                return
            from api_football_availability_shadow import audit
            path = self._h_shadow_path()
            self._iniciar_af_shadow(chat_id, "Disponibilidade pré-jogo (AV1)",
                lambda: audit(path.with_name("af_r3_recovery_shadow.sqlite3") if path else None))
            return

        if comando == "/api_football_referencias_status":
            if not self._owner_menu_private(chat_id,user_id):
                return
            if argumentos.strip():
                self.enviar_mensagem(chat_id,"Formato: /api_football_referencias_status (sem argumentos).")
                return
            from api_football_native_reference_shadow import DB_NAME,report
            root=self._h_shadow_path()
            try:
                resposta=report(root.with_name(DB_NAME)) if root else "Volume indisponível."
            except Exception:
                resposta="Arquivo de referências indisponível."
            self.enviar_mensagem(chat_id,resposta)
            return

        if comando == "/api_football_odds_directas":
            if not self._owner_menu_private(chat_id,user_id):
                return
            if argumentos.strip():
                self.enviar_mensagem(chat_id,"Formato: /api_football_odds_directas (sem argumentos).")
                return
            from api_football_direct_odds_shadow import audit
            root=self._h_shadow_path()
            self._iniciar_af_shadow(chat_id,"Odds nativas (OD1)",
                lambda: audit(root.with_name("af_p1_shadow.sqlite3") if root else None))
            return

        if comando == "/api_football_av2_status":
            if not self._owner_menu_private(chat_id,user_id):
                return
            if argumentos.strip():
                self.enviar_mensagem(chat_id,"Formato: /api_football_av2_status (sem argumentos).")
                return
            from api_football_availability_archive_shadow import DB_NAME,report
            root=self._h_shadow_path()
            try:
                resposta=report(root.with_name(DB_NAME)) if root else "Volume indisponível."
            except Exception:
                resposta="Arquivo AV2 indisponível. Sem alterações aos modelos."
            self.enviar_mensagem(chat_id,resposta)
            return

        if comando in ("/api_football_xg2e_status","/api_football_xg3e_status"):
            if not self._owner_menu_private(chat_id,user_id):
                return
            if argumentos.strip():
                self.enviar_mensagem(chat_id,"Formato: "+comando+" (sem argumentos).")
                return
            from api_football_xg_expansion_shadow import DB_NAME as ARCHIVE,report as archive_report
            from api_football_xg_expanded_candidate_shadow import DB_NAME,report
            root=self._h_shadow_path()
            try:
                if root is None:
                    resposta="Volume indisponível."
                elif comando=="/api_football_xg2e_status":
                    resposta=archive_report(root.with_name(ARCHIVE))
                else:
                    resposta=report(root.with_name("af_r3_recovery_shadow.sqlite3"),root.with_name(ARCHIVE),root.with_name(DB_NAME))
            except Exception:
                resposta="Arquivo xG alargado indisponível. Sem alterações aos modelos."
            self.enviar_mensagem(chat_id,resposta)
            return

        if comando == "/api_football_mapa_r4_candidatos":
            if not self._owner_menu_private(chat_id,user_id):
                return
            try:
                parts=argumentos.strip().split()
                page=int(parts[0]) if parts else 0
                if len(parts)>1 or not 0<=page<=6000:raise ValueError("invalid page")
            except ValueError:
                self.enviar_mensagem(chat_id,"Formato: /api_football_mapa_r4_candidatos [página].")
                return
            from api_football_r4_candidate_evidence import report
            root=self._h_shadow_path()
            try:
                resposta=report(root.with_name("af_mapa_shadow.sqlite3"),page) if root else "Volume indisponível."
            except Exception:
                resposta="Arquivo G2 indisponível. Sem alterações aos modelos."
            self.enviar_mensagem(chat_id,resposta)
            return

        if comando == "/api_football_mapa_r4_catalogo":
            if not self._owner_menu_private(chat_id,user_id):
                return
            if argumentos.strip():
                self.enviar_mensagem(chat_id,"Formato: /api_football_mapa_r4_catalogo.")
                return
            from api_football_r4_catalogue_gaps import report
            root=self._h_shadow_path()
            try:
                resposta=report(root.with_name("af_mapa_shadow.sqlite3")) if root else "Volume indisponível."
            except Exception:
                resposta="Arquivo G1 indisponível. Sem alterações aos modelos."
            self.enviar_mensagem(chat_id,resposta)
            return

        if comando == "/api_football_mapa_r4_suporte":
            if not self._owner_menu_private(chat_id,user_id):
                return
            try:
                parts=argumentos.strip().split()
                page=int(parts[0]) if parts else 1
                if len(parts)>1 or not 1<=page<=6000:raise ValueError("invalid page")
            except ValueError:
                self.enviar_mensagem(chat_id,"Formato: /api_football_mapa_r4_suporte [página].")
                return
            from api_football_m1_r4_review import report_support
            root=self._h_shadow_path()
            try:
                resposta=report_support(root.parent,page) if root else "Volume indisponível."
            except Exception:
                resposta="Suporte M1-R/R4 indisponível. Sem alterações aos modelos."
            self.enviar_mensagem(chat_id,resposta)
            return

        if comando == "/api_football_mapa_r4":
            if not self._owner_menu_private(chat_id,user_id):
                return
            try:
                parts=argumentos.strip().split()
                page=int(parts[0]) if parts else 1
                if len(parts)>1 or not 1<=page<=6000:raise ValueError("invalid page")
            except ValueError:
                self.enviar_mensagem(chat_id,"Formato: /api_football_mapa_r4 [página].")
                return
            from api_football_m1_r4_review import report
            root=self._h_shadow_path()
            try:
                resposta=report(root.parent,page) if root else "Volume indisponível."
            except Exception:
                resposta="Revisão M1-R/R4 indisponível. Sem alterações aos modelos."
            self.enviar_mensagem(chat_id,resposta)
            return

        if comando == "/api_football_mapa_revisao":
            if not self._owner_menu_private(chat_id,user_id):
                return
            parts=argumentos.strip().lower().split()
            views={"resumo":"resumo","ligas":"leagues","equipas":"teams","conflitos":"conflicts"}
            if len(parts)>2 or (parts and parts[0] not in views):
                self.enviar_mensagem(chat_id,"Formato: /api_football_mapa_revisao [resumo|ligas|equipas|conflitos] [página].")
                return
            try:
                page=int(parts[1]) if len(parts)==2 else 1
                if not 1<=page<=6000:raise ValueError("invalid page")
            except ValueError:
                self.enviar_mensagem(chat_id,"Página inválida.")
                return
            from api_football_m1_review_shadow import report
            root=self._h_shadow_path()
            try:
                resposta=report(root.with_name("af_mapa_shadow.sqlite3"),views[parts[0]] if parts else "resumo",page) if root else "Volume indisponível."
            except Exception:
                resposta="Revisão M1 local indisponível. Sem alterações aos modelos."
            self.enviar_mensagem(chat_id,resposta)
            return

        if comando == "/api_football_e2_status":
            if not self._owner_menu_private(chat_id,user_id):
                return
            if argumentos.strip():
                self.enviar_mensagem(chat_id,"Formato: /api_football_e2_status (sem argumentos).")
                return
            from api_football_r3_e2_audit_shadow import DB_NAME,report
            root=self._h_shadow_path()
            try:
                resposta=report(root.with_name(DB_NAME)) if root else "Volume indisponível."
            except Exception:
                resposta="Auditoria E2 local indisponível. Sem alterações aos modelos."
            self.enviar_mensagem(chat_id,resposta)
            return

        if comando == "/api_football_xg3_status":
            if not self._owner_menu_private(chat_id,user_id):
                return
            if argumentos.strip():
                self.enviar_mensagem(chat_id,"Formato: /api_football_xg3_status (sem argumentos).")
                return
            from api_football_xg_candidate_shadow import DB_NAME,report
            root=self._h_shadow_path()
            try:
                resposta=report(root.with_name("af_r3_recovery_shadow.sqlite3"),root.with_name(DB_NAME)) if root else "Volume indisponível."
            except Exception:
                resposta="Arquivo XG3 indisponível. Sem alterações aos modelos."
            self.enviar_mensagem(chat_id,resposta)
            return

        if comando == "/api_football_xg2_status":
            if not self._owner_menu_private(chat_id,user_id):
                return
            if argumentos.strip():
                self.enviar_mensagem(chat_id,"Formato: /api_football_xg2_status (sem argumentos).")
                return
            from api_football_xg_archive_shadow import DB_NAME,report
            root=self._h_shadow_path()
            try:
                resposta=report(root.with_name(DB_NAME)) if root else "Volume indisponível."
            except Exception:
                resposta="Arquivo XG2 indisponível. Sem alterações aos modelos."
            self.enviar_mensagem(chat_id,resposta)
            return

        if comando == "/api_football_xg_shadow":
            if not self._owner_menu_private(chat_id, user_id):
                return
            if argumentos.strip():
                self.enviar_mensagem(chat_id, "Formato: /api_football_xg_shadow (sem argumentos).")
                return
            from api_football_xg_coverage_shadow import audit
            self._iniciar_af_shadow(chat_id, "Cobertura xG (XG1)", audit)
            return

        if comando == "/api_football_forca_shadow":
            if not owner_admin:
                return
            if argumentos.strip():
                self.enviar_mensagem(chat_id, "Formato: /api_football_forca_shadow (sem argumentos).")
                return
            from api_football_forca_shadow import relatorio_forca_af
            self._iniciar_af_shadow(chat_id, "Força e multimodelo", relatorio_forca_af)
            return

        if comando == "/api_football_modelos_shadow":
            if not owner_admin:
                return
            if argumentos.strip():
                self.enviar_mensagem(chat_id, "Formato: /api_football_modelos_shadow (sem argumentos).")
                return
            from api_football_modelos_shadow import relatorio_modelos_af
            self._iniciar_af_shadow(chat_id, "Modelos alternativos", relatorio_modelos_af)
            return

        if comando == "/api_football_backtest_shadow":
            if not owner_admin:
                return
            if argumentos.strip():
                self.enviar_mensagem(chat_id, "Formato: /api_football_backtest_shadow (sem argumentos).")
                return
            from api_football_backtest_shadow import relatorio_backtest_af
            self._iniciar_af_shadow(chat_id, "Backtest", relatorio_backtest_af)
            return

        if comando in {"/api_football_identidade_shadow", "/api_football_cruzamento_shadow", "/api_football_lacunas_shadow", "/api_football_contexto_shadow", "/api_football_escala_shadow", "/api_football_betano_shadow"}:
            if not owner_admin:
                return
            if self._af_shadow_ocupado():
                self.enviar_mensagem(chat_id, "⏳ Teste API-Football em curso. Aguarda o resultado antes de pedir outra consulta.")
                return
            # OddsPapi uses shared quota/session state: keep these calls serial.
            self.enviar_mensagem(chat_id, "⏳ Auditoria recebida. A consultar as fontes; sem picks ou gravação." if comando == "/api_football_betano_shadow" else "⏳ Auditoria de catálogo recebida. A consultar as fontes; sem preços.")
            inicio = time.monotonic()
            try:
                from api_football_identidade_shadow import relatorio_identidade_shadow
                if comando == "/api_football_escala_shadow":
                    resposta = relatorio_identidade_shadow(self.odds, self._quota_permite_captura, escala=True)
                elif comando == "/api_football_betano_shadow":
                    resposta = relatorio_identidade_shadow(self.odds, self._quota_permite_captura, betano=True)
                elif comando == "/api_football_contexto_shadow":
                    resposta = relatorio_identidade_shadow(self.odds, self._quota_permite_captura, contexto=True)
                elif comando == "/api_football_lacunas_shadow":
                    resposta = relatorio_identidade_shadow(self.odds, self._quota_permite_captura, lacunas=True)
                elif comando == "/api_football_cruzamento_shadow":
                    resposta = relatorio_identidade_shadow(self.odds, self._quota_permite_captura, expandido=True)
                else:
                    resposta = relatorio_identidade_shadow(self.odds, self._quota_permite_captura)
            except (requests.RequestException, OSError, RuntimeError, ValueError,
                    TypeError, KeyError, ArithmeticError, AttributeError):
                resposta = (
                    "⚠️ Auditoria de identidade SHADOW indisponível. "
                    "Sem integração de odds ou previsões."
                )
            self.enviar_mensagem(chat_id, resposta + f"\n⏱️ Tempo da consulta: {time.monotonic()-inicio:.1f}s")
            return

        if comando == "/api_football_motor_shadow":
            if not owner_admin:
                return
            from api_football_motor_shadow import relatorio_motor_shadow
            n = argumentos.strip()
            limite = 30 if not n else (int(n) if n in {"10","30","60","100","150","200"} else None)
            if limite is None:
                self.enviar_mensagem(chat_id, "⚠️ Escolhe 10, 30, 60, 100, 150 ou 200 ligas. Zero pedidos.")
                return
            self._iniciar_af_shadow(chat_id, "Motor multilígas", lambda: relatorio_motor_shadow(max_ligas=limite))
            return

        if comando in {"/api_football_status", "/api_football_teste"}:
            if not owner_admin:
                return
            try:
                from fonte_api_football_shadow import relatorio_api_football
                resposta = relatorio_api_football(teste=comando=="/api_football_teste")
            except (OSError, RuntimeError, ValueError, TypeError, KeyError,
                    ArithmeticError, OverflowError):
                resposta = (
                    "⚠️ Diagnóstico API-Football indisponível. "
                    "Nenhum jogo, snapshot, odds ou modelo foi alterado."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/csv_historicos_teste":
            if not owner_admin:
                return
            try:
                from csv_historicos_shadow import relatorio_csv_historicos
                resposta = relatorio_csv_historicos()
            except (OSError, RuntimeError, ValueError, TypeError, KeyError,
                    ArithmeticError, OverflowError):
                resposta = (
                    "⚠️ Teste de CSV históricos indisponível. "
                    "Nenhum jogo, snapshot, odd ou modelo foi alterado."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/api_football_cobertura":
            if not owner_admin:
                return
            try:
                from api_football_cobertura_shadow import relatorio_api_football_cobertura
                periodo = 14 if not argumentos.strip() else (
                    int(argumentos.strip()) if argumentos.strip() in {"7","14","30"} else None
                )
                resposta = relatorio_api_football_cobertura(dias=periodo)
            except (OSError, RuntimeError, ValueError, TypeError, KeyError,
                    ArithmeticError, OverflowError):
                resposta = (
                    "⚠️ Auditoria de cobertura API-Football indisponível. "
                    "Nenhum jogo, snapshot, odd ou modelo foi alterado."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/api_football_ontem":
            if not owner_admin:
                return
            try:
                from api_football_ontem_shadow import relatorio_api_football_ontem
                resposta = relatorio_api_football_ontem()
            except (OSError, RuntimeError, ValueError, TypeError, KeyError,
                    ArithmeticError, OverflowError):
                resposta = (
                    "⚠️ Teste API-Football por data indisponível. "
                    "Nenhum jogo, snapshot, odd ou modelo foi alterado."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/api_football_historicos":
            if not owner_admin:
                return
            try:
                from api_football_historicos_shadow import relatorio_historicos_api_football
                resposta = relatorio_historicos_api_football()
            except (OSError, RuntimeError, ValueError, TypeError, KeyError,
                    ArithmeticError, OverflowError):
                resposta = (
                    "⚠️ Auditoria histórica API-Football indisponível. "
                    "Nenhum jogo, snapshot, odds ou modelo foi alterado."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/lambda_espn_eventos":
            if not owner_admin:
                return
            try:
                from lambda_espn_eventos_report_shadow import relatorio_lambda_espn_eventos
                caminho = Path(self.previsoes.path).with_name("lambda_prospectivo_shadow.jsonl")
                resposta = relatorio_lambda_espn_eventos(caminho)
            except (OSError, RuntimeError, ValueError, TypeError, KeyError,
                    ArithmeticError, IndexError, OverflowError):
                resposta = (
                    "⚠️ Auditoria de IDs ESPN indisponível. "
                    "Sem alterações a modelos, odds ou resultados."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/lambda_dados":
            if not owner_admin:
                return
            try:
                from lambda_auditoria_dados_shadow import relatorio_lambda_dados
                caminho = Path(self.previsoes.path).with_name("lambda_prospectivo_shadow.jsonl")
                resposta = relatorio_lambda_dados(caminho)
            except (OSError, RuntimeError, ValueError, TypeError, KeyError,
                    ArithmeticError, IndexError, OverflowError):
                resposta = (
                    "⚠️ Auditoria ESPN Lambda indisponível. "
                    "Sem alterações a modelos, odds, ROI ou CLV."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/lambda_regressao_futura":
            if not owner_admin:
                return
            try:
                from lambda_regressao_futuro_shadow import relatorio_lambda_regressao_futura
                caminho = Path(self.previsoes.path).with_name("lambda_prospectivo_shadow.jsonl")
                resposta = relatorio_lambda_regressao_futura(caminho)
            except (OSError, RuntimeError, ValueError, TypeError, KeyError,
                    ArithmeticError, IndexError, OverflowError):
                resposta = (
                    "⚠️ Validação futura Lambda 50/50 indisponível. "
                    "O histórico, os modelos e as odds não foram alterados."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/lambda_regressao":
            if not owner_admin:
                return
            try:
                from lambda_regressao_shadow import relatorio_lambda_regressao
                caminho = Path(self.previsoes.path).with_name("lambda_prospectivo_shadow.jsonl")
                resposta = relatorio_lambda_regressao(caminho)
            except (OSError, RuntimeError, ValueError, TypeError, KeyError,
                    ArithmeticError, IndexError, OverflowError):
                resposta = (
                    "⚠️ Diagnóstico regressão lambda indisponível. "
                    "Sem alterações a modelos, odds, ROI ou CLV."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/lambda_segmentos":
            if not owner_admin:
                return
            try:
                from lambda_segmentos_shadow import relatorio_lambda_segmentos
                caminho = Path(self.previsoes.path).with_name("lambda_prospectivo_shadow.jsonl")
                resposta = relatorio_lambda_segmentos(caminho)
            except (OSError, RuntimeError, ValueError, TypeError, KeyError,
                    ArithmeticError, IndexError, OverflowError):
                resposta = (
                    "⚠️ Diagnóstico Lambda por segmentos indisponível. "
                    "Sem alterações a modelos, odds, ROI ou CLV."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/lambda_backtest":
            if not owner_admin:
                return
            try:
                from lambda_backtest_historico_shadow import relatorio_lambda_backtest
                caminho = Path(self.previsoes.path).with_name("lambda_prospectivo_shadow.jsonl")
                resposta = relatorio_lambda_backtest(caminho)
            except (OSError, RuntimeError, ValueError, TypeError, KeyError,
                    ArithmeticError, IndexError, OverflowError):
                resposta = (
                    "⚠️ Backtest histórico V1.4 indisponível. "
                    "Sem alterações a modelos, odds, ROI ou CLV."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/lambda_golos_nb":
            if not owner_admin:
                return
            try:
                from lambda_golos_nb_shadow import relatorio_lambda_golos_nb
                caminho = Path(self.previsoes.path).with_name("lambda_prospectivo_shadow.jsonl")
                resposta = relatorio_lambda_golos_nb(caminho)
            except (OSError, RuntimeError, ValueError, TypeError, KeyError,
                    ArithmeticError, IndexError, OverflowError):
                resposta = (
                    "⚠️ Comparação V1.4 Poisson/NB2 indisponível. "
                    "V1.2, V1.3, snapshots, odds, ROI e CLV intactos."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/lambda_golos":
            if not owner_admin:
                return
            try:
                from lambda_golos_shadow import relatorio_lambda_golos
                caminho = Path(self.previsoes.path).with_name("lambda_prospectivo_shadow.jsonl")
                resposta = relatorio_lambda_golos(caminho, self.previsoes)
            except (OSError, RuntimeError, ValueError, TypeError, KeyError,
                    ArithmeticError, IndexError, OverflowError):
                resposta = (
                    "⚠️ Auditoria Lambda Golos SHADOW indisponível. "
                    "Sem alterações à V1.2, V1.3, odds, ROI ou CLV."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/lambda_validacao":
            if not owner_admin:
                return
            try:
                from lambda_validacao_shadow import relatorio_lambda_validacao
                caminho = Path(self.previsoes.path).with_name("lambda_prospectivo_shadow.jsonl")
                resposta = relatorio_lambda_validacao(caminho)
            except (OSError, RuntimeError, ValueError, TypeError, KeyError,
                    ArithmeticError, IndexError, OverflowError):
                resposta = (
                    "⚠️ Validação futura Lambda indisponível. "
                    "Snapshots, odds, V1.2, V1.3, ROI e CLV intactos."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/lambda_robustez":
            if not owner_admin:
                return
            try:
                from lambda_robustez_shadow import relatorio_lambda_robustez
                caminho = Path(self.previsoes.path).with_name("lambda_prospectivo_shadow.jsonl")
                resposta = relatorio_lambda_robustez(caminho)
            except (OSError, RuntimeError, ValueError, TypeError, KeyError,
                    ArithmeticError, IndexError, OverflowError):
                resposta = (
                    "⚠️ Auditoria estatística Lambda indisponível. "
                    "Snapshots, odds, V1.2, V1.3, ROI e CLV intactos."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/lambda_recuperar":
            if not owner_admin:
                return
            try:
                from lambda_recuperar_shadow import relatorio_lambda_recuperar
                caminho = Path(self.previsoes.path).with_name("lambda_prospectivo_shadow.jsonl")
                resposta = relatorio_lambda_recuperar(caminho, argumentos)
            except (OSError, RuntimeError, ValueError, TypeError, KeyError,
                    ArithmeticError, IndexError, OverflowError):
                resposta = (
                    "⚠️ Recuperação histórica Lambda indisponível. "
                    "Snapshots, odds, V1.2, V1.3, ROI e CLV intactos."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/lambda_cobertura":
            if not owner_admin:
                return
            try:
                from lambda_cobertura_shadow import relatorio_lambda_cobertura
                caminho = Path(self.previsoes.path).with_name("lambda_prospectivo_shadow.jsonl")
                resposta = relatorio_lambda_cobertura(caminho, self.previsoes.dados)
            except (OSError, RuntimeError, ValueError, TypeError, KeyError,
                    ArithmeticError, IndexError, OverflowError):
                resposta = (
                    "⚠️ Auditoria Lambda SHADOW indisponível. "
                    "Resultados, previsões, odds, V1.2 e V1.3 intactos."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/v14_favoritismo":
            if not owner_admin:
                return
            try:
                from v14_favoritismo_shadow import relatorio_v14_favoritismo
                resposta = relatorio_v14_favoritismo(self.previsoes, argumentos)
            except (OSError, RuntimeError, ValueError, TypeError, KeyError,
                    ArithmeticError, IndexError, OverflowError):
                resposta = (
                    "⚠️ Diagnóstico V1.4 de favoritismo indisponível. "
                    "Previsões, odds, V1.2, V1.3, ROI e CLV intactos."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/v14_alertas":
            if not owner_admin:
                return
            try:
                from v14_alertas_shadow import relatorio_v14_alertas
                resposta = relatorio_v14_alertas(self.previsoes, argumentos)
            except (OSError, RuntimeError, ValueError, TypeError, KeyError,
                    ArithmeticError, IndexError, OverflowError):
                resposta = (
                    "⚠️ Alertas V1.4 SHADOW indisponíveis. "
                    "Histórico, odds, V1.2, V1.3, ROI e CLV intactos."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/v14_calibracao":
            if not owner_admin:
                return
            try:
                from v14_calibracao_temporal_shadow import relatorio_v14_calibracao_shadow
                resposta = relatorio_v14_calibracao_shadow(self.previsoes.dados)
            except (OSError, RuntimeError, ValueError, TypeError, KeyError, ArithmeticError, OverflowError):
                resposta = (
                    "⚠️ Análise temporal V1.4 SHADOW indisponível. "
                    "Previsões, odds, V1.3 e gate permanecem intactos."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/confianca_modelo":
            if not owner_admin:
                return
            try:
                from auditoria_confianca_v12_shadow import relatorio_confianca_modelo
                resposta = relatorio_confianca_modelo(self.previsoes.dados)
            except (OSError, RuntimeError, ValueError, TypeError, KeyError, ArithmeticError, OverflowError):
                resposta = (
                    "⚠️ Auditoria de confiança temporariamente indisponível. "
                    "Não houve alterações a resultados, odds, previsões ou V1.3."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/v13_calibracao":
            if not owner_admin:
                return
            try:
                from v13_calibracao_shadow import relatorio_calibracao_v13
                resposta = relatorio_calibracao_v13(self.previsoes)
            except (ValueError, TypeError, KeyError, ArithmeticError, OSError,
                    RuntimeError, IndexError, OverflowError):
                resposta = (
                    "⚠️ Calibracao V1.3 SHADOW indisponivel. "
                    "Nenhum snapshot, odd, CLV, ROI ou gate foi alterado."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/v13_mercados":
            if not owner_admin:
                return
            try:
                from v13_mercados_shadow import relatorio_mercados_v13
                resposta = relatorio_mercados_v13(self.previsoes)
            except (ValueError, TypeError, KeyError, ArithmeticError, OSError,
                    RuntimeError, IndexError, OverflowError):
                resposta = (
                    "⚠️ Auditoria de mercados V1.3 SHADOW indisponivel. "
                    "Nenhuma odd, CLV, previsao ou gate foi alterado."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/v14_under35":
            if not owner_admin:
                return
            try:
                from v14_under35_shadow import relatorio_v14_under35
                resposta = relatorio_v14_under35(self.previsoes, argumentos)
            except (OSError, RuntimeError, ValueError, TypeError, KeyError,
                    ArithmeticError, IndexError, OverflowError):
                resposta = (
                    "⚠️ Auditoria dos inputs Under 3.5 indisponível. "
                    "Sem alterações a V1.2, V1.3, odds, ROI, CLV ou gate."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/v13_cruzamento":
            if not owner_admin:
                return
            try:
                from v13_cruzamento_shadow import relatorio_cruzamento_v13
                resposta = relatorio_cruzamento_v13(self.previsoes, argumento=argumentos)
            except (ValueError, TypeError, KeyError, ArithmeticError, OSError,
                    RuntimeError, IndexError, OverflowError):
                resposta = (
                    "⚠️ Cruzamento V1.3 SHADOW indisponivel. "
                    "Sem consultas OddsPapi; coorte, odds e gate intactos."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/v13_robustez":
            if not owner_admin:
                return
            try:
                resposta = self._executar_v13_robustez()
            except (ValueError, TypeError, KeyError, ArithmeticError, OSError):
                resposta = (
                    "⚠️ Auditoria V1.3 Robustez indisponível. "
                    "Sem alterações às previsões, odds, gate ou histórico."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/v13_prova_preco":
            if not owner_admin:
                return
            try:
                from v13_prova_preco_shadow import relatorio_prova_preco_v13
                resposta = relatorio_prova_preco_v13(
                    self.previsoes, self._rastreio_odds, argumentos
                )
            except (OSError, RuntimeError, ValueError, TypeError, KeyError,
                    ArithmeticError, IndexError, OverflowError):
                resposta = (
                    "⚠️ Prova de preços/CLV V1.3 indisponível. "
                    "Nenhum fecho, odd, coorte ou modelo foi alterado."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/v13_idade_odds":
            if not owner_admin:
                return
            try:
                from auditoria_idade_odds_v13_shadow import relatorio_idade_odds_v13
                resposta = relatorio_idade_odds_v13(self.previsoes, argumento=argumentos)
            except (OSError, RuntimeError, ValueError, TypeError, KeyError,
                    ArithmeticError, IndexError, OverflowError):
                resposta = (
                    "⚠️ Diagnostico da idade das odds temporariamente indisponivel. "
                    "Zero pedidos API; historico e V1.3 intactos."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/v13_qualidade":
            if not owner_admin:
                return
            try:
                from auditoria_qualidade_v13_shadow import relatorio_qualidade_v13
                resposta = relatorio_qualidade_v13(self.previsoes)
            except (OSError, RuntimeError, ValueError, TypeError, KeyError,
                    ArithmeticError, IndexError):
                resposta = (
                    "⚠️ Auditoria de qualidade V1.3 indisponivel. "
                    "Zero HTTP, sem alterar modelo, snapshots, odds ou CLV."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/v13_impacto_frescura":
            if not owner_admin:
                return
            try:
                from auditoria_impacto_frescura_v13_shadow import relatorio_impacto_frescura_v13
                resposta = relatorio_impacto_frescura_v13(self.previsoes)
            except (OSError, RuntimeError, ValueError, TypeError, KeyError,
                    ArithmeticError, IndexError, OverflowError):
                resposta = (
                    "⚠️ Comparacao da idade das odds indisponivel. "
                    "Zero HTTP; V1.3 e historico intactos."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/v13_pendente":
            if not owner_admin:
                return
            try:
                from v13_pendente_shadow import relatorio_v13_pendente
                resposta = relatorio_v13_pendente(
                    self.previsoes, argumentos, sessao=self.session
                )
            except (OSError, RuntimeError, ValueError, TypeError, KeyError,
                    ArithmeticError, IndexError, OverflowError, requests.RequestException):
                resposta = (
                    "⚠️ Diagnóstico da entrada pendente indisponível. "
                    "V1.2, V1.3, snapshots, resultados e CLV intactos."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/v13_comercial":
            if not owner_admin:
                return
            try:
                resposta = self._executar_v13_comercial()
            except (ValueError, TypeError, KeyError, ArithmeticError):
                resposta = (
                    "Não foi possível gerar o gate comercial agora. "
                    "A V1.2, a SEL1 e os snapshots não foram alterados."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando in {"/lab_export", "/lab_status", "/lab_drift", "/lab_top5", "/lab_drift_segmentado", "/lab_platt_prospectivo"}:
            if not owner_admin:
                return
            try:
                if comando == "/lab_export":
                    resposta = self._executar_lab_export()
                elif comando == "/lab_status":
                    resposta = self._executar_lab_status()
                elif comando == "/lab_drift":
                    resposta = self._executar_lab_drift()
                elif comando == "/lab_drift_segmentado":
                    resposta = self._executar_lab_drift_segmentado()
                elif comando == "/lab_platt_prospectivo":
                    resposta = self._executar_lab_platt_prospectivo()
                else:
                    resposta = self._executar_lab_top5()
            except (
                requests.RequestException,
                RuntimeError,
                ValueError,
                TypeError,
                KeyError,
                ArithmeticError,
                OSError,
            ):
                resposta = (
                    "Não foi possível contactar o Research Lab agora. "
                    "A produção e os snapshots não foram alterados."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando in {"/cliente_add", "/cliente_del", "/clientes"}:
            if not owner_admin:
                return
            try:
                if comando == "/clientes":
                    resposta = self._executar_clientes_admin()
                elif comando == "/cliente_add":
                    partes = argumentos.split()
                    if len(partes) != 2:
                        raise ValueError("Usa /cliente_add USER_ID DIAS")
                    registo = self.acessos.adicionar(int(partes[0]), int(partes[1]))
                    validade = self.acessos.estado(registo["user_id"]).get("validade_ate")
                    resposta = (
                        "✅ CLIENTE PREMIUM ATIVADO\n"
                        f"🆔 {registo['user_id']}\n"
                        f"📅 Válido até: {self._formatar_validade_premium(validade)}"
                    )
                else:
                    partes = argumentos.split()
                    if len(partes) != 1:
                        raise ValueError("Usa /cliente_del USER_ID")
                    removido = self.acessos.remover(int(partes[0]))
                    resposta = (
                        f"✅ Acesso {partes[0]} desativado."
                        if removido
                        else f"ℹ️ Cliente {partes[0]} não estava registado."
                    )
            except (ValueError, TypeError, OSError):
                resposta = (
                    "Formato inválido. Usa /cliente_add USER_ID DIAS, "
                    "/cliente_del USER_ID ou /clientes."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando in {"/carteira", "/carteira_detalhe", "/clv", "/integridade", "/sync_valor"}:
            if not owner_admin:
                return
            try:
                if comando == "/carteira":
                    resposta = self._executar_carteira_shadow()
                elif comando == "/carteira_detalhe":
                    resposta = self._executar_carteira_detalhe(argumentos)
                elif comando == "/clv":
                    resposta = self._executar_clv()
                elif comando == "/integridade":
                    resposta = self._executar_integridade()
                else:
                    resposta = self._executar_sync_valor()
            except (
                requests.RequestException,
                RuntimeError,
                ValueError,
                TypeError,
                KeyError,
                ArithmeticError,
                OSError,
            ):
                resposta = (
                    "Não foi possível gerar a auditoria comercial agora. "
                    "A V1.2, a SEL1 e a odd inicial congelada não foram alteradas."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/estudo_jogo":
            # SHADOW só para OWNER/ADMIN; clientes não veem diagnósticos experimentais.
            if not owner_admin:
                return
            try:
                resposta = self._executar_estudo_jogo(argumentos)
            except (OSError, RuntimeError, ValueError, TypeError, KeyError, ArithmeticError):
                resposta = (
                    "🧠 ESTUDO DE JOGO — indisponível. "
                    "Sem alterações à V1.2, SEL1, V1.3, odds ou snapshots."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/odds_mercados":
            if not owner_admin:
                return
            self.enviar_mensagem(chat_id, self._executar_odds_mercados(argumentos))
            return

        if comando == "/odds_confronto":
            if not owner_admin:
                return
            self.enviar_mensagem(chat_id, self._executar_odds_confronto(argumentos))
            return

        if comando in {"/scout_agora", "/scout_hoje", "/scout_performance"}:
            if not owner_admin:
                return
            try:
                if comando == "/scout_agora":
                    resposta = self._executar_scout_agora()
                elif comando == "/scout_hoje":
                    resposta = self._executar_scout_hoje()
                else:
                    resposta = self._executar_scout_performance()
            except (OSError, RuntimeError, ValueError, TypeError, KeyError, requests.RequestException):
                resposta = "⚠️ SCOUT indisponivel, sem tocar nas previsoes oficiais."
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/mercado_ref_diag":
            if not owner_admin:
                return
            self.enviar_mensagem(chat_id, self._executar_mercado_ref_diag(argumentos))
            return

        if comando == "/mercado_ref":
            if not owner_admin:
                return
            self.enviar_mensagem(chat_id, self._executar_mercado_ref(argumentos))
            return

        if comando == "/fonte_alt":
            if not owner_admin:
                return
            self.enviar_mensagem(chat_id, self._executar_fonte_alt(argumentos))
            return

        if comando == "/odds_payload_audit":
            if not owner_admin:
                return
            self.enviar_mensagem(chat_id, self._executar_odds_payload_audit(argumentos))
            return

        if comando == "/odds_nomes":
            if not owner_admin:
                return
            self.enviar_mensagem(chat_id, self._executar_odds_nomes(argumentos))
            return

        if comando == "/odds_investigar":
            if not owner_admin:
                return
            resposta = self._executar_odds_investigar(argumentos)
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/odds_falhas":
            if not owner_admin:
                return
            try:
                resposta = self._executar_odds_falhas(argumentos)
            except (OSError, RuntimeError, ValueError, TypeError, KeyError, ArithmeticError):
                resposta = (
                    "🔎 FALHAS DE ODDS — rastreio local indisponível. "
                    "Zero consultas externas; snapshots e modelo intactos."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando == "/odds_cobertura":
            if not owner_admin:
                return
            try:
                resposta = self._executar_odds_cobertura()
            except (OSError, RuntimeError, ValueError, TypeError, KeyError):
                resposta = (
                    "🧭 COBERTURA ODDS — historico local indisponivel. "
                    "Sem consultas de rede; V1.2 e V1.3 intactas."
                )
            self.enviar_mensagem(chat_id, resposta)
            return

        if comando in {"/valor", "/odds_status"}:
            if not owner_admin:
                return
            try:
                resposta = (
                    self._executar_valor()
                    if comando == "/valor"
                    else self._executar_odds_status()
                )
            except (
                requests.RequestException,
                RuntimeError,
                ValueError,
                TypeError,
                KeyError,
                ArithmeticError,
            ) as exc:
                if comando == "/valor":
                    resposta = (
                        "Não foi possível consultar as odds atuais. "
                        "As previsões e as odds congeladas não foram alteradas."
                    )
                else:
                    resposta = self._diagnostico_erro_conta_odds(exc)
            self.enviar_mensagem(chat_id, resposta)
            return

        super().processar_comando(chat_id, texto, user_id, update_id)

    def _executar_cobertura(self):
        base = super()._executar_cobertura()
        estatisticas = self.analisador.estatisticas
        diagnosticos = dict(getattr(estatisticas, "diagnostico_base", {}) or {})
        formas = dict(getattr(estatisticas, "_formas_globais", {}) or {})
        erros_forma = dict(getattr(estatisticas, "ultimo_erros_forma", {}) or {})
        diagnostico_formas = dict(
            getattr(estatisticas, "diagnostico_forma_global", {}) or {}
        )
        if not diagnosticos and not formas and not erros_forma and not diagnostico_formas:
            return base

        linhas = []
        if diagnosticos:
            linhas.extend(["", "🔬 Base histórica taças/UEFA:"])
            for codigo, diag in sorted(diagnosticos.items()):
                if not isinstance(diag, dict):
                    continue
                jogos = int(diag.get("jogos") or 0)
                fonte = str(diag.get("fonte") or "-")
                if fonte in {"cache", "cache_sofascore"}:
                    origem = "SofaScore cache" if fonte == "cache_sofascore" else "cache"
                    linhas.append(f"• {codigo}: {jogos} jogos | {origem}")
                    continue
                if fonte == "sofascore":
                    paginas = int(diag.get("paginas") or 0)
                    linhas.append(
                        f"• {codigo}: {jogos} jogos | SofaScore | páginas {paginas}"
                    )
                    continue
                if fonte == "sofascore_indisponivel":
                    motivo = str(diag.get("motivo") or "sem detalhe")
                    linhas.append(
                        f"• {codigo}: 0 jogos | SofaScore indisponível | {motivo}"
                    )
                    continue
                if fonte in {"espn_team_schedules", "cache_espn_equipas"}:
                    equipas = int(diag.get("equipas") or 0)
                    temporada = str(diag.get("temporada") or "-")
                    origem = (
                        "ESPN calendários de equipa"
                        if fonte == "espn_team_schedules"
                        else "ESPN calendários de equipa (cache)"
                    )
                    linhas.append(
                        f"• {codigo}: {jogos} jogos | {origem} | "
                        f"{equipas} equipas | temporada {temporada}"
                    )
                    continue
                if fonte == "sofa_e_espn_equipas_indisponiveis":
                    motivo = str(diag.get("motivo") or "sem detalhe")
                    linhas.append(
                        f"• {codigo}: 0 jogos | fontes históricas indisponíveis | {motivo}"
                    )
                    continue

                blocos = int(diag.get("blocos") or 0)
                ok = int(diag.get("blocos_ok") or 0)
                falhas = int(diag.get("blocos_falha") or 0)
                motivos = ", ".join(str(x) for x in (diag.get("motivos") or []))
                extra = f" | {motivos}" if motivos else ""
                linhas.append(
                    f"• {codigo}: {jogos} jogos | blocos OK {ok}/{blocos} | "
                    f"falhas {falhas}{extra}"
                )

        if formas or erros_forma or diagnostico_formas:
            suficientes = sum(1 for jogos in formas.values() if len(jogos or []) >= 4)
            insuficientes = sum(1 for jogos in formas.values() if len(jogos or []) < 4)
            linhas.extend([
                "",
                "⚙️ Forma recente multicompetição:",
                f"• Equipas com ≥4 jogos: {suficientes} | insuficientes: {insuficientes} | erros: {len(erros_forma)}",
            ])
            if erros_forma:
                contagem = Counter(str(motivo or "indisponível") for motivo in erros_forma.values())
                resumo = ", ".join(f"{motivo} ×{n}" for motivo, n in sorted(contagem.items()))
                linhas.append(f"• Falhas: {resumo}")

            melhores = []
            for diag in diagnostico_formas.values():
                if not isinstance(diag, dict):
                    continue
                tentativas = [
                    t for t in (diag.get("tentativas") or [])
                    if isinstance(t, dict) and "eventos" in t
                ]
                if not tentativas:
                    continue
                melhores.append(max(
                    tentativas,
                    key=lambda t: (
                        int(t.get("normalizados") or 0),
                        int(t.get("concluidos") or 0),
                        int(t.get("eventos") or 0),
                    ),
                ))
            if melhores:
                eventos = sum(int(t.get("eventos") or 0) for t in melhores)
                concluidos = sum(int(t.get("concluidos") or 0) for t in melhores)
                normalizados = sum(int(t.get("normalizados") or 0) for t in melhores)
                rotas = Counter(str(t.get("rota") or "-") for t in melhores)
                resumo_rotas = ", ".join(
                    f"{rota} ×{n}" for rota, n in sorted(rotas.items())
                )
                linhas.append(
                    f"• Melhor resposta/equipa: {eventos} eventos | {concluidos} concluídos | {normalizados} normalizados"
                )
                linhas.append(f"• Rotas: {resumo_rotas}")

        return base + "\n" + "\n".join(linhas)


def main():
    logging.basicConfig(level=logging.INFO)
    try:
        buscador = BuscadorJogosEnriquecido()
        estatisticas = EstatisticasFormaWeb()
        analisador = AnalisadorInteligenteEnriquecido(
            buscador_jogos=buscador,
            estatisticas=estatisticas,
        )
        BotPremiumDiarioCompeticoes(
            buscador=buscador,
            analisador=analisador,
            previsoes=RegistoPrevisoesDiario(),
            legacy_auto=os.getenv("LEGACY_AUTO_ENABLED", "0") == "1",
        ).buscar_atualizacoes()
    except Exception as erro:
        # Apenas classe da excecao e localizacao do codigo; nunca valores,
        # argumentos, caminhos completos ou traceback com credenciais.
        import traceback
        from pathlib import PurePath
        frames = traceback.extract_tb(erro.__traceback__)
        local = frames[-1] if frames else None
        ficheiro = PurePath(local.filename).name if local else "desconhecido"
        linha = local.lineno if local else 0
        logging.error(
            "Arranque interrompido | tipo=%s | modulo=%s | linha=%s "
            "| detalhes omitidos para proteger credenciais.",
            type(erro).__name__, ficheiro, linha,
        )
        raise SystemExit(1)


if __name__ == "__main__":
    main()
