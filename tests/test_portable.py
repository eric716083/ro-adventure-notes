# -*- coding: utf-8 -*-
"""可攜版的自動化測試：資料路徑、加解密往返、舊資料匯入、主密碼錯誤、舊分類轉換。"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import ro_notes  # noqa: E402
# ro_support 會把整個測試程序的預設資料夾換成暫存資料夾（保險），程式原本的預設值記在 REAL_ROOT。
import ro_support  # noqa: E402


class PortableTestCase(unittest.TestCase):
    """每個測試都把資料路徑指到暫存資料夾，絕不碰真正的資料。"""

    def setUp(self):
        """建立暫存資料夾，並把 ro_notes 的路徑常數與 LOCALAPPDATA 換成暫存位置。"""
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self._saved = (ro_notes.ROOT, ro_notes.VAULT, ro_notes.AUTO_BACKUPS, os.environ.get('LOCALAPPDATA'))
        ro_notes.ROOT = base / 'portable' / 'data'
        ro_notes.VAULT = ro_notes.ROOT / 'vault.roenc'
        ro_notes.AUTO_BACKUPS = ro_notes.ROOT / 'auto_backups'
        self.fake_local = base / 'localappdata'
        os.environ['LOCALAPPDATA'] = str(self.fake_local)

    def tearDown(self):
        """還原路徑常數與環境變數，刪除暫存資料夾。"""
        ro_notes.ROOT, ro_notes.VAULT, ro_notes.AUTO_BACKUPS, old_env = self._saved
        if old_env is None:
            os.environ.pop('LOCALAPPDATA', None)
        else:
            os.environ['LOCALAPPDATA'] = old_env
        self.tmp.cleanup()

    def make_legacy(self, password='legacy-pass', data=None):
        """在假的 LOCALAPPDATA 內，用原版的格式產生一個舊版資料檔。"""
        saved = (ro_notes.ROOT, ro_notes.VAULT, ro_notes.AUTO_BACKUPS)
        ro_notes.ROOT = self.fake_local / 'ROAdventureNotes'
        ro_notes.VAULT = ro_notes.ROOT / 'vault.roenc'
        ro_notes.AUTO_BACKUPS = ro_notes.ROOT / 'auto_backups'
        try:
            v = ro_notes.Vault()
            v.open(password)
            if data:
                v.data.update(data)
                v.save()
        finally:
            ro_notes.ROOT, ro_notes.VAULT, ro_notes.AUTO_BACKUPS = saved

    def test_default_root_is_next_to_program(self):
        """預設資料夾必須在程式旁邊的 data，而不是 LOCALAPPDATA。"""
        root = ro_support.REAL_ROOT
        self.assertEqual(root, Path(ro_notes.__file__).resolve().parent / 'data')
        self.assertEqual(root, ro_notes.portable_base() / 'data')
        self.assertNotIn('ROAdventureNotes', str(root))

    def test_frozen_base_is_exe_folder(self):
        """打包成 exe（sys.frozen）時，基準資料夾是 exe 所在位置。"""
        fake_exe = Path(self.tmp.name) / 'app' / 'RO.exe'
        old_exe = sys.executable
        sys.frozen = True
        sys.executable = str(fake_exe)
        try:
            self.assertEqual(ro_notes.portable_base(), fake_exe.resolve().parent)
        finally:
            del sys.frozen
            sys.executable = old_exe

    def test_roundtrip_stays_in_portable_dir(self):
        """建立、儲存、重開後資料一致；檔案只出現在可攜資料夾，LOCALAPPDATA 沒被寫入。"""
        v = ro_notes.Vault()
        self.assertTrue(v.open('abc123'))
        v.data['accounts'].append({'name': '航空帳號', 'login': 'example_login', 'password': 'example_only', 'memo': '示意'})
        v.save()
        self.assertTrue(ro_notes.VAULT.exists())
        self.assertFalse(self.fake_local.exists())
        self.assertNotIn('example_only', ro_notes.VAULT.read_text(encoding='utf-8'))
        v2 = ro_notes.Vault()
        self.assertTrue(v2.open('abc123'))
        self.assertEqual(v2.data['accounts'][0]['login'], 'example_login')
        self.assertEqual(len(list(ro_notes.AUTO_BACKUPS.glob('RO_*.roenc'))), 1)

    def test_wrong_password_rejected(self):
        """主密碼錯誤時 open 回傳 False，而且不改動資料檔。"""
        ro_notes.Vault().open('abc123')
        before = ro_notes.VAULT.read_bytes()
        self.assertFalse(ro_notes.Vault().open('wrong-one'))
        self.assertEqual(ro_notes.VAULT.read_bytes(), before)

    def test_import_legacy_copies_and_keeps_original(self):
        """匯入舊版資料：複製到可攜資料夾、原檔保留、用原主密碼可解開，隱藏欄位不遺失。"""
        route = {'pilot': '貓貓航空﹉∥01', 'destination': '古城入口', 'memo': 'A', 'map': 'gl_knt01', 'position': '150,20'}
        self.make_legacy(data={'routes': [route], 'notes': [{'category': '一般', 'title': 't', 'body': 'b', 'blocks': []}]})
        legacy = ro_notes.legacy_vault_path()
        original = legacy.read_bytes()
        self.assertTrue(ro_notes.import_legacy_vault())
        self.assertEqual(legacy.read_bytes(), original)
        self.assertEqual(ro_notes.VAULT.read_bytes(), original)
        v = ro_notes.Vault()
        self.assertTrue(v.open('legacy-pass'))
        self.assertEqual(v.data['routes'][0]['map'], 'gl_knt01')
        self.assertEqual(v.data['notes'][0]['category'], '未分類')

    def test_import_never_overwrites_portable_data(self):
        """可攜資料夾已有資料時，匯入不做任何事（不覆蓋）。"""
        self.make_legacy()
        ro_notes.Vault().open('abc123')
        before = ro_notes.VAULT.read_bytes()
        self.assertFalse(ro_notes.import_legacy_vault())
        self.assertEqual(ro_notes.VAULT.read_bytes(), before)

    def test_import_without_legacy(self):
        """沒有舊版資料時，匯入回傳 False 且不建立任何檔案。"""
        self.assertFalse(ro_notes.import_legacy_vault())
        self.assertFalse(ro_notes.VAULT.exists())

    def test_ensure_data_dir(self):
        """ensure_data_dir 會建立資料夾，且不留下測試檔。"""
        ro_notes.ensure_data_dir()
        self.assertTrue(ro_notes.ROOT.is_dir())
        self.assertEqual(list(ro_notes.ROOT.iterdir()), [])

    def test_vault_file_format_unchanged(self):
        """資料檔格式與原版相同（version／salt／ciphertext），原版與可攜版可以互換檔案。"""
        ro_notes.Vault().open('abc123')
        blob = json.loads(ro_notes.VAULT.read_text(encoding='utf-8'))
        self.assertEqual(sorted(blob), ['ciphertext', 'salt', 'version'])
        self.assertEqual(blob['version'], 1)


if __name__ == '__main__':
    unittest.main()
