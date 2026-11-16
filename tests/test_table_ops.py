# -*- coding: utf-8 -*-
"""table_ops（表格欄列運算）的自動化測試。

只測純函式：不開視窗、不匯入 tkinter、不碰 data 資料夾；需要檔案時只用暫存資料夾與假資料。
"""
import ast
import copy
import csv
import random
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
import table_ops  # noqa: E402

CJK = re.compile('[一-鿿]')

# 規格 7.1 表格裡列出的所有函式名稱。
SPEC_FUNCTIONS = [
    'normalize',
    'validate_column_name',
    'unique_column_name',
    'add_column',
    'rename_column',
    'delete_columns',
    'move_column',
    'insert_rows',
    'delete_rows',
    'set_cell',
    'parse_clipboard',
    'paste_block',
    'count_overwrites',
    'to_csv_text',
    'rows_from_csv_text',
    'copy_state',
    'restore_state',
    'rows_as_text',
]


def make_table():
    """建立一張測試用的假表格（三欄三列，內容是中文）。"""
    return {
        'name': '卡片清單',
        'category': '裝備',
        'columns': ['名稱', '數量', '備註'],
        'rows': [
            ['波利卡片', '3', '倉庫'],
            ['瘋兔卡片', '1', ''],
            ['小雞卡片', '12', '商人身上'],
        ],
    }


def make_wide_table():
    """建立一張四欄兩列的假表格，每格的內容都不同，用來確認資料有跟著欄位走。"""
    return {
        'name': '搬欄測試',
        'category': '未分類',
        'columns': ['甲', '乙', '丙', '丁'],
        'rows': [
            ['a1', 'b1', 'c1', 'd1'],
            ['a2', 'b2', 'c2', 'd2'],
        ],
    }


def records_of(table):
    """把每一列轉成「欄名→內容」的 dict，用來確認搬欄之後資料仍然對得上欄名。"""
    return [dict(zip(table['columns'], row)) for row in table['rows']]


class NormalizeTests(unittest.TestCase):
    """normalize：補鍵、補齊或截短每一列、把儲存格轉成字串。"""

    CASES = [
        ('列太短要補空字串', ['甲', '乙', '丙'], [['1']], ['甲', '乙', '丙'], [['1', '', '']]),
        ('列太長要截掉', ['甲', '乙'], [['1', '2', '3', '4']], ['甲', '乙'], [['1', '2']]),
        ('None 變空字串', ['甲', '乙'], [[None, 'x']], ['甲', '乙'], [['', 'x']]),
        ('數字與布林轉成字串', ['甲', '乙', '丙'], [[5, 2.5, True]], ['甲', '乙', '丙'], [['5', '2.5', 'True']]),
        ('tuple 的列轉成 list', ['甲', '乙'], [('1', '2')], ['甲', '乙'], [['1', '2']]),
        ('整列是 None 變成空白列', ['甲', '乙'], [None], ['甲', '乙'], [['', '']]),
        ('整列是單一個值變成第一格', ['甲', '乙'], ['散裝文字'], ['甲', '乙'], [['散裝文字', '']]),
        ('空清單的列補成空白列', ['甲', '乙'], [[]], ['甲', '乙'], [['', '']]),
        ('rows 是 None', ['甲'], None, ['甲'], []),
        ('rows 是 tuple', ['甲'], (['1'], ['2']), ['甲'], [['1'], ['2']]),
        ('columns 是 tuple', ('甲', '乙'), [['1', '2']], ['甲', '乙'], [['1', '2']]),
        ('欄名不是字串', ['甲', None, 7], [['1', '2', '3']], ['甲', '', '7'], [['1', '2', '3']]),
        ('沒有欄位但列裡有資料', [], [['a', 'b'], ['c']], ['欄位1', '欄位2'], [['a', 'b'], ['c', '']]),
        ('沒有欄位也沒有資料', None, [], ['欄位1'], []),
        ('長短混在一起', ['甲', '乙'], [['1'], ['1', '2', '3'], ['1', '2']], ['甲', '乙'],
         [['1', ''], ['1', '2'], ['1', '2']]),
    ]

    def test_well_formed_table_is_untouched(self):
        """形狀正確的表格（v2.4 寫出的樣子）不會被改動，回傳 False，清單物件也是原本那一個。"""
        table = make_table()
        expected = copy.deepcopy(table)
        rows_object = table['rows']
        first_row = table['rows'][0]
        self.assertIs(table_ops.normalize(table), False)
        self.assertEqual(table, expected)
        self.assertIs(table['rows'], rows_object)
        self.assertIs(table['rows'][0], first_row)

    def test_v24_empty_table_is_untouched(self):
        """v2.4 剛新增、還沒有任何資料列的表格也不需要整理。"""
        table = {'name': '打寶紀錄', 'category': '未分類', 'columns': ['名稱', '數量', '備註'], 'rows': []}
        expected = copy.deepcopy(table)
        self.assertIs(table_ops.normalize(table), False)
        self.assertEqual(table, expected)

    def test_fills_missing_keys(self):
        """空的 dict 會補齊四個鍵，而且至少有一個欄位。"""
        table = {}
        self.assertIs(table_ops.normalize(table), True)
        self.assertEqual(table, {'name': '', 'category': '未分類', 'columns': ['欄位1'], 'rows': []})

    def test_cases(self):
        """各種不整齊的資料都會被整理成標準形狀，回傳 True；再整理一次就回傳 False。"""
        for label, columns, rows, want_columns, want_rows in self.CASES:
            with self.subTest(label):
                table = {'name': '測試', 'category': '未分類', 'columns': columns, 'rows': rows}
                self.assertIs(table_ops.normalize(table), True)
                self.assertEqual(table['columns'], want_columns)
                self.assertEqual(table['rows'], want_rows)
                self.assertIsInstance(table['columns'], list)
                self.assertIsInstance(table['rows'], list)
                for row in table['rows']:
                    self.assertIsInstance(row, list)
                    self.assertEqual(len(row), len(table['columns']))
                    for cell in row:
                        self.assertIsInstance(cell, str)
                snapshot = copy.deepcopy(table)
                self.assertIs(table_ops.normalize(table), False)
                self.assertEqual(table, snapshot)

    def test_name_and_category_defaults(self):
        """名稱或分類是 None 時補預設值；不是文字時轉成文字。"""
        table = {'name': None, 'category': None, 'columns': ['甲'], 'rows': []}
        self.assertIs(table_ops.normalize(table), True)
        self.assertEqual(table['name'], '')
        self.assertEqual(table['category'], '未分類')
        table = {'name': 123, 'category': 4, 'columns': ['甲'], 'rows': []}
        self.assertIs(table_ops.normalize(table), True)
        self.assertEqual(table['name'], '123')
        self.assertEqual(table['category'], '4')

    def test_keeps_existing_name_category_and_extra_keys(self):
        """既有的名稱、分類與規格以外的鍵都原樣保留（只加不改）。"""
        table = {'name': '卡片', 'category': '裝備', 'columns': ['甲'], 'rows': [[1]], '未來的鍵': {'x': 1}}
        self.assertIs(table_ops.normalize(table), True)
        self.assertEqual(table['name'], '卡片')
        self.assertEqual(table['category'], '裝備')
        self.assertEqual(table['未來的鍵'], {'x': 1})
        self.assertEqual(table['rows'], [['1']])

    def test_duplicate_column_names_are_left_alone(self):
        """v2.4 可能留下重複的欄名，整理時不可以擅自改名或刪欄。"""
        table = {'name': '舊資料', 'category': '未分類', 'columns': ['名稱', '名稱'], 'rows': [['a', 'b']]}
        self.assertIs(table_ops.normalize(table), False)
        self.assertEqual(table['columns'], ['名稱', '名稱'])
        self.assertEqual(table['rows'], [['a', 'b']])


class ColumnNameTests(unittest.TestCase):
    """validate_column_name 與 unique_column_name。"""

    def test_rejected_names(self):
        """空白、不是文字、與其他欄重複（含只差前後空白）的名稱都要回傳錯誤訊息。"""
        cases = [
            ('空字串', ''),
            ('只有半形空白', '   '),
            ('只有 Tab 與換行', '\t\n'),
            ('只有全形空白', '　'),
            ('None', None),
            ('數字', 123),
            ('與第 0 欄重複', '名稱'),
            ('與第 1 欄重複', '數量'),
            ('前後多了半形空白', ' 名稱 '),
            ('後面多了全形空白', '名稱　'),
            ('前面多了 Tab', '\t備註'),
        ]
        for label, name in cases:
            with self.subTest(label):
                table = make_table()
                message = table_ops.validate_column_name(table, name)
                self.assertIsInstance(message, str)
                self.assertTrue(CJK.search(message), message)
                self.assertEqual(table, make_table())

    def test_accepted_names(self):
        """沒有用過的名稱回傳 None；中間有空白、大小寫不同都算不同的名稱。"""
        table = make_table()
        table['columns'].append('HP')
        table['rows'] = []
        for name in ['等級', '名稱2', '名 稱', 'hp', '  掉落物  ', '備註（舊）']:
            with self.subTest(name):
                self.assertIsNone(table_ops.validate_column_name(table, name))

    def test_ignore_index(self):
        """改名時跳過自己那一欄：改成原本的名稱可以，改成別欄的名稱不行。"""
        table = make_table()
        self.assertIsNone(table_ops.validate_column_name(table, '名稱', ignore_index=0))
        self.assertIsNone(table_ops.validate_column_name(table, ' 名稱 ', ignore_index=0))
        self.assertIsNotNone(table_ops.validate_column_name(table, '數量', ignore_index=0))
        self.assertIsNotNone(table_ops.validate_column_name(table, ' 數量 ', ignore_index=0))
        self.assertIsNotNone(table_ops.validate_column_name(table, '名稱', ignore_index=1))
        self.assertIsNotNone(table_ops.validate_column_name(table, '', ignore_index=0))

    def test_existing_name_with_spaces_counts_as_duplicate(self):
        """舊資料的欄名前後帶空白時，去掉空白後相同的新名稱也算重複。"""
        table = {'name': '舊', 'category': '未分類', 'columns': [' HP ', 'SP'], 'rows': []}
        self.assertIsNotNone(table_ops.validate_column_name(table, 'HP'))
        self.assertIsNone(table_ops.validate_column_name(table, 'HP', ignore_index=0))

    def test_messages_tell_the_reason_without_echoing_data(self):
        """空白與重複的訊息不同；訊息與例外都不帶欄名（表格內容不可以流進錯誤記錄檔）。"""
        table = {'name': '測試', 'category': '未分類', 'columns': ['機密欄名甲', '機密欄名乙'], 'rows': [['1', '2']]}
        blank = table_ops.validate_column_name(table, '   ')
        duplicate = table_ops.validate_column_name(table, ' 機密欄名乙 ')
        self.assertNotEqual(blank, duplicate)
        self.assertNotIn('機密欄名', duplicate)
        with self.assertRaises(ValueError) as caught:
            table_ops.add_column(table, '機密欄名甲')
        self.assertEqual(str(caught.exception), duplicate)
        with self.assertRaises(ValueError) as caught:
            table_ops.rename_column(table, 0, '機密欄名乙')
        self.assertNotIn('機密欄名', str(caught.exception))
        with self.assertRaises(ValueError) as caught:
            table_ops.rename_column(table, 0, '')
        self.assertEqual(str(caught.exception), blank)

    def test_error_messages_never_contain_cell_content(self):
        """各種錯誤的訊息裡只有位置與數量，不會出現儲存格或欄名的內容。"""
        table = {'name': '機密表名', 'category': '未分類', 'columns': ['機密欄名'], 'rows': [['機密內容']]}
        attempts = [
            lambda: table_ops.delete_columns(table, [0]),
            lambda: table_ops.rename_column(table, 5, '新名稱'),
            lambda: table_ops.move_column(table, 5, 0),
            lambda: table_ops.set_cell(table, 0, 5, '機密內容二'),
            lambda: table_ops.set_cell(table, -1, 0, '機密內容二'),
            lambda: table_ops.paste_block(table, 0, 0, [['機密內容二', '機密內容三']]),
            lambda: table_ops.paste_block(table, 0, 0, [['機密內容二']], mode='其他'),
            lambda: table_ops.paste_block(table, 0, 0, '機密內容二'),
            lambda: table_ops.delete_rows(table, ['機密內容']),
            lambda: table_ops.restore_state(table, {'columns': '機密欄名', 'rows': []}),
        ]
        for position, attempt in enumerate(attempts):
            with self.subTest(position):
                with self.assertRaises((ValueError, IndexError, TypeError)) as caught:
                    attempt()
                self.assertNotIn('機密', str(caught.exception))
                self.assertTrue(CJK.search(str(caught.exception)))

    def test_unique_column_name(self):
        """unique_column_name 會避開已經用掉的名稱（含只差前後空白的）。"""
        cases = [
            ('預設名稱沒人用', ['名稱'], {}, '新欄位'),
            ('預設名稱被用掉', ['名稱', '新欄位'], {}, '新欄位2'),
            ('連 2 也被用掉', ['新欄位', '新欄位2'], {}, '新欄位3'),
            ('中間有空號就用最小的', ['新欄位', '新欄位3'], {}, '新欄位2'),
            ('既有欄名帶前後空白', [' 新欄位 '], {}, '新欄位2'),
            ('自訂開頭沒人用', ['名稱'], {'base': '掉落物'}, '掉落物'),
            ('自訂開頭被用掉', ['備註', '名稱'], {'base': '備註'}, '備註2'),
            ('自訂開頭帶前後空白', ['名稱'], {'base': '  技能 '}, '技能'),
            ('自訂開頭是空白', ['名稱'], {'base': '   '}, '新欄位'),
            ('自訂開頭是 None', ['名稱'], {'base': None}, '新欄位'),
        ]
        for label, columns, kwargs, expected in cases:
            with self.subTest(label):
                table = {'name': '測試', 'category': '未分類', 'columns': list(columns), 'rows': []}
                before = copy.deepcopy(table)
                name = table_ops.unique_column_name(table, **kwargs)
                self.assertEqual(name, expected)
                self.assertIsNone(table_ops.validate_column_name(table, name))
                self.assertEqual(table, before)

    def test_unique_column_name_can_be_added_repeatedly(self):
        """連續用 unique_column_name 加欄，每次拿到的名稱都不同。"""
        table = make_table()
        for _ in range(5):
            table_ops.add_column(table, table_ops.unique_column_name(table))
        self.assertEqual(table['columns'][3:], ['新欄位', '新欄位2', '新欄位3', '新欄位4', '新欄位5'])
        self.assertEqual(len(set(table['columns'])), 8)


class ColumnOperationTests(unittest.TestCase):
    """add_column、rename_column、delete_columns、move_column。"""

    def test_add_column_at_end_by_default(self):
        """預設加在最後，回傳新欄位置，每一列補一格空字串。"""
        table = make_table()
        self.assertEqual(table_ops.add_column(table, '價格'), 3)
        self.assertEqual(table['columns'], ['名稱', '數量', '備註', '價格'])
        self.assertEqual(table['rows'][0], ['波利卡片', '3', '倉庫', ''])
        self.assertEqual(table['rows'][2], ['小雞卡片', '12', '商人身上', ''])

    def test_add_column_positions(self):
        """可以加在最前面、中間、最後；位置超出範圍時收進合法範圍。"""
        cases = [
            ('最前面', 0, 0, ['價格', '名稱', '數量', '備註'], ['', '波利卡片', '3', '倉庫']),
            ('中間', 1, 1, ['名稱', '價格', '數量', '備註'], ['波利卡片', '', '3', '倉庫']),
            ('剛好在最後', 3, 3, ['名稱', '數量', '備註', '價格'], ['波利卡片', '3', '倉庫', '']),
            ('None 表示最後', None, 3, ['名稱', '數量', '備註', '價格'], ['波利卡片', '3', '倉庫', '']),
            ('太大當成最後', 99, 3, ['名稱', '數量', '備註', '價格'], ['波利卡片', '3', '倉庫', '']),
            ('負數當成最前面', -1, 0, ['價格', '名稱', '數量', '備註'], ['', '波利卡片', '3', '倉庫']),
        ]
        for label, index, want_position, want_columns, want_first_row in cases:
            with self.subTest(label):
                table = make_table()
                self.assertEqual(table_ops.add_column(table, '價格', index), want_position)
                self.assertEqual(table['columns'], want_columns)
                self.assertEqual(table['rows'][0], want_first_row)
                for row in table['rows']:
                    self.assertEqual(len(row), 4)

    def test_add_column_rejects_bad_names(self):
        """名稱空白或重複時丟 ValueError，表格完全不變。"""
        for name in ['', '   ', '名稱', ' 名稱 ', '數量　', None]:
            with self.subTest(repr(name)):
                table = make_table()
                with self.assertRaises(ValueError):
                    table_ops.add_column(table, name)
                self.assertEqual(table, make_table())

    def test_add_column_strips_name(self):
        """欄名前後的空白會去掉再存。"""
        table = make_table()
        table_ops.add_column(table, '  價格　')
        self.assertEqual(table['columns'][-1], '價格')

    def test_add_column_normalizes_ragged_rows_first(self):
        """列太短或太長時先整理，再加欄，結果每一列的格數都等於欄數。"""
        table = {'name': '亂', 'category': '未分類', 'columns': ['甲', '乙'], 'rows': [['1'], ['1', '2', '3'], []]}
        self.assertEqual(table_ops.add_column(table, '丙', 1), 1)
        self.assertEqual(table['columns'], ['甲', '丙', '乙'])
        self.assertEqual(table['rows'], [['1', '', ''], ['1', '', '2'], ['', '', '']])

    def test_add_column_to_table_without_rows(self):
        """沒有資料列的表格也可以加欄。"""
        table = {'name': '空', 'category': '未分類', 'columns': ['甲'], 'rows': []}
        self.assertEqual(table_ops.add_column(table, '乙'), 1)
        self.assertEqual(table['columns'], ['甲', '乙'])
        self.assertEqual(table['rows'], [])

    def test_add_column_non_integer_index(self):
        """位置不是整數時丟 TypeError。"""
        table = make_table()
        with self.assertRaises(TypeError):
            table_ops.add_column(table, '價格', '1')
        self.assertEqual(table, make_table())

    def test_rename_column_keeps_data(self):
        """改欄名只改名稱，資料一格都不能少（D-08）。"""
        table = make_table()
        self.assertIs(table_ops.rename_column(table, 1, '持有數'), True)
        self.assertEqual(table['columns'], ['名稱', '持有數', '備註'])
        self.assertEqual(table['rows'], make_table()['rows'])

    def test_rename_column_same_name_returns_false(self):
        """改成原本的名稱（或只差前後空白）回傳 False，表格不變。"""
        for name in ['數量', ' 數量 ']:
            with self.subTest(name):
                table = make_table()
                self.assertIs(table_ops.rename_column(table, 1, name), False)
                self.assertEqual(table, make_table())

    def test_rename_column_rejects_bad_names(self):
        """改成空白或別欄已經用掉的名稱時丟 ValueError，表格不變。"""
        for name in ['', '  ', '名稱', ' 備註 ', None]:
            with self.subTest(repr(name)):
                table = make_table()
                with self.assertRaises(ValueError):
                    table_ops.rename_column(table, 1, name)
                self.assertEqual(table, make_table())

    def test_rename_column_out_of_range(self):
        """要改名的欄不存在時丟 IndexError；負數不當成從後面數。"""
        for index in [3, 99, -1]:
            with self.subTest(index):
                table = make_table()
                with self.assertRaises(IndexError):
                    table_ops.rename_column(table, index, '新名稱')
                self.assertEqual(table, make_table())

    def test_rename_column_strips_name(self):
        """新欄名前後的空白會去掉再存。"""
        table = make_table()
        self.assertIs(table_ops.rename_column(table, 0, '  卡片名稱  '), True)
        self.assertEqual(table['columns'][0], '卡片名稱')

    def test_delete_columns_cases(self):
        """刪除多欄：順序不拘、可以重複，超出範圍的略過，回傳實際刪除的欄數。"""
        cases = [
            ('刪一欄', [1], 1, ['甲', '丙', '丁'], ['a1', 'c1', 'd1']),
            ('刪兩欄，順序顛倒', [3, 0], 2, ['乙', '丙'], ['b1', 'c1']),
            ('重複的位置只算一次', [2, 0, 2, 0], 2, ['乙', '丁'], ['b1', 'd1']),
            ('超出範圍的略過', [1, 99, -1], 1, ['甲', '丙', '丁'], ['a1', 'c1', 'd1']),
            ('全部超出範圍', [4, -4, 100], 0, ['甲', '乙', '丙', '丁'], ['a1', 'b1', 'c1', 'd1']),
            ('空清單', [], 0, ['甲', '乙', '丙', '丁'], ['a1', 'b1', 'c1', 'd1']),
            ('None 當成空清單', None, 0, ['甲', '乙', '丙', '丁'], ['a1', 'b1', 'c1', 'd1']),
            ('單一個整數', 2, 1, ['甲', '乙', '丁'], ['a1', 'b1', 'd1']),
            ('tuple', (0, 1, 2), 3, ['丁'], ['d1']),
            ('set', {1, 3}, 2, ['甲', '丙'], ['a1', 'c1']),
        ]
        for label, indexes, want_count, want_columns, want_first_row in cases:
            with self.subTest(label):
                table = make_wide_table()
                self.assertEqual(table_ops.delete_columns(table, indexes), want_count)
                self.assertEqual(table['columns'], want_columns)
                self.assertEqual(table['rows'][0], want_first_row)
                for row in table['rows']:
                    self.assertEqual(len(row), len(want_columns))

    def test_delete_columns_must_keep_one(self):
        """會把所有欄刪光時丟 ValueError，表格不變（即使清單裡混了重複或無效的位置）。"""
        for indexes in [[0, 1, 2, 3], [3, 2, 1, 0, 0], [0, 1, 2, 3, 99, -1]]:
            with self.subTest(indexes):
                table = make_wide_table()
                with self.assertRaises(ValueError):
                    table_ops.delete_columns(table, indexes)
                self.assertEqual(table, make_wide_table())
        single = {'name': '單欄', 'category': '未分類', 'columns': ['甲'], 'rows': [['1']]}
        with self.assertRaises(ValueError):
            table_ops.delete_columns(single, [0])
        self.assertEqual(single['columns'], ['甲'])
        self.assertEqual(single['rows'], [['1']])

    def test_delete_columns_single_column_with_invalid_index(self):
        """只剩一欄時，給無效的位置不會出錯，只是什麼都不刪。"""
        single = {'name': '單欄', 'category': '未分類', 'columns': ['甲'], 'rows': [['1']]}
        self.assertEqual(table_ops.delete_columns(single, [5]), 0)
        self.assertEqual(single['columns'], ['甲'])

    def test_delete_columns_normalizes_ragged_rows_first(self):
        """列太短或太長時先整理再刪，不會刪錯格或出錯。"""
        table = {'name': '亂', 'category': '未分類', 'columns': ['甲', '乙', '丙'],
                 'rows': [['1'], ['1', '2', '3', '4'], ['1', '2']]}
        self.assertEqual(table_ops.delete_columns(table, [1]), 1)
        self.assertEqual(table['columns'], ['甲', '丙'])
        self.assertEqual(table['rows'], [['1', ''], ['1', '3'], ['1', '']])

    def test_delete_columns_non_integer(self):
        """位置清單裡有不是整數的東西時丟 TypeError，表格不變。"""
        for indexes in [['1'], [1.0], 'ab']:
            with self.subTest(repr(indexes)):
                table = make_wide_table()
                with self.assertRaises(TypeError):
                    table_ops.delete_columns(table, indexes)
                self.assertEqual(table, make_wide_table())

    def test_move_column_cases(self):
        """搬欄：欄名與每一列的資料一起移動；目的地超出範圍時收進合法範圍。"""
        cases = [
            ('往右搬', 0, 2, True, ['乙', '丙', '甲', '丁']),
            ('往左搬', 2, 0, True, ['丙', '甲', '乙', '丁']),
            ('最後一欄搬到最前面', 3, 0, True, ['丁', '甲', '乙', '丙']),
            ('第一欄搬到最後', 0, 3, True, ['乙', '丙', '丁', '甲']),
            ('右移一格', 1, 2, True, ['甲', '丙', '乙', '丁']),
            ('左移一格', 1, 0, True, ['乙', '甲', '丙', '丁']),
            ('位置沒變', 1, 1, False, ['甲', '乙', '丙', '丁']),
            ('最左邊再往左不動', 0, -1, False, ['甲', '乙', '丙', '丁']),
            ('最右邊再往右不動', 3, 4, False, ['甲', '乙', '丙', '丁']),
            ('目的地太大當成最後', 1, 99, True, ['甲', '丙', '丁', '乙']),
            ('目的地是負數當成最前面', 2, -7, True, ['丙', '甲', '乙', '丁']),
        ]
        original = records_of(make_wide_table())
        for label, index, new_index, want_changed, want_columns in cases:
            with self.subTest(label):
                table = make_wide_table()
                self.assertIs(table_ops.move_column(table, index, new_index), want_changed)
                self.assertEqual(table['columns'], want_columns)
                self.assertEqual(records_of(table), original)

    def test_move_column_source_out_of_range(self):
        """要搬的欄不存在時丟 IndexError，表格不變。"""
        for index in [4, -1, 50]:
            with self.subTest(index):
                table = make_wide_table()
                with self.assertRaises(IndexError):
                    table_ops.move_column(table, index, 0)
                self.assertEqual(table, make_wide_table())

    def test_move_column_normalizes_ragged_rows_first(self):
        """列太短時先補齊再搬，資料不會錯位。"""
        table = {'name': '亂', 'category': '未分類', 'columns': ['甲', '乙', '丙'], 'rows': [['1'], ['1', '2', '3']]}
        self.assertIs(table_ops.move_column(table, 0, 2), True)
        self.assertEqual(table['columns'], ['乙', '丙', '甲'])
        self.assertEqual(table['rows'], [['', '', '1'], ['2', '3', '1']])


class RowOperationTests(unittest.TestCase):
    """insert_rows、delete_rows、set_cell。"""

    def test_insert_rows_cases(self):
        """插入空白列：回傳新列的位置清單，原本的列往後移。"""
        cases = [
            ('預設加一列在最後', None, {}, [3], ['波利卡片', '瘋兔卡片', '小雞卡片', '']),
            ('插在最前面', 0, {}, [0], ['', '波利卡片', '瘋兔卡片', '小雞卡片']),
            ('插在中間兩列', 1, {'count': 2}, [1, 2], ['波利卡片', '', '', '瘋兔卡片', '小雞卡片']),
            ('剛好在最後', 3, {'count': 3}, [3, 4, 5], ['波利卡片', '瘋兔卡片', '小雞卡片', '', '', '']),
            ('位置太大當成最後', 99, {}, [3], ['波利卡片', '瘋兔卡片', '小雞卡片', '']),
            ('負數當成最前面', -5, {'count': 2}, [0, 1], ['', '', '波利卡片', '瘋兔卡片', '小雞卡片']),
            ('列數 0 不做事', 1, {'count': 0}, [], ['波利卡片', '瘋兔卡片', '小雞卡片']),
            ('列數是負數不做事', 1, {'count': -3}, [], ['波利卡片', '瘋兔卡片', '小雞卡片']),
        ]
        for label, index, kwargs, want_positions, want_first_cells in cases:
            with self.subTest(label):
                table = make_table()
                self.assertEqual(table_ops.insert_rows(table, index, **kwargs), want_positions)
                self.assertEqual([row[0] for row in table['rows']], want_first_cells)
                for position in want_positions:
                    self.assertEqual(table['rows'][position], ['', '', ''])
                self.assertEqual(table['columns'], ['名稱', '數量', '備註'])

    def test_insert_rows_into_empty_table(self):
        """沒有資料列的表格也可以插入。"""
        table = {'name': '空', 'category': '未分類', 'columns': ['甲', '乙'], 'rows': []}
        self.assertEqual(table_ops.insert_rows(table, None, 2), [0, 1])
        self.assertEqual(table['rows'], [['', ''], ['', '']])

    def test_inserted_rows_are_independent(self):
        """一次插入多列時，每一列是各自獨立的清單，改一列不會連動其他列。"""
        table = make_table()
        positions = table_ops.insert_rows(table, None, 3)
        table['rows'][positions[0]][0] = '只改這一列'
        self.assertEqual(table['rows'][positions[1]], ['', '', ''])
        self.assertEqual(table['rows'][positions[2]], ['', '', ''])

    def test_insert_rows_non_integer(self):
        """列數或位置不是整數時丟 TypeError，表格不變。"""
        table = make_table()
        with self.assertRaises(TypeError):
            table_ops.insert_rows(table, None, '2')
        with self.assertRaises(TypeError):
            table_ops.insert_rows(table, 1.5)
        self.assertEqual(table, make_table())

    def test_delete_rows_cases(self):
        """刪除多列：順序不拘、可以重複，超出範圍的略過，回傳實際刪除的數量。"""
        cases = [
            ('刪一列', [1], 1, ['波利卡片', '小雞卡片']),
            ('刪兩列，順序顛倒', [2, 0], 2, ['瘋兔卡片']),
            ('重複的位置只算一次', [0, 0, 0], 1, ['瘋兔卡片', '小雞卡片']),
            ('全部超出範圍', [3, -1, 99], 0, ['波利卡片', '瘋兔卡片', '小雞卡片']),
            ('有效與無效混在一起', [1, 99, 1, -3], 1, ['波利卡片', '小雞卡片']),
            ('空清單', [], 0, ['波利卡片', '瘋兔卡片', '小雞卡片']),
            ('None 當成空清單', None, 0, ['波利卡片', '瘋兔卡片', '小雞卡片']),
            ('全部刪除', [0, 1, 2], 3, []),
            ('全部刪除再加上重複', [2, 1, 0, 2, 1, 0], 3, []),
            ('tuple', (0, 2), 2, ['瘋兔卡片']),
            ('set', {2}, 1, ['波利卡片', '瘋兔卡片']),
            ('range', range(1, 10), 2, ['波利卡片']),
            ('產生器', (number for number in [2, 2, 1]), 2, ['波利卡片']),
            ('單一個整數', 0, 1, ['瘋兔卡片', '小雞卡片']),
        ]
        for label, indexes, want_count, want_first_cells in cases:
            with self.subTest(label):
                table = make_table()
                self.assertEqual(table_ops.delete_rows(table, indexes), want_count)
                self.assertEqual([row[0] for row in table['rows']], want_first_cells)
                self.assertEqual(table['columns'], ['名稱', '數量', '備註'])

    def test_delete_rows_keeps_other_rows_intact(self):
        """沒被刪的列內容完整保留，而且是原本的那幾個清單物件。"""
        table = make_table()
        kept = table['rows'][1]
        table_ops.delete_rows(table, [2, 0])
        self.assertEqual(table['rows'], [['瘋兔卡片', '1', '']])
        self.assertIs(table['rows'][0], kept)

    def test_delete_rows_large_shuffled(self):
        """一千列裡打亂順序、加上重複與無效位置，一次刪掉所有偶數列。"""
        table = {'name': '大表', 'category': '未分類', 'columns': ['編號', '說明'],
                 'rows': [[str(number), f'第 {number} 筆'] for number in range(1000)]}
        indexes = list(range(0, 1000, 2)) * 2 + [1000, 5000, -2]
        random.Random(7).shuffle(indexes)
        self.assertEqual(table_ops.delete_rows(table, indexes), 500)
        self.assertEqual([row[0] for row in table['rows']], [str(number) for number in range(1, 1000, 2)])
        self.assertEqual(table['rows'][0], ['1', '第 1 筆'])

    def test_delete_rows_non_integer(self):
        """位置清單裡有不是整數的東西時丟 TypeError，一列都不刪。"""
        for indexes in [['0'], [0, 'x'], [1.0], 'a']:
            with self.subTest(repr(indexes)):
                table = make_table()
                with self.assertRaises(TypeError):
                    table_ops.delete_rows(table, indexes)
                self.assertEqual(table, make_table())

    def test_set_cell_changes_and_reports(self):
        """寫入不同的內容回傳 True；寫入相同的內容回傳 False（D-27：內容沒變不存）。"""
        table = make_table()
        self.assertIs(table_ops.set_cell(table, 1, 2, '給弓手用'), True)
        self.assertEqual(table['rows'][1], ['瘋兔卡片', '1', '給弓手用'])
        self.assertIs(table_ops.set_cell(table, 1, 2, '給弓手用'), False)
        self.assertIs(table_ops.set_cell(table, 0, 0, '波利卡片'), False)
        self.assertEqual(table['rows'][0], ['波利卡片', '3', '倉庫'])
        self.assertEqual(table['rows'][2], ['小雞卡片', '12', '商人身上'])

    def test_set_cell_value_conversion(self):
        """儲存格一律是字串：None 存成空字串，數字轉成文字。"""
        cases = [
            (None, ''),
            (5, '5'),
            (2.5, '2.5'),
            ('', ''),
            ('多行\n內容', '多行\n內容'),
            ('  前後空白要保留  ', '  前後空白要保留  '),
        ]
        for value, expected in cases:
            with self.subTest(repr(value)):
                table = make_table()
                table_ops.set_cell(table, 0, 1, value)
                self.assertEqual(table['rows'][0][1], expected)
                self.assertIsInstance(table['rows'][0][1], str)

    def test_set_cell_same_after_conversion_returns_false(self):
        """轉成字串後和原本一樣（例如數字 3 與文字 3）不算改動。"""
        table = make_table()
        self.assertIs(table_ops.set_cell(table, 0, 1, 3), False)
        self.assertIs(table_ops.set_cell(table, 1, 2, None), False)
        self.assertEqual(table, make_table())

    def test_set_cell_appends_missing_rows(self):
        """列不存在時自動補列：寫在最後一列的下一列，或更後面（中間補空白列）。"""
        table = make_table()
        self.assertIs(table_ops.set_cell(table, 3, 0, '新卡片'), True)
        self.assertEqual(table['rows'][3], ['新卡片', '', ''])
        self.assertEqual(len(table['rows']), 4)
        self.assertIs(table_ops.set_cell(table, 6, 2, '很後面'), True)
        self.assertEqual(len(table['rows']), 7)
        self.assertEqual(table['rows'][4], ['', '', ''])
        self.assertEqual(table['rows'][5], ['', '', ''])
        self.assertEqual(table['rows'][6], ['', '', '很後面'])
        self.assertIsNot(table['rows'][4], table['rows'][5])

    def test_set_cell_empty_value_does_not_create_rows(self):
        """在不存在的列寫入空字串不會多出空白列，回傳 False（D-11）。"""
        table = make_table()
        self.assertIs(table_ops.set_cell(table, 3, 0, ''), False)
        self.assertIs(table_ops.set_cell(table, 10, 1, None), False)
        self.assertEqual(table, make_table())

    def test_set_cell_bad_positions(self):
        """欄超出範圍、列或欄是負數時丟 IndexError，而且不會偷偷補列。"""
        cases = [
            ('欄太大', 0, 3),
            ('欄太大而且列不存在', 9, 3),
            ('欄是負數', 0, -1),
            ('列是負數', -1, 0),
        ]
        for label, row, col in cases:
            with self.subTest(label):
                table = make_table()
                with self.assertRaises(IndexError):
                    table_ops.set_cell(table, row, col, 'x')
                self.assertEqual(table, make_table())

    def test_set_cell_non_integer_position(self):
        """位置不是整數時丟 TypeError。"""
        table = make_table()
        with self.assertRaises(TypeError):
            table_ops.set_cell(table, '0', 0, 'x')
        with self.assertRaises(TypeError):
            table_ops.set_cell(table, 0, None, 'x')
        self.assertEqual(table, make_table())

    def test_set_cell_normalizes_short_row_first(self):
        """要寫入的那一列比欄數短時先補齊，不會出現索引錯誤。"""
        table = {'name': '亂', 'category': '未分類', 'columns': ['甲', '乙', '丙'], 'rows': [['1']]}
        self.assertIs(table_ops.set_cell(table, 0, 2, '補上'), True)
        self.assertEqual(table['rows'], [['1', '', '補上']])


class ParseClipboardTests(unittest.TestCase):
    """parse_clipboard：把剪貼簿文字切成二維清單。"""

    CASES = [
        ('空字串', '', []),
        ('None', None, []),
        ('單一儲存格', '波利卡片', [['波利卡片']]),
        ('一列兩格', '波利卡片\t3', [['波利卡片', '3']]),
        ('Excel 兩列（CRLF，結尾有換行）', '波利卡片\t3\t倉庫\r\n瘋兔卡片\t1\t\r\n',
         [['波利卡片', '3', '倉庫'], ['瘋兔卡片', '1', '']]),
        ('LF 換行，結尾有換行', 'a\tb\nc\td\n', [['a', 'b'], ['c', 'd']]),
        ('LF 換行，結尾沒有換行', 'a\tb\nc\td', [['a', 'b'], ['c', 'd']]),
        ('只有 CR 的換行', 'a\rb\r', [['a'], ['b']]),
        ('混用三種換行', 'a\r\nb\nc\rd', [['a'], ['b'], ['c'], ['d']]),
        ('中間的空行要保留', 'a\n\nb', [['a'], [''], ['b']]),
        ('結尾只吃掉一個換行', 'a\n\n', [['a'], ['']]),
        ('只有一個換行（複製一格空白）', '\n', [['']]),
        ('只有一個 CRLF', '\r\n', [['']]),
        ('結尾的 Tab 代表最後一格是空的', 'a\t', [['a', '']]),
        ('開頭的 Tab 代表第一格是空的', '\ta', [['', 'a']]),
        ('只有 Tab', '\t\t', [['', '', '']]),
        ('各列格數不同', 'a\tb\tc\nd', [['a', 'b', 'c'], ['d']]),
        ('前後空白要保留', ' a \t b ', [[' a ', ' b ']]),
        ('引號包住的多行儲存格', '"第一行\n第二行"\t數量\r\n', [['第一行\n第二行', '數量']]),
        ('格內的 CRLF 統一成 LF', '"第一行\r\n第二行"\tx\r\n', [['第一行\n第二行', 'x']]),
        ('格內連續兩個雙引號', '"他說 ""你好"""\t1', [['他說 "你好"', '1']]),
        ('引號包住的 Tab', '"a\tb"\tc', [['a\tb', 'c']]),
        ('引號包住的格在列尾', 'x\t"多行\n備註"\r\ny\t"z"\r\n', [['x', '多行\n備註'], ['y', 'z']]),
        ('引號包住的格在整段最後', 'x\t"第一行\n第二行"', [['x', '第一行\n第二行']]),
        ('每列都是引號格', '"a"\r\n"b"\r\n', [['a'], ['b']]),
        ('只有換行的引號格', '"\n"', [['\n']]),
        ('空的引號格', '""', [['']]),
        ('多行、雙引號、Tab 全部都有', '"甲 ""乙""\n丙\t丁"\t尾\r\n', [['甲 "乙"\n丙\t丁', '尾']]),
        ('格子中間的引號是一般文字', '5" 水管\t2', [['5" 水管', '2']]),
        ('落單的一個引號', '"', [['"']]),
        ('引號沒有關上', '"未關閉\t1\n下一列\t2', [['"未關閉', '1'], ['下一列', '2']]),
        ('引號關上後還有文字', '"暴擊" 很重要\tx', [['"暴擊" 很重要', 'x']]),
        ('中文、全形標點與空白', '名稱\t說明\r\n神之金屬\t精煉用，＋５以上　要小心\r\n',
         [['名稱', '說明'], ['神之金屬', '精煉用，＋５以上　要小心']]),
    ]

    def test_cases(self):
        """各種剪貼簿文字都切成預期的二維清單。"""
        for label, text, expected in self.CASES:
            with self.subTest(label):
                self.assertEqual(table_ops.parse_clipboard(text), expected)

    def test_trailing_newline_never_adds_row(self):
        """同一份內容不論結尾有沒有換行、用哪一種換行，結果都一樣（不多出空白列）。"""
        expected = [['波利', '3'], ['瘋兔', '1']]
        for ending in ['', '\n', '\r\n', '\r']:
            with self.subTest(repr(ending)):
                separator = ending or '\n'
                text = '波利\t3' + separator + '瘋兔\t1' + ending
                self.assertEqual(table_ops.parse_clipboard(text), expected)

    def test_all_cells_are_strings(self):
        """切出來的每一格都是字串，每一列都是 list。"""
        rows = table_ops.parse_clipboard('1\t2.5\tTrue\r\n\t"多\n行"\t\r\n')
        self.assertEqual(rows, [['1', '2.5', 'True'], ['', '多\n行', '']])
        for row in rows:
            self.assertIsInstance(row, list)
            for cell in row:
                self.assertIsInstance(cell, str)

    def test_large_block(self):
        """兩千列的 Excel 資料可以正確切開，列數與內容都對。"""
        text = ''.join(f'道具{number}\t{number}\t"備註\n第 {number} 筆"\r\n' for number in range(2000))
        rows = table_ops.parse_clipboard(text)
        self.assertEqual(len(rows), 2000)
        self.assertEqual(rows[0], ['道具0', '0', '備註\n第 0 筆'])
        self.assertEqual(rows[1999], ['道具1999', '1999', '備註\n第 1999 筆'])


class RowsAsTextTests(unittest.TestCase):
    """rows_as_text：複製用的 Tab 分隔文字，以及與 parse_clipboard 的往返。"""

    TRICKY_ROWS = [
        ['波利卡片', '3', '倉庫'],
        ['多行\n備註', 'Tab\t在裡面', '"開頭是引號'],
        ['中間有"引號', '', '結尾引號"'],
        ['', '', ''],
        ['  前後空白  ', '""', '"'],
        ['"完整包住"', '他說 "你好"\n第二行', ','],
    ]

    def make_tricky_table(self):
        """建立一張含換行、Tab、雙引號等麻煩內容的假表格。"""
        return {'name': '麻煩的內容', 'category': '未分類', 'columns': ['甲', '乙', '丙'],
                'rows': copy.deepcopy(self.TRICKY_ROWS)}

    def test_cases(self):
        """指定列與欄的各種組合：順序不拘、重複與超出範圍的略過，輸出照表格順序。"""
        cases = [
            ('單一儲存格，結尾沒有換行', [0], [0], '波利卡片'),
            ('單一空白儲存格', [1], [2], ''),
            ('整列', [0], None, '波利卡片\t3\t倉庫'),
            ('整列，最後一格是空的', [1], None, '瘋兔卡片\t1\t'),
            ('兩列以上每列都有換行', [0, 1], None, '波利卡片\t3\t倉庫\n瘋兔卡片\t1\t\n'),
            ('順序顛倒也照表格順序', [2, 0], None, '波利卡片\t3\t倉庫\n小雞卡片\t12\t商人身上\n'),
            ('重複的列只輸出一次', [1, 1, 1], None, '瘋兔卡片\t1\t'),
            ('超出範圍的列略過', [0, 99, -1], None, '波利卡片\t3\t倉庫'),
            ('指定欄', [0, 2], [0, 1], '波利卡片\t3\n小雞卡片\t12\n'),
            ('欄的順序顛倒、重複、超出範圍', [0], [2, 0, 2, 9], '波利卡片\t倉庫'),
            ('沒有選列', [], None, ''),
            ('列是 None', None, None, ''),
            ('欄全部無效', [0], [7], ''),
            ('單一個整數', 2, 1, '12'),
        ]
        for label, row_indexes, col_indexes, expected in cases:
            with self.subTest(label):
                table = make_table()
                self.assertEqual(table_ops.rows_as_text(table, row_indexes, col_indexes), expected)
                self.assertEqual(table, make_table())

    def test_quoting(self):
        """含換行、Tab 或以雙引號開頭的儲存格要用 Excel 的寫法包起來，其他的照原樣輸出。"""
        table = self.make_tricky_table()
        self.assertEqual(table_ops.rows_as_text(table, [1], [0]), '"多行\n備註"')
        self.assertEqual(table_ops.rows_as_text(table, [1], [1]), '"Tab\t在裡面"')
        self.assertEqual(table_ops.rows_as_text(table, [1], [2]), '"""開頭是引號"')
        self.assertEqual(table_ops.rows_as_text(table, [2], [0]), '中間有"引號')
        self.assertEqual(table_ops.rows_as_text(table, [5], [1]), '"他說 ""你好""\n第二行"')

    def test_round_trip_all_rows(self):
        """複製所有列再用 parse_clipboard 讀回來，內容完全相同。"""
        table = self.make_tricky_table()
        text = table_ops.rows_as_text(table, range(len(self.TRICKY_ROWS)))
        self.assertEqual(table_ops.parse_clipboard(text), self.TRICKY_ROWS)
        self.assertEqual(table['rows'], self.TRICKY_ROWS)

    def test_round_trip_each_row(self):
        """每一列單獨複製再讀回來，內容完全相同。"""
        table = self.make_tricky_table()
        for position, row in enumerate(self.TRICKY_ROWS):
            with self.subTest(position):
                text = table_ops.rows_as_text(table, [position])
                self.assertEqual(table_ops.parse_clipboard(text), [row])

    def test_round_trip_each_cell(self):
        """每一格單獨複製再讀回來，內容完全相同（空白儲存格複製出來是空字串）。"""
        table = self.make_tricky_table()
        for row_position, row in enumerate(self.TRICKY_ROWS):
            for col_position, cell in enumerate(row):
                with self.subTest(f'{row_position},{col_position}'):
                    text = table_ops.rows_as_text(table, [row_position], [col_position])
                    if cell == '':
                        self.assertEqual(text, '')
                    else:
                        self.assertEqual(table_ops.parse_clipboard(text), [[cell]])

    def test_round_trip_single_column_with_empty_last_cell(self):
        """只有一欄而且最後一列是空的，複製多列再讀回來也不會少一列。"""
        table = {'name': '單欄', 'category': '未分類', 'columns': ['甲'], 'rows': [['a'], [''], ['']]}
        text = table_ops.rows_as_text(table, [0, 1, 2])
        self.assertEqual(text, 'a\n\n\n')
        self.assertEqual(table_ops.parse_clipboard(text), [['a'], [''], ['']])

    def test_ragged_table_is_read_safely(self):
        """列太短或含有非字串的舊資料也能複製，而且不會改動表格。"""
        table = {'name': '亂', 'category': '未分類', 'columns': ['甲', '乙', '丙'], 'rows': [['1'], [None, 2, 3, 4]]}
        before = copy.deepcopy(table)
        self.assertEqual(table_ops.rows_as_text(table, [0, 1]), '1\t\t\n\t2\t3\n')
        self.assertEqual(table, before)

    def test_copy_then_paste_as_new_rows(self):
        """複製兩列、貼上為新列之後，新的列和原本那兩列一模一樣。"""
        table = self.make_tricky_table()
        text = table_ops.rows_as_text(table, [1, 5])
        result = table_ops.paste_block(table, None, None, table_ops.parse_clipboard(text), mode='append')
        self.assertEqual(result['rows_added'], 2)
        self.assertEqual(table['rows'][6], self.TRICKY_ROWS[1])
        self.assertEqual(table['rows'][7], self.TRICKY_ROWS[5])


class PasteBlockTests(unittest.TestCase):
    """paste_block（overwrite 與 append）以及 count_overwrites。"""

    def test_overwrite_inside_table(self):
        """從指定格開始覆蓋：只算真的有變的格子，原本有內容的另外算進 cells_overwritten。"""
        table = make_table()
        block = [['5', '新備註'], ['12', '']]
        self.assertEqual(table_ops.count_overwrites(table, 1, 1, block), 2)
        result = table_ops.paste_block(table, 1, 1, block)
        self.assertEqual(result, {'rows_added': 0, 'columns_added': 0, 'cells_changed': 3, 'cells_overwritten': 2})
        self.assertEqual(table['rows'], [
            ['波利卡片', '3', '倉庫'],
            ['瘋兔卡片', '5', '新備註'],
            ['小雞卡片', '12', ''],
        ])
        self.assertEqual(table['columns'], ['名稱', '數量', '備註'])

    def test_overwrite_default_mode_is_overwrite(self):
        """沒有指定 mode 時就是覆蓋。"""
        table = make_table()
        table_ops.paste_block(table, 0, 0, [['改掉了']])
        self.assertEqual(table['rows'][0][0], '改掉了')
        self.assertEqual(len(table['rows']), 3)

    def test_overwrite_extends_rows(self):
        """貼上的列數超過表格時自動補列。"""
        table = make_table()
        block = [['a', 'b', 'c'], ['d', 'e', 'f'], ['g', 'h', 'i']]
        result = table_ops.paste_block(table, 2, 0, block, mode='overwrite')
        self.assertEqual(result, {'rows_added': 2, 'columns_added': 0, 'cells_changed': 9, 'cells_overwritten': 3})
        self.assertEqual(table['rows'][1], ['瘋兔卡片', '1', ''])
        self.assertEqual(table['rows'][2:], block)

    def test_overwrite_far_below_fills_gap_with_blank_rows(self):
        """起點在最後一列之後很遠時，中間補空白列。"""
        table = make_table()
        result = table_ops.paste_block(table, 5, 0, [['x']])
        self.assertEqual(result, {'rows_added': 3, 'columns_added': 0, 'cells_changed': 1, 'cells_overwritten': 0})
        self.assertEqual(table['rows'][3], ['', '', ''])
        self.assertEqual(table['rows'][4], ['', '', ''])
        self.assertEqual(table['rows'][5], ['x', '', ''])

    def test_overwrite_into_empty_table(self):
        """沒有資料列的表格也可以直接貼上。"""
        table = {'name': '空', 'category': '未分類', 'columns': ['甲', '乙'], 'rows': []}
        result = table_ops.paste_block(table, 0, 0, [['1', '2'], ['3', '4']])
        self.assertEqual(result, {'rows_added': 2, 'columns_added': 0, 'cells_changed': 4, 'cells_overwritten': 0})
        self.assertEqual(table['rows'], [['1', '2'], ['3', '4']])

    def test_overwrite_identical_content_changes_nothing(self):
        """貼上和原本一樣的內容，四個數字都是 0，表格不變。"""
        table = make_table()
        block = [['波利卡片', '3', '倉庫'], ['瘋兔卡片', '1', '']]
        self.assertEqual(table_ops.count_overwrites(table, 0, 0, block), 0)
        result = table_ops.paste_block(table, 0, 0, block)
        self.assertEqual(result, {'rows_added': 0, 'columns_added': 0, 'cells_changed': 0, 'cells_overwritten': 0})
        self.assertEqual(table, make_table())

    def test_overwrite_ragged_block_only_touches_given_cells(self):
        """各列格數不同時只寫入有給的格子，其他格子不動。"""
        table = make_table()
        block = [['甲'], ['乙', '丙', '丁']]
        self.assertEqual(table_ops.count_overwrites(table, 0, 0, block), 3)
        result = table_ops.paste_block(table, 0, 0, block)
        self.assertEqual(result, {'rows_added': 0, 'columns_added': 0, 'cells_changed': 4, 'cells_overwritten': 3})
        self.assertEqual(table['rows'][0], ['甲', '3', '倉庫'])
        self.assertEqual(table['rows'][1], ['乙', '丙', '丁'])
        self.assertEqual(table['rows'][2], ['小雞卡片', '12', '商人身上'])

    def test_overwrite_column_shortage_raises(self):
        """欄不足而且不允許加欄時丟 ValueError，訊息含需要的欄數，表格不變。"""
        table = make_table()
        with self.assertRaises(ValueError) as caught:
            table_ops.paste_block(table, 0, 2, [['a', 'b', 'c']])
        self.assertIn('5', str(caught.exception))
        self.assertTrue(CJK.search(str(caught.exception)))
        self.assertIsInstance(caught.exception, table_ops.ColumnShortageError)
        self.assertEqual(caught.exception.needed, 5)
        self.assertEqual(caught.exception.available, 3)
        self.assertEqual(table, make_table())

    def test_overwrite_column_shortage_checks_widest_row(self):
        """只要有任何一列太寬就算欄不足，而且前面幾列不可以先被寫進去。"""
        table = make_table()
        with self.assertRaises(ValueError) as caught:
            table_ops.paste_block(table, 0, 0, [['x'], ['1', '2', '3', '4']])
        self.assertIn('4', str(caught.exception))
        self.assertEqual(table, make_table())

    def test_overwrite_add_columns(self):
        """允許加欄時自動在最後加欄，舊的列補空字串。"""
        table = make_table()
        block = [['a', 'b', 'c']]
        self.assertEqual(table_ops.count_overwrites(table, 0, 2, block), 1)
        result = table_ops.paste_block(table, 0, 2, block, add_columns=True)
        self.assertEqual(result, {'rows_added': 0, 'columns_added': 2, 'cells_changed': 3, 'cells_overwritten': 1})
        self.assertEqual(table['columns'], ['名稱', '數量', '備註', '新欄位', '新欄位2'])
        self.assertEqual(table['rows'], [
            ['波利卡片', '3', 'a', 'b', 'c'],
            ['瘋兔卡片', '1', '', '', ''],
            ['小雞卡片', '12', '商人身上', '', ''],
        ])

    def test_overwrite_add_columns_not_needed(self):
        """允許加欄但欄數夠用時不會多加欄。"""
        table = make_table()
        result = table_ops.paste_block(table, 0, 0, [['a', 'b', 'c']], add_columns=True)
        self.assertEqual(result['columns_added'], 0)
        self.assertEqual(table['columns'], ['名稱', '數量', '備註'])

    def test_added_column_names_avoid_existing_names(self):
        """自動加的欄名不會和既有的欄名重複。"""
        table = {'name': '已有新欄位', 'category': '未分類', 'columns': ['名稱', '新欄位'], 'rows': [['a', 'b']]}
        result = table_ops.paste_block(table, 0, 0, [['1', '2', '3', '4']], add_columns=True)
        self.assertEqual(result['columns_added'], 2)
        self.assertEqual(table['columns'], ['名稱', '新欄位', '新欄位2', '新欄位3'])
        self.assertEqual(table['rows'], [['1', '2', '3', '4']])

    def test_overwrite_start_column_beyond_table(self):
        """起點的欄已經超出表格：不允許加欄時算欄不足，允許時補到夠用。"""
        table = make_table()
        with self.assertRaises(ValueError) as caught:
            table_ops.paste_block(table, 0, 4, [['x']])
        self.assertIn('5', str(caught.exception))
        self.assertEqual(table, make_table())
        result = table_ops.paste_block(table, 0, 4, [['x']], add_columns=True)
        self.assertEqual(result, {'rows_added': 0, 'columns_added': 2, 'cells_changed': 1, 'cells_overwritten': 0})
        self.assertEqual(table['rows'][0], ['波利卡片', '3', '倉庫', '', 'x'])

    def test_overwrite_negative_position(self):
        """覆蓋的起點是負數時丟 IndexError，表格不變。"""
        for row, col in [(-1, 0), (0, -1)]:
            with self.subTest(f'{row},{col}'):
                table = make_table()
                with self.assertRaises(IndexError):
                    table_ops.paste_block(table, row, col, [['x']])
                with self.assertRaises(IndexError):
                    table_ops.count_overwrites(table, row, col, [['x']])
                self.assertEqual(table, make_table())

    def test_overwrite_requires_integer_position(self):
        """覆蓋的起點不是整數（例如 None）時丟 TypeError，表格不變。"""
        table = make_table()
        with self.assertRaises(TypeError):
            table_ops.paste_block(table, None, 0, [['x']])
        with self.assertRaises(TypeError):
            table_ops.paste_block(table, 0, '1', [['x']])
        self.assertEqual(table, make_table())

    def test_append_adds_rows_at_end(self):
        """append 一律加在最後、從第 0 欄開始，不管游標在哪裡（row、col 不使用）。"""
        block = [['新卡片', '7'], ['另一張', '9', 'x']]
        for row, col in [(0, 0), (1, 2), (None, None), (99, 99)]:
            with self.subTest(f'{row},{col}'):
                table = make_table()
                result = table_ops.paste_block(table, row, col, block, mode='append')
                self.assertEqual(result, {'rows_added': 2, 'columns_added': 0,
                                          'cells_changed': 5, 'cells_overwritten': 0})
                self.assertEqual(table['rows'][:3], make_table()['rows'])
                self.assertEqual(table['rows'][3], ['新卡片', '7', ''])
                self.assertEqual(table['rows'][4], ['另一張', '9', 'x'])
                self.assertEqual(table['columns'], ['名稱', '數量', '備註'])

    def test_append_column_shortage(self):
        """append 欄不足時：不允許加欄丟 ValueError（訊息含需要的欄數），允許時自動加欄。"""
        table = make_table()
        block = [['a', 'b', 'c', 'd']]
        with self.assertRaises(ValueError) as caught:
            table_ops.paste_block(table, 0, 0, block, mode='append')
        self.assertIn('4', str(caught.exception))
        self.assertEqual(table, make_table())
        result = table_ops.paste_block(table, 0, 0, block, mode='append', add_columns=True)
        self.assertEqual(result, {'rows_added': 1, 'columns_added': 1, 'cells_changed': 4, 'cells_overwritten': 0})
        self.assertEqual(table['columns'], ['名稱', '數量', '備註', '新欄位'])
        self.assertEqual(table['rows'][0], ['波利卡片', '3', '倉庫', ''])
        self.assertEqual(table['rows'][3], ['a', 'b', 'c', 'd'])

    def test_append_keeps_blank_rows(self):
        """append 的空白列也照樣加進去（保留貼上內容的列數），但不算有內容變動。"""
        table = make_table()
        result = table_ops.paste_block(table, None, None, [['', ''], ['x']], mode='append')
        self.assertEqual(result, {'rows_added': 2, 'columns_added': 0, 'cells_changed': 1, 'cells_overwritten': 0})
        self.assertEqual(table['rows'][3], ['', '', ''])
        self.assertEqual(table['rows'][4], ['x', '', ''])

    def test_append_into_empty_table(self):
        """沒有資料列的表格用 append 貼上（匯入 CSV 的情況）。"""
        table = {'name': '空', 'category': '未分類', 'columns': ['名稱', '數量'], 'rows': []}
        result = table_ops.paste_block(table, None, None, [['紅色藥水', '50'], ['蒼蠅翅膀', '20']], mode='append')
        self.assertEqual(result['rows_added'], 2)
        self.assertEqual(table['rows'], [['紅色藥水', '50'], ['蒼蠅翅膀', '20']])

    def test_empty_block_does_nothing(self):
        """沒有資料可貼時四個數字都是 0，表格不變。"""
        for mode in ['overwrite', 'append']:
            for block in [[], None, ()]:
                with self.subTest(f'{mode} {block!r}'):
                    table = make_table()
                    result = table_ops.paste_block(table, 0, 0, block, mode=mode)
                    self.assertEqual(result, {'rows_added': 0, 'columns_added': 0,
                                              'cells_changed': 0, 'cells_overwritten': 0})
                    self.assertEqual(table, make_table())

    def test_invalid_mode(self):
        """mode 不是 overwrite 或 append 時丟 ValueError，表格不變。"""
        table = make_table()
        with self.assertRaises(ValueError):
            table_ops.paste_block(table, 0, 0, [['x']], mode='insert')
        self.assertEqual(table, make_table())

    def test_block_must_not_be_plain_text(self):
        """直接把整段文字當 block 傳進來是寫錯了，丟 TypeError 而不是一個字貼一列。"""
        table = make_table()
        with self.assertRaises(TypeError):
            table_ops.paste_block(table, 0, 0, '波利\t3')
        with self.assertRaises(TypeError):
            table_ops.count_overwrites(table, 0, 0, '波利\t3')
        self.assertEqual(table, make_table())

    def test_block_values_become_strings_and_block_is_not_modified(self):
        """block 裡的 None 與數字會轉成字串；傳進來的 block 本身不會被改動。"""
        table = make_table()
        block = [[None, 7, 2.5], ('x', None)]
        before = copy.deepcopy(block)
        table_ops.paste_block(table, 0, 0, block)
        self.assertEqual(block, before)
        self.assertEqual(table['rows'][0], ['', '7', '2.5'])
        self.assertEqual(table['rows'][1], ['x', '', ''])
        table['rows'][0][0] = '改表格'
        self.assertEqual(block, before)

    def test_pasted_rows_are_independent_of_block(self):
        """貼進去的列和 block 沒有共用清單，之後改表格不會動到 block。"""
        table = make_table()
        block = [['a', 'b', 'c']]
        table_ops.paste_block(table, None, None, block, mode='append')
        table['rows'][3][0] = '改了'
        self.assertEqual(block, [['a', 'b', 'c']])

    def test_normalizes_ragged_table_first(self):
        """表格的列太短時先補齊再貼，不會出現索引錯誤。"""
        table = {'name': '亂', 'category': '未分類', 'columns': ['甲', '乙', '丙'], 'rows': [['1'], []]}
        result = table_ops.paste_block(table, 0, 1, [['x', 'y'], ['z']])
        self.assertEqual(result['cells_changed'], 3)
        self.assertEqual(table['rows'], [['1', 'x', 'y'], ['', 'z', '']])

    def test_result_keys(self):
        """回傳的 dict 剛好就是規格寫的四個鍵，值都是整數。"""
        result = table_ops.paste_block(make_table(), 0, 0, [['x']])
        self.assertEqual(sorted(result), ['cells_changed', 'cells_overwritten', 'columns_added', 'rows_added'])
        for value in result.values():
            self.assertIsInstance(value, int)

    def test_count_overwrites_cases(self):
        """count_overwrites 的各種情況，而且結果和實際貼上回報的 cells_overwritten 相同。"""
        cases = [
            ('貼上相同內容不算', 0, 0, [['波利卡片']], 0),
            ('蓋掉一格有內容的', 0, 0, [['x']], 1),
            ('目標是空白格不算', 1, 2, [['x']], 0),
            ('混合', 1, 1, [['5', '新備註'], ['12', '']], 2),
            ('整列都不同', 2, 0, [['a', 'b', 'c'], ['d', 'e', 'f']], 3),
            ('用空字串蓋掉既有內容要算', 0, 0, [['', '', '']], 3),
            ('超出現有列不算', 9, 0, [['a']], 0),
            ('空的 block', 0, 0, [], 0),
            ('block 是 None', 0, 0, None, 0),
            ('三列全部蓋掉', 0, 0, [['x', 'x', 'x']] * 3, 8),
        ]
        for label, row, col, block, expected in cases:
            with self.subTest(label):
                table = make_table()
                self.assertEqual(table_ops.count_overwrites(table, row, col, block), expected)
                self.assertEqual(table, make_table())
                result = table_ops.paste_block(table, row, col, block, add_columns=True)
                self.assertEqual(result['cells_overwritten'], expected)

    def test_count_overwrites_ignores_cells_beyond_columns(self):
        """比現有欄數寬的部分原本沒有資料，不計入，也不會因為欄不足而出錯。"""
        table = make_table()
        self.assertEqual(table_ops.count_overwrites(table, 0, 2, [['a', 'b', 'c']]), 1)
        self.assertEqual(table_ops.count_overwrites(table, 0, 5, [['a']]), 0)
        self.assertEqual(table, make_table())

    def test_count_overwrites_reads_ragged_table_safely(self):
        """列太短或含有 None 的舊資料也能計算，而且不會改動表格。"""
        table = {'name': '亂', 'category': '未分類', 'columns': ['甲', '乙', '丙'], 'rows': [['1'], [None, 2]]}
        before = copy.deepcopy(table)
        self.assertEqual(table_ops.count_overwrites(table, 0, 0, [['x', 'x', 'x'], ['x', 'x', 'x']]), 2)
        self.assertEqual(table, before)

    def test_excel_text_to_table(self):
        """整個流程：Excel 的剪貼簿文字 → parse_clipboard → 覆蓋貼上。"""
        table = make_table()
        text = '惡魔波利卡片\t2\t"放在\n第二倉庫"\r\n天使波利卡片\t1\t\r\n'
        block = table_ops.parse_clipboard(text)
        self.assertEqual(table_ops.count_overwrites(table, 2, 0, block), 3)
        result = table_ops.paste_block(table, 2, 0, block)
        self.assertEqual(result, {'rows_added': 1, 'columns_added': 0, 'cells_changed': 5, 'cells_overwritten': 3})
        self.assertEqual(table['rows'][2], ['惡魔波利卡片', '2', '放在\n第二倉庫'])
        self.assertEqual(table['rows'][3], ['天使波利卡片', '1', ''])


class CsvTests(unittest.TestCase):
    """to_csv_text 與 rows_from_csv_text。"""

    def make_csv_table(self):
        """建立一張含逗號、雙引號、換行與中文的假表格。"""
        return {
            'name': 'CSV 測試',
            'category': '未分類',
            'columns': ['名稱', '說明, 含逗號', '引號"欄'],
            'rows': [
                ['波利', '掉落: 蘋果, 果凍', '他說 "你好"'],
                ['多行', '第一行\n第二行', ''],
                ['', '', ''],
                ['  前後空白  ', ',', '"'],
                ['中文，全形逗號', '=1+1', "單引號'"],
                ['"整格包住"', '結尾換行\n', '\n開頭換行'],
            ],
        }

    def test_simple_output(self):
        """一般內容：第一列是欄名，接著是資料；沒有 BOM，也沒有 CR。"""
        text = table_ops.to_csv_text(make_table())
        self.assertEqual(text, '名稱,數量,備註\n波利卡片,3,倉庫\n瘋兔卡片,1,\n小雞卡片,12,商人身上\n')
        self.assertFalse(text.startswith('﻿'))
        self.assertNotIn('\r', text)

    def test_special_characters_are_quoted(self):
        """含逗號、雙引號或換行的儲存格會加雙引號，裡面的雙引號寫兩次。"""
        table = {'name': '測試', 'category': '未分類', 'columns': ['甲', '乙'],
                 'rows': [['a,b', '他說 "好"'], ['第一行\n第二行', '普通']]}
        text = table_ops.to_csv_text(table)
        self.assertEqual(text, '甲,乙\n"a,b","他說 ""好"""\n"第一行\n第二行",普通\n')

    def test_round_trip(self):
        """匯出再匯入：欄名與每一格（逗號、雙引號、換行、中文、空白）都完全相同。"""
        table = self.make_csv_table()
        before = copy.deepcopy(table)
        text = table_ops.to_csv_text(table)
        self.assertEqual(table, before)
        rows = table_ops.rows_from_csv_text(text)
        self.assertEqual(rows[0], table['columns'])
        self.assertEqual(rows[1:], table['rows'])

    def test_round_trip_single_column_with_empty_cells(self):
        """只有一欄而且有空白儲存格時，往返後列數不會變少。"""
        table = {'name': '單欄', 'category': '未分類', 'columns': ['甲'], 'rows': [['a'], [''], ['b'], ['']]}
        rows = table_ops.rows_from_csv_text(table_ops.to_csv_text(table))
        self.assertEqual(rows, [['甲'], ['a'], [''], ['b'], ['']])

    def test_cell_with_carriage_return_keeps_row_structure(self):
        """儲存格裡萬一有 CR：匯出再匯入後列數與格數不變，格內的換行統一成 LF。"""
        table = {'name': 'CR', 'category': '未分類', 'columns': ['甲', '乙'],
                 'rows': [['上\r下', '1'], ['左\r\n右', '2']]}
        text = table_ops.to_csv_text(table)
        rows = table_ops.rows_from_csv_text(text)
        self.assertEqual(rows, [['甲', '乙'], ['上\n下', '1'], ['左\n右', '2']])
        self.assertEqual(table['rows'], [['上\r下', '1'], ['左\r\n右', '2']])

    def test_round_trip_into_new_table(self):
        """匯出後匯入到另一張空表（略過欄名、加在最後），兩張表的資料相同。"""
        source = self.make_csv_table()
        text = table_ops.to_csv_text(source)
        target = {'name': '匯入目標', 'category': '未分類', 'columns': list(source['columns']), 'rows': []}
        rows = table_ops.rows_from_csv_text(text, header=target['columns'])
        result = table_ops.paste_block(target, None, None, rows, mode='append')
        self.assertEqual(result['rows_added'], len(source['rows']))
        self.assertEqual(target['rows'], source['rows'])

    def test_round_trip_through_real_files(self):
        """實際寫成檔案再讀回來（utf-8-sig；有沒有指定 newline='' 都要正確）。只用暫存資料夾。"""
        table = self.make_csv_table()
        text = table_ops.to_csv_text(table)
        expected = [table['columns']] + table['rows']
        with tempfile.TemporaryDirectory() as folder:
            exact = Path(folder) / '指定newline.csv'
            with open(exact, 'w', encoding='utf-8-sig', newline='') as handle:
                handle.write(text)
            self.assertNotIn(b'\r\r\n', exact.read_bytes())
            with open(exact, 'r', encoding='utf-8-sig', newline='') as handle:
                self.assertEqual(table_ops.rows_from_csv_text(handle.read()), expected)

            translated = Path(folder) / '預設newline.csv'
            with open(translated, 'w', encoding='utf-8-sig') as handle:
                handle.write(text)
            self.assertNotIn(b'\r\r\n', translated.read_bytes())
            with open(translated, 'r', encoding='utf-8-sig') as handle:
                self.assertEqual(table_ops.rows_from_csv_text(handle.read()), expected)
            with open(translated, 'r', encoding='utf-8-sig', newline='') as handle:
                self.assertEqual(table_ops.rows_from_csv_text(handle.read()), expected)
            with open(translated, 'r', encoding='utf-8', newline='') as handle:
                self.assertEqual(table_ops.rows_from_csv_text(handle.read()), expected)

    def test_import_cases(self):
        """匯入各種寫法的 CSV 文字。"""
        cases = [
            ('空字串', '', []),
            ('None', None, []),
            ('Excel 存的檔（CRLF）', '名稱,數量\r\n波利,3\r\n', [['名稱', '數量'], ['波利', '3']]),
            ('結尾沒有換行', '名稱,數量\n波利,3', [['名稱', '數量'], ['波利', '3']]),
            ('開頭有 BOM', '﻿名稱,數量\n波利,3\n', [['名稱', '數量'], ['波利', '3']]),
            ('格內換行（CRLF）統一成 LF', '甲\r\n"多行\r\n內容",5\r\n', [['甲'], ['多行\n內容', '5']]),
            ('完全空白的行略過', 'a,b\n\nc,d\n\n', [['a', 'b'], ['c', 'd']]),
            ('重複的 CR 不會變成空白列', 'a,b\r\r\nc,d\r\r\n', [['a', 'b'], ['c', 'd']]),
            ('只有 CR 的換行', 'a,b\rc,d\r', [['a', 'b'], ['c', 'd']]),
            ('引號裡的逗號與雙引號', '"a,b","他說 ""好"""\n', [['a,b', '他說 "好"']]),
            ('空的引號格是一列空白', '""\n', [['']]),
            ('只有逗號是兩格空白', ',\n', [['', '']]),
            ('各列格數不同', 'a,b,c\nd\n', [['a', 'b', 'c'], ['d']]),
            ('前後空白要保留', ' a , b \n', [[' a ', ' b ']]),
            ('中文與全形逗號', '道具，說明,數量\n神之金屬,１０\n', [['道具，說明', '數量'], ['神之金屬', '１０']]),
        ]
        for label, text, expected in cases:
            with self.subTest(label):
                self.assertEqual(table_ops.rows_from_csv_text(text), expected)

    def test_header_option(self):
        """有給 header 而且第一列和它相同（不計前後空白）才略過第一列，否則全部保留。"""
        text = '名稱, 數量 ,備註\n波利,3,倉庫\n'
        full = [['名稱', ' 數量 ', '備註'], ['波利', '3', '倉庫']]
        self.assertEqual(table_ops.rows_from_csv_text(text), full)
        self.assertEqual(table_ops.rows_from_csv_text(text, header=None), full)
        self.assertEqual(table_ops.rows_from_csv_text(text, header=['名稱', '數量', '備註']), full[1:])
        self.assertEqual(table_ops.rows_from_csv_text(text, header=['名稱', '數量']), full)
        self.assertEqual(table_ops.rows_from_csv_text(text, header=['道具', '數量', '備註']), full)
        self.assertEqual(table_ops.rows_from_csv_text('', header=['名稱']), [])

    def test_import_does_not_touch_any_table(self):
        """匯入只回傳二維清單：每格是字串、每列是 list，而且不需要也不會改動表格。"""
        table = make_table()
        rows = table_ops.rows_from_csv_text(table_ops.to_csv_text(table))
        self.assertEqual(table, make_table())
        for row in rows:
            self.assertIsInstance(row, list)
            for cell in row:
                self.assertIsInstance(cell, str)
        rows[1][0] = '改回傳值'
        self.assertEqual(table, make_table())

    def test_export_ragged_table_without_modifying_it(self):
        """列太短、太長或含 None 的舊資料：匯出時補齊或截短，原本的表格不動。"""
        table = {'name': '亂', 'category': '未分類', 'columns': ['甲', '乙'], 'rows': [['1'], ['1', '2', '3'], [None, 5]]}
        before = copy.deepcopy(table)
        self.assertEqual(table_ops.to_csv_text(table), '甲,乙\n1,\n1,2\n,5\n')
        self.assertEqual(table, before)

    def test_export_table_without_rows(self):
        """沒有資料列的表格只輸出欄名那一列。"""
        table = {'name': '空', 'category': '未分類', 'columns': ['名稱', '數量'], 'rows': []}
        self.assertEqual(table_ops.to_csv_text(table), '名稱,數量\n')

    def test_unparsable_csv_raises_value_error(self):
        """CSV 模組回報無法解析時，轉成帶中文訊息的 ValueError。"""
        with mock.patch.object(table_ops.csv, 'reader', side_effect=csv.Error('boom')):
            with self.assertRaises(ValueError) as caught:
                table_ops.rows_from_csv_text('a,b\n')
        self.assertTrue(CJK.search(str(caught.exception)))


class StateTests(unittest.TestCase):
    """copy_state 與 restore_state（復原用）。"""

    def test_copy_state_content(self):
        """複本裡有欄名與所有列，內容和表格相同；不含名稱與分類。"""
        table = make_table()
        state = table_ops.copy_state(table)
        self.assertEqual(state, {'columns': table['columns'], 'rows': table['rows']})
        self.assertEqual(table, make_table())

    def test_copy_state_is_deep(self):
        """複本是深層複製：欄名清單、列清單、每一列都是新的物件。"""
        table = make_table()
        state = table_ops.copy_state(table)
        self.assertIsNot(state['columns'], table['columns'])
        self.assertIsNot(state['rows'], table['rows'])
        for copied, original in zip(state['rows'], table['rows']):
            self.assertIsNot(copied, original)

    def test_changing_table_does_not_change_state(self):
        """複製之後不管怎麼改表格（改格子、加欄、刪列、改欄名），複本都不變。"""
        table = make_table()
        state = table_ops.copy_state(table)
        expected = copy.deepcopy(state)
        table['rows'][0][0] = '直接改'
        table_ops.set_cell(table, 1, 1, '99')
        table_ops.add_column(table, '價格', 0)
        table_ops.rename_column(table, 1, '卡片')
        table_ops.delete_rows(table, [2])
        table_ops.insert_rows(table, 0, 2)
        table_ops.paste_block(table, 0, 0, [['x', 'y', 'z', 'w', 'v']], add_columns=True)
        table['columns'].append('手動加的')
        self.assertEqual(state, expected)

    def test_changing_state_does_not_change_table(self):
        """反過來改複本，表格也不受影響。"""
        table = make_table()
        state = table_ops.copy_state(table)
        state['rows'][0][0] = '改複本'
        state['columns'].append('多的')
        del state['rows'][1]
        self.assertEqual(table, make_table())

    def test_copy_state_deep_copies_nested_values(self):
        """舊資料的儲存格萬一是清單這類可變的東西，複本裡也是另一份。"""
        table = {'name': '怪資料', 'category': '未分類', 'columns': ['甲'], 'rows': [[['內層']]]}
        state = table_ops.copy_state(table)
        table['rows'][0][0].append('後來加的')
        self.assertEqual(state['rows'], [[['內層']]])

    def test_copy_state_of_incomplete_table(self):
        """缺鍵的表格也能複製，缺的部分當成空清單，表格本身不會被補鍵。"""
        table = {'name': '缺鍵'}
        self.assertEqual(table_ops.copy_state(table), {'columns': [], 'rows': []})
        self.assertEqual(table, {'name': '缺鍵'})

    def test_restore_after_each_operation(self):
        """每一種會改資料的操作之後都可以還原成操作前的樣子。"""
        operations = [
            ('改一格', lambda table: table_ops.set_cell(table, 0, 0, '改了')),
            ('補列寫入', lambda table: table_ops.set_cell(table, 8, 1, '很後面')),
            ('加欄', lambda table: table_ops.add_column(table, '價格', 1)),
            ('改欄名', lambda table: table_ops.rename_column(table, 2, '說明')),
            ('刪欄', lambda table: table_ops.delete_columns(table, [0, 2])),
            ('搬欄', lambda table: table_ops.move_column(table, 0, 2)),
            ('插入列', lambda table: table_ops.insert_rows(table, 1, 3)),
            ('刪列', lambda table: table_ops.delete_rows(table, [0, 2])),
            ('覆蓋貼上並加欄', lambda table: table_ops.paste_block(
                table, 1, 1, [['a', 'b', 'c'], ['d', 'e', 'f'], ['g', 'h', 'i']], add_columns=True)),
            ('貼上為新列', lambda table: table_ops.paste_block(table, None, None, [['新', '1', '']], mode='append')),
        ]
        for label, operation in operations:
            with self.subTest(label):
                table = make_table()
                state = table_ops.copy_state(table)
                operation(table)
                self.assertNotEqual(table, make_table())
                self.assertIs(table_ops.restore_state(table, state), True)
                self.assertEqual(table, make_table())
                for row in table['rows']:
                    self.assertEqual(len(row), len(table['columns']))

    def test_restore_returns_false_when_nothing_changed(self):
        """表格和複本本來就一樣時回傳 False。"""
        table = make_table()
        state = table_ops.copy_state(table)
        self.assertIs(table_ops.restore_state(table, state), False)
        self.assertEqual(table, make_table())

    def test_state_can_be_reused_after_restore(self):
        """還原時會再複製一次：還原後改表格不會動到複本，同一份複本可以再還原一次。"""
        table = make_table()
        state = table_ops.copy_state(table)
        table_ops.delete_rows(table, [0, 1, 2])
        table_ops.restore_state(table, state)
        table['rows'][0][0] = '還原後又改'
        table['columns'][0] = '又改欄名'
        table_ops.add_column(table, '多的')
        self.assertEqual(state, {'columns': make_table()['columns'], 'rows': make_table()['rows']})
        self.assertIs(table_ops.restore_state(table, state), True)
        self.assertEqual(table, make_table())

    def test_restore_keeps_name_category_and_extra_keys(self):
        """還原只動欄名與列：名稱、分類與其他鍵維持現在的值。"""
        table = make_table()
        state = table_ops.copy_state(table)
        table['name'] = '改名後'
        table['category'] = '新分類'
        table['其他'] = 1
        table_ops.delete_rows(table, [0])
        table_ops.restore_state(table, state)
        self.assertEqual(table['name'], '改名後')
        self.assertEqual(table['category'], '新分類')
        self.assertEqual(table['其他'], 1)
        self.assertEqual(table['rows'], make_table()['rows'])

    def test_restore_keeps_list_objects(self):
        """還原是就地替換：table['columns'] 與 table['rows'] 仍然是原本那兩個清單物件。"""
        table = make_table()
        columns_object = table['columns']
        rows_object = table['rows']
        state = table_ops.copy_state(table)
        table_ops.delete_rows(table, [1])
        table_ops.restore_state(table, state)
        self.assertIs(table['columns'], columns_object)
        self.assertIs(table['rows'], rows_object)
        self.assertEqual(table, make_table())

    def test_undo_stack(self):
        """模擬編輯器的復原堆疊：連做三步，再一步一步退回去。"""
        table = make_table()
        stack = []
        stack.append(table_ops.copy_state(table))
        table_ops.add_column(table, '價格')
        after_first = copy.deepcopy(table)
        stack.append(table_ops.copy_state(table))
        table_ops.delete_rows(table, [0, 2])
        after_second = copy.deepcopy(table)
        stack.append(table_ops.copy_state(table))
        table_ops.paste_block(table, 0, 0, [['x', 'y', 'z', 'w']])
        table_ops.restore_state(table, stack.pop())
        self.assertEqual(table, after_second)
        table_ops.restore_state(table, stack.pop())
        self.assertEqual(table, after_first)
        table_ops.restore_state(table, stack.pop())
        self.assertEqual(table, make_table())

    def test_restore_rejects_bad_state(self):
        """復原資料的格式不對時丟 ValueError，表格不變。"""
        for state in [None, [], 'x', {}, {'columns': ['甲']}, {'rows': []}, {'columns': '甲', 'rows': []},
                      {'columns': ['甲'], 'rows': None}]:
            with self.subTest(repr(state)):
                table = make_table()
                with self.assertRaises(ValueError):
                    table_ops.restore_state(table, state)
                self.assertEqual(table, make_table())


class ModuleTests(unittest.TestCase):
    """模組本身的要求：介面齊全、純函式、每個函式都有中文說明、檔案格式。"""

    @classmethod
    def setUpClass(cls):
        """讀進 table_ops.py 與本測試檔的原始碼（只讀程式碼，不碰 data）。"""
        cls.module_path = PROJECT / 'table_ops.py'
        cls.test_path = Path(__file__).resolve()
        cls.module_bytes = cls.module_path.read_bytes()
        cls.test_bytes = cls.test_path.read_bytes()
        cls.module_tree = ast.parse(cls.module_bytes.decode('utf-8'))
        cls.test_tree = ast.parse(cls.test_bytes.decode('utf-8'))

    def test_spec_functions_exist(self):
        """規格 7.1 列出的每一個函式都存在而且可以呼叫。"""
        for name in SPEC_FUNCTIONS:
            with self.subTest(name):
                self.assertTrue(callable(getattr(table_ops, name, None)), name)
                self.assertIn(name, table_ops.__all__)

    def test_only_standard_library_imports(self):
        """只匯入標準函式庫裡不碰畫面、不碰檔案的模組；不可以匯入 tkinter。"""
        imported = set()
        for node in ast.walk(self.module_tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                imported.add((node.module or '').split('.')[0])
        self.assertNotIn('tkinter', imported)
        self.assertLessEqual(imported, {'copy', 'csv', 'io', 'operator', 're'})

    def test_no_file_access_or_printing(self):
        """純函式：程式碼裡沒有開檔（open）也沒有輸出（print）。"""
        called = set()
        for node in ast.walk(self.module_tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                called.add(node.func.id)
        self.assertNotIn('open', called)
        self.assertNotIn('print', called)

    def test_every_function_has_chinese_docstring(self):
        """專案規則：table_ops.py 與本測試檔的每個函式、方法都要有中文說明。"""
        for label, tree in [('table_ops.py', self.module_tree), ('test_table_ops.py', self.test_tree)]:
            for node in ast.walk(tree):
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                with self.subTest(f'{label}:{node.name}'):
                    docstring = ast.get_docstring(node) or ''
                    self.assertTrue(CJK.search(docstring), f'{label} 的 {node.name} 沒有中文說明')

    def test_files_are_utf8_with_lf_line_endings(self):
        """兩個檔案都是 UTF-8、LF 換行（沒有 CR），沒有 BOM。"""
        for label, data in [('table_ops.py', self.module_bytes), ('test_table_ops.py', self.test_bytes)]:
            with self.subTest(label):
                data.decode('utf-8')
                self.assertNotIn(b'\r', data)
                self.assertFalse(data.startswith(b'\xef\xbb\xbf'))


if __name__ == '__main__':
    unittest.main()
