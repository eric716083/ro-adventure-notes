# -*- coding: utf-8 -*-
"""records.py 的自動化測試：合併更新、重名檢查、改名與刪除的連動、確認文字、航點文字解析、資料整理。

全部使用記憶體裡的假資料：不開視窗、不讀寫資料檔，也不碰 data 資料夾。
「v24_」開頭的函式是 v2.4 單筆操作的參考寫法（逐行對照原始碼），
用來確認 records 的連動結果與 v2.4 完全相同。
"""
import ast
import copy
import itertools
import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import records  # noqa: E402


FAKE_PASSWORDS = ('FAKE-PW-MAIN', 'FAKE-PW-AIR', 'FAKE-PW-STORE')


def sample_data():
    """建立一份假的完整資料：3 個帳號、5 隻角色、5 個航點、3 篇筆記、2 張表格。"""
    return {
        'accounts': [
            {'name': '主帳', 'login': 'main_login', 'password': FAKE_PASSWORDS[0], 'memo': ''},
            {'name': '航空', 'login': 'air_login', 'password': FAKE_PASSWORDS[1], 'memo': '傳送用'},
            {'name': '倉庫', 'login': 'store_login', 'password': FAKE_PASSWORDS[2], 'memo': ''},
        ],
        'characters': [
            {'name': '劍士甲', 'job': '騎士', 'base': '99', 'joblv': '50', 'server': '查爾斯',
             'account': '主帳', 'memo': '', 'gender': '男性', 'job_group': '二轉',
             'photo': 'RkFLRS1QSE9UTw==', 'photo_thumb': 'RkFLRS1USFVNQg=='},
            {'name': '貓貓01', 'job': '服事', 'base': '40', 'joblv': '30', 'server': '查爾斯',
             'account': '航空', 'memo': '', 'gender': '未指定', 'job_group': '一轉'},
            {'name': '貓貓02', 'job': '服事', 'base': '41', 'joblv': '31', 'server': '查爾斯',
             'account': '航空', 'memo': '', 'gender': '未指定', 'job_group': '一轉'},
            {'name': '商人乙', 'job': '商人', 'base': '30', 'joblv': '20', 'server': '查爾斯',
             'account': '倉庫', 'memo': '', 'gender': '女性', 'job_group': '一轉'},
            {'name': '流浪者', 'job': '初心者', 'base': '1', 'joblv': '1', 'server': '查爾斯',
             'account': '', 'memo': '', 'gender': '未指定', 'job_group': '初心者'},
        ],
        'routes': [
            {'pilot': '貓貓01', 'destination': '普隆德拉', 'memo': '', 'map': 'prontera'},
            {'pilot': '貓貓01', 'destination': '吉芬', 'memo': '塔下'},
            {'pilot': '貓貓02', 'destination': '斐揚', 'memo': ''},
            {'pilot': '劍士甲', 'destination': '古城入口', 'memo': '練功'},
            {'pilot': '已刪角色', 'destination': '艾爾貝塔', 'memo': '舊紀錄'},
        ],
        'notes': [
            {'category': '攻略', 'title': '古城路線', 'body': '先左後右', 'blocks': []},
            {'category': '未分類', 'title': '待辦', 'body': '買藥水', 'blocks': []},
            {'category': '攻略', 'title': '卡片清單', 'body': '波利卡', 'blocks': []},
        ],
        'tables': [
            {'name': '掉落表', 'category': '掉落', 'columns': ['名稱', '數量', '備註'],
             'rows': [['蘋果', '3', ''], ['紅色藥水', '10', '商店']]},
            {'name': '倉庫清單', 'category': '未分類', 'columns': ['物品'],
             'rows': [['礦石'], ['鐵'], ['鋼鐵']]},
        ],
        'airline_account': '航空',
        'note_categories': ['攻略'],
        'table_categories': ['掉落'],
    }


# ------------------------------------------------------------ v2.4 的參考寫法

def v24_edit_account(data, index, new_fields):
    """v2.4 edit_account 第 262-265 行：角色與航空帳號跟著改名，帳號整筆換成表單內容。"""
    old = data['accounts'][index]
    for character in data['characters']:
        if character.get('account') == old['name']:
            character['account'] = new_fields['name']
    if data['airline_account'] == old['name']:
        data['airline_account'] = new_fields['name']
    data['accounts'][index] = new_fields


def v24_delete_account(data, index):
    """v2.4 delete_account 第 269-274 行：清除角色的帳號連結與航空帳號設定，再刪帳號。"""
    account = data['accounts'][index]
    for character in data['characters']:
        if character.get('account') == account['name']:
            character['account'] = ''
    if data['airline_account'] == account['name']:
        data['airline_account'] = ''
    del data['accounts'][index]


def v24_edit_character(data, index, new_fields):
    """v2.4 edit_character 第 352-354 行：角色整筆換成表單內容，同名航點跟著改名。"""
    old = data['characters'][index]['name']
    data['characters'][index] = new_fields
    for route in data['routes']:
        if route['pilot'] == old:
            route['pilot'] = new_fields['name']


def v24_delete_character(data, index):
    """v2.4 delete_character 第 361 行：只刪角色本身。"""
    del data['characters'][index]


def v24_delete_route(data, index):
    """v2.4 delete_route 第 858 行：只刪航點本身。"""
    del data['routes'][index]


def v24_delete_library_item(data, kind, index):
    """v2.4 delete_note 第 596 行／delete_table 第 640 行：只刪該筆筆記或表格。"""
    del data[kind][index]


def v24_migration(data):
    """v2.4 Vault.open 第 64-69 行的資料整理（逐行照抄的參考寫法）。"""
    default = {'accounts': [], 'characters': [], 'routes': [], 'notes': [], 'airline_account': '', 'tables': []}
    for key, value in default.items():
        data.setdefault(key, copy.deepcopy(value))
    for collection in ('notes', 'tables'):
        for item in data[collection]:
            if item.get('category', '一般') == '一般':
                item['category'] = '未分類'
    for key in ('note_categories', 'table_categories', 'library_categories'):
        if key in data:
            data[key] = ['未分類' if x == '一般' else x for x in data[key] if x != '一般' or '未分類' not in data[key]]
    return data


def all_subsets(count):
    """回傳 0 到 count-1 的所有子集合（含空集合），給「批量等於逐筆」的比對使用。"""
    subsets = []
    for size in range(count + 1):
        subsets.extend(itertools.combinations(range(count), size))
    return subsets


# ------------------------------------------------------------ 測試

class ModuleRulesTest(unittest.TestCase):
    """模組本身的規定：不匯入畫面或檔案相關模組、每個函式都有中文說明。"""

    def setUp(self):
        """讀進 records.py 的原始碼並解析成語法樹。"""
        self.tree = ast.parse(Path(records.__file__).read_text(encoding='utf-8'))

    def test_only_imports_copy(self):
        """records 只能匯入 copy：不可匯入 tkinter、table_ops、os 等模組。"""
        imported = set()
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                imported.add(node.module)
        self.assertEqual(imported, {'copy'})

    def test_no_print_or_file_access(self):
        """records 不可呼叫 print 或 open（不輸出內容、不讀寫檔案）。"""
        called = set()
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                called.add(node.func.id)
        self.assertFalse(called & {'print', 'open', 'exec', 'eval'})

    def test_every_function_has_chinese_docstring(self):
        """每個函式都要有含中文字的說明。"""
        functions = [node for node in ast.walk(self.tree) if isinstance(node, ast.FunctionDef)]
        self.assertTrue(functions)
        for node in functions:
            doc = ast.get_docstring(node) or ''
            self.assertTrue(any('一' <= ch <= '鿿' for ch in doc), node.name)

    def test_spec_functions_exist(self):
        """規格 7.2 列出的函式都存在而且可以呼叫。"""
        names = ['merge_record', 'name_taken', 'rename_account', 'rename_character',
                 'delete_accounts', 'delete_characters', 'delete_routes', 'delete_library_items',
                 'describe_delete', 'parse_routes_text', 'airline_pilots', 'migrate']
        for name in names:
            self.assertTrue(callable(getattr(records, name, None)), name)

    def test_default_data_matches_v24(self):
        """DEFAULT_DATA 與 v2.4 的 DEFAULT（第 48 行）相同。"""
        self.assertEqual(records.DEFAULT_DATA, {
            'accounts': [], 'characters': [], 'routes': [], 'notes': [],
            'airline_account': '', 'tables': []})


class MergeRecordTest(unittest.TestCase):
    """merge_record：合併更新。"""

    def test_unknown_keys_survive(self):
        """表單沒有的鍵（照片、舊版隱藏欄位）在合併後仍然存在。"""
        old = {'name': '劍士甲', 'job': '騎士', 'photo': 'AAA', 'photo_thumb': 'BBB', 'legacy_hidden': {'x': 1}}
        records.merge_record(old, {'name': '劍士甲', 'job': '騎士領主', 'memo': '轉生'})
        self.assertEqual(old, {'name': '劍士甲', 'job': '騎士領主', 'memo': '轉生',
                               'photo': 'AAA', 'photo_thumb': 'BBB', 'legacy_hidden': {'x': 1}})

    def test_returns_same_object_and_updates_in_place(self):
        """回傳的就是傳入的那個 dict（就地更新），資料清單裡的那一筆也跟著變。"""
        data = sample_data()
        account = data['accounts'][0]
        result = records.merge_record(account, {'memo': '新備註'})
        self.assertIs(result, account)
        self.assertEqual(data['accounts'][0]['memo'], '新備註')
        self.assertEqual(data['accounts'][0]['password'], FAKE_PASSWORDS[0])

    def test_only_given_keys_change(self):
        """只覆蓋 fields 裡的鍵；空字串也算有給值，會照樣寫入。"""
        old = {'a': '1', 'b': '2', 'c': '3'}
        records.merge_record(old, {'b': ''})
        self.assertEqual(old, {'a': '1', 'b': '', 'c': '3'})

    def test_empty_fields_change_nothing(self):
        """fields 是空 dict 或 None 時什麼都不改。"""
        old = {'a': '1'}
        self.assertIs(records.merge_record(old, {}), old)
        self.assertIs(records.merge_record(old, None), old)
        self.assertEqual(old, {'a': '1'})

    def test_note_keeps_extra_keys(self):
        """筆記用表單內容合併後，表單以外的鍵仍在。"""
        note = {'category': '攻略', 'title': '舊標題', 'body': '舊內文', 'blocks': [], 'pinned': True}
        records.merge_record(note, {'category': '未分類', 'title': '新標題', 'body': '新內文', 'blocks': [{'type': 'text', 'text': '新內文'}]})
        self.assertTrue(note['pinned'])
        self.assertEqual(note['title'], '新標題')


class NameTakenTest(unittest.TestCase):
    """name_taken：重名檢查。"""

    def test_existing_and_new_names(self):
        """已存在的名稱回傳 True，沒有的回傳 False。"""
        data = sample_data()
        self.assertTrue(records.name_taken(data['accounts'], '航空'))
        self.assertFalse(records.name_taken(data['accounts'], '新帳號'))

    def test_ignore_index_skips_item_being_edited(self):
        """編輯中的那一筆不算重複，但撞到別筆仍算。"""
        data = sample_data()
        self.assertFalse(records.name_taken(data['characters'], '貓貓01', ignore_index=1))
        self.assertTrue(records.name_taken(data['characters'], '貓貓01', ignore_index=2))

    def test_custom_key(self):
        """可以指定比對的欄位，例如筆記的 title。"""
        data = sample_data()
        self.assertTrue(records.name_taken(data['notes'], '待辦', key='title'))
        self.assertFalse(records.name_taken(data['notes'], '待辦', ignore_index=1, key='title'))
        self.assertFalse(records.name_taken(data['notes'], '待辦'))

    def test_exact_match_only(self):
        """與 v2.4 相同：完全相同才算重複（大小寫或多餘空白不同就不算）。"""
        items = [{'name': 'Poring'}]
        self.assertTrue(records.name_taken(items, 'Poring'))
        self.assertFalse(records.name_taken(items, 'poring'))
        self.assertFalse(records.name_taken(items, 'Poring '))

    def test_empty_and_odd_items(self):
        """空清單、None、不是 dict 的項目、缺少欄位的項目都不會出錯。"""
        self.assertFalse(records.name_taken([], 'x'))
        self.assertFalse(records.name_taken(None, 'x'))
        self.assertFalse(records.name_taken(['x', None, {'title': 'x'}], 'x'))


class RenameAccountTest(unittest.TestCase):
    """rename_account：帳號改名的連動（v2.4 edit_account 第 262-264 行）。"""

    def test_characters_and_airline_follow(self):
        """該帳號的角色與航空帳號設定都改成新暱稱，其他帳號的角色不動。"""
        data = sample_data()
        summary = records.rename_account(data, '航空', '貓貓航空')
        self.assertEqual([c['account'] for c in data['characters']], ['主帳', '貓貓航空', '貓貓航空', '倉庫', ''])
        self.assertEqual(data['airline_account'], '貓貓航空')
        self.assertEqual(summary, {'characters': 2, 'airline_account': True})

    def test_non_airline_account_leaves_airline_alone(self):
        """改的不是航空帳號時，航空帳號設定不變。"""
        data = sample_data()
        summary = records.rename_account(data, '主帳', '本尊')
        self.assertEqual(data['airline_account'], '航空')
        self.assertEqual(data['characters'][0]['account'], '本尊')
        self.assertEqual(summary, {'characters': 1, 'airline_account': False})

    def test_routes_and_account_records_untouched(self):
        """航點不受帳號改名影響；帳號紀錄本身不由 rename_account 修改。"""
        data = sample_data()
        before_routes = copy.deepcopy(data['routes'])
        before_accounts = copy.deepcopy(data['accounts'])
        records.rename_account(data, '航空', '貓貓航空')
        self.assertEqual(data['routes'], before_routes)
        self.assertEqual(data['accounts'], before_accounts)

    def test_same_or_empty_name_is_noop(self):
        """新舊相同或舊名稱是空字串時不做任何事（未指定帳號的角色不會被誤連）。"""
        data = sample_data()
        before = copy.deepcopy(data)
        self.assertEqual(records.rename_account(data, '航空', '航空'), {'characters': 0, 'airline_account': False})
        self.assertEqual(records.rename_account(data, '', '新帳號'), {'characters': 0, 'airline_account': False})
        self.assertEqual(data, before)

    def test_missing_keys_do_not_crash(self):
        """資料缺少 characters 或 airline_account 時不會出錯，也不會多出鍵。"""
        data = {'accounts': [{'name': 'A'}]}
        self.assertEqual(records.rename_account(data, 'A', 'B'), {'characters': 0, 'airline_account': False})
        self.assertEqual(data, {'accounts': [{'name': 'A'}]})

    def test_same_result_as_v24_edit(self):
        """每個帳號改名：merge_record 加 rename_account（先後兩種順序）的結果都與 v2.4 相同。"""
        for index in range(3):
            base = sample_data()
            old_name = base['accounts'][index]['name']
            form = {'name': old_name + '改', 'login': 'new_login', 'password': 'FAKE-NEW', 'memo': '改過'}
            expected = copy.deepcopy(base)
            v24_edit_account(expected, index, dict(form))
            rename_first = copy.deepcopy(base)
            records.rename_account(rename_first, old_name, form['name'])
            records.merge_record(rename_first['accounts'][index], form)
            merge_first = copy.deepcopy(base)
            records.merge_record(merge_first['accounts'][index], form)
            records.rename_account(merge_first, old_name, form['name'])
            self.assertEqual(rename_first, expected)
            self.assertEqual(merge_first, expected)


class RenameCharacterTest(unittest.TestCase):
    """rename_character：角色改名的連動（v2.4 edit_character 第 352-354 行）。"""

    def test_routes_follow(self):
        """該角色的航點全部改成新名稱，其他角色的航點與隱藏欄位不動。"""
        data = sample_data()
        summary = records.rename_character(data, '貓貓01', '貓貓機長')
        self.assertEqual([r['pilot'] for r in data['routes']], ['貓貓機長', '貓貓機長', '貓貓02', '劍士甲', '已刪角色'])
        self.assertEqual(data['routes'][0]['map'], 'prontera')
        self.assertEqual(summary, {'routes': 2})

    def test_character_records_accounts_and_airline_untouched(self):
        """角色紀錄本身、帳號與航空帳號設定都不由 rename_character 修改。"""
        data = sample_data()
        before = copy.deepcopy(data)
        records.rename_character(data, '貓貓01', '貓貓機長')
        self.assertEqual(data['characters'], before['characters'])
        self.assertEqual(data['accounts'], before['accounts'])
        self.assertEqual(data['airline_account'], before['airline_account'])

    def test_same_or_empty_name_is_noop(self):
        """新舊相同或舊名稱是空字串時不做任何事。"""
        data = sample_data()
        data['routes'].append({'destination': '沒有角色欄位的舊航點', 'memo': ''})
        before = copy.deepcopy(data)
        self.assertEqual(records.rename_character(data, '貓貓01', '貓貓01'), {'routes': 0})
        self.assertEqual(records.rename_character(data, '', '某人'), {'routes': 0})
        self.assertEqual(data, before)

    def test_orphan_routes_can_be_adopted_like_v24(self):
        """與 v2.4 相同：航點只靠名稱關聯，改名時所有 pilot 等於舊名稱的航點都會跟著改。"""
        data = sample_data()
        data['characters'].append({'name': '已刪角色', 'job': '初心者', 'account': ''})
        records.rename_character(data, '已刪角色', '新角色')
        self.assertEqual(data['routes'][4]['pilot'], '新角色')

    def test_same_result_as_v24_edit(self):
        """每隻角色改名：merge_record 加 rename_character（先後兩種順序）的結果都與 v2.4 相同。"""
        for index in range(5):
            base = sample_data()
            for character in base['characters']:
                character.pop('photo', None)
                character.pop('photo_thumb', None)
            old_name = base['characters'][index]['name']
            form = dict(base['characters'][index])
            form['name'] = old_name + '改'
            form['memo'] = '改過'
            expected = copy.deepcopy(base)
            v24_edit_character(expected, index, dict(form))
            rename_first = copy.deepcopy(base)
            records.rename_character(rename_first, old_name, form['name'])
            records.merge_record(rename_first['characters'][index], form)
            merge_first = copy.deepcopy(base)
            records.merge_record(merge_first['characters'][index], form)
            records.rename_character(merge_first, old_name, form['name'])
            self.assertEqual(rename_first, expected)
            self.assertEqual(merge_first, expected)

    def test_photo_survives_rename_and_edit(self):
        """v2.8 的編輯流程（合併更新＋改名連動）不會洗掉角色照片。"""
        data = sample_data()
        form = {'name': '騎士甲', 'job': '騎士領主', 'base': '99', 'joblv': '70', 'server': '查爾斯',
                'account': '主帳', 'memo': '', 'gender': '男性', 'job_group': '進階二轉'}
        records.rename_character(data, '劍士甲', form['name'])
        records.merge_record(data['characters'][0], form)
        self.assertEqual(data['characters'][0]['photo'], 'RkFLRS1QSE9UTw==')
        self.assertEqual(data['characters'][0]['photo_thumb'], 'RkFLRS1USFVNQg==')
        self.assertEqual(data['routes'][3]['pilot'], '騎士甲')


class DeleteAccountsTest(unittest.TestCase):
    """delete_accounts：批量刪除帳號（v2.4 delete_account 第 271-274 行）。"""

    def test_characters_kept_but_unlinked(self):
        """角色不會被刪，只是帳號連結清成空字串；航點完全不動。"""
        data = sample_data()
        before_routes = copy.deepcopy(data['routes'])
        summary = records.delete_accounts(data, [0, 2])
        self.assertEqual([a['name'] for a in data['accounts']], ['航空'])
        self.assertEqual(len(data['characters']), 5)
        self.assertEqual([c['account'] for c in data['characters']], ['', '航空', '航空', '', ''])
        self.assertEqual(data['airline_account'], '航空')
        self.assertEqual(data['routes'], before_routes)
        self.assertEqual(summary, {'accounts': 2, 'characters_unlinked': 2, 'airline_cleared': False})

    def test_airline_account_cleared(self):
        """刪到航空帳號時，航空帳號設定清成空字串。"""
        data = sample_data()
        summary = records.delete_accounts(data, [1])
        self.assertEqual(data['airline_account'], '')
        self.assertEqual([c['account'] for c in data['characters']], ['主帳', '', '', '倉庫', ''])
        self.assertEqual(summary, {'accounts': 1, 'characters_unlinked': 2, 'airline_cleared': True})

    def test_character_photo_and_other_fields_untouched(self):
        """清除帳號連結時，角色的其他欄位（含照片）不變。"""
        data = sample_data()
        records.delete_accounts(data, [0])
        character = data['characters'][0]
        self.assertEqual(character['photo'], 'RkFLRS1QSE9UTw==')
        self.assertEqual(character['name'], '劍士甲')
        self.assertEqual(character['account'], '')

    def test_any_order_duplicates_and_invalid_indexes(self):
        """索引順序不拘、可重複；超出範圍、負數、布林值、看不懂的值都略過；數字字串可用。"""
        data = sample_data()
        summary = records.delete_accounts(data, [2, 0, 2, 0, 99, -1, True, None, 'x', '1_0', 1.5])
        self.assertEqual([a['name'] for a in data['accounts']], ['航空'])
        self.assertEqual(summary['accounts'], 2)
        data = sample_data()
        self.assertEqual(records.delete_accounts(data, ['2', ' 0 '])['accounts'], 2)
        self.assertEqual([a['name'] for a in data['accounts']], ['航空'])

    def test_negative_index_never_deletes_from_the_end(self):
        """負數索引不會被當成「倒數第幾筆」。"""
        data = sample_data()
        before = copy.deepcopy(data)
        self.assertEqual(records.delete_accounts(data, [-1, -3])['accounts'], 0)
        self.assertEqual(data, before)

    def test_single_index_and_empty_input(self):
        """直接給一個整數或數字字串也可以（'12' 不會被拆成 1 和 2）；空清單與 None 不刪任何東西。"""
        data = sample_data()
        self.assertEqual(records.delete_accounts(data, 2)['accounts'], 1)
        self.assertEqual([a['name'] for a in data['accounts']], ['主帳', '航空'])
        before = copy.deepcopy(data)
        self.assertEqual(records.delete_accounts(data, '12')['accounts'], 0)
        self.assertEqual(records.delete_accounts(data, [])['accounts'], 0)
        self.assertEqual(records.delete_accounts(data, None)['accounts'], 0)
        self.assertEqual(data, before)

    def test_account_without_name_is_safe(self):
        """暱稱空白或缺少的帳號可以刪除，而且不會動到未指定帳號的角色或航空帳號設定。"""
        data = sample_data()
        data['accounts'].append({'login': 'broken'})
        data['accounts'].append({'name': '', 'login': 'blank'})
        data['characters'].append({'name': '沒有帳號欄位'})
        before_characters = copy.deepcopy(data['characters'])
        summary = records.delete_accounts(data, [3, 4])
        self.assertEqual(summary, {'accounts': 2, 'characters_unlinked': 0, 'airline_cleared': False})
        self.assertEqual(data['characters'], before_characters)
        self.assertEqual(data['airline_account'], '航空')

    def test_same_result_as_v24_one_by_one(self):
        """任何一組帳號：批量刪除的結果與 v2.4 逐筆刪除完全相同。"""
        for subset in all_subsets(3):
            expected = sample_data()
            for index in sorted(subset, reverse=True):
                v24_delete_account(expected, index)
            actual = sample_data()
            shuffled = list(subset) + list(reversed(subset))
            summary = records.delete_accounts(actual, shuffled)
            self.assertEqual(actual, expected, subset)
            self.assertEqual(summary['accounts'], len(subset))

    def test_same_result_as_v24_on_messy_data(self):
        """暱稱重複、暱稱空白、航空帳號設定各種情況的隨機資料：批量結果仍與 v2.4 逐筆刪除相同。"""
        rng = random.Random(20251115)
        names = ['甲', '乙', '丙', '']
        for _ in range(300):
            base = {
                'accounts': [{'name': rng.choice(names), 'login': 'l', 'password': 'FAKE', 'memo': ''}
                             for _ in range(rng.randint(0, 5))],
                'characters': [{'name': '角色' + str(i), 'account': rng.choice(names)}
                               for i in range(rng.randint(0, 6))],
                'routes': [{'pilot': '角色0', 'destination': 'd', 'memo': ''}],
                'airline_account': rng.choice(names),
            }
            count = len(base['accounts'])
            subset = [i for i in range(count) if rng.random() < 0.5]
            expected = copy.deepcopy(base)
            for index in sorted(subset, reverse=True):
                v24_delete_account(expected, index)
            actual = copy.deepcopy(base)
            picked = subset + subset
            rng.shuffle(picked)
            records.delete_accounts(actual, picked)
            self.assertEqual(actual, expected, (base, subset))


class DeleteCharactersTest(unittest.TestCase):
    """delete_characters：批量刪除角色（v2.4 delete_character 第 359-361 行）。"""

    def test_routes_are_kept_unchanged(self):
        """航點全部保留、pilot 不改，只是失去角色關聯；帳號與航空帳號設定不動。"""
        data = sample_data()
        before = copy.deepcopy(data)
        summary = records.delete_characters(data, [1, 0])
        self.assertEqual([c['name'] for c in data['characters']], ['貓貓02', '商人乙', '流浪者'])
        self.assertEqual(data['routes'], before['routes'])
        self.assertEqual(data['accounts'], before['accounts'])
        self.assertEqual(data['airline_account'], '航空')
        self.assertEqual(summary, {'characters': 2, 'routes_orphaned': 3})

    def test_photo_is_removed_with_character(self):
        """刪除角色後，資料裡不再有那隻角色的照片。"""
        data = sample_data()
        records.delete_characters(data, [0])
        text = repr(data)
        self.assertNotIn('RkFLRS1QSE9UTw==', text)
        self.assertNotIn('RkFLRS1USFVNQg==', text)

    def test_any_order_duplicates_and_invalid_indexes(self):
        """索引順序不拘、可重複；無效的索引略過。"""
        data = sample_data()
        summary = records.delete_characters(data, [4, 2, 4, 2, 2, 50, -2, '3'])
        self.assertEqual([c['name'] for c in data['characters']], ['劍士甲', '貓貓01'])
        self.assertEqual(summary['characters'], 3)

    def test_routes_not_orphaned_while_namesake_remains(self):
        """舊資料有同名角色時：刪掉其中一隻，航點仍對得到另一隻，所以不算失去關聯。"""
        data = sample_data()
        data['characters'].append({'name': '貓貓01', 'job': '服事', 'account': ''})
        self.assertEqual(records.delete_characters(data, [1]), {'characters': 1, 'routes_orphaned': 0})
        self.assertEqual(records.delete_characters(data, [4]), {'characters': 1, 'routes_orphaned': 2})

    def test_same_result_as_v24_one_by_one(self):
        """任何一組角色：批量刪除的結果與 v2.4 逐筆刪除完全相同。"""
        for subset in all_subsets(5):
            expected = sample_data()
            for index in sorted(subset, reverse=True):
                v24_delete_character(expected, index)
            actual = sample_data()
            summary = records.delete_characters(actual, list(reversed(subset)) + list(subset))
            self.assertEqual(actual, expected, subset)
            self.assertEqual(summary['characters'], len(subset))


class DeleteRoutesTest(unittest.TestCase):
    """delete_routes：批量刪除航點（v2.4 delete_route 第 855-858 行）。"""

    def test_only_routes_change(self):
        """只刪航點，角色、帳號、航空帳號設定都不變。"""
        data = sample_data()
        before = copy.deepcopy(data)
        summary = records.delete_routes(data, [3, 0, 3])
        self.assertEqual([r['destination'] for r in data['routes']], ['吉芬', '斐揚', '艾爾貝塔'])
        self.assertEqual(summary, {'routes': 2})
        self.assertEqual(data['characters'], before['characters'])
        self.assertEqual(data['accounts'], before['accounts'])
        self.assertEqual(data['airline_account'], before['airline_account'])

    def test_invalid_indexes_and_missing_key(self):
        """無效索引略過；資料沒有 routes 鍵時不出錯也不新增鍵。"""
        data = sample_data()
        self.assertEqual(records.delete_routes(data, [5, 100, -1]), {'routes': 0})
        self.assertEqual(len(data['routes']), 5)
        empty = {}
        self.assertEqual(records.delete_routes(empty, [0]), {'routes': 0})
        self.assertEqual(empty, {})

    def test_same_result_as_v24_one_by_one(self):
        """任何一組航點：批量刪除的結果與 v2.4 逐筆刪除完全相同。"""
        for subset in all_subsets(5):
            expected = sample_data()
            for index in sorted(subset, reverse=True):
                v24_delete_route(expected, index)
            actual = sample_data()
            records.delete_routes(actual, list(subset) + list(subset))
            self.assertEqual(actual, expected, subset)


class DeleteLibraryItemsTest(unittest.TestCase):
    """delete_library_items：批量刪除筆記與表格（v2.4 delete_note／delete_table）。"""

    def test_mixed_notes_and_tables(self):
        """筆記與表格可以混在一起刪，順序不拘、可重複。"""
        data = sample_data()
        summary = records.delete_library_items(
            data, [('tables', 0), ('notes', 2), ('notes', 0), ('tables', 0), ('notes', 2)])
        self.assertEqual([n['title'] for n in data['notes']], ['待辦'])
        self.assertEqual([t['name'] for t in data['tables']], ['倉庫清單'])
        self.assertEqual(summary, {'notes': 2, 'tables': 1})

    def test_category_lists_and_other_data_untouched(self):
        """分類清單與帳號、角色、航點都不受影響（即使該分類已經沒有任何項目）。"""
        data = sample_data()
        before = copy.deepcopy(data)
        records.delete_library_items(data, [('notes', 0), ('notes', 2), ('tables', 0)])
        for key in ('note_categories', 'table_categories', 'accounts', 'characters', 'routes', 'airline_account'):
            self.assertEqual(data[key], before[key], key)

    def test_items_may_be_lists_and_invalid_indexes_are_skipped(self):
        """項目可以是 list（例如從 JSON 讀回來）；無效索引略過。"""
        data = sample_data()
        summary = records.delete_library_items(data, [['notes', 1], ('notes', 9), ('tables', -1), ('tables', '1')])
        self.assertEqual(summary, {'notes': 1, 'tables': 1})
        self.assertEqual([n['title'] for n in data['notes']], ['古城路線', '卡片清單'])
        self.assertEqual([t['name'] for t in data['tables']], ['掉落表'])

    def test_unknown_kind_raises_and_deletes_nothing(self):
        """類型不明或格式不對時丟出 ValueError，而且任何東西都還沒被刪。"""
        data = sample_data()
        before = copy.deepcopy(data)
        with self.assertRaises(ValueError):
            records.delete_library_items(data, [('notes', 0), ('accounts', 0)])
        with self.assertRaises(ValueError):
            records.delete_library_items(data, [('notes', 0), 3])
        with self.assertRaises(ValueError):
            records.delete_library_items(data, ('notes', 0))
        self.assertEqual(data, before)

    def test_empty_input(self):
        """空清單與 None 不刪任何東西。"""
        data = sample_data()
        before = copy.deepcopy(data)
        self.assertEqual(records.delete_library_items(data, []), {'notes': 0, 'tables': 0})
        self.assertEqual(records.delete_library_items(data, None), {'notes': 0, 'tables': 0})
        self.assertEqual(data, before)

    def test_same_result_as_v24_one_by_one(self):
        """任何一組筆記與表格：批量刪除的結果與 v2.4 逐筆刪除完全相同。"""
        for note_subset in all_subsets(3):
            for table_subset in all_subsets(2):
                expected = sample_data()
                for index in sorted(note_subset, reverse=True):
                    v24_delete_library_item(expected, 'notes', index)
                for index in sorted(table_subset, reverse=True):
                    v24_delete_library_item(expected, 'tables', index)
                actual = sample_data()
                items = [('notes', i) for i in note_subset] + [('tables', i) for i in table_subset]
                summary = records.delete_library_items(actual, list(reversed(items)))
                self.assertEqual(actual, expected, (note_subset, table_subset))
                self.assertEqual(summary, {'notes': len(note_subset), 'tables': len(table_subset)})


class DescribeDeleteTest(unittest.TestCase):
    """describe_delete：刪除確認框的文字。"""

    def test_accounts_text(self):
        """帳號：顯示個數、暱稱、受影響的角色數，以及航空帳號會被清空。"""
        data = sample_data()
        text = records.describe_delete(data, 'accounts', [1, 0, 1])
        self.assertIn('2 個帳號', text)
        self.assertIn('「主帳」', text)
        self.assertIn('「航空」', text)
        self.assertNotIn('「倉庫」', text)
        self.assertIn('關聯角色資料不會被刪除，但帳號連結會清除', text)
        self.assertIn('3 隻', text)
        self.assertIn('航空帳號設定會清空', text)

    def test_accounts_text_without_impact(self):
        """帳號沒有角色、也不是航空帳號時，不會出現多餘的警告。"""
        data = sample_data()
        data['accounts'].append({'name': '空帳號', 'login': 'x', 'password': 'FAKE-PW-EMPTY', 'memo': ''})
        text = records.describe_delete(data, 'accounts', [3])
        self.assertIn('1 個帳號', text)
        self.assertIn('沒有角色連結到選取的帳號', text)
        self.assertNotIn('航空帳號設定會清空', text)

    def test_text_never_contains_login_or_password(self):
        """確認文字不可出現登入帳號或密碼。"""
        data = sample_data()
        text = records.describe_delete(data, 'accounts', [0, 1, 2])
        for secret in FAKE_PASSWORDS + ('main_login', 'air_login', 'store_login'):
            self.assertNotIn(secret, text)

    def test_characters_text(self):
        """角色：顯示隻數、名稱、照片會一併刪除，以及幾個航點失去關聯。"""
        data = sample_data()
        text = records.describe_delete(data, 'characters', [0, 1])
        self.assertIn('2 隻角色', text)
        self.assertIn('「劍士甲」', text)
        self.assertIn('「貓貓01」', text)
        self.assertIn('1 隻有照片，照片會一併刪除', text)
        self.assertIn('3 個航點會失去角色關聯', text)
        self.assertNotIn('RkFLRS1QSE9UTw==', text)

    def test_characters_text_without_impact(self):
        """角色沒有照片也沒有航點時，說明沒有航點受到影響，也不提照片。"""
        data = sample_data()
        text = records.describe_delete(data, 'characters', [4])
        self.assertIn('1 隻角色', text)
        self.assertIn('沒有航點受到影響', text)
        self.assertNotIn('照片', text)

    def test_describe_matches_actual_delete(self):
        """確認文字裡的數字與實際刪除的摘要一致。"""
        for subset in all_subsets(3):
            if not subset:
                continue
            data = sample_data()
            text = records.describe_delete(data, 'accounts', subset)
            summary = records.delete_accounts(data, subset)
            self.assertIn(str(summary['accounts']) + ' 個帳號', text)
            if summary['characters_unlinked']:
                self.assertIn('受影響的角色 ' + str(summary['characters_unlinked']) + ' 隻', text)
            self.assertEqual('航空帳號設定會清空' in text, summary['airline_cleared'])
        for subset in all_subsets(5):
            if not subset:
                continue
            data = sample_data()
            text = records.describe_delete(data, 'characters', subset)
            summary = records.delete_characters(data, subset)
            self.assertIn(str(summary['characters']) + ' 隻角色', text)
            if summary['routes_orphaned']:
                self.assertIn('有 ' + str(summary['routes_orphaned']) + ' 個航點會失去角色關聯', text)
            else:
                self.assertIn('沒有航點受到影響', text)

    def test_routes_text(self):
        """航點：顯示個數與「角色 → 目的地」。"""
        data = sample_data()
        text = records.describe_delete(data, 'routes', [2, 0])
        self.assertIn('2 個航點', text)
        self.assertIn('「貓貓01 → 普隆德拉」', text)
        self.assertIn('「貓貓02 → 斐揚」', text)
        self.assertNotIn('吉芬', text)

    def test_notes_and_tables_text(self):
        """筆記與表格分開問時，各自顯示數量與名稱；表格另外說明會刪掉幾列資料。"""
        data = sample_data()
        notes_text = records.describe_delete(data, 'notes', [0, 2])
        self.assertIn('2 篇筆記', notes_text)
        self.assertIn('「古城路線」', notes_text)
        self.assertIn('「卡片清單」', notes_text)
        self.assertNotIn('表格', notes_text)
        tables_text = records.describe_delete(data, 'tables', [1])
        self.assertIn('1 張表格', tables_text)
        self.assertIn('「倉庫清單」', tables_text)
        self.assertIn('共 3 列', tables_text)

    def test_library_text(self):
        """筆記與表格混選：顯示總筆數、各類數量與名稱、表格的資料列數。"""
        data = sample_data()
        items = [('tables', 0), ('notes', 1), ('tables', 1), ('notes', 1)]
        text = records.describe_delete(data, 'library', items)
        self.assertIn('3 筆資料', text)
        self.assertIn('筆記 1 篇', text)
        self.assertIn('表格 2 張', text)
        self.assertIn('「待辦」', text)
        self.assertIn('「掉落表」', text)
        self.assertIn('「倉庫清單」', text)
        self.assertIn('共 5 列', text)
        summary = records.delete_library_items(data, items)
        self.assertEqual(summary, {'notes': 1, 'tables': 2})

    def test_long_name_list_is_shortened(self):
        """項目很多時只列出前幾個名稱，並註明總數。"""
        data = sample_data()
        data['routes'] = [{'pilot': 'P', 'destination': '地點' + str(i), 'memo': ''} for i in range(30)]
        text = records.describe_delete(data, 'routes', range(30))
        self.assertIn('30 個航點', text)
        self.assertIn('等共 30 筆', text)
        self.assertIn('地點0」', text)
        self.assertNotIn('地點29', text)

    def test_unnamed_items_have_placeholder(self):
        """沒有名稱的項目顯示成「未命名」，不會出錯。"""
        data = sample_data()
        data['characters'].append({'job': '初心者'})
        text = records.describe_delete(data, 'characters', [5])
        self.assertIn('「未命名」', text)

    def test_nothing_selected_and_unknown_kind(self):
        """沒有有效項目時回傳提示文字；類型不明時丟出 ValueError。"""
        data = sample_data()
        for kind in ('accounts', 'characters', 'routes', 'notes', 'tables', 'library'):
            self.assertEqual(records.describe_delete(data, kind, []), records.NOTHING_SELECTED, kind)
        self.assertEqual(records.describe_delete(data, 'accounts', [99]), records.NOTHING_SELECTED)
        with self.assertRaises(ValueError):
            records.describe_delete(data, 'passwords', [0])
        with self.assertRaises(ValueError):
            records.describe_delete(data, 'library', [('accounts', 0)])

    def test_describe_does_not_modify_data(self):
        """產生確認文字不會改動資料。"""
        data = sample_data()
        before = copy.deepcopy(data)
        records.describe_delete(data, 'accounts', [0, 1, 2])
        records.describe_delete(data, 'characters', [0, 1, 2, 3, 4])
        records.describe_delete(data, 'routes', [0, 1])
        records.describe_delete(data, 'library', [('notes', 0), ('tables', 0)])
        self.assertEqual(data, before)


class ParseRoutesTextTest(unittest.TestCase):
    """parse_routes_text：批量新增航點的文字格式。"""

    def test_destination_only(self):
        """每行只有目的地：備註是空字串。"""
        self.assertEqual(records.parse_routes_text('普隆德拉\n吉芬'), [
            {'destination': '普隆德拉', 'memo': ''},
            {'destination': '吉芬', 'memo': ''},
        ])

    def test_tab_separated(self):
        """目的地<Tab>備註；多出來的 Tab 併進備註並換成空白。"""
        self.assertEqual(records.parse_routes_text('普隆德拉\t南門\n吉芬\t塔下\t要帶藍色魔力礦石'), [
            {'destination': '普隆德拉', 'memo': '南門'},
            {'destination': '吉芬', 'memo': '塔下 要帶藍色魔力礦石'},
        ])

    def test_comma_separated(self):
        """目的地,備註；只切第一個逗號，全形逗號也可以。"""
        self.assertEqual(records.parse_routes_text('普隆德拉,南門\n吉芬，塔下，記得存點\n斐揚,a,b'), [
            {'destination': '普隆德拉', 'memo': '南門'},
            {'destination': '吉芬', 'memo': '塔下，記得存點'},
            {'destination': '斐揚', 'memo': 'a,b'},
        ])

    def test_tab_wins_over_comma(self):
        """同一行有 Tab 也有逗號時以 Tab 為準，目的地裡的逗號（例如座標）會保留。"""
        self.assertEqual(records.parse_routes_text('普隆德拉 (156,191)\t存點，南門'), [
            {'destination': '普隆德拉 (156,191)', 'memo': '存點，南門'},
        ])

    def test_blank_lines_and_spaces(self):
        """空行與只有空白的行略過；前後空白（含全形空白）去掉；Windows 換行與結尾換行都可以。"""
        text = '\r\n  普隆德拉  \r\n\r\n   \r\n\t\r\n吉芬 ,　塔下　\r\n'
        self.assertEqual(records.parse_routes_text(text), [
            {'destination': '普隆德拉', 'memo': ''},
            {'destination': '吉芬', 'memo': '塔下'},
        ])

    def test_lines_without_destination_are_skipped(self):
        """沒有目的地（只有備註）的行略過。"""
        self.assertEqual(records.parse_routes_text('\t只有備註\n,只有備註\n艾爾貝塔\t'), [
            {'destination': '艾爾貝塔', 'memo': ''},
        ])

    def test_empty_input(self):
        """空字串與 None 回傳空清單。"""
        self.assertEqual(records.parse_routes_text(''), [])
        self.assertEqual(records.parse_routes_text('\n\n'), [])
        self.assertEqual(records.parse_routes_text(None), [])

    def test_result_has_only_destination_and_memo(self):
        """每一筆只有 destination 與 memo 兩個鍵，而且彼此是獨立的 dict。"""
        routes = records.parse_routes_text('A\nB,備')
        self.assertEqual([sorted(r) for r in routes], [['destination', 'memo'], ['destination', 'memo']])
        routes[0]['pilot'] = '貓貓01'
        self.assertNotIn('pilot', routes[1])


class AirlinePilotsTest(unittest.TestCase):
    """airline_pilots：航空角色下拉的名單（D-29）。"""

    def test_only_airline_account_characters(self):
        """有設定航空帳號時，只回傳該帳號的角色。"""
        data = sample_data()
        self.assertEqual(records.airline_pilots(data), ['貓貓01', '貓貓02'])

    def test_all_characters_when_not_set(self):
        """沒有設定航空帳號時回傳全部角色（排序、去重複）。"""
        data = sample_data()
        data['airline_account'] = ''
        self.assertEqual(records.airline_pilots(data), sorted(['劍士甲', '貓貓01', '貓貓02', '商人乙', '流浪者']))
        del data['airline_account']
        self.assertEqual(len(records.airline_pilots(data)), 5)

    def test_dangling_airline_account_counts_as_not_set(self):
        """航空帳號設定指到不存在的帳號時，視為沒有設定，回傳全部角色。"""
        data = sample_data()
        data['airline_account'] = '不存在的帳號'
        self.assertEqual(len(records.airline_pilots(data)), 5)

    def test_airline_account_without_characters(self):
        """航空帳號底下沒有角色時回傳空清單。"""
        data = sample_data()
        data['airline_account'] = '倉庫'
        records.delete_characters(data, [3])
        self.assertEqual(records.airline_pilots(data), [])

    def test_names_are_stripped_deduplicated_and_sorted(self):
        """名稱去掉前後空白、去重複、排序；沒有名稱或不是 dict 的項目略過。"""
        data = {
            'accounts': [],
            'characters': [{'name': ' 乙 '}, {'name': '甲'}, {'name': '乙'}, {'name': ''}, {'job': '騎士'}, None],
            'airline_account': '',
        }
        self.assertEqual(records.airline_pilots(data), ['乙', '甲'])

    def test_follows_rename_and_delete(self):
        """航空帳號改名後名單不變；刪除航空帳號後變回全部角色。"""
        data = sample_data()
        records.rename_account(data, '航空', '貓貓航空')
        records.merge_record(data['accounts'][1], {'name': '貓貓航空'})
        self.assertEqual(records.airline_pilots(data), ['貓貓01', '貓貓02'])
        records.delete_accounts(data, [1])
        self.assertEqual(len(records.airline_pilots(data)), 5)

    def test_does_not_modify_data(self):
        """取名單不會改動資料。"""
        data = sample_data()
        before = copy.deepcopy(data)
        records.airline_pilots(data)
        self.assertEqual(data, before)


class MigrateTest(unittest.TestCase):
    """migrate：開檔與還原共用的資料整理。"""

    def test_empty_data_gets_default_keys(self):
        """空的資料補上所有預設鍵，而且回傳的就是傳入的那個 dict。"""
        data = {}
        result = records.migrate(data)
        self.assertIs(result, data)
        self.assertEqual(data, records.DEFAULT_DATA)

    def test_defaults_are_not_shared(self):
        """補上的預設值是獨立的複本，改動它不會影響 DEFAULT_DATA 或下一份資料。"""
        first = records.migrate({})
        first['accounts'].append({'name': 'A'})
        second = records.migrate({})
        self.assertEqual(second['accounts'], [])
        self.assertEqual(records.DEFAULT_DATA['accounts'], [])

    def test_none_values_for_default_keys_are_repaired(self):
        """預設鍵的值是 None 時也補回預設值，不會讓開檔失敗。"""
        data = records.migrate({'accounts': None, 'tables': None, 'airline_account': None})
        self.assertEqual(data['accounts'], [])
        self.assertEqual(data['tables'], [])
        self.assertEqual(data['airline_account'], '')

    def test_existing_values_are_kept(self):
        """已有的資料不會被預設值蓋掉。"""
        data = sample_data()
        before = copy.deepcopy(data)
        records.migrate(data)
        self.assertEqual(data, before)

    def test_legacy_category_on_notes_and_tables(self):
        """筆記與表格的分類是「一般」或沒有分類時改成「未分類」，其他分類不動。"""
        data = {
            'notes': [{'category': '一般', 'title': 'a'}, {'title': 'b'}, {'category': '攻略', 'title': 'c'},
                      {'category': '', 'title': 'd'}],
            'tables': [{'name': 't1', 'category': '一般', 'columns': ['x'], 'rows': []},
                       {'name': 't2', 'columns': ['x'], 'rows': []},
                       {'name': 't3', 'category': '掉落', 'columns': ['x'], 'rows': []}],
        }
        records.migrate(data)
        self.assertEqual([n['category'] for n in data['notes']], ['未分類', '未分類', '攻略', ''])
        self.assertEqual([t['category'] for t in data['tables']], ['未分類', '未分類', '掉落'])

    def test_legacy_category_in_category_lists(self):
        """分類清單裡的「一般」改成「未分類」；清單已有「未分類」時直接拿掉「一般」；順序不變。"""
        data = {
            'note_categories': ['攻略', '一般', '任務'],
            'table_categories': ['一般', '未分類', '掉落'],
            'library_categories': ['一般'],
        }
        records.migrate(data)
        self.assertEqual(data['note_categories'], ['攻略', '未分類', '任務'])
        self.assertEqual(data['table_categories'], ['未分類', '掉落'])
        self.assertEqual(data['library_categories'], ['未分類'])

    def test_category_list_keys_are_not_invented(self):
        """原本沒有分類清單的資料，整理後也不會多出這些鍵（與 v2.4 相同）。"""
        data = records.migrate({})
        for key in ('note_categories', 'table_categories', 'library_categories'):
            self.assertNotIn(key, data)

    def test_same_result_as_v24_migration(self):
        """表格本來就整齊的資料：整理結果與 v2.4 開檔時的整理完全相同。"""
        cases = [
            {},
            sample_data(),
            {'notes': [{'category': '一般', 'title': 't', 'body': 'b', 'blocks': []}, {'title': '沒有分類'}],
             'tables': [{'name': 'x', 'category': '一般', 'columns': ['a', 'b'], 'rows': [['1', '2']]}],
             'library_categories': ['一般', '攻略'],
             'note_categories': ['一般', '未分類'],
             'table_categories': []},
            {'accounts': [{'name': 'A', 'login': 'l', 'password': 'FAKE', 'memo': ''}],
             'characters': [{'name': 'c', 'account': 'A'}],
             'routes': [{'pilot': 'c', 'destination': 'd', 'memo': '', 'map': 'm'}]},
            {'note_categories': ['一般', '一般'], 'unknown_top_level': {'keep': [1, 2, 3]}},
        ]
        for case in cases:
            expected = v24_migration(copy.deepcopy(case))
            actual = records.migrate(copy.deepcopy(case))
            self.assertEqual(actual, expected)

    def test_v24_data_needs_no_conversion(self):
        """v2.4 已經整理過的資料再經過 migrate 完全不變（不需要轉檔）。"""
        data = v24_migration(sample_data())
        before = copy.deepcopy(data)
        records.migrate(data)
        self.assertEqual(data, before)

    def test_table_rows_are_padded_and_truncated(self):
        """每一列補空字串或截短到與欄數相同。"""
        data = {'tables': [{'name': 't', 'category': '未分類', 'columns': ['a', 'b', 'c'],
                            'rows': [['1'], ['1', '2', '3', '4'], [], ['1', '2', '3']]}]}
        records.migrate(data)
        self.assertEqual(data['tables'][0]['rows'], [['1', '', ''], ['1', '2', '3'], ['', '', ''], ['1', '2', '3']])
        self.assertEqual(data['tables'][0]['columns'], ['a', 'b', 'c'])

    def test_table_cells_become_strings(self):
        """儲存格與欄名一律是字串：None 變空字串，數字與布林值轉成文字。"""
        data = {'tables': [{'name': 't', 'category': '未分類', 'columns': ['a', 2, None],
                            'rows': [[None, 5, 1.5], ['x', True, '']]}]}
        records.migrate(data)
        table = data['tables'][0]
        self.assertEqual(table['columns'], ['a', '2', ''])
        self.assertEqual(table['rows'], [['', '5', '1.5'], ['x', 'True', '']])

    def test_table_missing_keys_are_added(self):
        """表格缺少 name、columns、rows、category 時補上。"""
        data = {'tables': [{}, {'name': '只有名稱'}, {'name': 't', 'columns': ['a'], 'rows': None}]}
        records.migrate(data)
        self.assertEqual(data['tables'][0], {'name': '', 'columns': [], 'rows': [], 'category': '未分類'})
        self.assertEqual(data['tables'][1], {'name': '只有名稱', 'columns': [], 'rows': [], 'category': '未分類'})
        self.assertEqual(data['tables'][2]['rows'], [])

    def test_table_odd_rows_are_repaired(self):
        """列是 None、tuple 或單一值時整理成清單，不會讓開檔失敗。"""
        data = {'tables': [{'name': 't', 'category': '未分類', 'columns': ('a', 'b'),
                            'rows': (None, ('1', '2'), '單一值', ['x'])}]}
        records.migrate(data)
        table = data['tables'][0]
        self.assertEqual(table['columns'], ['a', 'b'])
        self.assertEqual(table['rows'], [['', ''], ['1', '2'], ['單一值', ''], ['x', '']])

    def test_table_without_columns_keeps_its_cells(self):
        """表格沒有欄位但列裡有資料時，自動補上欄名，不把資料截掉。"""
        data = {'tables': [{'name': 't', 'category': '未分類', 'rows': [['1', '2', '3'], ['4']]}]}
        records.migrate(data)
        table = data['tables'][0]
        self.assertEqual(table['columns'], ['欄位1', '欄位2', '欄位3'])
        self.assertEqual(table['rows'], [['1', '2', '3'], ['4', '', '']])

    def test_unreadable_table_is_left_alone(self):
        """columns 或 rows 不是清單、或表格不是 dict 時原樣保留，不會出錯。"""
        data = {'tables': [{'name': 'a', 'category': '掉落', 'columns': '名稱,數量', 'rows': [['1', '2', '3']]},
                           {'name': 'b', 'category': '掉落', 'columns': ['x'], 'rows': {'0': ['1']}},
                           '不是表格', None],
                'notes': ['不是筆記', None]}
        before = copy.deepcopy(data)
        records.migrate(data)
        self.assertEqual(data['tables'], before['tables'])
        self.assertEqual(data['notes'], before['notes'])

    def test_idempotent(self):
        """重複執行結果不變：第二次、第三次與第一次的結果完全相同。"""
        cases = [
            {},
            sample_data(),
            {'notes': [{'category': '一般', 'title': 'a'}, {'title': 'b'}],
             'tables': [{'name': 't', 'category': '一般', 'columns': ['a', 2], 'rows': [[None], ['1', '2', '3'], (4, 5)]},
                        {'rows': [['x', 'y']]}, {}, {'name': 'u', 'columns': 'bad', 'rows': None}],
             'note_categories': ['一般', '攻略'], 'table_categories': ['一般', '未分類'],
             'library_categories': ['一般', '一般'], 'accounts': None},
        ]
        for case in cases:
            data = records.migrate(copy.deepcopy(case))
            once = copy.deepcopy(data)
            records.migrate(data)
            self.assertEqual(data, once)
            records.migrate(data)
            self.assertEqual(data, once)

    def test_random_tables_end_up_rectangular_and_stable(self):
        """隨機形狀的表格：整理後每列長度等於欄數、全部是字串，而且再整理一次不變。"""
        rng = random.Random(7080)
        cells = [None, '', '文字', 3, 2.5, True]
        for _ in range(200):
            table = {'name': 't', 'columns': ['欄' + str(i) for i in range(rng.randint(0, 5))],
                     'rows': [[rng.choice(cells) for _ in range(rng.randint(0, 7))]
                              for _ in range(rng.randint(0, 6))]}
            original = copy.deepcopy(table)
            data = records.migrate({'tables': [table]})
            result = data['tables'][0]
            width = len(result['columns'])
            self.assertEqual(len(result['rows']), len(original['rows']))
            for row in result['rows']:
                self.assertEqual(len(row), width)
                self.assertTrue(all(isinstance(cell, str) for cell in row))
            if original['columns']:
                self.assertEqual(result['columns'], original['columns'])
            once = copy.deepcopy(data)
            records.migrate(data)
            self.assertEqual(data, once)

    def test_unknown_keys_are_never_dropped(self):
        """不認得的鍵在每一層都原樣保留（最上層、帳號、角色、航點、筆記、表格）。"""
        data = sample_data()
        data['future_setting'] = {'theme': 'rose', 'list': [1, 2]}
        data['accounts'][0]['future_account_key'] = 'a'
        data['characters'][0]['future_character_key'] = ['c']
        data['routes'][0]['position'] = '150,20'
        data['notes'][0]['future_note_key'] = 1
        data['notes'][0]['blocks'] = [{'type': 'image', 'data': 'RkFLRQ=='}, {'type': 'text', 'text': 'x'}]
        data['tables'][0]['future_table_key'] = {'widths': [10, 20, 30]}
        data['tables'][0]['rows'].append(['太短'])
        before = copy.deepcopy(data)
        records.migrate(data)
        self.assertEqual(data['future_setting'], before['future_setting'])
        self.assertEqual(data['accounts'], before['accounts'])
        self.assertEqual(data['characters'], before['characters'])
        self.assertEqual(data['routes'], before['routes'])
        self.assertEqual(data['notes'], before['notes'])
        self.assertEqual(data['tables'][0]['future_table_key'], {'widths': [10, 20, 30]})
        self.assertEqual(data['tables'][0]['rows'][-1], ['太短', '', ''])
        self.assertEqual(set(data), set(before))

    def test_photos_and_passwords_are_untouched(self):
        """整理不會動到角色照片與帳號密碼。"""
        data = records.migrate(sample_data())
        self.assertEqual(data['characters'][0]['photo'], 'RkFLRS1QSE9UTw==')
        self.assertEqual(data['characters'][0]['photo_thumb'], 'RkFLRS1USFVNQg==')
        self.assertEqual([a['password'] for a in data['accounts']], list(FAKE_PASSWORDS))

    def test_non_dict_raises_value_error(self):
        """資料不是 dict 時丟出 ValueError（資料格式不符）。"""
        for bad in ([], None, 'text', 5):
            with self.assertRaises(ValueError):
                records.migrate(bad)


if __name__ == '__main__':
    unittest.main()
