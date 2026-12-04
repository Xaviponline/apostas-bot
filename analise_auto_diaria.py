"""Execucao diaria idempotente da analise premium, sem tocar no modelo.

O job corre na janela matinal e em quatro janelas de recuperação limitadas,
uma conclusão por data local em Europe/Lisbon.
O estado fica junto dos snapshots no volume persistente. Em caso de erro,
ha retry limitado; se o marcador estiver corrompido, falha fechado.
"""
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import json
import logging
import os
import tempfile


TZ_PORTUGAL = ZoneInfo("Europe/Lisbon")


class AgendadorAnaliseDiaria:
    INICIO = time(9, 0)
    FIM = time(22, 0)
    FIM_MANHA = time(10, 0)
    RECUPERACAO = (10, 13, 16, 19)
    INTERVALO_RETRY = timedelta(minutes=10)

    def __init__(self, path=None):
        self.path = Path(path) if path else None
        self._ultima_tentativa = None
        self.retry_path = self.path.with_name(self.path.name + '.tentativas') if self.path else None

    @staticmethod
    def _local(agora=None):
        momento = agora if agora is not None else datetime.now(TZ_PORTUGAL)
        if momento.tzinfo is None or momento.utcoffset() is None:
            raise ValueError("Instante de analise sem fuso horario.")
        return momento.astimezone(TZ_PORTUGAL)

    def _ler_estado(self):
        if self.path is None:
            return {}
        try:
            if not self.path.exists():
                return {}
            estado = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(estado, dict) or not isinstance(estado.get("data"), str):
                raise ValueError("Marcador de analise invalido.")
            return estado
        except (OSError, ValueError, TypeError) as exc:
            # Nunca apagar/sobrescrever um marcador ilegivel; evita reexecucoes indevidas.
            raise RuntimeError("Marcador de analise diaria indisponivel.") from exc

    @classmethod
    def _slot(cls, momento):
        h = momento.time().replace(tzinfo=None)
        if not cls.INICIO <= h < cls.FIM:
            return None
        if h < cls.FIM_MANHA:
            return f"09:{momento.minute // 10 * 10:02d}"
        return f"{max(v for v in cls.RECUPERACAO if v <= momento.hour):02d}:00"

    def _ler_tentativas(self, momento):
        if not self.retry_path or not self.retry_path.exists():
            return []
        try:
            d = json.loads(self.retry_path.read_text(encoding="utf-8"))
            if not isinstance(d, dict) or not isinstance(d.get("data"), str):
                raise ValueError("Marcador inválido")
            slots = d.get("slots")
            validos = {f"09:{m:02d}" for m in range(0,60,10)} | {f"{h:02d}:00" for h in self.RECUPERACAO}
            if not isinstance(slots, list) or not all(isinstance(s,str) and s in validos for s in slots) or len(slots) != len(set(slots)):
                raise ValueError("Tentativas inválidas")
            if d["data"] > momento.date().isoformat():
                raise ValueError("Marcador futuro")
            return slots if d["data"] == momento.date().isoformat() else []
        except (OSError,ValueError,TypeError):
            raise RuntimeError("Marcador de tentativas indisponível") from None

    def _reclamar(self, momento):
        slots = self._ler_tentativas(momento)
        slot = self._slot(momento)
        if slot is None or slot in slots:
            return False
        self._guardar_json(self.retry_path, {"data":momento.date().isoformat(),"slots":slots+[slot]})
        return True

    def devido(self, agora=None):
        if self.path is None:
            return False
        momento = self._local(agora)
        if not self.INICIO <= momento.time().replace(tzinfo=None) < self.FIM:
            return False
        if (
            self._ultima_tentativa is not None
            and self._ultima_tentativa.date() == momento.date()
            and momento - self._ultima_tentativa < self.INTERVALO_RETRY
        ):
            return False
        try:
            estado = self._ler_estado()
        except RuntimeError:
            logging.warning("ANALISE_AUTO | marcador indisponivel; execucao suspensa")
            return False
        if estado.get("data", "") >= momento.date().isoformat():
            return False
        try:
            return self._slot(momento) not in self._ler_tentativas(momento)
        except RuntimeError:
            logging.warning("ANALISE_AUTO | marcador de tentativas indisponivel; execucao suspensa")
            return False

    def _guardar_sucesso(self, momento):
        if self.path is None:
            raise RuntimeError("Sem volume persistente para analise diaria.")
        marcador = {
            "data": momento.date().isoformat(),
            "executada_em": momento.isoformat(),
            "modo": "automatico",
        }
        self._guardar_json(self.path, marcador)

    @staticmethod
    def _guardar_json(path, marcador):
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporario = tempfile.mkstemp(prefix=".analise_auto_", dir=str(path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as ficheiro:
                json.dump(marcador, ficheiro, ensure_ascii=False, sort_keys=True)
                ficheiro.flush()
                os.fsync(ficheiro.fileno())
            os.replace(temporario, path)
        finally:
            if os.path.exists(temporario):
                os.unlink(temporario)

    def executar_se_devido(self, acao, agora=None):
        """Regista sucesso apenas apos a analise terminar.

        A propria analise protege os snapshots contra reescrita, mesmo se houver
        reinicio do processo entre o registo das previsoes e este marcador.
        """
        momento = self._local(agora)
        if not self.devido(momento):
            return False
        self._ultima_tentativa = momento
        try:
            if not self._reclamar(momento):
                return False
            acao()
            self._guardar_sucesso(momento)
            logging.info("ANALISE_AUTO | analise diaria concluida em %s", momento.date().isoformat())
            return True
        except Exception as exc:
            # A falha nao bloqueia Telegram, ODDS_AUTO ou CLV_AUTO.
            logging.warning("ANALISE_AUTO | falha (%s); nova tentativa em janela permitida", type(exc).__name__)
            return False

    def relatorio(self, agora=None):
        momento = self._local(agora)
        if self.path is None:
            estado = "⚪ Indisponivel: previsoes sem volume persistente"
        else:
            try:
                marcador = self._ler_estado()
                if marcador.get("data") == momento.date().isoformat():
                    estado = "🟢 Analise automatica de hoje concluida"
                else:
                    estado = "🕘 A aguardar janela diaria, ou nova tentativa"
            except RuntimeError:
                marcador = {}
                estado = "🟠 Marcador ilegivel: execucao automatica suspensa"
        tentativas = "n/a"
        if self.path:
            try:
                tentativas = str(len(self._ler_tentativas(momento))) + "/10"
            except RuntimeError:
                estado = "🟠 Marcador de tentativas ilegível: execução suspensa"
        ultima = marcador.get("executada_em", "ainda sem execucoes") if self.path else "n/a"
        return "\n".join([
            "🕘 ANALISE DIARIA AUTOMATICA",
            "Horario: 09:00–10:00; recuperação 10–13, 13–16, 16–19, 19–22 (Portugal)",
            "Frequencia: no maximo uma analise concluida por dia",
            f"Estado: {estado}",
            f"Ultima execucao automatica: {ultima}",
            f"Tentativas reclamadas hoje: {tentativas} (persistentes após reinício)",
            "Falhas: até seis tentativas matinais; uma por janela de recuperação, sem repetir após sucesso.",
            "🔒 Sem alteracoes ao modelo V1.2, ranking, SEL1 ou protocolo V1.3.",
            "ℹ️ Consulta local: sem gastos na OddsPapi.",
        ])
