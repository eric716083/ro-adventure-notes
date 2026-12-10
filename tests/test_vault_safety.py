# -*- coding: utf-8 -*-
"""v2.8 安全網的測試（規格 7.4、第 8 節）：每日備份的時機、操作前備份、緊急另存、
變更主密碼、還原流程、資料檔損毀時的提示，以及 v2.4 寫出的資料檔可以直接開啟。"""
import sys
from pathlib import Path
import base64
import copy
import io
import json
import types
import unittest
from datetime import datetime, timedelta
from unittest import mock

from PIL import Image

# 不論用哪一種方式執行測試，都找得到同資料夾的 ro_support。
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ro_support import DataCase, PASSWORD, OTHER_PASSWORD, PROJECT, cached_key
import ro_notes

V24_SOURCE = PROJECT / 'releases' / 'v2.4-portable' / 'ro_notes_v2.4_portable.py'


def fixed_clock(start):
    """回傳一個假的 now()：每呼叫一次往後走一秒，從 start 開始。"""
    state = {'next': start}

    def fake_now():
        """回傳目前的假時間，並把時間往後撥一秒。"""
        current = state['next']
        state['next'] = current + timedelta(seconds=1)
        return current
    return fake_now


def failing_copy(src, dst, *args, **kwargs):
    """假的 shutil.copy2：寫出半個檔案之後失敗（模擬磁碟滿了或隨身碟被拔掉）。"""
    with open(dst, 'wb') as fp:
        fp.write(b'half')
    raise OSError(28, 'No space left on device')


def freeze_time(case, moment):
    """把 ro_notes.now() 固定在 moment（測試結束時還原），這樣測試不會因為剛好跨過午夜而出錯。"""
    patcher = mock.patch.object(ro_notes, 'now', lambda: moment)
    patcher.start()
    case.addCleanup(patcher.stop)


class ClockTest(unittest.TestCase):
    """now()：備份檔名與記錄檔時間的來源。"""

    def test_real_clock_is_used_by_default(self):
        """沒有被測試換掉時，now() 回傳的是真正的現在時間。"""
        before = datetime.now()
        current = ro_notes.now()
        self.assertLessEqual(before, current)
        self.assertLess((current - before).total_seconds(), 5)


class DailyBackupTest(DataCase):
    """每日備份：在寫入之前複製，所以備份裡是「今天第一次修改之前」的資料（D-03、D-25）。"""

    def setUp(self):
        """把「今天」固定在 2026-05-20。"""
        super().setUp()
        freeze_time(self, datetime(2026, 5, 20, 12, 0, 0))

    def today_name(self):
        """回傳今天的每日備份檔名。"""
        return 'RO_20260520.roenc'

    def test_creating_a_new_vault_makes_no_backup(self):
        """全新的資料庫第一次存檔時沒有「寫入前的資料檔」，所以不產生備份。"""
        vault = ro_notes.Vault()
        self.assertTrue(vault.open(PASSWORD))
        self.assertTrue(ro_notes.VAULT.exists())
        self.assertEqual(self.backup_names(), [])

    def test_backup_holds_the_vault_from_before_the_change(self):
        """當天第一次修改：備份的內容等於修改之前的資料檔，不含這次修改。"""
        vault = self.make_vault({'accounts': [{'name': '原本的帳號', 'login': 'a', 'password': 'p', 'memo': ''}]})
        before = ro_notes.VAULT.read_bytes()
        vault.data['accounts'].clear()
        vault.save()
        self.assertEqual(self.backup_names(), [self.today_name()])
        backup = ro_notes.AUTO_BACKUPS / self.today_name()
        self.assertEqual(backup.read_bytes(), before)
        self.assertEqual(self.read_file(backup)['accounts'][0]['name'], '原本的帳號')
        self.assertEqual(self.read_file(ro_notes.VAULT)['accounts'], [])

    def test_later_saves_on_the_same_day_keep_the_first_backup(self):
        """同一天之後的存檔不會覆蓋當天的備份。"""
        vault = self.make_vault({'airline_account': '第一版'})
        vault.data['airline_account'] = '第二版'
        vault.save()
        backup = ro_notes.AUTO_BACKUPS / self.today_name()
        first = backup.read_bytes()
        vault.data['airline_account'] = '第三版'
        vault.save()
        self.assertEqual(backup.read_bytes(), first)
        self.assertEqual(self.read_file(backup)['airline_account'], '第一版')
        self.assertEqual(self.backup_names(), [self.today_name()])

    def test_a_new_day_backs_up_yesterdays_final_state(self):
        """換日之後的第一次存檔，備份的是前一天最後的資料。"""
        vault = self.make_vault({'airline_account': '第一天早上'})
        with mock.patch.object(ro_notes, 'now', lambda: datetime(2026, 3, 1, 9, 0, 0)):
            vault.data['airline_account'] = '第一天晚上'
            vault.save()
        with mock.patch.object(ro_notes, 'now', lambda: datetime(2026, 3, 2, 9, 0, 0)):
            vault.data['airline_account'] = '第二天'
            vault.save()
        self.assertEqual(self.backup_names(), ['RO_20260301.roenc', 'RO_20260302.roenc'])
        self.assertEqual(self.read_file(ro_notes.AUTO_BACKUPS / 'RO_20260301.roenc')['airline_account'], '第一天早上')
        self.assertEqual(self.read_file(ro_notes.AUTO_BACKUPS / 'RO_20260302.roenc')['airline_account'], '第一天晚上')

    def test_keeps_only_the_latest_14_daily_backups(self):
        """每日備份最多保留 14 份，刪掉的是最舊的；操作前備份不受影響。"""
        vault = self.make_vault()
        ro_notes.AUTO_BACKUPS.mkdir(parents=True, exist_ok=True)
        for day in range(1, 15):
            (ro_notes.AUTO_BACKUPS / f'RO_202601{day:02d}.roenc').write_bytes(b'old')
        (ro_notes.AUTO_BACKUPS / 'pre_20260101_000000_x.roenc').write_bytes(b'pre')
        with mock.patch.object(ro_notes, 'now', lambda: datetime(2026, 2, 1, 9, 0, 0)):
            vault.save()
        names = self.backup_names('RO_*.roenc')
        self.assertEqual(len(names), 14)
        self.assertNotIn('RO_20260101.roenc', names)
        self.assertIn('RO_20260102.roenc', names)
        self.assertIn('RO_20260201.roenc', names)
        self.assertEqual(self.backup_names('pre_*.roenc'), ['pre_20260101_000000_x.roenc'])

    def test_failed_copy_leaves_no_broken_backup_and_is_retried(self):
        """複製到一半失敗：不留下壞的備份檔，存檔照常完成，下一次存檔會再試（D-25）。"""
        vault = self.make_vault({'airline_account': '甲'})
        vault.data['airline_account'] = '乙'
        with mock.patch.object(ro_notes.shutil, 'copy2', failing_copy):
            vault.save()
        self.assertIsInstance(vault.backup_error, OSError)
        self.assertEqual(self.backup_names(), [])
        self.assertEqual(self.leftovers(), [])
        self.assertEqual(self.read_file(ro_notes.VAULT)['airline_account'], '乙')
        vault.data['airline_account'] = '丙'
        vault.save()
        self.assertIsNone(vault.backup_error)
        self.assertEqual(self.backup_names(), [self.today_name()])
        self.assertEqual(self.read_file(ro_notes.AUTO_BACKUPS / self.today_name())['airline_account'], '乙')

    def test_failed_encryption_touches_nothing(self):
        """資料無法加密（例如混進不能存的型別）時，資料檔與備份都保持原狀。"""
        vault = self.make_vault({'airline_account': '甲'})
        before = ro_notes.VAULT.read_bytes()
        vault.data['bad'] = object()
        with self.assertRaises(TypeError):
            vault.save()
        self.assertEqual(ro_notes.VAULT.read_bytes(), before)
        self.assertEqual(self.backup_names(), [])
        self.assertEqual(self.leftovers(), [])

    def test_failed_write_keeps_the_old_vault(self):
        """寫入資料檔失敗時，原本的資料檔完整保留，也不留下暫存檔。"""
        vault = self.make_vault({'airline_account': '甲'})
        before = ro_notes.VAULT.read_bytes()
        vault.data['airline_account'] = '乙'
        with mock.patch.object(ro_notes.os, 'replace', side_effect=PermissionError(13, 'denied')):
            with self.assertRaises(PermissionError):
                vault.save()
        self.assertEqual(ro_notes.VAULT.read_bytes(), before)
        self.assertEqual(self.leftovers(), [])


class BackupBeforeTest(DataCase):
    """操作前備份：檔名、內容、保留 10 份。"""

    def test_does_nothing_without_a_vault_file(self):
        """資料檔不存在時不做事，也不建立資料夾裡的任何檔案。"""
        vault = ro_notes.Vault()
        self.assertIsNone(vault.backup_before('刪除'))
        self.assertEqual(self.backup_names(), [])

    def test_name_and_content(self):
        """檔名是 pre_日期_時間_標籤.roenc，內容與當下的資料檔完全相同。"""
        vault = self.make_vault({'airline_account': '甲'})
        with mock.patch.object(ro_notes, 'now', lambda: datetime(2026, 11, 15, 10, 20, 30)):
            dest = vault.backup_before('刪除列')
        self.assertEqual(dest.name, 'pre_20261115_102030_刪除列.roenc')
        self.assertEqual(dest.parent, ro_notes.AUTO_BACKUPS)
        self.assertEqual(dest.read_bytes(), ro_notes.VAULT.read_bytes())
        self.assertEqual(self.leftovers(), [])

    def test_tag_is_made_safe_for_file_names(self):
        """標籤裡不能當檔名的字元與空白會被去掉；空的標籤改用「操作」。"""
        vault = self.make_vault()
        with mock.patch.object(ro_notes, 'now', lambda: datetime(2026, 11, 15, 10, 20, 30)):
            odd = vault.backup_before('a/b\\c:d*e?"f<g>h|i j\tk')
            empty = vault.backup_before('')
        self.assertEqual(odd.name, 'pre_20261115_102030_abcdefghijk.roenc')
        self.assertEqual(empty.name, 'pre_20261115_102030_操作.roenc')
        self.assertEqual(ro_notes.safe_tag('.' * 5), '操作')
        self.assertEqual(len(ro_notes.safe_tag('字' * 100)), 24)

    def test_same_second_and_tag_keeps_both_backups(self):
        """同一秒內同一個標籤連續備份兩次，第二份不會蓋掉第一份。"""
        vault = self.make_vault({'airline_account': '甲'})
        with mock.patch.object(ro_notes, 'now', lambda: datetime(2026, 11, 15, 10, 20, 30)):
            first = vault.backup_before('貼上')
            vault.data['airline_account'] = '乙'
            vault.save()
            second = vault.backup_before('貼上')
        self.assertNotEqual(first, second)
        self.assertEqual(self.read_file(first)['airline_account'], '甲')
        self.assertEqual(self.read_file(second)['airline_account'], '乙')

    def test_keeps_only_the_latest_10(self):
        """操作前備份只留最近 10 份，刪掉的是最舊的；每日備份不受影響。"""
        vault = self.make_vault()
        ro_notes.AUTO_BACKUPS.mkdir(parents=True, exist_ok=True)
        (ro_notes.AUTO_BACKUPS / 'RO_20200101.roenc').write_bytes(b'daily')
        made = []
        with mock.patch.object(ro_notes, 'now', fixed_clock(datetime(2026, 11, 15, 10, 0, 0))):
            for _ in range(13):
                made.append(vault.backup_before('刪除').name)
        self.assertEqual(self.backup_names('pre_*.roenc'), sorted(made[-10:]))
        self.assertIn('RO_20200101.roenc', self.backup_names())

    def test_retention_orders_by_time_not_by_tag(self):
        """保留哪 10 份是看時間，不是看標籤的筆畫順序。"""
        vault = self.make_vault()
        made = []
        tags = ['還原', '刪除', '貼上', 'zz', 'aa', '刪除列', '還原', '修改', '刪除', '貼上', 'bb', '還原']
        with mock.patch.object(ro_notes, 'now', fixed_clock(datetime(2026, 11, 15, 10, 0, 0))):
            for tag in tags:
                made.append(vault.backup_before(tag).name)
        self.assertEqual(self.backup_names('pre_*.roenc'), sorted(made[-10:]))

    def test_failed_copy_leaves_no_broken_file(self):
        """複製失敗時把錯誤往外丟，而且不留下半個備份檔。"""
        vault = self.make_vault()
        with mock.patch.object(ro_notes.shutil, 'copy2', failing_copy):
            with self.assertRaises(OSError):
                vault.backup_before('刪除')
        self.assertEqual(self.backup_names(), [])
        self.assertEqual(self.leftovers(), [])


class DumpToTest(DataCase):
    """緊急另存：把記憶體中的資料加密後寫到別的位置。"""

    def test_round_trip(self):
        """另存的檔案格式與資料檔相同，用同一個主密碼可以完整讀回。"""
        data = {'accounts': [{'name': '甲', 'login': 'login-a', 'password': 'secret-a', 'memo': ''}],
                'notes': [{'title': '筆記', 'category': '未分類', 'body': '內文', 'blocks': []}]}
        vault = self.make_vault(data)
        target = self.base / 'elsewhere' / 'emergency.roenc'
        target.parent.mkdir()
        vault.dump_to(target)
        blob = json.loads(target.read_text(encoding='utf-8'))
        self.assertEqual(sorted(blob), ['ciphertext', 'salt', 'version'])
        self.assertEqual(blob['version'], 1)
        self.assertNotIn('secret-a', target.read_text(encoding='utf-8'))
        salt, fernet, loaded = ro_notes.load_vault_file(target, PASSWORD)
        self.assertEqual(loaded, vault.data)
        self.assertEqual(salt, vault.salt)
        with mock.patch.object(ro_notes, 'VAULT', target):
            other = ro_notes.Vault()
            self.assertTrue(other.open(PASSWORD))
            self.assertEqual(other.data, vault.data)

    def test_contains_changes_that_are_not_on_disk_yet(self):
        """另存的是記憶體中的資料：還沒寫進資料檔的修改也在裡面，而資料檔本身不被動到。"""
        vault = self.make_vault({'airline_account': '已存檔'})
        before = ro_notes.VAULT.read_bytes()
        vault.data['airline_account'] = '還沒存檔'
        target = self.base / 'emergency.roenc'
        vault.dump_to(target)
        self.assertEqual(self.read_file(target)['airline_account'], '還沒存檔')
        self.assertEqual(ro_notes.VAULT.read_bytes(), before)

    def test_failure_leaves_no_partial_file(self):
        """目的地不能寫入時丟出 OSError，不留下半個檔案。"""
        vault = self.make_vault()
        target = self.base / 'no-such-folder' / 'emergency.roenc'
        with self.assertRaises(OSError):
            vault.dump_to(target)
        self.assertFalse(target.exists())
        self.assertFalse(target.parent.exists())


class OpenTest(DataCase):
    """開檔：套用 migrate、不寫檔、能分辨「密碼錯誤」與「檔案壞了」。"""

    def test_open_applies_migrate(self):
        """開檔後資料經過 records.migrate：補預設鍵、「一般」轉「未分類」、表格列補齊。"""
        vault = self.make_vault()
        vault.data = {'accounts': [], 'characters': [], 'routes': [],
                      'notes': [{'title': '舊筆記', 'category': '一般', 'body': 'x'}],
                      'tables': [{'name': '表', 'columns': ['a', 'b'], 'rows': [['1'], ['1', '2', '3']]}],
                      'note_categories': ['一般', '攻略']}
        vault.save()
        opened = ro_notes.Vault()
        self.assertTrue(opened.open(PASSWORD))
        self.assertEqual(opened.data['notes'][0]['category'], '未分類')
        self.assertEqual(opened.data['tables'][0]['category'], '未分類')
        self.assertEqual(opened.data['tables'][0]['rows'], [['1', ''], ['1', '2']])
        self.assertEqual(opened.data['note_categories'], ['未分類', '攻略'])
        self.assertEqual(opened.data['airline_account'], '')

    def test_open_does_not_write_anything(self):
        """開啟既有的資料檔不會改動磁碟上的任何東西。"""
        self.make_vault({'notes': [{'title': 't', 'category': '一般', 'body': ''}]})
        before = ro_notes.VAULT.read_bytes()
        self.assertTrue(ro_notes.Vault().open(PASSWORD))
        self.assertEqual(ro_notes.VAULT.read_bytes(), before)
        self.assertEqual(sorted(path.name for path in ro_notes.ROOT.iterdir()), ['vault.roenc'])

    def test_wrong_password_returns_false(self):
        """主密碼錯誤回傳 False，資料維持未開啟。"""
        self.make_vault()
        vault = ro_notes.Vault()
        self.assertFalse(vault.open('wrong-password'))
        self.assertIsNone(vault.data)

    def test_broken_files_raise_format_error(self):
        """檔案不是有效的資料檔時丟 VaultFormatError，而不是當成密碼錯誤。"""
        ro_notes.ROOT.mkdir(parents=True)
        broken = [b'', b'not json at all', b'[1, 2, 3]', b'{"version": 1}',
                  b'{"salt": 5, "ciphertext": "x"}', b'{"salt": "###", "ciphertext": 7}', b'\xff\xfe\x00']
        for content in broken:
            with self.subTest(content=content):
                ro_notes.VAULT.write_bytes(content)
                with self.assertRaises(ro_notes.VaultFormatError):
                    ro_notes.Vault().open(PASSWORD)

    def test_decrypted_content_must_be_a_json_object(self):
        """解得開但內容不是資料物件（dict）時，同樣是格式錯誤。"""
        salt, fernet = cached_key()
        ro_notes.ROOT.mkdir(parents=True)
        for plaintext in (b'[1, 2]', b'not json', b'"text"'):
            with self.subTest(plaintext=plaintext):
                payload = {'version': 1, 'salt': base64.b64encode(salt).decode(),
                           'ciphertext': fernet.encrypt(plaintext).decode()}
                ro_notes.VAULT.write_text(json.dumps(payload), encoding='utf-8')
                with self.assertRaises(ro_notes.VaultFormatError):
                    ro_notes.Vault().open(PASSWORD)

    def test_format_error_is_a_value_error(self):
        """VaultFormatError 是 ValueError 的一種，但不是密碼錯誤（InvalidToken）。"""
        self.assertTrue(issubclass(ro_notes.VaultFormatError, ValueError))
        self.assertFalse(issubclass(ro_notes.VaultFormatError, ro_notes.InvalidToken))


class ChangePasswordTest(DataCase):
    """變更主密碼的檔案工作。"""

    def setUp(self):
        """把「今天」固定住，每日備份的數量才不會受午夜影響。"""
        super().setUp()
        freeze_time(self, datetime(2026, 5, 20, 12, 0, 0))

    def test_wrong_old_password_changes_nothing(self):
        """舊密碼不對：回傳 False，資料檔與金鑰都不變。"""
        vault = self.make_vault({'airline_account': '甲'})
        before = ro_notes.VAULT.read_bytes()
        old_fernet = vault.fernet
        self.assertFalse(vault.change_password('wrong-old', 'brand-new-1'))
        self.assertEqual(ro_notes.VAULT.read_bytes(), before)
        self.assertIs(vault.fernet, old_fernet)
        self.assertFalse(vault.verify_password('wrong-old'))

    def test_success_reencrypts_with_the_new_password(self):
        """成功後新密碼打得開、舊密碼打不開，資料不變；之後的存檔也用新密碼。"""
        vault = self.make_vault({'airline_account': '甲'})
        old_file = ro_notes.VAULT.read_bytes()
        self.assertTrue(vault.verify_password(PASSWORD))
        self.assertTrue(vault.change_password(PASSWORD, 'brand-new-1'))
        self.assertFalse(ro_notes.Vault().open(PASSWORD))
        reopened = ro_notes.Vault()
        self.assertTrue(reopened.open('brand-new-1'))
        self.assertEqual(reopened.data['airline_account'], '甲')
        vault.data['airline_account'] = '乙'
        vault.save()
        self.assertEqual(self.read_file(ro_notes.VAULT, 'brand-new-1')['airline_account'], '乙')
        daily = sorted(ro_notes.AUTO_BACKUPS.glob('RO_*.roenc'))
        self.assertEqual(len(daily), 1)
        self.assertEqual(daily[0].read_bytes(), old_file)

    def test_write_failure_keeps_file_and_key(self):
        """寫入失敗：丟出錯誤，資料檔仍可用舊密碼開啟，記憶體中的金鑰也沒有換。"""
        vault = self.make_vault({'airline_account': '甲'})
        before = ro_notes.VAULT.read_bytes()
        old_fernet = vault.fernet
        with mock.patch.object(ro_notes.os, 'replace', side_effect=PermissionError(13, 'denied')):
            with self.assertRaises(PermissionError):
                vault.change_password(PASSWORD, 'brand-new-1')
        self.assertEqual(ro_notes.VAULT.read_bytes(), before)
        self.assertIs(vault.fernet, old_fernet)
        self.assertEqual(self.leftovers(), [])


class RestoreTest(DataCase):
    """還原備份的檔案工作（不需要任何對話框）：驗證 → 操作前備份 → 取代 → 整理。"""

    BACKUP_DATA = {'accounts': [{'name': '備份帳號', 'login': 'b', 'password': 'p', 'memo': ''}],
                   'characters': [], 'routes': [],
                   'notes': [{'title': '舊筆記', 'category': '一般', 'body': 'x'}]}

    def setUp(self):
        """準備一個使用中的資料庫，以及一個用另一個密碼加密的備份檔。"""
        super().setUp()
        self.vault = self.make_vault({'accounts': [{'name': '現在的帳號', 'login': 'n', 'password': 'p', 'memo': ''}]})
        self.backup = self.write_backup_file(self.base / 'backups' / 'old.roenc', self.BACKUP_DATA)

    def test_wrong_password_is_reported_as_invalid_token(self):
        """備份密碼錯誤：丟 InvalidToken，什麼都沒動。"""
        before = ro_notes.VAULT.read_bytes()
        with self.assertRaises(ro_notes.InvalidToken):
            ro_notes.verify_backup(self.backup, 'wrong-password')
        self.assertEqual(ro_notes.VAULT.read_bytes(), before)
        self.assertEqual(self.backup_names(), [])

    def test_invalid_files_are_reported_as_format_errors(self):
        """不是備份檔、或解開後缺少必要資料：丟 VaultFormatError（不是密碼錯誤）。"""
        junk = self.base / 'junk.roenc'
        junk.write_text('hello', encoding='utf-8')
        with self.assertRaises(ro_notes.VaultFormatError):
            ro_notes.verify_backup(junk, OTHER_PASSWORD)
        incomplete = self.write_backup_file(self.base / 'incomplete.roenc', {'accounts': [], 'notes': []})
        with self.assertRaises(ro_notes.VaultFormatError):
            ro_notes.verify_backup(incomplete, OTHER_PASSWORD)
        with self.assertRaises(OSError):
            ro_notes.verify_backup(self.base / 'missing.roenc', OTHER_PASSWORD)

    def test_verify_touches_no_files(self):
        """驗證階段不寫任何檔案，也不改動使用中的資料。"""
        before = ro_notes.VAULT.read_bytes()
        backup_bytes = self.backup.read_bytes()
        current = copy.deepcopy(self.vault.data)
        ticket = ro_notes.verify_backup(self.backup, OTHER_PASSWORD)
        self.assertEqual(ticket.raw, backup_bytes)
        self.assertEqual(ro_notes.VAULT.read_bytes(), before)
        self.assertEqual(self.backup.read_bytes(), backup_bytes)
        self.assertEqual(self.vault.data, current)
        self.assertEqual(self.backup_names(), [])

    def test_full_restore_flow(self):
        """完整流程：還原前的資料另存一份，資料檔換成備份，記憶體中的資料經過 migrate。"""
        before = ro_notes.VAULT.read_bytes()
        ticket = ro_notes.verify_backup(self.backup, OTHER_PASSWORD)
        with mock.patch.object(ro_notes, 'now', lambda: datetime(2026, 11, 15, 8, 0, 0)):
            saved = self.vault.backup_before('還原')
        self.vault.install_backup(ticket)
        self.assertEqual(saved.name, 'pre_20261115_080000_還原.roenc')
        self.assertEqual(saved.read_bytes(), before)
        self.assertEqual(ro_notes.VAULT.read_bytes(), self.backup.read_bytes())
        self.assertEqual(self.vault.data['accounts'][0]['name'], '備份帳號')
        self.assertEqual(self.vault.data['notes'][0]['category'], '未分類')
        self.assertEqual(self.vault.data['tables'], [])
        self.assertEqual(self.leftovers(), [])
        # 之後的存檔使用備份的主密碼。
        self.vault.data['airline_account'] = '還原之後'
        self.vault.save()
        self.assertEqual(self.read_file(ro_notes.VAULT, OTHER_PASSWORD)['airline_account'], '還原之後')
        with self.assertRaises(ro_notes.InvalidToken):
            self.read_file(ro_notes.VAULT, PASSWORD)

    def test_failure_before_the_replace_changes_nothing(self):
        """暫存檔改名失敗：丟出原本的錯誤，資料檔與記憶體中的資料都沒有變。"""
        before = ro_notes.VAULT.read_bytes()
        old_data = self.vault.data
        old_fernet = self.vault.fernet
        ticket = ro_notes.verify_backup(self.backup, OTHER_PASSWORD)
        with mock.patch.object(ro_notes.os, 'replace', side_effect=PermissionError(13, 'denied')):
            with self.assertRaises(PermissionError):
                self.vault.install_backup(ticket)
        self.assertEqual(ro_notes.VAULT.read_bytes(), before)
        self.assertIs(self.vault.data, old_data)
        self.assertIs(self.vault.fernet, old_fernet)
        self.assertEqual(self.leftovers(), [])

    def test_failure_after_the_replace_is_reported_truthfully(self):
        """改名取代之後才出錯：丟 RestoreIncomplete（不是密碼錯誤），磁碟與記憶體都已是備份的內容。"""
        ticket = ro_notes.verify_backup(self.backup, OTHER_PASSWORD)
        with mock.patch.object(ro_notes.records, 'migrate', side_effect=RuntimeError('boom')):
            with self.assertRaises(ro_notes.RestoreIncomplete) as caught:
                self.vault.install_backup(ticket)
        self.assertNotIsInstance(caught.exception, (ValueError, ro_notes.InvalidToken))
        self.assertEqual(ro_notes.VAULT.read_bytes(), self.backup.read_bytes())
        self.assertIs(self.vault.data, ticket.data)
        self.assertIs(self.vault.fernet, ticket.fernet)

    def test_installs_exactly_the_bytes_that_were_verified(self):
        """寫進資料檔的是驗證過的那份內容；驗證之後備份檔被換掉也不影響。"""
        verified = self.backup.read_bytes()
        ticket = ro_notes.verify_backup(self.backup, OTHER_PASSWORD)
        self.backup.write_text('被換掉的內容', encoding='utf-8')
        self.vault.install_backup(ticket)
        self.assertEqual(ro_notes.VAULT.read_bytes(), verified)

    def test_restoring_one_of_the_auto_backups(self):
        """可以直接還原自動備份資料夾裡的檔案（包含操作前備份）。"""
        self.vault.data['accounts'].clear()
        self.vault.save()
        daily = sorted(ro_notes.AUTO_BACKUPS.glob('RO_*.roenc'))[0]
        ticket = ro_notes.verify_backup(daily, PASSWORD)
        self.vault.backup_before('還原')
        self.vault.install_backup(ticket)
        self.assertEqual(self.vault.data['accounts'][0]['name'], '現在的帳號')

    def note_titles_in(self, path):
        """回傳一個備份檔裡所有筆記的標題（看檔案的 salt 決定用哪一個主密碼解開，不必重算金鑰）。"""
        salt, _ciphertext = ro_notes.parse_vault_bytes(Path(path).read_bytes())
        password = PASSWORD if salt == cached_key(PASSWORD)[0] else OTHER_PASSWORD
        return [note.get('title') for note in self.read_file(path, password).get('notes', [])]

    def test_restore_as_the_first_write_of_the_day_makes_the_daily_backup_first(self):
        """還原是當天第一次寫入：寫入之前先做每日備份，RO_今天 的內容就是被換掉之前的資料檔（D-03）。"""
        before = ro_notes.VAULT.read_bytes()
        self.assertEqual(self.backup_names(), [])
        self.vault.backup_error = OSError('上一次存檔留下來的錯誤')
        ticket = ro_notes.verify_backup(self.backup, OTHER_PASSWORD)
        daily = ro_notes.AUTO_BACKUPS / 'RO_20261115.roenc'
        with mock.patch.object(ro_notes, 'now', lambda: datetime(2026, 11, 15, 9, 0, 0)):
            self.vault.install_backup(ticket)
            self.assertEqual(self.backup_names(), [daily.name])
            self.assertEqual(daily.read_bytes(), before)
            self.assertEqual(self.read_file(daily)['accounts'][0]['name'], '現在的帳號')
            self.assertIsNone(self.vault.backup_error)
            self.assertEqual(ro_notes.VAULT.read_bytes(), self.backup.read_bytes())
            # 還原之後的存檔不會把今天的每日備份換成「還原進來的資料」。
            self.vault.data['airline_account'] = '還原之後'
            self.vault.save()
        self.assertEqual(self.backup_names(), [daily.name])
        self.assertEqual(daily.read_bytes(), before)
        self.assertEqual(self.leftovers(), [])

    def test_replaced_data_outlives_the_rotation_of_the_pre_restore_backup(self):
        """回報的情境：今天第一個動作是還原（還原錯了備份），接著又做了 10 次會產生操作前備份的動作。

        pre_…_還原 被「只留最近 10 份」擠掉之後，被換掉的資料（昨天做的事）仍然在今天的每日備份裡。
        """
        with mock.patch.object(ro_notes, 'now', fixed_clock(datetime(2026, 11, 14, 20, 0, 0))):
            self.vault.data['notes'] = [{'title': 'YESTERDAYS-WORK', 'category': '未分類', 'body': 'x'}]
            self.vault.save()
        self.assertEqual(self.backup_names(), ['RO_20261114.roenc'])
        self.assertEqual(self.note_titles_in(ro_notes.AUTO_BACKUPS / 'RO_20261114.roenc'), [])
        with mock.patch.object(ro_notes, 'now', fixed_clock(datetime(2026, 11, 15, 9, 0, 0))):
            ticket = ro_notes.verify_backup(self.backup, OTHER_PASSWORD)
            pre_restore = self.vault.backup_before('還原')
            self.assertEqual(self.note_titles_in(pre_restore), ['YESTERDAYS-WORK'])
            self.vault.install_backup(ticket)
            for _ in range(ro_notes.Vault.PRE_KEEP):
                self.vault.backup_before('刪除列')
                self.vault.save()
        names = self.backup_names()
        self.assertNotIn(pre_restore.name, names)
        self.assertEqual(len(self.backup_names('pre_*_刪除列.roenc')), ro_notes.Vault.PRE_KEEP)
        holders = [name for name in names
                   if 'YESTERDAYS-WORK' in self.note_titles_in(ro_notes.AUTO_BACKUPS / name)]
        self.assertEqual(holders, ['RO_20261115.roenc'])
        self.assertEqual(self.note_titles_in(ro_notes.VAULT), ['舊筆記'])

    def test_restore_later_in_the_day_keeps_the_first_daily_backup(self):
        """今天的每日備份已經存在時，還原不會覆蓋它（裡面仍然是今天第一次寫入之前的資料）。"""
        with mock.patch.object(ro_notes, 'now', lambda: datetime(2026, 11, 15, 9, 0, 0)):
            morning = ro_notes.VAULT.read_bytes()
            self.vault.data['airline_account'] = '今天的第一次修改'
            self.vault.save()
            daily = ro_notes.AUTO_BACKUPS / 'RO_20261115.roenc'
            self.assertEqual(daily.read_bytes(), morning)
            ticket = ro_notes.verify_backup(self.backup, OTHER_PASSWORD)
            self.vault.install_backup(ticket)
        self.assertEqual(daily.read_bytes(), morning)
        self.assertEqual(self.backup_names(), [daily.name])
        self.assertIsNone(self.vault.backup_error)

    def test_failed_daily_backup_does_not_block_the_restore(self):
        """每日備份複製失敗：還原照常完成，原因記在 backup_error，不留下壞的備份檔或暫存檔。"""
        ticket = ro_notes.verify_backup(self.backup, OTHER_PASSWORD)
        with mock.patch.object(ro_notes.shutil, 'copy2', failing_copy):
            self.vault.install_backup(ticket)
        self.assertIsInstance(self.vault.backup_error, OSError)
        self.assertEqual(ro_notes.VAULT.read_bytes(), self.backup.read_bytes())
        self.assertEqual(self.vault.data['accounts'][0]['name'], '備份帳號')
        self.assertEqual(self.backup_names(), [])
        self.assertEqual(self.leftovers(), [])

    def test_daily_backup_is_kept_when_the_restore_itself_fails(self):
        """每日備份做好之後寫入資料檔才失敗：資料檔與使用中的資料都沒變，剛做的每日備份留著（內容正確）。"""
        before = ro_notes.VAULT.read_bytes()
        old_data = self.vault.data
        ticket = ro_notes.verify_backup(self.backup, OTHER_PASSWORD)
        with mock.patch.object(ro_notes, 'now', lambda: datetime(2026, 11, 15, 9, 0, 0)):
            with mock.patch.object(ro_notes, 'write_bytes_atomic', side_effect=PermissionError(13, 'denied')):
                with self.assertRaises(PermissionError):
                    self.vault.install_backup(ticket)
        self.assertEqual(ro_notes.VAULT.read_bytes(), before)
        self.assertIs(self.vault.data, old_data)
        self.assertEqual(self.backup_names(), ['RO_20261115.roenc'])
        self.assertEqual((ro_notes.AUTO_BACKUPS / 'RO_20261115.roenc').read_bytes(), before)
        self.assertEqual(self.leftovers(), [])


class BackupHintTest(DataCase):
    """資料檔損毀或不見時的提示文字（D-26）。"""

    def test_mentions_folder_when_there_are_no_backups(self):
        """沒有備份時仍然指出資料夾的位置，並說明裡面沒有備份。"""
        text = ro_notes.backup_hint()
        self.assertIn(str(ro_notes.AUTO_BACKUPS), text)
        self.assertIn('沒有備份', text)
        self.assertEqual(ro_notes.auto_backup_files(), [])

    def test_counts_backup_files(self):
        """有備份時說明資料夾位置、份數與最新的每日備份；暫存檔不算在內。"""
        ro_notes.AUTO_BACKUPS.mkdir(parents=True)
        for name in ('RO_20261101.roenc', 'RO_20261114.roenc', 'pre_20261114_120000_刪除.roenc',
                     'RO_20261115.roenc.tmp', 'notes.txt'):
            (ro_notes.AUTO_BACKUPS / name).write_bytes(b'x')
        text = ro_notes.backup_hint()
        self.assertIn(str(ro_notes.AUTO_BACKUPS), text)
        self.assertIn('3 份', text)
        self.assertIn('RO_20261114.roenc', text)
        self.assertIn('vault.roenc', text)
        self.assertEqual(len(ro_notes.auto_backup_files()), 3)


def load_v24_module():
    """把 v2.4 的原始碼載入成另一個模組（不寫 .pyc，不改動 releases 資料夾）。"""
    module = types.ModuleType('ro_notes_v24_reference')
    module.__file__ = str(V24_SOURCE)
    source = V24_SOURCE.read_text(encoding='utf-8')
    exec(compile(source, str(V24_SOURCE), 'exec'), module.__dict__)
    return module


def v24_png(color, size=(40, 24)):
    """用 v2.4 的方式（RGB、PNG、optimize）把一張小圖編碼成 base64。"""
    buffer = io.BytesIO()
    Image.new('RGB', size, color).save(buffer, format='PNG', optimize=True)
    return base64.b64encode(buffer.getvalue()).decode('ascii')


class V24CompatibilityTest(DataCase):
    """v2.4 的程式寫出的資料檔，v2.8 不需要轉檔就能開啟；v2.8 存檔後 v2.4 也讀得回去。"""

    def setUp(self):
        """載入 v2.4 模組，並把它的資料路徑指到同一個暫存資料夾。"""
        super().setUp()
        self.release_listing = sorted(path.name for path in V24_SOURCE.parent.iterdir())
        self.v24 = load_v24_module()
        self.v24.ROOT = ro_notes.ROOT
        self.v24.VAULT = ro_notes.VAULT
        self.v24.AUTO_BACKUPS = ro_notes.AUTO_BACKUPS

    def sample_data(self):
        """一份 v2.4 會寫出的資料：帳號、角色、帶隱藏欄位的航點、圖文筆記、表格與分類。"""
        return {
            'accounts': [{'name': '航空帳號', 'login': 'air_login', 'password': 'air_secret', 'memo': '示意'}],
            'characters': [{'name': '貓貓01', 'job': '騎士', 'job_group': '二轉', 'gender': '未指定',
                            'base': '99', 'joblv': '50', 'server': '查爾斯', 'account': '航空帳號', 'memo': ''}],
            'routes': [{'pilot': '貓貓01', 'destination': '古城入口', 'memo': 'A', 'map': 'gl_knt01', 'position': '150,20'}],
            'notes': [
                {'category': '一般', 'title': '純文字舊筆記', 'body': '第一行\n第二行'},
                {'category': '攻略', 'title': '圖文筆記', 'body': '開頭\n結尾',
                 'blocks': [{'type': 'text', 'text': '開頭', 'tags': []},
                            {'type': 'image', 'data': v24_png('red')},
                            {'type': 'text', 'text': '\n結尾', 'tags': ['bold']}]},
            ],
            'airline_account': '航空帳號',
            'tables': [{'name': '素材', 'category': '一般', 'columns': ['名稱', '數量', '備註'],
                        'rows': [['鐵礦', '10', ''], ['鋼鐵', '3', '打鐵用']]}],
            'note_categories': ['攻略'],
            'table_categories': ['一般'],
            'future_key': {'kept': True},
        }

    def test_v24_vault_opens_in_v25_without_conversion(self):
        """v2.4 寫的檔案：v2.8 直接開啟，內容完整（含隱藏欄位、圖片、不認得的鍵），而且開檔不改檔案。"""
        old = self.v24.Vault()
        self.assertTrue(old.open('v24-master-pw'))
        old.data.update(self.sample_data())
        old.save()
        written = ro_notes.VAULT.read_bytes()
        new = ro_notes.Vault()
        self.assertFalse(new.open('wrong-password'))
        self.assertTrue(new.open('v24-master-pw'))
        self.assertEqual(ro_notes.VAULT.read_bytes(), written)
        expected = self.sample_data()
        expected['notes'][0]['category'] = '未分類'
        expected['tables'][0]['category'] = '未分類'
        expected['table_categories'] = ['未分類']
        self.assertEqual(new.data, expected)
        self.assertEqual(new.data['notes'][1]['blocks'][1]['data'], self.sample_data()['notes'][1]['blocks'][1]['data'])

    def test_v25_matches_what_v24_itself_would_load(self):
        """同一個檔案由 v2.4 與 v2.8 各自開啟，得到的資料相同（migrate 與 v2.4 的開檔整理一致）。"""
        old = self.v24.Vault()
        old.open('v24-master-pw')
        old.data.update(self.sample_data())
        old.save()
        by_v24 = self.v24.Vault()
        self.assertTrue(by_v24.open('v24-master-pw'))
        by_v25 = ro_notes.Vault()
        self.assertTrue(by_v25.open('v24-master-pw'))
        self.assertEqual(by_v25.data, by_v24.data)

    def test_round_trip_back_to_v24(self):
        """v2.8 開啟、修改、存檔之後，v2.4 的程式仍然讀得回去，外層格式不變。"""
        old = self.v24.Vault()
        old.open('v24-master-pw')
        old.data.update(self.sample_data())
        old.save()
        new = ro_notes.Vault()
        self.assertTrue(new.open('v24-master-pw'))
        new.data['characters'][0]['photo'] = 'QUJD'
        new.data['characters'][0]['photo_thumb'] = 'REVG'
        new.save()
        blob = json.loads(ro_notes.VAULT.read_text(encoding='utf-8'))
        self.assertEqual(sorted(blob), ['ciphertext', 'salt', 'version'])
        self.assertEqual(blob['version'], 1)
        again = self.v24.Vault()
        self.assertTrue(again.open('v24-master-pw'))
        self.assertEqual(again.data, new.data)
        self.assertEqual(again.data['routes'][0]['map'], 'gl_knt01')
        self.assertEqual(again.data['characters'][0]['photo'], 'QUJD')

    def test_loading_v24_does_not_touch_the_release_folder(self):
        """載入 v2.4 模組不會在 releases 資料夾留下任何檔案（例如 __pycache__）。"""
        self.assertEqual(sorted(path.name for path in V24_SOURCE.parent.iterdir()), self.release_listing)
        self.assertNotIn('__pycache__', self.release_listing)
        self.assertEqual(self.v24.VERSION, 'v2.4 可攜版')
        self.assertEqual(ro_notes.VERSION, 'v3.1 可攜版')


if __name__ == '__main__':
    unittest.main()
