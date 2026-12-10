# -*- coding: utf-8 -*-
"""真正的表單與筆記視窗的測試：視窗全程隱藏，由測試「假扮使用者」填欄位、按按鈕。

程式原本會等使用者關閉視窗（wait_window）；測試把這一步換成立刻執行的劇本，
所以不會等待任何人、也不會有視窗出現。涵蓋 D-17（表單內提示、不關閉）、D-18（職業選單）、
D-19～D-22（筆記編輯視窗）、D-29（航空角色下拉）與主密碼、備份的對話流程。"""
import sys
from pathlib import Path
import base64
import copy
import io
import tkinter as tk
import unittest
import zipfile
from tkinter import ttk
from unittest import mock

from PIL import Image

# 不論用哪一種方式執行測試，都找得到同資料夾的 ro_support。
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ro_support import (TkCase, HiddenToplevel, PASSWORD, by_row, choose, press, set_text,
                        shown_messages, widgets_of)
from test_app_edits import sample_data
import images
import ro_notes


def png_bytes(size=(64, 48), color='teal'):
    """產生一張小 PNG 的檔案內容。"""
    buffer = io.BytesIO()
    Image.new('RGB', size, color).save(buffer, format='PNG', optimize=True)
    return buffer.getvalue()


class FormsCase(TkCase):
    """共用：用假資料建立 App。"""

    def setUp(self):
        """建立 App。"""
        super().setUp()
        self.app = self.make_app(sample_data())
        self.data = self.app.data

    def on_disk(self):
        """回傳目前資料檔裡的資料。"""
        return self.read_file(ro_notes.VAULT)


class TestSafetyNetTest(FormsCase):
    """測試本身的保險：沒有劇本時，表單不會跳出來等人，而是讓測試直接失敗。"""

    def test_waiting_for_the_user_fails_instead_of_blocking(self):
        """沒有安排劇本就開啟表單：等待使用者的呼叫會丟出錯誤，視窗也是隱藏的。"""
        self.assertIs(ro_notes.tk.Toplevel, HiddenToplevel)
        with self.assertRaises(AssertionError):
            self.root.wait_window(self.root)
        with self.assertRaises(AssertionError):
            self.root.mainloop()
        before = set(self.app.root.winfo_children())
        with self.assertRaises(AssertionError):
            self.app.route_form()
        opened = [child for child in self.app.root.winfo_children() if child not in before]
        self.assertEqual(len(opened), 1)
        self.assertIsInstance(opened[0], HiddenToplevel)
        self.assertEqual(opened[0].state(), 'withdrawn')
        with self.assertRaises(AssertionError):
            ro_notes.dialog(self.app.root, '測試', [('name', '名稱')])


class CharacterFormTest(FormsCase):
    """角色表單（D-17、D-18、D-23）。"""

    def test_blank_name_keeps_the_form_open(self):
        """新增角色：預設階段有職業可選；名稱空白按儲存時表單不關、訊息顯示在表單裡；填好後才儲存。"""
        seen = {}

        def script(win):
            """先不填名稱就按儲存，再填名稱按儲存。"""
            entries = by_row(widgets_of(win, ttk.Entry))
            combos = by_row(widgets_of(win, ttk.Combobox))
            seen['group'] = combos[2].get()
            seen['job'] = combos[3].get()
            seen['jobs'] = list(combos[3]['values'])
            seen['before'] = shown_messages(win)
            press(win, '儲存')
            seen['still_open'] = bool(win.winfo_exists())
            seen['messages'] = shown_messages(win)
            set_text(entries[0], '新角色')
            press(win, '儲存')
            seen['closed'] = not win.winfo_exists()

        self.play_user(self.app, script)
        self.app.add_character()
        self.assertEqual(seen['group'], '初心者')
        self.assertEqual(seen['job'], '初心者')
        self.assertIn('初心者', seen['jobs'])
        self.assertEqual(seen['before'], [])
        self.assertTrue(seen['still_open'])
        self.assertEqual(len(seen['messages']), 1)
        self.assertIn('角色名稱', seen['messages'][0])
        self.assertTrue(seen['closed'])
        added = self.data['characters'][-1]
        self.assertEqual(len(self.data['characters']), 4)
        self.assertEqual((added['name'], added['job'], added['job_group'], added['server'], added['account']),
                         ('新角色', '初心者', '初心者', '查爾斯', ''))
        self.assertEqual(self.on_disk()['characters'][-1], added)
        self.assertEqual(self.dialogs.calls, [])

    def test_duplicate_name_is_refused_inside_the_form(self):
        """名稱與別的角色相同：表單裡提示、不關閉；按取消後什麼都沒新增。"""
        seen = {}

        def script(win):
            """填一個已經存在的名稱按儲存，然後取消。"""
            entries = by_row(widgets_of(win, ttk.Entry))
            set_text(entries[0], '貓貓01')
            press(win, '儲存')
            seen['still_open'] = bool(win.winfo_exists())
            seen['messages'] = shown_messages(win)
            press(win, '取消')

        self.play_user(self.app, script)
        self.app.add_character()
        self.assertTrue(seen['still_open'])
        self.assertIn('同名', seen['messages'][0])
        self.assertEqual(len(self.data['characters']), 3)

    def test_custom_job_survives_gender_and_group_changes(self):
        """D-18：自訂職業在切換性別時不被清空；換到別的階段再換回「自訂」時會回來。"""
        seen = {}

        def script(win):
            """輸入自訂職業，然後切換性別與職業階段。"""
            entries = by_row(widgets_of(win, ttk.Entry))
            combos = by_row(widgets_of(win, ttk.Combobox))
            gender, group, job = combos[1], combos[2], combos[3]
            choose(group, '自訂')
            seen['state'] = str(job.cget('state'))
            job.set('流浪劍客')
            choose(gender, '女性')
            seen['after_gender'] = job.get()
            choose(gender, '男性')
            seen['after_second_gender'] = job.get()
            choose(group, '二轉')
            seen['in_listed_group'] = job.get()
            seen['listed_state'] = str(job.cget('state'))
            choose(group, '自訂')
            seen['back_in_custom'] = job.get()
            set_text(entries[0], '自訂職業角色')
            press(win, '儲存')

        self.play_user(self.app, script)
        self.app.add_character()
        self.assertEqual(seen['state'], 'normal')
        self.assertEqual(seen['after_gender'], '流浪劍客')
        self.assertEqual(seen['after_second_gender'], '流浪劍客')
        self.assertEqual(seen['in_listed_group'], ro_notes.jobs_for('二轉', '男性')[0])
        self.assertEqual(seen['listed_state'], 'readonly')
        self.assertEqual(seen['back_in_custom'], '流浪劍客')
        added = self.data['characters'][-1]
        self.assertEqual((added['name'], added['job'], added['job_group'], added['gender']),
                         ('自訂職業角色', '流浪劍客', '自訂', '男性'))

    def test_editing_through_the_real_form_keeps_the_photo(self):
        """用真正的表單修改角色備註：照片與其他不在表單上的鍵都還在。"""
        def script(win):
            """只改備註就儲存。"""
            entries = by_row(widgets_of(win, ttk.Entry))
            self.assertEqual(entries[0].get(), '劍士甲')
            set_text(entries[9], '改了備註')
            press(win, '儲存')

        self.play_user(self.app, script)
        self.app.chars_tree.selection_set('0')
        self.app.edit_character()
        character = self.data['characters'][0]
        self.assertEqual(character['memo'], '改了備註')
        self.assertEqual(character['job'], '騎士')
        self.assertEqual(character['photo'], 'UEhPVE8=')
        self.assertEqual(character['photo_thumb'], 'VEhVTUI=')
        self.assertEqual(character['tags'], ['主力'])
        self.assertEqual(self.on_disk()['characters'][0], character)
        self.assertEqual(self.app.chars_tree.selection(), ('0',))


class AccountFormTest(FormsCase):
    """帳號表單（一般的欄位表單，D-17）。"""

    def test_incomplete_form_stays_open(self):
        """新增帳號：欄位沒填完按儲存時表單不關、訊息在表單裡；填好後才新增。密碼欄有遮住。"""
        seen = {}

        def script(win):
            """先空著按儲存，再填好按儲存。"""
            entries = by_row(widgets_of(win, ttk.Entry))
            seen['mask'] = entries[2].cget('show')
            press(win, '儲存')
            seen['still_open'] = bool(win.winfo_exists())
            seen['messages'] = shown_messages(win)
            set_text(entries[0], '新帳號')
            set_text(entries[1], 'new_login')
            set_text(entries[2], 'new_secret')
            press(win, '儲存')
            seen['closed'] = not win.winfo_exists()

        self.play_user(self.app, script)
        self.app.add_account()
        self.assertEqual(seen['mask'], '●')
        self.assertTrue(seen['still_open'])
        self.assertEqual(len(seen['messages']), 1)
        self.assertIn('不可空白', seen['messages'][0])
        self.assertTrue(seen['closed'])
        self.assertEqual(self.data['accounts'][-1],
                         {'name': '新帳號', 'login': 'new_login', 'password': 'new_secret', 'memo': ''})
        self.assertEqual(self.dialogs.calls, [])

    def test_edit_keeps_unknown_keys_and_cancel_changes_nothing(self):
        """用真正的表單修改帳號備註：其他鍵保留；按取消則完全不變。"""
        def edit(win):
            """改備註後儲存。"""
            entries = by_row(widgets_of(win, ttk.Entry))
            self.assertEqual(entries[0].get(), '主帳號')
            set_text(entries[3], '新備註')
            press(win, '儲存')

        self.play_user(self.app, edit)
        self.app.accounts_tree.selection_set('0')
        self.app.edit_account()
        account = self.data['accounts'][0]
        self.assertEqual(account['memo'], '新備註')
        self.assertEqual(account['password'], 'main_secret')
        self.assertEqual(account['created'], '2020-01-01')
        before = copy.deepcopy(self.data)
        self.app.root.wait_window = lambda win: press(win, '取消')
        self.app.edit_account()
        self.assertEqual(self.data, before)


class TableFormTest(FormsCase):
    """新增表格的表單（D-16、D-17）。"""

    def test_blank_name_is_refused_then_table_is_created_and_opened(self):
        """表格名稱空白時表單不關；填好後建立表格、選取它，並開啟（登記在 table_editors）。"""
        seen = {}

        def script(win):
            """先把名稱留空按儲存，再填名稱按儲存。"""
            entries = by_row(widgets_of(win, ttk.Entry))
            press(win, '儲存')
            seen['still_open'] = bool(win.winfo_exists())
            seen['messages'] = shown_messages(win)
            set_text(entries[0], '新表格')
            set_text(entries[2], '甲, 乙，丙')
            press(win, '儲存')

        self.play_user(self.app, script)
        self.app.library_scope.set('筆記')
        self.app.refresh_notes()
        self.app.add_table()
        self.assertTrue(seen['still_open'])
        self.assertIn('表格名稱', seen['messages'][0])
        table = self.data['tables'][-1]
        self.assertEqual(table, {'name': '新表格', 'category': '未分類', 'columns': ['甲', '乙', '丙'], 'rows': []})
        self.assertEqual(self.app.library_tree.selection(), ('tables:2',))
        editor = self.app.find_table_editor(table)
        self.assertIsNotNone(editor)
        self.assertIsInstance(editor.window, HiddenToplevel)
        self.assertEqual(self.app.close_table_editors(), 1)

    def test_category_is_a_dropdown_listing_existing_table_categories(self):
        """新增表格時「分類」是下拉選單，列出既有的表格分類；選一個既有分類後照樣建立表格。"""
        self.data.setdefault('table_categories', []).append('裝備')
        seen = {}

        def script(win):
            """記下分類欄的種類與選項，選「裝備」後儲存。"""
            entries = by_row(widgets_of(win, ttk.Entry) + widgets_of(win, ttk.Combobox))
            seen['is_dropdown'] = isinstance(entries[1], ttk.Combobox)
            seen['values'] = list(entries[1].cget('values'))
            seen['others'] = [isinstance(entries[0], ttk.Combobox), isinstance(entries[2], ttk.Combobox)]
            set_text(entries[0], '下拉表')
            entries[1].set('裝備')
            press(win, '儲存')

        self.play_user(self.app, script)
        self.app.add_table()
        self.assertTrue(seen['is_dropdown'])
        self.assertEqual(seen['values'], self.app.table_category_choices())
        self.assertIn('裝備', seen['values'])
        self.assertIn('未分類', seen['values'])
        self.assertNotIn('全部', seen['values'])
        self.assertEqual(seen['others'], [False, False])
        self.assertEqual(self.data['tables'][-1]['category'], '裝備')
        self.app.close_table_editors()

    def test_category_dropdown_still_accepts_a_new_name(self):
        """分類下拉選單可以直接輸入清單裡沒有的新分類。"""
        def script(win):
            """輸入一個新的分類名稱後儲存。"""
            entries = by_row(widgets_of(win, ttk.Entry) + widgets_of(win, ttk.Combobox))
            set_text(entries[0], '新分類表')
            set_text(entries[1], '全新分類')
            press(win, '儲存')

        self.play_user(self.app, script)
        self.app.add_table()
        self.assertEqual(self.data['tables'][-1]['category'], '全新分類')
        self.assertIn('全新分類', self.app.table_category_choices())
        self.app.close_table_editors()


class RouteFormTest(FormsCase):
    """航點表單（D-29）。"""

    def test_only_airline_characters_are_listed(self):
        """角色下拉只有航空帳號的角色；沒填目的地時提示並留在表單；填好後新增航點。"""
        seen = {}

        def script(win):
            """看下拉選項，先空著按儲存，再選角色、填目的地與備註後儲存。"""
            pilot = widgets_of(win, ttk.Combobox)[0]
            seen['choices'] = list(pilot['values'])
            press(win, '儲存')
            seen['still_open'] = bool(win.winfo_exists())
            choose(pilot, '貓貓02')
            set_text(widgets_of(win, ttk.Entry)[0], '斐揚')
            widgets_of(win, tk.Text)[0].insert('1.0', '樹屋旁')
            press(win, '儲存')

        self.play_user(self.app, script)
        self.app.add_route()
        self.assertEqual(seen['choices'], ['貓貓01', '貓貓02'])
        self.assertTrue(seen['still_open'])
        self.assertEqual(self.dialogs.kinds(), ['showwarning'])
        self.assertEqual(self.data['routes'][-1], {'pilot': '貓貓02', 'destination': '斐揚', 'memo': '樹屋旁'})
        self.assertEqual(self.app.air_tree.selection(), ('3',))

    def test_editing_keeps_the_original_pilot_and_hidden_fields(self):
        """修改航點：原本的角色不屬於航空帳號也還在選單裡；隱藏欄位保留。"""
        seen = {}

        def script(win):
            """只改目的地就儲存。"""
            pilot = widgets_of(win, ttk.Combobox)[0]
            seen['choices'] = list(pilot['values'])
            seen['current'] = pilot.get()
            set_text(widgets_of(win, ttk.Entry)[0], '首都南門')
            press(win, '儲存')

        self.play_user(self.app, script)
        self.app.air_tree.selection_set('2')
        self.app.edit_route()
        self.assertEqual(seen['choices'], ['貓貓01', '貓貓02', '劍士甲'])
        self.assertEqual(seen['current'], '劍士甲')
        self.assertEqual(self.data['routes'][2], {'pilot': '劍士甲', 'destination': '首都南門', 'memo': ''})
        self.app.air_tree.selection_set('0')
        self.app.edit_route()
        self.assertEqual(self.data['routes'][0]['map'], 'gl_knt01')
        self.assertEqual(self.data['routes'][0]['destination'], '首都南門')


class NoteWindowTest(FormsCase):
    """真正的筆記編輯視窗（D-19～D-22）。"""

    def image_note(self):
        """把第一篇筆記換成含兩張圖片的圖文筆記，回傳原本區塊的複本。"""
        first = base64.b64encode(png_bytes()).decode('ascii')
        buffer = io.BytesIO()
        Image.new('RGB', (90, 60), 'maroon').save(buffer, format='JPEG', quality=88)
        second = base64.b64encode(buffer.getvalue()).decode('ascii')
        blocks = [{'type': 'text', 'text': '開頭\n', 'tags': []},
                  {'type': 'image', 'data': first},
                  {'type': 'text', 'text': '\n中間', 'tags': ['bold']},
                  {'type': 'image', 'data': second},
                  {'type': 'text', 'text': '\n結尾', 'tags': []}]
        note = self.data['notes'][0]
        note['blocks'] = blocks
        note['body'] = '開頭\n\n中間\n結尾'
        self.app.save()
        self.app.refresh_notes()
        return copy.deepcopy(blocks)

    def test_new_note_needs_a_title(self):
        """新增筆記：標題空白時提示並留在視窗；填好後儲存，新筆記出現在清單上並被選取。"""
        seen = {}

        def script(win):
            """先不填標題按儲存，再填標題與內文後儲存。"""
            body = widgets_of(win, tk.Text)[0]
            title = widgets_of(win, ttk.Entry)[0]
            press(win, '確認儲存')
            seen['still_open'] = bool(win.winfo_exists())
            set_text(title, '新筆記')
            body.insert('end', '第一行\n第二行')
            press(win, '確認儲存')
            seen['closed'] = not win.winfo_exists()

        self.play_user(self.app, script)
        self.app.add_note()
        self.assertTrue(seen['still_open'])
        self.assertTrue(seen['closed'])
        self.assertEqual(self.dialogs.kinds(), ['showwarning'])
        self.assertEqual(self.data['notes'][-1],
                         {'category': '未分類', 'title': '新筆記', 'body': '第一行\n第二行',
                          'blocks': [{'type': 'text', 'text': '第一行\n第二行', 'tags': []}]})
        self.assertEqual(self.app.library_tree.selection(), ('notes:2',))

    def test_open_and_save_without_changes_keeps_everything_identical(self):
        """開啟含圖片的筆記、什麼都不改就按儲存：區塊與圖片資料完全相同，重複三次也一樣（D-20、D-21）。"""
        original = self.image_note()
        seen = {'undo_errors': 0, 'pictures': 0}

        def script(win):
            """先試著復原（應該沒有東西可以復原），再直接儲存。"""
            body = widgets_of(win, tk.Text)[0]
            seen['pictures'] = len([item for item in body.dump('1.0', 'end-1c', image=True)])
            try:
                body.edit_undo()
            except tk.TclError:
                seen['undo_errors'] += 1
            press(win, '確認儲存')

        self.play_user(self.app, script)
        self.app.library_tree.selection_set('notes:0')
        for _ in range(3):
            self.app.edit_note()
        note = self.data['notes'][0]
        self.assertEqual(seen['pictures'], 2)
        self.assertEqual(seen['undo_errors'], 3)
        self.assertEqual(note['blocks'], original)
        self.assertEqual(note['body'], '開頭\n\n中間\n結尾')
        self.assertTrue(note['pinned'])
        stored = self.on_disk()['notes'][0]
        self.assertEqual(stored['blocks'][1]['data'], original[1]['data'])
        self.assertEqual(stored['blocks'][3]['data'], original[3]['data'])
        self.assertEqual(stored['blocks'], original)

    def test_insert_image_button_shrinks_new_images(self):
        """「插入圖片」：新圖經過縮小並存成 JPEG；原有的圖片資料不變（D-22）。"""
        original = self.image_note()
        big = self.base / 'big.png'
        big.write_bytes(png_bytes((2400, 1200), 'olive'))
        self.dialogs.open_path = str(big)

        def script(win):
            """把游標移到最後，插入一張大圖，然後儲存。"""
            body = widgets_of(win, tk.Text)[0]
            body.mark_set('insert', 'end-1c')
            press(win, '插入圖片')
            press(win, '確認儲存')

        self.play_user(self.app, script)
        self.app.library_tree.selection_set('notes:0')
        self.app.edit_note()
        blocks = self.data['notes'][0]['blocks']
        self.assertEqual(blocks[:5], original)
        self.assertEqual([block['type'] for block in blocks[5:]], ['image', 'text'])
        # v2.9：新圖存成 data/images 裡的圖片檔，區塊只記檔名。
        self.assertEqual(sorted(blocks[5]), ['file', 'type'])
        raw = ro_notes.read_image_file(blocks[5]['file'])
        self.assertEqual(raw[:3], b'\xff\xd8\xff')
        self.assertEqual(images.decode_bytes(raw).size, (1600, 800))
        self.assertLess(len(raw), 200_000)
        self.assertEqual(blocks[6], {'type': 'text', 'text': '\n', 'tags': []})

    def test_bad_image_file_shows_a_message(self):
        """選到的檔案不是圖片：顯示「圖片錯誤」，筆記內容不受影響。"""
        junk = self.base / 'junk.png'
        junk.write_text('這不是圖片', encoding='utf-8')
        self.dialogs.open_path = str(junk)

        def script(win):
            """試著插入壞掉的圖片，然後取消。"""
            press(win, '插入圖片')
            press(win, '取消')

        before = copy.deepcopy(self.data['notes'])
        self.play_user(self.app, script)
        self.app.library_tree.selection_set('notes:0')
        self.app.edit_note()
        self.assertEqual(self.dialogs.kinds(), ['askopenfilename', 'showerror'])
        self.assertIn('圖片錯誤', self.dialogs.all_text())
        self.assertEqual(self.data['notes'], before)

    def test_read_only_window(self):
        """閱讀視窗：內容不能編輯，沒有儲存按鈕，開啟後不會改動資料。"""
        self.image_note()
        before = ro_notes.VAULT.read_bytes()
        existing = set(self.app.root.winfo_children())
        self.app.library_tree.selection_set('notes:0')
        self.app.read_note()
        opened = [child for child in self.app.root.winfo_children() if child not in existing]
        self.assertEqual(len(opened), 1)
        window = opened[0]
        self.addCleanup(self.destroy_window, window)
        self.assertIsInstance(window, HiddenToplevel)
        body = widgets_of(window, tk.Text)[0]
        self.assertEqual(str(body.cget('state')), 'disabled')
        self.assertIn('開頭', body.get('1.0', 'end-1c'))
        labels = [widget.cget('text') for widget in widgets_of(window, ttk.Button)]
        self.assertEqual(labels, ['關閉閱讀', '編輯'])
        self.assertEqual(ro_notes.VAULT.read_bytes(), before)

    def test_edit_button_in_the_reading_window_edits_and_closes_the_note(self):
        """閱讀視窗的「編輯」：關閉閱讀、開啟編輯；儲存後內容更新，筆記視窗全部關閉（不再跳回閱讀）。"""
        note = self.data['notes'][0]
        before_keys = set(note)
        asked = []

        def fake_form(old=None):
            """假的編輯視窗：記下被要求編輯的是哪一篇，回傳改過的標題。"""
            asked.append(old)
            return {'category': old.get('category', '未分類'), 'title': '改過的標題',
                    'body': old.get('body', ''), 'blocks': old.get('blocks', [])}

        existing = set(self.app.root.winfo_children())
        self.app.library_tree.selection_set('notes:0')
        self.app.read_note()
        reading = [child for child in self.app.root.winfo_children() if child not in existing][0]
        with mock.patch.object(self.app, 'note_form', side_effect=fake_form):
            press(reading, '編輯')
        self.assertFalse(reading.winfo_exists())
        self.assertEqual(len(asked), 1)
        self.assertIs(asked[0], note)
        self.assertEqual(note['title'], '改過的標題')
        self.assertTrue(before_keys <= set(note))
        self.assertEqual(self.read_file(ro_notes.VAULT)['notes'][0]['title'], '改過的標題')
        self.assertEqual([child for child in self.app.root.winfo_children() if child not in existing], [])
        titles = [self.app.library_tree.item(iid, 'values')[2] for iid in self.app.library_tree.get_children()]
        self.assertIn('改過的標題', titles)

    def test_cancelling_the_edit_closes_the_note_without_changes(self):
        """從閱讀視窗按「編輯」後取消：資料檔不變，也不再開閱讀視窗。"""
        before = ro_notes.VAULT.read_bytes()
        existing = set(self.app.root.winfo_children())
        with mock.patch.object(self.app, 'note_form', return_value=None):
            self.assertFalse(self.app.edit_note_record(self.data['notes'][0]))
        self.assertEqual(ro_notes.VAULT.read_bytes(), before)
        self.assertEqual([child for child in self.app.root.winfo_children() if child not in existing], [])

    def test_toolbar_no_longer_has_an_edit_note_button(self):
        """遊戲筆記的工具列沒有「編輯筆記」按鈕（改從閱讀視窗進入編輯）。"""
        labels = [widget.cget('text') for widget in widgets_of(self.app.pages['遊戲筆記'], ttk.Button)]
        self.assertNotIn('編輯筆記', labels)
        self.assertIn('新增筆記', labels)

    def test_editing_a_deleted_note_only_explains(self):
        """閱讀視窗開著時筆記被刪掉，再按編輯只提示，不出錯。"""
        note = self.data['notes'][0]
        self.data['notes'].remove(note)
        self.assertFalse(self.app.edit_note_record(note))
        self.assertEqual(self.dialogs.kinds(), ['showinfo'])


class OtherWindowsTest(FormsCase):
    """其餘沿用 v2.4 的視窗與操作：確認在 v2.8 的存檔方式下仍然正常。"""

    def open_categories(self):
        """開啟「管理分類」視窗（隱藏的），回傳 (視窗, 分類清單元件)。"""
        existing = set(self.app.root.winfo_children())
        self.app.manage_categories()
        opened = [child for child in self.app.root.winfo_children() if child not in existing]
        self.assertEqual(len(opened), 1)
        self.addCleanup(self.destroy_window, opened[0])
        return opened[0], widgets_of(opened[0], tk.Listbox)[0]

    def pick(self, listbox, name):
        """在分類清單上選取指定的分類。"""
        names = list(listbox.get(0, 'end'))
        listbox.selection_clear(0, 'end')
        listbox.selection_set(names.index(name))

    def test_manage_categories(self):
        """管理分類：新增、重新命名（筆記跟著改）、刪除（筆記回到未分類），每一步都寫進資料檔。"""
        window, listbox = self.open_categories()
        self.assertEqual(list(listbox.get(0, 'end')), ['攻略', '未分類'])
        self.dialogs.string_answers = ['心得']
        press(window, '新增')
        # v3.0：新增的分類排在最後（未分類前面）。
        self.assertEqual(list(listbox.get(0, 'end')), ['攻略', '心得', '未分類'])
        self.assertIn('心得', self.on_disk()['note_categories'])
        self.pick(listbox, '攻略')
        self.dialogs.string_answers = ['打寶']
        press(window, '重新命名')
        self.assertEqual(self.data['notes'][0]['category'], '打寶')
        self.assertEqual(self.data['tables'][0]['category'], '攻略')
        self.assertEqual(self.on_disk()['notes'][0]['category'], '打寶')
        self.pick(listbox, '打寶')
        press(window, '刪除')
        self.assertEqual(self.data['notes'][0]['category'], '未分類')
        self.assertNotIn('打寶', self.on_disk()['note_categories'])
        self.assertEqual(self.on_disk()['notes'][0]['category'], '未分類')

    def test_text_style_button(self):
        """筆記視窗的「粗體」按鈕：選取的文字加上樣式，存檔後分成兩個區塊。"""
        def script(win):
            """選取前兩個字，按粗體，然後儲存。"""
            body = widgets_of(win, tk.Text)[0]
            body.tag_add('sel', '1.0', '1.2')
            press(win, '粗體 Ctrl+B')
            press(win, '確認儲存')

        self.play_user(self.app, script)
        self.app.library_tree.selection_set('notes:1')
        self.app.edit_note()
        self.assertEqual(self.data['notes'][1]['blocks'],
                         [{'type': 'text', 'text': '隨手', 'tags': ['bold']},
                          {'type': 'text', 'text': '記', 'tags': []}])
        self.assertEqual(self.data['notes'][1]['body'], '隨手記')

    def test_dashboard_card_opens_the_character_form(self):
        """冒險總覽的角色卡片按鈕：選取那隻角色並開啟它的角色資料頁；在資料頁按「編輯」才開啟它的表單。

        （v2.8 步驟 3 調整：原本卡片按鈕會切到角色分頁並直接開啟編輯表單；規格第 11 節改成
        先開唯讀的角色資料頁，所以劇本多了一步「在資料頁按編輯」，其餘的檢查不變。
        角色資料頁本身的測試在 test_photos_bulk.py。）
        """
        seen = {'titles': []}

        def script(win):
            """角色資料頁：按「編輯」。表單：看一下角色名稱就取消。"""
            seen['titles'].append(win.title())
            if win.title().startswith('角色資料 ·'):
                press(win, '編輯')
                return
            seen['name'] = by_row(widgets_of(win, ttk.Entry))[0].get()
            press(win, '取消')

        before = copy.deepcopy(self.data)
        self.play_user(self.app, script)
        self.app.open_character_card(1)
        self.assertEqual(seen['titles'], ['角色資料 · 貓貓01', '角色資料｜職業選擇'])
        self.assertEqual(seen['name'], '貓貓01')
        self.assertEqual(self.app.chars_tree.selection(), ('1',))
        self.assertEqual(self.data, before)

    def test_switching_tabs_refreshes_overview_and_search(self):
        """切換分頁時更新冒險總覽的統計，不會出錯（全域搜尋已改成總覽標題列的搜尋框，不再是分頁）。"""
        self.app.nb.select(self.app.pages['角色資料'])
        self.app.tab_changed()
        self.data['routes'].pop()
        self.app.nb.select(self.app.pages['冒險總覽'])
        self.app.tab_changed()
        text = self.app.stats.cget('text')
        self.assertIn('帳號 2 個', text)
        self.assertIn('航點 2 個', text)
        self.assertEqual(self.dialogs.calls, [])


class MasterPasswordAndBackupTest(FormsCase):
    """變更主密碼與手動備份的對話流程（對話框都是假的）。"""

    def test_change_master_password(self):
        """走完整個流程後，新密碼打得開、舊密碼打不開，資料不變。"""
        self.dialogs.string_answers = [PASSWORD, 'brand-new-1', 'brand-new-1']
        self.app.change_master_password()
        self.assertEqual(self.dialogs.kinds(), ['askstring', 'askstring', 'askstring', 'askyesno', 'showinfo'])
        self.assertIn('變更成功', self.dialogs.all_text())
        self.assertFalse(ro_notes.Vault().open(PASSWORD))
        reopened = ro_notes.Vault()
        self.assertTrue(reopened.open('brand-new-1'))
        self.assertEqual(reopened.data['accounts'][0]['name'], '主帳號')
        self.data['airline_account'] = '主帳號'
        self.assertTrue(self.app.save())
        self.assertEqual(self.read_file(ro_notes.VAULT, 'brand-new-1')['airline_account'], '主帳號')

    def test_change_is_refused_for_bad_input(self):
        """舊密碼錯誤、新密碼太短、與舊密碼相同、兩次輸入不同：都顯示原因，資料檔不變。"""
        before = ro_notes.VAULT.read_bytes()
        cases = [(['wrong-old'], '驗證失敗'),
                 ([PASSWORD, 'short'], '密碼太短'),
                 ([PASSWORD, PASSWORD], '密碼未變更'),
                 ([PASSWORD, 'brand-new-1', 'brand-new-2'], '確認失敗')]
        for answers, expected in cases:
            with self.subTest(expected=expected):
                self.dialogs.calls.clear()
                self.dialogs.string_answers = list(answers)
                self.app.change_master_password()
                self.assertEqual(self.dialogs.kinds()[-1], 'showerror')
                self.assertIn(expected, self.dialogs.all_text())
                self.assertEqual(ro_notes.VAULT.read_bytes(), before)

    def test_manual_backup_copies_the_vault(self):
        """「備份資料」：存成備份壓縮檔（v2.9），裡面的資料檔與資料檔一模一樣；沒選位置就什麼都不做。

        選的檔名沒有 .zip 時自動補上。
        """
        target = self.base / 'manual-backup'
        self.dialogs.save_path = str(target)
        self.assertTrue(self.app.backup())
        written = self.base / 'manual-backup.zip'
        with zipfile.ZipFile(written) as archive:
            self.assertEqual(archive.read('vault.roenc'), ro_notes.VAULT.read_bytes())
        self.assertIn('備份完成', self.dialogs.all_text())
        self.dialogs.calls.clear()
        self.dialogs.save_path = ''
        self.app.backup()
        self.assertEqual(self.dialogs.kinds(), ['asksaveasfilename'])


class MainTest(TkCase):
    """程式進入點 main()：把建立主視窗換成一個隱藏的視窗、把 mainloop 換成記錄用的函式，確認接線正確。"""

    def setUp(self):
        """準備一個隱藏的視窗當成主視窗，並把 tk.Tk 換成「回傳這個視窗」。"""
        super().setUp()
        self.window = self.make_window()
        self.loop_state = []
        # mainloop 被呼叫時不進入事件迴圈，只記下「這時候鎖是不是握著」。
        self.window.mainloop = lambda *args: self.loop_state.append(ro_notes.try_instance_lock() is None)
        for owner, name, value in ((ro_notes.tk, 'Tk', lambda: self.window), (ro_notes, '_INSTANCE_LOCK', None)):
            patcher = mock.patch.object(owner, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def assert_lock_is_free(self):
        """確認執行個體鎖已經釋放（拿得到，然後立刻放掉）。"""
        lock = ro_notes.try_instance_lock()
        self.assertIsNotNone(lock)
        lock.release()

    def test_normal_start(self):
        """正常啟動：檢查資料夾、握住鎖、接手錯誤回報、解鎖後進入事件迴圈；結束時釋放鎖。"""
        self.make_vault(sample_data())
        self.dialogs.string_answers = [PASSWORD]
        ro_notes.main()
        self.assertEqual(self.loop_state, [True])
        reporter = self.window.report_callback_exception
        self.assertIsInstance(reporter, ro_notes.ErrorReporter)
        self.assertEqual(sorted(reporter.sensitive()), ['air_login', 'air_secret', 'main_login', 'main_secret'])
        self.assertEqual(self.window.title(), 'RO 冒險筆記 v3.1 可攜版')
        self.assertTrue(ro_notes.lock_path().exists())
        self.assert_lock_is_free()
        # 假資料的角色照片是 v2.8 的寫法：解鎖後自動升級，多一則「升級完成」（v2.9）。
        self.assertEqual(self.dialogs.kinds(), ['askstring', 'showinfo'])

    def test_second_instance_exits_before_asking_for_the_password(self):
        """已經有另一個執行個體：顯示訊息後結束，不會問主密碼，也不會進入事件迴圈。"""
        self.make_vault(sample_data())
        holder = ro_notes.try_instance_lock()
        self.addCleanup(holder.release)
        with self.assertRaises(SystemExit):
            ro_notes.main()
        self.assertEqual(self.dialogs.kinds(), ['showwarning'])
        self.assertIn('已經', self.dialogs.all_text())
        self.assertEqual(self.loop_state, [])
        self.assertFalse(self.window.winfo_exists())

    def test_cancelled_unlock_does_not_enter_the_loop(self):
        """在主密碼框按取消：不進入事件迴圈，鎖會釋放。"""
        self.make_vault(sample_data())
        ro_notes.main()
        self.assertEqual(self.loop_state, [])
        self.assertEqual(self.dialogs.kinds(), ['askstring'])
        self.assert_lock_is_free()

    def test_startup_failure_is_logged_and_shown(self):
        """啟動過程出錯：寫進錯誤記錄檔、顯示「啟動失敗」，鎖會釋放。"""
        with mock.patch.object(ro_notes, 'App', side_effect=RuntimeError('boom')):
            ro_notes.main()
        self.assertEqual(self.dialogs.kinds(), ['showerror'])
        self.assertIn('啟動失敗', self.dialogs.all_text())
        self.assertIn('RuntimeError', ro_notes.error_log_path().read_text(encoding='utf-8'))
        self.assert_lock_is_free()

    def test_unwritable_data_folder_stops_the_program(self):
        """資料夾不能寫入：說明原因後結束，不會偷偷改寫到別的位置。"""
        with mock.patch.object(ro_notes, 'ensure_data_dir', side_effect=PermissionError(13, 'denied')):
            with self.assertRaises(SystemExit):
                ro_notes.main()
        self.assertEqual(self.dialogs.kinds(), ['showerror'])
        self.assertIn('無法寫入資料夾', self.dialogs.all_text())
        self.assertIn(str(ro_notes.ROOT), self.dialogs.all_text())
        self.assertFalse(ro_notes.lock_path().exists())


if __name__ == '__main__':
    unittest.main()
