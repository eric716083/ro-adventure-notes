# -*- coding: utf-8 -*-
"""v2.8 步驟 3 的測試：角色照片（規格第 11 節）、其他清單的批量操作（規格第 10 節）、
冒險總覽的縮圖與滾輪、角色資料頁（D-24）。

全部在隱藏的視窗上執行：對話框換成假的、剪貼簿不碰（讀剪貼簿的函式換成假的）、不等待任何人操作，
資料只放在暫存資料夾。需要「使用者操作表單」的地方用 ro_support 的 play_user 以劇本代替。
"""
import sys
from pathlib import Path
import ast
import base64
import copy
import io
import itertools
import json
import tempfile
import tkinter as tk
import types
import unittest
from tkinter import ttk
from unittest import mock

from PIL import Image

# 不論用哪一種方式執行測試，都找得到同資料夾的 ro_support。
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ro_support import (DataCase, TkCase, FakeEditor, HiddenToplevel, by_row, descendants, press, set_text,
                        shown_messages, widgets_of)
from test_app_edits import sample_data
import images
import records
import ro_notes

THIS_FILE = Path(__file__).resolve()
PAGE_TITLE = '角色資料 ·'
FORM_TITLE = '角色資料｜職業選擇'
BULK_TITLE = '批量新增航點'
_PHOTOS = {}


def has_chinese(text):
    """判斷一段文字裡有沒有中文字。"""
    return any('一' <= char <= '鿿' for char in text or '')


def picture(size=(1600, 900), color='teal'):
    """產生一張單色的測試圖片（PIL.Image）。"""
    return Image.new('RGB', size, color)


def picture_bytes(size=(640, 480), color='olive', fmt='PNG'):
    """產生一張測試圖片的檔案內容（位元組）。"""
    buffer = io.BytesIO()
    picture(size, color).save(buffer, format=fmt)
    return buffer.getvalue()


def real_photo(color='teal'):
    """回傳一組真正讀得到的照片欄位 {'photo_file', 'photo_thumb_file'}（v2.9：圖片檔名）。

    縮圖的運算每種顏色只做一次；圖片檔每次都存進「目前這個測試」的暫存資料夾（data/images），
    所以每個測試都看得到自己的圖片檔，也不會碰到別的測試或專案真正的 data。
    """
    if color not in _PHOTOS:
        _PHOTOS[color] = images.make_photo_bytes(picture((1600, 900), color))
    made = _PHOTOS[color]
    return {'photo_file': ro_notes.store_image_bytes(made['photo']),
            'photo_thumb_file': ro_notes.store_image_bytes(made['photo_thumb'])}


def decoded(ref):
    """讀出照片的參照（v2.9 的圖片檔名，或舊格式的 base64）所指的圖片，回傳 PIL.Image。"""
    return images.decode_bytes(ro_notes.picture_bytes(ref))


def photo_data():
    """測試資料：劍士甲的照片是解不開的假資料、貓貓01 有真正的照片、貓貓02 沒有照片。"""
    data = sample_data()
    data['characters'][1].update(real_photo())
    return data


def same_text(text):
    """回傳內容相同、但不是同一個物件的字串（用來確認快取是比內容，不是比物件）。"""
    clone = ''.join(list(text))
    assert clone == text and clone is not text
    return clone


def wheel(delta):
    """做一個假的滑鼠滾輪事件。"""
    return types.SimpleNamespace(delta=delta)


def fire(widget, sequence, **options):
    """對隱藏視窗裡的元件真的送出一個滑鼠事件（由 Tk 分派給綁定的處理函式）。

    元件所在的視窗從頭到尾都是隱藏的；Tk 要先替元件建立底層的視窗物件（winfo_id）才會分派事件，
    這不會讓任何東西顯示出來。鍵盤事件需要輸入焦點，測試不搶焦點，所以不從這裡送。
    """
    widget.winfo_id()
    widget.event_generate(sequence, **options)


def forbidden_clipboard(*args, **options):
    """測試不可以碰使用者的剪貼簿：Tk 的剪貼簿函式一被呼叫就讓測試失敗。"""
    raise AssertionError('測試不可以讀寫真正的剪貼簿')


def protect_clipboard(case):
    """把 Tk 讀寫剪貼簿的函式換成「一呼叫就失敗」，測試結束時還原（程式改壞了也不會動到使用者的剪貼簿）。"""
    for name in ('clipboard_get', 'clipboard_clear', 'clipboard_append'):
        patcher = mock.patch.object(tk.Misc, name, forbidden_clipboard)
        patcher.start()
        case.addCleanup(patcher.stop)


def label_texts(window):
    """回傳視窗裡所有標籤（tk.Label 與 ttk.Label）上直接設定的文字。"""
    return [str(widget.cget('text')) for widget in descendants(window)
            if isinstance(widget, (tk.Label, ttk.Label))]


def button_labels(window):
    """回傳視窗裡所有按鈕上的文字。"""
    return [str(widget.cget('text')) for widget in descendants(window)
            if isinstance(widget, (tk.Button, ttk.Button))]


def canvases(window):
    """回傳視窗裡所有的 Canvas（照片框）。"""
    return [widget for widget in descendants(window) if isinstance(widget, tk.Canvas)]


# ---- v2.4 的單筆刪除（照 releases/v2.4-portable 的原始碼寫的對照版，測試用） ----

def v24_delete_account(data, index):
    """v2.4 delete_account（271-274 行）：角色保留但清除帳號連結，航空帳號是它時清空。"""
    account = data['accounts'][index]
    for character in data['characters']:
        if character.get('account') == account['name']:
            character['account'] = ''
    if data['airline_account'] == account['name']:
        data['airline_account'] = ''
    del data['accounts'][index]


def v24_delete_character(data, index):
    """v2.4 delete_character（359-361 行）：只刪角色本身，航點保留。"""
    del data['characters'][index]


def v24_delete_route(data, index):
    """v2.4 delete_route（855-858 行）：只刪那個航點。"""
    del data['routes'][index]


def v24_delete_library(data, item):
    """v2.4 delete_note／delete_table（593-596、637-640 行）：只刪那一篇筆記或那一張表格。"""
    kind, index = item
    del data[kind][index]


def v24_repeat(data, single_delete, chosen):
    """模擬使用者在 v2.4 一筆一筆刪除：從後面的開始刪，前面的位置才不會跑掉。回傳刪完的資料（複本）。"""
    result = copy.deepcopy(data)
    for item in sorted(chosen, reverse=True):
        single_delete(result, item)
    return result


def subsets(items):
    """回傳 items 所有非空的子集合（每個都是清單）。"""
    found = []
    for size in range(1, len(items) + 1):
        found.extend(list(group) for group in itertools.combinations(items, size))
    return found


class AppCase(TkCase):
    """共用：用含照片的假資料建立 App。"""

    def setUp(self):
        """建立 App（並禁止碰真正的剪貼簿）。"""
        super().setUp()
        protect_clipboard(self)
        self.app = self.make_app(photo_data())
        self.data = self.app.data

    def on_disk(self):
        """回傳目前資料檔裡的資料。"""
        return self.read_file(ro_notes.VAULT)

    def write_picture(self, name='pic.png', size=(2000, 1000), color='navy'):
        """在暫存資料夾寫一個圖片檔，回傳路徑。"""
        path = self.base / name
        path.write_bytes(picture_bytes(size, color))
        return path

    def fake_clipboard(self, content):
        """把「讀取剪貼簿圖片」換成回傳 content 的假函式（測試絕不碰真正的剪貼簿）。"""
        patcher = mock.patch.object(ro_notes.ImageGrab, 'grabclipboard', lambda: content)
        patcher.start()
        self.addCleanup(patcher.stop)

    def open_page(self, index):
        """直接建立某隻角色的資料頁（不等待），測試結束時自動關閉。"""
        page = ro_notes.CharacterPage(self.app, self.data['characters'][index])
        self.addCleanup(page.close)
        return page


# ---------------------------------------------------------------------------
# 不需要視窗的部分
# ---------------------------------------------------------------------------

class PhotoHelpersTest(DataCase):
    """照片欄位的小函式（不含畫面）。"""

    def test_make_photo_fields_from_an_image_a_file_and_bytes(self):
        """PIL 圖片、位元組與檔案路徑都可以；結果是兩個 JPEG：大圖長邊不超過 1280、縮圖不超過 320。"""
        raw = picture_bytes((2000, 1000))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'a.png'
            path.write_bytes(raw)
            for source in (picture((2000, 1000)), raw, str(path), path):
                with self.subTest(source=type(source).__name__):
                    fields = ro_notes.make_photo_fields(source)
                    self.assertEqual(sorted(fields), ['photo_file', 'photo_thumb_file'])
                    self.assertEqual(decoded(fields['photo_file']).size, (1280, 640))
                    self.assertEqual(decoded(fields['photo_thumb_file']).size, (320, 160))
                    for value in fields.values():
                        self.assertEqual(ro_notes.picture_bytes(value)[:3], b'\xff\xd8\xff')

    def test_small_pictures_are_not_enlarged(self):
        """比上限小的圖不放大。"""
        fields = ro_notes.make_photo_fields(picture((200, 100)))
        self.assertEqual(decoded(fields['photo_file']).size, (200, 100))
        self.assertEqual(decoded(fields['photo_thumb_file']).size, (200, 100))

    def test_bad_sources_raise_value_error_with_a_chinese_message(self):
        """不是圖片、檔案不存在、像素數超過上限：都丟 ValueError，訊息是中文。"""
        huge = Image.new('1', (8000, 5001))
        for source in (b'not a picture', 'Z:/no/such/file.png', huge):
            with self.subTest(source=type(source).__name__):
                with self.assertRaises(ValueError) as caught:
                    ro_notes.make_photo_fields(source)
                self.assertTrue(has_chinese(str(caught.exception)))
        with self.assertRaises(images.ImageTooLarge) as caught:
            ro_notes.make_photo_fields(huge)
        self.assertIn('解析度過高', str(caught.exception))

    def test_apply_photo_changes_only_the_photo_keys(self):
        """把選好的圖片套用到角色 dict：只多了照片的兩個鍵，其他鍵不動，回傳同一個 dict。"""
        character = {'name': '甲', 'job': '騎士', 'tags': ['主力']}
        self.assertIs(ro_notes.apply_photo(character, picture((900, 600), 'red')), character)
        self.assertEqual(sorted(character), ['job', 'name', 'photo_file', 'photo_thumb_file', 'tags'])
        self.assertEqual(decoded(character['photo_file']).size, (900, 600))
        self.assertEqual(decoded(character['photo_thumb_file']).size, (320, 213))
        self.assertEqual(character['tags'], ['主力'])

    def test_apply_photo_replaces_an_existing_photo(self):
        """已經有照片時換成新的；兩個鍵一起換。"""
        character = {'name': '甲', **real_photo('teal')}
        before = dict(character)
        ro_notes.apply_photo(character, picture((500, 500), 'red'))
        self.assertNotEqual(character['photo_file'], before['photo_file'])
        self.assertNotEqual(character['photo_thumb_file'], before['photo_thumb_file'])
        self.assertEqual(decoded(character['photo_file']).size, (500, 500))

    def test_apply_photo_leaves_the_character_alone_on_error(self):
        """圖片有問題：丟 ValueError，角色資料完全不變。"""
        character = {'name': '甲', **real_photo()}
        before = copy.deepcopy(character)
        with self.assertRaises(ValueError):
            ro_notes.apply_photo(character, b'broken')
        self.assertEqual(character, before)

    def test_remove_photo(self):
        """移除照片：兩個鍵都拿掉、其他鍵不動；本來就沒有照片時回傳 False。"""
        character = {'name': '甲', 'memo': 'x', **real_photo()}
        self.assertTrue(ro_notes.remove_photo(character))
        self.assertEqual(character, {'name': '甲', 'memo': 'x'})
        self.assertFalse(ro_notes.remove_photo(character))
        only_thumb = {'name': '乙', 'photo_thumb': 'abc'}
        self.assertTrue(ro_notes.remove_photo(only_thumb))
        self.assertEqual(only_thumb, {'name': '乙'})

    def test_stored_photo(self):
        """預設先拿大圖，prefer_thumb 時先拿縮圖；沒有照片、不是字串或不是 dict 時回傳空字串。"""
        character = {'photo': 'BIG', 'photo_thumb': 'SMALL'}
        self.assertEqual(ro_notes.stored_photo(character), 'BIG')
        self.assertEqual(ro_notes.stored_photo(character, prefer_thumb=True), 'SMALL')
        self.assertEqual(ro_notes.stored_photo({'photo': 'BIG'}, prefer_thumb=True), 'BIG')
        self.assertEqual(ro_notes.stored_photo({'photo_thumb': 'SMALL'}), 'SMALL')
        for nothing in ({}, {'photo': ''}, {'photo': None}, {'photo': ['x']}, None, 'text'):
            self.assertEqual(ro_notes.stored_photo(nothing), '')

    def test_viewer_box_leaves_room_and_has_a_minimum(self):
        """放大檢視的範圍是螢幕扣掉邊框與工作列；螢幕很小時也至少 320×240。"""
        margin_w, margin_h = ro_notes.VIEWER_MARGIN
        self.assertEqual(ro_notes.viewer_box((1920, 1080)), (1920 - margin_w, 1080 - margin_h))
        self.assertEqual(ro_notes.viewer_box((200, 100)), ro_notes.VIEWER_MIN_BOX)

    def test_wheel_steps(self):
        """滾輪往下（delta 是負的）是正的格數、往上是負的；觸控板的小數字至少算一格；0 或怪值是 0。"""
        self.assertEqual(ro_notes.wheel_steps(-120), 1)
        self.assertEqual(ro_notes.wheel_steps(120), -1)
        self.assertEqual(ro_notes.wheel_steps(-360), 3)
        self.assertEqual(ro_notes.wheel_steps(240), -2)
        self.assertEqual(ro_notes.wheel_steps(-30), 1)
        self.assertEqual(ro_notes.wheel_steps(30), -1)
        self.assertEqual(ro_notes.wheel_steps(0), 0)
        self.assertEqual(ro_notes.wheel_steps(None), 0)
        self.assertEqual(ro_notes.wheel_steps('x'), 0)

    def test_character_rows_list_every_form_field(self):
        """角色資料頁的內容包含表單上的所有欄位（含性別、職業階段、備註），順序與表單相同。"""
        character = sample_data()['characters'][0]
        character['memo'] = '主力坦'
        rows = ro_notes.character_rows(character)
        self.assertEqual([key for key, _label, _text in rows],
                         ['name', 'gender', 'job_group', 'job', 'base', 'joblv', 'server', 'account', 'memo'])
        self.assertEqual([label for _key, label, _text in rows],
                         ['角色名稱', '角色性別', '職業階段', '職業名稱', 'Base 等級', 'Job 等級', '伺服器', '所屬帳號', '備註'])
        self.assertEqual([text for _key, _label, text in rows],
                         ['劍士甲', '男性', '二轉', '騎士', '99', '50', '查爾斯', '主帳號', '主力坦'])

    def test_character_rows_for_old_or_sparse_data(self):
        """v2.4 的舊資料沒有性別與職業階段：性別顯示未指定、階段從職業推算；空的欄位顯示「—」。"""
        rows = dict((key, text) for key, _label, text in ro_notes.character_rows({'name': '舊角色', 'job': '騎士'}))
        self.assertEqual(rows['gender'], '未指定')
        self.assertEqual(rows['job_group'], '二轉')
        self.assertEqual(rows['account'], '（未指定）')
        self.assertEqual(rows['memo'], '—')
        self.assertEqual(rows['base'], '—')
        empty = dict((key, text) for key, _label, text in ro_notes.character_rows({}))
        self.assertEqual(empty['name'], '—')
        self.assertEqual(empty['job_group'], '—')
        custom = dict((key, text) for key, _label, text in ro_notes.character_rows({'job': '流浪劍客'}))
        self.assertEqual(custom['job_group'], '自訂')
        numbers = dict((key, text) for key, _label, text in ro_notes.character_rows({'name': 'n', 'base': 99}))
        self.assertEqual(numbers['base'], '99')


class PhotoChoiceTest(DataCase):
    """角色表單裡照片的狀態（PhotoChoice，不含畫面）。"""

    def test_untouched_choice_adds_nothing_to_the_form(self):
        """沒動照片：表單結果不帶任何照片的鍵（合併更新時原本的照片原樣保留）。"""
        photo = real_photo()
        choice = ro_notes.PhotoChoice({'name': '甲', **photo})
        self.assertEqual(choice.action, ro_notes.PhotoChoice.KEEP)
        self.assertEqual(choice.form_fields(), {})
        self.assertEqual(choice.preview_data(), photo['photo_thumb_file'])
        self.assertIn('更換', choice.describe())
        for nobody in (None, {}, {'name': '乙'}):
            empty = ro_notes.PhotoChoice(nobody)
            self.assertEqual(empty.form_fields(), {})
            self.assertEqual(empty.preview_data(), '')
            self.assertTrue(has_chinese(empty.describe()))

    def test_choose_sets_both_keys(self):
        """選了新照片：表單結果帶 photo 與 photo_thumb，預覽用新的縮圖。"""
        choice = ro_notes.PhotoChoice({'name': '甲', **real_photo('teal')})
        choice.choose(picture((800, 400), 'red'))
        fields = choice.form_fields()
        self.assertEqual(sorted(fields), ['photo_file', 'photo_thumb_file'])
        self.assertEqual(decoded(fields['photo_file']).size, (800, 400))
        self.assertEqual(choice.preview_data(), fields['photo_thumb_file'])
        self.assertNotEqual(fields['photo_file'], real_photo('teal')['photo_file'])
        self.assertIn('儲存', choice.describe())
        fields['photo_file'] = 'changed'
        self.assertNotEqual(choice.form_fields()['photo_file'], 'changed')

    def test_remove_marks_both_keys_for_deletion(self):
        """移除照片：表單結果的兩個鍵都是 None，預覽變成沒有照片。"""
        choice = ro_notes.PhotoChoice({'name': '甲', **real_photo()})
        choice.remove()
        self.assertEqual(choice.form_fields(), {key: None for key in ro_notes.PHOTO_KEYS})
        self.assertEqual(choice.preview_data(), '')
        self.assertIn('移除', choice.describe())

    def test_remove_without_a_photo_is_a_no_op(self):
        """本來就沒有照片時按移除：等於什麼都沒做；剛選的新照片也會被丟掉。"""
        choice = ro_notes.PhotoChoice({'name': '甲'})
        choice.remove()
        self.assertEqual(choice.form_fields(), {})
        choice.choose(picture((300, 300)))
        choice.remove()
        self.assertEqual(choice.form_fields(), {})
        self.assertEqual(choice.preview_data(), '')

    def test_choose_after_remove_and_remove_after_choose(self):
        """移除之後又選新照片：以新照片為準；選了新照片又移除（原本有照片）：是移除。"""
        choice = ro_notes.PhotoChoice({'name': '甲', **real_photo()})
        choice.remove()
        choice.choose(picture((300, 200)))
        self.assertEqual(sorted(choice.form_fields()), ['photo_file', 'photo_thumb_file'])
        self.assertIsNotNone(choice.form_fields()['photo_file'])
        choice.remove()
        self.assertEqual(choice.form_fields(), {key: None for key in ro_notes.PHOTO_KEYS})

    def test_failed_choose_keeps_the_previous_state(self):
        """選到壞掉的圖片：丟 ValueError，原本的狀態不變。"""
        photo = real_photo()
        choice = ro_notes.PhotoChoice({'name': '甲', **photo})
        with self.assertRaises(ValueError):
            choice.choose(b'broken')
        self.assertEqual(choice.form_fields(), {})
        self.assertEqual(choice.preview_data(), photo['photo_thumb_file'])
        choice.choose(picture((300, 200)))
        chosen = choice.form_fields()
        with self.assertRaises(ValueError):
            choice.choose(b'broken again')
        self.assertEqual(choice.form_fields(), chosen)

    def test_original_character_is_never_modified(self):
        """PhotoChoice 只是記下狀態，不會動到傳進來的角色資料。"""
        character = {'name': '甲', **real_photo()}
        before = copy.deepcopy(character)
        choice = ro_notes.PhotoChoice(character)
        choice.choose(picture((300, 200)))
        choice.remove()
        self.assertEqual(character, before)


# ---------------------------------------------------------------------------
# 角色照片：存檔、表單
# ---------------------------------------------------------------------------

class PhotoStorageTest(AppCase):
    """照片在編輯、移除、刪除角色時的去留（規格第 11 節最後一點）。"""

    def test_photo_survives_editing_other_fields(self):
        """修改角色的其他欄位（表單結果沒有照片的鍵）：照片與縮圖一個字都沒變，記憶體與資料檔都是。"""
        photo = real_photo()
        character = self.data['characters'][1]
        fields = {'name': '貓貓01', 'gender': '女性', 'job_group': '進階二轉', 'job': '神官', 'base': '99',
                  'joblv': '70', 'server': '查爾斯', 'account': '航空帳號', 'memo': '轉職了'}
        self.assertIsNone(self.app.apply_character(fields, 1))
        self.assertIs(self.data['characters'][1], character)
        self.assertEqual(character['job'], '神官')
        self.assertEqual(character['photo_file'], photo['photo_file'])
        self.assertEqual(character['photo_thumb_file'], photo['photo_thumb_file'])
        stored = self.on_disk()['characters'][1]
        self.assertEqual(stored['photo_file'], photo['photo_file'])
        self.assertEqual(stored['photo_thumb_file'], photo['photo_thumb_file'])
        self.assertEqual(stored, character)

    def test_photo_survives_a_rename_and_keeps_routes_linked(self):
        """改名也是合併更新：照片還在，航點跟著改名。"""
        photo = real_photo()
        fields = dict(self.data['characters'][1], name='貓貓王')
        del fields['photo_file'], fields['photo_thumb_file']
        self.assertIsNone(self.app.apply_character(fields, 1))
        self.assertEqual(self.data['characters'][1]['photo_file'], photo['photo_file'])
        self.assertEqual(self.data['routes'][0]['pilot'], '貓貓王')

    def test_new_photo_fields_replace_the_old_ones(self):
        """表單結果帶了新照片：兩個鍵換成新的，其他不在表單上的鍵保留。"""
        new = real_photo('maroon')
        self.data['characters'][1]['tags'] = ['飛行']
        fields = dict(self.data['characters'][1], **new)
        self.assertIsNone(self.app.apply_character(fields, 1))
        character = self.data['characters'][1]
        self.assertEqual((character['photo_file'], character['photo_thumb_file']), (new['photo_file'], new['photo_thumb_file']))
        self.assertEqual(character['tags'], ['飛行'])
        self.assertEqual(self.on_disk()['characters'][1], character)

    def test_none_photo_fields_remove_both_keys(self):
        """表單結果的照片是 None（移除照片）：兩個鍵都刪掉，不會留下 null；其他鍵保留。"""
        self.data['characters'][1]['tags'] = ['飛行']
        fields = {'name': '貓貓01', 'job': '祭司', 'account': '航空帳號', 'photo_file': None, 'photo_thumb_file': None}
        self.assertIsNone(self.app.apply_character(fields, 1))
        character = self.data['characters'][1]
        self.assertNotIn('photo_file', character)
        self.assertNotIn('photo_thumb_file', character)
        self.assertEqual(character['tags'], ['飛行'])
        stored = self.on_disk()['characters'][1]
        self.assertNotIn('photo_file', stored)
        self.assertNotIn('photo_thumb_file', stored)
        self.assertNotIn('null', json.dumps(stored))

    def test_empty_photo_also_removes_the_thumbnail(self):
        """只給空的 photo：縮圖也一起移除（沒有大圖就不留縮圖）。"""
        fields = {'name': '貓貓01', 'job': '祭司', 'account': '航空帳號', 'photo': ''}
        self.assertIsNone(self.app.apply_character(fields, 1))
        self.assertNotIn('photo_file', self.data['characters'][1])
        self.assertNotIn('photo_thumb_file', self.data['characters'][1])

    def test_new_character_without_a_photo_gets_no_photo_keys(self):
        """新增角色時沒有照片（或表單給的是 None）：資料裡完全沒有照片的鍵，和 v2.4 的角色長得一樣。"""
        plain = {'name': '新角色', 'gender': '未指定', 'job_group': '初心者', 'job': '初心者', 'base': '',
                 'joblv': '', 'server': '查爾斯', 'account': '', 'memo': ''}
        self.assertIsNone(self.app.apply_character(dict(plain)))
        self.assertEqual(self.data['characters'][-1], plain)
        self.assertIsNone(self.app.apply_character(dict(plain, name='新角色2', photo_file=None, photo_thumb_file=None)))
        self.assertEqual(self.data['characters'][-1], dict(plain, name='新角色2'))
        self.assertEqual(self.on_disk()['characters'][-1], dict(plain, name='新角色2'))

    def test_new_character_with_a_photo(self):
        """新增角色時帶了照片：兩個鍵都存進資料檔。"""
        photo = real_photo('maroon')
        fields = {'name': '新角色', 'job': '初心者', 'account': '', **photo}
        self.assertIsNone(self.app.apply_character(fields))
        self.assertEqual(self.on_disk()['characters'][-1], fields)

    def test_invalid_form_does_not_touch_the_photo(self):
        """表單檢查沒過（名稱空白）：就算帶了「移除照片」，照片也不會被動到。"""
        photo = real_photo()
        before = ro_notes.VAULT.read_bytes()
        error = self.app.apply_character({'name': '', 'job': '祭司', 'photo_file': None, 'photo_thumb_file': None}, 1)
        self.assertIn('角色名稱', error)
        self.assertEqual(self.data['characters'][1]['photo_file'], photo['photo_file'])
        self.assertEqual(ro_notes.VAULT.read_bytes(), before)

    def test_deleting_a_character_removes_its_photo_with_it(self):
        """刪除角色：照片跟著角色一起消失（記憶體與資料檔裡都找不到那份資料），航點保留。"""
        photo = real_photo()
        self.assertIn(photo['photo_file'], json.dumps(self.on_disk()))
        self.app.chars_tree.selection_set('1')
        self.app.delete_character()
        self.assertEqual([c['name'] for c in self.data['characters']], ['劍士甲', '貓貓02'])
        for text in (json.dumps(self.data), json.dumps(self.on_disk())):
            self.assertNotIn(photo['photo_file'], text)
            self.assertNotIn(photo['photo_thumb_file'], text)
        self.assertEqual(len(self.data['routes']), 3)
        question = self.dialogs.texts('askyesno')[0]
        self.assertIn('1 隻角色', question)
        self.assertIn('照片會一併刪除', question)
        self.assertEqual(self.app._thumb_cache.get(photo['photo_thumb_file']), None)
        self.assertNotIn(photo['photo_thumb_file'], self.app._thumb_cache)

    def test_v24_characters_without_photo_keys_are_left_alone(self):
        """v2.4 的角色沒有照片的鍵：畫面照常運作，重新整理不會幫它加上任何鍵。"""
        before = copy.deepcopy(self.data['characters'][2])
        self.assertNotIn('photo_file', before)
        self.app.refresh_all()
        self.app.refresh_dashboard()
        page = self.open_page(2)
        self.assertEqual(page.photo_box.kind, 'placeholder')
        self.assertEqual(self.data['characters'][2], before)
        self.assertEqual(self.on_disk()['characters'][2], before)


class CharacterFormPhotoTest(AppCase):
    """真正的角色表單裡的照片區（視窗隱藏，由劇本代替使用者）。"""

    def edit(self, index, script):
        """用劇本操作第 index 隻角色的編輯表單。"""
        self.play_user(self.app, script)
        self.app.chars_tree.selection_set(str(index))
        self.app.edit_character()

    def test_form_has_a_photo_area_with_three_buttons(self):
        """表單有照片預覽與「選擇圖片／貼上截圖／移除照片」三個按鈕；原本的欄位位置不變。"""
        seen = {}

        def script(win):
            """記下表單上有什麼，然後取消。"""
            seen['buttons'] = button_labels(win)
            seen['canvases'] = [(int(c.cget('width')), int(c.cget('height'))) for c in canvases(win)]
            seen['photo'] = [bool(c.find_withtag('photo')) for c in canvases(win)]
            seen['entries'] = sorted(by_row(widgets_of(win, ttk.Entry)))
            seen['combos'] = sorted(by_row(widgets_of(win, ttk.Combobox)))
            seen['labels'] = label_texts(win)
            seen['messages'] = shown_messages(win)
            press(win, '取消')

        self.edit(1, script)
        for label in ('選擇圖片', '貼上截圖', '移除照片', '取消', '儲存'):
            self.assertEqual(seen['buttons'].count(label), 1, label)
        side = ro_notes.FORM_PREVIEW_SIDE
        self.assertEqual(seen['canvases'], [(side, side)])
        self.assertEqual(seen['photo'], [True])
        self.assertEqual(seen['entries'], [0, 5, 6, 7, 9])
        self.assertEqual(seen['combos'], [1, 2, 3, 8])
        self.assertIn('角色照片', seen['labels'])
        self.assertEqual(seen['messages'], [])
        self.assertEqual(self.dialogs.calls, [])

    def test_placeholder_is_shown_when_there_is_no_photo_or_it_is_broken(self):
        """沒有照片、或照片資料解不開：預覽畫佔位圖樣並寫明狀況；原本的資料不會被動到。"""
        seen = {}

        def script(win):
            """記下預覽的狀態，直接儲存（不改任何東西）。"""
            canvas = canvases(win)[0]
            seen.setdefault('photo', []).append(bool(canvas.find_withtag('photo')))
            seen.setdefault('placeholder', []).append(bool(canvas.find_withtag('placeholder')))
            seen.setdefault('caption', []).append(
                [canvas.itemcget(item, 'text') for item in canvas.find_withtag('caption')])
            press(win, '儲存')

        before = copy.deepcopy(self.data['characters'])
        self.edit(2, script)
        self.edit(0, script)
        self.assertEqual(seen['photo'], [False, False])
        self.assertEqual(seen['placeholder'], [True, True])
        self.assertEqual(seen['caption'], [['尚未設定照片'], ['照片無法顯示']])
        self.assertEqual(self.data['characters'], before)
        self.assertEqual(self.data['characters'][0]['photo'], 'UEhPVE8=')
        self.assertEqual(self.dialogs.calls, [])

    def test_editing_other_fields_in_the_real_form_keeps_the_photo(self):
        """用真正的表單只改備註：照片與縮圖完全相同，其他不在表單上的鍵也還在。"""
        photo = real_photo()
        self.data['characters'][1]['tags'] = ['飛行']

        def script(win):
            """只改備註就儲存。"""
            set_text(by_row(widgets_of(win, ttk.Entry))[9], '改了備註')
            press(win, '儲存')

        self.edit(1, script)
        character = self.data['characters'][1]
        self.assertEqual(character['memo'], '改了備註')
        self.assertEqual(character['photo_file'], photo['photo_file'])
        self.assertEqual(character['photo_thumb_file'], photo['photo_thumb_file'])
        self.assertEqual(character['tags'], ['飛行'])
        self.assertEqual(self.on_disk()['characters'][1], character)

    def test_choose_a_picture_file(self):
        """「選擇圖片」：選到的檔案經過縮小後存成照片與縮圖；預覽換成新照片；其他鍵保留。"""
        path = self.write_picture(size=(2600, 1300))
        self.dialogs.open_path = str(path)
        old = real_photo()
        self.data['characters'][1]['tags'] = ['飛行']
        seen = {}

        def script(win):
            """按「選擇圖片」，確認預覽與說明，然後儲存。"""
            press(win, '選擇圖片')
            seen['photo'] = bool(canvases(win)[0].find_withtag('photo'))
            seen['labels'] = label_texts(win)
            seen['unsaved'] = copy.deepcopy(self.data['characters'][1])
            press(win, '儲存')

        self.edit(1, script)
        character = self.data['characters'][1]
        self.assertTrue(seen['photo'])
        self.assertTrue(any('已選擇新照片' in text for text in seen['labels']))
        self.assertEqual(seen['unsaved']['photo_file'], old['photo_file'])
        self.assertNotEqual(character['photo_file'], old['photo_file'])
        self.assertEqual(decoded(character['photo_file']).size, (1280, 640))
        self.assertEqual(decoded(character['photo_thumb_file']).size, (320, 160))
        self.assertEqual(ro_notes.picture_bytes(character['photo_file'])[:3], b'\xff\xd8\xff')
        self.assertEqual(character['tags'], ['飛行'])
        self.assertEqual(self.on_disk()['characters'][1], character)
        self.assertEqual(self.dialogs.kinds(), ['askopenfilename'])
        self.assertTrue(path.exists())

    def test_cancelled_file_dialog_changes_nothing(self):
        """「選擇圖片」但在選檔視窗按取消：照片不變。"""
        photo = real_photo()

        def script(win):
            """按「選擇圖片」（選檔視窗回傳空的），然後儲存。"""
            press(win, '選擇圖片')
            press(win, '儲存')

        self.edit(1, script)
        self.assertEqual(self.data['characters'][1]['photo_file'], photo['photo_file'])

    def test_unreadable_file_shows_a_clear_message(self):
        """選到的檔案不是圖片：顯示「圖片錯誤」與原因，表單不關、原本的照片不變。"""
        junk = self.base / 'junk.png'
        junk.write_text('這不是圖片', encoding='utf-8')
        self.dialogs.open_path = str(junk)
        photo = real_photo()
        seen = {}

        def script(win):
            """試著選壞掉的檔案，確認表單還在，然後儲存。"""
            press(win, '選擇圖片')
            seen['open'] = bool(win.winfo_exists())
            seen['photo'] = bool(canvases(win)[0].find_withtag('photo'))
            press(win, '儲存')

        self.edit(1, script)
        self.assertTrue(seen['open'])
        self.assertTrue(seen['photo'])
        self.assertEqual(self.dialogs.kinds(), ['askopenfilename', 'showerror'])
        message = self.dialogs.texts('showerror')[0]
        self.assertIn('圖片錯誤', message)
        self.assertIn('無法使用這張圖片', message)
        self.assertIn('無法辨識的圖片格式', message)
        self.assertEqual(self.data['characters'][1]['photo_file'], photo['photo_file'])
        self.assertEqual(self.data['characters'][1]['photo_thumb_file'], photo['photo_thumb_file'])

    def test_oversized_file_shows_a_clear_message(self):
        """選到的圖片像素數超過上限：訊息說明解析度過高與上限，照片不變。"""
        huge = self.base / 'huge.png'
        Image.new('1', (8000, 5001)).save(huge, format='PNG')
        self.dialogs.open_path = str(huge)

        def script(win):
            """試著選太大的圖片，然後取消。"""
            press(win, '選擇圖片')
            press(win, '取消')

        before = copy.deepcopy(self.data)
        self.edit(2, script)
        message = self.dialogs.texts('showerror')[0]
        self.assertIn('解析度過高', message)
        self.assertIn('8000×5001', message)
        self.assertIn('4,000 萬像素', message)
        self.assertEqual(self.data, before)

    def test_paste_a_screenshot_from_the_clipboard(self):
        """「貼上截圖」：剪貼簿裡的圖片（含透明）經過縮小後存成照片。"""
        self.fake_clipboard(Image.new('RGBA', (1920, 1080), (10, 200, 30, 128)))

        def script(win):
            """按「貼上截圖」然後儲存。"""
            press(win, '貼上截圖')
            press(win, '儲存')

        self.edit(2, script)
        character = self.data['characters'][2]
        self.assertEqual(decoded(character['photo_file']).size, (1280, 720))
        self.assertEqual(decoded(character['photo_file']).mode, 'RGB')
        self.assertEqual(decoded(character['photo_thumb_file']).size, (320, 180))
        self.assertEqual(self.on_disk()['characters'][2], character)
        self.assertEqual(self.dialogs.calls, [])

    def test_paste_a_copied_picture_file(self):
        """剪貼簿裡是「複製的檔案」：用第一個檔案當照片。"""
        path = self.write_picture('copied.png', size=(400, 300))
        self.fake_clipboard([str(path)])

        def script(win):
            """按「貼上截圖」然後儲存。"""
            press(win, '貼上截圖')
            press(win, '儲存')

        self.edit(2, script)
        self.assertEqual(decoded(self.data['characters'][2]['photo_file']).size, (400, 300))

    def test_clipboard_without_an_image_shows_a_hint(self):
        """剪貼簿裡沒有圖片（文字、空的、或讀取失敗）：提示「剪貼簿裡沒有圖片」，照片不變。"""
        photo = real_photo()

        def failing():
            """模擬讀取剪貼簿時出錯。"""
            raise OSError('clipboard busy')

        def script(win):
            """按「貼上截圖」然後儲存。"""
            press(win, '貼上截圖')
            press(win, '儲存')

        for content in (None, '只是文字', [], failing):
            with self.subTest(content=repr(content)):
                self.dialogs.calls.clear()
                if callable(content):
                    patcher = mock.patch.object(ro_notes.ImageGrab, 'grabclipboard', content)
                    patcher.start()
                    self.addCleanup(patcher.stop)
                else:
                    self.fake_clipboard(content)
                self.edit(1, script)
                self.assertEqual(self.dialogs.kinds(), ['showinfo'])
                self.assertIn('剪貼簿裡沒有圖片', self.dialogs.all_text())
                self.assertEqual(self.data['characters'][1]['photo_file'], photo['photo_file'])

    def test_clipboard_file_that_is_not_a_picture_shows_an_error(self):
        """剪貼簿裡複製的檔案不是圖片：顯示「圖片錯誤」，照片不變。"""
        junk = self.base / 'notes.txt'
        junk.write_text('文字檔', encoding='utf-8')
        self.fake_clipboard([str(junk)])

        def script(win):
            """按「貼上截圖」然後取消。"""
            press(win, '貼上截圖')
            press(win, '取消')

        before = copy.deepcopy(self.data)
        self.edit(1, script)
        self.assertEqual(self.dialogs.kinds(), ['showerror'])
        self.assertIn('圖片錯誤', self.dialogs.all_text())
        self.assertEqual(self.data, before)

    def test_remove_photo_button(self):
        """「移除照片」：預覽變成佔位圖樣；按儲存後照片與縮圖都從資料裡移除，其他鍵保留。"""
        self.data['characters'][1]['tags'] = ['飛行']
        seen = {}

        def script(win):
            """按「移除照片」，確認預覽與說明，然後儲存。"""
            press(win, '移除照片')
            canvas = canvases(win)[0]
            seen['photo'] = bool(canvas.find_withtag('photo'))
            seen['placeholder'] = bool(canvas.find_withtag('placeholder'))
            seen['labels'] = label_texts(win)
            seen['still_there'] = 'photo_file' in self.data['characters'][1]
            press(win, '儲存')

        self.edit(1, script)
        character = self.data['characters'][1]
        self.assertFalse(seen['photo'])
        self.assertTrue(seen['placeholder'])
        self.assertTrue(any('移除' in text and '儲存' in text for text in seen['labels']))
        self.assertTrue(seen['still_there'])
        self.assertNotIn('photo_file', character)
        self.assertNotIn('photo_thumb_file', character)
        self.assertEqual(character['tags'], ['飛行'])
        self.assertEqual(character['name'], '貓貓01')
        stored = self.on_disk()['characters'][1]
        self.assertNotIn('photo_file', stored)
        self.assertNotIn('photo_thumb_file', stored)
        self.assertEqual(self.dialogs.calls, [])

    def test_remove_then_cancel_keeps_the_photo(self):
        """按了「移除照片」但最後按取消：照片還在。"""
        photo = real_photo()
        before = ro_notes.VAULT.read_bytes()

        def script(win):
            """按「移除照片」然後取消。"""
            press(win, '移除照片')
            press(win, '取消')

        self.edit(1, script)
        self.assertEqual(self.data['characters'][1]['photo_file'], photo['photo_file'])
        self.assertEqual(ro_notes.VAULT.read_bytes(), before)

    def test_broken_photo_can_be_removed(self):
        """解不開的舊照片資料也可以用「移除照片」清掉。"""
        def script(win):
            """按「移除照片」然後儲存。"""
            press(win, '移除照片')
            press(win, '儲存')

        self.edit(0, script)
        self.assertNotIn('photo_file', self.data['characters'][0])
        self.assertNotIn('photo_thumb_file', self.data['characters'][0])
        self.assertEqual(self.data['characters'][0]['tags'], ['主力'])

    def test_new_character_with_a_pasted_photo(self):
        """新增角色時貼上截圖：新角色帶著照片；沒貼的話資料裡沒有照片的鍵。"""
        self.fake_clipboard(picture((640, 480), 'purple'))

        def with_photo(win):
            """填名稱、貼上截圖、儲存。"""
            set_text(by_row(widgets_of(win, ttk.Entry))[0], '有照片的新角色')
            press(win, '貼上截圖')
            press(win, '儲存')

        def without_photo(win):
            """只填名稱就儲存。"""
            set_text(by_row(widgets_of(win, ttk.Entry))[0], '沒照片的新角色')
            press(win, '儲存')

        self.play_user(self.app, with_photo)
        self.app.add_character()
        added = self.data['characters'][-1]
        self.assertEqual(added['name'], '有照片的新角色')
        self.assertEqual(decoded(added['photo_file']).size, (640, 480))
        self.assertEqual(decoded(added['photo_thumb_file']).size, (320, 240))
        self.app.root.wait_window = lambda win: (without_photo(win), self.destroy_window(win))
        self.app.add_character()
        plain = self.data['characters'][-1]
        self.assertEqual(plain['name'], '沒照片的新角色')
        self.assertNotIn('photo_file', plain)
        self.assertNotIn('photo_thumb_file', plain)

    def test_validation_error_keeps_the_chosen_photo(self):
        """選了照片但名稱空白：表單不關；補上名稱後儲存，剛才選的照片還在。"""
        self.fake_clipboard(picture((300, 200), 'purple'))
        seen = {}

        def script(win):
            """貼上截圖、先不填名稱按儲存，再填名稱按儲存。"""
            press(win, '貼上截圖')
            press(win, '儲存')
            seen['open'] = bool(win.winfo_exists())
            seen['messages'] = shown_messages(win)
            set_text(by_row(widgets_of(win, ttk.Entry))[0], '後來才填名稱')
            press(win, '儲存')

        self.play_user(self.app, script)
        self.app.add_character()
        self.assertTrue(seen['open'])
        self.assertEqual(len(seen['messages']), 1)
        self.assertEqual(decoded(self.data['characters'][-1]['photo_file']).size, (300, 200))

    def test_clipboard_image_reader(self):
        """clipboard_image：圖片原樣回傳、檔案清單回傳第一個路徑、其他都是 None。"""
        shot = picture((50, 40))
        self.fake_clipboard(shot)
        self.assertIs(self.app.clipboard_image(), shot)
        self.fake_clipboard(['a.png', 'b.png'])
        self.assertEqual(self.app.clipboard_image(), 'a.png')
        for nothing in (None, [], 'text', 3):
            self.fake_clipboard(nothing)
            self.assertIsNone(self.app.clipboard_image())


# ---------------------------------------------------------------------------
# 冒險總覽：縮圖、快取、滾輪
# ---------------------------------------------------------------------------

class DashboardTest(AppCase):
    """冒險總覽的角色卡片（規格第 11 節、D-24）。"""

    def cards(self):
        """回傳目前畫面上的角色卡片（外框）。"""
        return list(self.app.cards_area.winfo_children())

    def test_cards_show_thumbnail_or_placeholder(self):
        """有照片的卡片顯示縮圖；沒有照片或照片解不開的顯示佔位圖樣（解不開的另外註明）。"""
        boxes = self.app.card_boxes
        self.assertEqual(len(boxes), 3)
        self.assertEqual([box.kind for box in boxes], ['placeholder', 'photo', 'placeholder'])
        self.assertEqual([box.caption for box in boxes], ['無法顯示', '', ''])
        self.assertTrue(boxes[1].canvas.find_withtag('photo'))
        self.assertFalse(boxes[1].canvas.find_withtag('placeholder'))
        self.assertTrue(boxes[0].canvas.find_withtag('placeholder'))
        self.assertTrue(boxes[2].canvas.find_withtag('placeholder'))
        self.assertFalse(boxes[2].canvas.find_withtag('photo'))
        image = boxes[1].image
        self.assertLessEqual(max(image.width(), image.height()), ro_notes.CARD_THUMB_SIDE)
        self.assertEqual((image.width(), image.height()), (96, 54))

    def test_thumbnail_cache_returns_the_same_object_for_the_same_content(self):
        """縮圖快取依內容：內容相同（就算是不同的字串物件）回傳同一個 PhotoImage，而且不再解碼。"""
        thumb = real_photo()['photo_thumb_file']
        first = self.app.thumbnail_image(thumb)
        self.assertIsNotNone(first)
        with mock.patch.object(ro_notes.images, 'decode_bytes', wraps=images.decode_bytes) as decode:
            again = self.app.thumbnail_image(same_text(thumb))
            self.assertIs(again, first)
            self.assertIs(self.app.thumbnail_image(thumb), first)
            self.assertEqual(decode.call_count, 0)
        self.assertIs(self.app.card_boxes[1].image, first)

    def test_refresh_does_not_decode_again_and_keeps_the_images(self):
        """重新整理冒險總覽：不重複解碼，卡片用的還是同一個圖片物件（不會被回收）。"""
        before = self.app.card_boxes[1].image
        with mock.patch.object(ro_notes.images, 'decode_bytes', wraps=images.decode_bytes) as decode:
            for _ in range(3):
                self.app.refresh_dashboard()
            self.app.refresh_all()
            self.assertEqual(decode.call_count, 0)
        self.assertIs(self.app.card_boxes[1].image, before)
        self.assertEqual((before.width(), before.height()), (96, 54))
        self.assertEqual(len(self.app.card_boxes), 3)

    def test_two_characters_with_the_same_photo_share_one_image(self):
        """兩隻角色用同一張照片：只解碼一次，兩張卡片共用同一個圖片物件。"""
        self.data['characters'][2].update({key: same_text(value) for key, value in real_photo().items()})
        with mock.patch.object(ro_notes.images, 'decode_bytes', wraps=images.decode_bytes) as decode:
            self.app.refresh_dashboard()
            self.assertEqual(decode.call_count, 0)
        self.assertIs(self.app.card_boxes[1].image, self.app.card_boxes[2].image)

    def test_broken_thumbnail_is_tried_only_once(self):
        """解不開的縮圖只試一次：結果（None）也記在快取裡，重新整理時不再重試。"""
        self.assertIn('VEhVTUI=', self.app._thumb_cache)
        self.assertIsNone(self.app._thumb_cache['VEhVTUI='])
        with mock.patch.object(ro_notes.images, 'decode_bytes', wraps=images.decode_bytes) as decode:
            self.app.refresh_dashboard()
            self.assertIsNone(self.app.thumbnail_image('VEhVTUI='))
            self.assertEqual(decode.call_count, 0)

    def test_thumbnail_image_ignores_missing_or_odd_data(self):
        """沒有照片、空字串或不是字串的資料：回傳 None，而且不放進快取。"""
        before = dict(self.app._thumb_cache)
        for nothing in ('', None, 123, ['x'], {'a': 1}):
            self.assertIsNone(self.app.thumbnail_image(nothing))
        self.assertEqual(self.app._thumb_cache, before)

    def test_cache_is_pruned_when_photos_change(self):
        """換照片、移除照片或刪除角色之後，快取裡只留目前還在用的縮圖。"""
        old = real_photo()['photo_thumb_file']
        new = real_photo('maroon')
        self.assertEqual(set(self.app._thumb_cache), {old, 'VEhVTUI='})
        self.assertIsNone(self.app.apply_character(dict(self.data['characters'][1], **new), 1))
        self.assertEqual(set(self.app._thumb_cache), {new['photo_thumb_file'], 'VEhVTUI='})
        self.assertEqual(self.app.card_boxes[1].kind, 'photo')
        fields = dict(self.data['characters'][1], photo_file=None, photo_thumb_file=None)
        self.assertIsNone(self.app.apply_character(fields, 1))
        self.assertEqual(set(self.app._thumb_cache), {'VEhVTUI='})
        self.assertEqual(self.app.card_boxes[1].kind, 'placeholder')
        self.app.delete_records('characters', [0])
        self.assertEqual(self.app._thumb_cache, {})
        self.assertEqual(self.app.prune_thumbnail_cache(), 0)

    def test_thumbnail_falls_back_to_the_large_photo(self):
        """只有大圖、沒有縮圖的角色：卡片改用大圖縮小顯示。"""
        del self.data['characters'][1]['photo_thumb_file']
        self.app.refresh_dashboard()
        box = self.app.card_boxes[1]
        self.assertEqual(box.kind, 'photo')
        self.assertEqual((box.image.width(), box.image.height()), (96, 54))

    def test_card_layout_is_the_same_with_and_without_photos(self):
        """不論有沒有照片，每張卡片的元件與照片框大小都一樣，版面才整齊。"""
        shapes = []
        for card in self.cards():
            shapes.append([(child.winfo_class(), child.grid_info().get('row'), child.grid_info().get('column'))
                           for child in card.winfo_children()])
        self.assertEqual(len(shapes), 3)
        self.assertEqual(shapes[0], shapes[1])
        self.assertEqual(shapes[1], shapes[2])
        side = ro_notes.CARD_THUMB_SIDE
        for box in self.app.card_boxes:
            self.assertEqual((int(box.canvas.cget('width')), int(box.canvas.cget('height'))), (side, side))
            self.assertEqual((box.canvas.winfo_reqwidth(), box.canvas.winfo_reqheight()), (side, side))
        for card in self.cards():
            self.assertEqual(len([w for w in card.winfo_children() if isinstance(w, tk.Canvas)]), 1)
            self.assertEqual(len([w for w in card.winfo_children() if isinstance(w, ttk.Button)]), 1)
            self.assertEqual(card.grid_info()['sticky'], 'nesw')
        columns = [self.app.cards_area.grid_columnconfigure(i) for i in range(3)]
        self.assertEqual({(c['weight'], c['uniform']) for c in columns}, {(1, 'cards')})

    def test_cards_are_laid_out_three_per_row(self):
        """卡片每列三張，依角色名冊的順序排列。"""
        for number in range(4):
            self.data['characters'].append({'name': '新角色' + str(number), 'job': '初心者'})
        self.app.refresh_dashboard()
        places = [(int(card.grid_info()['row']), int(card.grid_info()['column'])) for card in self.cards()]
        self.assertEqual(places, [(0, 0), (0, 1), (0, 2), (1, 0), (1, 1), (1, 2), (2, 0)])
        self.assertEqual(len(self.app.card_boxes), 7)

    def test_card_text_shows_the_character(self):
        """卡片上有名稱、職業與伺服器、等級、所屬帳號；缺的欄位用「—」或「未指定」。"""
        self.data['characters'].append({'name': '空白角色'})
        self.app.refresh_dashboard()
        texts = [label_texts(card) for card in self.cards()]
        self.assertTrue(any('劍士甲' in text for text in texts[0]))
        self.assertTrue(any('騎士' in text and '查爾斯' in text for text in texts[0]))
        self.assertTrue(any('99' in text and '50' in text for text in texts[0]))
        self.assertTrue(any('主帳號' in text for text in texts[0]))
        self.assertTrue(any('未指定' in text for text in texts[3]))
        self.assertTrue(any('—' in text for text in texts[3]))

    def test_empty_dashboard_shows_a_message(self):
        """沒有角色時顯示說明文字，沒有卡片；之後再新增角色會出現卡片。"""
        self.data['characters'].clear()
        self.app.refresh_dashboard()
        self.assertEqual(self.app.card_boxes, [])
        self.assertEqual(self.app._thumb_cache, {})
        self.assertTrue(any('目前沒有角色' in text for text in label_texts(self.app.cards_area)))
        self.assertIn('角色 0 隻', self.app.stats.cget('text'))
        self.data['characters'].append({'name': '第一隻', 'job': '初心者'})
        self.app.refresh_dashboard()
        self.assertEqual(len(self.app.card_boxes), 1)
        self.assertFalse(any('目前沒有角色' in text for text in label_texts(self.app.cards_area)))

    def test_name_label_wraps_to_the_available_width(self):
        """卡片上的名稱依實際寬度換行：變寬時放寬、差一點點時不動、太窄時有下限。"""
        label = tk.Label(self.app.root, text='很長的名稱', wraplength=ro_notes.CARD_NAME_MIN_WRAP)
        self.addCleanup(label.destroy)
        self.assertTrue(ro_notes.App.fit_card_label(label, 250))
        self.assertEqual(int(str(label.cget('wraplength'))), 248)
        self.assertFalse(ro_notes.App.fit_card_label(label, 251))
        self.assertEqual(int(str(label.cget('wraplength'))), 248)
        self.assertTrue(ro_notes.App.fit_card_label(label, 40))
        self.assertEqual(int(str(label.cget('wraplength'))), ro_notes.CARD_NAME_MIN_WRAP)

    def test_wheel_scrolls_the_cards(self):
        """滾輪：往下捲是正的單位數、往上是負的；所有卡片都看得到時不捲；沒有轉動時不處理。"""
        calls = []
        view = {'value': (0.0, 0.5)}
        self.app.cards_canvas.yview = lambda *args: view['value']
        self.app.cards_canvas.yview_scroll = lambda amount, what: calls.append((amount, what))
        units = ro_notes.CARDS_WHEEL_UNITS
        self.assertEqual(self.app.on_cards_wheel(wheel(-120)), 'break')
        self.assertEqual(self.app.on_cards_wheel(wheel(120)), 'break')
        self.assertEqual(self.app.on_cards_wheel(wheel(-240)), 'break')
        self.assertEqual(calls, [(units, 'units'), (-units, 'units'), (2 * units, 'units')])
        calls.clear()
        view['value'] = (0.0, 1.0)
        self.assertEqual(self.app.on_cards_wheel(wheel(-120)), 'break')
        self.assertEqual(calls, [])
        view['value'] = (0.3, 1.0)
        self.app.on_cards_wheel(wheel(120))
        self.assertEqual(calls, [(-units, 'units')])
        calls.clear()
        self.assertIsNone(self.app.on_cards_wheel(wheel(0)))
        self.assertIsNone(self.app.on_cards_wheel(types.SimpleNamespace()))
        self.assertEqual(calls, [])

    def test_wheel_event_over_a_card_reaches_the_handler(self):
        """真的送出滾輪事件：指標在卡片的任何元件、卡片之間的空白或卡片區上都會捲動。"""
        calls = []
        self.app.cards_canvas.yview = lambda *args: (0.0, 0.5)
        self.app.cards_canvas.yview_scroll = lambda amount, what: calls.append(amount)
        targets = [self.app.cards_canvas, self.app.cards_area]
        for card in self.cards():
            targets.extend(ro_notes.walk_widgets(card))
        self.assertGreaterEqual(len(targets), 2 + 3 * 7)
        for widget in targets:
            calls.clear()
            fire(widget, '<MouseWheel>', delta=-120)
            self.assertEqual(calls, [ro_notes.CARDS_WHEEL_UNITS], str(widget))

    def test_wheel_still_works_after_the_cards_are_rebuilt(self):
        """重新整理（卡片全部重建）之後，新的卡片一樣可以用滾輪捲動。"""
        calls = []
        self.app.cards_canvas.yview = lambda *args: (0.0, 0.5)
        self.app.cards_canvas.yview_scroll = lambda amount, what: calls.append(amount)
        self.app.refresh_dashboard()
        self.data['characters'].clear()
        self.app.refresh_dashboard()
        message = self.app.cards_area.winfo_children()[0]
        fire(message, '<MouseWheel>', delta=120)
        self.assertEqual(calls, [-ro_notes.CARDS_WHEEL_UNITS])

    def test_wheel_binding_does_not_leak_to_other_tabs(self):
        """滾輪只綁在卡片區：沒有用 bind_all，其他分頁的元件沒有這個綁定，在上面轉滾輪不會捲動卡片。"""
        tag = ro_notes.CARDS_WHEEL_TAG
        self.assertEqual(self.app.root.bind_all('<MouseWheel>'), '')
        self.assertEqual(self.app.root.bind('<MouseWheel>'), '')
        inside = set(ro_notes.walk_widgets(self.app.cards_canvas))
        self.assertGreater(len(inside), 10)
        tagged = [widget for widget in ro_notes.walk_widgets(self.app.root) if tag in widget.bindtags()]
        self.assertEqual(set(tagged), inside)
        for widget in inside:
            self.assertEqual(widget.bindtags().count(tag), 1)
        calls = []
        self.app.cards_canvas.yview = lambda *args: (0.0, 0.5)
        self.app.cards_canvas.yview_scroll = lambda amount, what: calls.append(amount)
        others = [self.app.accounts_tree, self.app.chars_tree, self.app.library_tree, self.app.air_tree,
                  self.app.search_tree, self.app.category_list, self.app.nb, self.app.stats,
                  self.app.pages['冒險總覽'], self.app.root]
        for widget in others:
            fire(widget, '<MouseWheel>', delta=-120)
        self.assertEqual(calls, [])
        fire(self.app.card_boxes[0].canvas, '<MouseWheel>', delta=-120)
        self.assertEqual(calls, [ro_notes.CARDS_WHEEL_UNITS])

    def test_card_button_and_photo_open_the_character_page(self):
        """卡片上的按鈕與照片都會開啟那隻角色的資料頁，並在角色清單上選取它。"""
        titles = []

        def script(win):
            """記下開啟的視窗標題就關閉。"""
            titles.append(win.title())
            press(win, '關閉')

        self.play_user(self.app, script)
        cards = self.cards()
        button = [w for w in cards[1].winfo_children() if isinstance(w, ttk.Button)][0]
        self.assertIn('查看', button.cget('text'))
        button.invoke()
        self.assertEqual(titles, [PAGE_TITLE + ' 貓貓01'])
        self.assertEqual(self.app.chars_tree.selection(), ('1',))
        fire(self.app.card_boxes[2].canvas, '<Button-1>', x=5, y=5)
        self.assertEqual(titles, [PAGE_TITLE + ' 貓貓01', PAGE_TITLE + ' 貓貓02'])
        self.assertEqual(self.app.chars_tree.selection(), ('2',))
        self.assertEqual(self.dialogs.calls, [])

    def test_card_opens_the_right_character_even_if_the_list_changed(self):
        """卡片記住的是角色的資料物件：名冊前面插入別的角色之後按舊卡片的按鈕，開的還是原本那一隻。"""
        titles = []
        self.play_user(self.app, lambda win: titles.append(win.title()))
        button = [w for w in self.cards()[1].winfo_children() if isinstance(w, ttk.Button)][0]
        self.data['characters'].insert(0, {'name': '插隊的角色', 'job': '初心者'})
        self.app.refresh_characters()
        button.invoke()
        self.assertEqual(titles, [PAGE_TITLE + ' 貓貓01'])
        self.assertEqual(self.app.chars_tree.selection(), ('2',))

    def test_open_character_card_by_index(self):
        """open_character_card：用位置開啟角色資料頁；位置不存在時什麼都不做。"""
        titles = []
        self.play_user(self.app, lambda win: titles.append(win.title()))
        page = self.app.open_character_card(0)
        self.assertIsInstance(page, ro_notes.CharacterPage)
        self.assertEqual(titles, [PAGE_TITLE + ' 劍士甲'])
        for bad in (3, -1, None, '1'):
            self.assertIsNone(self.app.open_character_card(bad))
        self.assertEqual(len(titles), 1)


class PhotoBoxTest(TkCase):
    """照片框（PhotoBox）。"""

    def make_box(self, side=120):
        """在隱藏的主視窗上建立一個照片框。"""
        box = ro_notes.PhotoBox(self.root, side)
        self.addCleanup(box.canvas.destroy)
        return box

    def test_starts_with_a_placeholder_drawing(self):
        """一開始就畫好佔位圖樣（人像剪影）與外框。"""
        box = self.make_box()
        self.assertEqual(box.kind, 'placeholder')
        self.assertIsNone(box.image)
        self.assertEqual(len(box.canvas.find_withtag('placeholder')), 2)
        self.assertEqual(len(box.canvas.find_withtag('border')), 1)
        self.assertEqual(box.canvas.find_withtag('caption'), ())
        self.assertEqual((int(box.canvas.cget('width')), int(box.canvas.cget('height'))), (120, 120))

    def test_show_switches_between_photo_and_placeholder(self):
        """顯示照片時不畫佔位圖樣並留住圖片物件；換回佔位圖樣時可以加一行說明。"""
        box = self.make_box()
        image = ro_notes.photo_image_from_ref(real_photo()['photo_thumb_file'], (120, 120), self.root)
        box.show(image)
        self.assertEqual(box.kind, 'photo')
        self.assertIs(box.image, image)
        self.assertEqual(len(box.canvas.find_withtag('photo')), 1)
        self.assertEqual(box.canvas.find_withtag('placeholder'), ())
        self.assertEqual(box.canvas.coords('photo'), [60.0, 60.0])
        self.assertEqual(len(box.canvas.find_withtag('border')), 1)
        box.show(None, '尚未設定照片')
        self.assertEqual(box.kind, 'placeholder')
        self.assertIsNone(box.image)
        self.assertEqual(box.canvas.find_withtag('photo'), ())
        self.assertEqual(box.canvas.itemcget('caption', 'text'), '尚未設定照片')
        self.assertEqual(box.caption, '尚未設定照片')

    def test_photo_image_is_scaled_into_the_box_without_enlarging(self):
        """顯示用的圖片縮到放得進框裡；比框小的不放大；資料無效丟 ValueError。"""
        thumb = real_photo()['photo_thumb_file']
        small = ro_notes.photo_image_from_ref(thumb, (96, 96), self.root)
        self.assertEqual((small.width(), small.height()), (96, 54))
        large = ro_notes.photo_image_from_ref(thumb, (2000, 2000), self.root)
        self.assertEqual((large.width(), large.height()), (320, 180))
        for bad in ('UEhPVE8=', '', '!!!', None):
            with self.assertRaises(ValueError):
                ro_notes.photo_image_from_ref(bad, (96, 96), self.root)

    def test_display_copy_keeps_transparency_and_never_enlarges(self):
        """顯示用的複本：有透明的維持 RGBA、其他轉 RGB；只縮小不放大；不改動原圖。"""
        rgba = Image.new('RGBA', (400, 200), (1, 2, 3, 4))
        view = ro_notes.display_copy(rgba, (100, 100))
        self.assertEqual((view.mode, view.size), ('RGBA', (100, 50)))
        self.assertEqual(rgba.size, (400, 200))
        grey = Image.new('L', (50, 20), 7)
        view = ro_notes.display_copy(grey, (100, 100))
        self.assertEqual((view.mode, view.size), ('RGB', (50, 20)))


# ---------------------------------------------------------------------------
# 角色資料頁
# ---------------------------------------------------------------------------

class CharacterPageTest(AppCase):
    """角色資料頁（規格第 11 節）：唯讀、所有欄位、較大的照片、編輯與關閉、放大檢視。"""

    def shown(self, page):
        """回傳資料頁上每個欄位顯示的文字 {鍵: 文字}。"""
        return {key: str(label.cget('text')) for key, label in page.value_labels.items()}

    def test_page_shows_every_field_and_is_read_only(self):
        """資料頁顯示所有欄位（含性別、職業階段、備註），沒有任何可以輸入的元件，只有「編輯」與「關閉」。"""
        self.data['characters'][1].update(gender='女性', memo='飛行員一號')
        page = self.open_page(1)
        self.assertIsInstance(page.win, HiddenToplevel)
        self.assertEqual(page.win.title(), PAGE_TITLE + ' 貓貓01')
        self.assertEqual(self.shown(page), {
            'name': '貓貓01', 'gender': '女性', 'job_group': '二轉', 'job': '祭司', 'base': '80',
            'joblv': '40', 'server': '查爾斯', 'account': '航空帳號', 'memo': '飛行員一號'})
        texts = label_texts(page.win)
        for label in ('角色名稱', '角色性別', '職業階段', '職業名稱', 'Base 等級', 'Job 等級', '伺服器', '所屬帳號', '備註'):
            self.assertIn(label, texts)
        self.assertIn('貓貓01', page.name_label.cget('text'))
        self.assertEqual(sorted(button_labels(page.win)), ['編輯', '關閉'])
        for kind in (ttk.Entry, ttk.Combobox, tk.Entry, tk.Text, tk.Listbox):
            self.assertEqual(widgets_of(page.win, kind), [])
        self.assertEqual(self.dialogs.calls, [])

    def test_opening_the_page_changes_nothing(self):
        """開啟與關閉資料頁不會改動資料，也不會存檔。"""
        before_file = ro_notes.VAULT.read_bytes()
        before = copy.deepcopy(self.data)
        for index in range(3):
            page = self.open_page(index)
            page.close()
        self.assertEqual(self.data, before)
        self.assertEqual(ro_notes.VAULT.read_bytes(), before_file)

    def test_page_shows_the_larger_photo(self):
        """有照片：顯示比卡片大的照片（用大圖縮到照片框裡），並提示可以放大。"""
        page = self.open_page(1)
        side = ro_notes.PAGE_PHOTO_SIDE
        self.assertGreater(side, ro_notes.CARD_THUMB_SIDE)
        self.assertEqual(page.photo_box.kind, 'photo')
        self.assertEqual((page.photo_box.image.width(), page.photo_box.image.height()), (360, 202))
        self.assertEqual(page.photo_data, real_photo()['photo_file'])
        self.assertIn('放大', page.photo_note.cget('text'))
        self.assertEqual(str(page.photo_box.canvas.cget('cursor')), 'hand2')

    def test_page_without_a_photo_or_with_a_broken_one(self):
        """沒有照片或照片解不開：畫佔位圖樣並說明；點照片不會開放大檢視，也不會出錯。"""
        empty = self.open_page(2)
        self.assertEqual(empty.photo_box.kind, 'placeholder')
        self.assertEqual(empty.photo_box.caption, '尚未設定照片')
        self.assertIn('編輯', empty.photo_note.cget('text'))
        self.assertIsNone(empty.view_photo())
        broken = self.open_page(0)
        self.assertEqual(broken.photo_box.kind, 'placeholder')
        self.assertEqual(broken.photo_box.caption, '照片無法顯示')
        self.assertIn('資料仍保留', broken.photo_note.cget('text'))
        self.assertIsNone(broken.view_photo())
        self.assertEqual(self.data['characters'][0]['photo'], 'UEhPVE8=')
        self.assertEqual(self.dialogs.calls, [])

    def test_clicking_the_photo_opens_an_enlarged_view_that_fits_the_screen(self):
        """點照片：開啟放大檢視；照片不超過螢幕扣掉邊框後的範圍，也不會被放大。"""
        page = self.open_page(1)
        fire(page.photo_box.canvas, '<Button-1>', x=10, y=10)
        viewer = page.viewer
        self.assertIsInstance(viewer, ro_notes.PhotoViewer)
        self.assertTrue(viewer.is_open())
        self.assertIsInstance(viewer.win, HiddenToplevel)
        self.assertIn('貓貓01', viewer.win.title())
        screen = (page.win.winfo_screenwidth(), page.win.winfo_screenheight())
        box = ro_notes.viewer_box(screen)
        self.assertEqual(viewer.size, images.fit_size((1280, 720), box))
        self.assertLessEqual(viewer.size[0], box[0])
        self.assertLessEqual(viewer.size[1], box[1])
        self.assertLessEqual(viewer.size[0], 1280)
        self.assertIs(page.view_photo(), viewer)
        viewer.close()
        viewer.close()
        self.assertFalse(viewer.is_open())
        self.assertTrue(page.is_open())
        second = page.view_photo()
        self.assertIsNot(second, viewer)
        self.assertTrue(second.is_open())

    def test_enlarged_view_is_scaled_down_on_a_small_screen(self):
        """螢幕比照片小：照片等比例縮到螢幕放得下；螢幕夠大時維持原尺寸。"""
        page = self.open_page(1)
        photo = real_photo()['photo_file']
        small = ro_notes.PhotoViewer(page.win, photo, screen_size=(800, 600))
        self.addCleanup(small.close)
        box = ro_notes.viewer_box((800, 600))
        self.assertEqual(small.size, images.fit_size((1280, 720), box))
        self.assertLessEqual(small.size[0], box[0])
        self.assertLessEqual(small.size[1], box[1])
        self.assertAlmostEqual(small.size[0] / small.size[1], 1280 / 720, places=1)
        tall = ro_notes.PhotoViewer(page.win, ro_notes.make_photo_fields(picture((600, 1280)))['photo_file'],
                                    screen_size=(1366, 768))
        self.addCleanup(tall.close)
        self.assertLessEqual(tall.size[1], 768 - ro_notes.VIEWER_MARGIN[1])
        big = ro_notes.PhotoViewer(page.win, photo, screen_size=(3840, 2160))
        self.addCleanup(big.close)
        self.assertEqual(big.size, (1280, 720))

    def test_enlarged_view_closes_by_click_or_escape(self):
        """放大檢視：點一下照片或下方的說明都會關閉；Esc 與視窗的關閉鈕也接在同一個關閉動作上。

        （鍵盤事件需要輸入焦點，測試不搶使用者的焦點，所以 Esc 只確認有綁定。）
        """
        page = self.open_page(1)
        viewer = page.view_photo()
        picture_label, note = viewer.win.winfo_children()
        self.assertTrue(str(picture_label.cget('image')))
        self.assertIn('Esc', note.cget('text'))
        fire(picture_label, '<Button-1>', x=3, y=3)
        self.assertFalse(viewer.is_open())
        again = page.view_photo()
        self.assertTrue(again.win.bind('<Escape>'))
        self.assertTrue(again.win.protocol('WM_DELETE_WINDOW'))
        fire(again.win.winfo_children()[1], '<Button-1>', x=3, y=3)
        self.assertFalse(again.is_open())
        self.assertTrue(page.is_open())

    def test_enlarged_view_with_bad_data_leaves_no_window(self):
        """照片資料無效：放大檢視丟 ValueError，不會留下空白的視窗。"""
        page = self.open_page(1)
        before = set(page.win.winfo_children())
        with self.assertRaises(ValueError):
            ro_notes.PhotoViewer(page.win, 'UEhPVE8=')
        self.assertEqual(set(page.win.winfo_children()), before)
        page.photo_data = 'UEhPVE8='
        self.assertIsNone(page.view_photo())
        self.assertEqual(self.dialogs.kinds(), ['showerror'])
        self.assertIn('圖片錯誤', self.dialogs.all_text())

    def test_closing_the_page_also_closes_the_enlarged_view(self):
        """關閉資料頁時，開著的放大檢視一起關閉；重複關閉不會出錯。"""
        page = self.open_page(1)
        viewer = page.view_photo()
        closed = []
        real_close = viewer.close
        viewer.close = lambda: (closed.append(page.is_open()), real_close())
        page.close()
        page.close()
        self.assertEqual(closed, [True])
        self.assertIsNone(page.viewer)
        self.assertFalse(viewer.is_open())
        self.assertFalse(page.is_open())

    def test_close_button_escape_and_window_button_close_the_page(self):
        """「關閉」按鈕會關閉資料頁；Esc 與視窗的關閉鈕也都有接上（鍵盤事件不從測試送出，只確認有綁定）。"""
        page = self.open_page(2)
        self.assertTrue(page.win.bind('<Escape>'))
        self.assertTrue(page.win.protocol('WM_DELETE_WINDOW'))
        press(page.win, '關閉')
        self.assertFalse(page.is_open())

    def test_edit_button_saves_and_refreshes_the_page(self):
        """按「編輯」：開啟那隻角色的表單；儲存後資料頁顯示新的內容，照片還在，資料頁沒有被關掉。"""
        photo = real_photo()
        seen = {'titles': []}

        def script(win):
            """資料頁：按編輯、看更新後的內容、關閉。表單：改備註與名稱後儲存。"""
            seen['titles'].append(win.title())
            if win.title().startswith(PAGE_TITLE):
                press(win, '編輯')
                seen['page_open'] = bool(win.winfo_exists())
                seen['title_after'] = win.title()
                seen['labels_after'] = label_texts(win)
                press(win, '關閉')
                return
            entries = by_row(widgets_of(win, ttk.Entry))
            seen['form_name'] = entries[0].get()
            set_text(entries[0], '貓貓王')
            set_text(entries[9], '新的備註')
            press(win, '儲存')

        self.play_user(self.app, script)
        page = self.app.open_character_page(self.data['characters'][1])
        self.assertEqual(seen['titles'], [PAGE_TITLE + ' 貓貓01', FORM_TITLE])
        self.assertEqual(seen['form_name'], '貓貓01')
        self.assertTrue(seen['page_open'])
        self.assertEqual(seen['title_after'], PAGE_TITLE + ' 貓貓王')
        self.assertIn('新的備註', seen['labels_after'])
        character = self.data['characters'][1]
        self.assertIs(page.character, character)
        self.assertEqual((character['name'], character['memo']), ('貓貓王', '新的備註'))
        self.assertEqual(character['photo_file'], photo['photo_file'])
        self.assertEqual(self.data['routes'][0]['pilot'], '貓貓王')
        self.assertEqual(self.on_disk()['characters'][1], character)
        self.assertEqual(self.app.chars_tree.selection(), ('1',))
        self.assertFalse(page.is_open())

    def test_edit_then_cancel_changes_nothing(self):
        """按「編輯」後在表單按取消：資料不變、不存檔，資料頁還開著。"""
        before_file = ro_notes.VAULT.read_bytes()
        before = copy.deepcopy(self.data)
        page = self.open_page(1)
        self.app.root.wait_window = lambda win: press(win, '取消')
        self.assertFalse(page.edit())
        self.assertTrue(page.is_open())
        self.assertEqual(self.data, before)
        self.assertEqual(ro_notes.VAULT.read_bytes(), before_file)

    def test_photo_changed_in_the_form_shows_up_on_the_page(self):
        """在表單換了照片：回到資料頁時顯示新照片；移除照片後變成佔位圖樣。"""
        self.fake_clipboard(picture((500, 500), 'purple'))
        page = self.open_page(1)
        before = page.photo_box.image

        def paste(win):
            """貼上截圖後儲存。"""
            press(win, '貼上截圖')
            press(win, '儲存')

        def remove(win):
            """移除照片後儲存。"""
            press(win, '移除照片')
            press(win, '儲存')

        self.app.root.wait_window = paste
        self.assertTrue(page.edit())
        self.assertEqual(page.photo_box.kind, 'photo')
        self.assertIsNot(page.photo_box.image, before)
        self.assertEqual((page.photo_box.image.width(), page.photo_box.image.height()), (360, 360))
        self.assertEqual(page.photo_data, self.data['characters'][1]['photo_file'])
        self.app.root.wait_window = remove
        self.assertTrue(page.edit())
        self.assertEqual(page.photo_box.kind, 'placeholder')
        self.assertEqual(page.photo_data, '')
        self.assertIsNone(page.view_photo())

    def test_unchanged_photo_is_not_decoded_again_on_refresh(self):
        """資料頁重新整理時，照片資料沒變就不重新解碼。"""
        page = self.open_page(1)
        image = page.photo_box.image
        with mock.patch.object(ro_notes.images, 'decode_bytes', wraps=images.decode_bytes) as decode:
            self.data['characters'][1]['memo'] = '改過'
            page.refresh()
            self.assertEqual(decode.call_count, 0)
        self.assertIs(page.photo_box.image, image)
        self.assertEqual(self.shown(page)['memo'], '改過')

    def test_edit_finds_the_character_again_when_the_index_is_stale(self):
        """表單開著的期間名冊的順序變了：儲存時重新找出同一隻角色，不會改到佔了舊位置的另一隻。"""
        target = self.data['characters'][1]
        intruder = {'name': '插隊的角色', 'job': '初心者', 'memo': '不要動我'}
        page = self.open_page(1)

        def script(win):
            """表單開著時，名冊最前面多了一隻角色；然後改備註並儲存。"""
            self.data['characters'].insert(0, intruder)
            set_text(by_row(widgets_of(win, ttk.Entry))[9], '只有我該被改')
            press(win, '儲存')

        self.app.root.wait_window = script
        self.assertTrue(page.edit())
        self.assertEqual(target['memo'], '只有我該被改')
        self.assertEqual(intruder, {'name': '插隊的角色', 'job': '初心者', 'memo': '不要動我'})
        self.assertEqual([c['name'] for c in self.data['characters']], ['插隊的角色', '劍士甲', '貓貓01', '貓貓02'])
        self.assertIs(page.character, target)
        self.assertEqual(self.app.chars_tree.selection(), ('2',))
        self.assertEqual(self.shown(page)['memo'], '只有我該被改')
        self.assertEqual(self.on_disk()['characters'][2]['memo'], '只有我該被改')

    def test_edit_gives_up_when_the_character_is_gone(self):
        """表單開著的期間角色被刪掉了：不會存到別隻角色身上，說明原因並關閉資料頁。"""
        page = self.open_page(1)

        def script(win):
            """表單開著時把這隻角色從名冊拿掉，然後照樣按儲存。"""
            del self.data['characters'][1]
            set_text(by_row(widgets_of(win, ttk.Entry))[0], '幽靈')
            set_text(by_row(widgets_of(win, ttk.Entry))[9], '不該出現')
            press(win, '儲存')

        self.app.root.wait_window = script
        self.assertFalse(page.edit())
        self.assertFalse(page.is_open())
        self.assertEqual([c['name'] for c in self.data['characters']], ['劍士甲', '貓貓02'])
        self.assertNotIn('不該出現', json.dumps(self.data, ensure_ascii=False))
        self.assertEqual(self.dialogs.kinds(), ['showinfo'])
        self.assertIn('已經不在角色名冊', self.dialogs.all_text())

    def test_validation_survives_an_index_that_no_longer_exists(self):
        """名冊變短之後，表單拿著已經不存在的位置去檢查也不會當掉：照「新名稱」的規則判斷重名。"""
        fields = {'name': '貓貓01', 'job': '祭司', 'account': ''}
        self.assertIn('同名', self.app.validate_character(fields, 99))
        self.assertIsNone(self.app.validate_character(dict(fields, name='全新的名字'), 99))
        self.assertIn('同名', self.app.validate_character(fields, -5))

    def test_edit_when_the_last_character_was_deleted_during_the_form(self):
        """表單開著的期間，名冊最後一隻（正在編輯的那隻）被刪掉：按儲存不會當掉，也不會存到別隻身上。"""
        page = self.open_page(2)

        def script(win):
            """表單開著時把這隻角色刪掉，然後照樣按儲存。"""
            del self.data['characters'][2]
            set_text(by_row(widgets_of(win, ttk.Entry))[9], '不該出現')
            press(win, '儲存')

        self.app.root.wait_window = script
        self.assertFalse(page.edit())
        self.assertFalse(page.is_open())
        self.assertNotIn('不該出現', json.dumps(self.data, ensure_ascii=False))
        self.assertEqual([c['name'] for c in self.data['characters']], ['劍士甲', '貓貓01'])
        self.assertEqual(self.dialogs.kinds(), ['showinfo'])

    def test_edit_on_a_page_whose_character_was_already_deleted(self):
        """資料頁的角色已經不在名冊裡時按「編輯」：不開表單，說明原因並關閉。"""
        page = self.open_page(1)
        del self.data['characters'][1]
        self.assertFalse(page.edit())
        self.assertFalse(page.is_open())
        self.assertEqual(self.dialogs.kinds(), ['showinfo'])

    def test_character_index_prefers_identity_and_falls_back_to_a_unique_name(self):
        """character_index：先找同一個資料物件；找不到才用名稱，而且名稱必須剛好只有一隻。"""
        first, second, third = self.data['characters']
        self.assertEqual(self.app.character_index(second), 1)
        twin = copy.deepcopy(second)
        self.assertEqual(self.app.character_index(twin), 1)
        self.data['characters'].append(copy.deepcopy(second))
        self.assertEqual(self.app.character_index(second), 1)
        self.assertEqual(self.app.character_index(self.data['characters'][3]), 3)
        self.assertIsNone(self.app.character_index(twin))
        self.assertIsNone(self.app.character_index({'name': '沒有這隻'}))
        self.assertIsNone(self.app.character_index({'name': ''}))
        self.assertIsNone(self.app.character_index(None))
        self.assertEqual(self.app.character_index(first), 0)
        self.assertEqual(self.app.character_index(third), 2)

    def test_page_follows_the_character_after_the_data_is_replaced(self):
        """整份資料被換掉（例如還原）之後，資料頁用名稱重新找到同一隻角色。"""
        page = self.open_page(1)
        self.data['characters'] = copy.deepcopy(self.data['characters'])
        self.assertEqual(page.locate(), 1)
        self.assertIs(page.character, self.data['characters'][1])

    def test_open_character_page_waits_and_selects_the_character(self):
        """open_character_page：先在角色清單選取那隻角色，再開資料頁並等它關閉；角色不存在時只提示。"""
        seen = []
        self.play_user(self.app, lambda win: seen.append((win.title(), self.app.chars_tree.selection())))
        page = self.app.open_character_page(self.data['characters'][2])
        self.assertIsInstance(page, ro_notes.CharacterPage)
        self.assertEqual(seen, [(PAGE_TITLE + ' 貓貓02', ('2',))])
        self.assertIsNone(self.app.open_character_page({'name': '不存在的角色'}))
        self.assertEqual(len(seen), 1)
        self.assertEqual(self.dialogs.kinds(), ['showinfo'])
        self.assertIn('找不到這隻角色', self.dialogs.all_text())

    def test_double_click_on_the_character_list_opens_the_page(self):
        """雙擊角色清單的某一列：開啟那一列的角色資料頁（D-24）；點在空白處不做事。"""
        titles = []
        self.play_user(self.app, lambda win: titles.append(win.title()))
        self.assertTrue(self.app.chars_tree.bind('<Double-1>'))
        tree = self.app.chars_tree
        with mock.patch.object(tree, 'identify_row', return_value='2'):
            self.app.on_character_double_click(types.SimpleNamespace(x=5, y=60))
        self.assertEqual(titles, [PAGE_TITLE + ' 貓貓02'])
        with mock.patch.object(tree, 'identify_row', return_value=''):
            self.app.on_character_double_click(types.SimpleNamespace(x=5, y=900))
        self.assertEqual(len(titles), 1)
        self.app.open_character_row('0')
        self.assertEqual(titles[-1], PAGE_TITLE + ' 劍士甲')
        self.assertIsNone(self.app.open_character_row('99'))
        self.assertEqual(len(titles), 2)

    def test_double_click_uses_the_row_under_the_pointer(self):
        """雙擊處理函式用事件的 y 座標找出指標底下那一列（Tk 不允許直接合成雙擊事件，所以直接呼叫處理函式）。"""
        asked = []
        opened = []
        tree = self.app.chars_tree
        self.app.open_character_row = opened.append
        with mock.patch.object(tree, 'identify_row', side_effect=lambda y: asked.append(y) or '1'):
            self.app.on_character_double_click(types.SimpleNamespace(x=10, y=33))
        self.assertEqual(asked, [33])
        self.assertEqual(opened, ['1'])

    def test_row_opened_by_double_click_uses_the_record_not_a_stale_index(self):
        """清單還沒重新整理、名冊順序卻變了：雙擊開到的仍然是那一列顯示的角色。"""
        titles = []
        self.play_user(self.app, lambda win: titles.append(win.title()))
        self.data['characters'].insert(0, {'name': '插隊的角色', 'job': '初心者'})
        self.app.open_character_row('1')
        self.assertEqual(titles, [PAGE_TITLE + ' 貓貓01'])


# ---------------------------------------------------------------------------
# 多選與批量刪除（規格第 10 節）
# ---------------------------------------------------------------------------

def bulk_data():
    """批量操作用的假資料：三個帳號、四隻角色、四個航點、兩篇筆記、兩張表格。"""
    data = photo_data()
    data['accounts'].append({'name': '倉庫帳號', 'login': 'store_login', 'password': 'store_secret', 'memo': ''})
    data['characters'].append({'name': '商人丙', 'job': '商人', 'account': '倉庫帳號', 'memo': ''})
    data['routes'].append({'pilot': '貓貓01', 'destination': '夢羅克', 'memo': '金字塔'})
    return data


class BulkCase(TkCase):
    """共用：用批量操作的假資料建立 App。"""

    def setUp(self):
        """建立 App（並禁止碰真正的剪貼簿）。"""
        super().setUp()
        protect_clipboard(self)
        self.app = self.make_app(bulk_data())
        self.data = self.app.data

    def on_disk(self):
        """回傳目前資料檔裡的資料。"""
        return self.read_file(ro_notes.VAULT)

    def trees(self):
        """回傳四個可以多選的清單 {名稱: 清單元件}。"""
        return {'accounts': self.app.accounts_tree, 'characters': self.app.chars_tree,
                'routes': self.app.air_tree, 'library': self.app.library_tree}


class MultiSelectTest(BulkCase):
    """清單的多選、選取還原，以及選取多筆時按「修改」的提示。"""

    def test_bulk_lists_are_multi_select_and_others_stay_single(self):
        """帳號、角色、航點、筆記與表格清單可以多選；共用的 tree() 預設仍是單選，其他清單不受影響。"""
        for name, tree in self.trees().items():
            self.assertEqual(str(tree.cget('selectmode')), 'extended', name)
        self.assertEqual(str(self.app.search_tree.cget('selectmode')), 'browse')
        holder = ttk.Frame(self.app.root)
        self.addCleanup(holder.destroy)
        plain = self.app.tree(holder, ['甲', '乙'])
        self.assertEqual(str(plain.cget('selectmode')), 'browse')
        self.assertEqual(plain.bind('<Control-a>'), '')
        wide = self.app.tree(holder, ['甲', '乙'], [80, 90], selectmode='extended')
        self.assertEqual(str(wide.cget('selectmode')), 'extended')
        self.assertEqual(int(wide.column('乙', 'width')), 90)
        self.assertEqual(list(wide['columns']), ['甲', '乙'])

    def test_multiple_selection_survives_refresh(self):
        """每個清單選取多筆之後重新整理（兩次），選取的還是原本那幾筆。"""
        self.app.accounts_tree.selection_set(['0', '2'])
        self.app.chars_tree.selection_set(['1', '2', '3'])
        self.app.air_tree.selection_set(['0', '3'])
        self.app.library_tree.selection_set(['notes:1', 'tables:0', 'tables:1'])
        self.app.refresh_all()
        self.app.refresh_all()
        self.assertEqual(self.app.accounts_tree.selection(), ('0', '2'))
        # 角色清單預設照「所屬帳號」排序（v2.9），畫面上的先後與資料的位置不同，所以比對集合。
        self.assertEqual(sorted(self.app.chars_tree.selection()), ['1', '2', '3'])
        self.assertEqual(self.app.air_tree.selection(), ('0', '3'))
        self.assertEqual(self.app.library_tree.selection(), ('notes:1', 'tables:0', 'tables:1'))

    def test_multiple_selection_follows_the_records(self):
        """前面的資料被刪掉之後，多選跟著原本那幾筆資料走（位置都往前移一格）。"""
        self.app.chars_tree.selection_set(['1', '3'])
        self.app.air_tree.selection_set(['1', '2', '3'])
        records.delete_characters(self.data, [0])
        records.delete_routes(self.data, [0, 2])
        self.app.refresh_all()
        self.assertEqual(sorted(self.app.chars_tree.selection()), ['0', '2'])
        self.assertEqual([self.app.chars_tree.item(i, 'values')[0] for i in ('0', '2')], ['貓貓01', '商人丙'])
        self.assertEqual(self.app.air_tree.selection(), ('0', '1'))
        self.assertEqual([self.app.air_tree.item(i, 'values')[1] for i in ('0', '1')], ['吉芬塔', '夢羅克'])

    def test_selected_indexes_and_select_all(self):
        """selected_indexes 回傳由小到大的索引；Ctrl+A 選取清單上的每一筆。"""
        tree = self.app.chars_tree
        self.assertEqual(self.app.selected_indexes(tree), [])
        tree.selection_set(['3', '1'])
        self.assertEqual(self.app.selected_indexes(tree), [1, 3])
        # selected() 是清單上（畫面順序）選取的第一筆；角色清單照所屬帳號排序，所以是畫面上排在前面的那一筆。
        self.assertEqual(self.app.selected(tree), int(tree.selection()[0]))
        self.assertIn(self.app.selected(tree), (1, 3))
        self.assertEqual(self.app.select_all_rows(tree), 'break')
        self.assertEqual(self.app.selected_indexes(tree), [0, 1, 2, 3])
        for name, widget in self.trees().items():
            self.assertTrue(widget.bind('<Control-a>'), name)
            self.assertTrue(widget.bind('<Control-A>'), name)
        self.app.library_tree.selection_set(['tables:1', 'notes:0'])
        self.assertEqual(self.app.library_selection(), [('notes', 0), ('tables', 1)])
        self.assertEqual(self.app.library_selected(), ('notes', 0))

    def test_account_characters_list_covers_every_selected_account(self):
        """選取多個帳號時，下方列出每個選取帳號旗下的角色。"""
        self.app.accounts_tree.selection_set(['1', '2'])
        self.app.show_account_characters()
        names = [self.app.account_characters.item(iid, 'values')[0]
                 for iid in self.app.account_characters.get_children()]
        self.assertEqual(names, ['貓貓01', '貓貓02', '商人丙'])
        self.app.accounts_tree.selection_set([])
        self.app.show_account_characters()
        self.assertEqual(self.app.account_characters.get_children(), ())

    def test_edit_with_several_rows_selected_asks_for_only_one(self):
        """選取多筆時按「修改」：提示「請只選取一筆」，不開任何表單，資料不變。"""
        def no_form(*args, **options):
            """任何表單被開啟就讓測試失敗。"""
            raise AssertionError('選取多筆時不應該開啟表單')

        before = copy.deepcopy(self.data)
        self.app.accounts_tree.selection_set(['0', '1'])
        self.app.chars_tree.selection_set(['0', '1', '2'])
        self.app.air_tree.selection_set(['1', '2'])
        self.app.char_form = no_form
        self.app.route_form = no_form
        self.app.note_form = no_form
        self.app.make_rich_window = no_form
        self.app.open_table_editor = no_form
        cases = [(self.app.edit_account, ['notes:0', 'notes:1'], '2 筆'),
                 (self.app.edit_character, ['notes:0', 'notes:1'], '3 筆'),
                 (self.app.edit_route, ['notes:0', 'notes:1'], '2 筆'),
                 (self.app.edit_note, ['notes:0', 'notes:1'], '2 筆'),
                 (self.app.edit_table, ['tables:0', 'tables:1'], '2 筆'),
                 (self.app.edit_note, ['notes:0', 'tables:0', 'tables:1'], '3 筆'),
                 (self.app.open_table, ['tables:0', 'tables:1'], '2 筆'),
                 (self.app.open_library_item, ['notes:0', 'tables:1'], '2 筆'),
                 (lambda: self.app.copy_account(True), ['notes:0'], '2 筆')]
        with mock.patch.object(ro_notes, 'dialog', no_form):
            for action, library_rows, count in cases:
                with self.subTest(action=getattr(action, '__name__', 'copy_account')):
                    self.app.library_tree.selection_set(library_rows)
                    self.dialogs.calls.clear()
                    action()
                    self.assertEqual(self.dialogs.kinds(), ['showinfo'])
                    self.assertIn('請只選取一筆', self.dialogs.all_text())
                    self.assertIn(count, self.dialogs.all_text())
        self.assertEqual(self.data, before)
        self.assertEqual(self.app.table_editors, {})

    def test_edit_with_exactly_one_row_still_works(self):
        """清單改成多選之後，只選一筆時「修改」照常運作。"""
        self.app.accounts_tree.selection_set(['2'])
        fields = {'name': '倉庫帳號', 'login': 'store_login', 'password': 'store_secret', 'memo': '改過'}
        with mock.patch.object(ro_notes, 'dialog', return_value=fields):
            self.app.edit_account()
        self.assertEqual(self.data['accounts'][2]['memo'], '改過')
        self.app.air_tree.selection_set(['3'])
        self.app.route_form = lambda old=None: {'pilot': '貓貓01', 'destination': '夢羅克北', 'memo': ''}
        self.app.edit_route()
        self.assertEqual(self.data['routes'][3]['destination'], '夢羅克北')
        self.assertEqual(self.dialogs.calls, [])

    def test_pick_one(self):
        """pick_one：沒選取提示「請先選取」、選多筆提示「請只選取一筆」、剛好一筆回傳索引。"""
        tree = self.app.air_tree
        self.assertIsNone(self.app.pick_one(tree, '航點'))
        self.assertIn('請先選取要修改的航點', self.dialogs.all_text())
        self.dialogs.calls.clear()
        tree.selection_set(['0', '1', '2'])
        self.assertIsNone(self.app.pick_one(tree, '航點'))
        self.assertIn('請只選取一筆航點', self.dialogs.all_text())
        self.assertIn('3 筆', self.dialogs.all_text())
        self.dialogs.calls.clear()
        tree.selection_set(['2'])
        self.assertEqual(self.app.pick_one(tree, '航點'), 2)
        self.assertEqual(self.dialogs.calls, [])


class BulkDeleteTest(BulkCase):
    """批量刪除：只確認一次、先備份、結果與 v2.4 逐筆刪除相同。"""

    def check_like_v24(self, kind, tree, items, single_delete, delete_button):
        """對 items 的每一個非空子集合：在清單上選取、按刪除，確認結果與 v2.4 逐筆刪除完全相同。"""
        for chosen in subsets(items):
            with self.subTest(kind=kind, chosen=chosen):
                app = self.make_app(bulk_data())
                data = app.data
                before = copy.deepcopy(data)
                expected = v24_repeat(before, single_delete, chosen)
                if kind == 'library':
                    question = records.describe_delete(before, 'library', chosen)
                    rows = [key + ':' + str(index) for key, index in chosen]
                else:
                    question = records.describe_delete(before, kind, chosen)
                    rows = [str(index) for index in chosen]
                self.dialogs.calls.clear()
                getattr(app, tree).selection_set(rows)
                getattr(app, delete_button)()
                self.assertEqual(data, expected)
                self.assertEqual(self.read_file(ro_notes.VAULT), expected)
                self.assertEqual(self.dialogs.kinds(), ['askyesno'])
                self.assertEqual(self.dialogs.calls[0][1:], ('刪除確認', question))
                self.assertEqual(getattr(app, tree).selection(), ())
                backups = sorted(ro_notes.AUTO_BACKUPS.glob('pre_*.roenc'), key=ro_notes.pre_backup_order)
                self.assertEqual(self.read_file(backups[-1]), before)
                self.destroy_window(app.root)

    def test_bulk_delete_accounts_matches_repeated_single_deletes(self):
        """帳號：任何組合的批量刪除，資料都和 v2.4 一個一個刪相同（角色保留、連結清除、航空帳號清空）。"""
        self.check_like_v24('accounts', 'accounts_tree', [0, 1, 2], v24_delete_account, 'delete_account')

    def test_bulk_delete_characters_matches_repeated_single_deletes(self):
        """角色：任何組合的批量刪除，資料都和 v2.4 一個一個刪相同（航點保留）。"""
        self.check_like_v24('characters', 'chars_tree', [0, 1, 2, 3], v24_delete_character, 'delete_character')

    def test_bulk_delete_routes_matches_repeated_single_deletes(self):
        """航點：任何組合的批量刪除，資料都和 v2.4 一個一個刪相同。"""
        self.check_like_v24('routes', 'air_tree', [0, 1, 2, 3], v24_delete_route, 'delete_route')

    def test_bulk_delete_library_items_matches_repeated_single_deletes(self):
        """筆記與表格：任何組合（可以混選）的批量刪除，資料都和 v2.4 一個一個刪相同（分類清單不動）。"""
        items = [('notes', 0), ('notes', 1), ('tables', 0), ('tables', 1)]
        self.check_like_v24('library', 'library_tree', items, v24_delete_library, 'delete_library_item')

    def test_delete_accounts_details(self):
        """一次刪兩個帳號：只確認一次、只備份一次、只存檔一次；確認框不含帳號密碼；清單選取清空。"""
        self.app.accounts_tree.selection_set(['1', '2'])
        with mock.patch.object(self.app.vault, 'save', wraps=self.app.vault.save) as save:
            self.app.delete_account()
            self.assertEqual(save.call_count, 1)
        self.assertEqual(self.dialogs.kinds(), ['askyesno'])
        question = self.dialogs.texts('askyesno')[0]
        self.assertIn('2 個帳號', question)
        self.assertIn('航空帳號', question)
        self.assertIn('倉庫帳號', question)
        self.assertIn('3 隻', question)
        for secret in ('air_secret', 'store_secret', 'air_login', 'store_login'):
            self.assertNotIn(secret, question)
        self.assertEqual([a['name'] for a in self.data['accounts']], ['主帳號'])
        self.assertEqual([c['account'] for c in self.data['characters']], ['主帳號', '', '', ''])
        self.assertEqual(self.data['airline_account'], '')
        self.assertEqual(len(self.data['characters']), 4)
        backups = self.backup_names('pre_*.roenc')
        self.assertEqual(len(backups), 1)
        self.assertIn('刪除帳號', backups[0])
        self.assertEqual(self.app.accounts_tree.selection(), ())
        self.assertEqual(self.app.air_account.get(), '')

    def test_backup_is_taken_before_anything_is_deleted(self):
        """操作前備份在刪除與存檔之前：備份當下資料還完整，而且每種清單的備份標籤都不同。"""
        order = []
        real_backup = self.app.vault.backup_before
        real_save = self.app.vault.save

        def backup(tag):
            """記下備份當下還有幾筆資料，再做真正的備份。"""
            order.append(('backup', tag, len(self.data['accounts']), len(self.data['characters']),
                          len(self.data['routes']), len(self.data['notes']) + len(self.data['tables'])))
            return real_backup(tag)

        def save():
            """記下存檔這件事，再真的存檔。"""
            order.append(('save',))
            return real_save()

        self.app.vault.backup_before = backup
        self.app.vault.save = save
        self.app.accounts_tree.selection_set(['0', '1'])
        self.app.delete_account()
        self.app.chars_tree.selection_set(['0', '1'])
        self.app.delete_character()
        self.app.air_tree.selection_set(['0', '1', '2'])
        self.app.delete_route()
        self.app.library_tree.selection_set(['notes:0', 'tables:0'])
        self.app.delete_library_item()
        self.assertEqual(order, [('backup', '刪除帳號', 3, 4, 4, 4), ('save',),
                                 ('backup', '刪除角色', 1, 4, 4, 4), ('save',),
                                 ('backup', '刪除航點', 1, 2, 4, 4), ('save',),
                                 ('backup', '刪除筆記表格', 1, 2, 1, 4), ('save',)])
        self.assertEqual(self.dialogs.kinds(), ['askyesno'] * 4)
        self.assertEqual(len(self.backup_names('pre_*.roenc')), 4)

    def test_answering_no_changes_nothing(self):
        """批量刪除時在確認框按「否」：什麼都沒刪、沒有備份、選取還在。"""
        before_file = ro_notes.VAULT.read_bytes()
        before = copy.deepcopy(self.data)
        self.dialogs.yesno_default = False
        self.app.accounts_tree.selection_set(['0', '2'])
        self.app.chars_tree.selection_set(['1', '2'])
        self.app.air_tree.selection_set(['0', '1'])
        self.app.library_tree.selection_set(['notes:0', 'tables:1'])
        for action in (self.app.delete_account, self.app.delete_character, self.app.delete_route,
                       self.app.delete_library_item, self.app.delete_note, self.app.delete_table):
            action()
        self.assertEqual(self.dialogs.kinds(), ['askyesno'] * 6)
        self.assertEqual(self.data, before)
        self.assertEqual(ro_notes.VAULT.read_bytes(), before_file)
        self.assertEqual(self.backup_names('pre_*.roenc'), [])
        self.assertEqual(self.app.accounts_tree.selection(), ('0', '2'))
        self.assertEqual(self.app.library_tree.selection(), ('notes:0', 'tables:1'))

    def test_delete_characters_confirmation_mentions_photos_and_routes(self):
        """一次刪多隻角色：確認框寫出隻數、有照片的隻數與受影響的航點數；照片跟著消失。"""
        photo = real_photo()
        self.app.chars_tree.selection_set(['0', '1', '3'])
        self.app.delete_character()
        question = self.dialogs.texts('askyesno')[0]
        self.assertIn('3 隻角色', question)
        self.assertIn('2 隻有照片', question)
        self.assertIn('3 個航點會失去角色關聯', question)
        self.assertEqual([c['name'] for c in self.data['characters']], ['貓貓02'])
        self.assertEqual(len(self.data['routes']), 4)
        self.assertNotIn(photo['photo_file'], json.dumps(self.on_disk()))
        self.assertEqual(len(self.app.card_boxes), 1)

    def test_delete_records_returns_the_summary_from_records(self):
        """delete_records（不詢問）：回傳 records 的刪除摘要，並完成備份、存檔與重新整理。"""
        self.assertEqual(self.app.delete_records('accounts', [1, 1, 99]),
                         {'accounts': 1, 'characters_unlinked': 2, 'airline_cleared': True})
        self.assertEqual(self.app.delete_records('characters', [0, 3]), {'characters': 2, 'routes_orphaned': 1})
        self.assertIn('航點 4 個', self.app.stats.cget('text'))
        self.assertEqual(self.app.delete_records('routes', (0, 2)), {'routes': 2})
        self.assertIn('航點 2 個', self.app.stats.cget('text'))
        self.assertIn('筆記 2 篇', self.app.stats.cget('text'))
        self.assertEqual(self.app.delete_records('library', [('notes', 0), ('tables', 1)]), {'notes': 1, 'tables': 1})
        self.assertIn('筆記 1 篇', self.app.stats.cget('text'))
        self.assertEqual(self.dialogs.calls, [])
        self.assertEqual(len(self.backup_names('pre_*.roenc')), 4)
        self.assertEqual(self.on_disk(), self.data)
        self.assertEqual(len(self.app.accounts_tree.get_children()), 2)
        self.assertEqual(len(self.app.chars_tree.get_children()), 2)
        self.assertEqual(len(self.app.air_tree.get_children()), 2)
        self.assertEqual(self.app.library_tree.get_children(), ('notes:0', 'tables:0'))
        self.assertIn('角色 2 隻', self.app.stats.cget('text'))
        with self.assertRaises(KeyError):
            self.app.delete_records('unknown', [0])

    def test_confirm_and_delete_with_nothing_valid_only_hints(self):
        """要刪的項目都不存在（例如索引已經過期）：只提示，不詢問、不備份、不存檔。"""
        before_file = ro_notes.VAULT.read_bytes()
        for kind, indexes in (('accounts', [99]), ('characters', []), ('routes', [-1]),
                              ('library', [('notes', 50)])):
            with self.subTest(kind=kind):
                self.dialogs.calls.clear()
                self.assertIsNone(self.app.confirm_and_delete(kind, indexes))
                self.assertEqual(self.dialogs.kinds(), ['showinfo'])
        self.assertEqual(ro_notes.VAULT.read_bytes(), before_file)
        self.assertEqual(self.backup_names('pre_*.roenc'), [])

    def test_confirm_and_delete_returns_the_summary_or_none(self):
        """confirm_and_delete：按「是」回傳刪除摘要，按「否」回傳 None。"""
        self.dialogs.yesno_answers = [False, True]
        self.assertIsNone(self.app.confirm_and_delete('routes', [0, 1]))
        self.assertEqual(self.app.confirm_and_delete('routes', iter([0, 1])), {'routes': 2})
        self.assertEqual(len(self.data['routes']), 2)

    def test_delete_buttons_hint_when_nothing_is_selected(self):
        """沒有選取就按刪除：提示「請先選取」，不詢問。"""
        for action in (self.app.delete_account, self.app.delete_character, self.app.delete_route,
                       self.app.delete_library_item, self.app.delete_note, self.app.delete_table):
            with self.subTest(action=action.__name__):
                self.dialogs.calls.clear()
                action()
                self.assertEqual(self.dialogs.kinds(), ['showinfo'])
                self.assertIn('請先選取', self.dialogs.all_text())

    def test_bulk_library_delete_closes_only_the_editors_of_deleted_tables(self):
        """批量刪除筆記與表格：被刪的表格的編輯視窗先關閉（當下表格還在資料裡），其他表格的不受影響。"""
        first, second = self.data['tables']
        state = []
        doomed = FakeEditor(first, lambda: state.append((any(t is first for t in self.data['tables']),
                                                         self.backup_names('pre_*.roenc'))))
        other = FakeEditor(second)
        self.app.register_table_editor(doomed)
        self.app.register_table_editor(other)
        self.app.library_tree.selection_set(['notes:0', 'notes:1', 'tables:0'])
        self.app.delete_library_item()
        self.assertEqual(state, [(True, [])])
        self.assertEqual((doomed.closed, other.closed), (1, 0))
        self.assertIs(self.app.find_table_editor(second), other)
        self.assertIsNone(self.app.find_table_editor(first))
        self.assertEqual(self.data['notes'], [])
        self.assertEqual([t['name'] for t in self.data['tables']], ['價目表'])
        question = self.dialogs.texts('askyesno')[0]
        self.assertIn('3 筆資料', question)
        self.assertIn('筆記 2 篇', question)
        self.assertIn('表格 1 張', question)
        self.assertEqual(self.app.library_tree.get_children(), ('tables:0',))

    def test_deleting_both_tables_closes_both_editors(self):
        """一次刪兩張表格：兩個編輯視窗都關閉。"""
        editors = [FakeEditor(table) for table in self.data['tables']]
        for editor in editors:
            self.app.register_table_editor(editor)
        self.app.library_tree.selection_set(['tables:0', 'tables:1'])
        self.app.delete_table()
        self.assertEqual([editor.closed for editor in editors], [1, 1])
        self.assertEqual(self.app.table_editors, {})
        self.assertEqual(self.data['tables'], [])
        self.assertEqual(len(self.data['notes']), 2)

    def test_real_table_editor_is_closed_by_a_bulk_delete(self):
        """真正的表格編輯器開著時批量刪除那張表：視窗被關閉、登記表清空。"""
        editor = self.app.open_table_editor(self.data['tables'][0])
        self.addCleanup(self.destroy_window, editor.window)
        self.app.library_tree.selection_set(['notes:0', 'tables:0'])
        self.app.delete_library_item()
        self.assertFalse(editor.window.winfo_exists())
        self.assertEqual(self.app.table_editors, {})
        self.assertEqual([t['name'] for t in self.data['tables']], ['價目表'])

    def test_tables_about_to_be_deleted_uses_the_same_rules_as_records(self):
        """「哪些表格會被刪」與 records 的判斷相同：重複與無效的索引略過，而且不改動資料。"""
        first, second = self.data['tables']
        before = copy.deepcopy(self.data)
        items = [('tables', 1), ('tables', 1), ('tables', 7), ('notes', 0), ('tables', '0')]
        found = self.app.tables_about_to_be_deleted(items)
        self.assertEqual(len(found), 2)
        self.assertIs(found[0], first)
        self.assertIs(found[1], second)
        self.assertEqual(self.app.tables_about_to_be_deleted([('notes', 0), ('tables', -1)]), [])
        self.assertEqual(self.data, before)
        with self.assertRaises(ValueError):
            self.app.tables_about_to_be_deleted([('accounts', 0)])

    def test_delete_note_and_delete_table_only_touch_their_own_kind(self):
        """混選時 delete_note 只刪筆記、delete_table 只刪表格；選取裡沒有該類型時提示。"""
        self.app.library_tree.selection_set(['notes:0', 'notes:1', 'tables:1'])
        self.app.delete_note()
        self.assertEqual(self.data['notes'], [])
        self.assertEqual(len(self.data['tables']), 2)
        self.assertIn('2 篇筆記', self.dialogs.texts('askyesno')[0])
        self.assertEqual(self.app.library_tree.selection(), ('tables:1',))
        self.dialogs.calls.clear()
        self.app.delete_note()
        self.assertEqual(self.dialogs.kinds(), ['showinfo'])
        self.assertIn('請先選取要刪除的筆記', self.dialogs.all_text())
        self.dialogs.calls.clear()
        self.app.delete_table()
        self.assertEqual([t['name'] for t in self.data['tables']], ['素材表'])
        self.assertIn('1 張表格', self.dialogs.texts('askyesno')[0])

    def test_delete_table_with_a_mixed_selection_keeps_the_notes(self):
        """筆記與表格混選時按 delete_table：只刪表格（一次兩張），選到的筆記都還在。"""
        self.app.library_tree.selection_set(['notes:0', 'notes:1', 'tables:0', 'tables:1'])
        self.app.delete_table()
        self.assertEqual(self.data['tables'], [])
        self.assertEqual([n['title'] for n in self.data['notes']], ['打寶筆記', '雜記'])
        self.assertEqual(self.dialogs.kinds(), ['askyesno'])
        question = self.dialogs.texts('askyesno')[0]
        self.assertIn('2 張表格', question)
        self.assertNotIn('筆記', question)
        self.assertEqual(self.app.library_tree.selection(), ('notes:0', 'notes:1'))
        self.assertEqual(self.on_disk()['notes'], self.data['notes'])

    def test_delete_library_items_reports_whether_it_deleted(self):
        """delete_library_items：真的刪了回傳 True，使用者取消回傳 False。"""
        self.dialogs.yesno_answers = [False, True]
        self.assertFalse(self.app.delete_library_items([('notes', 0)]))
        self.assertEqual(len(self.data['notes']), 2)
        self.assertTrue(self.app.delete_library_items([('notes', 0), ('tables', 0)]))
        self.assertEqual((len(self.data['notes']), len(self.data['tables'])), (1, 1))

    def test_filtered_list_only_deletes_what_is_selected(self):
        """清單有搜尋條件時批量刪除：刪的是選取的那幾筆（用資料的索引，不是畫面上的第幾列）。"""
        self.app.air_search.set('貓貓01')
        self.assertEqual(self.app.air_tree.get_children(), ('0', '3'))
        self.app.select_all_rows(self.app.air_tree)
        self.app.delete_route()
        self.assertEqual([r['destination'] for r in self.data['routes']], ['吉芬塔', '首都'])
        self.assertEqual(self.app.air_tree.get_children(), ())
        self.app.library_query.set('表')
        self.assertEqual(self.app.library_tree.get_children(), ('tables:0', 'tables:1'))
        self.app.select_all_rows(self.app.library_tree)
        self.app.delete_library_item()
        self.assertEqual(self.data['tables'], [])
        self.assertEqual(len(self.data['notes']), 2)

    def test_failed_backup_only_warns_and_the_bulk_delete_continues(self):
        """操作前備份失敗：只提醒一次，批量刪除照常進行。"""
        self.app.chars_tree.selection_set(['2', '3'])
        with mock.patch.object(self.app.vault, 'backup_before', side_effect=OSError(28, 'No space left')):
            self.app.delete_character()
        self.assertEqual(self.dialogs.kinds(), ['askyesno', 'showwarning'])
        self.assertEqual([c['name'] for c in self.data['characters']], ['劍士甲', '貓貓01'])


# ---------------------------------------------------------------------------
# 批量新增航點（規格第 10 節）
# ---------------------------------------------------------------------------

ROUTES_TEXT = '斐揚\n吉芬\t魔法之都\n\n艾爾帕蘭,鐘塔\n   \n古城，二樓\n,只有備註\n'


class BulkRoutesTest(BulkCase):
    """批量新增航點：選一名角色、貼上多行文字，每行一筆。"""

    def test_add_routes_appends_one_route_per_line(self):
        """每行變成一個航點（規則在 records.parse_routes_text），加在最後、只存檔一次，並選取新增的航點。"""
        before = copy.deepcopy(self.data['routes'])
        parsed = records.parse_routes_text(ROUTES_TEXT)
        self.assertEqual(len(parsed), 4)
        with mock.patch.object(self.app.vault, 'save', wraps=self.app.vault.save) as save:
            self.assertEqual(self.app.add_routes('貓貓02', ROUTES_TEXT), 4)
            self.assertEqual(save.call_count, 1)
        self.assertEqual(self.data['routes'][:4], before)
        self.assertEqual(self.data['routes'][4:], [
            {'pilot': '貓貓02', 'destination': '斐揚', 'memo': ''},
            {'pilot': '貓貓02', 'destination': '吉芬', 'memo': '魔法之都'},
            {'pilot': '貓貓02', 'destination': '艾爾帕蘭', 'memo': '鐘塔'},
            {'pilot': '貓貓02', 'destination': '古城', 'memo': '二樓'}])
        self.assertEqual(self.data['routes'][4:], [dict(pilot='貓貓02', **item) for item in parsed])
        self.assertEqual(self.on_disk()['routes'], self.data['routes'])
        self.assertEqual(self.app.air_tree.selection(), ('4', '5', '6', '7'))
        self.assertEqual(self.app.air_tree.item('5', 'values'), ('貓貓02', '吉芬', '魔法之都'))
        self.assertIn('4 個航點', self.app.status.get())
        self.assertIn('航點 8 個', self.app.stats.cget('text'))
        self.assertEqual(self.dialogs.calls, [])
        self.assertEqual(self.backup_names('pre_*.roenc'), [])

    def test_add_routes_does_nothing_for_bad_input(self):
        """沒選角色、角色不在名單裡、或沒有任何目的地：回傳 0，不存檔，資料不變。"""
        before_file = ro_notes.VAULT.read_bytes()
        before = copy.deepcopy(self.data)
        for pilot, text in (('', '斐揚'), (None, '斐揚'), ('貓貓01', ''), ('貓貓01', '\n  \n,備註\n'),
                            ('劍士甲', '斐揚'), ('不存在的角色', '斐揚')):
            with self.subTest(pilot=pilot, text=text):
                self.assertEqual(self.app.add_routes(pilot, text), 0)
        self.assertEqual(self.data, before)
        self.assertEqual(ro_notes.VAULT.read_bytes(), before_file)

    def test_validate_bulk_routes_messages(self):
        """檢查輸入：各種問題有各自的說明；沒問題回傳 None。"""
        check = self.app.validate_bulk_routes
        self.assertIn('請先選擇角色', check('', '斐揚'))
        self.assertIn('不在可以選的名單', check('劍士甲', '斐揚'))
        self.assertIn('沒有可以新增的航點', check('貓貓01', ' \n'))
        self.assertIsNone(check('貓貓01', '斐揚'))
        self.assertIsNone(check(' 貓貓01 ', '斐揚\t備註'))

    def test_new_routes_hidden_by_the_search_are_still_added(self):
        """航點清單有搜尋條件時：新航點照樣加進資料，看得到的才會被選取。"""
        self.app.air_search.set('斐揚')
        self.assertEqual(self.app.add_routes('貓貓01', '斐揚\n吉芬'), 2)
        self.assertEqual(len(self.data['routes']), 6)
        self.assertEqual(self.app.air_tree.get_children(), ('4',))
        self.assertEqual(self.app.air_tree.selection(), ('4',))

    def test_pilots_come_from_the_airline_account(self):
        """可以選的角色來自 records.airline_pilots：有航空帳號時只有它的角色，沒有時是全部角色。"""
        self.assertEqual(self.app.route_pilot_choices(), records.airline_pilots(self.data))
        self.assertEqual(self.app.add_routes('商人丙', '斐揚'), 0)
        self.data['airline_account'] = ''
        self.assertEqual(self.app.route_pilot_choices(), ['劍士甲', '商人丙', '貓貓01', '貓貓02'])
        self.assertEqual(self.app.add_routes('商人丙', '斐揚'), 1)
        self.assertEqual(self.data['routes'][-1], {'pilot': '商人丙', 'destination': '斐揚', 'memo': ''})

    def test_bulk_form_through_the_real_window(self):
        """真正的表單：角色下拉是航空帳號的角色；沒填好時原因顯示在表單裡、內容還在；填好後新增。"""
        seen = {}

        def script(win):
            """先空著按新增，再貼文字不選角色按新增，最後選角色按新增。"""
            seen['title'] = win.title()
            pilot = widgets_of(win, ttk.Combobox)[0]
            text = widgets_of(win, tk.Text)[0]
            seen['choices'] = list(pilot['values'])
            seen['state'] = str(pilot.cget('state'))
            seen['pilot'] = pilot.get()
            seen['before'] = shown_messages(win)
            press(win, '新增')
            seen['open1'] = bool(win.winfo_exists())
            seen['message1'] = shown_messages(win)
            text.insert('1.0', ROUTES_TEXT)
            press(win, '新增')
            seen['open2'] = bool(win.winfo_exists())
            seen['message2'] = shown_messages(win)
            seen['kept'] = text.get('1.0', 'end-1c')
            pilot.set('貓貓01')
            press(win, '新增')
            seen['closed'] = not win.winfo_exists()

        self.play_user(self.app, script)
        self.app.bulk_add_routes()
        self.assertEqual(seen['title'], BULK_TITLE)
        self.assertEqual(seen['choices'], records.airline_pilots(self.data))
        self.assertEqual(seen['choices'], ['貓貓01', '貓貓02'])
        self.assertEqual(seen['state'], 'readonly')
        self.assertEqual(seen['pilot'], '')
        self.assertEqual(seen['before'], [])
        self.assertTrue(seen['open1'])
        self.assertEqual(len(seen['message1']), 1)
        self.assertIn('請先選擇角色', seen['message1'][0])
        self.assertTrue(seen['open2'])
        self.assertIn('請先選擇角色', seen['message2'][0])
        self.assertEqual(seen['kept'], ROUTES_TEXT)
        self.assertTrue(seen['closed'])
        self.assertEqual([r['destination'] for r in self.data['routes'][4:]], ['斐揚', '吉芬', '艾爾帕蘭', '古城'])
        self.assertEqual({r['pilot'] for r in self.data['routes'][4:]}, {'貓貓01'})
        self.assertEqual(self.on_disk()['routes'], self.data['routes'])
        self.assertEqual(self.dialogs.calls, [])

    def test_bulk_form_with_no_destination_stays_open(self):
        """選了角色但沒有任何目的地：表單不關，說明每行要有目的地；按取消後什麼都沒新增。"""
        seen = {}

        def script(win):
            """選角色、只貼空行，按新增，然後取消。"""
            widgets_of(win, ttk.Combobox)[0].set('貓貓02')
            widgets_of(win, tk.Text)[0].insert('1.0', '\n\n   \n')
            press(win, '新增')
            seen['open'] = bool(win.winfo_exists())
            seen['message'] = shown_messages(win)
            press(win, '取消')

        before = copy.deepcopy(self.data)
        self.play_user(self.app, script)
        self.app.bulk_add_routes()
        self.assertTrue(seen['open'])
        self.assertIn('沒有可以新增的航點', seen['message'][0])
        self.assertEqual(self.data, before)

    def test_single_pilot_is_preselected(self):
        """只有一名角色可以選時，表單直接幫忙選好。"""
        self.data['characters'][2]['account'] = '主帳號'
        seen = {}

        def script(win):
            """看一下預選的角色，貼一行就新增。"""
            seen['pilot'] = widgets_of(win, ttk.Combobox)[0].get()
            widgets_of(win, tk.Text)[0].insert('1.0', '斐揚')
            press(win, '新增')

        self.play_user(self.app, script)
        self.app.bulk_add_routes()
        self.assertEqual(seen['pilot'], '貓貓01')
        self.assertEqual(self.data['routes'][-1], {'pilot': '貓貓01', 'destination': '斐揚', 'memo': ''})

    def test_bulk_form_explains_when_there_is_nobody_to_choose(self):
        """沒有角色可以選（航空帳號底下沒有角色，或根本沒有角色）：說明原因，不開表單。"""
        for character in self.data['characters']:
            character['account'] = '主帳號'
        self.assertIsNone(self.app.bulk_routes_form())
        self.assertEqual(self.dialogs.kinds(), ['showinfo'])
        self.assertIn('航空帳號', self.dialogs.all_text())
        self.dialogs.calls.clear()
        self.data['characters'].clear()
        self.data['airline_account'] = ''
        self.app.bulk_add_routes()
        self.assertEqual(self.dialogs.kinds(), ['showinfo'])
        self.assertIn('新增角色', self.dialogs.all_text())
        self.assertEqual(len(self.data['routes']), 4)

    def test_airline_page_has_the_bulk_button(self):
        """貓貓航空分頁有「批量新增航點」按鈕，而且接在 bulk_add_routes 上。"""
        labels = button_labels(self.app.pages['貓貓航空﹉∥'])
        for label in ('新增航點', '批量新增航點', '修改航點', '刪除航點'):
            self.assertEqual(labels.count(label), 1, label)
        called = []
        self.app.bulk_routes_form = lambda: called.append('form') or {'pilot': '貓貓01', 'text': '斐揚'}
        press(self.app.pages['貓貓航空﹉∥'], '批量新增航點')
        self.assertEqual(called, ['form'])
        self.assertEqual(self.data['routes'][-1]['destination'], '斐揚')

    def test_cancelled_bulk_form_adds_nothing(self):
        """在表單按取消：不新增、不存檔。"""
        before_file = ro_notes.VAULT.read_bytes()
        self.app.root.wait_window = lambda win: press(win, '取消')
        self.app.bulk_add_routes()
        self.assertEqual(len(self.data['routes']), 4)
        self.assertEqual(ro_notes.VAULT.read_bytes(), before_file)


# ---------------------------------------------------------------------------
# 這個測試檔本身的規則
# ---------------------------------------------------------------------------

class SelfCheckTest(unittest.TestCase):
    """專案規則：每個函式都要有繁體中文的說明；檔案是 UTF-8、LF。"""

    def test_every_function_here_has_a_chinese_docstring(self):
        """這個測試檔裡的每個類別、函式與測試方法都有中文說明。"""
        tree = ast.parse(THIS_FILE.read_text(encoding='utf-8'))
        missing = [node.name for node in ast.walk(tree)
                   if isinstance(node, (ast.FunctionDef, ast.ClassDef))
                   and not has_chinese(ast.get_docstring(node))]
        self.assertEqual(missing, [])

    def test_file_is_utf8_with_lf_line_endings(self):
        """檔案是 UTF-8（沒有 BOM），換行是 LF。"""
        raw = THIS_FILE.read_bytes()
        self.assertFalse(raw.startswith(b'\xef\xbb\xbf'))
        self.assertNotIn(b'\r', raw)
        raw.decode('utf-8')


if __name__ == '__main__':
    unittest.main()
