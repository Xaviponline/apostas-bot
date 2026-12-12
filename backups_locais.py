"""Copias de seguranca locais, auditaveis e de restauro exclusivamente manual.

Copia apenas ficheiros de estado em /data para pastas com hash SHA-256. Nao
altera fontes, snapshots, cotacoes nem dados dos clientes. Copias neste
mesmo volume NAO protegem contra perda/corrupcao do proprio volume Railway.
"""
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
import gzip
import zlib
import hashlib
import sqlite3
from contextlib import closing
from time import monotonic
import json
import os
import re
import shutil
import tempfile


TZ = ZoneInfo("Europe/Lisbon")


class CopiasSeguranca:
    RETER_DIAS = 14
    MIN_HORA = (9, 15)
    LIMITE_FICHEIRO = 30 * 1024 * 1024
    LIMITE_TOTAL = 50 * 1024 * 1024
    FICHEIROS = (
        "previsoes_premium.json",
        "apostas_historico.json",
        "acessos_premium.json",
        "analise_diaria_auto.json",
        "odds_pedidos.json",
        "odds_cobertura.json",
        "odds_verificacoes.json",
        "clv_avisos.json",
        "odds_rastreio.jsonl",
        "analise_diaria_auto_tentativas.json",
        "rotinas_diarias_estado.json",
        "alertas_prejogo_owner.json",
        "clv_tentativas.json",
        "lambda_prospectivo_shadow.jsonl",
        "lambda_prospectivo_resultados.jsonl",
        "scout_shadow.json",
        "fonte_alt_shadow.sqlite3",
        "af_b1_shadow.sqlite3",
        "af_mapa_shadow.sqlite3",
        "af_h_shadow.sqlite3",
        "af_r3_recovery_shadow.sqlite3",
        "af_r4_quotes_shadow.sqlite3",
        "af_r4_near_shadow.sqlite3",
        "af_p1_shadow.sqlite3",
        "af_p1_lacunas_shadow.sqlite3",
        "af_p1_aliases_shadow.sqlite3",
        "af_a2_shadow.sqlite3",
        "af_f1_shadow.sqlite3",
        "af_p2_shadow.sqlite3",
        "af_xg2_shadow.sqlite3",
        "af_xg3_shadow.sqlite3",
        "af_xg2e_shadow.sqlite3",
        "af_xg3e_shadow.sqlite3",
        "af_r3_e2_audit_shadow.sqlite3",
        "af_r3_rc1_shadow.sqlite3",
        "af_av2_shadow.sqlite3",
        "af_native_reference_shadow.sqlite3",
    )

    def __init__(self, pasta):
        self.pasta = Path(pasta) if pasta is not None else None
        self.destino = self.pasta / "backups_locais" if self.pasta is not None else None

    @staticmethod
    def _agora(agora=None):
        dt = agora or datetime.now(TZ)
        if dt.tzinfo is None or dt.utcoffset() is None:
            raise ValueError("Hora sem fuso horario")
        return dt.astimezone(TZ)

    @staticmethod
    def _hash(dados):
        return hashlib.sha256(dados).hexdigest()

    def _nomes(self):
        if self.destino is None or not self.destino.is_dir():
            return []
        return sorted(
            [p for p in self.destino.iterdir()
             if p.is_dir() and not p.is_symlink() and re.fullmatch(r"20\d{2}-\d{2}-\d{2}", p.name)],
            key=lambda p: p.name, reverse=True,
        )

    @staticmethod
    def _escrever(path, dados):
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(dados)
            f.flush()
            os.fsync(f.fileno())

    @classmethod
    def _ler_gzip(cls, path, size):
        if path.is_symlink() or not path.is_file() or path.stat().st_size > cls.LIMITE_FICHEIRO:
            raise ValueError("Copia compactada insegura")
        if type(size) is not int or not 0 <= size <= cls.LIMITE_FICHEIRO:
            raise ValueError("Tamanho de copia invalido")
        try:
            with gzip.open(path,"rb") as stream:
                dados=stream.read(size+1)
        except (EOFError,zlib.error) as exc:
            raise ValueError("Copia gzip invalida") from exc
        if len(dados)!=size:
            raise ValueError("Tamanho de copia compactada invalido")
        return dados

    @classmethod
    def ler_copia(cls, pasta, nome, meta):
        """Read original logical bytes from either legacy raw or gzip copy."""
        if nome not in cls.FICHEIROS:
            raise ValueError("Ficheiro fora da allowlist")
        pasta=Path(pasta)
        raw=pasta/nome
        gz=pasta/(nome+".gz")
        size=meta["bytes"]
        if pasta.is_symlink() or raw.is_symlink() or gz.is_symlink():
            raise ValueError("Caminho inseguro")
        if type(size) is not int or not 0 <= size <= cls.LIMITE_FICHEIRO:
            raise ValueError("Tamanho de copia invalido")
        if raw.exists():
            if not raw.is_file() or raw.stat().st_size!=size:
                raise ValueError("Copia original invalida")
            with raw.open("rb") as stream:
                dados=stream.read(size+1)
        else:
            dados=cls._ler_gzip(gz,size)
        if len(dados)!=size or cls._hash(dados)!=meta["sha256"]:
            raise ValueError("SHA-256 invalido")
        return dados

    @staticmethod
    def _sync_dir(path):
        fd=os.open(path,os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    def _compactar_antigas(self, hoje):
        """At most one historical folder per tick; never touch live files.
        A raw file is removed only after its durable gzip round-trip matches
        the original manifest. A crash leaves at least one valid copy.
        """
        for pasta in self._nomes():
            if pasta.name>=hoje or not any(p.is_file() and not p.is_symlink() and p.name in self.FICHEIROS and p.stat().st_size>=4096 for p in pasta.iterdir()) or not self.validar(pasta):
                continue
            manifest=json.loads((pasta/"manifest.json").read_text(encoding="utf-8"))
            mudou=False
            for nome,meta in manifest["ficheiros"].items():
                raw=pasta/nome
                gz=pasta/(nome+".gz")
                if not raw.is_file() or raw.is_symlink() or gz.is_symlink() or meta["bytes"]<4096:
                    continue
                dados=self.ler_copia(pasta,nome,meta)
                if gz.exists():
                    if self._ler_gzip(gz,meta["bytes"])!=dados:
                        raise ValueError("Copia compactada existente diverge; original preservado")
                else:
                    compactado=gzip.compress(dados,compresslevel=6,mtime=0)
                    if len(compactado)>=len(dados)*0.9:
                        continue
                    fd,tmp=tempfile.mkstemp(prefix=".compact_",dir=pasta)
                    try:
                        with os.fdopen(fd,"wb") as stream:
                            stream.write(compactado)
                            stream.flush()
                            os.fsync(stream.fileno())
                        if self._ler_gzip(Path(tmp),meta["bytes"])!=dados:
                            raise ValueError("Falha na verificacao gzip")
                        os.replace(tmp,gz)
                    finally:
                        if os.path.exists(tmp):os.unlink(tmp)
                self._sync_dir(pasta)
                if self._ler_gzip(gz,meta["bytes"])!=dados:
                    raise ValueError("Falha na verificacao final gzip")
                raw.unlink()
                self._sync_dir(pasta)
                mudou=True
            if mudou:
                return True
        return False

    @classmethod
    def _copiar_sqlite(cls, origem, alvo):
        """SQLite online backup includes committed WAL data, not raw sidecars."""
        deadline=monotonic()+3
        def progress(status,remaining,total):
            if monotonic()>deadline or total*page_size>cls.LIMITE_FICHEIRO:
                raise RuntimeError("Backup SQLite excedeu limite de tempo/tamanho")
        with closing(sqlite3.connect(origem.resolve().as_uri()+"?mode=ro",uri=True,timeout=1)) as src:
            page_size=src.execute("PRAGMA page_size").fetchone()[0]
            pages=src.execute("PRAGMA page_count").fetchone()[0]
            if page_size*pages>cls.LIMITE_FICHEIRO:
                raise RuntimeError("Backup SQLite demasiado grande")
            with closing(sqlite3.connect(str(alvo),timeout=1)) as dst:
                src.backup(dst,pages=128,progress=progress,sleep=.05)
                dst.execute("PRAGMA journal_mode=DELETE")
                if dst.execute("PRAGMA quick_check").fetchall()!=[("ok",)]:
                    raise RuntimeError("Integridade SQLite invalida")
        os.chmod(alvo,0o600)
        with alvo.open("rb") as stream:
            os.fsync(stream.fileno())
        if alvo.stat().st_size>cls.LIMITE_FICHEIRO:
            raise RuntimeError("Backup SQLite demasiado grande")
        return alvo.read_bytes()

    def validar(self, pasta):
        pasta = Path(pasta)
        if pasta.is_symlink() or self.destino is None or self.destino.is_symlink():
            return False
        try:
            mf=pasta/"manifest.json"
            if mf.is_symlink() or not mf.is_file() or mf.stat().st_size>1024*1024:
                return False
            m = json.loads(mf.read_text(encoding="utf-8"))
            if not isinstance(m, dict) or not isinstance(m.get("ficheiros"), dict):
                return False
            if not m["ficheiros"] or "previsoes_premium.json" not in m["ficheiros"]:
                return False
            total=0
            for nome, meta in m["ficheiros"].items():
                dados=self.ler_copia(pasta,nome,meta)
                total+=len(dados)
                if total>self.LIMITE_TOTAL:
                    return False
                if nome.endswith(".json"):
                    json.loads(dados)
            return True
        except (OSError, EOFError, ValueError, TypeError, KeyError, json.JSONDecodeError):
            return False

    def executar_se_devido(self, agora=None):
        if self.pasta is None:
            return False
        dt = self._agora(agora)
        if (dt.hour, dt.minute) < self.MIN_HORA:
            return False
        if self.pasta.is_symlink():
            raise RuntimeError("Pasta de estado nao pode ser symlink")
        if not self.pasta.is_dir():
            raise RuntimeError("Volume de dados indisponivel")
        if self.destino.is_symlink():
            raise RuntimeError("Pasta de backup insegura")
        self.destino.mkdir(mode=0o700, parents=True, exist_ok=True)
        alvo = self.destino / dt.date().isoformat()
        if alvo.exists():
            if not self.validar(alvo):
                raise RuntimeError("Backup existente invalido; nao foi substituido")
            self._compactar_antigas(dt.date().isoformat())
            return False

        temp = Path(tempfile.mkdtemp(prefix=".backup_em_curso_", dir=self.destino))
        os.chmod(temp, 0o700)
        try:
            manifest = {
                "versao": 1,
                "data": dt.date().isoformat(),
                "criado_em": dt.isoformat(),
                "ficheiros": {},
                "nota": "Copia local no mesmo volume; restauro apenas manual",
            }
            total = 0
            for nome in self.FICHEIROS:
                origem = self.pasta / nome
                if not origem.exists():
                    if nome == "previsoes_premium.json":
                        raise RuntimeError("Ficheiro essencial de previsoes em falta")
                    continue
                if origem.is_symlink() or not origem.is_file():
                    raise RuntimeError("Origem do backup invalida")
                if origem.stat().st_size > self.LIMITE_FICHEIRO:
                    raise RuntimeError("Backup ultrapassou limite por ficheiro")
                if nome.endswith(".sqlite3"):
                    try:
                        dados=self._copiar_sqlite(origem,temp/nome)
                    except sqlite3.Error as exc:
                        raise RuntimeError("Backup SQLite indisponivel; originais intactos") from exc
                else:
                    dados=origem.read_bytes()
                total += len(dados)
                if total > self.LIMITE_TOTAL:
                    raise RuntimeError("Backup ultrapassou limite de tamanho")
                if nome.endswith(".json"):
                    json.loads(dados)
                if not nome.endswith(".sqlite3"):
                    self._escrever(temp / nome, dados)
                manifest["ficheiros"][nome] = {
                    "bytes": len(dados), "sha256": self._hash(dados)
                }
            self._escrever(
                temp / "manifest.json",
                json.dumps(manifest, sort_keys=True, ensure_ascii=False, indent=2).encode("utf-8"),
            )
            if not self.validar(temp):
                raise RuntimeError("Verificacao SHA-256 falhou")
            self._sync_dir(temp)
            os.replace(temp, alvo)
            self._sync_dir(self.destino)
        finally:
            if temp.exists():
                shutil.rmtree(temp)
        for antigo in self._nomes()[self.RETER_DIAS:]:
            if not self.validar(antigo):
                continue
            m=json.loads((antigo/"manifest.json").read_text(encoding="utf-8"))
            permitidos={"manifest.json",*m["ficheiros"],*(n+".gz" for n in m["ficheiros"])}
            if any(p.name not in permitidos or p.is_symlink() or not p.is_file() for p in antigo.iterdir()):
                continue
            shutil.rmtree(antigo)
        self._compactar_antigas(dt.date().isoformat())
        return True

    def relatorio(self, agora=None):
        if self.destino is None:
            return "💾 BACKUPS — sem volume persistente; indisponiveis."
        nomes = self._nomes()
        ultimo = nomes[0] if nomes else None
        valido = self.validar(ultimo) if ultimo else None
        hoje = self._agora(agora).date().isoformat()
        sqlite_atuais={n for n in self.FICHEIROS if n.endswith(".sqlite3") and (self.pasta/n).is_file()}
        sqlite_copiadas=set()
        if valido:
            m=json.loads((ultimo/"manifest.json").read_text(encoding="utf-8"))
            sqlite_copiadas=sqlite_atuais.intersection(m["ficheiros"])
        compactadas=sum(1 for p in nomes if any(p.glob("*.gz")))
        return "\n".join([
            "💾 COPIAS DE SEGURANCA — VOLUME LOCAL",
            f"Hoje: {hoje}",
            f"Ultimo backup: {ultimo.name if ultimo else 'nenhum'}",
            f"Integridade SHA-256: {'✅ VALIDA' if valido else '🔴 FALHA' if ultimo else '⚪ SEM BACKUP'}",
            f"Copias retidas: {len(nomes)} (alvo {self.RETER_DIAS}; invalidas preservadas)",
            f"Pastas com compactacao verificada: {compactadas}",
            f"SQLite atuais incluidas na ultima copia: {len(sqlite_copiadas)}/{len(sqlite_atuais)}",
            "Cada SQLite e copiada com a API de backup online; instantes entre ficheiros podem diferir.",
            "Execucao: 1 vez/dia apos 09:15, hora de Portugal",
            "🔒 Apenas leitura do historico; restauro manual, nunca automatico.",
            "⚠️ COPIA NO MESMO VOLUME: nao substitui backup externo nem snapshots nativos Railway.",
            "ℹ️ /backup_status nao faz consultas OddsPapi.",
        ])
