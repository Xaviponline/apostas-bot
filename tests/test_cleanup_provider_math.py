import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from modelo_golos_base import ModeloGolosBase
from estatisticas_espn import EstatisticasESPN
from monitor_operacional import inventario_volume

class CleanupTests(unittest.TestCase):
    def test_pure_math_preserves_legacy_results(self):
        for lh,la in ((.2,.2),(1.6,1.1),(3.8,3.8)):
            self.assertEqual(ModeloGolosBase._probabilidades(lh,la),
                             EstatisticasESPN._probabilidades(lh,la))
        self.assertAlmostEqual(ModeloGolosBase._shrink(4,3,1),7/6)
        self.assertTrue(issubclass(EstatisticasESPN,ModeloGolosBase))

    def test_inventory_readonly_no_symlinks(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/"data";root.mkdir()
            outside=Path(d)/"outside";outside.mkdir()
            (outside/"secret").write_bytes(b"x"*1000000)
            (root/"db.sqlite3").write_bytes(b"x"*2000)
            (root/"backups_locais").mkdir()
            (root/"backups_locais"/"copy").write_bytes(b"x"*3000)
            (root/"link").symlink_to(outside,target_is_directory=True)
            out=inventario_volume(root)
            self.assertIn("completo",out)
            self.assertIn("db.sqlite3: 0.002 MB (1)",out)
            self.assertIn("backups_locais: 0.003 MB (1)",out)
            self.assertNotIn("secret",out)
            self.assertNotIn("• link:",out)
            self.assertEqual((root/"db.sqlite3").stat().st_size,2000)
