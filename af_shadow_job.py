"""Single in-process worker for independent AF-only diagnostics.

Worker never touches Telegram, OddsPapi or official state. H cohort jobs may
write only their dedicated SQLite database. The polling
thread acknowledges commands, drains the result and handles all Telegram I/O.
A deploy can interrupt a diagnostic; no queued work is persisted or replayed.
"""
from concurrent.futures import ThreadPoolExecutor
from time import monotonic
import logging


class AFShadowJob:
    def __init__(self):
        self._executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix="af-shadow")
        self._future=None
        self._chat=None
        self._nome=None
        self._inicio=None
        self._resposta=None

    @property
    def ocupado(self):
        return self._future is not None

    def iniciar(self,chat,nome,funcao,enviar):
        """Only called on polling thread; no queue and no duplicate runs."""
        if self.ocupado:
            enviar(chat,"⏳ Já existe um teste API-Football SHADOW em curso. Não foi iniciada outra consulta.")
            return False
        enviar(chat,f"⏳ {nome}: comando recebido. O resultado será enviado quando terminar.")
        self._inicio=monotonic()
        self._chat=chat
        self._nome=nome
        self._future=self._executor.submit(funcao)
        return True

    def entregar(self,enviar):
        """Only called on polling thread; retain result if Telegram send fails."""
        if not self.ocupado or not self._future.done():
            return False
        if self._resposta is None:
            try:
                resultado=self._future.result()
            except Exception as exc:
                logging.warning("AF_SHADOW | falha tipo=%s",type(exc).__name__)
                resultado="⚠️ Teste SHADOW indisponível. Sem alterações ao modelo ou histórico oficial."
            self._resposta=f"{resultado}\n⏱️ Tempo até recolha do resultado: {monotonic()-self._inicio:.1f}s"
        enviar(self._chat,self._resposta)
        self._future=None
        self._chat=self._nome=self._inicio=self._resposta=None
        return True

    def fechar(self):
        self._executor.shutdown(wait=True)
