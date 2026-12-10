# -*- coding: utf-8 -*-
"""主視窗操作的測試（規格第 8 節），全部在隱藏的視窗上執行、對話框都是假的：
合併更新（D-05）、沒選取的提示與選取還原（D-14）、筆記頁的分類與範圍（D-15、D-16）、
表單驗證與重名（D-17、D-23）、職業選單（D-18）、航空角色下拉（D-29）、匯出 CSV（D-30）、
存檔失敗的緊急出口、表格編輯器登記表（D-06、D-07）、還原與解鎖時的訊息（D-04、D-26）。"""
import sys
from pathlib import Path
import copy
import unittest
from datetime import datetime, timedelta
from unittest import mock

# 不論用哪一種方式執行測試，都找得到同資料夾的 ro_support。
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ro_support import TkCase, FakeEditor, PASSWORD, OTHER_PASSWORD, descendants
from tkinter import ttk
import records
import ro_notes
import table_editor


def sample_data():
    """測試用的假資料：兩個帳號、三隻角色、三個航點、兩篇筆記、兩張表格（含表單以外的鍵）。"""
    return {
        'accounts': [
            {'name': '主帳號', 'login': 'main_login', 'password': 'main_secret', 'memo': '',
             'created': '2020-01-01', 'extra': {'k': [1, 2]}},
            {'name': '航空帳號', 'login': 'air_login', 'password': 'air_secret', 'memo': '飛行用'},
        ],
        'characters': [
            {'name': '劍士甲', 'job': '騎士', 'job_group': '二轉', 'gender': '男性', 'base': '99', 'joblv': '50',
             'server': '查爾斯', 'account': '主帳號', 'memo': '', 'photo': 'UEhPVE8=', 'photo_thumb': 'VEhVTUI=',
             'tags': ['主力']},
            {'name': '貓貓01', 'job': '祭司', 'job_group': '二轉', 'gender': '未指定', 'base': '80', 'joblv': '40',
             'server': '查爾斯', 'account': '航空帳號', 'memo': ''},
            {'name': '貓貓02', 'job': '祭司', 'job_group': '二轉', 'gender': '未指定', 'base': '70', 'joblv': '30',
             'server': '查爾斯', 'account': '航空帳號', 'memo': ''},
        ],
        'routes': [
            {'pilot': '貓貓01', 'destination': '古城入口', 'memo': 'A', 'map': 'gl_knt01', 'position': '150,20'},
            {'pilot': '貓貓02', 'destination': '吉芬塔', 'memo': ''},
            {'pilot': '劍士甲', 'destination': '首都', 'memo': ''},
        ],
        'airline_account': '航空帳號',
        'notes': [
            {'title': '打寶筆記', 'category': '攻略', 'body': '卡片掉落',
             'blocks': [{'type': 'text', 'text': '卡片掉落', 'tags': []}], 'pinned': True},
            {'title': '雜記', 'category': '未分類', 'body': '隨手記',
             'blocks': [{'type': 'text', 'text': '隨手記', 'tags': []}]},
        ],
        'tables': [
            {'name': '素材表', 'category': '攻略', 'columns': ['名稱', '數量'], 'rows': [['鐵礦', '10']]},
            {'name': '價目表', 'category': '買賣', 'columns': ['品名', '價格'], 'rows': []},
        ],
        'note_categories': ['攻略'],
        'table_categories': ['攻略', '買賣'],
    }


CHARACTER_FORM = {'name': '劍士甲', 'gender': '男性', 'job_group': '二轉', 'job': '騎士領主', 'base': '120',
                  'joblv': '60', 'server': '查爾斯', 'account': '主帳號', 'memo': '轉職了'}


class AppCase(TkCase):
    """共用：用假資料建立 App。"""

    def setUp(self):
        """建立 App 並記下資料檔一開始的內容。"""
        super().setUp()
        self.app = self.make_app(sample_data())
        self.data = self.app.data

    def on_disk(self):
        """回傳目前資料檔裡的資料。"""
        return self.read_file(ro_notes.VAULT)

    def select_category(self, name):
        """在筆記頁左側選一個分類並重新整理清單。"""
        names = list(self.app.category_list.get(0, 'end'))
        self.app.category_list.selection_clear(0, 'end')
        self.app.category_list.selection_set(names.index(name))
        self.app.refresh_notes()

    def library_rows(self):
        """回傳筆記與表格清單目前顯示的項目代號。"""
        return list(self.app.library_tree.get_children())


class MergeEditTest(AppCase):
    """D-05：編輯是合併更新，表單以外的鍵不會被洗掉。"""

    def test_window_title_shows_version(self):
        """視窗標題顯示 v3.1 可攜版。"""
        self.assertEqual(ro_notes.VERSION, 'v3.1 可攜版')
        self.assertEqual(self.app.root.title(), 'RO 冒險筆記 v3.1 可攜版')
        self.assertTrue(self.app.ready)

    def test_account_edit_keeps_unknown_keys(self):
        """修改帳號：表單上的欄位更新，其他鍵（created、extra）原樣保留，而且寫進了資料檔。"""
        account = self.data['accounts'][0]
        fields = {'name': '主帳號', 'login': 'new_login', 'password': 'new_secret', 'memo': '改過'}
        self.assertIsNone(self.app.apply_account(fields, 0))
        self.assertIs(self.data['accounts'][0], account)
        self.assertEqual(account['login'], 'new_login')
        self.assertEqual(account['password'], 'new_secret')
        self.assertEqual(account['created'], '2020-01-01')
        self.assertEqual(account['extra'], {'k': [1, 2]})
        self.assertEqual(self.on_disk()['accounts'][0], account)

    def test_account_rename_updates_links(self):
        """帳號改名：角色的所屬帳號與航空帳號設定跟著改，其他帳號的角色不受影響。"""
        fields = {'name': '飛行帳號', 'login': 'air_login', 'password': 'air_secret', 'memo': '飛行用'}
        self.assertIsNone(self.app.apply_account(fields, 1))
        self.assertEqual([c['account'] for c in self.data['characters']], ['主帳號', '飛行帳號', '飛行帳號'])
        self.assertEqual(self.data['airline_account'], '飛行帳號')
        self.assertEqual(self.on_disk()['airline_account'], '飛行帳號')

    def test_edit_account_through_the_form(self):
        """從「修改」按鈕走完整流程（表單用假的）：一樣是合併更新，而且選取留在同一筆。"""
        self.app.accounts_tree.selection_set('0')
        fields = {'name': '主帳號', 'login': 'form_login', 'password': 'form_secret', 'memo': ''}
        with mock.patch.object(ro_notes, 'dialog', return_value=fields) as form:
            self.app.edit_account()
        self.assertEqual(form.call_count, 1)
        self.assertEqual(self.data['accounts'][0]['login'], 'form_login')
        self.assertEqual(self.data['accounts'][0]['created'], '2020-01-01')
        self.assertEqual(self.app.accounts_tree.selection(), ('0',))

    def test_character_edit_keeps_photo_and_unknown_keys(self):
        """修改角色：照片、縮圖與其他不在表單上的鍵都還在（記憶體與資料檔都是）。"""
        character = self.data['characters'][0]
        self.assertIsNone(self.app.apply_character(dict(CHARACTER_FORM), 0))
        self.assertIs(self.data['characters'][0], character)
        self.assertEqual(character['job'], '騎士領主')
        self.assertEqual(character['memo'], '轉職了')
        self.assertEqual(character['photo'], 'UEhPVE8=')
        self.assertEqual(character['photo_thumb'], 'VEhVTUI=')
        self.assertEqual(character['tags'], ['主力'])
        stored = self.on_disk()['characters'][0]
        self.assertEqual(stored['photo'], 'UEhPVE8=')
        self.assertEqual(stored['photo_thumb'], 'VEhVTUI=')
        self.assertEqual(stored, character)

    def test_character_rename_updates_routes(self):
        """角色改名：它的航點跟著改名，航點的隱藏欄位保留，別的角色的航點不動。"""
        fields = dict(self.data['characters'][1], name='貓貓王')
        self.assertIsNone(self.app.apply_character(fields, 1))
        self.assertEqual([r['pilot'] for r in self.data['routes']], ['貓貓王', '貓貓02', '劍士甲'])
        self.assertEqual(self.data['routes'][0]['map'], 'gl_knt01')
        self.assertEqual(self.data['characters'][1]['name'], '貓貓王')

    def test_edit_character_through_the_form(self):
        """從「修改角色」按鈕走完整流程（表單用假的）：照片不會不見。"""
        self.app.chars_tree.selection_set('0')
        seen = {}

        def fake_form(old=None, index=None):
            """假的角色表單：記下收到的參數，回傳表單欄位。"""
            seen['old'] = old
            seen['index'] = index
            return dict(CHARACTER_FORM)

        self.app.char_form = fake_form
        self.app.edit_character()
        self.assertIs(seen['old'], self.data['characters'][0])
        self.assertEqual(seen['index'], 0)
        self.assertEqual(self.data['characters'][0]['photo'], 'UEhPVE8=')
        self.assertEqual(self.data['characters'][0]['job'], '騎士領主')
        self.assertEqual(self.app.chars_tree.selection(), ('0',))

    def test_note_edit_keeps_unknown_keys(self):
        """修改筆記：表單以外的鍵（pinned）保留。"""
        note = self.data['notes'][0]
        fields = {'category': '攻略', 'title': '打寶筆記（新）', 'body': '新內容',
                  'blocks': [{'type': 'text', 'text': '新內容', 'tags': []}]}
        self.assertEqual(self.app.apply_note(fields, 0), 0)
        self.assertIs(self.data['notes'][0], note)
        self.assertEqual(note['title'], '打寶筆記（新）')
        self.assertTrue(note['pinned'])
        self.assertTrue(self.on_disk()['notes'][0]['pinned'])

    def test_edit_note_through_the_form(self):
        """從「編輯筆記」按鈕走完整流程（編輯視窗用假的）：合併更新，選取留在同一篇。"""
        self.app.library_tree.selection_set('notes:0')
        fields = {'category': '攻略', 'title': '改過的標題', 'body': 'x', 'blocks': [{'type': 'text', 'text': 'x', 'tags': []}]}
        self.app.note_form = lambda old=None: fields
        self.app.edit_note()
        self.assertEqual(self.data['notes'][0]['title'], '改過的標題')
        self.assertTrue(self.data['notes'][0]['pinned'])
        self.assertEqual(self.app.library_tree.selection(), ('notes:0',))

    def test_route_edit_keeps_hidden_fields(self):
        """修改航點：舊版留下的隱藏欄位（map、position）保留。"""
        route = self.data['routes'][0]
        self.assertEqual(self.app.apply_route({'pilot': '貓貓02', 'destination': '古城二樓', 'memo': 'B'}, 0), 0)
        self.assertIs(self.data['routes'][0], route)
        self.assertEqual(route, {'pilot': '貓貓02', 'destination': '古城二樓', 'memo': 'B',
                                 'map': 'gl_knt01', 'position': '150,20'})
        self.assertEqual(self.on_disk()['routes'][0], route)

    def test_new_records_are_appended_and_selected(self):
        """新增帳號、角色、航點：加在最後、存進資料檔，並在清單上被選取。"""
        self.assertIsNone(self.app.apply_account({'name': '新帳號', 'login': 'n', 'password': 'p', 'memo': ''}))
        self.assertEqual(self.app.accounts_tree.selection(), ('2',))
        new_character = dict(CHARACTER_FORM, name='新角色', account='新帳號')
        self.assertIsNone(self.app.apply_character(new_character))
        self.assertEqual(self.app.chars_tree.selection(), ('3',))
        self.assertEqual(self.app.apply_route({'pilot': '新角色', 'destination': '斐揚', 'memo': ''}), 3)
        self.assertEqual(self.app.air_tree.selection(), ('3',))
        stored = self.on_disk()
        self.assertEqual(stored['accounts'][2]['name'], '新帳號')
        self.assertEqual(stored['characters'][3], new_character)
        self.assertEqual(stored['routes'][3]['destination'], '斐揚')


class ValidationTest(AppCase):
    """D-17、D-23：名稱空白或重複時回傳錯誤訊息，資料不變。"""

    def assert_unchanged(self, before_file, before_data):
        """確認資料檔與記憶體中的資料都沒有被改動。"""
        self.assertEqual(ro_notes.VAULT.read_bytes(), before_file)
        self.assertEqual(self.data, before_data)

    def test_account_needs_name_and_login(self):
        """帳號暱稱或登入帳號空白：回傳提示，不新增也不存檔。"""
        before_file, before_data = ro_notes.VAULT.read_bytes(), copy.deepcopy(self.data)
        for fields in ({'name': '', 'login': 'x', 'password': '', 'memo': ''},
                       {'name': '新帳號', 'login': '', 'password': '', 'memo': ''}):
            with self.subTest(fields=fields):
                self.assertIn('不可空白', self.app.apply_account(fields))
                self.assertIn('不可空白', self.app.validate_account(fields))
        self.assert_unchanged(before_file, before_data)

    def test_account_nickname_must_be_unique(self):
        """帳號暱稱不可重複：新增同名、或把別的帳號改成同名都擋下；不改名直接儲存可以。"""
        before_file, before_data = ro_notes.VAULT.read_bytes(), copy.deepcopy(self.data)
        clash = {'name': '航空帳號', 'login': 'x', 'password': '', 'memo': ''}
        self.assertIn('不能重複', self.app.apply_account(clash))
        self.assertIn('不能重複', self.app.apply_account(clash, 0))
        self.assert_unchanged(before_file, before_data)
        self.assertIsNone(self.app.validate_account(clash, 1))

    def test_character_name_must_not_be_blank(self):
        """角色名稱空白：回傳提示，資料不變（v2.4 會無聲地丟掉整張表單）。"""
        before_file, before_data = ro_notes.VAULT.read_bytes(), copy.deepcopy(self.data)
        fields = dict(CHARACTER_FORM, name='')
        self.assertIn('角色名稱', self.app.apply_character(fields))
        self.assertIn('角色名稱', self.app.apply_character(fields, 0))
        self.assert_unchanged(before_file, before_data)

    def test_character_name_must_be_unique(self):
        """角色名稱不可重複：新增同名、或改名成別的角色的名稱都擋下。"""
        before_file, before_data = ro_notes.VAULT.read_bytes(), copy.deepcopy(self.data)
        self.assertIn('同名', self.app.apply_character(dict(CHARACTER_FORM, name='貓貓01')))
        self.assertIn('同名', self.app.apply_character(dict(CHARACTER_FORM, name='貓貓01'), 0))
        self.assert_unchanged(before_file, before_data)
        self.assertIsNone(self.app.validate_character(dict(CHARACTER_FORM), 0))

    def test_old_duplicate_names_can_still_be_edited(self):
        """舊資料裡本來就同名的角色：不改名稱時可以修改其他欄位；要改成另一個已存在的名稱仍然不行。"""
        self.data['characters'][2]['name'] = '貓貓01'
        fields = dict(self.data['characters'][2], memo='備註更新')
        self.assertIsNone(self.app.apply_character(fields, 2))
        self.assertEqual(self.data['characters'][2]['memo'], '備註更新')
        self.assertIn('同名', self.app.validate_character(dict(fields, name='劍士甲'), 2))

    def test_character_needs_job_and_existing_account(self):
        """沒有職業、或所屬帳號不存在：回傳提示。"""
        self.assertIn('職業', self.app.validate_character(dict(CHARACTER_FORM, name='新角色', job='')))
        self.assertIn('帳號不存在', self.app.validate_character(dict(CHARACTER_FORM, name='新角色', account='沒有這個帳號')))
        self.assertIsNone(self.app.validate_character(dict(CHARACTER_FORM, name='新角色', account='')))

    def test_table_form_is_checked(self):
        """新增表格：名稱空白、沒有欄位、欄位重複都回傳提示；正確時整理出表格資料。"""
        check = self.app.parse_table_form
        self.assertIn('表格名稱', check({'name': '  ', 'category': '', 'columns': 'a,b'})[0])
        self.assertIn('至少', check({'name': '表', 'category': '', 'columns': ' ， , '})[0])
        self.assertIsNotNone(check({'name': '表', 'category': '', 'columns': '名稱,數量, 名稱 '})[0])
        error, table = check({'name': ' 新表 ', 'category': '', 'columns': '名稱，數量, 備註'})
        self.assertIsNone(error)
        self.assertEqual(table, {'name': '新表', 'category': '未分類', 'columns': ['名稱', '數量', '備註'], 'rows': []})


class FormDialogTest(TkCase):
    """D-17：表單檢查沒過時，把原因顯示在表單裡，表單不關閉。"""

    def make_form(self, validate=None):
        """建立一個不顯示、不搶焦點的表單。"""
        form = ro_notes.FormDialog(self.root, '測試表單', [('name', '名稱'), ('password', '密碼')],
                                   {'name': '', 'password': 'abc'}, ('password',), validate=validate, show=False)
        self.addCleanup(self.destroy_window, form.win)
        return form

    def test_invalid_submit_keeps_the_form_open(self):
        """檢查沒過：表單還在、訊息顯示在表單裡、沒有結果；改正之後再按就關閉並回傳內容。"""
        form = self.make_form(lambda values: None if values['name'] else '請輸入名稱')
        self.assertEqual(form.error_label.winfo_manager(), '')
        self.assertFalse(form.submit())
        self.assertTrue(form.win.winfo_exists())
        self.assertEqual(form.error.get(), '請輸入名稱')
        self.assertEqual(form.error_label.winfo_manager(), 'grid')
        self.assertIsNone(form.result)
        self.assertEqual(form.entries['password'].get(), 'abc')
        form.entries['name'].insert(0, '  甲  ')
        self.assertTrue(form.submit())
        self.assertEqual(form.result, {'name': '甲', 'password': 'abc'})
        self.assertFalse(form.win.winfo_exists())
        self.assertEqual(self.dialogs.calls, [])

    def test_secret_fields_are_masked(self):
        """密碼欄用圓點遮住，一般欄位不遮。"""
        form = self.make_form()
        self.assertEqual(form.entries['password'].cget('show'), '●')
        self.assertEqual(form.entries['name'].cget('show'), '')

    def test_cancel_returns_nothing(self):
        """按取消：表單關閉，沒有結果。"""
        form = self.make_form()
        form.cancel()
        self.assertIsNone(form.result)
        self.assertFalse(form.win.winfo_exists())

    def test_without_validation_submit_always_closes(self):
        """沒有檢查函式時，按儲存直接關閉並回傳內容。"""
        form = self.make_form()
        self.assertTrue(form.submit())
        self.assertEqual(form.result, {'name': '', 'password': 'abc'})


class JobChoicesTest(unittest.TestCase):
    """D-18：職業下拉選單的規則（純函式，不需要視窗）。"""

    def test_new_character_starts_with_a_usable_job_list(self):
        """新增角色時預設階段有可選的職業，職業欄不是空的。"""
        for old in ({}, {'server': '查爾斯'}):
            group, job = ro_notes.initial_job_selection(old)
            self.assertEqual(group, '初心者')
            self.assertTrue(ro_notes.jobs_for(group, '未指定'))
            self.assertEqual(job, ro_notes.jobs_for(group, '未指定')[0])

    def test_existing_character_keeps_its_job(self):
        """既有角色照原本的資料顯示：清單裡的職業推算出階段，不在清單裡的算自訂。"""
        self.assertEqual(ro_notes.initial_job_selection({'job': '騎士'}), ('二轉', '騎士'))
        self.assertEqual(ro_notes.initial_job_selection({'job': '流浪劍客'}), ('自訂', '流浪劍客'))
        self.assertEqual(ro_notes.initial_job_selection({'job': '騎士', 'job_group': '自訂'}), ('自訂', '騎士'))
        self.assertEqual(ro_notes.initial_job_selection({'job': '', 'job_group': '自訂'}), ('自訂', ''))

    def test_custom_job_survives_gender_change(self):
        """停在「自訂」時切換性別，輸入的職業不會被清空（v2.4 會清空）。"""
        for gender in ('男性', '女性', '未指定'):
            choices, editable, job, custom = ro_notes.job_choices('自訂', gender, '流浪劍客', '自訂', '流浪劍客')
            self.assertEqual((choices, editable, job, custom), ([], True, '流浪劍客', '流浪劍客'))

    def test_custom_job_comes_back_after_visiting_another_group(self):
        """從「自訂」換到別的階段再換回來，原本輸入的自訂職業會放回來。"""
        choices, editable, job, custom = ro_notes.job_choices('二轉', '未指定', '流浪劍客', '自訂', '')
        self.assertFalse(editable)
        self.assertEqual(job, choices[0])
        self.assertEqual(custom, '流浪劍客')
        choices, editable, job, custom = ro_notes.job_choices('自訂', '未指定', job, '二轉', custom)
        self.assertEqual((choices, editable, job, custom), ([], True, '流浪劍客', '流浪劍客'))

    def test_listed_job_is_kept_when_still_allowed(self):
        """職業還在清單裡就保留；被性別篩掉時換成清單的第一個。"""
        choices, _editable, job, _custom = ro_notes.job_choices('二轉', '女性', '騎士', '二轉', '')
        self.assertEqual(job, '騎士')
        choices, _editable, job, _custom = ro_notes.job_choices('二轉', '男性', '舞孃', '二轉', '')
        self.assertNotIn('舞孃', choices)
        self.assertEqual(job, choices[0])

    def test_every_listed_group_offers_jobs(self):
        """除了「自訂」，每個階段在每種性別下都至少有一個職業可選。"""
        for group in ro_notes.JOB_GROUPS:
            if group == '自訂':
                continue
            for gender in ('未指定', '男性', '女性'):
                self.assertTrue(ro_notes.jobs_for(group, gender), (group, gender))


class SelectionTest(AppCase):
    """D-14：沒選取時有提示；清單重新整理後選取還在。"""

    def test_selection_survives_refresh(self):
        """每個清單重新整理之後，原本選取的那一筆仍然被選取。"""
        self.app.accounts_tree.selection_set('1')
        self.app.chars_tree.selection_set('2')
        self.app.air_tree.selection_set('1')
        self.app.library_tree.selection_set('tables:0')
        self.app.refresh_all()
        self.app.refresh_all()
        self.assertEqual(self.app.accounts_tree.selection(), ('1',))
        self.assertEqual(self.app.chars_tree.selection(), ('2',))
        self.assertEqual(self.app.air_tree.selection(), ('1',))
        self.assertEqual(self.app.library_tree.selection(), ('tables:0',))
        self.assertEqual(len(self.app.account_characters.get_children()), 2)

    def test_selection_follows_the_record_not_the_position(self):
        """前面的資料被刪掉之後，選取跟著原本那一筆走，不會跳到別筆。"""
        self.app.accounts_tree.selection_set('1')
        self.app.air_tree.selection_set('2')
        records.delete_accounts(self.data, [0])
        records.delete_routes(self.data, [0])
        self.app.refresh_all()
        self.assertEqual(self.app.accounts_tree.selection(), ('0',))
        self.assertEqual(self.app.accounts_tree.item('0', 'values')[0], '航空帳號')
        self.assertEqual(self.app.air_tree.selection(), ('1',))
        self.assertEqual(self.app.air_tree.item('1', 'values')[1], '首都')

    def test_selection_is_cleared_when_the_selected_record_is_deleted(self):
        """刪掉選取的那一筆之後沒有選取；再按一次刪除只會看到提示，不會刪到下一筆。"""
        self.app.accounts_tree.selection_set('0')
        self.app.delete_account()
        self.assertEqual([a['name'] for a in self.data['accounts']], ['航空帳號'])
        self.assertEqual(self.app.accounts_tree.selection(), ())
        self.dialogs.calls.clear()
        self.app.delete_account()
        self.assertEqual([a['name'] for a in self.data['accounts']], ['航空帳號'])
        self.assertEqual(self.dialogs.kinds(), ['showinfo'])
        self.assertIn('請先選取', self.dialogs.all_text())

    def test_hints_when_nothing_is_selected(self):
        """沒有選取就按修改或刪除：顯示「請先選取…」，資料不變（v2.4 完全沒反應）。"""
        before = copy.deepcopy(self.data)
        actions = [self.app.edit_account, self.app.delete_account, self.app.edit_character,
                   self.app.delete_character, self.app.edit_route, self.app.delete_route,
                   self.app.edit_note, self.app.delete_note, self.app.delete_library_item,
                   self.app.edit_table, self.app.delete_table]
        for action in actions:
            with self.subTest(action=action.__name__):
                self.dialogs.calls.clear()
                action()
                self.assertEqual(self.dialogs.kinds(), ['showinfo'])
                self.assertIn('請先選取', self.dialogs.all_text())
        self.dialogs.calls.clear()
        self.app.copy_account(True)
        self.app.open_table()
        self.assertEqual(self.dialogs.kinds(), ['showinfo', 'showinfo'])
        self.assertEqual(self.data, before)

    def test_edit_note_explains_when_a_table_is_selected(self):
        """選到的是表格卻按「編輯筆記」：說明原因，而不是沒反應。"""
        self.app.library_tree.selection_set('tables:0')
        self.app.edit_note()
        self.assertEqual(self.dialogs.kinds(), ['showinfo'])
        self.assertIn('表格', self.dialogs.all_text())

    def test_search_filters_keep_the_selection_when_still_visible(self):
        """輸入搜尋文字後，原本選取的項目還在清單上就維持選取；被篩掉就沒有選取。"""
        self.app.air_tree.selection_set('1')
        self.app.air_search.set('吉芬')
        self.assertEqual(list(self.app.air_tree.get_children()), ['1'])
        self.assertEqual(self.app.air_tree.selection(), ('1',))
        self.app.air_search.set('古城')
        self.assertEqual(list(self.app.air_tree.get_children()), ['0'])
        self.assertEqual(self.app.air_tree.selection(), ())

    def test_global_search_selection_survives_refresh(self):
        """全域搜尋的結果清單重新整理後，選取仍在同一筆資料上。"""
        self.app.global_query.set('貓貓')
        rows = list(self.app.search_tree.get_children())
        self.assertGreaterEqual(len(rows), 3)
        self.app.search_tree.selection_set(rows[1])
        chosen = self.app.search_tree.item(rows[1], 'values')
        self.app.refresh_search()
        selected = self.app.search_tree.selection()
        self.assertEqual(len(selected), 1)
        self.assertEqual(self.app.search_tree.item(selected[0], 'values'), chosen)

    def test_global_search_never_shows_passwords(self):
        """全域搜尋不搜尋也不顯示密碼。"""
        self.app.global_query.set('main_secret')
        self.assertEqual(list(self.app.search_tree.get_children()), [])
        self.app.global_query.set('主帳號')
        shown = ' '.join(' '.join(map(str, self.app.search_tree.item(iid, 'values')))
                         for iid in self.app.search_tree.get_children())
        self.assertIn('主帳號', shown)
        self.assertNotIn('main_secret', shown)

    def test_tabs_are_in_the_requested_order_without_a_search_tab(self):
        """分頁依序是冒險總覽、角色資料、貓貓航空、遊戲筆記、帳號管理；全域搜尋不再是分頁。"""
        titles = [self.app.nb.tab(tab, 'text') for tab in self.app.nb.tabs()]
        self.assertEqual(len(titles), 5)
        for title, word in zip(titles, ['冒險總覽', '角色資料', '貓貓航空', '遊戲筆記', '帳號管理']):
            self.assertIn(word, title)
        self.assertNotIn('全域搜尋', self.app.pages)

    def test_search_box_lives_in_the_overview_and_pops_up_results(self):
        """搜尋框在冒險總覽裡；打字就彈出結果清單，清空就收起，找不到時說明。"""
        overview = str(self.app.pages['冒險總覽'])
        self.assertTrue(str(self.app.search_entry).startswith(overview))
        self.assertFalse(self.app.search_popup_shown)
        self.app.global_query.set('貓貓')
        self.assertTrue(self.app.search_popup_shown)
        self.assertEqual(self.app.search_note.get(), self.app.SEARCH_HINT)
        self.app.global_query.set('絕對找不到的字串')
        self.assertTrue(self.app.search_popup_shown)
        self.assertEqual(list(self.app.search_tree.get_children()), [])
        self.assertEqual(self.app.search_note.get(), self.app.SEARCH_EMPTY)
        self.app.global_query.set('   ')
        self.assertFalse(self.app.search_popup_shown)

    def test_enter_in_the_search_box_opens_the_first_result_and_hides_the_list(self):
        """搜尋框按 Enter 而清單沒有選取時開啟第一筆：切到那一頁、選取它，並收起清單。"""
        name = self.data['characters'][1]['name']
        self.app.global_query.set(name)
        kinds = [self.app.search_tree.item(iid, 'values')[0] for iid in self.app.search_tree.get_children()]
        first = kinds.index('角色')
        self.app.search_tree.selection_set(self.app.search_tree.get_children()[first])
        self.app.open_search_result()
        self.assertFalse(self.app.search_popup_shown)
        self.assertIn('角色資料', self.app.nb.tab(self.app.nb.select(), 'text'))
        self.assertEqual(self.app.chars_tree.selection(), ('1',))
        self.app.global_query.set(name)
        self.app.search_tree.selection_set(())
        self.app.open_search_result()
        self.assertFalse(self.app.search_popup_shown)

    def test_switching_tabs_hides_the_search_list(self):
        """切換分頁時收起搜尋結果清單。"""
        self.app.global_query.set('貓貓')
        self.assertTrue(self.app.search_popup_shown)
        self.app.nb.select(self.app.pages['帳號管理'])
        self.app.tab_changed()
        self.assertFalse(self.app.search_popup_shown)

    def test_move_character_reorders_the_roster_and_saves(self):
        """卡片的前後移動：名冊順序改變並存檔，角色內容不變；到了頭尾就不動。"""
        characters = self.data['characters']
        names = [c['name'] for c in characters]
        first = characters[0]
        snapshot = dict(first)
        self.assertFalse(self.app.move_character(first, -1))
        self.assertEqual([c['name'] for c in characters], names)
        self.assertTrue(self.app.move_character(first, 1))
        self.assertEqual([c['name'] for c in characters], [names[1], names[0]] + names[2:])
        self.assertIs(characters[1], first)
        self.assertEqual(first, snapshot)
        self.assertEqual([c['name'] for c in self.on_disk()['characters']], [names[1], names[0]] + names[2:])
        last = characters[-1]
        self.assertFalse(self.app.move_character(last, 1))
        self.assertFalse(self.app.move_character({'name': '不在名冊裡'}, 1))

    def test_moving_a_card_does_not_reorder_the_roster_list(self):
        """v2.9：卡片的 ◀ ▶ 只改卡片（資料）的順序，「角色資料」清單照欄位排序，不跟著變。"""
        tree = self.app.chars_tree

        def shown():
            """回傳清單上由上到下的角色名稱。"""
            return [tree.item(iid, 'values')[0] for iid in tree.get_children()]

        before = shown()
        self.assertTrue(self.app.move_character(self.data['characters'][1], 1))
        self.assertTrue(self.app.move_character(self.data['characters'][0], 1))
        self.assertEqual(shown(), before)

    def test_roster_move_buttons_are_gone(self):
        """v2.9 拿掉 v2.8 的「▲ 上移」「▼ 下移」：按鈕、說明文字與方法都不在了。"""
        labels = [w.cget('text') for w in descendants(self.app.pages['角色資料']) if isinstance(w, ttk.Button)]
        self.assertEqual(labels, ['新增角色', '修改角色', '刪除角色'])
        texts = ' '.join(str(w.cget('text')) for w in descendants(self.app.pages['角色資料'])
                         if isinstance(w, ttk.Label))
        self.assertNotIn('上移', texts)
        self.assertNotIn('下移', texts)
        self.assertIn('點欄位標題可排序', texts)
        self.assertFalse(hasattr(self.app, 'move_selected_character'))

    def test_list_headings_line_up_with_their_contents(self):
        """各分頁清單的欄位標題和內容都靠左，標題才會對齊下面的資料。"""
        trees = [self.app.accounts_tree, self.app.account_characters, self.app.chars_tree,
                 self.app.library_tree, self.app.search_tree]
        for tree in trees:
            for column in tree['columns']:
                self.assertEqual(str(tree.heading(column, 'anchor')), 'w', (str(tree), column))
                self.assertEqual(str(tree.column(column, 'anchor')), 'w', (str(tree), column))

    def test_card_move_buttons_are_disabled_at_the_ends(self):
        """第一張卡片不能再往前、最後一張不能再往後，中間的兩顆都能按。"""
        self.app.refresh_dashboard()
        states = []
        for card in self.app.cards_area.winfo_children():
            moves = [w for w in descendants(card)
                     if isinstance(w, ttk.Button) and w.cget('text') in ('◀', '▶')]
            self.assertEqual([w.cget('text') for w in moves], ['◀', '▶'])
            states.append(tuple(w.instate(['disabled']) for w in moves))
        self.assertEqual(states[0], (True, False))
        self.assertEqual(states[-1], (False, True))
        for middle in states[1:-1]:
            self.assertEqual(middle, (False, False))


class DeleteTest(AppCase):
    """刪除：先確認、先做操作前備份，連動規則交給 records。"""

    def test_delete_account(self):
        """刪除帳號：確認框說明筆數與影響；角色保留但清除連結；刪除前的資料有備份。"""
        self.app.accounts_tree.selection_set('1')
        self.app.delete_account()
        question = self.dialogs.texts('askyesno')[0]
        self.assertIn('1 個帳號', question)
        self.assertIn('航空帳號', question)
        self.assertNotIn('air_secret', question)
        self.assertEqual([a['name'] for a in self.data['accounts']], ['主帳號'])
        self.assertEqual([c['account'] for c in self.data['characters']], ['主帳號', '', ''])
        self.assertEqual(self.data['airline_account'], '')
        self.assertEqual(len(self.on_disk()['accounts']), 1)
        backups = sorted(ro_notes.AUTO_BACKUPS.glob('pre_*.roenc'))
        self.assertEqual(len(backups), 1)
        self.assertIn('刪除帳號', backups[0].name)
        self.assertEqual(len(self.read_file(backups[0])['accounts']), 2)

    def test_cancelled_delete_changes_nothing(self):
        """在確認框按「否」：什麼都沒刪，也不產生備份。"""
        before = ro_notes.VAULT.read_bytes()
        self.dialogs.yesno_default = False
        self.app.accounts_tree.selection_set('1')
        self.app.chars_tree.selection_set('0')
        self.app.air_tree.selection_set('0')
        self.app.library_tree.selection_set('notes:0')
        self.app.delete_account()
        self.app.delete_character()
        self.app.delete_route()
        self.app.delete_library_item()
        self.assertEqual(ro_notes.VAULT.read_bytes(), before)
        self.assertEqual(self.data, sample_data())
        self.assertEqual(self.backup_names('pre_*.roenc'), [])

    def test_delete_character_keeps_routes(self):
        """刪除角色：照片跟著角色消失，航點保留（規則同 v2.4）。"""
        self.app.chars_tree.selection_set('0')
        self.app.delete_character()
        self.assertEqual([c['name'] for c in self.data['characters']], ['貓貓01', '貓貓02'])
        self.assertEqual(len(self.data['routes']), 3)
        self.assertIn('照片', self.dialogs.texts('askyesno')[0])
        self.assertEqual(len(self.backup_names('pre_*.roenc')), 1)

    def test_delete_route_and_note(self):
        """刪除航點與筆記：只刪選取的那一筆。"""
        self.app.air_tree.selection_set('1')
        self.app.delete_route()
        self.assertEqual([r['destination'] for r in self.data['routes']], ['古城入口', '首都'])
        self.app.library_tree.selection_set('notes:1')
        self.app.delete_library_item()
        self.assertEqual([n['title'] for n in self.data['notes']], ['打寶筆記'])
        self.assertEqual(len(self.data['tables']), 2)
        stored = self.on_disk()
        self.assertEqual(len(stored['routes']), 2)
        self.assertEqual(len(stored['notes']), 1)

    def test_failed_backup_only_warns(self):
        """操作前備份失敗：只提醒，刪除照常進行（App.backup_before 回傳 False 而不丟錯）。"""
        with mock.patch.object(self.app.vault, 'backup_before', side_effect=OSError(28, 'No space left')):
            self.assertFalse(self.app.backup_before('刪除'))
            self.app.air_tree.selection_set('0')
            self.app.delete_route()
        self.assertEqual(len(self.data['routes']), 2)
        self.assertEqual(self.dialogs.kinds().count('showwarning'), 2)
        self.assertIn('備份', self.dialogs.texts('showwarning')[0])

    def test_backup_before_returns_true_and_writes_a_file(self):
        """App.backup_before 成功時回傳 True，並在自動備份資料夾留下一份 pre_ 檔。"""
        self.assertTrue(self.app.backup_before('測試'))
        names = self.backup_names('pre_*.roenc')
        self.assertEqual(len(names), 1)
        self.assertTrue(names[0].endswith('_測試.roenc'))
        self.assertEqual(self.dialogs.calls, [])


class LibraryTest(AppCase):
    """D-15、D-16：筆記頁的分類篩選與新增後的顯示。"""

    def test_category_filter_works_in_the_default_scope(self):
        """預設範圍「全部資料」下點分類有作用：同時篩選筆記與表格（v2.4 完全沒作用）。"""
        self.assertEqual(self.app.library_scope.get(), '全部資料')
        self.assertEqual(self.library_rows(), ['notes:0', 'notes:1', 'tables:0', 'tables:1'])
        self.assertEqual(list(self.app.category_list.get(0, 'end')), ['全部', '攻略', '買賣', '未分類'])  # v3.0：未分類固定最後
        self.select_category('攻略')
        self.assertEqual(self.library_rows(), ['notes:0', 'tables:0'])
        self.assertEqual(self.app.current_library_category(), '攻略')
        self.select_category('買賣')
        self.assertEqual(self.library_rows(), ['tables:1'])
        self.select_category('全部')
        self.assertEqual(len(self.library_rows()), 4)

    def test_category_falls_back_when_scope_no_longer_has_it(self):
        """切換範圍後原本的分類不存在時，自動回到「全部」，不會出現空白清單。"""
        self.select_category('買賣')
        self.app.library_scope.set('表格')
        self.app.refresh_notes()
        self.assertEqual(self.library_rows(), ['tables:1'])
        self.assertEqual(self.app.current_library_category(), '買賣')
        self.app.library_scope.set('筆記')
        self.app.refresh_notes()
        self.assertEqual(self.app.current_library_category(), '全部')
        self.assertEqual(self.library_rows(), ['notes:0', 'notes:1'])

    def test_search_text_filters_both_kinds(self):
        """搜尋文字比對分類、名稱與內文（表格是欄位名稱）。"""
        self.app.library_query.set('卡片')
        self.assertEqual(self.library_rows(), ['notes:0'])
        self.app.library_query.set('價格')
        self.assertEqual(self.library_rows(), ['tables:1'])
        self.app.library_query.set('')
        self.assertEqual(len(self.library_rows()), 4)

    def test_reveal_changes_nothing_when_the_item_is_already_visible(self):
        """項目本來就看得到時，範圍、分類與搜尋文字都不動，只選取它。"""
        self.app.library_scope.set('表格')
        self.select_category('攻略')
        self.app.library_query.set('素材')
        self.assertTrue(self.app.reveal_library_item('tables', 0))
        self.assertEqual(self.app.library_scope.get(), '表格')
        self.assertEqual(self.app.current_library_category(), '攻略')
        self.assertEqual(self.app.library_query.get(), '素材')
        self.assertEqual(self.app.library_tree.selection(), ('tables:0',))

    def test_reveal_adjusts_scope_category_and_search(self):
        """項目被篩掉時：範圍改成「全部資料」、分類改成「全部」、清掉搜尋文字，然後選取它。"""
        self.app.library_scope.set('筆記')
        self.select_category('攻略')
        self.app.library_query.set('卡片')
        self.assertTrue(self.app.reveal_library_item('tables', 1))
        self.assertEqual(self.app.library_scope.get(), '全部資料')
        self.assertEqual(self.app.current_library_category(), '全部')
        self.assertEqual(self.app.library_query.get(), '')
        self.assertEqual(self.app.library_tree.selection(), ('tables:1',))

    def test_new_table_is_visible_and_selected_even_in_notes_scope(self):
        """D-16：範圍停在「筆記」時新增表格，新表格看得到、被選取，並直接開啟。"""
        self.app.library_scope.set('筆記')
        self.app.refresh_notes()
        opened = []
        self.app.open_table = lambda: opened.append(self.app.library_selected())
        fields = {'name': '新表格', 'category': '', 'columns': '甲,乙'}
        with mock.patch.object(ro_notes, 'dialog', return_value=fields):
            self.app.add_table()
        self.assertEqual(self.data['tables'][2], {'name': '新表格', 'category': '未分類', 'columns': ['甲', '乙'], 'rows': []})
        self.assertEqual(self.app.library_scope.get(), '全部資料')
        self.assertEqual(self.app.library_tree.selection(), ('tables:2',))
        self.assertEqual(opened, [('tables', 2)])
        self.assertEqual(self.dialogs.calls, [])
        self.assertEqual(self.on_disk()['tables'][2]['name'], '新表格')

    def test_new_note_is_visible_and_selected(self):
        """D-16：範圍停在「表格」、分類停在別的分類時新增筆記，新筆記看得到並被選取。"""
        self.app.library_scope.set('表格')
        self.select_category('買賣')
        fields = {'category': '心得', 'title': '新筆記', 'body': 'x', 'blocks': [{'type': 'text', 'text': 'x', 'tags': []}]}
        self.app.note_form = lambda old=None: fields
        self.app.add_note()
        self.assertEqual(self.data['notes'][2]['title'], '新筆記')
        self.assertEqual(self.app.library_tree.selection(), ('notes:2',))
        self.assertEqual(self.app.library_scope.get(), '全部資料')
        self.assertIn('心得', list(self.app.category_list.get(0, 'end')))

    def test_search_result_opens_a_table_even_in_notes_scope(self):
        """全域搜尋點到表格時，就算筆記頁的範圍停在「筆記」也能選到並開啟。"""
        self.app.library_scope.set('筆記')
        self.app.refresh_notes()
        opened = []
        self.app.open_table = lambda: opened.append(self.app.library_selected())
        self.app.global_query.set('價目表')
        self.app.search_tree.selection_set('0')
        self.app.open_search_result()
        self.assertEqual(opened, [('tables', 1)])


class AirlineTest(AppCase):
    """D-29：航點表單的角色下拉只列出航空帳號的角色。"""

    def test_only_airline_characters_are_offered(self):
        """有設定航空帳號時，只列出那個帳號的角色。"""
        self.assertEqual(self.app.route_pilot_choices(), ['貓貓01', '貓貓02'])

    def test_previous_pilot_is_kept_when_editing(self):
        """修改既有航點時，原本的角色就算不屬於航空帳號也留在選單裡。"""
        self.assertEqual(self.app.route_pilot_choices('劍士甲'), ['貓貓01', '貓貓02', '劍士甲'])
        self.assertEqual(self.app.route_pilot_choices('貓貓01'), ['貓貓01', '貓貓02'])

    def test_all_characters_without_an_airline_account(self):
        """沒有設定航空帳號（或設定指到不存在的帳號）時，列出全部角色。"""
        self.data['airline_account'] = ''
        self.assertEqual(self.app.route_pilot_choices(), ['劍士甲', '貓貓01', '貓貓02'])
        self.data['airline_account'] = '已經刪掉的帳號'
        self.assertEqual(self.app.route_pilot_choices(), ['劍士甲', '貓貓01', '貓貓02'])

    def test_form_explains_when_there_is_nobody_to_choose(self):
        """航空帳號底下沒有角色時，說明原因並且不開表單。"""
        for character in self.data['characters']:
            character['account'] = '主帳號'
        self.assertIsNone(self.app.route_form())
        self.assertEqual(self.dialogs.kinds(), ['showinfo'])
        self.assertIn('航空帳號', self.dialogs.all_text())
        self.dialogs.calls.clear()
        self.data['characters'].clear()
        self.data['airline_account'] = ''
        self.assertIsNone(self.app.route_form())
        self.assertIn('新增角色', self.dialogs.all_text())


class SaveTest(AppCase):
    """App.save 回傳是否成功；失敗時提供「另存到其他位置」的緊急出口。"""

    def fail_saving(self):
        """讓接下來的存檔一律失敗（模擬磁碟滿了）。"""
        patcher = mock.patch.object(self.app.vault, 'save', side_effect=OSError(28, 'No space left on device'))
        patcher.start()
        self.addCleanup(patcher.stop)
        return patcher

    def test_successful_save_returns_true(self):
        """正常存檔回傳 True，資料寫進資料檔，不顯示任何訊息。"""
        self.data['airline_account'] = '主帳號'
        self.assertTrue(self.app.save())
        self.assertEqual(self.on_disk()['airline_account'], '主帳號')
        self.assertFalse(self.app.unsaved)
        self.assertEqual(self.dialogs.calls, [])

    def test_failed_save_offers_to_save_elsewhere(self):
        """存檔失敗：回傳 False、詢問是否另存；另存的檔案含有尚未寫入的修改，用主密碼打得開。"""
        self.fail_saving()
        rescue = self.base / 'rescue.roenc'
        self.dialogs.save_path = str(rescue)
        before = ro_notes.VAULT.read_bytes()
        self.data['airline_account'] = '尚未寫入的修改'
        self.assertFalse(self.app.save())
        self.assertTrue(self.app.unsaved)
        self.assertIn('尚未儲存', self.app.status.get())
        self.assertEqual(self.dialogs.kinds(), ['askyesno', 'asksaveasfilename', 'showinfo'])
        self.assertIn('儲存失敗', self.dialogs.texts('askyesno')[0])
        self.assertIn(str(rescue), self.dialogs.texts('showinfo')[0])
        self.assertEqual(ro_notes.VAULT.read_bytes(), before)
        _salt, _fernet, rescued = ro_notes.load_vault_file(rescue, PASSWORD)
        self.assertEqual(rescued['airline_account'], '尚未寫入的修改')
        self.assertEqual(rescued, self.data)

    def test_user_may_decline_the_rescue_copy(self):
        """使用者選擇不另存：仍然回傳 False，不寫任何檔案。"""
        self.fail_saving()
        self.dialogs.yesno_default = False
        self.assertFalse(self.app.save())
        self.assertEqual(self.dialogs.kinds(), ['askyesno'])
        self.assertTrue(self.app.unsaved)

    def test_rescue_copy_can_be_retried_or_given_up(self):
        """另存的位置也寫不進去時，可以換位置再試；放棄時回傳 False。"""
        self.fail_saving()
        self.dialogs.save_path = str(self.base / 'no-such-folder' / 'rescue.roenc')
        self.dialogs.yesno_answers = [True, False]
        self.assertFalse(self.app.save())
        self.assertEqual(self.dialogs.kinds(), ['askyesno', 'asksaveasfilename', 'askyesno'])
        self.assertIn('另存失敗', self.dialogs.texts('askyesno')[1])

    def test_later_successful_save_clears_the_unsaved_state(self):
        """之後存檔成功時，「尚未儲存」的狀態解除。"""
        patcher = self.fail_saving()
        self.dialogs.yesno_default = False
        self.data['airline_account'] = '主帳號'
        self.assertFalse(self.app.save())
        patcher.stop()
        self.assertTrue(self.app.save())
        self.assertFalse(self.app.unsaved)
        self.assertIn('已儲存', self.app.status.get())
        self.assertEqual(self.on_disk()['airline_account'], '主帳號')

    def test_closing_with_unsaved_changes_asks_first(self):
        """資料還沒寫進磁碟就關視窗：會再存一次；仍然失敗而且使用者不想結束時，視窗不關。"""
        self.fail_saving()
        self.dialogs.yesno_default = False
        self.app.unsaved = True
        self.app.on_close()
        self.assertTrue(self.app.root.winfo_exists())
        self.assertIn('尚未儲存', self.dialogs.texts('askyesno')[-1])
        self.dialogs.yesno_answers = [False, True]
        self.app.on_close()
        self.assertFalse(self.app.root.winfo_exists())

    def test_closing_normally_closes_table_editors(self):
        """正常關閉主視窗：先關閉所有表格編輯器（讓它們提交輸入中的儲存格），不問任何問題。"""
        editor = FakeEditor(self.data['tables'][0])
        self.app.register_table_editor(editor)
        self.app.on_close()
        self.assertEqual(editor.closed, 1)
        self.assertFalse(self.app.root.winfo_exists())
        self.assertEqual(self.dialogs.calls, [])


class TableEditorRegistryTest(AppCase):
    """D-06、D-07：表格編輯器登記表與 close_table_editors。"""

    def test_register_find_and_unregister(self):
        """登記之後找得到；同一張表只會有一個；取消登記後找不到。"""
        first, second = self.data['tables']
        editor = FakeEditor(first)
        self.assertEqual(self.app.table_editors, {})
        self.assertIsNone(self.app.find_table_editor(first))
        self.app.register_table_editor(editor)
        self.assertIs(self.app.find_table_editor(first), editor)
        self.assertIsNone(self.app.find_table_editor(second))
        self.assertIsNone(self.app.find_table_editor(copy.deepcopy(first)))
        self.assertEqual(len(self.app.table_editors), 1)
        self.app.unregister_table_editor(editor)
        self.app.unregister_table_editor(editor)
        self.assertEqual(self.app.table_editors, {})

    def test_close_one_table_or_all(self):
        """可以只關某一張表的編輯器，也可以全部關；回傳關了幾個，登記表跟著清掉。"""
        first, second = self.data['tables']
        one, two = FakeEditor(first), FakeEditor(second)
        self.app.register_table_editor(one)
        self.app.register_table_editor(two)
        self.assertEqual(self.app.close_table_editors(first), 1)
        self.assertEqual((one.closed, two.closed), (1, 0))
        self.assertIsNone(self.app.find_table_editor(first))
        self.assertIs(self.app.find_table_editor(second), two)
        self.assertEqual(self.app.close_table_editors(first), 0)
        self.app.register_table_editor(one)
        self.assertEqual(self.app.close_table_editors(), 2)
        self.assertEqual((one.closed, two.closed), (2, 1))
        self.assertEqual(self.app.table_editors, {})
        self.assertEqual(self.app.close_table_editors(), 0)

    def test_editor_may_unregister_itself_while_closing(self):
        """編輯器在 close() 裡自己取消登記（真正的視窗會這樣做）不會出錯。"""
        table = self.data['tables'][0]
        editor = FakeEditor(table)
        editor.on_close = lambda: self.app.unregister_table_editor(editor)
        self.app.register_table_editor(editor)
        self.assertEqual(self.app.close_table_editors(), 1)
        self.assertEqual(self.app.table_editors, {})

    def test_one_failing_editor_does_not_block_the_others(self):
        """其中一個編輯器關閉時出錯：其他的照樣關閉，錯誤寫進記錄檔（不含帳號密碼）。"""
        first, second = self.data['tables']

        def explode():
            """模擬關閉時出錯，訊息裡故意帶著帳號密碼。"""
            raise RuntimeError('main_secret')

        bad, good = FakeEditor(first, explode), FakeEditor(second)
        self.app.register_table_editor(bad)
        self.app.register_table_editor(good)
        self.assertEqual(self.app.close_table_editors(), 2)
        self.assertEqual(good.closed, 1)
        self.assertEqual(self.app.table_editors, {})
        log = ro_notes.error_log_path().read_text(encoding='utf-8')
        self.assertIn('RuntimeError', log)
        self.assertNotIn('main_secret', log)

    def test_opening_a_table_twice_lifts_the_existing_window(self):
        """同一張表再開一次：把已經開著的視窗拉到前面，不會開第二個（D-07）。"""
        editor = FakeEditor(self.data['tables'][0])
        self.app.register_table_editor(editor)
        self.app.library_tree.selection_set('tables:0')
        self.app.open_table()
        self.app.open_table()
        self.assertEqual(editor.lifted, 2)
        self.assertEqual(len(self.app.table_editors), 1)
        self.assertEqual(self.dialogs.calls, [])

    def test_deleting_a_table_closes_its_editor_first(self):
        """刪除表格：先關閉它的編輯器（這時表格還在資料裡），再刪除；別張表的編輯器不受影響（D-06）。"""
        first, second = self.data['tables']
        still_there = []
        doomed = FakeEditor(first, lambda: still_there.append(any(t is first for t in self.data['tables'])))
        other = FakeEditor(second)
        self.app.register_table_editor(doomed)
        self.app.register_table_editor(other)
        self.app.library_tree.selection_set('tables:0')
        self.app.delete_table()
        self.assertEqual(still_there, [True])
        self.assertEqual(doomed.closed, 1)
        self.assertEqual(other.closed, 0)
        self.assertEqual([t['name'] for t in self.data['tables']], ['價目表'])
        self.assertIs(self.app.find_table_editor(second), other)
        self.assertIn('1 張表格', self.dialogs.texts('askyesno')[0])
        self.assertEqual(len(self.backup_names('pre_*.roenc')), 1)

    def test_cancelled_delete_leaves_the_editor_open(self):
        """刪除表格時在確認框按「否」：編輯器不會被關掉。"""
        editor = FakeEditor(self.data['tables'][0])
        self.app.register_table_editor(editor)
        self.dialogs.yesno_default = False
        self.app.library_tree.selection_set('tables:0')
        self.app.delete_library_item()
        self.assertEqual(editor.closed, 0)
        self.assertEqual(len(self.data['tables']), 2)

    def test_editing_a_table_from_the_main_window_keeps_the_editor_open(self):
        """在主視窗「修改表格」只改名稱與分類（規格第 9 節）：表單沒有欄位那一項，欄位與資料不動，
        這張表的編輯器不會被關掉，也不需要備份。

        （v2.8 步驟 2 調整：原本這裡測的是「在主視窗改欄位會先關閉編輯器並備份」，
        規格把改欄位移到表格視窗裡了，所以改成測新的行為。）
        """
        table = self.data['tables'][0]
        editor = FakeEditor(table)
        self.app.register_table_editor(editor)
        self.app.library_tree.selection_set('tables:0')
        fields = {'name': '素材總表', 'category': '買賣'}
        with mock.patch.object(ro_notes, 'dialog', return_value=fields) as form:
            self.app.edit_table()
        self.assertEqual([key for key, _label in form.call_args.args[2]], ['name', 'category'])
        self.assertEqual(editor.closed, 0)
        self.assertIs(self.app.find_table_editor(table), editor)
        self.assertEqual((table['name'], table['category']), ('素材總表', '買賣'))
        self.assertEqual(table['columns'], ['名稱', '數量'])
        self.assertEqual(table['rows'], [['鐵礦', '10']])
        self.assertEqual(self.backup_names('pre_*.roenc'), [])
        self.assertEqual(self.on_disk()['tables'][0]['name'], '素材總表')
        self.assertEqual(self.app.library_tree.selection(), ('tables:0',))

    def test_table_editor_follows_the_protocol(self):
        """登記在 table_editors 的表格編輯器提供 table、close()（只執行一次）與 lift()。

        （v2.8 步驟 2 調整：原本測的是包裝舊表格視窗的 TableWindowHandle；
        舊視窗已經由 table_editor.TableEditor 取代，所以改成對真正的編輯器檢查同一份協定。）
        """
        table = self.data['tables'][0]
        editor = self.app.open_table_editor(table)
        window = editor.window
        self.addCleanup(self.destroy_window, window)
        self.assertIsInstance(editor, table_editor.TableEditor)
        self.assertIs(editor.table, table)
        with mock.patch.object(window, 'deiconify') as deiconify, \
                mock.patch.object(window, 'lift') as lift, \
                mock.patch.object(editor.tree, 'focus_set') as focus_set:
            editor.lift()
        deiconify.assert_called_once_with()
        lift.assert_called_once_with()
        focus_set.assert_called_once_with()
        editor.close()
        editor.close()
        self.assertFalse(window.winfo_exists())
        self.assertEqual(self.app.table_editors, {})


class TableWindowTest(AppCase):
    """從主視窗開啟的表格視窗就是 v2.8 的表格編輯器，而且有登記在 table_editors（視窗全程隱藏）。

    （v2.8 步驟 2 調整：這個類別原本叫 LegacyTableWindowTest，測的是暫時保留的 v2.4 表格視窗；
    舊視窗已經移除，同樣的檢查改成對新的編輯器進行。更完整的測試在 test_table_editor.py。）
    """

    def setUp(self):
        """開啟第一張表格的視窗（測試期間子視窗一律隱藏，見 TkCase.setUp）。"""
        super().setUp()
        self.table = self.data['tables'][0]
        self.app.library_tree.selection_set('tables:0')
        self.app.open_table()
        self.handle = self.app.find_table_editor(self.table)
        self.addCleanup(self.destroy_window, self.handle.window)

    def grid(self):
        """找出表格視窗裡顯示資料的清單元件。"""
        found = []

        def walk(widget):
            """往下找所有的 Treeview。"""
            for child in widget.winfo_children():
                if isinstance(child, ro_notes.ttk.Treeview):
                    found.append(child)
                walk(child)

        walk(self.handle.window)
        self.assertEqual(len(found), 1)
        return found[0]

    def button(self, label):
        """找出表格視窗工具列上指定文字的按鈕。"""
        found = []

        def walk(widget):
            """往下找所有文字相符的按鈕。"""
            for child in widget.winfo_children():
                if isinstance(child, ro_notes.ttk.Button) and child.cget('text') == label:
                    found.append(child)
                walk(child)

        walk(self.handle.window)
        self.assertEqual(len(found), 1)
        return found[0]

    def test_window_opens_registered_and_shows_rows(self):
        """開啟後登記在 table_editors，清單顯示表格的欄位與資料。

        欄位在元件裡的代號是 c0、c1…，欄名只當標題文字（D-09），目前欄的標題前面有記號。
        """
        self.assertIsInstance(self.handle, table_editor.TableEditor)
        self.assertIs(self.handle.table, self.table)
        self.assertEqual(self.handle.window.title(), '表格：素材表')
        grid = self.grid()
        self.assertEqual(list(grid['columns']), ['c0', 'c1'])
        titles = [grid.heading(column, 'text') for column in grid['columns']]
        self.assertEqual(titles, [table_editor.CURRENT_MARK + '名稱', '數量'])
        self.assertEqual(list(grid.item('0', 'values')), ['鐵礦', '10'])
        self.assertEqual(self.dialogs.calls, [])

    def test_closing_through_the_registry_destroys_the_window(self):
        """close_table_editors 會把視窗關掉並清掉登記；之後可以再開一個新的。"""
        window = self.handle.window
        self.assertEqual(self.app.close_table_editors(self.table), 1)
        self.assertFalse(window.winfo_exists())
        self.assertEqual(self.app.table_editors, {})
        self.app.open_table()
        again = self.app.find_table_editor(self.table)
        self.addCleanup(self.destroy_window, again.window)
        self.assertIsNot(again, self.handle)
        self.assertTrue(again.window.winfo_exists())

    def test_user_closing_the_window_unregisters_it(self):
        """使用者自己關閉視窗（這裡直接呼叫登記物件的 close）之後，登記表裡就沒有它了。"""
        self.handle.close()
        self.assertEqual(self.app.table_editors, {})
        self.assertFalse(self.handle.window.winfo_exists())
        self.handle.close()

    def test_deleting_the_table_closes_the_real_window(self):
        """在主視窗刪除表格時，開著的表格視窗會先被關掉（D-06）。"""
        window = self.handle.window
        self.app.delete_table()
        self.assertFalse(window.winfo_exists())
        self.assertEqual([t['name'] for t in self.data['tables']], ['價目表'])
        self.assertEqual(self.app.table_editors, {})

    def test_row_buttons(self):
        """新增列、刪除選取列：沒選取時提示；有選取時確認後刪除並先備份；資料都寫進資料檔。

        （v2.8 步驟 2 調整：新的工具列「新增列」直接加一列空白列，不再跳出表單；
        「刪除列」改名為「刪除選取列」。儲存格的內容改由編輯器的 commit_cell 寫入。）
        """
        self.button('新增列').invoke()
        self.assertEqual(self.table['rows'], [['鐵礦', '10'], ['', '']])
        self.assertTrue(self.handle.commit_cell(1, 0, '鋼鐵'))
        self.assertTrue(self.handle.commit_cell(1, 1, '3'))
        self.assertEqual(self.table['rows'], [['鐵礦', '10'], ['鋼鐵', '3']])
        self.assertEqual(self.on_disk()['tables'][0]['rows'], [['鐵礦', '10'], ['鋼鐵', '3']])
        self.grid().selection_set(())
        self.button('刪除選取列').invoke()
        self.assertEqual(self.dialogs.kinds(), ['showinfo'])
        self.assertIn('請先選取', self.dialogs.all_text())
        self.assertEqual(len(self.table['rows']), 2)
        self.grid().selection_set('0')
        self.button('刪除選取列').invoke()
        self.assertEqual(self.table['rows'], [['鋼鐵', '3']])
        self.assertEqual(self.on_disk()['tables'][0]['rows'], [['鋼鐵', '3']])
        self.assertEqual(len(self.backup_names('pre_*_刪除列.roenc')), 1)
        self.assertEqual(list(self.grid().item('0', 'values')), ['鋼鐵', '3'])

    def test_export_button_reports_failure(self):
        """匯出 CSV：成功時寫出檔案；目標寫不進去時顯示「匯出失敗」（D-30）。"""
        target = self.base / 'table.csv'
        self.dialogs.save_path = str(target)
        self.button('匯出 CSV').invoke()
        self.assertEqual(target.read_bytes().decode('utf-8-sig').splitlines(), ['名稱,數量', '鐵礦,10'])
        blocked = self.base / 'blocked.csv'
        blocked.mkdir()
        self.dialogs.save_path = str(blocked)
        self.button('匯出 CSV').invoke()
        self.assertEqual(self.dialogs.kinds().count('showerror'), 1)
        self.assertIn('匯出失敗', self.dialogs.all_text())


class ExportTest(AppCase):
    """D-30：匯出 CSV 失敗時要有訊息。"""

    def test_export_writes_a_csv_excel_can_read(self):
        """匯出的檔案是 UTF-8 加 BOM，第一列是欄名。"""
        target = self.base / 'out.csv'
        self.assertTrue(self.app.export_table_to(self.data['tables'][0], target))
        raw = target.read_bytes()
        self.assertTrue(raw.startswith(b'\xef\xbb\xbf'))
        self.assertEqual(raw.decode('utf-8-sig').splitlines(), ['名稱,數量', '鐵礦,10'])
        self.assertEqual(self.dialogs.calls, [])

    def test_locked_or_unwritable_target_shows_a_message(self):
        """目標寫不進去（這裡用一個資料夾當目標）：回傳 False 並顯示「匯出失敗」，不是無聲失敗。"""
        target = self.base / 'folder.csv'
        target.mkdir()
        self.assertFalse(self.app.export_table_to(self.data['tables'][0], target))
        self.assertEqual(self.dialogs.kinds(), ['showerror'])
        self.assertIn('匯出失敗', self.dialogs.all_text())
        self.assertIn(str(target), self.dialogs.all_text())


class RestoreUiTest(AppCase):
    """D-04：還原備份的畫面流程與訊息。"""

    BACKUP_DATA = {'accounts': [{'name': '備份帳號', 'login': 'b', 'password': 'p', 'memo': ''}],
                   'characters': [], 'routes': [],
                   'notes': [{'title': '備份裡的筆記', 'category': '一般', 'body': 'x'}]}

    def setUp(self):
        """多準備一個用另一個密碼加密的備份檔。"""
        super().setUp()
        self.backup = self.write_backup_file(self.base / 'backups' / 'old.roenc', self.BACKUP_DATA)
        self.dialogs.open_path = str(self.backup)

    def test_full_restore_through_the_dialogs(self):
        """完整流程：資料換成備份、畫面更新、表格編輯器被關閉、還原前的資料另存一份。"""
        before = ro_notes.VAULT.read_bytes()
        editor = FakeEditor(self.data['tables'][0])
        self.app.register_table_editor(editor)
        self.app.accounts_tree.selection_set('0')
        self.dialogs.string_answers = [OTHER_PASSWORD]
        self.app.restore()
        self.assertEqual(self.dialogs.kinds(), ['askopenfilename', 'askstring', 'askyesno', 'showinfo'])
        self.assertEqual(self.app.data['accounts'][0]['name'], '備份帳號')
        self.assertEqual(self.app.data['notes'][0]['category'], '未分類')
        self.assertEqual(ro_notes.VAULT.read_bytes(), self.backup.read_bytes())
        self.assertEqual(editor.closed, 1)
        self.assertEqual(self.app.table_editors, {})
        self.assertEqual(self.app.accounts_tree.item('0', 'values')[0], '備份帳號')
        self.assertEqual(self.app.accounts_tree.selection(), ())
        self.assertEqual(self.library_rows(), ['notes:0'])
        saved = sorted(ro_notes.AUTO_BACKUPS.glob('pre_*_還原.roenc'))
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0].read_bytes(), before)
        done = self.dialogs.texts('showinfo')[0]
        self.assertIn('還原完成', done)
        self.assertIn(saved[0].name, done)
        # 之後的存檔使用備份的主密碼。
        self.assertTrue(self.app.save())
        self.assertEqual(self.read_file(ro_notes.VAULT, OTHER_PASSWORD)['accounts'][0]['name'], '備份帳號')

    def test_editors_are_closed_before_anything_is_replaced(self):
        """表格編輯器在備份與取代「之前」就先關閉：輸入中的儲存格才會寫進舊資料並進到還原前的備份裡。"""
        before = ro_notes.VAULT.read_bytes()
        state = []

        def on_close():
            """記下關閉當下資料檔是不是還沒被換掉、操作前備份是不是還沒做。"""
            state.append((ro_notes.VAULT.read_bytes() == before, self.backup_names('pre_*.roenc')))

        self.app.register_table_editor(FakeEditor(self.data['tables'][0], on_close))
        ticket = ro_notes.verify_backup(self.backup, OTHER_PASSWORD)
        self.assertTrue(self.app.install_restore(ticket))
        self.assertEqual(state, [(True, [])])
        self.assertEqual(self.app.table_editors, {})

    def test_wrong_password_is_reported_and_nothing_changes(self):
        """備份密碼錯誤：明確說是密碼錯誤，資料與檔案都沒變，也不產生備份。"""
        before = ro_notes.VAULT.read_bytes()
        self.dialogs.string_answers = ['wrong-password']
        self.app.restore()
        self.assertEqual(self.dialogs.kinds(), ['askopenfilename', 'askstring', 'showerror'])
        self.assertIn('主密碼錯誤', self.dialogs.all_text())
        self.assertIn('沒有變更', self.dialogs.all_text())
        self.assertEqual(ro_notes.VAULT.read_bytes(), before)
        self.assertEqual(self.app.data, sample_data())
        self.assertEqual(self.backup_names(), [])

    def test_invalid_file_is_reported_before_asking_for_a_password(self):
        """選到的不是備份檔：直接說明檔案無效，不問密碼，也不說成密碼錯誤。"""
        junk = self.base / 'junk.roenc'
        junk.write_text('這不是備份', encoding='utf-8')
        self.dialogs.open_path = str(junk)
        self.app.restore()
        self.assertEqual(self.dialogs.kinds(), ['askopenfilename', 'showerror'])
        self.assertIn('不是有效的備份檔', self.dialogs.all_text())
        self.assertNotIn('密碼錯誤', self.dialogs.all_text())

    def test_backup_with_missing_sections_is_reported_as_invalid(self):
        """密碼對了但內容不是完整的資料：說明內容無效（不是密碼錯誤），資料不變。"""
        partial = self.write_backup_file(self.base / 'partial.roenc', {'notes': []})
        self.dialogs.open_path = str(partial)
        self.dialogs.string_answers = [OTHER_PASSWORD]
        self.app.restore()
        self.assertEqual(self.dialogs.kinds()[-1], 'showerror')
        self.assertIn('無效', self.dialogs.all_text())
        self.assertNotIn('密碼錯誤', self.dialogs.all_text())
        self.assertEqual(self.app.data, sample_data())

    def test_declining_the_confirmation_changes_nothing(self):
        """在「重要確認」按否：不還原、不備份、編輯器也不會被關掉。"""
        before = ro_notes.VAULT.read_bytes()
        editor = FakeEditor(self.data['tables'][0])
        self.app.register_table_editor(editor)
        self.dialogs.string_answers = [OTHER_PASSWORD]
        self.dialogs.yesno_default = False
        self.app.restore()
        self.assertEqual(ro_notes.VAULT.read_bytes(), before)
        self.assertEqual(editor.closed, 0)
        self.assertEqual(self.backup_names(), [])

    def test_cancelling_the_file_or_password_dialog_does_nothing(self):
        """沒選檔案、或在密碼框按取消：直接結束，沒有任何訊息。"""
        self.dialogs.open_path = ''
        self.app.restore()
        self.assertEqual(self.dialogs.kinds(), ['askopenfilename'])
        self.dialogs.calls.clear()
        self.dialogs.open_path = str(self.backup)
        self.app.restore()
        self.assertEqual(self.dialogs.kinds(), ['askopenfilename', 'askstring'])
        self.assertEqual(self.app.data, sample_data())

    def test_write_failure_says_nothing_was_changed(self):
        """寫入資料檔失敗（取代之前）：說明目前的資料沒有變更，不說成密碼錯誤。"""
        before = ro_notes.VAULT.read_bytes()
        ticket = ro_notes.verify_backup(self.backup, OTHER_PASSWORD)
        with mock.patch.object(ro_notes, 'write_bytes_atomic', side_effect=PermissionError(13, 'denied')):
            self.assertFalse(self.app.install_restore(ticket))
        text = self.dialogs.texts('showerror')[0]
        self.assertIn('沒有變更', text)
        self.assertNotIn('密碼錯誤', text)
        self.assertEqual(ro_notes.VAULT.read_bytes(), before)
        self.assertEqual(self.app.data, sample_data())

    def test_error_after_the_replace_is_reported_truthfully(self):
        """取代之後才出錯（這裡是更新畫面失敗）：如實說明檔案已經換了，不可顯示成密碼錯誤。"""
        ticket = ro_notes.verify_backup(self.backup, OTHER_PASSWORD)
        with mock.patch.object(self.app, 'refresh_all', side_effect=ValueError('畫面壞了')):
            self.assertTrue(self.app.install_restore(ticket))
        self.assertEqual(self.dialogs.kinds(), ['showerror'])
        text = self.dialogs.all_text()
        self.assertIn('已經換成備份', text)
        self.assertNotIn('密碼錯誤', text)
        self.assertNotIn('檔案無效', text)
        self.assertNotIn('沒有變更', text)
        self.assertEqual(ro_notes.VAULT.read_bytes(), self.backup.read_bytes())
        self.assertEqual(self.app.data['accounts'][0]['name'], '備份帳號')

    def test_load_error_after_the_replace_is_reported_truthfully(self):
        """取代之後載入資料出錯：說明備份檔已經取代資料檔，請重新開啟。"""
        ticket = ro_notes.verify_backup(self.backup, OTHER_PASSWORD)
        with mock.patch.object(ro_notes.records, 'migrate', side_effect=RuntimeError('boom')):
            self.assertTrue(self.app.install_restore(ticket))
        text = self.dialogs.texts('showerror')[0]
        self.assertIn('已經取代', text)
        self.assertNotIn('密碼錯誤', text)
        self.assertEqual(ro_notes.VAULT.read_bytes(), self.backup.read_bytes())

    def test_failed_pre_restore_backup_lets_the_user_stop(self):
        """還原前的備份做不成：詢問是否仍要繼續；選否就什麼都不動。"""
        before = ro_notes.VAULT.read_bytes()
        ticket = ro_notes.verify_backup(self.backup, OTHER_PASSWORD)
        self.dialogs.yesno_answers = [False]
        with mock.patch.object(self.app.vault, 'backup_before', side_effect=OSError(28, 'No space left')):
            self.assertFalse(self.app.install_restore(ticket))
        self.assertEqual(self.dialogs.kinds(), ['askyesno'])
        self.assertIn('無法先備份', self.dialogs.all_text())
        self.assertEqual(ro_notes.VAULT.read_bytes(), before)
        self.assertEqual(self.app.data, sample_data())

    def test_restore_as_the_first_write_of_the_day_reaches_the_daily_backup(self):
        """還原是當天第一次寫入：被換掉的資料進了今天的每日備份（D-03）。

        之後再做 10 次會產生操作前備份的動作，pre_…_還原 被擠掉了，被換掉的資料還是找得回來。
        """
        before = ro_notes.VAULT.read_bytes()
        self.assertEqual(self.backup_names(), [])
        ticket = ro_notes.verify_backup(self.backup, OTHER_PASSWORD)
        ticks = iter(datetime(2026, 11, 15, 9, 0, 0) + timedelta(seconds=step) for step in range(1000))
        with mock.patch.object(ro_notes, 'now', lambda: next(ticks)):
            self.assertTrue(self.app.install_restore(ticket))
            daily = ro_notes.AUTO_BACKUPS / 'RO_20261115.roenc'
            self.assertEqual(self.backup_names('RO_*.roenc'), [daily.name])
            self.assertEqual(daily.read_bytes(), before)
            self.assertEqual(len(self.backup_names('pre_*_還原.roenc')), 1)
            self.assertNotIn('每日備份', self.dialogs.texts('showinfo')[0])
            for _ in range(ro_notes.Vault.PRE_KEEP):
                self.assertTrue(self.app.backup_before('刪除列'))
                self.assertTrue(self.app.save())
        self.assertEqual(self.backup_names('pre_*_還原.roenc'), [])
        self.assertEqual(len(self.backup_names('pre_*.roenc')), ro_notes.Vault.PRE_KEEP)
        self.assertEqual(self.backup_names('RO_*.roenc'), [daily.name])
        self.assertEqual(daily.read_bytes(), before)
        self.assertEqual(self.read_file(daily)['accounts'][0]['name'], '主帳號')

    def test_failed_daily_backup_during_restore_is_reported_but_does_not_stop_it(self):
        """還原時今天的每日備份做不成：還原照常完成，完成訊息如實說明，並提醒操作前備份只留最近 10 份。"""
        ticket = ro_notes.verify_backup(self.backup, OTHER_PASSWORD)
        with mock.patch.object(self.app.vault, 'daily_backup', side_effect=OSError(28, 'No space left')):
            self.assertTrue(self.app.install_restore(ticket))
        self.assertEqual(self.dialogs.kinds(), ['showinfo'])
        done = self.dialogs.texts('showinfo')[0]
        self.assertIn('還原完成', done)
        self.assertIn('每日備份沒有做成', done)
        self.assertIn('No space left', done)
        self.assertIn('最近 10 份', done)
        saved = self.backup_names('pre_*_還原.roenc')
        self.assertEqual(len(saved), 1)
        self.assertIn(saved[0], done)
        self.assertEqual(ro_notes.VAULT.read_bytes(), self.backup.read_bytes())
        self.assertEqual(self.app.data['accounts'][0]['name'], '備份帳號')
        # 每日備份正常時不多說；沒有操作前備份時，也不會提到一份不存在的檔案。
        self.assertEqual(self.app._restore_daily_note(None, saved[0]), '')
        alone = self.app._restore_daily_note(OSError(28, 'No space left'))
        self.assertIn('每日備份沒有做成', alone)
        self.assertNotIn('pre_', alone)


class UnlockTest(TkCase):
    """啟動時的解鎖流程與 D-26 的提示。"""

    def start(self):
        """不帶資料庫直接建立 App，讓它走解鎖流程。"""
        return ro_notes.App(self.make_window())

    def add_backups(self, count):
        """在自動備份資料夾放幾個假的備份檔。"""
        ro_notes.AUTO_BACKUPS.mkdir(parents=True, exist_ok=True)
        for day in range(1, count + 1):
            (ro_notes.AUTO_BACKUPS / f'RO_202611{day:02d}.roenc').write_bytes(b'x')

    def test_corrupt_vault_points_to_the_auto_backups(self):
        """資料檔損毀：訊息指出自動備份資料夾的位置與備份數量，程式不繼續。"""
        ro_notes.ROOT.mkdir(parents=True)
        ro_notes.VAULT.write_text('壞掉的檔案', encoding='utf-8')
        self.add_backups(2)
        self.dialogs.string_answers = ['any-password']
        app = self.start()
        self.assertFalse(app.ready)
        self.assertIsNone(app.vault.data)
        self.assertEqual(self.dialogs.kinds(), ['askstring', 'showerror'])
        text = self.dialogs.texts('showerror')[0]
        self.assertIn('格式有誤', text)
        self.assertIn(str(ro_notes.AUTO_BACKUPS), text)
        self.assertIn('2 份', text)
        self.assertNotIn('密碼錯誤', text)
        self.assertEqual(ro_notes.VAULT.read_text(encoding='utf-8'), '壞掉的檔案')

    def test_missing_vault_with_backups_asks_before_starting_over(self):
        """資料檔不見但備份還在：先說明備份的位置與數量；選「否」就結束，不建立新資料庫。"""
        self.add_backups(3)
        self.dialogs.yesno_default = False
        app = self.start()
        self.assertFalse(app.ready)
        self.assertEqual(self.dialogs.kinds(), ['askyesno'])
        text = self.dialogs.all_text()
        self.assertIn('找不到資料檔', text)
        self.assertIn(str(ro_notes.AUTO_BACKUPS), text)
        self.assertIn('3 份', text)
        self.assertFalse(ro_notes.VAULT.exists())
        self.assertEqual(len(self.backup_names()), 3)

    def test_missing_vault_user_may_still_start_over(self):
        """資料檔不見但備份還在：選「是」可以建立新的資料庫，原有的備份不會被刪。"""
        self.add_backups(3)
        self.dialogs.string_answers = ['brand-new-pw', 'brand-new-pw']
        app = self.start()
        self.assertTrue(app.ready)
        self.assertTrue(ro_notes.VAULT.exists())
        self.assertEqual(len(self.backup_names()), 3)
        self.assertEqual(self.dialogs.kinds(), ['askyesno', 'showinfo', 'askstring', 'askstring'])

    def test_first_run_without_backups_goes_straight_to_setup(self):
        """第一次使用（沒有資料檔也沒有備份）：直接請使用者設定主密碼；太短或兩次不同會重問。"""
        self.dialogs.string_answers = ['short', 'long-enough-1', 'different-one', 'long-enough-1', 'long-enough-1']
        app = self.start()
        self.assertTrue(app.ready)
        self.assertEqual(self.dialogs.kinds().count('askyesno'), 0)
        self.assertEqual(self.dialogs.kinds().count('showerror'), 2)
        for key, value in ro_notes.DEFAULT.items():
            self.assertEqual(app.data[key], value)
            if isinstance(value, list):
                self.assertIsNot(app.data[key], value)
        self.assertTrue(ro_notes.VAULT.exists())

    def test_wrong_password_can_be_retried(self):
        """主密碼打錯：顯示「主密碼錯誤」後可以再試；打對就進入程式。"""
        self.make_vault(sample_data())
        self.dialogs.string_answers = ['wrong-one', PASSWORD]
        app = self.start()
        self.assertTrue(app.ready)
        # 假資料的角色照片是 v2.8 的寫法（base64）：解鎖後自動升級，最後多一則「升級完成」。
        self.assertEqual(self.dialogs.kinds(), ['askstring', 'showerror', 'askstring', 'showinfo'])
        self.assertIn('主密碼錯誤', self.dialogs.all_text())
        self.assertIn('升級完成', self.dialogs.texts('showinfo')[0])
        self.assertEqual(app.data['accounts'][0]['name'], '主帳號')

    def test_legacy_vault_can_be_copied_on_first_run(self):
        """第一次啟動而且這台電腦有舊版（安裝版）資料：詢問後複製過來，原檔保留，用原本的主密碼開啟。"""
        legacy = ro_notes.legacy_vault_path()
        self.assertTrue(str(legacy).startswith(str(self.base)))
        self.write_backup_file(legacy, sample_data(), PASSWORD)
        original = legacy.read_bytes()
        self.dialogs.string_answers = [PASSWORD]
        app = self.start()
        self.assertTrue(app.ready)
        # 複製過來的是 v2.8 寫法（照片存在資料檔裡）：接著自動升級，升級前的完整資料檔另存一份。
        self.assertEqual(self.dialogs.kinds(), ['askyesno', 'askstring', 'showinfo'])
        self.assertIn('舊版', self.dialogs.texts('askyesno')[0])
        self.assertEqual(legacy.read_bytes(), original)
        kept = list(ro_notes.upgrade_backup_dir().glob('*.roenc'))
        self.assertEqual([path.read_bytes() for path in kept], [original])
        self.assertEqual(app.data['accounts'][0]['name'], '主帳號')

    def test_declining_the_legacy_copy_starts_fresh(self):
        """不複製舊版資料：建立全新的資料庫，舊檔原封不動。"""
        legacy = ro_notes.legacy_vault_path()
        self.write_backup_file(legacy, sample_data(), PASSWORD)
        original = legacy.read_bytes()
        self.dialogs.yesno_answers = [False]
        self.dialogs.string_answers = ['fresh-start-1', 'fresh-start-1']
        app = self.start()
        self.assertTrue(app.ready)
        self.assertEqual(app.data['accounts'], [])
        self.assertEqual(legacy.read_bytes(), original)

    def test_cancelling_the_password_prompt_quits(self):
        """在密碼框按取消：程式不繼續，資料檔不被動到。"""
        self.make_vault(sample_data())
        before = ro_notes.VAULT.read_bytes()
        app = self.start()
        self.assertFalse(app.ready)
        self.assertEqual(self.dialogs.kinds(), ['askstring'])
        self.assertEqual(ro_notes.VAULT.read_bytes(), before)


if __name__ == '__main__':
    unittest.main()
