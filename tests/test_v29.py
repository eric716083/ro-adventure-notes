# -*- coding: utf-8 -*-
"""v2.9 的測試：圖片搬出資料檔（圖片檔、舊資料轉換、中斷、圖片遺失、備份壓縮檔、還原、清理沒人用的圖片）、
清單點標題排序、子視窗開在主視窗正中央、數字鍵盤的「-」、筆記的文字樣式（含小標題與已套用的按鈕）、字體放大。

全部在暫存資料夾與隱藏的視窗上執行，對話框換成假的，不等待任何人操作，絕不碰專案裡真正的 data。
"""
import ast
import base64
import copy
import hashlib
import io
import json
import re
import sys
import tkinter as tk
import unittest
import zipfile
from pathlib import Path
from tkinter import ttk
from unittest import mock

from PIL import Image

# 不論用哪一種方式執行測試，都找得到同資料夾的 ro_support。
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ro_support import (DataCase, TkCase, PASSWORD, OTHER_PASSWORD, PROJECT, cached_key, descendants, press,
                        widgets_of)
import images
import records
import ro_notes
import table_editor


def png_bytes(size=(64, 40), color=(200, 30, 30)):
    """產生一張 PNG 圖片檔的內容（v2.4 時期貼的圖就是原始大小的 PNG）。"""
    buffer = io.BytesIO()
    Image.new('RGB', size, color).save(buffer, format='PNG')
    return buffer.getvalue()


def jpeg_bytes(size=(80, 50), color=(20, 120, 220)):
    """產生一張 JPEG 圖片檔的內容（v2.8 新插入的圖與角色照片是 JPEG）。"""
    buffer = io.BytesIO()
    Image.new('RGB', size, color).save(buffer, format='JPEG', quality=88)
    return buffer.getvalue()


def b64(raw):
    """把圖片檔的內容編成 v2.8 以前存在資料檔裡的 base64 字串。"""
    return base64.b64encode(raw).decode('ascii')


def name_of(raw):
    """算出一張圖片在 data/images 裡應有的檔名（SHA-256 加副檔名）。"""
    return hashlib.sha256(raw).hexdigest() + '.' + images.guess_extension(raw)


def legacy_data():
    """v2.8 格式的假資料：筆記裡有兩張 PNG（其中一張重複出現）與一張 JPEG，兩隻角色有照片，一張圖解不開。"""
    shot = png_bytes((300, 200), (10, 120, 90))
    other = jpeg_bytes()
    photo = jpeg_bytes((640, 360), (200, 100, 50))
    thumb = jpeg_bytes((320, 180), (200, 100, 50))
    return {
        'accounts': [{'name': '主帳號', 'login': 'main_login', 'password': 'main_secret', 'memo': ''}],
        'characters': [
            {'name': '艾莉絲', 'job': '祭司', 'account': '主帳號', 'photo': b64(photo), 'photo_thumb': b64(thumb),
             'tags': ['主力']},
            {'name': '小刺', 'job': '刺客', 'account': '主帳號'},
            {'name': '弓弓', 'job': '弓箭手', 'account': '', 'photo': b64(photo), 'photo_thumb': b64(thumb)},
        ],
        'routes': [{'pilot': '艾莉絲', 'destination': '吉芬', 'memo': ''}],
        'notes': [
            {'title': '轉職任務', 'category': '攻略', 'body': '前面後面',
             'blocks': [{'type': 'text', 'text': '前面', 'tags': ['heading']},
                        {'type': 'image', 'data': b64(shot), 'caption': '地圖'},
                        {'type': 'text', 'text': '後面', 'tags': []},
                        {'type': 'image', 'data': b64(shot)},
                        {'type': 'image', 'data': b64(other)},
                        {'type': 'image', 'data': 'not-base64-@@@'}],
             'pinned': True},
            {'title': '純文字', 'category': '未分類', 'body': '沒有圖'},
        ],
        'tables': [{'name': '素材表', 'category': '攻略', 'columns': ['名稱'], 'rows': [['鐵礦']]}],
        'airline_account': '主帳號',
    }


def run_binding(widget, sequence):
    """執行 widget 上 sequence 這個按鍵綁定的處理函式（就像按下那個鍵），回傳它的結果（例如 'break'）。

    測試不搶鍵盤焦點，所以不能真的送出按鍵事件；改成找出綁定裡登記的函式，帶著假的事件欄位直接呼叫。
    """
    script = widget.bind(sequence)
    name = re.search(r'\[(\S+)', script).group(1)
    fields = ['0'] * 19
    fields[14] = str(widget)  # %W：事件發生在哪個元件
    return widget.tk.call(name, *fields)


def raw_pictures():
    """回傳 legacy_data 裡那幾張圖片檔的原始內容 {用途: 位元組}（和 legacy_data 用一樣的參數產生）。"""
    return {'shot': png_bytes((300, 200), (10, 120, 90)), 'other': jpeg_bytes(),
            'photo': jpeg_bytes((640, 360), (200, 100, 50)), 'thumb': jpeg_bytes((320, 180), (200, 100, 50))}


# ---------------------------------------------------------------------------
# 圖片檔的存取（data/images）
# ---------------------------------------------------------------------------

class ImageStoreTest(DataCase):
    """圖片檔的檔名、寫入、讀取與核對。"""

    def test_name_is_the_content_hash_and_the_bytes_are_kept_as_they_are(self):
        """檔名是內容的 SHA-256 加副檔名；檔案內容和傳進去的一個位元組都不差；同一張圖只存一份。"""
        raw = png_bytes()
        name = ro_notes.store_image_bytes(raw)
        self.assertEqual(name, hashlib.sha256(raw).hexdigest() + '.png')
        self.assertEqual((ro_notes.images_dir() / name).read_bytes(), raw)
        self.assertEqual(ro_notes.store_image_bytes(bytearray(raw)), name)
        self.assertEqual(len(list(ro_notes.images_dir().iterdir())), 1)
        self.assertEqual(ro_notes.read_image_file(name), raw)
        self.assertEqual(self.leftovers(), [])

    def test_extension_follows_the_file_header(self):
        """副檔名看檔頭：JPEG、PNG、GIF、WebP、BMP 各自正確；認不出來的是 .img（內容照樣保存）。"""
        samples = {}
        for fmt, ext in (('JPEG', 'jpg'), ('PNG', 'png'), ('GIF', 'gif'), ('WEBP', 'webp'), ('BMP', 'bmp')):
            buffer = io.BytesIO()
            Image.new('RGB', (8, 8), 'red').save(buffer, format=fmt)
            samples[ext] = buffer.getvalue()
        samples['img'] = b'not really a picture'
        for ext, raw in samples.items():
            with self.subTest(ext=ext):
                self.assertEqual(images.guess_extension(raw), ext)
                self.assertTrue(ro_notes.store_image_bytes(raw).endswith('.' + ext))
        self.assertEqual(images.guess_extension(b''), 'img')

    def test_empty_picture_is_refused(self):
        """空的內容不會存成檔案。"""
        with self.assertRaises(ValueError):
            ro_notes.store_image_bytes(b'')
        self.assertFalse(ro_notes.images_dir().exists())

    def test_a_write_that_does_not_read_back_correctly_is_an_error(self):
        """寫完讀回來核對不符（例如隨身碟出問題）：丟 OSError，不會當成成功。"""
        with mock.patch.object(ro_notes, 'sha256_of_file', return_value='0' * 64):
            with self.assertRaises(OSError):
                ro_notes.store_image_bytes(png_bytes())

    def test_a_damaged_existing_file_is_written_again(self):
        """同名的檔案已經在、但內容壞了：重新寫一次正確的內容。"""
        raw = png_bytes()
        name = ro_notes.store_image_bytes(raw)
        (ro_notes.images_dir() / name).write_bytes(b'broken')
        self.assertEqual(ro_notes.store_image_bytes(raw), name)
        self.assertEqual(ro_notes.read_image_file(name), raw)

    def test_only_proper_names_are_read(self):
        """資料被改過也只會讀 data/images 裡合規定的檔名：路徑、大寫、別的副檔名一律拒絕。"""
        good = 'a' * 64 + '.jpg'
        self.assertTrue(ro_notes.is_image_name(good))
        for bad in ('../' + good, 'A' * 64 + '.jpg', 'a' * 63 + '.jpg', 'a' * 64 + '.exe', good + '/x',
                    'C:\\Windows\\win.ini', '', None, 5):
            with self.subTest(bad=bad):
                self.assertFalse(ro_notes.is_image_name(bad))
                with self.assertRaises(ValueError):
                    ro_notes.image_file_path(bad)

    def test_missing_file_is_reported_as_missing(self):
        """記著的圖片檔不見了：丟 ImageMissing（也是 ValueError），訊息是中文。"""
        with self.assertRaises(ro_notes.ImageMissing) as caught:
            ro_notes.read_image_file('b' * 64 + '.png')
        self.assertIsInstance(caught.exception, ValueError)
        self.assertIn('找不到', str(caught.exception))

    def test_picture_bytes_understands_both_the_new_and_the_old_way(self):
        """參照是檔名就讀檔；是 v2.8 的 base64 就解碼；兩者都不是丟 ValueError。"""
        raw = jpeg_bytes()
        name = ro_notes.store_image_bytes(raw)
        self.assertEqual(ro_notes.picture_bytes(name), raw)
        self.assertEqual(ro_notes.picture_bytes(b64(raw)), raw)
        for bad in ('', 'not-base64-@@@', None):
            with self.assertRaises(ValueError):
                ro_notes.picture_bytes(bad)

    def test_note_image_ref_and_picture_names_in(self):
        """區塊的參照優先用檔名；picture_names_in 只收合規定的檔名（筆記與角色照片）。"""
        name = 'c' * 64 + '.png'
        thumb = 'd' * 64 + '.jpg'
        self.assertEqual(ro_notes.note_image_ref({'type': 'image', 'file': name, 'data': 'xx'}), name)
        self.assertEqual(ro_notes.note_image_ref({'type': 'image', 'data': 'xx'}), 'xx')
        self.assertEqual(ro_notes.note_image_ref({'type': 'image'}), '')
        self.assertEqual(ro_notes.note_image_ref('nope'), '')
        data = {'notes': [{'blocks': [{'type': 'image', 'file': name}, {'type': 'image', 'file': '../x'},
                                      {'type': 'text', 'text': name}]}, {'body': 'x'}, 'bad'],
                'characters': [{'photo_file': 'e' * 64 + '.jpg', 'photo_thumb_file': thumb}, {'photo': 'xx'}, 3]}
        self.assertEqual(ro_notes.picture_names_in(data), {name, 'e' * 64 + '.jpg', thumb})
        self.assertEqual(ro_notes.picture_names_in({}), set())
        self.assertEqual(ro_notes.picture_names_in(None), set())


# ---------------------------------------------------------------------------
# 舊資料的轉換
# ---------------------------------------------------------------------------

class ConversionTest(DataCase):
    """convert_legacy_pictures 與 Vault.upgrade_pictures。"""

    def test_conversion_moves_every_picture_without_touching_its_bytes(self):
        """每張圖照原樣寫成圖片檔（不重新壓縮），新資料裡只記檔名；傳進來的舊資料完全不動。"""
        data = legacy_data()
        before = copy.deepcopy(data)
        self.assertEqual(ro_notes.legacy_picture_count(data), 7)
        converted, count = ro_notes.convert_legacy_pictures(data)
        self.assertEqual(count, 7)
        self.assertEqual(data, before)
        raw = raw_pictures()
        blocks = converted['notes'][0]['blocks']
        self.assertEqual(blocks[1], {'type': 'image', 'file': name_of(raw['shot']), 'caption': '地圖'})
        self.assertEqual(blocks[3], {'type': 'image', 'file': name_of(raw['shot'])})
        self.assertEqual(blocks[4], {'type': 'image', 'file': name_of(raw['other'])})
        self.assertEqual(blocks[5], {'type': 'image', 'data': 'not-base64-@@@'})
        self.assertEqual(blocks[0], before['notes'][0]['blocks'][0])
        alice = converted['characters'][0]
        self.assertEqual(alice, {'name': '艾莉絲', 'job': '祭司', 'account': '主帳號', 'tags': ['主力'],
                                 'photo_file': name_of(raw['photo']), 'photo_thumb_file': name_of(raw['thumb'])})
        self.assertEqual(converted['characters'][1], before['characters'][1])
        for key, value in raw.items():
            with self.subTest(picture=key):
                self.assertEqual(ro_notes.read_image_file(name_of(value)), value)
        # 同一張圖（兩個區塊、兩隻角色）只存一份：總共 4 個檔案。
        self.assertEqual(len(list(ro_notes.images_dir().iterdir())), 4)
        self.assertEqual(ro_notes.legacy_picture_count(converted), 0)
        self.assertEqual(ro_notes.convert_legacy_pictures(converted)[1], 0)

    def test_original_png_from_v24_is_not_recompressed(self):
        """v2.4 時期貼的原始大小 PNG：轉換後還是同一個 PNG 檔（畫質、尺寸、位元組都一樣）。"""
        big = png_bytes((2400, 1600), (90, 60, 30))
        data = {'notes': [{'title': 't', 'blocks': [{'type': 'image', 'data': b64(big)}]}]}
        converted, _count = ro_notes.convert_legacy_pictures(data)
        name = converted['notes'][0]['blocks'][0]['file']
        self.assertTrue(name.endswith('.png'))
        self.assertEqual(ro_notes.read_image_file(name), big)
        self.assertEqual(images.decode_bytes(ro_notes.read_image_file(name)).size, (2400, 1600))

    def test_progress_is_reported_for_every_picture(self):
        """轉換時每搬好一張就回報一次進度。"""
        seen = []
        ro_notes.convert_legacy_pictures(legacy_data(), lambda number, total: seen.append((number, total)))
        self.assertEqual(seen, [(number, 7) for number in range(1, 8)])

    def test_upgrade_keeps_a_full_backup_then_rewrites_the_vault(self):
        """升級：先把整個舊資料檔另存到「升級前備份」，圖片寫好之後才換掉資料檔；資料檔變小、沒有 base64。"""
        vault = self.make_vault(legacy_data())
        old = ro_notes.VAULT.read_bytes()
        report = vault.upgrade_pictures()
        self.assertEqual(report['pictures'], 7)
        backup = report['backup']
        self.assertEqual(backup.parent, ro_notes.upgrade_backup_dir())
        self.assertEqual(backup.read_bytes(), old)
        self.assertNotEqual(ro_notes.VAULT.read_bytes(), old)
        self.assertLess(len(ro_notes.VAULT.read_bytes()), len(old))
        stored = self.read_file(ro_notes.VAULT)
        self.assertEqual(ro_notes.legacy_picture_count(stored), 0)
        self.assertEqual(stored, vault.data)
        self.assertIn('photo_file', stored['characters'][0])
        # 升級前備份用原本的主密碼打得開，內容是原本的舊格式。
        self.assertEqual(self.read_file(backup), legacy_data())
        self.assertIsNone(vault.upgrade_pictures())

    def test_upgrade_backup_is_never_pruned(self):
        """升級前備份不在 auto_backups 裡：之後做再多次每日備份與操作前備份都不會被刪。"""
        vault = self.make_vault(legacy_data())
        backup = vault.upgrade_pictures()['backup']
        moments = [ro_notes.datetime(2026, 12, day, 10, 0, 0) for day in range(1, 29)]
        for moment in moments:
            with mock.patch.object(ro_notes, 'now', return_value=moment):
                vault.data['routes'].append({'pilot': '艾莉絲', 'destination': str(moment), 'memo': ''})
                vault.backup_before('測試')
                vault.save()
        self.assertEqual(len(self.backup_names('RO_*.roenc')), ro_notes.Vault.DAILY_KEEP)
        self.assertEqual(len(self.backup_names('pre_*.roenc')), ro_notes.Vault.PRE_KEEP)
        self.assertTrue(backup.exists())
        self.assertIn(str(ro_notes.upgrade_backup_dir()), ro_notes.backup_hint() + str(backup))

    def test_interrupted_conversion_leaves_the_original_and_can_start_over(self):
        """轉換到一半失敗（例如拔掉隨身碟）：資料檔一個位元都沒變、記憶體裡還是舊資料；再試一次就成功，備份只有一份。"""
        vault = self.make_vault(legacy_data())
        old = ro_notes.VAULT.read_bytes()
        real = ro_notes.store_image_bytes
        calls = []

        def flaky(raw):
            """第三張圖時假裝磁碟被拔掉。"""
            calls.append(1)
            if len(calls) == 3:
                raise OSError(5, '裝置沒有回應')
            return real(raw)

        with mock.patch.object(ro_notes, 'store_image_bytes', side_effect=flaky):
            with self.assertRaises(OSError):
                vault.upgrade_pictures()
        self.assertEqual(ro_notes.VAULT.read_bytes(), old)
        self.assertEqual(vault.data, ro_notes.records.migrate(legacy_data()))
        self.assertEqual(ro_notes.legacy_picture_count(vault.data), 7)
        report = vault.upgrade_pictures()
        self.assertEqual(report['pictures'], 7)
        self.assertEqual(len(list(ro_notes.upgrade_backup_dir().glob('*.roenc'))), 1)
        self.assertEqual(report['backup'].read_bytes(), old)
        self.assertEqual(self.leftovers(), [])

    def test_failed_final_write_restores_the_old_data(self):
        """圖片都寫好了，最後換資料檔時失敗：資料檔不變，記憶體裡換回舊資料（下次開啟再試）。"""
        vault = self.make_vault(legacy_data())
        old = ro_notes.VAULT.read_bytes()
        before = copy.deepcopy(vault.data)
        with mock.patch.object(ro_notes, 'write_bytes_atomic', side_effect=OSError(28, '磁碟已滿')):
            with self.assertRaises(OSError):
                vault.upgrade_pictures()
        self.assertEqual(ro_notes.VAULT.read_bytes(), old)
        self.assertEqual(vault.data, before)

    def test_backup_failure_stops_the_upgrade_before_anything_changes(self):
        """升級前備份做不成：不轉換，資料檔與圖片資料夾都沒動。"""
        vault = self.make_vault(legacy_data())
        old = ro_notes.VAULT.read_bytes()
        with mock.patch.object(ro_notes, 'copy_file_atomic', side_effect=OSError(28, '磁碟已滿')):
            with self.assertRaises(OSError):
                vault.upgrade_pictures()
        self.assertEqual(ro_notes.VAULT.read_bytes(), old)
        self.assertFalse(ro_notes.images_dir().exists())


class UpgradeAtUnlockTest(TkCase):
    """解鎖時的自動轉換（App.upgrade_pictures）。"""

    def test_opening_old_data_upgrades_it_and_explains_where_the_backup_is(self):
        """用 v2.9 開啟舊資料：解鎖後自動轉換，訊息說明搬了幾張、升級前的備份在哪裡；畫面看得到圖。"""
        self.make_vault(legacy_data())
        old = ro_notes.VAULT.read_bytes()
        self.dialogs.string_answers = [PASSWORD]
        app = ro_notes.App(self.make_window())
        self.assertTrue(app.ready)
        self.assertEqual(self.dialogs.kinds(), ['askstring', 'showinfo'])
        message = self.dialogs.texts('showinfo')[0]
        self.assertIn('升級完成', message)
        self.assertIn('7 張', message)
        kept = list(ro_notes.upgrade_backup_dir().glob('*.roenc'))
        self.assertEqual([path.read_bytes() for path in kept], [old])
        self.assertIn(str(kept[0]), message)
        self.assertEqual(ro_notes.legacy_picture_count(app.data), 0)
        self.assertEqual(app.card_boxes[0].kind, 'photo')

    def test_failed_upgrade_says_nothing_changed_and_closes(self):
        """轉換失敗：說明原本的資料檔沒有改變、下次會再試，程式不繼續開（不拿半套的資料用）。"""
        self.make_vault(legacy_data())
        old = ro_notes.VAULT.read_bytes()
        self.dialogs.string_answers = [PASSWORD]
        with mock.patch.object(ro_notes, 'store_image_bytes', side_effect=OSError(28, '磁碟已滿')):
            app = ro_notes.App(self.make_window())
        self.assertFalse(app.ready)
        self.assertEqual(self.dialogs.kinds(), ['askstring', 'showerror'])
        text = self.dialogs.texts('showerror')[0]
        self.assertIn('沒有任何改變', text)
        self.assertIn('自動重新轉換', text)
        self.assertEqual(ro_notes.VAULT.read_bytes(), old)
        self.assertIn('OSError', ro_notes.error_log_path().read_text(encoding='utf-8'))

    def test_new_format_data_opens_without_any_upgrade(self):
        """已經是新格式（或根本沒有圖片）的資料：解鎖後不跳任何訊息，資料檔不動。"""
        data = legacy_data()
        data['characters'] = [{'name': '小刺', 'job': '刺客'}]
        data['notes'] = [{'title': '純文字', 'body': 'x'}]
        self.make_vault(data)
        old = ro_notes.VAULT.read_bytes()
        self.dialogs.string_answers = [PASSWORD]
        app = ro_notes.App(self.make_window())
        self.assertTrue(app.ready)
        self.assertEqual(self.dialogs.kinds(), ['askstring'])
        self.assertEqual(ro_notes.VAULT.read_bytes(), old)
        self.assertFalse(ro_notes.upgrade_backup_dir().exists())


# ---------------------------------------------------------------------------
# 圖片檔不見或壞掉
# ---------------------------------------------------------------------------

class MissingPictureTest(TkCase):
    """圖片檔遺失時：顯示「圖片遺失」的佔位，不出錯，存檔也不會把那個位置洗掉。"""

    def make_body(self, note):
        """建立筆記編輯區並載入 note，回傳 (NoteBody, Text)。"""
        text = tk.Text(self.root, undo=True)
        self.addCleanup(text.destroy)
        body = ro_notes.NoteBody(text)
        body.load(note)
        return body, text

    def test_missing_note_picture_shows_a_placeholder_and_is_kept(self):
        """筆記裡的圖片檔不見：顯示「圖片遺失」，存檔時原本的區塊（同一個物件）原樣寫回。"""
        name = ro_notes.store_image_bytes(png_bytes())
        (ro_notes.images_dir() / name).unlink()
        blocks = [{'type': 'text', 'text': '前', 'tags': []}, {'type': 'image', 'file': name},
                  {'type': 'text', 'text': '後', 'tags': []}]
        body, text = self.make_body({'blocks': blocks})
        labels = [child.cget('text') for child in text.winfo_children()]
        self.assertEqual(len(labels), 1)
        self.assertIn('圖片遺失', labels[0])
        saved = body.blocks()
        self.assertEqual(saved, blocks)
        self.assertIs(saved[1], blocks[1])

    def test_broken_picture_file_shows_cannot_display(self):
        """圖片檔還在但壞掉了：顯示「圖片無法顯示」，資料照樣保留。"""
        name = 'f' * 64 + '.png'
        ro_notes.images_dir().mkdir(parents=True)
        (ro_notes.images_dir() / name).write_bytes(b'broken')
        body, text = self.make_body({'blocks': [{'type': 'image', 'file': name}]})
        self.assertIn('圖片無法顯示', text.winfo_children()[0].cget('text'))
        self.assertEqual(body.blocks(), [{'type': 'image', 'file': name}])

    def test_open_edit_and_save_a_note_whose_picture_is_gone(self):
        """刪掉一張圖片檔之後開啟、編輯、存檔都不出錯；那個圖片位置留在資料裡，把檔案放回去就又看得到。"""
        raw = png_bytes((120, 80))
        name = ro_notes.store_image_bytes(raw)
        note = {'title': '圖文', 'category': '攻略', 'body': '甲',
                'blocks': [{'type': 'text', 'text': '甲', 'tags': []}, {'type': 'image', 'file': name}]}
        app = self.make_app({'notes': [note]})
        (ro_notes.images_dir() / name).unlink()

        def script(win):
            """在最前面多打一個字，然後儲存。"""
            body = widgets_of(win, tk.Text)[0]
            body.insert('1.0', '新')
            press(win, '確認儲存')

        self.play_user(app, script)
        self.assertTrue(app.edit_note_record(app.data['notes'][0]))
        stored = self.read_file(ro_notes.VAULT)['notes'][0]['blocks']
        self.assertEqual(stored, [{'type': 'text', 'text': '新甲', 'tags': []}, {'type': 'image', 'file': name}])
        self.assertEqual(self.dialogs.kinds(), [])
        ro_notes.store_image_bytes(raw)
        body, _text = self.make_body({'blocks': stored})
        self.assertEqual(len(body.photos), 1)

    def test_missing_photo_on_the_card_and_the_character_page(self):
        """角色照片檔不見：卡片與角色資料頁顯示「照片遺失」，不能放大，資料不動。"""
        fields = ro_notes.make_photo_fields(Image.new('RGB', (400, 300), 'teal'))
        app = self.make_app({'characters': [dict({'name': '艾莉絲', 'job': '祭司'}, **fields)]})
        for name in fields.values():
            (ro_notes.images_dir() / name).unlink()
        app._thumb_cache.clear()
        app.refresh_dashboard()
        self.assertEqual(app.card_boxes[0].kind, 'placeholder')
        self.assertEqual(app.card_boxes[0].caption, '照片遺失')
        page = ro_notes.CharacterPage(app, app.data['characters'][0])
        self.addCleanup(page.close)
        self.assertEqual(page.photo_box.caption, '照片遺失')
        self.assertIn('不見', page.photo_note.cget('text'))
        self.assertIsNone(page.view_photo())
        self.assertEqual(app.data['characters'][0]['photo_file'], fields['photo_file'])

    def test_thumbnail_caption(self):
        """卡片照片框下方的小字：沒有照片空白、檔案不見「照片遺失」、解不開「無法顯示」。"""
        caption = ro_notes.App.thumbnail_caption
        self.assertEqual(caption('', None), '')
        self.assertEqual(caption('a' * 64 + '.jpg', None), '照片遺失')
        self.assertEqual(caption('UEhPVE8=', None), '無法顯示')
        self.assertEqual(caption('a' * 64 + '.jpg', object()), '')


# ---------------------------------------------------------------------------
# 備份壓縮檔、還原
# ---------------------------------------------------------------------------

class BackupZipTest(TkCase):
    """「備份資料」與緊急另存的 .zip、「還原備份」讀 .zip 與舊的 .roenc。"""

    def setUp(self):
        """建立一份已經是新格式、有圖片的資料與 App。"""
        super().setUp()
        self.raw = {'shot': png_bytes((300, 200)), 'photo': jpeg_bytes((640, 360)), 'thumb': jpeg_bytes((320, 180))}
        self.names = {key: ro_notes.store_image_bytes(value) for key, value in self.raw.items()}
        data = {
            'characters': [{'name': '艾莉絲', 'job': '祭司', 'photo_file': self.names['photo'],
                            'photo_thumb_file': self.names['thumb']}],
            'notes': [{'title': '圖文', 'category': '攻略', 'body': '甲',
                       'blocks': [{'type': 'text', 'text': '甲', 'tags': []},
                                  {'type': 'image', 'file': self.names['shot']}]}],
        }
        self.app = self.make_app(data)

    def zip_names(self, path):
        """回傳壓縮檔裡的檔名清單（排序過）。"""
        with zipfile.ZipFile(path) as archive:
            return sorted(archive.namelist())

    def test_backup_zip_carries_the_vault_and_every_picture(self):
        """「備份資料」：壓縮檔裡有說明、加密的資料檔（與資料檔一模一樣）與用到的每一張圖片。"""
        target = self.base / 'out' / 'RO備份.zip'
        target.parent.mkdir()
        self.dialogs.save_path = str(target)
        self.assertTrue(self.app.backup())
        expected = sorted(['說明.txt', 'vault.roenc'] + ['images/' + name for name in self.names.values()])
        self.assertEqual(self.zip_names(target), expected)
        with zipfile.ZipFile(target) as archive:
            self.assertEqual(archive.read('vault.roenc'), ro_notes.VAULT.read_bytes())
            for key, name in self.names.items():
                self.assertEqual(archive.read('images/' + name), self.raw[key])
            self.assertIn('還原備份', archive.read('說明.txt').decode('utf-8'))
            self.assertTrue(all(item.compress_type == zipfile.ZIP_STORED for item in archive.infolist()))
        message = self.dialogs.texts('showinfo')[-1]
        self.assertIn('3 張圖片', message)
        self.assertNotIn('注意', message)
        self.assertEqual(self.leftovers(), [])

    def test_backup_reports_pictures_that_are_missing_or_damaged(self):
        """有圖片檔不見或壞掉：照樣備份其他的，完成訊息說有幾張沒放進去。"""
        (ro_notes.images_dir() / self.names['shot']).unlink()
        (ro_notes.images_dir() / self.names['thumb']).write_bytes(b'damaged')
        target = self.base / 'b.zip'
        self.dialogs.save_path = str(target)
        self.assertTrue(self.app.backup())
        self.assertEqual(self.zip_names(target), sorted(['說明.txt', 'vault.roenc', 'images/' + self.names['photo']]))
        self.assertIn('有 2 張圖片找不到或已經損毀', self.dialogs.texts('showinfo')[-1])

    def test_failed_backup_leaves_no_half_written_file(self):
        """寫到一半失敗：顯示「備份失敗」，不留下壞掉的壓縮檔或暫存檔。"""
        target = self.base / 'c.zip'
        self.dialogs.save_path = str(target)
        with mock.patch.object(ro_notes.zipfile.ZipFile, 'writestr', side_effect=OSError(28, '磁碟已滿')):
            self.assertFalse(self.app.backup())
        self.assertFalse(target.exists())
        self.assertFalse((self.base / 'c.zip.tmp').exists())
        self.assertIn('備份失敗', self.dialogs.all_text())

    def test_emergency_save_writes_a_zip_with_the_pictures(self):
        """存檔失敗時的緊急另存：選 .zip 就連圖片一起帶走；選 .roenc 只有資料檔。"""
        zipped = self.base / 'e.zip'
        added, problems = self.app.vault.dump_to(zipped)
        self.assertEqual((added, problems), (3, []))
        self.assertIn('vault.roenc', self.zip_names(zipped))
        plain = self.base / 'e.roenc'
        self.assertEqual(self.app.vault.dump_to(plain), (0, []))
        self.assertEqual(ro_notes.parse_vault_bytes(plain.read_bytes())[0], self.app.vault.salt)

    def test_emergency_save_dialog_offers_zip(self):
        """存檔失敗的對話：預設存成 .zip，完成訊息說明是含圖片的完整備份。"""
        self.dialogs.yesno_answers = [True]
        target = self.base / 'emergency.zip'
        self.dialogs.save_path = str(target)
        self.assertTrue(self.app.offer_emergency_save(OSError('x')))
        self.assertTrue(zipfile.is_zipfile(target))
        self.assertIn('圖片', self.dialogs.texts('showinfo')[-1])

    def test_restore_from_a_zip_on_another_computer_brings_the_pictures_back(self):
        """到「別台電腦」（data/images 是空的）用 .zip 還原：圖片放回來，筆記與照片都看得到。"""
        target = self.base / 'move.zip'
        self.dialogs.save_path = str(target)
        self.app.backup()
        for item in ro_notes.images_dir().iterdir():
            item.unlink()
        ticket = ro_notes.verify_backup(target, PASSWORD)
        self.assertEqual(len(ticket.pictures), 3)
        self.assertTrue(self.app.install_restore(ticket))
        for key, name in self.names.items():
            self.assertEqual(ro_notes.read_image_file(name), self.raw[key])
        self.assertEqual(ticket.pictures_added, 3)
        self.assertEqual(self.app.card_boxes[0].kind, 'photo')
        self.assertNotIn('注意：', self.dialogs.texts('showinfo')[-1])

    def test_restore_from_an_old_format_roenc_converts_it(self):
        """用 v2.8 以前的 .roenc 還原：圖片先搬成圖片檔，寫進資料檔的是新格式，主密碼是那份備份的。"""
        old = self.write_backup_file(self.base / 'v28.roenc', legacy_data(), OTHER_PASSWORD)
        ticket = ro_notes.verify_backup(old, OTHER_PASSWORD)
        self.assertTrue(self.app.install_restore(ticket))
        stored = self.read_file(ro_notes.VAULT, OTHER_PASSWORD)
        self.assertEqual(ro_notes.legacy_picture_count(stored), 0)
        raw = raw_pictures()
        self.assertEqual(stored['notes'][0]['blocks'][1]['file'], name_of(raw['shot']))
        self.assertEqual(ro_notes.read_image_file(name_of(raw['photo'])), raw['photo'])
        for key in ('notes', 'characters', 'accounts', 'routes'):
            self.assertEqual(self.app.data[key], stored[key])
        self.assertEqual(ro_notes.parse_vault_bytes(ro_notes.VAULT.read_bytes())[0], cached_key(OTHER_PASSWORD)[0])

    def test_restore_of_a_roenc_without_pictures_explains_what_is_missing(self):
        """從別台電腦帶來的 v2.9 .roenc（沒帶圖片）：還原照樣完成，訊息說有幾張圖片在這台電腦找不到。"""
        data = copy.deepcopy(self.app.data)
        data['notes'][0]['blocks'][1]['file'] = '1' * 64 + '.png'
        path = self.write_backup_file(self.base / 'other-pc.roenc', data, OTHER_PASSWORD)
        self.assertTrue(self.app.install_restore(ro_notes.verify_backup(path, OTHER_PASSWORD)))
        message = self.dialogs.texts('showinfo')[-1]
        self.assertIn('1 張圖片在這台電腦找不到', message)

    def test_damaged_picture_in_the_zip_is_skipped(self):
        """壓縮檔裡有一張圖壞了（內容和檔名對不上）：略過那一張、照樣還原，訊息說有幾張損毀。"""
        target = self.base / 'bad.zip'
        good = ro_notes.VAULT.read_bytes()
        with zipfile.ZipFile(target, 'w') as archive:
            archive.writestr('vault.roenc', good)
            archive.writestr('images/' + self.names['shot'], b'tampered')
            archive.writestr('images/' + self.names['photo'], self.raw['photo'])
            archive.writestr('images/../../evil.jpg', b'x')
            archive.writestr('其他.txt', b'x')
        for item in ro_notes.images_dir().iterdir():
            item.unlink()
        ticket = ro_notes.verify_backup(target, PASSWORD)
        self.assertEqual(sorted(ticket.pictures), sorted(['images/' + self.names['shot'], 'images/' + self.names['photo']]))
        self.assertTrue(self.app.install_restore(ticket))
        self.assertEqual((ticket.pictures_added, ticket.pictures_damaged), (1, 1))
        self.assertEqual(sorted(path.name for path in ro_notes.images_dir().iterdir()), [self.names['photo']])
        self.assertFalse((self.base / 'evil.jpg').exists())
        message = self.dialogs.texts('showinfo')[-1]
        self.assertIn('1 張圖片已經損毀', message)

    def test_zip_without_a_vault_or_a_broken_zip_is_refused_before_anything_changes(self):
        """壓縮檔裡沒有資料檔、或壓縮檔壞了：說「不是有效的備份檔」，目前的資料不動。"""
        empty = self.base / 'empty.zip'
        with zipfile.ZipFile(empty, 'w') as archive:
            archive.writestr('images/' + self.names['shot'], self.raw['shot'])
        broken = self.base / 'broken.zip'
        broken.write_bytes(open(empty, 'rb').read()[:-30])
        before = ro_notes.VAULT.read_bytes()
        with self.assertRaises(ro_notes.VaultFormatError):
            ro_notes.read_backup_file(empty)
        for path in (empty, broken):
            with self.subTest(path=path.name):
                self.dialogs.calls.clear()
                self.dialogs.open_path = str(path)
                self.app.restore()
                self.assertIn('不是有效的備份檔', self.dialogs.all_text())
        self.assertEqual(ro_notes.VAULT.read_bytes(), before)

    def test_restore_dialog_accepts_zip_and_roenc(self):
        """「還原備份」的選檔視窗同時列出 .zip 與 .roenc；選 .zip 時照樣問主密碼、確認後還原。"""
        target = self.base / 'r.zip'
        self.dialogs.save_path = str(target)
        self.app.backup()
        seen = {}
        original = ro_notes.filedialog.askopenfilename

        def remember(**options):
            """記下選檔視窗的檔案類型，回傳事先設定的路徑。"""
            seen.update(options)
            return original(**options)

        with mock.patch.object(ro_notes.filedialog, 'askopenfilename', remember):
            self.dialogs.open_path = str(target)
            self.dialogs.string_answers = [PASSWORD]
            self.app.restore()
        self.assertIn('*.zip *.roenc', str(seen['filetypes']))
        self.assertIn('還原完成', self.dialogs.all_text())

    def test_daily_and_pre_backups_still_show_pictures_after_restore(self):
        """每日備份與操作前備份（只有資料檔）還原之後，圖片照樣看得到（圖片還在 data/images）。"""
        self.app.chars_tree.selection_set('0')
        self.app.delete_character()
        self.assertEqual(self.app.data['characters'], [])
        for pattern in ('pre_*.roenc', 'RO_*.roenc'):
            with self.subTest(pattern=pattern):
                names = self.backup_names(pattern)
                self.assertEqual(len(names), 1)
                self.app.data['characters'] = []
                backup = ro_notes.AUTO_BACKUPS / names[0]
                self.assertTrue(self.app.install_restore(ro_notes.verify_backup(backup, PASSWORD)))
                self.assertEqual(self.app.data['characters'][0]['name'], '艾莉絲')
                self.assertEqual(self.app.card_boxes[0].kind, 'photo')


# ---------------------------------------------------------------------------
# 清理沒人用的圖片
# ---------------------------------------------------------------------------

class CleanupTest(DataCase):
    """Vault.clean_unused_pictures：只刪「目前的資料與所有自動備份都沒用到」的圖片。"""

    def setUp(self):
        """存三張圖：一張目前在用、一張只有自動備份在用、一張誰都沒用；並清掉「這次執行才存的」紀錄。"""
        super().setUp()
        self.used = ro_notes.store_image_bytes(png_bytes((10, 10), 'red'))
        self.in_backup = ro_notes.store_image_bytes(png_bytes((10, 10), 'green'))
        self.unused = ro_notes.store_image_bytes(png_bytes((10, 10), 'blue'))
        fresh = mock.patch.object(ro_notes, '_FRESH_PICTURES', set())
        fresh.start()
        self.addCleanup(fresh.stop)
        self.vault = self.make_vault({'notes': [{'title': 'a', 'blocks': [{'type': 'image', 'file': self.in_backup}]}]})
        self.vault.backup_before('刪除筆記表格')
        self.vault.data['notes'] = [{'title': 'b', 'blocks': [{'type': 'image', 'file': self.used}]}]
        self.vault.save()

    def names(self):
        """回傳 data/images 裡目前的檔名（排序過）。"""
        return sorted(path.name for path in ro_notes.images_dir().iterdir())

    def test_only_pictures_nobody_uses_are_deleted(self):
        """沒人用的那一張被刪；目前在用的、只有操作前備份在用的都留著。"""
        self.assertEqual(self.vault.clean_unused_pictures(), 1)
        self.assertEqual(self.names(), sorted([self.used, self.in_backup]))
        self.assertEqual(self.vault.clean_unused_pictures(), 0)

    def test_deleting_a_note_does_not_delete_its_picture_right_away(self):
        """刪筆記的當下不刪圖片檔（之後還原備份要看得到）。"""
        self.vault.data['notes'] = []
        self.vault.save()
        self.assertIn(self.used, self.names())

    def test_pictures_saved_during_this_run_are_never_deleted(self):
        """這一次執行期間才存進來的圖（例如還沒按儲存的筆記裡的新圖）不刪。"""
        ro_notes._FRESH_PICTURES.add(self.unused)
        self.assertEqual(self.vault.clean_unused_pictures(), 0)
        self.assertIn(self.unused, self.names())

    def test_a_backup_that_cannot_be_read_stops_the_cleanup(self):
        """有一份自動備份用現在的金鑰解不開（例如換主密碼之前做的）：無法確定，一張都不刪。"""
        self.write_backup_file(ro_notes.AUTO_BACKUPS / 'RO_20200101.roenc', {'notes': []}, OTHER_PASSWORD)
        self.assertIsNone(self.vault.clean_unused_pictures())
        self.assertIn(self.unused, self.names())
        (ro_notes.AUTO_BACKUPS / 'RO_20200102.roenc').write_bytes(b'broken')
        self.assertIsNone(self.vault.clean_unused_pictures())

    def test_upgrade_backups_count_but_unreadable_ones_are_skipped(self):
        """升級前備份用到的圖不刪；解不開的升級前備份（換過主密碼）略過，不擋清理。"""
        folder = ro_notes.upgrade_backup_dir()
        self.write_backup_file(folder / 'a.roenc', {'notes': [{'blocks': [{'type': 'image', 'file': self.unused}]}]},
                               PASSWORD)
        self.write_backup_file(folder / 'b.roenc', {'notes': []}, OTHER_PASSWORD)
        self.assertEqual(self.vault.clean_unused_pictures(), 0)
        self.assertIn(self.unused, self.names())

    def test_upgrade_backup_index_saves_decrypting_it_every_day(self):
        """升級時在升級前備份旁邊記下它用到的圖片；清理時看清單就好，不必解開那份大檔。清單和備份對不上時改成解開來看。"""
        vault = self.make_vault(legacy_data())
        backup = vault.upgrade_pictures()['backup']
        index = ro_notes.picture_index_path(backup)
        self.assertEqual(index.name, backup.stem + '.pictures.json')
        self.assertEqual(json.loads(index.read_text(encoding='utf-8')),
                         {'size': backup.stat().st_size, 'pictures': []})
        self.assertEqual(ro_notes.read_picture_index(backup), set())
        real = vault._picture_names_in_file
        opened = []

        def spy(path):
            """記下哪些檔案被解開來看。"""
            opened.append(Path(path).name)
            return real(path)

        with mock.patch.object(vault, '_picture_names_in_file', side_effect=spy):
            self.assertIsNotNone(vault.clean_unused_pictures())
        self.assertNotIn(backup.name, opened)
        index.write_text(json.dumps({'size': 1, 'pictures': []}), encoding='utf-8')
        self.assertIsNone(ro_notes.read_picture_index(backup))
        index.write_text('{broken', encoding='utf-8')
        self.assertIsNone(ro_notes.read_picture_index(backup))
        opened.clear()
        with mock.patch.object(vault, '_picture_names_in_file', side_effect=spy):
            vault.clean_unused_pictures()
        self.assertIn(backup.name, opened)

    def test_leftover_temporary_files_are_removed_and_other_files_are_left_alone(self):
        """中斷時留下的暫存檔（*.tmp）會清掉；檔名不合規定的檔案（使用者自己放的）不動。"""
        (ro_notes.images_dir() / (self.unused + '.tmp')).write_bytes(b'half')
        (ro_notes.images_dir() / '我的圖.png').write_bytes(b'mine')
        self.vault.clean_unused_pictures()
        self.assertEqual(self.names(), sorted([self.used, self.in_backup, '我的圖.png']))

    def test_no_picture_folder_is_fine(self):
        """還沒有 data/images：回傳 0，不出錯。"""
        for item in ro_notes.images_dir().iterdir():
            item.unlink()
        ro_notes.images_dir().rmdir()
        self.assertEqual(self.vault.clean_unused_pictures(), 0)


class QuietCleanupTest(TkCase):
    """App.clean_pictures_quietly：一天最多一次、不顯示訊息、出錯只寫記錄。"""

    def test_runs_once_a_day_and_remembers_the_date(self):
        """第一次清理後記下日期；同一天再呼叫不做事；無法確定時不記日期。"""
        app = self.make_app({})
        with mock.patch.object(app.vault, 'clean_unused_pictures', return_value=2) as clean:
            self.assertEqual(app.clean_pictures_quietly(), 2)
            self.assertIsNone(app.clean_pictures_quietly())
        self.assertEqual(clean.call_count, 1)
        self.assertEqual(ro_notes.load_settings()['picture_cleanup'], ro_notes.now().strftime('%Y-%m-%d'))
        other = self.make_app({})
        other.settings.pop('picture_cleanup', None)
        with mock.patch.object(other.vault, 'clean_unused_pictures', return_value=None):
            self.assertIsNone(other.clean_pictures_quietly())
        self.assertNotIn('picture_cleanup', other.settings)

    def test_errors_are_only_logged(self):
        """清理出錯：不跳任何視窗，只寫進錯誤記錄檔。"""
        app = self.make_app({})
        with mock.patch.object(app.vault, 'clean_unused_pictures', side_effect=PermissionError(13, 'denied')):
            self.assertIsNone(app.clean_pictures_quietly())
        self.assertEqual(self.dialogs.kinds(), [])
        self.assertIn('PermissionError', ro_notes.error_log_path().read_text(encoding='utf-8'))


# ---------------------------------------------------------------------------
# 清單排序
# ---------------------------------------------------------------------------

class SortRulesTest(unittest.TestCase):
    """排序規則本身（不含畫面）。"""

    def rows(self, values):
        """把每一列的值做成清單的列 [(代號, 顯示值, 資料物件)]。"""
        return [(str(index), value, {'n': index}) for index, value in enumerate(values)]

    def test_numbers_are_compared_as_numbers_and_blanks_go_last(self):
        """等級照數字大小（99 在 182 前面）；空白不論哪個方向都排最後；文字排在數字後面。"""
        rows = self.rows([('182',), ('99',), ('',), ('1,000',), ('—',), ('abc',), ('7',)])
        up = [row[1][0] for row in ro_notes.sort_rows(rows, 0)]
        self.assertEqual(up, ['7', '99', '182', '1,000', 'abc', '', '—'])
        down = [row[1][0] for row in ro_notes.sort_rows(rows, 0, descending=True)]
        self.assertEqual(down, ['abc', '1,000', '182', '99', '7', '', '—'])
        self.assertEqual([row[0] for row in rows], ['0', '1', '2', '3', '4', '5', '6'])

    def test_text_ignores_case_and_ties_keep_the_data_order_or_use_the_tiebreak(self):
        """文字不分大小寫；值相同時照資料的順序，有給 tiebreak 就再照那一欄（兩個方向都是由小到大）。"""
        rows = self.rows([('b', '乙'), ('A', '丙'), ('a', '甲'), ('B', '丁')])
        self.assertEqual([row[0] for row in ro_notes.sort_rows(rows, 0)], ['1', '2', '0', '3'])
        self.assertEqual([row[1][1] for row in ro_notes.sort_rows(rows, 0, tiebreak=1)], ['丙', '甲', '乙', '丁'])
        self.assertEqual([row[1][1] for row in ro_notes.sort_rows(rows, 0, True, tiebreak=1)], ['乙', '丁', '丙', '甲'])

    @unittest.skipUnless(sys.platform == 'win32', '繁體中文的排序規則由 Windows 提供')
    def test_chinese_text_is_sorted_by_strokes_and_numbers_inside_text_by_value(self):
        """中文照筆畫（和檔案總管相同）；文字裡的數字照大小（道具2 在 道具10 前面）；英文不分大小寫。"""
        words = ['龍', '林', '王', '一', '道具10', '道具2', 'abd', 'ABC']
        rows = self.rows([(word,) for word in words])
        ordered = [row[1][0] for row in ro_notes.sort_rows(rows, 0)]
        self.assertEqual(ordered, ['ABC', 'abd', '一', '王', '林', '道具2', '道具10', '龍'])
        self.assertIsInstance(ro_notes.collation_key('林'), bytes)

    def test_collation_falls_back_when_windows_cannot_help(self):
        """Windows 算不出排序鍵時退回字碼順序（不分大小寫），不會出錯。"""
        with mock.patch.object(ro_notes, 'windows_sort_key', return_value=None), \
                mock.patch.object(ro_notes, '_COLLATION_CACHE', {}):
            self.assertEqual(ro_notes.collation_key('AbC'), b'abc')

    def test_sort_value_and_heading_text(self):
        """sort_value 的三種結果；標題後面的 ▲ ▼ 只標在目前排序的那一欄。"""
        self.assertIsNone(ro_notes.sort_value('  '))
        self.assertIsNone(ro_notes.sort_value(None))
        self.assertEqual(ro_notes.sort_value(' 99 ')[:2], (0, 99.0))
        self.assertEqual(ro_notes.sort_value('NaN')[0], 1)
        self.assertEqual(ro_notes.sort_value('Abc')[:2], (1, 0.0))
        self.assertEqual(ro_notes.heading_text('等級', ('等級', False)), '等級 ▲')
        self.assertEqual(ro_notes.heading_text('等級', ('等級', True)), '等級 ▼')
        self.assertEqual(ro_notes.heading_text('名稱', ('等級', True)), '名稱')
        self.assertEqual(ro_notes.heading_text('名稱', None), '名稱')

    def test_saved_sort_state_is_validated(self):
        """設定檔裡的排序方式不對（型別錯、少東西）就用預設；角色清單預設照所屬帳號。"""
        self.assertEqual(ro_notes.sort_state_from({})['characters'], ('所屬帳號', False))
        self.assertIsNone(ro_notes.sort_state_from({})['library'])
        saved = {'sort': {'characters': ['Base 等級', True], 'routes': ['x'], 'library': [1, False],
                          'accounts': ['暱稱', 'yes'], 'unknown': ['a', True]}}
        state = ro_notes.sort_state_from(saved)
        self.assertEqual(state['characters'], ('Base 等級', True))
        self.assertIsNone(state['routes'])
        self.assertIsNone(state['library'])
        self.assertIsNone(state['accounts'])
        self.assertNotIn('unknown', state)
        self.assertEqual(ro_notes.sort_state_from(None)['characters'], ('所屬帳號', False))


def roster_data():
    """排序用的假資料：資料的順序（也就是卡片的順序）和任何一欄的順序都不同。"""
    return {
        'accounts': [{'name': '乙帳號', 'login': 'b', 'password': 'pw-b', 'memo': '第二'},
                     {'name': '甲帳號', 'login': 'a', 'password': 'pw-a', 'memo': ''}],
        'characters': [
            {'name': '丙', 'job': '騎士', 'base': '182', 'joblv': '50', 'server': '查爾斯', 'account': '乙帳號', 'memo': ''},
            {'name': '甲', 'job': '祭司', 'base': '99', 'joblv': '70', 'server': '查爾斯', 'account': '甲帳號', 'memo': ''},
            {'name': '乙', 'job': '刺客', 'base': '', 'joblv': '7', 'server': '查爾斯', 'account': '甲帳號', 'memo': ''},
            {'name': '丁', 'job': '商人', 'base': '1000', 'joblv': '', 'server': '查爾斯', 'account': '', 'memo': ''},
        ],
        'routes': [{'pilot': '甲', 'destination': '吉芬', 'memo': 'b'}, {'pilot': '丙', 'destination': '首都', 'memo': 'a'},
                   {'pilot': '乙', 'destination': '夢羅克', 'memo': ''}],
        'notes': [{'title': '乙筆記', 'category': '攻略', 'body': '2'}, {'title': '甲筆記', 'category': '任務', 'body': '1'}],
        'tables': [{'name': '丙表', 'category': '攻略', 'columns': ['x'], 'rows': []}],
        'airline_account': '',
    }


class ListSortingTest(TkCase):
    """畫面上的清單排序：只改顯示、不動資料、記住排序方式，操作仍然作用在正確的那一筆。"""

    def setUp(self):
        """用 roster_data 建立 App。"""
        super().setUp()
        self.app = self.make_app(roster_data())
        self.data = self.app.data

    def shown(self, tree, column=0):
        """回傳清單上由上到下第 column 欄的值。"""
        return [tree.item(iid, 'values')[column] for iid in tree.get_children()]

    def test_roster_defaults_to_the_account_column(self):
        """角色清單預設照「所屬帳號」由小到大（空白在最後），同帳號的照角色名稱；標題顯示 ▲；資料順序不動。"""
        tree = self.app.chars_tree
        self.assertEqual(self.shown(tree, 5), ['乙帳號', '甲帳號', '甲帳號', ''])
        self.assertEqual(self.shown(tree), ['丙', '乙', '甲', '丁'])
        self.assertEqual(tree.heading('所屬帳號', 'text'), '所屬帳號 ▲')
        self.assertEqual(tree.heading('角色名稱', 'text'), '角色名稱')
        self.assertEqual([c['name'] for c in self.data['characters']], ['丙', '甲', '乙', '丁'])
        self.assertEqual([c['name'] for c in self.read_file(ro_notes.VAULT)['characters']], ['丙', '甲', '乙', '丁'])

    def test_clicking_a_heading_sorts_and_clicking_again_reverses(self):
        """點「Base 等級」照數字由小到大（空白最後），再點一次反過來；標題的 ▲ ▼ 跟著變。"""
        tree = self.app.chars_tree
        tree.heading('Base 等級', 'command')  # 有接上點擊
        self.assertEqual(self.app.sort_by('characters', 'Base 等級'), ('Base 等級', False))
        self.assertEqual(self.shown(tree, 2), ['99', '182', '1000', ''])
        self.assertEqual(tree.heading('Base 等級', 'text'), 'Base 等級 ▲')
        self.assertEqual(tree.heading('所屬帳號', 'text'), '所屬帳號')
        self.assertEqual(self.app.sort_by('characters', 'Base 等級'), ('Base 等級', True))
        self.assertEqual(self.shown(tree, 2), ['1000', '182', '99', ''])
        self.assertEqual(tree.heading('Base 等級', 'text'), 'Base 等級 ▼')
        self.assertEqual([c['name'] for c in self.data['characters']], ['丙', '甲', '乙', '丁'])

    def test_heading_click_runs_the_sort(self):
        """欄位標題真的接上了排序：呼叫標題的 command 就會排序。"""
        tree = self.app.chars_tree
        tree.tk.call(tree.heading('Job 等級', 'command'))
        self.assertEqual(self.shown(tree, 3), ['7', '50', '70', ''])

    def test_sort_choice_is_remembered_for_next_time(self):
        """排序方式寫進 data/settings.json；下次開啟（新的 App）還是那樣。"""
        self.app.sort_by('characters', 'Job 等級')
        self.app.sort_by('characters', 'Job 等級')
        self.app.sort_by('routes', '目的地')
        saved = json.loads(ro_notes.settings_path().read_text(encoding='utf-8'))
        self.assertEqual(saved['sort']['characters'], ['Job 等級', True])
        again = ro_notes.App(self.make_window(), vault=self.app.vault)
        self.assertEqual(self.shown(again.chars_tree, 3), ['70', '50', '7', ''])
        self.assertEqual(again.chars_tree.heading('Job 等級', 'text'), 'Job 等級 ▼')
        self.assertEqual(self.shown(again.air_tree, 1), ['吉芬', '首都', '夢羅克'])

    def test_unwritable_settings_still_sort(self):
        """設定檔寫不進去：照樣排序，只是下次不會記得（不跳錯誤）。"""
        with mock.patch.object(ro_notes, 'write_bytes_atomic', side_effect=OSError(13, 'denied')):
            self.app.sort_by('characters', '角色名稱')
        self.assertEqual(self.shown(self.app.chars_tree), ['乙', '丁', '丙', '甲'])
        self.assertEqual(self.dialogs.kinds(), [])

    def test_edit_after_sorting_changes_the_right_character(self):
        """排序後選第一列（畫面上的第一列不是資料的第一筆）修改：改到的是選到的那一隻。"""
        self.app.sort_by('characters', 'Base 等級')
        tree = self.app.chars_tree
        first = tree.get_children()[0]
        self.assertEqual(tree.item(first, 'values')[0], '甲')
        tree.selection_set(first)

        def script(win):
            """把備註改成「改過了」再儲存。"""
            memo = [entry for entry in widgets_of(win, ttk.Entry) if entry.get() == ''][-1]
            memo.insert(0, '改過了')
            press(win, '儲存')

        self.play_user(self.app, script)
        self.app.edit_character()
        self.assertEqual([c['memo'] for c in self.data['characters']], ['', '改過了', '', ''])
        self.assertEqual(tree.selection(), (first,))

    def test_delete_and_multi_select_after_sorting(self):
        """排序後多選兩隻刪除：刪掉的正是選到的那兩隻，其他的不動。"""
        self.app.sort_by('characters', 'Job 等級')
        tree = self.app.chars_tree
        rows = tree.get_children()
        chosen = [tree.item(iid, 'values')[0] for iid in rows[:2]]
        self.assertEqual(chosen, ['乙', '丙'])
        tree.selection_set(rows[:2])
        self.assertEqual(self.app.selected_indexes(tree), [0, 2])
        self.app.delete_character()
        self.assertEqual([c['name'] for c in self.data['characters']], ['甲', '丁'])

    def test_double_click_after_sorting_opens_the_right_page(self):
        """排序後雙擊（打開角色資料頁）：開的是那一列的角色。"""
        self.app.sort_by('characters', '角色名稱', )
        tree = self.app.chars_tree
        last = tree.get_children()[-1]
        seen = []
        self.play_user(self.app, lambda win: seen.append(win.title()))
        self.app.open_character_row(last)
        self.assertEqual(seen, ['角色資料 · ' + tree.item(last, 'values')[0]])

    def test_route_list_sorting_keeps_editing_right(self):
        """航點清單照備註排序後修改：改到選到的那一個航點。"""
        self.app.sort_by('routes', '備註')
        tree = self.app.air_tree
        self.assertEqual(self.shown(tree, 2), ['a', 'b', ''])
        first = tree.get_children()[0]
        tree.selection_set(first)
        self.assertEqual(self.app.pick_one(tree, '航點'), 1)

    def test_account_and_library_lists_sort_too(self):
        """帳號清單（角色數照數字）與遊戲筆記清單都可以點標題排序；自訂表格的編輯器不加排序。"""
        self.app.sort_by('accounts', '角色數')
        self.assertEqual(self.shown(self.app.accounts_tree), ['乙帳號', '甲帳號'])
        self.app.sort_by('accounts', '角色數')
        self.assertEqual(self.shown(self.app.accounts_tree), ['甲帳號', '乙帳號'])
        self.app.sort_by('library', '名稱')
        # 繁體中文照筆畫排：乙（1 畫）、丙（5 畫）、甲（5 畫）。
        self.assertEqual(self.shown(self.app.library_tree, 2), ['乙筆記', '丙表', '甲筆記'])
        self.assertEqual(self.app.library_tree.heading('名稱', 'text'), '名稱 ▲')
        self.app.library_tree.selection_set(self.app.library_tree.get_children()[1])
        self.assertEqual(self.app.library_selection(), [('tables', 0)])
        source = (PROJECT / 'table_editor.py').read_text(encoding='utf-8')
        self.assertNotIn('sort_by', source)

    def test_list_filters_still_work_with_sorting(self):
        """搜尋篩選與排序可以一起用。"""
        self.app.sort_by('library', '名稱')
        self.app.library_query.set('筆記')
        self.assertEqual(self.shown(self.app.library_tree, 2), ['乙筆記', '甲筆記'])


# ---------------------------------------------------------------------------
# 子視窗的位置
# ---------------------------------------------------------------------------

class WindowPlacementTest(TkCase):
    """子視窗開在主視窗正中央，而且不跑出螢幕。"""

    AREA = (0, 0, 1920, 1040)
    DECOR = (8, 31)

    def test_child_is_centred_on_the_main_window(self):
        """主視窗在螢幕中間：子視窗內容區的中心對準主視窗內容區的中心。"""
        x, y = ro_notes.centered_position((200, 150, 1260, 820), (500, 300), self.DECOR, self.AREA)
        self.assertEqual((x + self.DECOR[0] + 250, y + self.DECOR[1] + 150), (200 + 630, 150 + 410))

    def test_child_never_leaves_the_screen(self):
        """主視窗貼在任何一邊（甚至一部分在螢幕外）：子視窗含外框都留在可用範圍裡。"""
        for parent in ((1700, 900, 1000, 650), (-500, -300, 1000, 650), (1900, 0, 1000, 650), (0, 1000, 1000, 650)):
            with self.subTest(parent=parent):
                x, y = ro_notes.centered_position(parent, (900, 700), self.DECOR, self.AREA)
                self.assertGreaterEqual(x, self.AREA[0])
                self.assertGreaterEqual(y, self.AREA[1])
                self.assertLessEqual(x + 900 + 2 * self.DECOR[0], self.AREA[2])
                self.assertLessEqual(y + 700 + self.DECOR[1] + self.DECOR[0], self.AREA[3])

    def test_too_big_windows_are_shrunk_and_put_at_the_top_left(self):
        """子視窗比螢幕還大：縮到放得下；位置貼齊可用範圍的左上角（也可能是第二個螢幕）。"""
        small = (100, 50, 1366, 728)
        self.assertEqual(ro_notes.fit_into_area((960, 720), self.DECOR, small), (960, 728 - 50 - 39))
        self.assertEqual(ro_notes.fit_into_area((400, 300), self.DECOR, small), (400, 300))
        self.assertEqual(ro_notes.centered_position((0, 0, 100, 100), (3000, 3000), self.DECOR, small), (100, 50))

    def test_place_window_sets_the_position(self):
        """place_window 在（隱藏的）視窗上設定位置與大小，不出錯；量不到主視窗時放在螢幕中央。"""
        win = tk.Toplevel(self.root)
        win.withdraw()
        self.addCleanup(win.destroy)
        with mock.patch.object(ro_notes, 'work_area', return_value=self.AREA), \
                mock.patch.object(win, 'geometry') as geometry:
            x, y = ro_notes.place_window(win, self.root, (400, 300))
        self.assertTrue(0 <= x <= 1920 and 0 <= y <= 1040)
        geometry.assert_called_once_with('400x300+' + str(x) + '+' + str(y))
        area = ro_notes.work_area(self.root)
        self.assertEqual(len(area), 4)
        self.assertLess(area[0], area[2])

    def test_every_child_window_is_placed_on_the_main_window(self):
        """原始碼檢查：建立子視窗（tk.Toplevel）的每個函式都會呼叫 show_window 或 place_window 放到主視窗正中央。

        唯一的例外是全域搜尋的彈出清單（貼在搜尋框下方，不是對話視窗）。表格編輯器交給 app.place_child。
        """
        tree = ast.parse((PROJECT / 'ro_notes.py').read_text(encoding='utf-8'))
        missing = []
        for node in ast.walk(tree):
            if not isinstance(node, ast.FunctionDef):
                continue
            calls = [ast.unparse(call.func) for call in ast.walk(node) if isinstance(call, ast.Call)]
            if 'tk.Toplevel' not in calls or node.name == 'search_box':
                continue
            if not any(name in ('show_window', 'place_window') for name in calls):
                missing.append(node.name)
        self.assertEqual(missing, [])
        editor = (PROJECT / 'table_editor.py').read_text(encoding='utf-8')
        self.assertIn("getattr(self.app, 'place_child', None)", editor)

    def test_table_editor_asks_the_app_to_place_it(self):
        """表格編輯器開啟時呼叫 app.place_child(視窗, (1100, 700))。"""
        app = self.make_app({'tables': [{'name': '表', 'category': '未分類', 'columns': ['a'], 'rows': []}]})
        with mock.patch.object(app, 'place_child') as place:
            editor = app.open_table_editor(app.data['tables'][0])
        self.addCleanup(editor.close)
        place.assert_called_once_with(editor.window, table_editor.WINDOW_SIZE)


# ---------------------------------------------------------------------------
# 筆記內文：數字鍵盤的「-」與文字樣式
# ---------------------------------------------------------------------------

class NoteTypingTest(TkCase):
    """筆記編輯區（NoteBody）的數字鍵盤減號與樣式。"""

    def make_body(self, note=None):
        """建立筆記編輯區（含四種樣式的設定），回傳 (NoteBody, Text)。"""
        text = tk.Text(self.root, undo=True)
        self.addCleanup(text.destroy)
        ro_notes.configure_note_styles(text)
        body = ro_notes.NoteBody(text)
        if note is not None:
            body.load(note)
        return body, text

    def test_keypad_minus_is_bound_and_inserts_a_dash(self):
        """數字鍵盤的「-」有明確接上；按下時在游標位置插入「-」，只插一個。"""
        body, text = self.make_body({'body': '99182'})
        self.assertTrue(text.bind('<KP_Subtract>'))
        text.mark_set('insert', '1.2')
        self.assertEqual(body.on_keypad_minus(), 'break')
        self.assertEqual(text.get('1.0', 'end-1c'), '99-182')

    def test_keypad_minus_replaces_the_selection_and_can_be_undone(self):
        """游標在選取範圍裡時先換掉選取的字（和一般打字一樣）；按 Ctrl+Z 可以復原。"""
        body, text = self.make_body({'body': '甲乙丙'})
        text.tag_add('sel', '1.1', '1.2')
        text.mark_set('insert', '1.2')
        body.on_keypad_minus()
        self.assertEqual(text.get('1.0', 'end-1c'), '甲-丙')
        text.edit_undo()
        self.assertEqual(text.get('1.0', 'end-1c'), '甲乙丙')

    def test_keypad_minus_does_nothing_in_the_reading_window(self):
        """唯讀的閱讀視窗：不會被改。"""
        body, text = self.make_body({'body': 'abc'})
        text.configure(state='disabled')
        body.on_keypad_minus()
        self.assertEqual(text.get('1.0', 'end-1c'), 'abc')

    def test_keypad_minus_fallback_without_tk_helper(self):
        """萬一 Tk 沒有一般打字用的程序：自己插入，結果相同。"""
        body, text = self.make_body({'body': 'abc'})
        text.tag_add('sel', '1.1', '1.2')
        text.mark_set('insert', '1.2')
        with mock.patch.object(ro_notes.NoteBody, 'TEXT_INSERT_PROC', '::ro_notes_no_such_proc_for_test'):
            body.on_keypad_minus()
        self.assertEqual(text.get('1.0', 'end-1c'), 'a-c')

    def test_toggle_style_adds_removes_and_covers_the_whole_selection(self):
        """選取的字全部都有樣式才拿掉，否則整段加上；大標題與小標題互斥。"""
        body, text = self.make_body({'blocks': [{'type': 'text', 'text': '甲乙', 'tags': ['bold']},
                                                {'type': 'text', 'text': '丙丁', 'tags': []}]})
        text.tag_add('sel', '1.1', '1.3')
        self.assertTrue(body.toggle_style('bold'))
        self.assertTrue(body.has_style('bold', '1.0', '1.3'))
        self.assertFalse(body.toggle_style('bold'))
        self.assertFalse(body.has_style('bold', '1.1', '1.3'))
        self.assertTrue(body.has_style('bold', '1.0', '1.1'))
        self.assertTrue(body.toggle_style('heading'))
        self.assertTrue(body.toggle_style('subheading'))
        self.assertEqual(body.active_styles(), {'subheading'})
        text.tag_remove('sel', '1.0', 'end')
        self.assertEqual(body.toggle_style('rose'), False)

    def test_active_styles_follow_the_cursor(self):
        """沒有選取時看游標前面那個字（行首看後面那個字）；空白的編輯區沒有任何樣式。"""
        body, text = self.make_body({'blocks': [{'type': 'text', 'text': '粗', 'tags': ['bold', 'rose']},
                                                {'type': 'text', 'text': '普\n', 'tags': []},
                                                {'type': 'text', 'text': '題', 'tags': ['subheading']}]})
        text.mark_set('insert', '1.1')
        self.assertEqual(body.active_styles(), {'bold', 'rose'})
        text.mark_set('insert', '1.2')
        self.assertEqual(body.active_styles(), set())
        text.mark_set('insert', '2.0')
        self.assertEqual(body.active_styles(), {'subheading'})
        empty, _text = self.make_body({})
        self.assertEqual(empty.active_styles(), set())

    def test_subheading_round_trips(self):
        """小標題存進區塊、再載入都還在。"""
        blocks = [{'type': 'text', 'text': '小標', 'tags': ['subheading']},
                  {'type': 'text', 'text': '內文', 'tags': []}]
        body, _text = self.make_body({'blocks': copy.deepcopy(blocks)})
        self.assertEqual(body.blocks(), blocks)
        self.assertIn('subheading', ro_notes.NoteBody.STYLE_TAGS)

    def test_subheading_size_is_between_body_and_heading(self):
        """小標題的字級介於內文與大標題之間。"""
        self.assertLess(ro_notes.BODY_SIZE, ro_notes.SUBHEADING_SIZE)
        self.assertLess(ro_notes.SUBHEADING_SIZE, ro_notes.HEADING_SIZE)


class NoteWindowStyleTest(TkCase):
    """真正的編輯筆記視窗：樣式按鈕上看得到快捷鍵、快捷鍵有接上、已套用時按鈕換樣子。"""

    def test_buttons_show_their_shortcuts_and_ctrl_b_is_bold(self):
        """四顆樣式按鈕都寫著快捷鍵（一定有 Ctrl+B 粗體）；快捷鍵都綁在內文上；選了粗體字按鈕顯示已套用。"""
        app = self.make_app({'notes': [{'title': 't', 'category': '未分類', 'body': '粗體普通',
                                        'blocks': [{'type': 'text', 'text': '粗體', 'tags': ['bold']},
                                                   {'type': 'text', 'text': '普通', 'tags': []}]}]})
        seen = {}

        def script(win):
            """看按鈕與綁定，選取粗體字，觸發選取事件，再對「普通」按 Ctrl+2（小標題）。"""
            labels = [str(button.cget('text')) for button in widgets_of(win, ttk.Button)]
            seen['labels'] = labels
            body = widgets_of(win, tk.Text)[0]
            seen['bindings'] = {key: bool(body.bind(key)) for _tag, _label, keys in ro_notes.NOTE_STYLE_BUTTONS
                                for key in keys}
            buttons = {str(button.cget('text')): button for button in widgets_of(win, ttk.Button)}
            body.tag_add('sel', '1.0', '1.2')
            body.mark_set('insert', '1.1')
            press(win, '玫瑰色 Ctrl+R')
            seen['bold_style'] = str(buttons['粗體 Ctrl+B'].cget('style'))
            seen['heading_style'] = str(buttons['大標題 Ctrl+1'].cget('style'))
            seen['rose_style'] = str(buttons['玫瑰色 Ctrl+R'].cget('style'))
            body.tag_remove('sel', '1.0', 'end')
            body.tag_add('sel', '1.2', '1.4')
            # 執行 Ctrl+2 綁定的處理（和按下快捷鍵相同）：「普通」變成小標題。
            seen['ctrl2'] = run_binding(body, '<Control-Key-2>')
            press(win, '確認儲存')

        self.play_user(app, script)
        self.assertTrue(app.edit_note_record(app.data['notes'][0]))
        self.assertEqual(seen['labels'][:4], ['粗體 Ctrl+B', '大標題 Ctrl+1', '小標題 Ctrl+2', '玫瑰色 Ctrl+R'])
        self.assertTrue(all(seen['bindings'].values()))
        self.assertIn('<Control-b>', seen['bindings'])
        self.assertEqual(seen['bold_style'], 'StyleOn.TButton')
        self.assertEqual(seen['rose_style'], 'StyleOn.TButton')
        self.assertEqual(seen['heading_style'], 'TButton')
        self.assertEqual(seen['ctrl2'], 'break')
        self.assertEqual(app.data['notes'][0]['blocks'],
                         [{'type': 'text', 'text': '粗體', 'tags': ['bold', 'rose']},
                          {'type': 'text', 'text': '普通', 'tags': ['subheading']}])

    def test_shortcut_handlers_toggle_the_style(self):
        """Ctrl+B 的處理函式真的會切換粗體，並回傳 'break'（不再交給 Tk 原本的游標移動）。"""
        app = self.make_app({'notes': [{'title': 't', 'category': '未分類', 'body': 'abc'}]})
        seen = {}

        def script(win):
            """選取 ab，執行 Ctrl+B 綁定的程式；再選 c 執行 Ctrl+1；然後儲存。"""
            body = widgets_of(win, tk.Text)[0]
            body.tag_add('sel', '1.0', '1.2')
            seen['bold'] = run_binding(body, '<Control-b>')
            body.tag_remove('sel', '1.0', 'end')
            body.tag_add('sel', '1.2', '1.3')
            seen['heading'] = run_binding(body, '<Control-Key-1>')
            press(win, '確認儲存')

        self.play_user(app, script)
        app.edit_note_record(app.data['notes'][0])
        self.assertEqual((seen['bold'], seen['heading']), ('break', 'break'))
        self.assertEqual(app.data['notes'][0]['blocks'], [{'type': 'text', 'text': 'ab', 'tags': ['bold']},
                                                         {'type': 'text', 'text': 'c', 'tags': ['heading']}])


# ---------------------------------------------------------------------------
# 字體
# ---------------------------------------------------------------------------

class FontSizeTest(TkCase):
    """字體放大一級：清單與一般文字 12pt、筆記內文 13pt，輸入框與對話框用的具名字型也一起放大。"""

    def test_sizes(self):
        """清單、按鈕的樣式與 Tk 的具名字型都是 BASE_SIZE；筆記內文是 BODY_SIZE。"""
        app = self.make_app({})
        style = ttk.Style(app.root)
        self.assertEqual(ro_notes.BASE_SIZE, 12)
        self.assertEqual(ro_notes.BODY_SIZE, 13)
        self.assertIn('12', str(style.lookup('Treeview', 'font')))
        for name in ('TkDefaultFont', 'TkTextFont'):
            font = ro_notes.tkfont.nametofont(name, root=app.root)
            self.assertEqual(int(font.cget('size')), ro_notes.BASE_SIZE)
            self.assertEqual(font.cget('family'), ro_notes.UI_FONT)


class SettingsFileTest(DataCase):
    """data/settings.json 的讀寫。"""

    def test_round_trip_and_bad_content(self):
        """寫得進去就讀得回來；檔案壞了或不是物件時當成沒有設定；寫不進去回傳 False。"""
        self.assertEqual(ro_notes.load_settings(), {})
        self.assertTrue(ro_notes.save_settings({'sort': {'routes': ['目的地', True]}}))
        self.assertEqual(ro_notes.load_settings(), {'sort': {'routes': ['目的地', True]}})
        ro_notes.settings_path().write_text('{broken', encoding='utf-8')
        self.assertEqual(ro_notes.load_settings(), {})
        ro_notes.settings_path().write_text('[1, 2]', encoding='utf-8')
        self.assertEqual(ro_notes.load_settings(), {})
        with mock.patch.object(ro_notes, 'write_bytes_atomic', side_effect=OSError(13, 'denied')):
            self.assertFalse(ro_notes.save_settings({'a': 1}))
        self.assertEqual(self.leftovers(), [])


class RecordsPhotoKeysTest(unittest.TestCase):
    """records 的刪除確認認得 v2.9 的照片鍵。"""

    def test_delete_confirmation_counts_new_and_old_photos(self):
        """新格式（photo_file）與舊格式（photo）的照片都算進「有照片」。"""
        data = {'characters': [{'name': 'a', 'photo_file': 'x'}, {'name': 'b', 'photo': 'y'}, {'name': 'c'}],
                'routes': [], 'accounts': []}
        text = records.describe_delete(data, 'characters', [0, 1, 2])
        self.assertIn('其中 2 隻有照片', text)


if __name__ == '__main__':
    unittest.main()
