# -*- coding: utf-8 -*-
"""筆記編輯區的測試（D-19～D-22）：載入後不能復原成空白、圖片後不多出空行、
載入既有圖片不重新編碼、新圖先縮小，以及沒改過的筆記存檔後圖片資料完全相同。"""
import sys
from pathlib import Path
import base64
import copy
import io
import json
import tkinter as tk
import unittest
from unittest import mock

from PIL import Image

# 不論用哪一種方式執行測試，都找得到同資料夾的 ro_support。
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ro_support import TkCase
import images
import ro_notes


def png_v24(color=(200, 30, 30), size=(60, 40)):
    """用 v2.4 的方式（RGB、PNG、optimize）把一張圖編碼成 base64。"""
    buffer = io.BytesIO()
    Image.new('RGB', size, color).save(buffer, format='PNG', optimize=True)
    return base64.b64encode(buffer.getvalue()).decode('ascii')


def jpeg_blob(color=(20, 120, 220), size=(80, 50)):
    """把一張圖編碼成 JPEG 的 base64（v2.8 新圖的格式）。"""
    buffer = io.BytesIO()
    Image.new('RGB', size, color).save(buffer, format='JPEG', quality=88)
    return base64.b64encode(buffer.getvalue()).decode('ascii')


def sample_blocks():
    """一篇圖文筆記的區塊：文字、v2.4 的 PNG、帶樣式的文字、JPEG、結尾文字。"""
    return [
        {'type': 'text', 'text': '第一段\n這裡有兩行\n', 'tags': []},
        {'type': 'image', 'data': png_v24()},
        {'type': 'text', 'text': '\n', 'tags': []},
        {'type': 'text', 'text': '粗體標題', 'tags': ['bold', 'heading']},
        {'type': 'text', 'text': '\n玫瑰色的字', 'tags': ['rose']},
        {'type': 'image', 'data': jpeg_blob()},
        {'type': 'text', 'text': '\n結尾', 'tags': []},
    ]


class NoteBodyCase(TkCase):
    """共用：在隱藏的主視窗上建立一個 Text 元件與 NoteBody。"""

    def make_body(self, note=None):
        """建立編輯區；note 有給就先載入。回傳 (NoteBody, Text)。"""
        text = tk.Text(self.root, undo=True)
        self.addCleanup(text.destroy)
        body = ro_notes.NoteBody(text)
        if note is not None:
            body.load(note)
        return body, text


class RoundTripTest(NoteBodyCase):
    """沒改過的筆記：開啟再存檔，內容完全相同。"""

    def test_unmodified_note_round_trips_identically(self):
        """區塊清單完全相同；圖片區塊是原本的同一個物件，資料字串一個字都沒變。"""
        blocks = sample_blocks()
        original = copy.deepcopy(blocks)
        body, _text = self.make_body({'title': 't', 'blocks': blocks})
        saved = body.blocks()
        self.assertEqual(saved, original)
        self.assertEqual(json.dumps(saved, ensure_ascii=False), json.dumps(original, ensure_ascii=False))
        for position in (1, 5):
            self.assertIs(saved[position], blocks[position])
            self.assertIs(saved[position]['data'], blocks[position]['data'])
            self.assertEqual(saved[position]['data'].encode('ascii'), original[position]['data'].encode('ascii'))
        self.assertEqual(ro_notes.NoteBody.plain_text(saved), '第一段\n這裡有兩行\n\n粗體標題\n玫瑰色的字\n結尾')

    def test_repeated_open_and_save_never_adds_blank_lines(self):
        """D-20：同一篇筆記反覆開啟、存檔五次，內容不會多出任何換行。"""
        blocks = sample_blocks()
        original = copy.deepcopy(blocks)
        for _ in range(5):
            body, _text = self.make_body({'blocks': blocks})
            blocks = body.blocks()
        self.assertEqual(blocks, original)

    def test_loading_does_not_reencode_images(self):
        """D-21：載入既有圖片時只解碼來顯示，不呼叫任何編碼函式，也不重新存成 PNG。"""
        blocks = sample_blocks()
        boom = AssertionError('載入時不應該重新編碼圖片')
        with mock.patch.object(images, 'encode_png', side_effect=boom), \
                mock.patch.object(images, 'encode_jpeg', side_effect=boom), \
                mock.patch.object(images, 'prepare_note_image', side_effect=boom), \
                mock.patch.object(Image.Image, 'save', side_effect=boom):
            body, _text = self.make_body({'blocks': blocks})
            saved = body.blocks()
        self.assertEqual(len(body.photos), 2)
        self.assertEqual(saved, sample_blocks())

    def test_image_bytes_survive_the_vault_round_trip(self):
        """開啟含圖片的筆記、不修改就儲存、寫進資料檔再讀回：圖片資料與原本完全相同。"""
        note = {'title': '圖文', 'category': '攻略', 'body': '', 'blocks': sample_blocks(), 'pinned': True}
        original = copy.deepcopy(note)
        app = self.make_app({'notes': [note]})
        stored = app.data['notes'][0]
        body, _text = self.make_body(stored)
        parts = body.blocks()
        fields = {'category': stored['category'], 'title': stored['title'],
                  'body': ro_notes.NoteBody.plain_text(parts), 'blocks': parts}
        app.apply_note(fields, 0)
        reread = self.read_file(ro_notes.VAULT)['notes'][0]
        self.assertEqual(reread['blocks'], original['blocks'])
        self.assertEqual(reread['blocks'][1]['data'], original['blocks'][1]['data'])
        self.assertEqual(reread['blocks'][5]['data'], original['blocks'][5]['data'])
        self.assertTrue(reread['pinned'])

    def test_legacy_plain_text_note(self):
        """舊版純文字筆記（沒有 blocks）直接顯示 body，存檔後變成一個文字區塊。"""
        body, text = self.make_body({'title': '舊', 'body': '第一行\n第二行'})
        self.assertEqual(text.get('1.0', 'end-1c'), '第一行\n第二行')
        self.assertEqual(body.blocks(), [{'type': 'text', 'text': '第一行\n第二行', 'tags': []}])

    def test_empty_note_has_no_blocks(self):
        """空白筆記存檔後沒有任何區塊（與 v2.4 相同）。"""
        body, _text = self.make_body({})
        self.assertEqual(body.blocks(), [])
        self.assertEqual(ro_notes.NoteBody.plain_text([]), '')

    def test_text_styles_round_trip(self):
        """文字樣式（粗體、大標題、玫瑰色）依原本的範圍還原；不認得的樣式名稱被忽略。"""
        blocks = [{'type': 'text', 'text': '普通', 'tags': []},
                  {'type': 'text', 'text': '粗體', 'tags': ['bold']},
                  {'type': 'text', 'text': '兩種', 'tags': ['bold', 'rose']},
                  {'type': 'text', 'text': '怪樣式', 'tags': ['sel', 'unknown']}]
        body, text = self.make_body({'blocks': blocks})
        self.assertEqual(text.get('1.0', 'end-1c'), '普通粗體兩種怪樣式')
        self.assertNotIn('bold', text.tag_names('1.0'))
        self.assertIn('bold', text.tag_names('1.2'))
        self.assertIn('rose', text.tag_names('1.4'))
        self.assertNotIn('rose', text.tag_names('1.2'))
        self.assertEqual([tag for tag in text.tag_names('1.6') if tag in body.STYLE_TAGS], [])
        saved = body.blocks()
        self.assertEqual(saved[:3], blocks[:3])
        self.assertEqual(saved[3], {'type': 'text', 'text': '怪樣式', 'tags': []})


class UndoTest(NoteBodyCase):
    """D-19：開啟筆記後按 Ctrl+Z 不會把整篇清空。"""

    def test_undo_right_after_loading_changes_nothing(self):
        """載入完成後復原堆疊是空的：復原不會動到內容，「已修改」旗標也是關的。"""
        body, text = self.make_body({'blocks': sample_blocks()})
        before = text.get('1.0', 'end-1c')
        self.assertTrue(before)
        self.assertFalse(text.edit_modified())
        with self.assertRaises(tk.TclError):
            text.edit_undo()
        self.assertEqual(text.get('1.0', 'end-1c'), before)
        self.assertEqual(body.blocks(), sample_blocks())

    def test_undo_only_reverts_what_the_user_typed(self):
        """使用者自己打的字可以復原，但只回到剛載入的樣子，不會更前面。"""
        body, text = self.make_body({'body': '原本的內容'})
        text.insert('end', '新打的字')
        text.edit_separator()
        text.edit_undo()
        self.assertEqual(text.get('1.0', 'end-1c'), '原本的內容')
        with self.assertRaises(tk.TclError):
            text.edit_undo()
        self.assertEqual(text.get('1.0', 'end-1c'), '原本的內容')


def stored_image(block):
    """讀出 v2.9 圖片區塊所指的圖片檔（data/images 裡），回傳 PIL.Image。"""
    return images.decode_bytes(ro_notes.read_image_file(block['file']))


class NewImageTest(NoteBodyCase):
    """D-22：新插入的圖片先縮小再入庫（v2.9 起存成 data/images 裡的圖片檔）；既有的圖片不動。"""

    def test_new_image_goes_through_prepare_note_image(self):
        """新圖交給 images.prepare_note_image_bytes 處理，存成圖片檔，區塊裡只記檔名。"""
        body, _text = self.make_body({})
        picture = Image.new('RGB', (3000, 1500), (10, 200, 90))
        with mock.patch.object(images, 'prepare_note_image_bytes',
                               wraps=images.prepare_note_image_bytes) as prepare:
            block = body.insert_new_image(picture)
        self.assertEqual(prepare.call_count, 1)
        self.assertEqual(sorted(block), ['file', 'type'])
        self.assertEqual(block['type'], 'image')
        self.assertTrue(ro_notes.is_image_name(block['file']))
        self.assertTrue(block['file'].endswith('.jpg'))
        raw = ro_notes.read_image_file(block['file'])
        self.assertEqual(raw[:3], b'\xff\xd8\xff')
        stored = stored_image(block)
        self.assertEqual(max(stored.size), images.NOTE_MAX_SIDE)
        self.assertEqual(stored.size, (1600, 800))
        self.assertLess(len(raw), 150_000)
        saved = body.blocks()
        self.assertIs(saved[0], block)

    def test_small_image_is_not_enlarged(self):
        """比上限小的圖不會被放大。"""
        body, _text = self.make_body({})
        block = body.insert_new_image(Image.new('RGB', (300, 200), 'navy'))
        self.assertEqual(stored_image(block).size, (300, 200))

    def test_new_image_accepts_file_bytes(self):
        """新圖可以來自檔案內容（位元組）或檔案路徑。"""
        buffer = io.BytesIO()
        Image.new('RGB', (120, 90), 'orange').save(buffer, format='PNG')
        body, _text = self.make_body({})
        block = body.insert_new_image(buffer.getvalue())
        self.assertEqual(stored_image(block).size, (120, 90))
        path = self.base / 'shot.png'
        path.write_bytes(buffer.getvalue())
        second = body.insert_new_image(str(path))
        self.assertEqual(stored_image(second).size, (120, 90))
        # 同一張圖插入兩次：圖片檔只存一份（檔名就是內容的雜湊）。
        self.assertEqual(second['file'], block['file'])
        self.assertEqual(len(list(ro_notes.images_dir().iterdir())), 1)
        self.assertEqual([part['type'] for part in body.blocks()], ['image', 'text', 'image', 'text'])

    def test_one_newline_after_a_new_image_and_no_more_on_reopen(self):
        """插入新圖時在後面補一個換行（只有這一次）；之後再開啟、存檔都不會再增加。"""
        body, text = self.make_body({'body': '前面'})
        text.mark_set('insert', 'end-1c')
        block = body.insert_new_image(Image.new('RGB', (50, 50), 'green'))
        first = body.blocks()
        self.assertEqual(first, [{'type': 'text', 'text': '前面', 'tags': []}, block,
                                 {'type': 'text', 'text': '\n', 'tags': []}])
        again, _text = self.make_body({'blocks': first})
        self.assertEqual(again.blocks(), first)

    def test_existing_images_are_untouched_when_adding_a_new_one(self):
        """加入新圖不會改動筆記裡原有的圖片資料。"""
        blocks = sample_blocks()
        original = copy.deepcopy(blocks)
        body, text = self.make_body({'blocks': blocks})
        text.mark_set('insert', 'end-1c')
        body.insert_new_image(Image.new('RGB', (2400, 2400), 'purple'))
        saved = body.blocks()
        self.assertEqual(saved[:7], original)
        self.assertEqual(saved[7]['type'], 'image')
        self.assertEqual(stored_image(saved[7]).size, (1600, 1600))

    def test_bad_image_is_rejected_and_nothing_is_inserted(self):
        """不是圖片、損毀或太大的圖丟 ValueError，編輯區維持原狀。"""
        body, text = self.make_body({'body': '內容'})
        for source in (b'this is not an image', b'', str(self.base / 'missing.png')):
            with self.subTest(source=source):
                with self.assertRaises(ValueError):
                    body.insert_new_image(source)
        self.assertEqual(body.blocks(), [{'type': 'text', 'text': '內容', 'tags': []}])
        self.assertEqual(text.get('1.0', 'end-1c'), '內容')

    def test_deleting_an_image_removes_its_block(self):
        """使用者在編輯區把圖片刪掉，存檔後那個圖片區塊就不在了，其他內容不受影響。"""
        blocks = sample_blocks()
        body, text = self.make_body({'blocks': blocks})
        position = None
        for kind, _value, index in text.dump('1.0', 'end-1c', image=True):
            if kind == 'image':
                position = index
                break
        text.delete(position)
        saved = body.blocks()
        self.assertEqual([part['type'] for part in saved].count('image'), 1)
        self.assertIs(saved[-2], blocks[5])


class UnreadableBlockTest(NoteBodyCase):
    """看不懂或解不開的區塊：顯示佔位標籤，資料保留到存檔（v2.4 會把它們丟掉）。"""

    def test_corrupt_image_data_is_preserved(self):
        """圖片資料損毀：畫面顯示「圖片無法顯示」，存檔時原本的區塊原樣寫回。"""
        broken = [{'type': 'image', 'data': 'not-base64-@@@'},
                  {'type': 'image', 'data': base64.b64encode(b'garbage bytes').decode('ascii')},
                  {'type': 'image'}]
        blocks = [{'type': 'text', 'text': '前', 'tags': []}] + broken + [{'type': 'text', 'text': '後', 'tags': []}]
        original = copy.deepcopy(blocks)
        body, text = self.make_body({'blocks': blocks})
        self.assertEqual(body.photos, {})
        labels = [child.cget('text') for child in text.winfo_children()]
        self.assertEqual(len(labels), 3)
        self.assertTrue(all('圖片無法顯示' in label for label in labels))
        saved = body.blocks()
        self.assertEqual(saved, original)
        for position in (1, 2, 3):
            self.assertIs(saved[position], blocks[position])

    def test_unknown_block_types_are_preserved(self):
        """不認得的區塊類型（例如未來版本新增的）不會在存檔時消失。"""
        blocks = [{'type': 'text', 'text': '甲', 'tags': []},
                  {'type': 'checklist', 'items': ['a', 'b']},
                  {'type': 'text', 'text': '乙', 'tags': []}]
        body, _text = self.make_body({'blocks': blocks})
        self.assertEqual(body.blocks(), blocks)

    def test_extra_keys_on_image_blocks_are_preserved(self):
        """圖片區塊上多出來的鍵（例如說明文字）也原樣保留。"""
        blocks = [{'type': 'image', 'data': png_v24(), 'caption': '地圖', 'width': 60}]
        body, _text = self.make_body({'blocks': blocks})
        saved = body.blocks()
        self.assertEqual(saved, [{'type': 'image', 'data': blocks[0]['data'], 'caption': '地圖', 'width': 60}])

    def test_text_is_not_merged_across_a_preserved_block(self):
        """佔位標籤前後的文字不會被合併成一塊，順序維持不變。"""
        blocks = [{'type': 'text', 'text': '甲', 'tags': []},
                  {'type': 'image', 'data': 'broken'},
                  {'type': 'text', 'text': '乙', 'tags': []}]
        body, _text = self.make_body({'blocks': blocks})
        self.assertEqual([part.get('text') for part in body.blocks()], ['甲', None, '乙'])


if __name__ == '__main__':
    unittest.main()
