# -*- coding: utf-8 -*-
"""錯誤回報的測試（D-01）：Tkinter 回呼裡的錯誤會寫進 data/error.log 並顯示「操作失敗」，
記錄檔裡不可以出現主密碼、遊戲密碼或解密後的資料。"""
import sys
from pathlib import Path
import re
import unittest
from datetime import datetime
from unittest import mock

# 不論用哪一種方式執行測試，都找得到同資料夾的 ro_support。
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ro_support import DataCase, TkCase
import ro_notes


def make_secret(*pieces):
    """在執行時才把秘密字串組起來，這樣它不會以原樣出現在任何一行程式碼裡。"""
    return '-'.join(pieces)


def raise_with_secret(kind, secret):
    """丟出一個訊息裡帶著秘密字串的例外，而且區域變數裡也有秘密。"""
    game_password = secret
    decrypted = {'accounts': [{'password': game_password}]}
    raise kind(game_password + str(len(decrypted)))


def capture(kind, secret):
    """執行 raise_with_secret 並把例外接住回傳（帶著完整的呼叫堆疊）。"""
    try:
        raise_with_secret(kind, secret)
    except Exception as exc:
        return exc
    raise AssertionError('應該要丟出例外')


class SafeErrorTextTest(unittest.TestCase):
    """哪些錯誤訊息可以寫進記錄檔。"""

    def test_messages_that_may_carry_data_are_dropped(self):
        """ValueError、KeyError、TclError、RuntimeError 的訊息可能夾帶資料，一律不寫。"""
        secret = make_secret('hunter2', 'pw')
        for kind in (ValueError, KeyError, RuntimeError, LookupError, ro_notes.tk.TclError, Exception):
            with self.subTest(kind=kind.__name__):
                self.assertNotIn(secret, ro_notes.safe_error_text(kind(secret)))

    def test_os_errors_keep_code_and_path(self):
        """作業系統錯誤保留錯誤代碼、系統說明與檔案路徑，方便判斷是不是磁碟或權限問題。"""
        text = ro_notes.safe_error_text(PermissionError(13, 'Permission denied', 'X:\\data\\vault.roenc'))
        self.assertIn('13', text)
        self.assertIn('Permission denied', text)
        self.assertIn('vault.roenc', text)
        self.assertNotIn('secret', ro_notes.safe_error_text(OSError('custom text with secret')))

    def test_structural_messages_are_kept(self):
        """只會出現型別與屬性名稱的錯誤訊息照樣記錄，才看得出是哪裡寫錯。"""
        try:
            None.missing_attribute
        except AttributeError as exc:
            self.assertIn('missing_attribute', ro_notes.safe_error_text(exc))
        try:
            [][3]
        except IndexError as exc:
            self.assertIn('index', ro_notes.safe_error_text(exc))

    def test_redact_replaces_sensitive_words(self):
        """redact 把敏感字串換成 ***；太短的字串與空值不處理。"""
        text = ro_notes.redact('密碼是 long-secret-1 與 ab', ['long-secret-1', 'ab', '', None])
        self.assertEqual(text, '密碼是 *** 與 ab')
        self.assertEqual(ro_notes.redact('沒有東西要遮', None), '沒有東西要遮')


class ErrorLogTest(DataCase):
    """錯誤記錄檔的內容、附加方式與大小上限。"""

    def read_log(self):
        """讀出記錄檔的全部文字。"""
        return ro_notes.error_log_path().read_text(encoding='utf-8')

    def test_log_location(self):
        """記錄檔在 data/error.log。"""
        self.assertEqual(ro_notes.error_log_path(), ro_notes.ROOT / 'error.log')

    def test_entry_has_time_type_and_stack_but_no_secret(self):
        """一筆記錄包含時間、版本、錯誤類型與呼叫堆疊，但沒有錯誤訊息裡的秘密，也沒有區域變數的值。"""
        secret = make_secret('S3cret', 'GamePass', '987')
        for kind in (ValueError, KeyError, RuntimeError):
            exc = capture(kind, secret)
            self.assertTrue(ro_notes.log_exception(exc))
        log = self.read_log()
        self.assertNotIn(secret, log)
        self.assertNotIn('S3cret', log)
        self.assertRegex(log, r'==== \d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}')
        self.assertIn(ro_notes.VERSION, log)
        self.assertIn('ValueError', log)
        self.assertIn('KeyError', log)
        self.assertIn('RuntimeError', log)
        self.assertIn('raise_with_secret', log)
        self.assertIn('test_error_reporting.py', log)
        self.assertEqual(log.count(ro_notes.ERROR_ENTRY_MARK + '20'), 3)

    def test_uses_the_given_time(self):
        """記錄的時間來自 now()，格式是 年-月-日 時:分:秒。"""
        with mock.patch.object(ro_notes, 'now', lambda: datetime(2026, 11, 15, 7, 8, 9)):
            ro_notes.log_exception(capture(ValueError, 'x'))
        self.assertIn('==== 2026-11-15 07:08:09', self.read_log())

    def test_sensitive_words_are_masked_everywhere(self):
        """額外指定的敏感字串（例如帳號密碼）就算出現在檔案路徑裡也會被遮掉。"""
        secret = make_secret('Vault', 'Pass', '4455')
        exc = PermissionError(13, 'Permission denied', 'X:\\export\\' + secret + '.csv')
        ro_notes.log_exception(exc, [secret])
        log = self.read_log()
        self.assertNotIn(secret, log)
        self.assertIn('***', log)
        self.assertIn('PermissionError', log)

    def test_chained_errors_are_both_logged_without_messages(self):
        """處理錯誤時又出錯：兩個錯誤的類型都記錄，訊息一樣不寫。"""
        secret = make_secret('Chain', 'Secret', '1')
        try:
            try:
                raise KeyError(secret)
            except KeyError as inner:
                raise RuntimeError(secret) from inner
        except RuntimeError as exc:
            ro_notes.log_exception(exc)
        log = self.read_log()
        self.assertIn('KeyError', log)
        self.assertIn('RuntimeError', log)
        self.assertLess(log.index('KeyError'), log.index('RuntimeError'))
        self.assertNotIn(secret, log)

    def test_log_is_capped_at_about_200_kb(self):
        """記錄檔超過上限時丟掉最舊的記錄：檔案不會無限長大，最新的一筆一定還在。"""
        self.assertEqual(ro_notes.ERROR_LOG_LIMIT, 200_000)
        clock = {'second': 0}

        def ticking():
            """每呼叫一次時間往後一秒，讓每筆記錄的時間都不同。"""
            clock['second'] += 1
            return datetime(2026, 1, 1, 0, 0, 0).replace(minute=clock['second'] // 60 % 60,
                                                         second=clock['second'] % 60,
                                                         hour=clock['second'] // 3600)
        sizes = []
        with mock.patch.object(ro_notes, 'now', ticking):
            for _ in range(900):
                ro_notes.log_exception(capture(ValueError, 'x'))
                sizes.append(ro_notes.error_log_path().stat().st_size)
        self.assertLessEqual(max(sizes), ro_notes.ERROR_LOG_LIMIT)
        self.assertGreater(max(sizes), ro_notes.ERROR_LOG_LIMIT // 2)
        log = self.read_log()
        self.assertTrue(log.startswith('（較舊的記錄已自動刪除）\n' + ro_notes.ERROR_ENTRY_MARK))
        stamps = re.findall(r'==== (\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})', log)
        self.assertEqual(stamps[-1], '2026-01-01 00:15:00')
        self.assertEqual(stamps, sorted(stamps))
        self.assertNotIn('2026-01-01 00:00:01', stamps)

    def test_very_deep_stack_is_shortened(self):
        """遞迴太深的錯誤只記錄頭尾，不會一筆就把記錄檔塞滿。"""
        def dive(depth):
            """一路往下呼叫自己，到底之後出錯。"""
            if depth == 0:
                raise ValueError('bottom')
            return dive(depth - 1)
        try:
            dive(300)
        except ValueError as exc:
            entry = ro_notes.format_error_entry(exc)
        self.assertIn('中間省略', entry)
        self.assertLess(entry.count('函式 dive'), 60)
        self.assertLess(len(entry.encode('utf-8')), 20_000)

    def test_unwritable_log_never_raises(self):
        """記錄檔寫不進去（這裡讓它變成一個資料夾）時回傳 False，不丟出錯誤。"""
        ro_notes.error_log_path().mkdir(parents=True)
        self.assertFalse(ro_notes.log_exception(capture(ValueError, 'x')))
        self.assertFalse(ro_notes.append_error_log('文字'))


class ErrorReporterTest(TkCase):
    """接手 Tkinter 的錯誤回報。"""

    def install(self):
        """安裝錯誤回報，測試結束時拿掉。"""
        reporter = ro_notes.install_error_reporting(self.root)
        self.addCleanup(self.root.__dict__.pop, 'report_callback_exception', None)
        return reporter

    def test_install_overrides_the_tk_handler(self):
        """install_error_reporting 會覆寫主視窗的 report_callback_exception。"""
        reporter = self.install()
        self.assertIsInstance(reporter, ro_notes.ErrorReporter)
        self.assertIs(self.root.report_callback_exception, reporter)

    def test_error_inside_a_tk_callback_is_logged_and_shown(self):
        """Tk 回呼（這裡用 after_idle）裡的錯誤：寫進記錄檔、顯示「操作失敗」，而且都不含秘密。"""
        self.install()
        secret = make_secret('Callback', 'Secret', '77')
        self.root.after_idle(lambda: raise_with_secret(ValueError, secret))
        self.root.update()
        log = ro_notes.error_log_path().read_text(encoding='utf-8')
        self.assertIn('ValueError', log)
        self.assertIn('raise_with_secret', log)
        self.assertNotIn(secret, log)
        self.assertEqual(self.dialogs.kinds(), ['showerror'])
        shown = self.dialogs.all_text()
        self.assertIn('操作失敗', shown)
        self.assertIn('ValueError', shown)
        self.assertIn(str(ro_notes.error_log_path()), shown)
        self.assertNotIn(secret, shown)

    def test_sensitive_provider_is_used(self):
        """reporter.sensitive 提供的字串（帳號密碼）會從記錄裡遮掉。"""
        reporter = self.install()
        secret = make_secret('Provider', 'Pass', '31')
        reporter.sensitive = lambda: [secret]
        exc = FileNotFoundError(2, 'No such file or directory', 'X:\\' + secret + '.csv')
        reporter(type(exc), exc, None)
        log = ro_notes.error_log_path().read_text(encoding='utf-8')
        self.assertNotIn(secret, log)
        self.assertIn('FileNotFoundError', log)

    def test_broken_sensitive_provider_does_not_stop_reporting(self):
        """取得敏感字串的函式自己出錯時，錯誤回報仍然照常運作。"""
        reporter = self.install()
        reporter.sensitive = lambda: 1 / 0
        exc = capture(RuntimeError, 'x')
        reporter(type(exc), exc, exc.__traceback__)
        self.assertIn('RuntimeError', ro_notes.error_log_path().read_text(encoding='utf-8'))
        self.assertEqual(self.dialogs.kinds(), ['showerror'])

    def test_no_second_dialog_while_one_is_open(self):
        """已經有一個「操作失敗」開著時，後續的錯誤只寫記錄，不再疊視窗。"""
        reporter = self.install()
        reporter.showing = True
        exc = capture(RuntimeError, 'x')
        reporter(type(exc), exc, exc.__traceback__)
        self.assertEqual(self.dialogs.calls, [])
        self.assertIn('RuntimeError', ro_notes.error_log_path().read_text(encoding='utf-8'))

    def test_message_is_still_shown_when_the_log_cannot_be_written(self):
        """記錄檔寫不進去時仍然顯示「操作失敗」，並說明記錄檔無法寫入。"""
        reporter = self.install()
        ro_notes.error_log_path().mkdir(parents=True)
        exc = capture(RuntimeError, 'x')
        reporter(type(exc), exc, exc.__traceback__)
        self.assertEqual(self.dialogs.kinds(), ['showerror'])
        self.assertIn('無法寫入', self.dialogs.all_text())

    def test_app_lists_account_secrets_for_masking(self):
        """App.sensitive_strings 回傳所有帳號的登入帳號與密碼，給錯誤回報遮蔽用。"""
        app = self.make_app({'accounts': [
            {'name': '甲', 'login': 'login-one', 'password': 'pass-one', 'memo': ''},
            {'name': '乙', 'login': 'login-two', 'password': '', 'memo': ''}]})
        self.assertEqual(sorted(app.sensitive_strings()), ['login-one', 'login-two', 'pass-one'])


if __name__ == '__main__':
    unittest.main()
