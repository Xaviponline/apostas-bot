"""Local compression and SQLite recovery without touching production data."""
import gzip
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime,timedelta
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo
from zipfile import ZipFile
from io import BytesIO

from backups_locais import CopiasSeguranca
from backup_externo import BackupExterno

NOW=datetime(2030,1,10,10,tzinfo=ZoneInfo("Europe/Lisbon"))

class CompactTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.data=json.dumps({"previsoes":[{"jogo":"A vs B"}]*1000}).encode()
        (self.root/"previsoes_premium.json").write_bytes(self.data)
        self.b=CopiasSeguranca(self.root)
    def test_compress_old_copy_preserves_manifest_and_raw_restore(self):
        self.assertTrue(self.b.executar_se_devido(NOW-timedelta(days=1)))
        old=self.b.destino/"2030-01-09"
        m=(old/"manifest.json").read_bytes()
        self.assertTrue(self.b.executar_se_devido(NOW))
        self.assertFalse((old/"previsoes_premium.json").exists())
        self.assertTrue((old/"previsoes_premium.json.gz").is_file())
        self.assertLess((old/"previsoes_premium.json.gz").stat().st_size,len(self.data)/2)
        self.assertEqual((old/"manifest.json").read_bytes(),m)
        self.assertTrue(self.b.validar(old))
        self.assertEqual((self.root/"previsoes_premium.json").read_bytes(),self.data)
        blob,manifest=BackupExterno(self.b,env={})._zip_local(old)
        with ZipFile(BytesIO(blob)) as z:
            self.assertEqual(z.read("previsoes_premium.json"),self.data)
        self.assertEqual(len(self.b._nomes()),2)
        self.assertFalse(self.b.executar_se_devido(NOW))
    def test_corrupt_gzip_does_not_remove_raw(self):
        self.b.executar_se_devido(NOW-timedelta(days=1))
        old=self.b.destino/"2030-01-09"
        (old/"previsoes_premium.json.gz").write_bytes(gzip.compress(b"not original"))
        with self.assertRaises(ValueError):
            self.b._compactar_antigas("2030-01-10")
        self.assertEqual((old/"previsoes_premium.json").read_bytes(),self.data)
        self.assertTrue(self.b.validar(old))
    def test_failed_compression_does_not_remove_raw(self):
        self.b.executar_se_devido(NOW-timedelta(days=1))
        old=self.b.destino/"2030-01-09"
        with patch("backups_locais.os.replace",side_effect=OSError("disk")):
            with self.assertRaises(OSError):
                self.b._compactar_antigas("2030-01-10")
        self.assertTrue(self.b.validar(old))
        self.assertEqual((old/"previsoes_premium.json").read_bytes(),self.data)
    def test_sqlite_online_backup_includes_committed_wal(self):
        dbpath=self.root/"af_r3_recovery_shadow.sqlite3"
        with closing(sqlite3.connect(dbpath)) as src:
            src.execute("PRAGMA journal_mode=WAL")
            src.execute("CREATE TABLE sample(id INTEGER)")
            src.commit()
            src.execute("INSERT INTO sample VALUES(42)")
            src.commit()
            self.assertTrue(Path(str(dbpath)+"-wal").exists())
            self.b.executar_se_devido(NOW)
            out=self.b.destino/"2030-01-10"/dbpath.name
            with closing(sqlite3.connect(out.resolve().as_uri()+"?mode=ro",uri=True)) as dst:
                self.assertEqual(dst.execute("SELECT id FROM sample").fetchall(),[(42,)])
                self.assertEqual(dst.execute("PRAGMA quick_check").fetchone(),("ok",))
            src.execute("INSERT INTO sample VALUES(43)")
            src.commit()
            with closing(sqlite3.connect(out.resolve().as_uri()+"?mode=ro",uri=True)) as dst:
                self.assertEqual(dst.execute("SELECT id FROM sample").fetchall(),[(42,)])
        self.assertIn("1/1",self.b.relatorio(NOW))
        self.assertTrue(self.b.validar(out.parent))
    def test_invalid_sqlite_does_not_publish_partial_backup(self):
        (self.root/"af_r3_recovery_shadow.sqlite3").write_bytes(b"not sqlite")
        with self.assertRaises(RuntimeError):
            self.b.executar_se_devido(NOW)
        self.assertFalse((self.b.destino/"2030-01-10").exists())
        self.assertEqual((self.root/"af_r3_recovery_shadow.sqlite3").read_bytes(),b"not sqlite")
