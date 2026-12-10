# -*- coding: utf-8 -*-
"""審查後修正的回歸測試（每一項都對應一個已確認的缺陷，修好之後不能再回來）：

1. 輸入框裡的表情符號被刪掉一半（落單的代理字元）之後，存檔與緊急另存不可以失敗。
2. 表格編輯器：按過工具列、選單、對話框或 Tab 之後，鍵盤焦點要回到格線，快捷鍵才有作用；
   輸入到一半切到別的視窗再切回來（焦點落在視窗本身）也一樣。
3. 閱讀筆記視窗的圖片不可以被回收成空白。
4. 筆記編輯器的復原（Ctrl+Z）要認得圖片：不會刪到旁邊的字，刪掉的圖片復原得回來。
5. build.py 的壓縮檔名跟著版本走，可攜資料夾附上全部的原始碼。
6. README.md、使用說明.txt、更新說明.txt 是 v2.8 的內容，並分列「已完成／已測試／已知限制」。
7. 資料檔的密文損毀時，解鎖失敗的訊息要指出自動備份的位置與數量（D-26）。

全部使用暫存資料夾與假資料；需要 Tk 的測試都在隱藏的視窗上執行，對話框都是假的，不等待任何人。
"""
import sys
from pathlib import Path
import ast
import base64
import contextlib
import copy
import gc
import io
import json
import subprocess
import tempfile
import tkinter as tk
import unittest
import zipfile
from tkinter import ttk
from unittest import mock

from PIL import Image
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

# 不論用哪一種方式執行測試，都找得到同資料夾的 ro_support。
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ro_support import (DataCase, without_legacy_photos, TkCase, PASSWORD, OTHER_PASSWORD, PROJECT, by_row, cached_key, press,
                        set_text, widgets_of)
from test_app_edits import sample_data
from test_table_editor import AppEditorCase, EditorCase, TOOLBAR_LABELS, event
import build
import ro_notes
import table_editor
import table_ops

# ttk.Entry 裡打「ok」加一個表情符號、再按一次 Backspace 之後，Tk 8.6 回傳的就是這個字串：
# 表情符號只被刪掉一半，剩下的半個字變成三個落單的代理字元，無法用 UTF-8 編碼。
BROKEN = 'ok\udced\udca0\udcbd'
REPLACED = 'ok\ufffd\ufffd\ufffd'
EMOJI = '\U0001F600'
RARE_HAN = '\U00020BB7'


def has_lone_surrogate(text):
    """判斷一段文字裡有沒有落單的代理字元（有的話就無法用 UTF-8 編碼）。"""
    return any('\ud800' <= char <= '\udfff' for char in text)


def half_delete_emoji(entry, prefix='ok'):
    """在輸入框裡放「prefix + 表情符號」再按一次 Backspace，回傳輸入框讀回來的字串。

    按鍵是直接呼叫 Tk 綁在 <BackSpace> 上的程序（ttk::entry::Backspace），所以和真的按下去一樣，
    但不需要視窗顯示在螢幕上。Tk 8.6 在 Windows 上會留下半個表情符號。
    """
    entry.delete(0, 'end')
    entry.insert(0, prefix + EMOJI)
    entry.icursor('end')
    entry.tk.call('ttk::entry::Backspace', str(entry))
    return entry.get()


def fast_derive():
    """回傳測試時用來取代 ro_notes.derive 的函式：不必每次都真的跑 600,000 次運算。

    正確的主密碼拿到的是測試資料庫的那把金鑰；其他密碼一律拿到另一把（所以解不開）。
    兩把金鑰都在換掉 derive「之前」先準備好。
    """
    right = cached_key(PASSWORD)[1]
    wrong = cached_key(OTHER_PASSWORD)[1]

    def derive(password, salt):
        """依密碼回傳事先準備好的金鑰（salt 用不到）。"""
        return right if password == PASSWORD else wrong

    return derive


def png_b64(size=(40, 30), color='teal'):
    """產生一張小 PNG，回傳 base64 字串（筆記圖片區塊用）。"""
    buffer = io.BytesIO()
    Image.new('RGB', size, color).save(buffer, format='PNG', optimize=True)
    return base64.b64encode(buffer.getvalue()).decode('ascii')


def new_windows(app, existing):
    """回傳主視窗底下、不在 existing 裡的子視窗（也就是剛才新開的）。"""
    return [child for child in app.root.winfo_children() if child not in existing]


# ---------------------------------------------------------------------------
# 1. 落單的代理字元：文字整理、存檔的最後一道防線、各個輸入欄位
# ---------------------------------------------------------------------------

class CleanTextTest(unittest.TestCase):
    """table_ops.clean_text：只拿掉落單的代理字元，其他內容原樣。"""

    def test_lone_surrogates_are_removed(self):
        """半個表情符號被拿掉，結果可以用 UTF-8 編碼；游標插在表情符號中間打字的情形也一樣。"""
        self.assertEqual(table_ops.clean_text(BROKEN), 'ok')
        split = 'ab\udced\udca0\udcbdX\udced\udcb8\udc80cd'
        self.assertEqual(table_ops.clean_text(split), 'abXcd')
        for text in (BROKEN, split, '\ud83d', '\ude00尾'):
            with self.subTest(text=ascii(text)):
                cleaned = table_ops.clean_text(text)
                self.assertFalse(has_lone_surrogate(cleaned))
                cleaned.encode('utf-8')

    def test_replacement_can_be_chosen(self):
        """可以指定用什麼取代壞字（存檔與匯出用替代字元，讓人看得出那裡原本有東西）。"""
        self.assertEqual(table_ops.clean_text(BROKEN, '\ufffd'), REPLACED)
        self.assertEqual(table_ops.clean_text(BROKEN, '?'), 'ok???')

    def test_complete_characters_are_untouched(self):
        """完整的表情符號、罕用漢字與一般文字都不受影響，而且回傳的是原本的同一個字串。"""
        for text in ('', 'plain ascii', '中文與標點。', 'x' + EMOJI, RARE_HAN + '野家', 'a\tb\nc'):
            with self.subTest(text=text):
                self.assertIs(table_ops.clean_text(text), text)

    def test_other_types_pass_through(self):
        """不是字串的值原樣回傳（輸入框按取消時是 None）。"""
        self.assertIsNone(table_ops.clean_text(None))
        self.assertEqual(table_ops.clean_text(5), 5)
        self.assertIn('clean_text', table_ops.__all__)

    def test_main_program_helpers(self):
        """主程式的 clean_text、has_broken_characters 與 encode_utf8 用的是同一套規則。"""
        self.assertEqual(ro_notes.clean_text(BROKEN), 'ok')
        self.assertIsNone(ro_notes.clean_text(None))
        self.assertTrue(ro_notes.has_broken_characters(BROKEN))
        self.assertFalse(ro_notes.has_broken_characters('abc' + EMOJI))
        normal = '中文' + EMOJI + RARE_HAN
        self.assertEqual(ro_notes.encode_utf8(normal), normal.encode('utf-8'))
        self.assertEqual(ro_notes.encode_utf8(BROKEN), REPLACED.encode('utf-8'))


class BrokenTextVaultTest(DataCase):
    """資料裡就算有落單的代理字元，Vault.save 與 Vault.dump_to 也不可以失敗。"""

    def broken_data(self):
        """帳號備註、表格的欄名與儲存格、筆記標題都夾著半個表情符號的假資料。"""
        return {
            'accounts': [{'name': 'A1', 'login': 'login_one', 'password': 'secret_one', 'memo': BROKEN}],
            'notes': [{'title': BROKEN, 'category': '未分類', 'body': BROKEN,
                       'blocks': [{'type': 'text', 'text': BROKEN, 'tags': []}]}],
            'tables': [{'name': '表', 'category': '未分類', 'columns': ['欄' + BROKEN],
                        'rows': [[BROKEN], ['正常']]}],
        }

    def test_save_succeeds_and_the_file_reads_back(self):
        """存檔成功；檔案解得開、內容是合法的 UTF-8，壞字變成替代字元，其他資料完全不變。"""
        vault = self.make_vault(self.broken_data())
        stored = self.read_file(ro_notes.VAULT)
        self.assertEqual(stored['accounts'][0]['memo'], REPLACED)
        self.assertEqual(stored['accounts'][0]['password'], 'secret_one')
        self.assertEqual(stored['notes'][0]['title'], REPLACED)
        self.assertEqual(stored['tables'][0]['columns'], ['欄' + REPLACED])
        self.assertEqual(stored['tables'][0]['rows'], [[REPLACED], ['正常']])
        self.assertFalse(has_lone_surrogate(json.dumps(stored, ensure_ascii=False)))
        # 記憶體裡的資料沒有被存檔偷偷改掉。
        self.assertEqual(vault.data['accounts'][0]['memo'], BROKEN)
        self.assertEqual(self.leftovers(), [])

    def test_later_changes_keep_being_saved(self):
        """壞字還在資料裡的時候，之後不相干的修改照樣存得進去（以前是從此每一次存檔都失敗）。"""
        vault = self.make_vault(self.broken_data())
        for number in (2, 3):
            vault.data['accounts'].append({'name': 'A' + str(number), 'login': 'l', 'password': 'p', 'memo': ''})
            vault.save()
        names = [account['name'] for account in self.read_file(ro_notes.VAULT)['accounts']]
        self.assertEqual(names, ['A1', 'A2', 'A3'])

    def test_emergency_dump_succeeds_and_can_be_restored(self):
        """緊急另存（dump_to）也成功，而且另存的檔案通過「還原備份」的驗證。"""
        vault = self.make_vault(self.broken_data())
        target = self.base / 'elsewhere' / 'emergency.roenc'
        target.parent.mkdir()
        vault.dump_to(target)
        self.assertEqual(self.read_file(target), self.read_file(ro_notes.VAULT))
        with mock.patch.object(ro_notes, 'derive', fast_derive()):
            ticket = ro_notes.verify_backup(target, PASSWORD)
        self.assertEqual(ticket.data['accounts'][0]['memo'], REPLACED)

    def test_reopening_with_the_real_password_works(self):
        """用真正的開檔流程（Vault.open）重新開啟：讀得回來。"""
        self.make_vault(self.broken_data())
        with mock.patch.object(ro_notes, 'derive', fast_derive()):
            reopened = ro_notes.Vault()
            self.assertTrue(reopened.open(PASSWORD))
        self.assertEqual(reopened.data['tables'][0]['rows'][0], [REPLACED])

    def test_outer_format_is_unchanged(self):
        """外層格式仍然是 version／salt／ciphertext。"""
        self.make_vault(self.broken_data())
        blob = json.loads(ro_notes.VAULT.read_text(encoding='utf-8'))
        self.assertEqual(sorted(blob), ['ciphertext', 'salt', 'version'])
        self.assertEqual(blob['version'], 1)

    def test_complete_emoji_and_rare_characters_round_trip_exactly(self):
        """對照組：完整的表情符號與罕用漢字存檔後一個字都不變。"""
        text = '完整' + EMOJI + RARE_HAN
        vault = self.make_vault({'notes': [{'title': text, 'category': '未分類', 'body': text}]})
        self.assertEqual(self.read_file(ro_notes.VAULT)['notes'][0]['title'], text)
        plain = json.dumps(vault.data, ensure_ascii=False).encode('utf-8')
        self.assertEqual(vault.fernet.decrypt(json.loads(vault._payload())['ciphertext'].encode()), plain)

    def test_export_csv_never_fails_on_broken_text(self):
        """匯出 CSV：壞字換成替代字元，檔案是合法的 UTF-8（加 BOM），不會留下 0 位元組的檔案。"""
        table = {'name': 't', 'category': '未分類', 'columns': ['名稱', '備註'], 'rows': [[BROKEN, 'x' + EMOJI]]}
        target = self.base / 'out.csv'
        ro_notes.export_table_csv(table, target)
        raw = target.read_bytes()
        self.assertTrue(raw.startswith(b'\xef\xbb\xbf'))
        self.assertEqual(raw.decode('utf-8-sig').splitlines(), ['名稱,備註', REPLACED + ',x' + EMOJI])


class MasterPasswordKeyTest(unittest.TestCase):
    """derive：一般的密碼算出來的金鑰不變；夾著壞字的密碼不會丟錯。"""

    SALT = bytes(range(16))

    def test_normal_password_gives_the_same_key_as_before(self):
        """含中文與表情符號的密碼：和 v2.4 的算法（password.encode('utf-8')）得到同一把金鑰。"""
        password = '密碼pw-' + EMOJI
        kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=self.SALT, iterations=600000)
        expected = Fernet(base64.urlsafe_b64encode(kdf.derive(password.encode('utf-8'))))
        token = ro_notes.derive(password, self.SALT).encrypt(b'payload')
        self.assertEqual(expected.decrypt(token), b'payload')

    def test_broken_password_does_not_raise(self):
        """密碼框裡刪到一半的表情符號：照樣算得出金鑰（之後只會被當成密碼錯誤）。"""
        key = ro_notes.derive('abc123' + BROKEN[2:], self.SALT)
        self.assertEqual(key.decrypt(key.encrypt(b'x')), b'x')


class BrokenInputFormsTest(TkCase):
    """真正的輸入框：打表情符號再按一次 Backspace，資料裡不會留下壞字，存檔也都成功。"""

    def setUp(self):
        """用假資料建立 App。"""
        super().setUp()
        self.app = self.make_app(sample_data())
        self.data = self.app.data

    def on_disk(self):
        """回傳目前資料檔裡的資料。"""
        return self.read_file(ro_notes.VAULT)

    def assert_saved_cleanly(self):
        """確認沒有跳出任何訊息（沒有「儲存失敗」）、沒有未存的修改，而且磁碟與記憶體一致。"""
        self.assertEqual(self.dialogs.calls, [])
        self.assertFalse(self.app.unsaved)
        self.assertEqual(self.on_disk(), json.loads(json.dumps(self.data)))

    def test_plain_form_values_are_cleaned(self):
        """一般的欄位表單（FormDialog）：讀出來的內容沒有壞字。"""
        form = ro_notes.FormDialog(self.root, '測試', [('memo', '備註'), ('name', '名稱')], show=False)
        self.addCleanup(self.destroy_window, form.win)
        raw = half_delete_emoji(form.entries['memo'])
        self.assertEqual(ro_notes.clean_text(raw), 'ok')
        set_text(form.entries['name'], '  ' + BROKEN + '  ')
        values = form.values()
        self.assertEqual(values, {'memo': 'ok', 'name': 'ok'})

    def test_account_form(self):
        """帳號表單的備註欄：存進去的是乾淨的文字，而且真的寫進了資料檔。"""
        def script(win):
            """在備註欄打表情符號、刪掉一半，然後儲存。"""
            entries = by_row(widgets_of(win, ttk.Entry))
            half_delete_emoji(entries[3])
            press(win, '儲存')

        self.play_user(self.app, script)
        self.app.accounts_tree.selection_set('0')
        self.app.edit_account()
        self.assertEqual(self.data['accounts'][0]['memo'], 'ok')
        self.assertEqual(self.data['accounts'][0]['password'], 'main_secret')
        self.assert_saved_cleanly()

    def test_character_form(self):
        """角色表單的名稱、備註與自訂職業：都不會留下壞字。"""
        def script(win):
            """名稱與備註各刪掉半個表情符號，職業改成自訂並夾著壞字，然後儲存。"""
            entries = by_row(widgets_of(win, ttk.Entry))
            combos = by_row(widgets_of(win, ttk.Combobox))
            half_delete_emoji(entries[0], '新角色')
            half_delete_emoji(entries[9])
            combos[2].set('自訂')
            combos[2].event_generate('<<ComboboxSelected>>')
            combos[3].set('流浪者' + BROKEN[2:])
            press(win, '儲存')

        self.play_user(self.app, script)
        self.app.add_character()
        added = self.data['characters'][-1]
        self.assertEqual((added['name'], added['memo'], added['job']), ('新角色', 'ok', '流浪者'))
        self.assert_saved_cleanly()

    def test_route_form(self):
        """航點表單的目的地與備註。"""
        def script(win):
            """選角色，目的地刪掉半個表情符號，備註夾著壞字，然後儲存。"""
            pilot = widgets_of(win, ttk.Combobox)[0]
            pilot.set('貓貓02')
            half_delete_emoji(widgets_of(win, ttk.Entry)[0], '斐揚')
            widgets_of(win, tk.Text)[0].insert('1.0', '樹屋' + BROKEN[2:])
            press(win, '儲存')

        self.play_user(self.app, script)
        self.app.add_route()
        self.assertEqual(self.data['routes'][-1], {'pilot': '貓貓02', 'destination': '斐揚', 'memo': '樹屋'})
        self.assert_saved_cleanly()

    def test_note_title_category_and_body(self):
        """筆記視窗的標題、分類與內文。"""
        def script(win):
            """標題刪掉半個表情符號，分類與內文夾著壞字，然後儲存。"""
            half_delete_emoji(widgets_of(win, ttk.Entry)[0], '新筆記')
            widgets_of(win, ttk.Combobox)[0].set('心得' + BROKEN[2:])
            widgets_of(win, tk.Text)[0].insert('end', '第一行' + BROKEN[2:] + '第二行')
            press(win, '確認儲存')

        self.play_user(self.app, script)
        self.app.add_note()
        note = self.data['notes'][-1]
        self.assertEqual((note['title'], note['category'], note['body']), ('新筆記', '心得', '第一行第二行'))
        self.assertEqual(note['blocks'], [{'type': 'text', 'text': '第一行第二行', 'tags': []}])
        self.assert_saved_cleanly()

    def test_category_names(self):
        """管理分類：新增的分類名稱不會留下壞字。"""
        existing = set(self.app.root.winfo_children())
        self.app.manage_categories()
        window = new_windows(self.app, existing)[0]
        self.addCleanup(self.destroy_window, window)
        self.dialogs.string_answers = ['心得' + BROKEN[2:]]
        press(window, '新增')
        self.assertIn('心得', self.data['note_categories'])
        self.assertFalse(has_lone_surrogate(json.dumps(self.data, ensure_ascii=False)))
        self.assertEqual(self.on_disk()['note_categories'], self.data['note_categories'])

    def test_broken_text_already_in_the_data_never_blocks_saving(self):
        """最後一道防線：壞字不管從哪裡進到資料，之後的每一次存檔、緊急另存與匯出都成功。"""
        self.data['tables'][0]['rows'][0][0] = BROKEN
        fields = {'name': 'A3', 'login': 'third', 'password': 'pw3', 'memo': ''}
        self.assertIsNone(self.app.apply_account(fields))
        self.assertEqual(self.dialogs.calls, [])
        self.assertFalse(self.app.unsaved)
        stored = self.on_disk()
        self.assertEqual([account['name'] for account in stored['accounts']], ['主帳號', '航空帳號', 'A3'])
        self.assertEqual(stored['tables'][0]['rows'][0][0], REPLACED)
        self.assertTrue(self.app.save())
        target = self.base / 'emergency.roenc'
        self.app.vault.dump_to(target)
        self.assertEqual(self.read_file(target), stored)
        exported = self.base / 'table.csv'
        self.assertTrue(self.app.export_table_to(self.data['tables'][0], exported))
        self.assertEqual(exported.read_bytes().decode('utf-8-sig').splitlines(), ['名稱,數量', REPLACED + ',10'])
        self.assertEqual(self.dialogs.calls, [])


class BrokenInputTableEditorTest(AppEditorCase):
    """表格編輯器（真正的 App 與暫存資料庫）：編輯框、欄名與貼上都不會留下壞字。"""

    def test_edit_box_with_a_half_deleted_emoji(self):
        """編輯框裡打表情符號再按一次 Backspace 後按 Enter：存進去的是「ok」，存檔成功。"""
        editor = self.open_from_list(0)
        self.fixed_bbox(editor)
        self.assertTrue(editor.begin_edit(0, 0))
        raw = half_delete_emoji(editor.edit_entry())
        self.assertEqual(ro_notes.clean_text(raw), 'ok')
        self.assertEqual(editor.on_overlay_enter(), 'break')
        self.assertEqual(self.data['tables'][0]['rows'][0], ['ok', '10'])
        self.assertEqual(self.dialogs.calls, [])
        self.assertFalse(self.app.unsaved)
        self.assertFalse(editor.unsaved)
        self.assertEqual(self.on_disk()['tables'][0]['rows'][0], ['ok', '10'])
        # 之後不相干的修改也照樣存得進去。
        self.assertIsNone(self.app.apply_account({'name': 'A3', 'login': 'x', 'password': 'y', 'memo': ''}))
        self.assertEqual(len(self.on_disk()['accounts']), 3)

    def test_complete_emoji_is_kept(self):
        """對照組：完整的表情符號原樣存進去、讀得回來。"""
        editor = self.open_from_list(0)
        self.assertTrue(editor.commit_cell(0, 0, 'x' + EMOJI))
        self.assertEqual(self.on_disk()['tables'][0]['rows'][0][0], 'x' + EMOJI)

    def test_column_names_and_pasted_text(self):
        """輸入的欄名與貼上的文字：壞字先拿掉才寫進表格。"""
        editor = self.open_from_list(0)
        self.dialogs.string_answers = ['產地' + BROKEN[2:]]
        self.assertEqual(editor.prompt_add_column(), 2)
        self.assertEqual(self.data['tables'][0]['columns'], ['名稱', '數量', '產地'])
        self.clipboard = BROKEN + '\t5\t' + BROKEN[2:] + '南方'
        self.assertIsNotNone(editor.paste_from_clipboard('append'))
        self.assertEqual(self.data['tables'][0]['rows'][-1], ['ok', '5', '南方'])
        self.assertFalse(has_lone_surrogate(json.dumps(self.data, ensure_ascii=False)))
        self.assertEqual(self.on_disk()['tables'][0], self.data['tables'][0])
        self.assertNotIn('showerror', self.dialogs.kinds())
        self.assertFalse(self.app.unsaved)


class BrokenPasswordTest(TkCase):
    """主密碼的輸入框也可能留下半個表情符號：不可以當掉，也不可以誤報成檔案格式有誤。"""

    BROKEN_PASSWORD = 'abc123' + BROKEN[2:]

    def test_new_master_password_with_a_broken_character_is_refused(self):
        """建立主密碼：含壞字時說明原因並重問；之後用正常的密碼建立成功。"""
        self.dialogs.string_answers = [self.BROKEN_PASSWORD, 'good-pass-1', 'good-pass-1']
        app = ro_notes.App(self.make_window())
        self.assertTrue(app.ready)
        self.assertEqual(self.dialogs.kinds(), ['showinfo', 'askstring', 'showerror', 'askstring', 'askstring'])
        self.assertIn('不完整的字元', self.dialogs.texts('showerror')[0])
        self.assertTrue(ro_notes.Vault().open('good-pass-1'))

    def test_unlocking_with_a_broken_password_is_just_a_wrong_password(self):
        """解鎖時打出壞字：顯示「主密碼錯誤」並可以再試，不會說成檔案格式有誤後直接結束。

        （v2.9：用沒有舊格式照片的資料，解鎖後才不會自動升級而改寫資料檔。）
        """
        self.make_vault(without_legacy_photos(sample_data()))
        before = ro_notes.VAULT.read_bytes()
        self.dialogs.string_answers = [self.BROKEN_PASSWORD, PASSWORD]
        app = ro_notes.App(self.make_window())
        self.assertTrue(app.ready)
        self.assertEqual(self.dialogs.kinds(), ['askstring', 'showerror', 'askstring'])
        text = self.dialogs.all_text()
        self.assertIn('主密碼錯誤', text)
        self.assertNotIn('格式有誤', text)
        self.assertEqual(ro_notes.VAULT.read_bytes(), before)

    def test_changing_to_a_broken_password_is_refused(self):
        """變更主密碼：新密碼含壞字時拒絕，資料檔不變；驗證舊密碼時打出壞字只會是「驗證失敗」。"""
        app = self.make_app(sample_data())
        before = ro_notes.VAULT.read_bytes()
        self.dialogs.string_answers = [PASSWORD, self.BROKEN_PASSWORD]
        app.change_master_password()
        self.assertEqual(self.dialogs.kinds(), ['askstring', 'askstring', 'showerror'])
        self.assertIn('密碼無法使用', self.dialogs.all_text())
        self.dialogs.calls.clear()
        self.dialogs.string_answers = [self.BROKEN_PASSWORD]
        app.change_master_password()
        self.assertEqual(self.dialogs.kinds(), ['askstring', 'showerror'])
        self.assertIn('驗證失敗', self.dialogs.all_text())
        self.assertEqual(ro_notes.VAULT.read_bytes(), before)


# ---------------------------------------------------------------------------
# 2. 表格編輯器的鍵盤焦點
# ---------------------------------------------------------------------------

class GridFocusTest(EditorCase):
    """所有快捷鍵都綁在格線上，所以每個操作與對話框結束後，鍵盤焦點都要回到格線；
    焦點也不可以停在視窗本身（切到別的視窗再切回來時），要轉交給格線。

    隱藏的視窗拿不到真正的鍵盤焦點，所以這裡記錄的是「程式要求把焦點放到哪裡」。
    """

    def watch_grid_focus(self, editor=None):
        """把格線的 focus_set 換成記錄用的函式，回傳記錄清單（每要求一次就多一筆 'grid'）。"""
        editor = editor or self.editor
        calls = []
        editor.tree.focus_set = lambda: calls.append('grid')
        return calls

    def test_shortcuts_live_on_the_grid_only(self):
        """前提：快捷鍵只綁在格線上，視窗本身沒有（所以焦點離開格線它們就沒有反應）。"""
        for sequence in ('<Delete>', '<Control-z>', '<Control-v>', '<Return>', '<F2>'):
            self.assertTrue(self.editor.tree.bind(sequence), sequence)
            self.assertFalse(self.editor.window.bind(sequence), sequence)

    def test_toolbar_buttons_never_take_the_keyboard_focus(self):
        """13 個工具列按鈕都不接收焦點：用滑鼠按它們時，焦點留在格線或編輯框上。"""
        self.assertEqual(sorted(self.editor.buttons), sorted(TOOLBAR_LABELS))
        for label, button in self.editor.buttons.items():
            with self.subTest(label=label):
                self.assertEqual(str(button.cget('takefocus')), '0')

    def test_every_toolbar_command_gives_the_focus_back(self):
        """每一個工具列按鈕做完（不論成功、取消或只是提示）之後，最後一次要求焦點的對象都是格線。"""
        calls = self.watch_grid_focus()
        for label in TOOLBAR_LABELS:
            with self.subTest(label=label):
                calls.clear()
                self.dialogs.yesno_default = True
                self.editor.buttons[label].invoke()
                self.assertTrue(calls, label + ' 做完之後沒有把焦點放回格線')
                self.assertEqual(calls[-1], 'grid')
        self.assertFalse(self.editor.closed)

    def test_deleting_rows_from_the_toolbar_then_undoing_with_the_keyboard(self):
        """回報的情境：從工具列刪除列（確認框說可以按 Ctrl+Z 還原）之後，焦點在格線，Ctrl+Z 有作用。"""
        calls = self.watch_grid_focus()
        self.editor.select_rows([0, 1])
        self.editor.buttons['刪除選取列'].invoke()
        self.assertEqual(len(self.table['rows']), 1)
        self.assertIn('Ctrl+Z', self.dialogs.texts('askyesno')[0])
        self.assertEqual(calls[-1], 'grid')
        self.assertEqual(self.editor.on_key_undo(event()), 'break')
        self.assertEqual(len(self.table['rows']), 3)

    def test_keyboard_shortcuts_also_end_on_the_grid(self):
        """用快捷鍵做的操作（Delete、Ctrl+V、Ctrl+Z）中途會跳出確認框：做完之後焦點同樣留在格線。"""
        calls = self.watch_grid_focus()
        self.editor.select_rows([0])
        self.clipboard = '新值'
        for name, handler in (('Delete', self.editor.on_key_delete), ('Ctrl+V', self.editor.on_key_paste),
                              ('Ctrl+Z', self.editor.on_key_undo)):
            with self.subTest(key=name):
                calls.clear()
                self.assertEqual(handler(event()), 'break')
                self.assertTrue(calls)
                self.assertEqual(calls[-1], 'grid')
        self.assertEqual(len(self.table['rows']), 2)

    def test_focus_comes_back_even_when_the_command_fails(self):
        """操作中途出錯：錯誤照樣往外丟（交給錯誤回報），但焦點還是會放回格線。"""
        calls = self.watch_grid_focus()

        def explode():
            """模擬操作出錯。"""
            raise RuntimeError('boom')

        with self.assertRaises(RuntimeError):
            self.editor.run_command(explode)
        self.assertEqual(calls, ['grid'])
        self.assertEqual(self.editor.run_command(lambda: 'done'), 'done')

    def test_context_menu_commands_give_the_focus_back(self):
        """右鍵選單的項目做完之後，焦點同樣回到格線。"""
        calls = self.watch_grid_focus()
        menu = self.editor.build_menu(self.editor.heading_menu_items(0))
        labels = [menu.entrycget(index, 'label') if menu.type(index) == 'command' else None
                  for index in range(menu.index('end') + 1)]
        menu.invoke(labels.index('欄右移'))
        self.assertEqual(self.table['columns'], ['數量', '名稱', '備註'])
        self.assertEqual(calls[-1], 'grid')

    def test_an_open_edit_box_keeps_the_focus(self):
        """操作結束時如果編輯框開著（例如選單的「編輯儲存格」），焦點給編輯框，不是格線。"""
        self.fixed_bbox(self.editor)
        calls = self.watch_grid_focus()
        menu = self.editor.build_menu(self.editor.cell_menu_items())
        menu.invoke(0)
        entry = self.editor.edit_entry()
        self.assertIsNotNone(entry)
        self.assertEqual(calls, [])
        focused = []
        entry.focus_set = lambda: focused.append('entry')
        self.editor.restore_focus()
        self.assertEqual((focused, calls), (['entry'], []))

    def test_every_dialog_gives_the_focus_back(self):
        """確認框、警告、提示、文字與數字輸入、開檔與存檔對話框：關掉之後焦點都回到格線。"""
        calls = self.watch_grid_focus()
        self.dialogs.string_answers = ['答']
        self.int_answers = [3]
        prompts = [
            ('confirm', lambda: self.editor.confirm('標題', '訊息'), True),
            ('warn', lambda: self.editor.warn('標題', '訊息'), None),
            ('info', lambda: self.editor.info('標題', '訊息'), None),
            ('ask_text', lambda: self.editor.ask_text('標題', '訊息'), '答'),
            ('ask_int', lambda: self.editor.ask_int('標題', '訊息'), 3),
            ('ask_open_path', self.editor.ask_open_path, ''),
            ('ask_save_path', self.editor.ask_save_path, ''),
        ]
        for name, ask, expected in prompts:
            with self.subTest(name=name):
                calls.clear()
                self.assertEqual(ask(), expected)
                self.assertEqual(calls, ['grid'])

    def test_closing_a_focused_edit_box_hands_the_focus_to_the_grid(self):
        """編輯框握著焦點時被關掉（例如拖動捲軸、滾輪）：焦點交還給格線，不會落到視窗本身。"""
        self.fixed_bbox(self.editor)
        calls = self.watch_grid_focus()
        self.assertTrue(self.editor.begin_edit(0, 0))
        self.editor.has_focus = lambda widget: widget is self.editor.edit_entry()
        self.type_text(self.editor, '銅礦')
        self.editor.scroll_rows('moveto', '0.0')
        self.assertIsNone(self.editor.editing())
        self.assertEqual(self.table['rows'][0][0], '銅礦')
        self.assertEqual(calls, ['grid'])

    def test_edit_box_that_already_lost_the_focus_does_not_steal_it_back(self):
        """編輯框是因為使用者點了別的地方而關掉的：不去搶焦點。隱藏的視窗裡誰都沒有焦點。"""
        self.fixed_bbox(self.editor)
        self.assertFalse(self.editor.has_focus(self.editor.tree))
        calls = self.watch_grid_focus()
        self.assertTrue(self.editor.begin_edit(0, 0))
        entry = self.editor.edit_entry()
        self.assertFalse(self.editor.has_focus(entry))
        self.editor.on_overlay_focus_out(event(widget=entry))
        self.assertIsNone(self.editor.editing())
        self.assertEqual(calls, [])

    def lose_focus_while_typing(self):
        """回報情境的前半段：按 Enter 存一格（下一列的編輯框自動開啟），然後切到別的程式。

        編輯框因為失去焦點而提交、被銷毀；這時不可以去搶焦點。回傳「要求把焦點放到格線」的記錄清單。
        """
        editor = self.editor
        self.fixed_bbox(editor)
        self.assertTrue(editor.begin_edit(0, 0))
        self.type_text(editor, '銅礦')
        self.assertEqual(editor.on_overlay_enter(event()), 'break')
        self.assertEqual(editor.editing(), (1, 0))
        entry = editor.edit_entry()
        self.type_text(editor, '打到一半')
        calls = self.watch_grid_focus()
        editor.on_overlay_focus_out(event(widget=entry))
        self.assertIsNone(editor.editing())
        self.assertFalse(entry.winfo_exists())
        self.assertEqual(self.table['rows'][0][0], '銅礦')
        self.assertEqual(self.table['rows'][1][0], '打到一半')
        self.assertEqual(calls, [])
        return calls

    def test_coming_back_to_the_window_hands_the_focus_to_the_grid(self):
        """輸入到一半切到別的程式再切回來：焦點落在視窗本身（編輯框已經銷毀），要轉交給格線。

        視窗本身沒有任何按鍵綁定；不轉交的話方向鍵、Enter、F2、Delete、Ctrl+V、Ctrl+Z 全部沒有反應。
        """
        calls = self.lose_focus_while_typing()
        editor = self.editor
        editor.has_focus = lambda widget: widget is editor.window
        editor.on_window_focus_in(event(widget=editor.window))
        self.assertEqual(calls, ['grid'])
        self.assertIsNone(editor.editing())

    def test_focus_in_event_reaches_the_grid_through_the_real_binding(self):
        """同一個情境真的送一次 <FocusIn> 給視窗：事件經過 Tk 的綁定，格線被要求接手焦點。

        event_generate 只把事件交給綁定：不改 Tk 的焦點紀錄，不會向作業系統要求焦點，視窗也仍然是隱藏的；
        所以「焦點停在視窗本身」這個狀態用假的 has_focus 表示。
        送給格線的 <FocusIn> 一樣會經過視窗的綁定（子元件的事件也會送到所屬的視窗），那一次不可以處理。
        """
        calls = self.lose_focus_while_typing()
        editor = self.editor
        window = editor.window
        self.assertTrue(window.bind('<FocusIn>'))
        editor.has_focus = lambda widget: widget is window
        editor.tree.event_generate('<FocusIn>')
        self.assertEqual(calls, [])
        window.event_generate('<FocusIn>')
        self.assertEqual(calls, ['grid'])
        self.assertEqual(window.state(), 'withdrawn')

    def test_window_focus_in_never_takes_the_focus_from_another_widget(self):
        """焦點進到視窗裡的元件時，事件也會經過視窗的綁定：這些情況都不處理，不會把焦點搶到格線。"""
        editor = self.editor
        calls = self.watch_grid_focus()
        # 事件是給格線的（子元件的事件也會送到所屬視窗的綁定）。
        editor.has_focus = lambda widget: widget is editor.window
        editor.on_window_focus_in(event(widget=editor.tree))
        # 事件是給視窗的，但焦點其實已經在格線上（焦點只是「經過」視窗）。
        editor.has_focus = lambda widget: widget is editor.tree
        editor.on_window_focus_in(event(widget=editor.window))
        # 事件遲到了：處理的時候整個程式已經沒有焦點（使用者又切走了）。
        editor.has_focus = lambda widget: False
        editor.on_window_focus_in(event(widget=editor.window))
        self.assertEqual(calls, [])

    def test_window_focus_in_gives_an_open_edit_box_the_focus(self):
        """編輯框開著時視窗本身拿到焦點：交給編輯框（可以繼續打字），不是格線，編輯框也不會被關掉。"""
        editor = self.editor
        self.fixed_bbox(editor)
        calls = self.watch_grid_focus()
        self.assertTrue(editor.begin_edit(0, 0))
        entry = editor.edit_entry()
        focused = []
        entry.focus_set = lambda: focused.append('entry')
        editor.has_focus = lambda widget: widget is editor.window
        editor.on_window_focus_in(event(widget=editor.window))
        self.assertEqual((focused, calls), (['entry'], []))
        self.assertEqual(editor.editing(), (0, 0))

    def test_window_focus_in_does_nothing_once_the_window_is_closed(self):
        """視窗關閉之後收到遲到的 <FocusIn>：不再要求焦點，也不出錯。"""
        editor = self.editor
        calls = self.watch_grid_focus()
        window = editor.window
        editor.has_focus = lambda widget: True
        editor.close()
        editor.on_window_focus_in(event(widget=window))
        editor.on_window_focus_in(None)
        self.assertEqual(calls, [])

    def test_restore_focus_does_nothing_once_the_window_is_closed(self):
        """視窗關閉之後不再要求焦點（不會把已經關掉的視窗叫回來）。"""
        calls = self.watch_grid_focus()
        self.editor.close()
        self.editor.restore_focus()
        self.assertEqual(calls, [])

    def test_tab_moves_between_cells_and_never_leaves_the_grid(self):
        """Tab／Shift+Tab 在格線裡是換到下一格／上一格，回傳 'break'（焦點不會被移到別的元件）。"""
        editor = self.editor
        for sequence in ('<Tab>', '<Shift-Tab>'):
            self.assertTrue(editor.tree.bind(sequence), sequence)
        self.assertEqual(editor.on_key_tab(event()), 'break')
        self.assertEqual((editor.current_row, editor.current_col), (0, 1))
        self.assertEqual(editor.on_key_tab(event()), 'break')
        self.assertEqual(editor.on_key_tab(event()), 'break')
        self.assertEqual((editor.current_row, editor.current_col), (1, 0))
        self.assertEqual(editor.selected_rows(), [1])
        self.assertEqual(editor.on_key_back_tab(event()), 'break')
        self.assertEqual((editor.current_row, editor.current_col), (0, 2))
        self.assertEqual(editor.on_key_tab(event(state=table_editor.SHIFT_MASK)), 'break')
        self.assertEqual((editor.current_row, editor.current_col), (0, 1))
        self.assert_untouched()

    def test_tab_stops_at_the_first_and_last_cell(self):
        """第一格再往前、最後一格再往後都留在原地：不會產生新的一列，也不會存檔。"""
        editor = self.editor
        self.assertEqual(editor.step_cell(-1), (0, 0))
        editor.set_current(2, 2)
        self.assertEqual(editor.step_cell(1), (2, 2))
        self.assertIsNone(editor.editing())
        self.assert_untouched()
        empty = self.open(self.make_table(rows=[]))
        self.assertEqual(empty.on_key_tab(event()), 'break')
        self.assertEqual(empty.table['rows'], [])

    def test_tab_commits_an_open_edit_box_first(self):
        """沒有經過編輯框的 Tab（例如編輯框失去焦點後按 Tab）：先提交輸入中的內容再移動。"""
        self.fixed_bbox(self.editor)
        self.assertTrue(self.editor.begin_edit(0, 0))
        self.type_text(self.editor, '銅礦')
        self.assertEqual(self.editor.step_cell(1), (0, 1))
        self.assertEqual(self.table['rows'][0][0], '銅礦')
        self.assertIsNone(self.editor.editing())


# ---------------------------------------------------------------------------
# 3、4. 筆記視窗：閱讀視窗的圖片、復原與圖片
# ---------------------------------------------------------------------------

class ReadingWindowImagesTest(TkCase):
    """閱讀筆記視窗裡的圖片不可以在視窗開好之後被回收（變成空白）。"""

    def image_note(self):
        """一篇含兩張圖片的筆記。"""
        return {'title': '圖文', 'category': '未分類', 'body': '開頭\n結尾',
                'blocks': [{'type': 'text', 'text': '開頭\n', 'tags': []},
                           {'type': 'image', 'data': png_b64(color='navy')},
                           {'type': 'image', 'data': png_b64((60, 20), 'orange')},
                           {'type': 'text', 'text': '\n結尾', 'tags': []}]}

    def live_images(self, body):
        """回傳文字元件裡每張圖片的 (Tk 圖片名稱, 是否還存在, 寬度)。"""
        tk_images = set(body.tk.splitlist(body.tk.call('image', 'names')))
        found = []
        for _kind, _name, index in body.dump('1.0', 'end-1c', image=True):
            image = str(body.image_cget(index, 'image'))
            width = int(body.tk.call('image', 'width', image)) if image in tk_images else 0
            found.append((image, image in tk_images, width))
        return found

    def test_double_clicking_a_note_keeps_its_pictures(self):
        """從清單開啟筆記（等於雙擊）：視窗開好、垃圾回收跑過之後，兩張圖片都還在。"""
        app = self.make_app({'notes': [self.image_note()]})
        existing = set(app.root.winfo_children())
        self.assertTrue(app.select_item(app.library_tree, 'notes:0'))
        app.open_library_item()
        gc.collect()
        window = new_windows(app, existing)[0]
        self.addCleanup(self.destroy_window, window)
        body = widgets_of(window, tk.Text)[0]
        self.assertEqual(str(body.cget('state')), 'disabled')
        images = self.live_images(body)
        self.assertEqual(len(images), 2)
        self.assertEqual([alive for _image, alive, _width in images], [True, True])
        self.assertEqual([width for _image, _alive, width in images], [40, 60])
        self.assertIsInstance(body.note_body, ro_notes.NoteBody)
        self.assertEqual(len(body.note_body.photos), 2)

    def test_opening_the_reading_window_directly(self):
        """直接呼叫 make_rich_window(筆記, True)：回傳之後圖片也還在，而且沒有改動資料。"""
        note = self.image_note()
        app = self.make_app({'notes': [note]})
        before = ro_notes.VAULT.read_bytes()
        existing = set(app.root.winfo_children())
        self.assertIsNone(app.make_rich_window(app.data['notes'][0], True))
        gc.collect()
        window = new_windows(app, existing)[0]
        self.addCleanup(self.destroy_window, window)
        images = self.live_images(widgets_of(window, tk.Text)[0])
        self.assertEqual([alive for _image, alive, _width in images], [True, True])
        self.assertEqual(app.data['notes'][0], note)
        self.assertEqual(ro_notes.VAULT.read_bytes(), before)

    def test_text_widget_keeps_its_note_body_alive(self):
        """只留著文字元件、不留 NoteBody：預覽圖一樣活著（元件自己握著 NoteBody）。"""
        text = tk.Text(self.root)
        self.addCleanup(text.destroy)
        ro_notes.NoteBody(text).load(self.image_note())
        gc.collect()
        self.assertEqual([alive for _image, alive, _width in self.live_images(text)], [True, True])


class NoteUndoTest(TkCase):
    """筆記編輯區的復原（Ctrl+Z）認得圖片：不會刪到旁邊的字，刪掉的圖片復原得回來。"""

    def make_body(self, note=None):
        """在隱藏的主視窗上建立文字元件與 NoteBody；note 有給就先載入。回傳 (NoteBody, Text)。"""
        text = tk.Text(self.root, undo=True)
        self.addCleanup(text.destroy)
        body = ro_notes.NoteBody(text)
        if note is not None:
            body.load(note)
        return body, text

    def picture(self):
        """一張要插入的新圖片。"""
        return Image.new('RGB', (50, 40), 'green')

    def shape(self, body):
        """把目前的內容簡化成清單：文字區塊是文字，圖片區塊是 '<圖>'。"""
        return [part['text'] if part.get('type') == 'text' else '<圖>' for part in body.blocks()]

    def three_blocks(self):
        """文字（粗體）、圖片、文字 三個區塊。"""
        return [{'type': 'text', 'text': 'ab', 'tags': ['bold']},
                {'type': 'image', 'data': png_b64()},
                {'type': 'text', 'text': 'cd', 'tags': []}]

    def undo_all(self, text, limit=10):
        """一直復原到沒有東西可以復原為止，回傳復原了幾步。"""
        steps = 0
        for _ in range(limit):
            try:
                text.edit_undo()
            except tk.TclError:
                break
            steps += 1
        return steps

    def test_undo_after_inserting_a_picture_removes_only_the_picture(self):
        """回報的情境 (a)：打字 → 游標移到最前面 → 貼圖 → 按兩次復原，文字一個字都沒少。"""
        body, text = self.make_body({})
        text.insert('1.0', 'hello')
        text.edit_separator()
        text.mark_set('insert', '1.0')
        body.insert_new_image(self.picture())
        self.assertEqual(self.shape(body), ['<圖>', '\nhello'])
        text.edit_undo()
        self.assertEqual(body.blocks(), [{'type': 'text', 'text': 'hello', 'tags': []}])
        with self.assertRaises(tk.TclError):
            text.edit_undo()
        self.assertEqual(body.blocks(), [{'type': 'text', 'text': 'hello', 'tags': []}])
        self.assertEqual(body.photos, {})

    def test_picture_in_the_middle_of_a_line(self):
        """圖片插在一行字的中間再復原：前後的字都還在（以前會只剩下最後一個字）。"""
        body, text = self.make_body({})
        text.insert('1.0', 'hello world')
        text.edit_separator()
        text.mark_set('insert', '1.5')
        body.insert_new_image(self.picture())
        self.assertEqual(self.shape(body), ['hello', '<圖>', '\n world'])
        self.assertEqual(self.undo_all(text), 1)
        self.assertEqual(self.shape(body), ['hello world'])

    def test_existing_text_is_never_eaten(self):
        """既有筆記：在第一行結尾打字，再到行首插圖，連按復原：原本就有的字不會被刪掉。"""
        body, text = self.make_body({'body': 'line1\nline2'})
        text.insert('1.end', ' typed')
        text.edit_separator()
        text.mark_set('insert', '1.0')
        body.insert_new_image(self.picture())
        self.undo_all(text)
        self.assertEqual(self.shape(body), ['line1 typed\nline2'])

    def test_text_typed_after_the_picture_is_undone_first(self):
        """插圖之後打的字先復原（交給 Tk），再按一次才輪到那張圖片。"""
        body, text = self.make_body({'body': 'abc'})
        text.mark_set('insert', 'end-1c')
        body.insert_new_image(self.picture())
        text.insert('end-1c', 'XYZ')
        text.edit_separator()
        self.assertEqual(self.shape(body), ['abc', '<圖>', '\nXYZ'])
        text.edit_undo()
        self.assertEqual(self.shape(body), ['abc', '<圖>', '\n'])
        self.assertTrue(body.can_undo_image_change())
        text.edit_undo()
        self.assertEqual(self.shape(body), ['abc'])
        self.assertFalse(body.can_undo_image_change())

    def test_undo_brings_a_deleted_picture_back(self):
        """回報的情境 (b)：刪掉含圖片的範圍再復原，文字、樣式與圖片都回到原位，圖片是原本的區塊。"""
        blocks = self.three_blocks()
        original = copy.deepcopy(blocks)
        body, text = self.make_body({'blocks': blocks})
        text.delete('1.1', '1.4')
        self.assertEqual(self.shape(body), ['a', 'd'])
        self.assertTrue(body.can_undo_image_change())
        text.edit_undo()
        restored = body.blocks()
        self.assertEqual(restored, original)
        self.assertIs(restored[1], blocks[1])
        self.assertEqual(len(body.photos), 1)
        with self.assertRaises(tk.TclError):
            text.edit_undo()
        self.assertEqual(body.blocks(), original)

    def test_typing_over_a_selection_with_a_picture(self):
        """選取含圖片的範圍後直接打字（Tk 的打字程序）：先復原打的字，再復原被蓋掉的內容與圖片。"""
        blocks = self.three_blocks()
        body, text = self.make_body({'blocks': blocks})
        text.tag_add('sel', '1.1', '1.4')
        text.mark_set('insert', '1.2')
        text.tk.call('tk::TextInsert', str(text), 'Q')
        self.assertEqual(self.shape(body), ['a', 'Qd'])
        self.assertEqual(body.on_undo_key(), 'break')
        self.assertEqual(self.shape(body), ['a', 'd'])
        self.assertEqual(body.on_undo_key(), 'break')
        self.assertEqual(body.blocks(), self.three_blocks())

    def test_deleting_one_picture_then_typing_then_undoing_everything(self):
        """只刪圖片（像在圖片後面按 Backspace），之後又打了字：全部復原後圖片回來，其他文字不變。"""
        blocks = self.three_blocks()
        body, text = self.make_body({'blocks': blocks})
        text.mark_set('insert', '1.3')
        text.delete('insert-1c')
        self.assertEqual(self.shape(body), ['ab', 'cd'])
        text.insert('end-1c', '!!')
        text.edit_separator()
        self.assertEqual(self.undo_all(text), 2)
        self.assertEqual(body.blocks(), self.three_blocks())

    def test_deleting_to_the_end_of_the_note(self):
        """從行首刪到筆記結尾（Tk 會改刪前一行的換行）：復原後內容完全相同。"""
        blocks = [{'type': 'text', 'text': 'one\n', 'tags': []},
                  {'type': 'image', 'data': png_b64()},
                  {'type': 'text', 'text': 'tail', 'tags': []}]
        body, text = self.make_body({'blocks': blocks})
        text.delete('2.0', 'end')
        self.assertEqual(self.shape(body), ['one'])
        text.edit_undo()
        self.assertEqual(body.blocks(), blocks)

    def test_placeholder_blocks_come_back_too(self):
        """無法顯示的圖片（佔位標籤）被刪掉後復原：原本的資料一樣回來。"""
        blocks = [{'type': 'text', 'text': 'x', 'tags': []},
                  {'type': 'image', 'data': 'broken'},
                  {'type': 'text', 'text': 'y', 'tags': []}]
        body, text = self.make_body({'blocks': blocks})
        text.delete('1.1')
        self.assertEqual(self.shape(body), ['xy'])
        text.edit_undo()
        restored = body.blocks()
        self.assertEqual(restored, blocks)
        self.assertIs(restored[1], blocks[1])

    def test_plain_text_edits_still_use_the_normal_undo(self):
        """不含圖片的修改照舊交給 Tk：不會被記成圖片操作，也可以一步一步復原。"""
        body, text = self.make_body({'blocks': self.three_blocks()})
        text.insert('end-1c', 'X')
        text.edit_separator()
        text.delete('1.0', '1.1')
        text.edit_separator()
        self.assertFalse(body.can_undo_image_change())
        self.assertEqual(text.get('1.0', 'end-1c'), 'bcdX')
        text.edit_undo()
        self.assertEqual(text.get('1.0', 'end-1c'), 'abcdX')
        text.edit_undo()
        self.assertEqual(text.get('1.0', 'end-1c'), 'abcd')
        self.assertEqual(self.shape(body).count('<圖>'), 1)

    def test_only_the_latest_picture_change_is_kept(self):
        """只記最近一次與圖片有關的操作：連插兩張圖，復原只會拿掉後面那一張。"""
        body, text = self.make_body({'body': 'abc'})
        text.mark_set('insert', 'end-1c')
        body.insert_new_image(self.picture())
        body.insert_new_image(self.picture())
        self.assertEqual(self.shape(body).count('<圖>'), 2)
        self.assertEqual(self.undo_all(text), 1)
        self.assertEqual(self.shape(body), ['abc', '<圖>', '\n'])

    def test_loading_forgets_earlier_picture_changes(self):
        """重新載入之後沒有任何東西可以復原（D-19 不變）：Ctrl+Z 不會動到剛載入的內容。"""
        body, text = self.make_body({})
        body.insert_new_image(self.picture())
        text.delete('1.0', 'end')
        body.load({'blocks': self.three_blocks()})
        self.assertFalse(body.can_undo_image_change())
        self.assertEqual(body.on_undo_key(), 'break')
        with self.assertRaises(tk.TclError):
            text.edit_undo()
        self.assertEqual(body.blocks(), self.three_blocks())

    def test_read_only_text_is_left_alone(self):
        """唯讀的閱讀視窗：刪除指令沒有作用，也不會留下任何復原紀錄。"""
        body, text = self.make_body({'blocks': self.three_blocks()})
        text.configure(state='disabled')
        text.delete('1.0', 'end')
        self.assertEqual(body.blocks(), self.three_blocks())
        self.assertFalse(body.can_undo_image_change())

    def test_ctrl_z_is_routed_through_note_body(self):
        """元件的 <<Undo>>（Ctrl+Z）綁到 NoteBody；沒有東西可以復原時也不會出錯。"""
        body, text = self.make_body({'body': '內容'})
        self.assertTrue(text.bind('<<Undo>>'))
        self.assertEqual(body.on_undo_key(event()), 'break')
        self.assertEqual(text.get('1.0', 'end-1c'), '內容')

    def test_real_editor_window_paste_then_undo_then_save(self):
        """真正的編輯視窗：打字 → 貼上截圖 → 復原兩次 → 儲存，存進去的就是原本打的字。"""
        app = self.make_app(sample_data())

        def script(win):
            """照回報的步驟操作，最後按「確認儲存」。"""
            body = widgets_of(win, tk.Text)[0]
            set_text(widgets_of(win, ttk.Entry)[0], '貼圖後復原')
            body.insert('1.0', 'hello')
            body.edit_separator()
            body.mark_set('insert', '1.0')
            press(win, '貼上截圖')
            self.assertEqual(len(body.dump('1.0', 'end-1c', image=True)), 1)
            for _ in range(2):
                try:
                    body.edit_undo()
                except tk.TclError:
                    pass
            press(win, '確認儲存')

        self.play_user(app, script)
        with mock.patch.object(ro_notes.ImageGrab, 'grabclipboard', return_value=self.picture()):
            app.add_note()
        note = app.data['notes'][-1]
        self.assertEqual(note['title'], '貼圖後復原')
        self.assertEqual(note['blocks'], [{'type': 'text', 'text': 'hello', 'tags': []}])
        self.assertEqual(self.read_file(ro_notes.VAULT)['notes'][-1], note)


# ---------------------------------------------------------------------------
# 5、6. 打包設定與說明文件
# ---------------------------------------------------------------------------

class BuildScriptTest(unittest.TestCase):
    """build.py：壓縮檔名跟著版本走；可攜資料夾附上主程式需要的每一個原始檔。"""

    def setUp(self):
        """建立暫存資料夾。"""
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)

    def test_zip_name_follows_the_program_version(self):
        """ZIP 檔名用的是 ro_notes.VERSION 的版本代號，不會再把 v2.8 標成 v2.4。"""
        self.assertEqual(build.read_version(), ro_notes.VERSION)
        tag = ro_notes.VERSION.split()[0]
        self.assertEqual(tag, 'v3.2')
        self.assertEqual(build.ZIP.name, 'RO冒險筆記_v3.2_可攜版.zip')
        self.assertEqual(build.ZIP, build.zip_path())
        self.assertEqual(build.ZIP.parent, PROJECT / 'dist')
        fallback = [path.name for path in (PROJECT / 'releases' / 'v2.4-portable').glob('*.zip')]
        self.assertNotIn(build.ZIP.name, fallback)

    def test_version_helpers(self):
        """版本文字換成檔名用的代號；讀不出版本時明確報錯。"""
        self.assertEqual(build.version_tag('v3.2 可攜版'), 'v3.2')
        self.assertEqual(build.zip_path('v9.9 測試版').name, 'RO冒險筆記_v9.9_可攜版.zip')
        with self.assertRaises(ValueError):
            build.version_tag('  ')
        source = self.base / 'fake.py'
        source.write_text("APP = 'x'\nVERSION = 'v7.1 假的'\n", encoding='utf-8')
        self.assertEqual(build.read_version(source), 'v7.1 假的')
        source.write_text("APP = 'x'\n", encoding='utf-8')
        with self.assertRaises(ValueError):
            build.read_version(source)

    def test_every_module_the_program_imports_is_shipped(self):
        """主程式（與它匯入的模組）用到的每一個專案內模組，都在要附上的原始檔清單裡。"""
        shipped = {Path(name).stem for name in build.SOURCE_FILES}
        self.assertIn('ro_notes', shipped)
        for name in build.SOURCE_FILES + build.DOC_FILES:
            self.assertTrue((PROJECT / name).is_file(), name)
        for name in build.SOURCE_FILES:
            tree = ast.parse((PROJECT / name).read_text(encoding='utf-8'))
            imported = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imported.update(alias.name.split('.')[0] for alias in node.names)
                elif isinstance(node, ast.ImportFrom):
                    imported.add((node.module or '').split('.')[0])
            local = {module for module in imported if (PROJECT / (module + '.py')).is_file()}
            self.assertLessEqual(local, shipped, name + ' 匯入了沒有附上的模組')

    def test_copied_folder_can_import_the_program_on_its_own(self):
        """把要附的檔案複製到空資料夾後，在那裡單獨匯入主程式：成功，而且用的是複製過去的那一份。"""
        folder = self.base / 'RO冒險筆記_可攜版'
        folder.mkdir()
        copied = build.copy_extras(folder)
        self.assertEqual(sorted(copied), sorted(build.DOC_FILES + build.SOURCE_FILES))
        self.assertEqual(sorted(path.name for path in folder.iterdir()), sorted(copied))
        code = 'import ro_notes, sys; sys.stdout.buffer.write((ro_notes.VERSION + "|" + ro_notes.__file__).encode("utf-8"))'
        done = subprocess.run([sys.executable, '-B', '-c', code], cwd=folder, capture_output=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr.decode('utf-8', errors='replace'))
        version, location = done.stdout.decode('utf-8').split('|')
        self.assertEqual(version, ro_notes.VERSION)
        self.assertEqual(Path(location).resolve().parent, folder.resolve())
        self.assertEqual(sorted(path.name for path in folder.iterdir()), sorted(copied))

    def test_copy_fails_loudly_when_a_file_is_missing(self):
        """來源少了任何一個檔案就報錯，不會交付缺檔的資料夾。"""
        empty = self.base / 'empty'
        empty.mkdir()
        target = self.base / 'out'
        target.mkdir()
        with self.assertRaises(OSError):
            build.copy_extras(target, source=empty)

    def test_packaging_refuses_to_wipe_data_left_in_dist(self):
        """dist 的可攜資料夾裡已經有 data 時，打包直接中止：不清空 dist，也不執行任何打包指令。"""
        folder = self.base / 'RO冒險筆記_可攜版'
        folder.mkdir()
        self.assertIsNone(build.user_data_in(folder))
        vault = folder / 'data' / 'vault.roenc'
        vault.parent.mkdir()
        vault.write_bytes(b'precious')
        self.assertEqual(build.user_data_in(folder), folder / 'data')
        with mock.patch.object(build, 'OUT', folder), \
                mock.patch.object(build, 'run', side_effect=AssertionError('不應該開始打包')), \
                mock.patch.object(build.shutil, 'rmtree', side_effect=AssertionError('不應該清空資料夾')):
            with self.assertRaises(SystemExit) as stopped:
                build.package()
        self.assertIn(str(folder / 'data'), str(stopped.exception))
        self.assertEqual(vault.read_bytes(), b'precious')

    def test_zip_contains_the_folder_but_never_the_data(self):
        """壓縮檔包含可攜資料夾裡的檔案，但不包含 data 資料夾（裡面是使用者的資料）。"""
        folder = self.base / 'RO冒險筆記_可攜版'
        (folder / 'data' / 'auto_backups').mkdir(parents=True)
        (folder / '_internal').mkdir()
        (folder / 'data' / 'vault.roenc').write_bytes(b'secret')
        (folder / 'data' / 'auto_backups' / 'RO_20260101.roenc').write_bytes(b'secret')
        (folder / '_internal' / 'data.bin').write_bytes(b'not user data')
        build.copy_extras(folder)
        target = self.base / 'out.zip'
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(build.make_zip(folder, target), target)
        with zipfile.ZipFile(target) as archive:
            names = sorted(archive.namelist())
        expected = ['RO冒險筆記_可攜版/' + name for name in build.DOC_FILES + build.SOURCE_FILES]
        expected.append('RO冒險筆記_可攜版/_internal/data.bin')
        self.assertEqual(names, sorted(expected))


class DocumentsTest(unittest.TestCase):
    """開發說明.md、使用說明.txt、更新說明.txt 是 v3.2 的內容（規格第 13 節完成條件 3）。

    v3.2 起 README.md 是給一般使用者看的介紹；原本 README 裡給開發的人看的內容（檔案清單、測試數量、
    已完成／已測試／已知限制）搬到 開發說明.md，這裡的檢查跟著改看那一份，檢查的項目沒有減少。
    """

    NAMES = ('開發說明.md', '使用說明.txt', '更新說明.txt')
    # 全部的說明文件（編碼與換行都要檢查）。
    ALL_NAMES = NAMES + ('README.md', build.RELEASE_NOTES, build.LICENSE_NOTICE, 'LICENSE')
    OLD = PROJECT / 'releases' / 'v2.4-portable'

    def read(self, name):
        """讀進專案根目錄的一份文件。"""
        return (PROJECT / name).read_bytes()

    def test_three_documents_exist_with_the_three_sections(self):
        """三份文件都在，都是 UTF-8（LF 換行），標明 v3.2，並分列「已完成」「已測試」「已知限制」；其他說明文件的編碼也一樣。"""
        for name in self.NAMES:
            with self.subTest(name=name):
                raw = self.read(name)
                self.assertNotIn(b'\r', raw)
                self.assertFalse(raw.startswith(b'\xef\xbb\xbf'))
                text = raw.decode('utf-8')
                self.assertIn('v3.2', text)
                for heading in ('已完成', '已測試', '已知限制'):
                    self.assertIn(heading, text)
        for name in self.ALL_NAMES:
            with self.subTest(name=name):
                raw = self.read(name)
                self.assertNotIn(b'\r', raw)
                self.assertFalse(raw.startswith(b'\xef\xbb\xbf'))
                raw.decode('utf-8')
        self.assertIn('v3.2', self.read('README.md').decode('utf-8'))

    def test_documents_are_no_longer_the_v24_copies(self):
        """README 與使用說明不再是 v2.4 的原樣；releases 裡的 v2.4 文件還在（退路沒有被動到）。

        v2.4 資料夾裡的 README.md 與 build.py 是當時的開發筆記與建置腳本，沒有放進公開的原始碼庫：它們在的時候才比對。
        """
        for name in ('README.md', '使用說明.txt', 'build.py'):
            with self.subTest(name=name):
                if name != '使用說明.txt' and not (self.OLD / name).is_file():
                    continue
                self.assertTrue((self.OLD / name).is_file())
                self.assertNotEqual(self.read(name), (self.OLD / name).read_bytes())
        self.assertTrue((self.OLD / 'ro_notes_v2.4_portable.py').is_file())

    def test_user_guide_describes_v25_behaviour(self):
        """使用說明講的是 v2.8 的行為：備份時機、操作前備份、鎖定檔、錯誤記錄、三個新功能與退回 v2.4 的做法。"""
        text = self.read('使用說明.txt').decode('utf-8')
        self.assertTrue(text.startswith('RO 冒險筆記 v3.2 可攜版'))
        for phrase in ('auto_backups', 'pre_', '.lock', 'error.log', '表格', '批量', '照片',
                       '一次只能開一個', '升級前', '還原備份'):
            self.assertIn(phrase, text)
        self.assertNotIn('每天第一次儲存時的自動快照', text)
        self.assertNotIn('啟動失敗時的錯誤訊息（不含密碼）', text)
        for name in build.SOURCE_FILES:
            self.assertIn(name, text)

    def test_readme_matches_the_project(self):
        """開發說明列出每一個原始檔與測試檔，測試數量是真的；它和 README 都不再說功能沒有更動或 T-007 沒有修。

        （v3.1 以前這些寫在 README.md；v3.2 起搬到 開發說明.md，README 最後有連到它的連結。）
        """
        text = self.read('開發說明.md').decode('utf-8')
        readme = self.read('README.md').decode('utf-8')
        for name in build.SOURCE_FILES + ('build.py', '更新說明.txt', '使用說明.txt') + build.DOC_FILES:
            self.assertIn(name, text)
        for path in sorted((PROJECT / 'tests').glob('test_*.py')):
            self.assertIn(path.name, text)
        for path in sorted((PROJECT / 'tools').glob('*.py')):
            self.assertIn(path.name, text)
        self.assertIn(build.ZIP.name, text)
        for document in (text, readme):
            self.assertNotIn('都沒有更動', document)
            self.assertNotIn('沒有修', document)
        self.assertIn('](開發說明.md)', readme)
        total = unittest.defaultTestLoader.discover(str(PROJECT / 'tests')).countTestCases()
        self.assertTrue('共 ' + str(total) + ' 項' in text,
                        '開發說明.md 寫的自動化測試數量和實際的不一樣，請更新成「共 ' + str(total) + ' 項」')

    def test_changelog_covers_the_three_features_and_the_fallback(self):
        """更新說明提到三個新功能、資料安全的修正，以及退回 v2.4 的正確做法。"""
        text = self.read('更新說明.txt').decode('utf-8')
        for phrase in ('表格', '批量', '照片', '備份', '一次只能開一個', 'v2.4', '升級前'):
            self.assertIn(phrase, text)


# ---------------------------------------------------------------------------
# 7. 密文損毀時的解鎖訊息（D-26）
# ---------------------------------------------------------------------------

class CorruptCiphertextTest(TkCase):
    """資料檔的密文壞了、外層格式還看得懂：解鎖失敗的訊息要指出自動備份，不能只說密碼錯誤。"""

    def corrupt(self, key='ciphertext'):
        """把資料檔裡某個欄位中間的一個字元換掉（外層的 JSON 仍然合法），回傳改過之後的檔案內容。"""
        blob = json.loads(ro_notes.VAULT.read_text(encoding='utf-8'))
        value = blob[key]
        middle = len(value) // 2
        swapped = 'A' if value[middle] != 'A' else 'B'
        blob[key] = value[:middle] + swapped + value[middle + 1:]
        ro_notes.VAULT.write_text(json.dumps(blob), encoding='utf-8')
        return ro_notes.VAULT.read_bytes()

    def start(self):
        """不帶資料庫直接建立 App，讓它走解鎖流程（金鑰用快取的，不必每次重算）。"""
        with mock.patch.object(ro_notes, 'derive', fast_derive()):
            return ro_notes.App(self.make_window())

    def test_five_failures_end_with_the_backup_hint(self):
        """密文損毀＋每次都輸入正確的主密碼：五次失敗，最後一次的訊息指出自動備份的位置與數量。"""
        vault = self.make_vault(sample_data())
        vault.save()
        backups = self.backup_names()
        self.assertEqual(len(backups), 1)
        damaged = self.corrupt()
        self.dialogs.string_answers = [PASSWORD] * 5
        app = self.start()
        self.assertFalse(app.ready)
        self.assertIsNone(app.vault.data)
        self.assertEqual(self.dialogs.kinds(), ['askstring', 'showerror'] * 5)
        messages = self.dialogs.texts('showerror')
        for position, message in enumerate(messages[:4]):
            self.assertIn('主密碼錯誤', message)
            self.assertIn('還可以再試 ' + str(4 - position) + ' 次', message)
            self.assertNotIn(str(ro_notes.AUTO_BACKUPS), message)
        last = messages[4]
        self.assertIn('損毀', last)
        self.assertIn(str(ro_notes.VAULT), last)
        self.assertIn(str(ro_notes.AUTO_BACKUPS), last)
        self.assertIn('1 份', last)
        self.assertIn(backups[0], last)
        self.assertIn('復原方法', last)
        # 程式沒有動到壞掉的資料檔，也沒有動到備份。
        self.assertEqual(ro_notes.VAULT.read_bytes(), damaged)
        self.assertEqual(self.backup_names(), backups)

    def test_truncated_ciphertext_gets_the_same_hint(self):
        """密文被截掉一半（外層的 JSON 仍然合法）也是同樣的情形：最後一樣有備份提示。"""
        self.make_vault(sample_data()).save()
        blob = json.loads(ro_notes.VAULT.read_text(encoding='utf-8'))
        blob['ciphertext'] = blob['ciphertext'][:len(blob['ciphertext']) // 2]
        ro_notes.VAULT.write_text(json.dumps(blob), encoding='utf-8')
        self.dialogs.string_answers = [PASSWORD] * 5
        app = self.start()
        self.assertFalse(app.ready)
        self.assertEqual(self.dialogs.kinds().count('showerror'), 5)
        self.assertIn(str(ro_notes.AUTO_BACKUPS), self.dialogs.texts('showerror')[-1])

    def test_damaged_salt_gets_the_same_hint(self):
        """salt 壞掉也解不開、看起來一樣像密碼錯誤（這裡用真正的金鑰計算）：最後一樣有備份提示。"""
        self.make_vault(sample_data()).save()
        self.corrupt('salt')
        self.dialogs.string_answers = [PASSWORD] * 5
        app = ro_notes.App(self.make_window())
        self.assertFalse(app.ready)
        last = self.dialogs.texts('showerror')[-1]
        self.assertIn('損毀', last)
        self.assertIn(str(ro_notes.AUTO_BACKUPS), last)

    def test_hint_says_so_when_there_are_no_backups(self):
        """沒有任何自動備份時，最後的訊息仍然說明可能是損毀，並如實說資料夾裡沒有備份檔。"""
        self.make_vault(sample_data())
        self.assertEqual(self.backup_names(), [])
        self.corrupt()
        self.dialogs.string_answers = [PASSWORD] * 5
        app = self.start()
        self.assertFalse(app.ready)
        last = self.dialogs.texts('showerror')[-1]
        self.assertIn('損毀', last)
        self.assertIn('沒有備份檔', last)

    def test_a_typo_followed_by_the_right_password_still_opens(self):
        """一般的打錯密碼不受影響：提示還可以再試幾次，打對就進入程式，不會看到備份提示。"""
        self.make_vault(without_legacy_photos(sample_data()))
        self.dialogs.string_answers = ['wrong-one', 'wrong-two', PASSWORD]
        app = self.start()
        self.assertTrue(app.ready)
        self.assertEqual(self.dialogs.kinds(), ['askstring', 'showerror', 'askstring', 'showerror', 'askstring'])
        text = self.dialogs.all_text()
        self.assertIn('還可以再試 4 次', text)
        self.assertIn('還可以再試 3 次', text)
        self.assertNotIn('損毀', text)
        self.assertEqual(app.data['accounts'][0]['name'], '主帳號')

    def test_message_helper(self):
        """unlock_failure_text：前四次只有密碼錯誤與剩餘次數，第五次才附上備份提示。"""
        app = self.make_app(sample_data())
        self.assertEqual(app.UNLOCK_ATTEMPTS, 5)
        self.assertEqual(app.unlock_failure_text(1), '主密碼錯誤。（還可以再試 4 次）')
        self.assertEqual(app.unlock_failure_text(4), '主密碼錯誤。（還可以再試 1 次）')
        final = app.unlock_failure_text(5)
        self.assertIn('主密碼錯誤', final)
        self.assertIn(ro_notes.backup_hint(), final)


if __name__ == '__main__':
    unittest.main()
