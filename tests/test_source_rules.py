# -*- coding: utf-8 -*-
"""ro_notes.py 原始碼本身要遵守的規則：編碼與換行、每個函式都有繁體中文說明、
只用允許的套件、不印出任何東西，以及進入點有接上「防止重複開啟」與「錯誤回報」。"""
from pathlib import Path
import ast
import sys
import unittest

# 不論用哪一種方式執行測試，都找得到同資料夾的 ro_support。
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ro_support import PROJECT
import ro_notes

SOURCE = PROJECT / 'ro_notes.py'
# 主程式可以匯入的模組：Python 標準函式庫、Pillow、cryptography，以及專案自己的模組。
PROJECT_MODULES = {'images', 'otp', 'records', 'table_ops', 'table_editor'}
THIRD_PARTY = {'PIL', 'cryptography'}


def has_chinese(text):
    """判斷一段文字裡有沒有中文字。"""
    return any('一' <= char <= '鿿' for char in text or '')


class SourceRulesTest(unittest.TestCase):
    """直接檢查 ro_notes.py 的內容。"""

    @classmethod
    def setUpClass(cls):
        """讀進原始碼並解析成語法樹。"""
        cls.raw = SOURCE.read_bytes()
        cls.tree = ast.parse(cls.raw.decode('utf-8'))

    def test_version(self):
        """版本常數是 v3.2 可攜版。"""
        self.assertEqual(ro_notes.VERSION, 'v3.2 可攜版')
        self.assertEqual(ro_notes.APP, 'RO 冒險筆記')

    def test_utf8_without_bom_and_lf_line_endings(self):
        """檔案是 UTF-8（沒有 BOM），換行一律是 LF。"""
        self.assertFalse(self.raw.startswith(b'\xef\xbb\xbf'))
        self.assertNotIn(b'\r', self.raw)
        self.raw.decode('utf-8')

    def test_every_function_has_a_chinese_docstring(self):
        """每個函式與方法（包含函式裡面的小函式）都有繁體中文的說明文字。"""
        missing = []
        for node in ast.walk(self.tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if not has_chinese(ast.get_docstring(node)):
                    missing.append(f'{node.name}（第 {node.lineno} 行）')
        self.assertEqual(missing, [])

    def test_only_allowed_imports(self):
        """只匯入標準函式庫、Pillow、cryptography 與專案自己的模組（沒有新增第三方套件）。"""
        allowed = set(sys.stdlib_module_names) | THIRD_PARTY | PROJECT_MODULES
        used = set()
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Import):
                used.update(alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                used.add((node.module or '').split('.')[0])
        self.assertEqual(sorted(used - allowed), [])
        self.assertTrue({'images', 'records', 'table_ops'} <= used)

    def test_nothing_is_printed(self):
        """程式裡沒有 print（解密後的資料與密碼不可以被印出來）。"""
        calls = [node.lineno for node in ast.walk(self.tree)
                 if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'print']
        self.assertEqual(calls, [])

    def test_entry_point_installs_the_safety_nets(self):
        """main() 會檢查資料夾、取得執行個體鎖、接手錯誤回報，然後才建立主視窗。"""
        main = next(node for node in self.tree.body if isinstance(node, ast.FunctionDef) and node.name == 'main')
        order = [node.func.id for node in ast.walk(main)
                 if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)]
        for name in ('ensure_data_dir', 'acquire_instance_lock', 'install_error_reporting', 'App'):
            self.assertIn(name, order)
        lines = {node.func.id: node.lineno for node in ast.walk(main)
                 if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)}
        self.assertLess(lines['ensure_data_dir'], lines['acquire_instance_lock'])
        self.assertLess(lines['acquire_instance_lock'], lines['install_error_reporting'])
        self.assertLess(lines['install_error_reporting'], lines['App'])
        guard = self.tree.body[-1]
        self.assertIsInstance(guard, ast.If)
        self.assertEqual(ast.unparse(guard.test), "__name__ == '__main__'")

    def test_interfaces_from_the_spec_exist(self):
        """規格 7.4 列出的介面都存在。"""
        for name in ('save', 'backup_before', 'dump_to', 'open'):
            self.assertTrue(callable(getattr(ro_notes.Vault, name)), name)
        for name in ('save', 'backup_before', 'close_table_editors'):
            self.assertTrue(callable(getattr(ro_notes.App, name)), name)
        self.assertTrue(callable(ro_notes.acquire_instance_lock))
        self.assertTrue(callable(ro_notes.install_error_reporting))

    def test_vault_no_longer_copies_after_writing(self):
        """Vault.save 的每日備份在寫入之前：原始碼裡 daily_backup 出現在 write_bytes_atomic 之前。"""
        save = next(node for node in ast.walk(self.tree)
                    if isinstance(node, ast.ClassDef) and node.name == 'Vault')
        method = next(node for node in save.body if isinstance(node, ast.FunctionDef) and node.name == 'save')
        calls = {}
        for node in ast.walk(method):
            if isinstance(node, ast.Call):
                name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, 'id', '')
                calls.setdefault(name, node.lineno)
        self.assertLess(calls['daily_backup'], calls['write_bytes_atomic'])
        self.assertFalse(hasattr(ro_notes.Vault, 'snapshot'))

    @staticmethod
    def vault_file_writes(node):
        """回傳一段程式裡所有「改寫資料檔」的呼叫（write_bytes_atomic(VAULT, …)）所在的行號。"""
        lines = []
        for call in ast.walk(node):
            if not isinstance(call, ast.Call) or getattr(call.func, 'id', '') != 'write_bytes_atomic':
                continue
            target = call.args[0] if call.args else None
            if isinstance(target, ast.Name) and target.id == 'VAULT':
                lines.append(call.lineno)
        return lines

    def test_every_write_of_the_vault_file_makes_the_daily_backup_first(self):
        """改寫資料檔的每一條路（存檔、變更主密碼、還原備份）都在寫入之前先做每日備份（D-03）。

        還原曾經漏掉這一步：還原是當天第一次寫入時，被換掉的資料就不會進每日備份。
        以後新增會改寫資料檔的方法時，這個測試會提醒要先呼叫 daily_backup。
        """
        vault = next(node for node in ast.walk(self.tree)
                     if isinstance(node, ast.ClassDef) and node.name == 'Vault')
        writers = []
        for method in vault.body:
            if not isinstance(method, ast.FunctionDef):
                continue
            writes = self.vault_file_writes(method)
            if not writes:
                continue
            writers.append(method.name)
            backups = [node.lineno for node in ast.walk(method)
                       if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                       and node.func.attr == 'daily_backup']
            self.assertTrue(backups, method.name + ' 改寫資料檔之前沒有先做每日備份')
            self.assertLess(min(backups), min(writes), method.name)
        self.assertEqual(sorted(writers), ['change_password', 'install_backup', 'save'])
        # 資料檔只由 Vault 的方法改寫，別的地方不會繞過每日備份。
        inside = sum(len(self.vault_file_writes(method)) for method in vault.body)
        self.assertEqual(len(self.vault_file_writes(self.tree)), inside)


if __name__ == '__main__':
    unittest.main()
