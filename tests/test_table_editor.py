# -*- coding: utf-8 -*-
"""表格編輯器（table_editor.py，規格第 9 節）的測試。

全部在隱藏的視窗上執行：主視窗與編輯器視窗一建立就隱藏，對話框換成假的，剪貼簿一律不碰
（讀寫剪貼簿的方法換成假的，真的碰到 Tk 的剪貼簿函式就讓測試失敗），不等待任何人操作。
前半用只提供必要功能的假 App，直接呼叫每一個操作方法；後半用真正的 App 與暫存資料夾裡的
假資料，檢查從主視窗開啟、登記、刪除、改名、搜尋與存檔的整合行為。
"""
import sys
from pathlib import Path
import ast
import copy
import tkinter as tk
import types
import unittest
from tkinter import ttk
from unittest import mock

# 不論用哪一種方式執行測試，都找得到同資料夾的 ro_support。
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ro_support import (TkCase, HiddenToplevel, FakeEditor, PROJECT, by_row, descendants, press,
                        set_text, shown_messages, widgets_of)
from test_app_edits import sample_data
import ro_notes
import table_editor
import table_ops

SOURCE = PROJECT / 'table_editor.py'
COLUMNS = ['名稱', '數量', '備註']
ROWS = [['鐵礦', '10', ''], ['鋼鐵', '3', '稀有'], ['木材', '', '']]
TOOLBAR_LABELS = ['新增列', '新增多列…', '插入列', '刪除選取列', '新增欄', '重新命名欄', '刪除欄',
                  '欄左移', '欄右移', '復原', '貼上為新列', '匯入 CSV', '匯出 CSV']
SHIFT = table_editor.SHIFT_MASK


def has_chinese(text):
    """判斷一段文字裡有沒有中文字。"""
    return any('一' <= char <= '鿿' for char in text or '')


def event(**fields):
    """做一個假的滑鼠或鍵盤事件（只有測試需要的欄位）。"""
    values = {'x': 0, 'y': 0, 'x_root': 0, 'y_root': 0, 'state': 0, 'keysym': '', 'width': 0, 'height': 0}
    values.update(fields)
    return types.SimpleNamespace(**values)


def forbidden_clipboard(*args, **options):
    """測試不可以碰使用者的剪貼簿：Tk 的剪貼簿函式一被呼叫就讓測試失敗。"""
    raise AssertionError('測試不可以讀寫真正的剪貼簿')


class SilentToplevel(HiddenToplevel):
    """比 HiddenToplevel 更安靜的子視窗：連「拉到最前面」都不做，只記下被要求了幾次。"""

    def __init__(self, *args, **options):
        """建立後立刻隱藏（由 HiddenToplevel 負責），並把計數歸零。"""
        super().__init__(*args, **options)
        self.raised = 0

    def lift(self, aboveThis=None):
        """不真的把視窗拉到前面，只記一次。"""
        self.raised += 1

    tkraise = lift


class FakeApp:
    """只提供表格編輯器需要的東西的假 App：記下存檔、備份、匯出與重新整理被呼叫的情況。"""

    def __init__(self, root):
        """root 是隱藏的視窗（當成主視窗）。save_result 可以改成 False 來模擬存檔失敗。"""
        self.root = root
        self.registered = []
        self.saves = 0
        self.save_result = True
        self.unsaved = False
        self.backups = []
        self.exports = []
        self.export_result = True
        self.notes_refreshed = 0
        self.search_refreshed = 0
        # 依發生順序記下「備份」與「存檔」，用來檢查備份是不是在存檔之前。
        self.events = []

    def save(self):
        """假的存檔：記一次，回傳事先設定的結果。"""
        self.saves += 1
        self.events.append('save')
        self.unsaved = not self.save_result
        return self.save_result

    def backup_before(self, tag):
        """假的操作前備份：記下標籤。"""
        self.backups.append(tag)
        self.events.append('backup:' + tag)
        return True

    def register_table_editor(self, editor):
        """記下登記的編輯器。"""
        self.registered.append(editor)

    def unregister_table_editor(self, editor):
        """取消登記；沒有登記過也不會出錯。"""
        if editor in self.registered:
            self.registered.remove(editor)

    def export_table_to(self, table, path, parent=None):
        """假的匯出：記下參數，回傳事先設定的結果。"""
        self.exports.append((table, path, parent))
        return self.export_result

    def refresh_notes(self):
        """記下筆記頁清單被要求重新整理一次。"""
        self.notes_refreshed += 1

    def refresh_search(self):
        """記下全域搜尋被要求重新整理一次。"""
        self.search_refreshed += 1


class QuietCase(TkCase):
    """共用的保險：編輯器視窗一律隱藏而且不會被拉到前面；真的碰到剪貼簿就讓測試失敗。"""

    def setUp(self):
        """在 TkCase 的保險之上，再換掉子視窗類別、剪貼簿函式與整數輸入框。"""
        super().setUp()
        self.int_answers = []
        self.int_calls = []
        self.clipboard = ''
        self.copied = []
        replacements = [
            (tk, 'Toplevel', SilentToplevel),
            (tk.Misc, 'clipboard_get', forbidden_clipboard),
            (tk.Misc, 'clipboard_clear', forbidden_clipboard),
            (tk.Misc, 'clipboard_append', forbidden_clipboard),
            (table_editor.simpledialog, 'askinteger', self.fake_askinteger),
        ]
        for owner, name, stub in replacements:
            patcher = mock.patch.object(owner, name, stub)
            patcher.start()
            self.addCleanup(patcher.stop)

    def fake_askinteger(self, title=None, prompt=None, **options):
        """假的整數輸入框：記下參數，照 int_answers 的順序回答，用完了就當成按取消。"""
        self.int_calls.append((title, prompt, options))
        if self.int_answers:
            return self.int_answers.pop(0)
        return None

    def quiet(self, editor):
        """把編輯器讀寫剪貼簿的方法換成假的，並在測試結束時銷毀它的視窗；回傳編輯器。"""
        editor.get_clipboard = lambda: self.clipboard
        editor.set_clipboard = self.copied.append
        self.addCleanup(self.destroy_window, editor.window)
        return editor

    def fixed_bbox(self, editor):
        """讓編輯器不必靠畫面座標就能開啟編輯框（儲存格的位置固定回傳一個方框）。"""
        editor.cell_bbox = lambda row, col: (0, 0, 120, 24)

    def type_text(self, editor, text):
        """把編輯框裡的文字換成 text（就像使用者打字一樣）。"""
        entry = editor.edit_entry()
        self.assertIsNotNone(entry, '編輯框沒有開著')
        entry.delete(0, 'end')
        entry.insert(0, text)

    def shown(self, editor, row):
        """回傳格線上某一列顯示的文字清單。"""
        return [str(value) for value in editor.tree.item(str(row), 'values')]

    def headings(self, editor):
        """回傳格線各欄的標題文字（去掉目前欄的記號）。"""
        texts = []
        for column in editor.tree['columns']:
            text = str(editor.tree.heading(column, 'text'))
            if text.startswith(table_editor.CURRENT_MARK):
                text = text[len(table_editor.CURRENT_MARK):]
            texts.append(text)
        return texts


class EditorCase(QuietCase):
    """用假 App 開一張三欄三列的表格，直接呼叫編輯器的操作方法。"""

    def setUp(self):
        """建立假 App、表格與編輯器。"""
        super().setUp()
        self.app = FakeApp(self.make_window())
        self.table = self.make_table()
        self.editor = self.open(self.table)

    def make_table(self, columns=None, rows=None):
        """做一張測試用的表格（預設三欄三列）。"""
        return {'name': '素材表', 'category': '攻略',
                'columns': list(COLUMNS if columns is None else columns),
                'rows': copy.deepcopy(ROWS if rows is None else rows)}

    def open(self, table):
        """用假 App 開啟一張表格的編輯器。"""
        return self.quiet(table_editor.TableEditor(self.app, table))

    def state(self):
        """回傳表格目前的欄名與所有列（複本）。"""
        return copy.deepcopy((self.table['columns'], self.table['rows']))

    def assert_untouched(self):
        """確認表格還是一開始的樣子，而且沒有存檔、沒有備份、沒有復原紀錄。"""
        self.assertEqual(self.table['columns'], COLUMNS)
        self.assertEqual(self.table['rows'], ROWS)
        self.assertEqual(self.app.saves, 0)
        self.assertEqual(self.app.backups, [])
        self.assertEqual(self.editor.undo_stack, [])


# ---------------------------------------------------------------------------
# 不需要視窗的小工具
# ---------------------------------------------------------------------------

class HelperTest(unittest.TestCase):
    """模組裡的小函式。"""

    def test_column_ids_never_use_the_column_name(self):
        """欄位代號是 c0、c1…，和欄名無關（D-09）。"""
        self.assertEqual([table_editor.column_id(i) for i in (0, 1, 11)], ['c0', 'c1', 'c11'])

    def test_clamp(self):
        """clamp 把數字收進範圍；上限比下限小時回傳下限。"""
        self.assertEqual(table_editor.clamp(5, 0, 3), 3)
        self.assertEqual(table_editor.clamp(-2, 0, 3), 0)
        self.assertEqual(table_editor.clamp(2, 0, 3), 2)
        self.assertEqual(table_editor.clamp(4, 0, -1), 0)

    def test_display_text_marks_line_breaks_only(self):
        """格線上的換行顯示成記號，其他內容原樣；None 變空字串、數字轉文字。"""
        mark = table_editor.NEWLINE_MARK
        self.assertEqual(table_editor.display_text('一般文字 007'), '一般文字 007')
        self.assertEqual(table_editor.display_text('a\nb\r\nc\rd'), 'a' + mark + 'b' + mark + 'c' + mark + 'd')
        self.assertEqual(table_editor.display_text(None), '')
        self.assertEqual(table_editor.display_text(12), '12')

    def test_default_column_width_is_bounded(self):
        """預設欄寬隨欄名變長，但有上下限（很長的欄名不會把欄撐到看不完）。"""
        narrow = table_editor.default_column_width('a')
        wide = table_editor.default_column_width('很長很長的欄位名稱')
        huge = table_editor.default_column_width('字' * 500)
        self.assertEqual(narrow, table_editor.NARROWEST_DEFAULT_WIDTH)
        self.assertGreater(wide, narrow)
        self.assertEqual(huge, table_editor.WIDEST_DEFAULT_WIDTH)
        self.assertGreater(table_editor.default_column_width('中文'), table_editor.default_column_width('ab') - 1)

    def test_short_name(self):
        """太長的欄名會被截短並加上「…」，換行換成空白。"""
        self.assertEqual(table_editor.short_name('數量'), '數量')
        self.assertEqual(table_editor.short_name('a\nb'), 'a b')
        long = table_editor.short_name('字' * 100)
        self.assertEqual(len(long), table_editor.SHORT_NAME_LIMIT + 1)
        self.assertTrue(long.endswith('…'))

    def test_shift_held(self):
        """有按 Shift 的事件才算；沒有事件或狀態不是數字時當成沒有。"""
        self.assertTrue(table_editor.shift_held(event(state=SHIFT)))
        self.assertTrue(table_editor.shift_held(event(state=SHIFT | 0x4)))
        self.assertFalse(table_editor.shift_held(event(state=0x4)))
        self.assertFalse(table_editor.shift_held(None))
        self.assertFalse(table_editor.shift_held(event(state='??')))

    def test_call_if_present(self):
        """有那個方法才呼叫，沒有就略過。"""
        target = types.SimpleNamespace(done=mock.Mock(), value=3)
        table_editor.call_if_present(target, 'done')
        table_editor.call_if_present(target, 'missing')
        table_editor.call_if_present(target, 'value')
        target.done.assert_called_once_with()


class ReadTextFileTest(unittest.TestCase):
    """匯入用的讀檔函式（只用暫存資料夾）。"""

    def setUp(self):
        """建立暫存資料夾。"""
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)

    def write(self, name, data):
        """在暫存資料夾寫一個檔案，回傳路徑。"""
        path = self.base / name
        path.write_bytes(data)
        return path

    def test_utf8_with_and_without_bom(self):
        """UTF-8 有沒有 BOM 都讀得出來，而且 BOM 不會留在內容裡。"""
        text = '名稱,數量\n銅礦,5\n'
        self.assertEqual(table_editor.read_text_file(self.write('a.csv', text.encode('utf-8'))), text)
        self.assertEqual(table_editor.read_text_file(self.write('b.csv', text.encode('utf-8-sig'))), text)

    def test_big5_and_utf16(self):
        """Excel 常見的 Big5 與 UTF-16 也讀得出來。"""
        text = '名稱,數量\n銅礦,5\n'
        self.assertEqual(table_editor.read_text_file(self.write('c.csv', text.encode('cp950'))), text)
        self.assertEqual(table_editor.read_text_file(self.write('d.csv', text.encode('utf-16'))), text)

    def test_unknown_encoding_and_oversized_files_are_refused(self):
        """認不出編碼或檔案太大時丟 ValueError（訊息是中文）；檔案不存在丟 OSError。"""
        with self.assertRaises(ValueError) as caught:
            table_editor.read_text_file(self.write('e.csv', b'\x81'))
        self.assertTrue(has_chinese(str(caught.exception)))
        big = self.write('f.csv', b'a,b\n' * 10)
        with mock.patch.object(table_editor, 'IMPORT_MAX_BYTES', 8):
            with self.assertRaises(ValueError) as caught:
                table_editor.read_text_file(big)
        self.assertIn('太大', str(caught.exception))
        with self.assertRaises(OSError):
            table_editor.read_text_file(self.base / 'missing.csv')


# ---------------------------------------------------------------------------
# 開啟與畫面
# ---------------------------------------------------------------------------

class OpenTest(EditorCase):
    """開啟編輯器：視窗、登記、格線、捲軸、工具列與狀態列。"""

    def test_window_title_and_registration(self):
        """視窗標題是表格名稱；建立時向 App 登記；開啟不會存檔、不跳任何對話框；視窗是隱藏的。"""
        self.assertEqual(self.editor.window.title(), '表格：素材表')
        self.assertEqual(self.app.registered, [self.editor])
        self.assertIs(self.editor.table, self.table)
        self.assertIsInstance(self.editor.window, SilentToplevel)
        self.assertEqual(self.editor.window.state(), 'withdrawn')
        self.assertFalse(self.editor.closed)
        self.assertEqual(self.app.saves, 0)
        self.assertEqual(self.dialogs.calls, [])

    def test_grid_uses_ids_for_columns_and_names_only_as_titles(self):
        """格線的欄位代號是 c0、c1…，欄名只當標題文字（D-09）；只顯示標題列、可以多選。"""
        tree = self.editor.tree
        self.assertEqual(list(tree['columns']), ['c0', 'c1', 'c2'])
        self.assertEqual(self.headings(self.editor), COLUMNS)
        self.assertEqual([str(part) for part in tree.cget('show')], ['headings'])
        self.assertEqual(str(tree.cget('selectmode')), 'extended')
        self.assertEqual(list(tree.get_children()), ['0', '1', '2'])
        self.assertEqual([self.shown(self.editor, row) for row in range(3)], ROWS)

    def test_both_scrollbars_are_laid_out_with_grid(self):
        """垂直與水平捲軸都在，和格線一起用 grid 排版，只有格線那一格會伸縮（捲軸不會被擠出去，D-12）。"""
        editor = self.editor
        for widget in (editor.tree, editor.yscroll, editor.xscroll):
            self.assertEqual(widget.winfo_manager(), 'grid')
        tree_cell = editor.tree.grid_info()
        self.assertEqual((int(tree_cell['row']), int(tree_cell['column'])), (0, 0))
        self.assertEqual(set(tree_cell['sticky']), set('nsew'))
        vertical = editor.yscroll.grid_info()
        self.assertEqual((int(vertical['row']), int(vertical['column'])), (0, 1))
        self.assertEqual(set(vertical['sticky']), set('ns'))
        horizontal = editor.xscroll.grid_info()
        self.assertEqual((int(horizontal['row']), int(horizontal['column'])), (1, 0))
        self.assertEqual(set(horizontal['sticky']), set('ew'))
        self.assertEqual(str(editor.yscroll.cget('orient')), 'vertical')
        self.assertEqual(str(editor.xscroll.cget('orient')), 'horizontal')
        self.assertEqual(editor.body.grid_rowconfigure(0)['weight'], 1)
        self.assertEqual(editor.body.grid_columnconfigure(0)['weight'], 1)
        self.assertEqual(editor.body.grid_rowconfigure(1)['weight'], 0)
        self.assertEqual(editor.body.grid_columnconfigure(1)['weight'], 0)
        self.assertTrue(str(editor.tree.cget('yscrollcommand')))
        self.assertTrue(str(editor.tree.cget('xscrollcommand')))

    def test_scrollbars_follow_the_grid(self):
        """格線回報捲動位置時，兩個捲軸跟著更新。"""
        self.editor.on_rows_scrolled('0.25', '0.5')
        self.editor.on_columns_scrolled('0.1', '0.4')
        self.assertEqual(tuple(self.editor.yscroll.get()), (0.25, 0.5))
        self.assertEqual(tuple(self.editor.xscroll.get()), (0.1, 0.4))

    def test_columns_keep_their_width(self):
        """每一欄都不自動伸縮（stretch 關閉），有最小寬度，而且預設寬度夠寬。"""
        tree = self.editor.tree
        for column in tree['columns']:
            self.assertFalse(int(tree.column(column, 'stretch')), column)
            self.assertEqual(int(tree.column(column, 'minwidth')), table_editor.MIN_COLUMN_WIDTH)
            self.assertGreaterEqual(int(tree.column(column, 'width')), table_editor.NARROWEST_DEFAULT_WIDTH)

    def test_twelve_columns_are_wider_than_the_window(self):
        """12 欄的表格打得開：12 欄都在，寬度加起來超過視窗（靠水平捲軸看，不是擠在一起）。"""
        columns = ['欄' + str(number) for number in range(1, 13)]
        table = self.make_table(columns, [[str(number) for number in range(12)]])
        editor = self.open(table)
        tree = editor.tree
        self.assertEqual(list(tree['columns']), ['c' + str(index) for index in range(12)])
        self.assertEqual(self.headings(editor), columns)
        total = sum(int(tree.column(column, 'width')) for column in tree['columns'])
        self.assertGreater(total, 1100)
        self.assertEqual(self.shown(editor, 0), [str(number) for number in range(12)])
        self.assertEqual(self.dialogs.calls, [])

    def test_awkward_column_names_open_and_work(self):
        """欄名是「#5」、只差空白的相似名稱、超長名稱、含換行或特殊符號，甚至空白：都打得開、也能操作。"""
        columns = ['#5', '#0', '名稱', '名稱 ', ' 名稱', '字' * 500, '含\n換行', '-option', '{brace',
                   'a b', '%s', '']
        row = ['值' + str(index) for index in range(len(columns))]
        table = self.make_table(columns, [row])
        editor = self.open(table)
        tree = editor.tree
        self.assertEqual(list(tree['columns']), ['c' + str(index) for index in range(12)])
        expected = [table_editor.display_text(name) for name in columns]
        self.assertEqual(self.headings(editor), expected)
        self.assertEqual(str(tree.heading('c0', 'text')), table_editor.CURRENT_MARK + '#5')
        self.assertEqual(int(tree.column('c5', 'width')), table_editor.WIDEST_DEFAULT_WIDTH)
        self.assertEqual(self.shown(editor, 0), row)
        self.assertEqual(table['columns'], columns)
        for index in range(len(columns)):
            self.assertTrue(editor.commit_cell(0, index, '新' + str(index)), index)
        self.assertEqual(table['rows'], [['新' + str(index) for index in range(12)]])
        self.assertTrue(editor.rename_column(0, '編號'))
        self.assertTrue(editor.rename_column(11, '補上名稱'))
        self.assertEqual(table['columns'][0], '編號')
        self.assertEqual(table['rows'][0][0], '新0')
        self.assertTrue(editor.move_column(0, 1))
        self.assertTrue(editor.delete_column(5, confirm=False))
        self.assertEqual(len(table['columns']), 11)
        self.assertIn('…', editor.status_text() + table_editor.short_name('字' * 500))
        self.assertEqual(self.dialogs.kinds(), [])

    def test_opening_tidies_irregular_rows_without_saving(self):
        """列太短、太長或含有不是文字的值：開啟時整理成每列格數等於欄數的文字，但不會因此存檔。"""
        table = {'name': '舊表', 'category': '未分類', 'columns': ['甲', '乙'],
                 'rows': [['只有一格'], ['a', 'b', '多的'], [1, None]]}
        editor = self.open(table)
        self.assertEqual(table['rows'], [['只有一格', ''], ['a', 'b'], ['1', '']])
        self.assertEqual(self.shown(editor, 2), ['1', ''])
        self.assertEqual(self.app.saves, 0)

    def test_empty_table_opens(self):
        """沒有任何列的表格打得開，狀態列說明還沒有資料列。"""
        editor = self.open(self.make_table(rows=[]))
        self.assertEqual(list(editor.tree.get_children()), [])
        self.assertIn('還沒有資料列', editor.status_text())
        self.assertIn('共 0 列', editor.status_text())
        self.assertEqual(editor.selected_rows(), [])

    def test_toolbar_has_every_button_from_the_spec(self):
        """工具列有規格列出的 13 個按鈕，每個文字只出現一次。"""
        found = [widget.cget('text') for widget in descendants(self.editor.window)
                 if isinstance(widget, ttk.Button)]
        self.assertEqual(sorted(found), sorted(TOOLBAR_LABELS))
        self.assertEqual(sorted(self.editor.buttons), sorted(TOOLBAR_LABELS))
        labels = [label for group in self.editor.toolbar_actions() for label, _command in group]
        self.assertEqual(sorted(labels), sorted(TOOLBAR_LABELS))

    def test_toolbar_buttons_run_the_operations(self):
        """按工具列的按鈕會執行對應的操作（這裡按「新增列」與「復原」）。"""
        press(self.editor.window, '新增列')
        self.assertEqual(len(self.table['rows']), 4)
        press(self.editor.window, '復原')
        self.assertEqual(self.table['rows'], ROWS)
        press(self.editor.window, '欄右移')
        self.assertEqual(self.table['columns'], ['數量', '名稱', '備註'])

    def test_status_line_shows_position_column_total_and_selection(self):
        """狀態列顯示目前位置、欄名、總列數與選取列數。"""
        self.assertEqual(self.editor.status_text(), '第 1 列・欄「名稱」・共 3 列・已選取 1 列')
        self.assertEqual(self.editor.status_var.get(), self.editor.status_text())
        self.editor.move_current(1, 1)
        self.assertEqual(self.editor.status_var.get(), '第 2 列・欄「數量」・共 3 列・已選取 1 列')
        self.editor.select_all()
        self.assertEqual(self.editor.status_var.get(), '第 2 列・欄「數量」・共 3 列・已選取 3 列')

    def test_current_column_is_marked_in_the_heading(self):
        """目前欄的標題前面有記號；換欄之後記號跟著移動，而且只有一欄有記號。"""
        tree = self.editor.tree
        mark = table_editor.CURRENT_MARK
        self.assertEqual(str(tree.heading('c0', 'text')), mark + '名稱')
        self.editor.move_current(0, 2)
        texts = [str(tree.heading(column, 'text')) for column in tree['columns']]
        self.assertEqual(texts, ['名稱', '數量', mark + '備註'])
        self.assertEqual(self.editor.heading_text(2), mark + '備註')
        self.assertEqual(self.editor.heading_text(0), '名稱')

    def test_hint_text_wraps_to_the_window_width(self):
        """工具列下方有操作說明；視窗變窄時說明跟著換行，不會被切掉。"""
        self.assertIn('Ctrl+Z', self.editor.hint_label.cget('text'))
        self.assertIn('Ctrl+Shift+V', self.editor.hint_label.cget('text'))
        self.editor.on_hint_resized(event(width=704))
        self.assertEqual(int(str(self.editor.hint_label.cget('wraplength'))), 700)
        self.editor.on_hint_resized(event(width=50))
        self.assertEqual(int(str(self.editor.hint_label.cget('wraplength'))), 200)

    def test_line_breaks_in_cells_are_shown_as_a_mark(self):
        """儲存格裡的換行在格線上顯示成記號，資料本身不變。"""
        self.assertTrue(self.editor.commit_cell(0, 2, '第一行\n第二行'))
        self.assertEqual(self.table['rows'][0][2], '第一行\n第二行')
        self.assertEqual(self.shown(self.editor, 0)[2], '第一行' + table_editor.NEWLINE_MARK + '第二行')


# ---------------------------------------------------------------------------
# 列
# ---------------------------------------------------------------------------

class RowTest(EditorCase):
    """新增列、插入列與批量刪除列（功能一、功能二）。"""

    def test_add_rows_appends_blank_rows(self):
        """add_rows(1) 在最後加一列空白列：回傳位置、存檔一次、記進復原、選取新列。"""
        self.assertEqual(self.editor.add_rows(1), [3])
        self.assertEqual(self.table['rows'], ROWS + [['', '', '']])
        self.assertEqual(self.app.saves, 1)
        self.assertEqual(len(self.editor.undo_stack), 1)
        self.assertEqual(self.editor.selected_rows(), [3])
        self.assertEqual(self.editor.current_row, 3)
        self.assertEqual(list(self.editor.tree.get_children()), ['0', '1', '2', '3'])
        self.assertEqual(self.app.backups, [])

    def test_add_many_rows_at_a_position(self):
        """add_rows(3, index=1) 在第 2 列的位置插入 3 列：原本的資料往下移，只存檔一次。"""
        self.assertEqual(self.editor.add_rows(3, index=1), [1, 2, 3])
        blank = ['', '', '']
        self.assertEqual(self.table['rows'], [ROWS[0], blank, blank, blank, ROWS[1], ROWS[2]])
        self.assertEqual(self.app.saves, 1)
        self.assertEqual(self.editor.selected_rows(), [1, 2, 3])
        self.assertEqual(self.editor.current_row, 1)
        self.assertEqual(len(self.editor.tree.get_children()), 6)

    def test_add_rows_ignores_nonsense_counts(self):
        """列數是 0、負數或不是數字：什麼都不做，也不存檔。"""
        for count in (0, -2, 'x', None):
            self.assertEqual(self.editor.add_rows(count), [], count)
        self.assert_untouched()

    def test_add_rows_is_capped(self):
        """一次最多新增 MAX_NEW_ROWS 列，而且仍然只存檔一次。"""
        created = self.editor.add_rows(table_editor.MAX_NEW_ROWS + 4000)
        self.assertEqual(len(created), table_editor.MAX_NEW_ROWS)
        self.assertEqual(len(self.table['rows']), 3 + table_editor.MAX_NEW_ROWS)
        self.assertEqual(self.app.saves, 1)

    def test_add_row_button_action(self):
        """「新增列」加一列在最後。"""
        self.assertEqual(self.editor.add_row(), [3])
        self.assertEqual(len(self.table['rows']), 4)

    def test_insert_row_above_and_below_the_current_row(self):
        """「插入列」插在目前這一列的上方；右鍵選單的「在下方插入列」插在下方。"""
        self.editor.set_current(1, 0)
        self.assertEqual(self.editor.insert_row(), [1])
        self.assertEqual(self.table['rows'], [ROWS[0], ['', '', ''], ROWS[1], ROWS[2]])
        self.assertEqual(self.editor.current_row, 1)
        self.editor.set_current(3, 0)
        self.assertEqual(self.editor.insert_row_below(), [4])
        self.assertEqual(self.table['rows'][3], ROWS[2])
        self.assertEqual(self.table['rows'][4], ['', '', ''])
        self.assertEqual(self.app.saves, 2)

    def test_insert_row_into_an_empty_table(self):
        """表格沒有任何列時，「插入列」等於加第一列。"""
        table = self.make_table(rows=[])
        editor = self.open(table)
        self.assertEqual(editor.insert_row(), [0])
        self.assertEqual(table['rows'], [['', '', '']])

    def test_prompt_add_rows_asks_for_a_number(self):
        """「新增多列…」問列數（限制 1～上限），輸入 4 就在最後加 4 列，只存檔一次。"""
        self.int_answers = [4]
        self.assertEqual(self.editor.prompt_add_rows(), [3, 4, 5, 6])
        self.assertEqual(len(self.table['rows']), 7)
        self.assertEqual(self.app.saves, 1)
        title, prompt, options = self.int_calls[0]
        self.assertEqual(title, '新增多列')
        self.assertEqual(options['minvalue'], 1)
        self.assertEqual(options['maxvalue'], table_editor.MAX_NEW_ROWS)
        self.assertIs(options['parent'], self.editor.window)

    def test_prompt_add_rows_can_be_cancelled(self):
        """在「新增多列…」按取消：什麼都不做。"""
        self.assertEqual(self.editor.prompt_add_rows(), [])
        self.assertEqual(len(self.int_calls), 1)
        self.assert_untouched()

    def test_delete_many_rows_with_one_confirmation(self):
        """一次刪除多列只確認一次，確認框顯示列數；刪除前先備份，之後存檔一次。"""
        self.assertEqual(self.editor.delete_rows([0, 2]), 2)
        self.assertEqual(self.table['rows'], [ROWS[1]])
        self.assertEqual(self.dialogs.kinds(), ['askyesno'])
        self.assertIn('2 列', self.dialogs.texts('askyesno')[0])
        self.assertEqual(self.app.events, ['backup:刪除列', 'save'])
        self.assertEqual(len(self.editor.undo_stack), 1)
        self.assertEqual(list(self.editor.tree.get_children()), ['0'])
        self.assertEqual(self.shown(self.editor, 0), ROWS[1])

    def test_delete_rows_can_be_cancelled(self):
        """在確認框按「否」：不刪、不備份、不存檔、不留復原紀錄。"""
        self.dialogs.yesno_default = False
        self.assertEqual(self.editor.delete_rows([0, 1, 2]), 0)
        self.assertEqual(self.dialogs.kinds(), ['askyesno'])
        self.assertIn('3 列', self.dialogs.texts('askyesno')[0])
        self.assert_untouched()

    def test_delete_rows_without_valid_targets_only_hints(self):
        """沒有選取，或給的位置都不存在：提示「請先選取…」，不問確認、不刪任何東西。"""
        for indexes in ([], [99, -1], [True], ['0']):
            self.dialogs.calls.clear()
            self.assertEqual(self.editor.delete_rows(indexes), 0, indexes)
            self.assertEqual(self.dialogs.kinds(), ['showinfo'])
            self.assertIn('請先選取', self.dialogs.all_text())
        self.assert_untouched()

    def test_delete_rows_without_asking(self):
        """confirm=False 時不詢問，但備份與存檔照做；重複或超出範圍的位置不影響結果。"""
        self.assertEqual(self.editor.delete_rows([1, 1, 50], confirm=False), 1)
        self.assertEqual(self.table['rows'], [ROWS[0], ROWS[2]])
        self.assertEqual(self.dialogs.calls, [])
        self.assertEqual(self.app.backups, ['刪除列'])

    def test_delete_selected_rows_uses_the_selection(self):
        """「刪除選取列」刪掉格線上選取的所有列，同樣只確認一次。"""
        self.editor.tree.selection_set(['0', '1'])
        self.assertEqual(self.editor.delete_selected_rows(), 2)
        self.assertEqual(self.table['rows'], [ROWS[2]])
        self.assertEqual(self.dialogs.kinds(), ['askyesno'])
        self.assertIn('2 列', self.dialogs.texts('askyesno')[0])
        self.assertEqual(self.app.saves, 1)

    def test_delete_selected_rows_with_nothing_selected(self):
        """沒有選取就按「刪除選取列」：只提示。"""
        self.editor.tree.selection_set(())
        self.assertEqual(self.editor.delete_selected_rows(), 0)
        self.assertEqual(self.dialogs.kinds(), ['showinfo'])
        self.assert_untouched()

    def test_selection_moves_to_the_row_that_took_the_place(self):
        """刪除之後選取停在原本的位置（由下一列補上）；刪掉最後一列時停在新的最後一列。"""
        self.editor.delete_rows([1], confirm=False)
        self.assertEqual(self.editor.selected_rows(), [1])
        self.assertEqual(self.editor.current_row, 1)
        self.assertEqual(self.shown(self.editor, 1), ROWS[2])
        self.editor.delete_rows([1], confirm=False)
        self.assertEqual(self.editor.selected_rows(), [0])
        self.assertEqual(self.editor.current_row, 0)

    def test_deleting_every_row_leaves_an_empty_table(self):
        """全部刪光之後表格沒有列，狀態列如實顯示，也沒有殘留的選取。"""
        self.editor.select_all()
        self.assertEqual(self.editor.delete_selected_rows(), 3)
        self.assertEqual(self.table['rows'], [])
        self.assertEqual(self.editor.selected_rows(), [])
        self.assertIn('還沒有資料列', self.editor.status_var.get())
        self.assertEqual(self.table['columns'], COLUMNS)

    def test_delete_key(self):
        """Delete 鍵等同「刪除選取列」，而且不再交給元件原本的行為。"""
        self.editor.tree.selection_set(['2'])
        self.assertEqual(self.editor.on_key_delete(event()), 'break')
        self.assertEqual(self.table['rows'], ROWS[:2])


# ---------------------------------------------------------------------------
# 欄
# ---------------------------------------------------------------------------

class ColumnTest(EditorCase):
    """在表格視窗裡新增、改名、刪除與搬移欄位（功能一）。"""

    def test_add_column_at_the_end(self):
        """新增一欄：每一列補空白、格線多一欄、目前欄移到新欄、存檔一次並更新主視窗的清單。"""
        self.assertEqual(self.editor.add_column('價格'), 3)
        self.assertEqual(self.table['columns'], COLUMNS + ['價格'])
        self.assertEqual(self.table['rows'], [row + [''] for row in ROWS])
        self.assertEqual(list(self.editor.tree['columns']), ['c0', 'c1', 'c2', 'c3'])
        self.assertEqual(self.headings(self.editor), COLUMNS + ['價格'])
        self.assertEqual(self.editor.current_col, 3)
        self.assertEqual(self.app.saves, 1)
        self.assertEqual(self.app.notes_refreshed, 1)
        self.assertEqual(self.app.backups, [])
        self.assertEqual(self.shown(self.editor, 1), ROWS[1] + [''])
        self.assertEqual(self.editor.selected_rows(), [0])

    def test_add_column_at_the_front_returns_zero(self):
        """插在最前面時回傳 0（不是 None），資料往右移。"""
        position = self.editor.add_column('前置', 0)
        self.assertEqual(position, 0)
        self.assertIsNotNone(position)
        self.assertEqual(self.table['columns'], ['前置'] + COLUMNS)
        self.assertEqual(self.table['rows'][0], [''] + ROWS[0])
        self.assertEqual(self.shown(self.editor, 0), [''] + ROWS[0])

    def test_add_column_rejects_blank_and_duplicate_names(self):
        """欄名空白或與其他欄重複（只差前後空白也算）：顯示原因，表格不變、不存檔。"""
        for name in ('', '   ', '名稱', ' 名稱 ', '　數量　'):
            self.dialogs.calls.clear()
            self.assertIsNone(self.editor.add_column(name), repr(name))
            self.assertEqual(self.dialogs.kinds(), ['showwarning'])
        self.assert_untouched()
        self.assertEqual(list(self.editor.tree['columns']), ['c0', 'c1', 'c2'])

    def test_added_column_name_is_trimmed(self):
        """欄名前後的空白會被去掉。"""
        self.editor.add_column('  價格  ')
        self.assertEqual(self.table['columns'][-1], '價格')

    def test_prompt_add_column(self):
        """「新增欄」問名稱（預設給一個不重複的名稱），輸入後加在最後。"""
        asked = []

        def ask(title, prompt, initial=''):
            """記下詢問的內容並回答「價格」。"""
            asked.append((title, prompt, initial))
            return '價格'

        self.editor.ask_text = ask
        self.assertEqual(self.editor.prompt_add_column(), 3)
        self.assertEqual(asked, [('新增欄', '新欄位的名稱：', '新欄位')])
        self.assertEqual(self.table['columns'], COLUMNS + ['價格'])
        self.assertEqual(self.app.saves, 1)

    def test_prompt_add_column_at_a_position(self):
        """右鍵選單的「在左邊／右邊插入欄」把新欄放在指定的位置。"""
        self.dialogs.string_answers = ['左邊', '右邊']
        self.assertEqual(self.editor.prompt_add_column(1), 1)
        self.assertEqual(self.editor.prompt_add_column(3), 3)
        self.assertEqual(self.table['columns'], ['名稱', '左邊', '數量', '右邊', '備註'])
        self.assertEqual(self.table['rows'][1], ['鋼鐵', '', '3', '', '稀有'])

    def test_prompt_add_column_can_be_cancelled(self):
        """在輸入框按取消：什麼都不做。"""
        self.assertIsNone(self.editor.prompt_add_column())
        self.assertEqual(self.dialogs.kinds(), ['askstring'])
        self.assert_untouched()

    def test_prompt_asks_again_after_a_bad_name(self):
        """輸入了重複的名稱：說明原因後再問一次，第二次輸入正確就新增。"""
        self.dialogs.string_answers = ['名稱', '價格']
        self.assertEqual(self.editor.prompt_add_column(), 3)
        self.assertEqual(self.dialogs.kinds(), ['askstring', 'showwarning', 'askstring'])
        self.assertEqual(self.table['columns'][-1], '價格')

    def test_prompt_gives_up_after_repeated_bad_names(self):
        """一直輸入不能用的名稱：問到上限次數就停，不會無止境地問下去。"""
        self.editor.ask_text = lambda title, prompt, initial='': '名稱'
        self.assertIsNone(self.editor.prompt_add_column())
        self.assertEqual(self.dialogs.kinds(), ['showwarning'] * table_editor.NAME_PROMPT_TRIES)
        self.assert_untouched()

    def test_rename_column_keeps_the_data(self):
        """改欄名只改名稱，這一欄的資料完全保留（D-08：v2.4 會把整欄清空）。"""
        self.assertTrue(self.editor.rename_column(1, '庫存'))
        self.assertEqual(self.table['columns'], ['名稱', '庫存', '備註'])
        self.assertEqual(self.table['rows'], ROWS)
        self.assertEqual(self.headings(self.editor), ['名稱', '庫存', '備註'])
        self.assertEqual(self.app.saves, 1)
        self.assertEqual(self.app.notes_refreshed, 1)
        self.assertEqual(self.app.backups, [])

    def test_rename_column_refusals(self):
        """改成原本的名稱不存檔；改成空白或與別欄重複會說明原因；位置不存在時不做事。"""
        self.assertFalse(self.editor.rename_column(1, '數量'))
        self.assertFalse(self.editor.rename_column(1, ' 數量 '))
        self.assertEqual(self.dialogs.calls, [])
        self.assertFalse(self.editor.rename_column(1, '名稱'))
        self.assertFalse(self.editor.rename_column(1, '  '))
        self.assertEqual(self.dialogs.kinds(), ['showwarning', 'showwarning'])
        self.assertFalse(self.editor.rename_column(9, '甲'))
        self.assertFalse(self.editor.rename_column(-1, '甲'))
        self.assert_untouched()

    def test_prompt_rename_uses_the_current_column(self):
        """「重新命名欄」改的是目前欄，輸入框裡先放原本的名稱。"""
        asked = []

        def ask(title, prompt, initial=''):
            """記下詢問的內容並回答「說明」。"""
            asked.append((title, initial))
            return '說明'

        self.editor.ask_text = ask
        self.editor.set_current(0, 2)
        self.assertTrue(self.editor.prompt_rename_column())
        self.assertEqual(asked, [('重新命名欄', '備註')])
        self.assertEqual(self.table['columns'], ['名稱', '數量', '說明'])
        self.assertEqual(self.table['rows'], ROWS)

    def test_prompt_rename_can_be_cancelled(self):
        """改名時按取消：什麼都不做。"""
        self.assertFalse(self.editor.prompt_rename_column(0))
        self.assert_untouched()

    def test_delete_column_confirms_backs_up_and_saves_once(self):
        """刪除欄：確認框說明欄名與有內容的儲存格數；先備份，刪掉該欄與它的儲存格，存檔一次。"""
        self.assertTrue(self.editor.delete_column(1))
        question = self.dialogs.texts('askyesno')[0]
        self.assertEqual(self.dialogs.kinds(), ['askyesno'])
        self.assertIn('數量', question)
        self.assertIn('2 個儲存格', question)
        self.assertEqual(self.table['columns'], ['名稱', '備註'])
        self.assertEqual(self.table['rows'], [['鐵礦', ''], ['鋼鐵', '稀有'], ['木材', '']])
        self.assertEqual(self.app.events, ['backup:刪除欄', 'save'])
        self.assertEqual(list(self.editor.tree['columns']), ['c0', 'c1'])
        self.assertEqual(self.shown(self.editor, 1), ['鋼鐵', '稀有'])

    def test_delete_column_can_be_cancelled(self):
        """刪除欄時按「否」：不刪、不備份、不存檔。"""
        self.dialogs.yesno_default = False
        self.assertFalse(self.editor.delete_column(0))
        self.assert_untouched()

    def test_delete_column_defaults_to_the_current_column(self):
        """「刪除欄」沒有指定時刪的是目前欄。"""
        self.editor.set_current(0, 2)
        self.assertTrue(self.editor.delete_column())
        self.assertEqual(self.table['columns'], ['名稱', '數量'])
        self.assertIn('備註', self.dialogs.texts('askyesno')[0])
        self.assertEqual(self.editor.current_col, 1)

    def test_last_column_cannot_be_deleted(self):
        """只剩一欄時不能刪：說明原因，不問確認。"""
        table = self.make_table(['唯一'], [['a']])
        editor = self.open(table)
        self.assertFalse(editor.delete_column(0))
        self.assertEqual(self.dialogs.kinds(), ['showwarning'])
        self.assertIn('至少', self.dialogs.all_text())
        self.assertEqual(table['columns'], ['唯一'])
        self.assertEqual(self.app.saves, 0)

    def test_current_column_follows_after_a_delete(self):
        """刪掉目前欄左邊的欄之後，目前欄仍然指著同一欄資料；刪掉右邊的欄則不受影響。"""
        self.editor.add_column('價格')
        self.editor.set_current(0, 2)
        self.assertTrue(self.editor.delete_column(0, confirm=False))
        self.assertEqual(self.editor.current_col, 1)
        self.assertEqual(self.table['columns'][self.editor.current_col], '備註')
        self.assertEqual(str(self.editor.tree.heading('c1', 'text')), table_editor.CURRENT_MARK + '備註')
        self.assertTrue(self.editor.delete_column(2, confirm=False))
        self.assertEqual(self.editor.current_col, 1)
        self.assertEqual(self.table['columns'], ['數量', '備註'])

    def test_move_column_takes_its_data_along(self):
        """搬移欄：欄名與每一列的資料一起走，存檔一次，目前欄跟著被搬的欄。"""
        self.assertTrue(self.editor.move_column(0, 1))
        self.assertEqual(self.table['columns'], ['數量', '名稱', '備註'])
        self.assertEqual(self.table['rows'], [['10', '鐵礦', ''], ['3', '鋼鐵', '稀有'], ['', '木材', '']])
        self.assertEqual(self.editor.current_col, 1)
        self.assertEqual(self.headings(self.editor), ['數量', '名稱', '備註'])
        self.assertEqual(self.shown(self.editor, 0), ['10', '鐵礦', ''])
        self.assertEqual(self.app.saves, 1)
        self.assertEqual(self.app.backups, [])

    def test_moving_past_the_edge_does_nothing(self):
        """最左邊再往左、最右邊再往右：不動，也不存檔。"""
        self.assertFalse(self.editor.move_column(0, -1))
        self.assertFalse(self.editor.move_column(2, 1))
        self.assertFalse(self.editor.move_column(7, 1))
        self.assert_untouched()

    def test_move_buttons_use_the_current_column(self):
        """「欄左移／欄右移」搬的是目前欄。"""
        self.editor.set_current(0, 1)
        self.assertTrue(self.editor.move_current_column_right())
        self.assertEqual(self.table['columns'], ['名稱', '備註', '數量'])
        self.assertEqual(self.editor.current_col, 2)
        self.assertTrue(self.editor.move_current_column_left())
        self.assertTrue(self.editor.move_current_column_left())
        self.assertEqual(self.table['columns'], ['數量', '名稱', '備註'])
        self.assertEqual(self.editor.current_col, 0)

    def test_current_column_keeps_pointing_at_the_same_data(self):
        """搬的是別的欄時，目前欄仍然指著原本那一欄資料。"""
        self.editor.set_current(0, 1)
        self.assertTrue(self.editor.move_column(0, 2))
        self.assertEqual(self.table['columns'], ['數量', '備註', '名稱'])
        self.assertEqual(self.table['columns'][self.editor.current_col], '數量')

    def test_column_width_follows_the_column(self):
        """使用者調整過的欄寬，在搬欄、加欄之後仍然跟著那一欄。"""
        self.editor.tree.column('c0', width=222)
        self.assertTrue(self.editor.move_column(0, 1))
        self.assertEqual(int(self.editor.tree.column('c1', 'width')), 222)
        self.editor.add_column('價格', 0)
        self.assertEqual(int(self.editor.tree.column('c2', 'width')), 222)
        self.assertTrue(self.editor.delete_column(0, confirm=False))
        self.assertEqual(int(self.editor.tree.column('c1', 'width')), 222)


# ---------------------------------------------------------------------------
# 儲存格
# ---------------------------------------------------------------------------

class CellTest(EditorCase):
    """commit_cell：寫入一格、沒變不存（D-27）、最後一列之後的新列只在有內容時產生（D-11）。"""

    def test_commit_writes_into_the_table_and_saves_once(self):
        """改一格：table['rows'] 裡就是新內容（同一個清單物件），存檔一次，格線跟著更新。"""
        rows = self.table['rows']
        first = rows[0]
        self.assertTrue(self.editor.commit_cell(0, 1, '99'))
        self.assertIs(self.table['rows'], rows)
        self.assertIs(self.table['rows'][0], first)
        self.assertEqual(self.table['rows'][0], ['鐵礦', '99', ''])
        self.assertEqual(self.shown(self.editor, 0), ['鐵礦', '99', ''])
        self.assertEqual(self.app.saves, 1)
        self.assertEqual(self.app.search_refreshed, 1)
        self.assertEqual(self.app.notes_refreshed, 0)
        self.assertEqual(self.app.backups, [])
        self.assertEqual(len(self.editor.undo_stack), 1)
        self.assertEqual(self.dialogs.calls, [])

    def test_unchanged_content_is_not_saved(self):
        """內容沒變：回傳 False，不存檔、不留復原紀錄（D-27）。"""
        self.assertFalse(self.editor.commit_cell(0, 0, '鐵礦'))
        self.assertFalse(self.editor.commit_cell(2, 2, ''))
        self.assert_untouched()
        self.assertEqual(self.app.search_refreshed, 0)

    def test_blank_input_after_the_last_row_adds_nothing(self):
        """在最後一列之後寫入空字串：不會產生空白列，也不存檔（D-11）。"""
        for col in range(3):
            self.assertFalse(self.editor.commit_cell(3, col, ''))
        self.assert_untouched()
        self.assertEqual(list(self.editor.tree.get_children()), ['0', '1', '2'])

    def test_real_input_after_the_last_row_creates_the_row(self):
        """在最後一列之後寫入內容：產生那一列（其他格是空白），存檔一次。"""
        self.assertTrue(self.editor.commit_cell(3, 2, '新的'))
        self.assertEqual(self.table['rows'], ROWS + [['', '', '新的']])
        self.assertEqual(list(self.editor.tree.get_children()), ['0', '1', '2', '3'])
        self.assertEqual(self.shown(self.editor, 3), ['', '', '新的'])
        self.assertEqual(self.editor.selected_rows(), [3])
        self.assertEqual(self.app.saves, 1)

    def test_positions_outside_the_table_are_refused(self):
        """列超過「最後一列的下一列」、欄不存在、位置是負數或不是整數：都不寫入。"""
        self.assertFalse(self.editor.commit_cell(5, 0, 'x'))
        self.assertFalse(self.editor.commit_cell(0, 3, 'x'))
        self.assertFalse(self.editor.commit_cell(-1, 0, 'x'))
        self.assertFalse(self.editor.commit_cell(0, -1, 'x'))
        self.assertFalse(self.editor.commit_cell(True, 0, 'x'))
        self.assertFalse(self.editor.commit_cell('0', 0, 'x'))
        self.assert_untouched()

    def test_text_is_stored_exactly(self):
        """看起來像數字、帶空白或特殊符號的內容都原樣存進表格。"""
        samples = ['007', ' 前後有空白 ', '{大括號}', '-x', '100%', 'a\tb', '"引號"', '\\反斜線']
        for value in samples:
            self.assertTrue(self.editor.commit_cell(0, 0, value), value)
            self.assertEqual(self.table['rows'][0][0], value)
        self.assertEqual(self.app.saves, len(samples))

    def test_next_cell(self):
        """Enter、Tab、Shift+Tab 之後要去哪一格：換列換欄的規則，最多只到「最後一列的下一列」。"""
        cases = [
            ((0, 0, 1, 0), (1, 0)),
            ((2, 0, 1, 0), (3, 0)),
            ((3, 0, 1, 0), (3, 0)),
            ((0, 1, 0, 1), (0, 2)),
            ((0, 2, 0, 1), (1, 0)),
            ((2, 2, 0, 1), (3, 0)),
            ((3, 2, 0, 1), (3, 0)),
            ((1, 1, 0, -1), (1, 0)),
            ((1, 0, 0, -1), (0, 2)),
            ((0, 0, 0, -1), (0, 0)),
            ((3, 0, 0, -1), (2, 2)),
        ]
        for arguments, expected in cases:
            self.assertEqual(self.editor.next_cell(*arguments), expected, arguments)
        self.assert_untouched()


# ---------------------------------------------------------------------------
# 編輯框
# ---------------------------------------------------------------------------

class OverlayTest(EditorCase):
    """儲存格上的編輯框：Enter／Tab／Shift+Tab／Esc，以及什麼時候會自動提交並關閉（D-11、D-13）。"""

    def setUp(self):
        """讓編輯框不必靠畫面座標就能開啟。"""
        super().setUp()
        self.fixed_bbox(self.editor)

    def test_begin_edit_opens_an_entry_with_the_cell_content(self):
        """開啟編輯框：輸入框放在格線裡，內容是那一格的文字，目前位置與選取移過去。"""
        self.assertTrue(self.editor.begin_edit(1, 1))
        entry = self.editor.edit_entry()
        self.assertIsInstance(entry, ttk.Entry)
        self.assertIs(entry.master, self.editor.tree)
        self.assertEqual(entry.get(), '3')
        self.assertEqual(entry.winfo_manager(), 'place')
        self.assertEqual(self.editor.editing(), (1, 1))
        self.assertEqual(self.editor.selected_rows(), [1])
        self.assertEqual((self.editor.current_row, self.editor.current_col), (1, 1))
        self.assertEqual(self.app.saves, 0)

    def test_begin_edit_defaults_to_the_current_cell(self):
        """沒有指定位置時編輯目前的儲存格（F2、Enter 用）。"""
        self.editor.set_current(2, 0)
        self.assertEqual(self.editor.on_key_edit(event()), 'break')
        self.assertEqual(self.editor.editing(), (2, 0))
        self.assertEqual(self.editor.edit_entry().get(), '木材')

    def test_begin_edit_refuses_positions_outside_the_table(self):
        """欄不存在，或列超過「最後一列的下一列」：不開啟。"""
        self.assertFalse(self.editor.begin_edit(0, 3))
        self.assertFalse(self.editor.begin_edit(4, 0))
        self.assertFalse(self.editor.begin_edit(-1, 0))
        self.assertIsNone(self.editor.editing())

    def test_enter_saves_and_moves_down(self):
        """Enter：存下這一格（存檔一次），移到下一列的同一欄繼續編輯。"""
        self.editor.begin_edit(1, 1)
        self.type_text(self.editor, '5')
        self.assertEqual(self.editor.on_overlay_enter(event()), 'break')
        self.assertEqual(self.table['rows'][1][1], '5')
        self.assertEqual(self.editor.editing(), (2, 1))
        self.assertEqual(self.editor.edit_entry().get(), '')
        self.assertEqual(self.app.saves, 1)
        self.assertEqual(self.shown(self.editor, 1), ['鋼鐵', '5', '稀有'])

    def test_enter_on_the_last_row_does_not_create_a_blank_row(self):
        """在最後一列按 Enter：畫面出現「新的一列」讓人輸入，但表格還沒有多一列；
        什麼都沒輸入再按 Enter 就結束，表格不會多出空白列（D-11）。"""
        self.editor.begin_edit(2, 0)
        self.editor.on_overlay_enter(event())
        self.assertEqual(self.editor.editing(), (3, 0))
        self.assertTrue(self.editor.tree.exists(table_editor.PHANTOM_IID))
        self.assertEqual(self.table['rows'], ROWS)
        self.assertIn('新的一列', self.editor.status_var.get())
        self.assertEqual(self.editor.selected_rows(), [])
        self.editor.on_overlay_enter(event())
        self.assertIsNone(self.editor.editing())
        self.assertFalse(self.editor.tree.exists(table_editor.PHANTOM_IID))
        self.assertEqual(list(self.editor.tree.get_children()), ['0', '1', '2'])
        self.assertEqual(self.editor.selected_rows(), [2])
        self.assertEqual(self.editor.current_row, 2)
        self.assert_untouched()

    def test_pressing_enter_many_times_never_piles_up_blank_rows(self):
        """在最後一列連按很多次 Enter（v2.4 每按一次就多一列空白列）：表格一列都不會多。"""
        for _attempt in range(6):
            self.editor.begin_edit(2, 1)
            self.editor.on_overlay_enter(event())
            self.editor.on_overlay_enter(event())
        self.assertIsNone(self.editor.editing())
        self.assert_untouched()

    def test_typing_in_the_new_row_creates_it(self):
        """在「新的一列」真的輸入了內容再按 Enter：這時才產生那一列，並繼續往下一列。"""
        self.editor.begin_edit(3, 1)
        self.assertEqual(self.editor.edit_entry().get(), '')
        self.type_text(self.editor, '新的')
        self.editor.on_overlay_enter(event())
        self.assertEqual(self.table['rows'], ROWS + [['', '新的', '']])
        self.assertEqual(self.editor.editing(), (4, 1))
        self.assertEqual(self.app.saves, 1)
        self.editor.on_overlay_escape(event())
        self.assertEqual(list(self.editor.tree.get_children()), ['0', '1', '2', '3'])
        self.assertEqual(len(self.table['rows']), 4)

    def test_enter_on_an_empty_table_starts_the_first_row(self):
        """表格還沒有任何列：按 Enter 直接輸入第一列，有內容才建立。"""
        table = self.make_table(rows=[])
        editor = self.open(table)
        self.fixed_bbox(editor)
        self.assertEqual(editor.on_key_edit(event()), 'break')
        self.assertEqual(editor.editing(), (0, 0))
        self.type_text(editor, '第一筆')
        editor.on_overlay_tab(event())
        self.assertEqual(table['rows'], [['第一筆', '', '']])
        self.assertEqual(editor.editing(), (0, 1))

    def test_tab_and_shift_tab_move_between_columns(self):
        """Tab 到下一欄（最後一欄再按就到下一列的第一欄），Shift+Tab 到上一欄。"""
        self.editor.begin_edit(0, 2)
        self.type_text(self.editor, '甲')
        self.assertEqual(self.editor.on_overlay_tab(event()), 'break')
        self.assertEqual(self.table['rows'][0][2], '甲')
        self.assertEqual(self.editor.editing(), (1, 0))
        self.assertEqual(self.editor.on_overlay_back_tab(event()), 'break')
        self.assertEqual(self.editor.editing(), (0, 2))
        self.assertEqual(self.editor.edit_entry().get(), '甲')
        self.editor.on_overlay_back_tab(event())
        self.assertEqual(self.editor.editing(), (0, 1))
        self.assertEqual(self.app.saves, 1)

    def test_tab_through_the_new_row_without_typing_adds_nothing(self):
        """在「新的一列」沒有輸入就按 Tab：可以換欄，但表格不會多一列。"""
        self.editor.begin_edit(3, 0)
        self.editor.on_overlay_tab(event())
        self.assertEqual(self.editor.editing(), (3, 1))
        self.editor.on_overlay_tab(event())
        self.editor.on_overlay_tab(event())
        self.assertEqual(self.editor.editing(), (3, 0))
        self.editor.on_overlay_escape(event())
        self.assert_untouched()

    def test_escape_cancels_without_saving(self):
        """Esc：關閉編輯框，輸入的內容不存。"""
        self.editor.begin_edit(0, 0)
        self.type_text(self.editor, '不要存')
        self.assertEqual(self.editor.on_overlay_escape(event()), 'break')
        self.assertIsNone(self.editor.editing())
        self.assertIsNone(self.editor.edit_entry())
        self.assert_untouched()
        self.assertFalse(self.editor.cancel_edit())

    def test_unchanged_edit_is_not_saved(self):
        """開了編輯框但內容沒改就離開：不存檔（D-27）。"""
        self.editor.begin_edit(1, 2)
        self.assertFalse(self.editor.commit_overlay())
        self.assertIsNone(self.editor.editing())
        self.assert_untouched()

    def test_multi_line_content_survives_an_unchanged_edit(self):
        """含換行的儲存格只是開起來看、沒有改：內容不會被弄壞，也不存檔。"""
        self.editor.commit_cell(0, 2, '第一行\n第二行')
        saves = self.app.saves
        self.editor.begin_edit(0, 2)
        self.assertEqual(self.editor.edit_entry().get(), '第一行\n第二行')
        self.editor.on_overlay_enter(event())
        self.assertEqual(self.table['rows'][0][2], '第一行\n第二行')
        self.assertEqual(self.app.saves, saves)

    def test_losing_focus_commits(self):
        """編輯框失去焦點（點了別的地方）：提交並關閉。"""
        self.editor.begin_edit(0, 0)
        self.type_text(self.editor, '銅礦')
        self.editor.on_overlay_focus_out(event())
        self.assertEqual(self.table['rows'][0][0], '銅礦')
        self.assertIsNone(self.editor.editing())
        self.assertEqual(self.app.saves, 1)

    def test_late_focus_event_from_an_old_entry_is_ignored(self):
        """上一個編輯框遲到的「失去焦點」事件，不會把剛開啟的新編輯框關掉；目前這個編輯框的事件才算數。"""
        self.editor.begin_edit(0, 0)
        old_entry = self.editor.edit_entry()
        self.editor.on_overlay_enter(event())
        current = self.editor.edit_entry()
        self.assertIsNot(current, old_entry)
        self.type_text(self.editor, '白金')
        self.editor.on_overlay_focus_out(event(widget=old_entry))
        self.assertEqual(self.editor.editing(), (1, 0))
        self.assertEqual(self.table['rows'][1][0], '鋼鐵')
        self.editor.on_overlay_focus_out(event(widget=current))
        self.assertIsNone(self.editor.editing())
        self.assertEqual(self.table['rows'][1][0], '白金')

    def test_opening_another_cell_commits_the_previous_one(self):
        """編輯中又去編輯別格：前一格先提交，同時最多只有一個編輯框。"""
        self.editor.begin_edit(0, 0)
        first = self.editor.edit_entry()
        self.type_text(self.editor, '銅礦')
        self.editor.begin_edit(2, 2)
        self.assertEqual(self.table['rows'][0][0], '銅礦')
        self.assertEqual(self.editor.editing(), (2, 2))
        self.assertFalse(first.winfo_exists())
        entries = [widget for widget in descendants(self.editor.tree) if isinstance(widget, ttk.Entry)]
        self.assertEqual(len(entries), 1)

    def test_scrolling_commits_and_closes_the_entry(self):
        """拖動捲軸、滾輪、PageUp／PageDown 之前都先提交並關閉編輯框（D-13）。"""
        actions = [
            lambda: self.editor.scroll_rows('moveto', '0.0'),
            lambda: self.editor.scroll_columns('scroll', 1, 'units'),
            lambda: self.editor.on_wheel(event()),
            lambda: self.editor.on_key_page(event()),
        ]
        for number, action in enumerate(actions):
            self.editor.begin_edit(0, 0)
            self.type_text(self.editor, '第' + str(number) + '次')
            action()
            self.assertIsNone(self.editor.editing(), number)
            self.assertEqual(self.table['rows'][0][0], '第' + str(number) + '次')
        self.assertEqual(self.app.saves, len(actions))

    def test_entry_closes_when_the_view_moved_by_any_other_means(self):
        """不論畫面是怎麼被捲動的：只要位置和編輯框開啟時不同，就提交並關閉；位置沒變就留著。"""
        self.editor.begin_edit(0, 0)
        self.type_text(self.editor, '甲')
        first, last = self.editor.tree.yview()
        self.editor.on_rows_scrolled(first, last)
        self.editor.on_columns_scrolled(*self.editor.tree.xview())
        self.assertEqual(self.editor.editing(), (0, 0))
        self.editor.view_position = lambda: ('已經捲動',)
        self.editor.on_rows_scrolled(first, last)
        self.assertIsNone(self.editor.editing())
        self.assertEqual(self.table['rows'][0][0], '甲')

    def test_resizing_commits_and_closes_the_entry(self):
        """格線大小改變（視窗被拉大縮小）：先提交並關閉編輯框；大小沒變時不受影響（D-13）。"""
        self.editor.on_tree_resized(event(width=800, height=400))
        self.editor.begin_edit(0, 0)
        self.type_text(self.editor, '甲')
        self.editor.on_tree_resized(event(width=800, height=400))
        self.assertEqual(self.editor.editing(), (0, 0))
        self.editor.on_tree_resized(event(width=640, height=400))
        self.assertIsNone(self.editor.editing())
        self.assertEqual(self.table['rows'][0][0], '甲')
        self.assertEqual(self.app.saves, 1)

    def test_structural_changes_commit_the_entry_first(self):
        """加欄、加列、刪列、搬欄、復原這些操作之前，輸入中的那一格都先提交（各自只存檔一次）。"""
        operations = [
            lambda: self.editor.add_column('價格'),
            lambda: self.editor.add_rows(2),
            lambda: self.editor.move_column(0, 1),
            lambda: self.editor.delete_rows([2], confirm=False),
            lambda: self.editor.rename_column(2, '說明'),
            lambda: self.editor.select_all(),
            lambda: self.editor.copy_selection(),
        ]
        for number, operation in enumerate(operations):
            self.editor.begin_edit(0, 2)
            value = '輸入' + str(number)
            self.type_text(self.editor, value)
            saves = self.app.saves
            operation()
            self.assertIsNone(self.editor.editing(), number)
            self.assertIn(value, self.table['rows'][0], number)
            self.assertLessEqual(self.app.saves - saves, 2, number)
        self.assertFalse([widget for widget in descendants(self.editor.tree) if isinstance(widget, ttk.Entry)])

    def test_edit_then_add_column_makes_two_undo_steps(self):
        """輸入中按「新增欄」：先是一次「修改儲存格」，再是一次「新增欄」，各存檔一次、各自可以復原。"""
        self.editor.begin_edit(0, 0)
        self.type_text(self.editor, '銅礦')
        self.editor.add_column('價格')
        self.assertEqual([label for label, _state in self.editor.undo_stack], ['修改儲存格', '新增欄'])
        self.assertEqual(self.app.saves, 2)
        self.assertEqual(self.table['rows'][0], ['銅礦', '10', '', ''])

    def test_closing_the_window_commits_the_entry(self):
        """關閉視窗時，輸入中的那一格先存起來再關（D-13）。"""
        self.editor.begin_edit(1, 0)
        self.type_text(self.editor, '白金')
        self.editor.close()
        self.assertEqual(self.table['rows'][1][0], '白金')
        self.assertEqual(self.app.saves, 1)
        self.assertFalse(self.editor.window.winfo_exists())

    def test_the_window_close_button_goes_through_close(self):
        """視窗右上角的關閉（WM_DELETE_WINDOW）接的是 close()：一樣先提交再關。"""
        self.editor.begin_edit(1, 0)
        self.type_text(self.editor, '白金')
        command = self.editor.window.protocol('WM_DELETE_WINDOW')
        self.assertTrue(command)
        self.editor.window.tk.call(command)
        self.assertTrue(self.editor.closed)
        self.assertEqual(self.table['rows'][1][0], '白金')
        self.assertEqual(self.app.registered, [])

    def test_entry_keys_are_bound(self):
        """編輯框有接上 Enter、Tab、Shift+Tab、Esc 與失去焦點的處理。"""
        self.editor.begin_edit(0, 0)
        entry = self.editor.edit_entry()
        for sequence in ('<Return>', '<Tab>', '<Shift-Tab>', '<Escape>', '<FocusOut>'):
            self.assertTrue(entry.bind(sequence), sequence)

    def test_no_entry_when_the_cell_cannot_be_located(self):
        """畫面上找不到那一格（例如視窗還沒排好）：不開編輯框，暫時的空白列也收掉。"""
        self.editor.cell_bbox = lambda row, col: None
        self.assertFalse(self.editor.begin_edit(3, 0))
        self.assertIsNone(self.editor.editing())
        self.assertFalse(self.editor.tree.exists(table_editor.PHANTOM_IID))
        self.assertFalse(self.editor.begin_edit(0, 0))
        self.assert_untouched()

    def test_real_cell_position_lookup_never_raises(self):
        """真正查詢儲存格位置的函式：回傳 None 或四個整數，視窗隱藏時也不會出錯。"""
        del self.editor.cell_bbox
        for row, col in ((0, 0), (2, 2)):
            box = self.editor.cell_bbox(row, col)
            if box is not None:
                self.assertEqual(len(box), 4)
                self.assertTrue(all(isinstance(value, int) for value in box))
        self.editor.ensure_column_visible(2)
        self.editor.ensure_column_visible(99)


# ---------------------------------------------------------------------------
# 複製與貼上
# ---------------------------------------------------------------------------

class PasteTest(EditorCase):
    """貼上的規則（D-10）：從目前儲存格開始、覆蓋前確認並顯示數量、欄不夠時詢問是否加欄。"""

    def test_overwriting_asks_first_and_shows_the_count(self):
        """會蓋掉有內容的儲存格：先確認並顯示數量；確定後先備份、貼上、存檔一次。"""
        stats = self.editor.paste_text('a\tb\nc\td')
        self.assertEqual(self.dialogs.kinds(), ['askyesno'])
        self.assertIn('4 個', self.dialogs.texts('askyesno')[0])
        self.assertEqual(self.table['rows'], [['a', 'b', ''], ['c', 'd', '稀有'], ['木材', '', '']])
        self.assertEqual(stats['cells_overwritten'], 4)
        self.assertEqual(stats['cells_changed'], 4)
        self.assertEqual(self.app.events, ['backup:貼上', 'save'])
        self.assertEqual(len(self.editor.undo_stack), 1)
        self.assertEqual(self.shown(self.editor, 1), ['c', 'd', '稀有'])
        self.assertEqual(self.editor.selected_rows(), [0, 1])

    def test_declining_the_overwrite_changes_nothing(self):
        """在確認框按「否」：表格不變，不備份、不存檔。"""
        self.dialogs.yesno_default = False
        self.assertIsNone(self.editor.paste_text('a\tb\nc\td'))
        self.assertEqual(self.dialogs.kinds(), ['askyesno'])
        self.assert_untouched()

    def test_pasting_into_blank_cells_needs_no_confirmation(self):
        """貼到空白的儲存格：不必確認，直接貼上。"""
        self.editor.set_current(2, 1)
        stats = self.editor.paste_text('x\ty')
        self.assertEqual(self.dialogs.calls, [])
        self.assertEqual(self.table['rows'][2], ['木材', 'x', 'y'])
        self.assertEqual((stats['cells_changed'], stats['cells_overwritten']), (2, 0))
        self.assertEqual(self.app.saves, 1)
        self.assertEqual(self.app.backups, ['貼上'])

    def test_paste_starts_at_the_current_cell_not_the_first_column(self):
        """貼上從目前的儲存格開始（v2.4 永遠從第 1 欄開始）。"""
        self.editor.set_current(1, 2)
        self.editor.paste_text('很稀有')
        self.assertEqual(self.table['rows'][1], ['鋼鐵', '3', '很稀有'])
        self.assertIn('1 個', self.dialogs.texts('askyesno')[0])

    def test_wider_data_offers_to_add_columns(self):
        """剪貼簿比現有欄數寬：詢問是否自動加欄（說明需要與現有的欄數）；選「是」就加欄後貼上。"""
        self.editor.set_current(0, 2)
        stats = self.editor.paste_text('p\tq\tr')
        self.assertEqual(self.dialogs.kinds(), ['askyesno'])
        question = self.dialogs.texts('askyesno')[0]
        for piece in ('需要 5 欄', '只有 3 欄', '加上 2 欄'):
            self.assertIn(piece, question)
        self.assertEqual(self.table['columns'], COLUMNS + ['新欄位', '新欄位2'])
        self.assertEqual(self.table['rows'][0], ['鐵礦', '10', 'p', 'q', 'r'])
        self.assertEqual(self.table['rows'][1], ['鋼鐵', '3', '稀有', '', ''])
        self.assertEqual(stats['columns_added'], 2)
        self.assertEqual(list(self.editor.tree['columns']), ['c0', 'c1', 'c2', 'c3', 'c4'])
        self.assertEqual(self.app.saves, 1)
        self.assertEqual(self.app.notes_refreshed, 1)

    def test_refusing_extra_columns_cancels_the_paste(self):
        """不想加欄：整個貼上取消，表格不變。"""
        self.dialogs.yesno_default = False
        self.editor.set_current(0, 2)
        self.assertIsNone(self.editor.paste_text('p\tq\tr'))
        self.assertEqual(self.dialogs.kinds(), ['askyesno'])
        self.assert_untouched()

    def test_columns_question_then_overwrite_question(self):
        """又要加欄、又會蓋掉內容：兩個問題各問一次；第二個選「否」時連欄都不會加。"""
        self.editor.set_current(1, 2)
        self.dialogs.yesno_answers = [True, False]
        self.assertIsNone(self.editor.paste_text('p\tq'))
        self.assertEqual(self.dialogs.kinds(), ['askyesno', 'askyesno'])
        self.assertIn('欄位不夠', self.dialogs.texts('askyesno')[0])
        self.assertIn('1 個', self.dialogs.texts('askyesno')[1])
        self.assert_untouched()
        self.dialogs.yesno_answers = [True, True]
        stats = self.editor.paste_text('p\tq')
        self.assertEqual(self.table['rows'][1], ['鋼鐵', '3', 'p', 'q'])
        self.assertEqual((stats['columns_added'], stats['cells_overwritten']), (1, 1))

    def test_identical_content_is_not_saved(self):
        """貼上的內容和原本一樣：不問、不備份、不存檔。"""
        stats = self.editor.paste_text('鐵礦\t10')
        self.assertEqual(stats, {'rows_added': 0, 'columns_added': 0, 'cells_changed': 0, 'cells_overwritten': 0})
        self.assertEqual(self.dialogs.calls, [])
        self.assert_untouched()

    def test_paste_below_the_last_row_adds_rows(self):
        """貼上的列數超過表格：自動補列。"""
        self.editor.set_current(2, 0)
        stats = self.editor.paste_text('A\nB\nC\n')
        self.assertEqual(self.table['rows'], [ROWS[0], ROWS[1], ['A', '', ''], ['B', '', ''], ['C', '', '']])
        self.assertEqual(stats['rows_added'], 2)
        self.assertEqual(self.editor.selected_rows(), [2, 3, 4])
        self.assertEqual(self.app.saves, 1)

    def test_nothing_to_paste(self):
        """沒有可以貼上的文字：只提示。"""
        self.assertIsNone(self.editor.paste_text(''))
        self.assertEqual(self.dialogs.kinds(), ['showinfo'])
        self.assert_untouched()

    def test_excel_style_quoted_cells(self):
        """Excel 複製含換行的儲存格會用雙引號包住：貼進來是一格含換行的內容。"""
        self.editor.paste_text('"第一行\n第二行"\t尾巴', 'append')
        self.assertEqual(self.table['rows'][3], ['第一行\n第二行', '尾巴', ''])

    def test_paste_as_new_rows(self):
        """「貼上為新列」：加在最後成為新列，不管目前在哪一格；不必確認、不必備份，存檔一次。"""
        self.editor.set_current(1, 2)
        stats = self.editor.paste_text('a\tb\nc', 'append')
        self.assertEqual(self.table['rows'], ROWS + [['a', 'b', ''], ['c', '', '']])
        self.assertEqual(stats['rows_added'], 2)
        self.assertEqual(self.dialogs.calls, [])
        self.assertEqual(self.app.events, ['save'])
        self.assertEqual(self.editor.selected_rows(), [3, 4])
        self.assertEqual(self.editor.undo_stack[-1][0], '貼上為新列')

    def test_paste_as_new_rows_can_add_columns_too(self):
        """貼上為新列時資料比較寬：同樣先問要不要加欄。"""
        self.editor.paste_text('1\t2\t3\t4', 'append')
        self.assertEqual(self.dialogs.kinds(), ['askyesno'])
        self.assertEqual(len(self.table['columns']), 4)
        self.assertEqual(self.table['rows'][3], ['1', '2', '3', '4'])
        self.assertEqual(self.table['rows'][0], ROWS[0] + [''])

    def test_unknown_mode_is_an_error(self):
        """不支援的貼上方式會丟錯，表格不變。"""
        with self.assertRaises(ValueError):
            self.editor.paste_rows([['a']], 'sideways')
        self.assert_untouched()

    def test_paste_from_the_clipboard(self):
        """Ctrl+V 讀剪貼簿的文字貼上；剪貼簿沒有文字時只提示。"""
        self.clipboard = ''
        self.assertIsNone(self.editor.paste_from_clipboard())
        self.assertEqual(self.dialogs.kinds(), ['showinfo'])
        self.clipboard = '銅礦'
        self.editor.set_current(2, 1)
        self.assertEqual(self.editor.on_key_paste(event()), 'break')
        self.assertEqual(self.table['rows'][2], ['木材', '銅礦', ''])

    def test_ctrl_shift_v_pastes_as_new_rows(self):
        """Ctrl+Shift+V 與「貼上為新列」按鈕都是加在最後。"""
        self.clipboard = '甲\t乙'
        self.assertEqual(self.editor.on_key_paste(event(state=SHIFT | 0x4)), 'break')
        self.assertEqual(self.table['rows'][3], ['甲', '乙', ''])
        self.editor.paste_as_new_rows()
        self.assertEqual(len(self.table['rows']), 5)
        self.assertEqual(self.table['rows'][:3], ROWS)

    def test_copy_text_for_one_row_is_the_current_cell(self):
        """只選一列時，複製的是目前的儲存格。"""
        self.editor.set_current(1, 2)
        self.assertEqual(self.editor.copy_text(), '稀有')
        self.editor.set_current(1, 0)
        self.assertEqual(self.editor.copy_text(), '鋼鐵')

    def test_copy_text_for_many_rows_is_whole_rows(self):
        """選取多列時，複製的是整列（Tab 分隔、每列一行）。"""
        self.editor.tree.selection_set(['0', '1'])
        self.assertEqual(self.editor.copy_text(), '鐵礦\t10\t\n鋼鐵\t3\t稀有\n')

    def test_copy_puts_the_text_on_the_clipboard(self):
        """Ctrl+C 把文字放進剪貼簿（這裡是假的剪貼簿）；表格沒有資料時不複製。"""
        self.editor.set_current(0, 0)
        self.assertEqual(self.editor.on_key_copy(event()), 'break')
        self.editor.select_all()
        self.assertTrue(self.editor.copy_selection())
        self.assertEqual(self.copied, ['鐵礦', table_ops.rows_as_text(self.table, [0, 1, 2])])
        self.assertEqual(self.app.saves, 0)
        empty = self.open(self.make_table(rows=[]))
        self.assertIsNone(empty.copy_text())
        self.assertFalse(empty.copy_selection())
        self.assertEqual(len(self.copied), 2)

    def test_copied_rows_can_be_pasted_back(self):
        """複製出去的多列文字，貼上為新列之後和原本的列一模一樣（含換行與 Tab 的內容也一樣）。"""
        self.editor.commit_cell(0, 2, '有\n換行\t和Tab')
        self.editor.select_all()
        text = self.editor.copy_text()
        self.editor.paste_text(text, 'append')
        self.assertEqual(self.table['rows'][3:], self.table['rows'][:3])

    def test_default_clipboard_methods(self):
        """預設的剪貼簿方法：寫入是先清空再放文字；讀不到文字時回傳空字串。"""
        editor = table_editor.TableEditor(self.app, self.make_table())
        self.addCleanup(self.destroy_window, editor.window)
        with mock.patch.object(tk.Misc, 'clipboard_clear') as clear, \
                mock.patch.object(tk.Misc, 'clipboard_append') as append:
            editor.set_clipboard('文字')
        clear.assert_called_once_with()
        append.assert_called_once_with('文字')
        with mock.patch.object(tk.Misc, 'clipboard_get', return_value='來自剪貼簿'):
            self.assertEqual(editor.get_clipboard(), '來自剪貼簿')
        with mock.patch.object(tk.Misc, 'clipboard_get', side_effect=tk.TclError('empty')):
            self.assertEqual(editor.get_clipboard(), '')


# ---------------------------------------------------------------------------
# CSV
# ---------------------------------------------------------------------------

class CsvTest(EditorCase):
    """匯入與匯出 CSV（D-30）。"""

    def test_import_appends_rows_and_skips_its_own_header(self):
        """匯入的內容加在最後；第一列如果就是這張表的欄名，不會變成一筆資料。只存檔一次。"""
        stats = self.editor.import_csv_text('名稱,數量,備註\n銅礦,5,\n"含,逗號",1,"兩\n行"\n')
        self.assertEqual(self.table['rows'], ROWS + [['銅礦', '5', ''], ['含,逗號', '1', '兩\n行']])
        self.assertEqual(stats['rows_added'], 2)
        self.assertEqual(self.app.saves, 1)
        self.assertEqual(self.app.backups, [])
        self.assertEqual(self.dialogs.calls, [])
        self.assertEqual(self.editor.undo_stack[-1][0], '匯入 CSV')

    def test_import_with_a_different_header_keeps_every_row(self):
        """第一列和欄名不同時，每一列都當成資料匯入（不會偷偷丟掉第一列）。"""
        self.editor.import_csv_text('品名,數量\n銅礦,5\n')
        self.assertEqual(self.table['rows'][3:], [['品名', '數量', ''], ['銅礦', '5', '']])

    def test_import_wider_than_the_table_asks_about_columns(self):
        """匯入的資料比較寬：問要不要加欄；選「否」就不匯入。"""
        self.dialogs.yesno_answers = [False]
        self.assertIsNone(self.editor.import_csv_text('1,2,3,4\n'))
        self.assert_untouched()
        self.dialogs.yesno_answers = [True]
        stats = self.editor.import_csv_text('1,2,3,4\n')
        self.assertEqual(stats['columns_added'], 1)
        self.assertEqual(self.table['rows'][3], ['1', '2', '3', '4'])

    def test_import_without_rows_only_hints(self):
        """檔案是空的，或只有欄名那一列：提示沒有資料可以匯入。"""
        for text in ('', '\n\n', '名稱,數量,備註\n'):
            self.dialogs.calls.clear()
            self.assertIsNone(self.editor.import_csv_text(text), repr(text))
            self.assertEqual(self.dialogs.kinds(), ['showinfo'])
        self.assert_untouched()

    def test_import_of_unreadable_content_warns(self):
        """內容無法解析（這裡用超過上限的超長欄位）：顯示「匯入失敗」，表格不變。"""
        self.assertIsNone(self.editor.import_csv_text('"' + 'x' * 200000 + '"\n'))
        self.assertEqual(self.dialogs.kinds(), ['showwarning'])
        self.assertIn('匯入失敗', self.dialogs.all_text())
        self.assert_untouched()

    def test_import_from_a_file(self):
        """「匯入 CSV」：選檔案後匯入（UTF-8 加 BOM 與 Big5 都可以）。"""
        utf8 = self.base / 'utf8.csv'
        utf8.write_bytes('名稱,數量,備註\n銅礦,5,\n'.encode('utf-8-sig'))
        self.dialogs.open_path = str(utf8)
        self.editor.import_csv()
        big5 = self.base / 'big5.csv'
        big5.write_bytes('銀礦,7,亮晶晶\n'.encode('cp950'))
        self.dialogs.open_path = str(big5)
        self.editor.import_csv()
        self.assertEqual(self.table['rows'][3:], [['銅礦', '5', ''], ['銀礦', '7', '亮晶晶']])
        self.assertEqual(self.app.saves, 2)

    def test_import_cancelled_or_unreadable_file(self):
        """沒有選檔案就什麼都不做；檔案讀不到時顯示「匯入失敗」。"""
        self.dialogs.open_path = ''
        self.assertIsNone(self.editor.import_csv())
        self.assertEqual(self.dialogs.kinds(), ['askopenfilename'])
        self.dialogs.open_path = str(self.base / 'missing.csv')
        self.assertIsNone(self.editor.import_csv())
        self.assertEqual(self.dialogs.kinds()[-1], 'showwarning')
        self.assertIn('匯入失敗', self.dialogs.all_text())
        self.assert_untouched()

    def test_export_goes_through_the_app(self):
        """「匯出 CSV」：選好位置後交給 App 匯出（失敗訊息由 App 顯示）；沒有選位置就不匯出。"""
        self.dialogs.save_path = ''
        self.assertFalse(self.editor.export_csv())
        self.assertEqual(self.app.exports, [])
        target = str(self.base / 'out.csv')
        self.dialogs.save_path = target
        self.assertTrue(self.editor.export_csv())
        self.assertEqual(len(self.app.exports), 1)
        table, path, parent = self.app.exports[0]
        self.assertIs(table, self.table)
        self.assertEqual(path, target)
        self.assertIs(parent, self.editor.window)
        self.app.export_result = False
        self.assertFalse(self.editor.export_csv())
        self.assertEqual(self.app.saves, 0)

    def test_export_commits_the_entry_first(self):
        """匯出之前先提交輸入中的那一格，匯出的才是最新的內容。"""
        self.fixed_bbox(self.editor)
        self.editor.begin_edit(0, 0)
        self.type_text(self.editor, '銅礦')
        self.dialogs.save_path = str(self.base / 'out.csv')
        self.editor.export_csv()
        self.assertEqual(self.table['rows'][0][0], '銅礦')
        self.assertIsNone(self.editor.editing())

    def test_exported_file_can_be_imported_again(self):
        """用 table_ops 匯出的文字再匯入：欄名那一列被略過，資料列原樣回來。"""
        text = table_ops.to_csv_text(self.table)
        self.editor.import_csv_text(text)
        self.assertEqual(self.table['rows'], ROWS + ROWS)


# ---------------------------------------------------------------------------
# 復原
# ---------------------------------------------------------------------------

class UndoTest(EditorCase):
    """復原（Ctrl+Z）：每一步是一次完整的操作，最多保留 20 步。"""

    def test_every_kind_of_operation_can_be_undone(self):
        """每一種會改資料的操作都能復原回原本的樣子，而且復原本身存檔一次。"""
        self.dialogs.yesno_default = True
        operations = [
            lambda: self.editor.commit_cell(0, 0, '銅礦'),
            lambda: self.editor.commit_cell(3, 1, '新列'),
            lambda: self.editor.add_rows(2),
            lambda: self.editor.add_rows(1, 0),
            lambda: self.editor.delete_rows([0, 2], confirm=False),
            lambda: self.editor.add_column('價格', 1),
            lambda: self.editor.rename_column(2, '說明'),
            lambda: self.editor.delete_column(1, confirm=False),
            lambda: self.editor.move_column(2, -2),
            lambda: self.editor.paste_text('a\tb\tc\td\ne\tf'),
            lambda: self.editor.paste_text('甲\t乙', 'append'),
            lambda: self.editor.import_csv_text('1,2,3\n4,5,6\n'),
        ]
        for number, operation in enumerate(operations):
            operation()
            self.assertNotEqual((self.table['columns'], self.table['rows']), (COLUMNS, ROWS), number)
            saves = self.app.saves
            self.assertTrue(self.editor.undo(), number)
            self.assertEqual(self.table['columns'], COLUMNS, number)
            self.assertEqual(self.table['rows'], ROWS, number)
            self.assertEqual(self.app.saves, saves + 1, number)
            self.assertEqual(self.editor.undo_stack, [], number)
            self.assertEqual(list(self.editor.tree['columns']), ['c0', 'c1', 'c2'], number)
            self.assertEqual([self.shown(self.editor, row) for row in range(3)], ROWS, number)

    def test_undo_goes_back_one_operation_at_a_time(self):
        """連續幾次操作，復原是一步一步倒回去（後做的先復原）。"""
        self.editor.commit_cell(0, 0, '銅礦')
        after_first = self.state()
        self.editor.add_column('價格')
        after_second = self.state()
        self.editor.delete_rows([1], confirm=False)
        self.assertTrue(self.editor.undo())
        self.assertEqual(self.state(), after_second)
        self.assertTrue(self.editor.undo())
        self.assertEqual(self.state(), after_first)
        self.assertTrue(self.editor.undo())
        self.assertEqual(self.state(), (COLUMNS, ROWS))
        self.assertFalse(self.editor.undo())

    def test_nothing_to_undo(self):
        """沒有可以復原的操作：回傳 False，不存檔，狀態列有說明。"""
        self.assertFalse(self.editor.undo())
        self.assertIn('沒有可以復原', self.editor.note_var.get())
        self.assert_untouched()

    def test_only_the_last_twenty_steps_are_kept(self):
        """做了 25 次修改：只留最近 20 步，復原 20 次之後就沒有了。"""
        for number in range(25):
            self.assertTrue(self.editor.commit_cell(0, 0, '值' + str(number)))
        self.assertEqual(len(self.editor.undo_stack), table_editor.UNDO_LIMIT)
        self.assertEqual(table_editor.UNDO_LIMIT, 20)
        for _step in range(20):
            self.assertTrue(self.editor.undo())
        self.assertEqual(self.table['rows'][0][0], '值4')
        self.assertFalse(self.editor.undo())
        self.assertEqual(self.app.saves, 45)

    def test_operations_that_change_nothing_leave_no_undo_step(self):
        """沒有改到資料的操作（內容相同、被取消、被拒絕）不會佔用復原紀錄。"""
        self.dialogs.yesno_default = False
        self.editor.commit_cell(0, 0, '鐵礦')
        self.editor.rename_column(0, '名稱')
        self.editor.move_column(0, -1)
        self.editor.delete_rows([0])
        self.editor.delete_column(0)
        self.editor.paste_text('鐵礦')
        self.editor.add_column('名稱')
        self.assert_untouched()

    def test_undo_key(self):
        """Ctrl+Z 接的是復原。"""
        self.editor.commit_cell(0, 0, '銅礦')
        self.assertEqual(self.editor.on_key_undo(event()), 'break')
        self.assertEqual(self.table['rows'], ROWS)

    def test_column_widths_survive_an_undo(self):
        """復原之後欄寬盡量維持：同名的欄沿用原本的寬度，改名被復原的欄沿用同位置的寬度。"""
        tree = self.editor.tree
        tree.column('c1', width=222)
        self.editor.rename_column(1, '庫存')
        self.editor.undo()
        self.assertEqual(int(tree.column('c1', 'width')), 222)
        self.editor.delete_column(0, confirm=False)
        self.assertEqual(int(tree.column('c0', 'width')), 222)
        self.editor.undo()
        self.assertEqual(self.table['columns'], COLUMNS)
        self.assertEqual(int(tree.column('c1', 'width')), 222)
        self.assertEqual(int(tree.column('c0', 'width')), table_editor.default_column_width('名稱'))
        self.assertEqual(self.editor.widths_after_restore(['甲', '乙'], [150, 160]),
                         [table_editor.default_column_width(name) for name in COLUMNS])

    def test_undo_does_not_share_data_with_the_table(self):
        """復原紀錄是獨立的複本：之後再改表格不會改到紀錄，復原兩次不同的操作各自正確。"""
        self.editor.commit_cell(0, 0, '銅礦')
        self.editor.commit_cell(0, 0, '銀礦')
        self.table['rows'][1][0] = '直接改'
        self.editor.undo()
        self.assertEqual(self.table['rows'][0][0], '銅礦')
        self.assertEqual(self.table['rows'][1][0], '鋼鐵')
        self.editor.undo()
        self.assertEqual(self.table['rows'], ROWS)


# ---------------------------------------------------------------------------
# 存檔與「尚未儲存」
# ---------------------------------------------------------------------------

class SaveTest(EditorCase):
    """一次操作只存一次、沒變不存、破壞性操作先備份、存檔失敗時標示「尚未儲存」。"""

    def test_one_save_per_operation(self):
        """每一種會改資料的操作都剛好存檔一次。"""
        operations = [
            ('改儲存格', lambda: self.editor.commit_cell(0, 0, '銅礦')),
            ('新增一列', lambda: self.editor.add_row()),
            ('新增多列', lambda: self.editor.add_rows(50)),
            ('插入列', lambda: self.editor.insert_row()),
            ('刪除多列', lambda: self.editor.delete_rows(range(3, 40), confirm=False)),
            ('新增欄', lambda: self.editor.add_column('價格')),
            ('改欄名', lambda: self.editor.rename_column(3, '單價')),
            ('搬欄', lambda: self.editor.move_column(3, -1)),
            ('刪除欄', lambda: self.editor.delete_column(2, confirm=False)),
            ('覆蓋貼上', lambda: self.editor.paste_text('1\t2\t3\n4\t5\t6\n7\t8\t9')),
            ('貼上為新列', lambda: self.editor.paste_text('a\nb\nc', 'append')),
            ('匯入', lambda: self.editor.import_csv_text('x,y,z\n' * 30)),
            ('復原', lambda: self.editor.undo()),
        ]
        for name, operation in operations:
            saves = self.app.saves
            operation()
            self.assertEqual(self.app.saves, saves + 1, name)

    def test_backup_comes_before_the_save_only_for_destructive_operations(self):
        """刪除列、刪除欄、覆蓋貼上會先做操作前備份（在存檔之前）；其他操作不做備份。"""
        self.editor.add_rows(1)
        self.editor.add_column('價格')
        self.editor.rename_column(0, '品名')
        self.editor.move_column(0, 1)
        self.editor.commit_cell(0, 0, '9')
        self.editor.paste_text('甲', 'append')
        self.editor.undo()
        self.assertEqual(self.app.backups, [])
        self.app.events.clear()
        self.editor.delete_rows([0], confirm=False)
        self.editor.delete_column(0, confirm=False)
        self.editor.paste_text('覆蓋')
        self.assertEqual(self.app.events, ['backup:刪除列', 'save', 'backup:刪除欄', 'save', 'backup:貼上', 'save'])

    def test_column_changes_refresh_the_main_list_cell_changes_do_not(self):
        """欄位有變才請主視窗重整筆記頁的清單（清單顯示的是欄名）；改儲存格、加列不會去動它。"""
        self.editor.commit_cell(0, 0, '銅礦')
        self.editor.add_rows(2)
        self.editor.delete_rows([4], confirm=False)
        self.assertEqual(self.app.notes_refreshed, 0)
        self.assertEqual(self.app.search_refreshed, 3)
        self.editor.rename_column(0, '品名')
        self.editor.add_column('價格')
        self.assertEqual(self.app.notes_refreshed, 2)

    def test_failed_save_is_shown_as_not_saved(self):
        """存檔失敗（app.save() 回傳 False）：狀態列與視窗標題標示「尚未儲存」，修改仍留在表格裡、仍可復原。"""
        self.assertEqual(self.editor.unsaved_var.get(), '')
        self.app.save_result = False
        self.assertTrue(self.editor.commit_cell(0, 0, '銅礦'))
        self.assertTrue(self.editor.unsaved)
        self.assertTrue(self.editor.is_unsaved())
        self.assertEqual(self.editor.unsaved_var.get(), table_editor.UNSAVED_TEXT)
        self.assertIn('尚未儲存', self.editor.unsaved_var.get())
        self.assertEqual(self.editor.window.title(), '表格：素材表（尚未儲存）')
        self.assertEqual(self.table['rows'][0][0], '銅礦')
        self.assertEqual(len(self.editor.undo_stack), 1)
        self.assertEqual(self.editor.unsaved_label.winfo_manager(), 'pack')

    def test_indicator_clears_after_a_successful_save(self):
        """之後存檔成功（下一次操作，或按提示重試）：「尚未儲存」的標示消失。"""
        self.app.save_result = False
        self.editor.commit_cell(0, 0, '銅礦')
        self.assertFalse(self.editor.retry_save())
        self.assertEqual(self.editor.unsaved_var.get(), table_editor.UNSAVED_TEXT)
        self.app.save_result = True
        self.editor.on_unsaved_clicked(event())
        self.assertFalse(self.editor.unsaved)
        self.assertEqual(self.editor.unsaved_var.get(), '')
        self.assertEqual(self.editor.window.title(), '表格：素材表')
        self.app.save_result = False
        self.editor.add_row()
        self.assertTrue(self.editor.unsaved)
        self.app.save_result = True
        self.editor.add_row()
        self.assertFalse(self.editor.unsaved)
        self.assertEqual(self.editor.unsaved_var.get(), '')

    def test_clicking_the_indicator_does_nothing_when_everything_is_saved(self):
        """沒有尚未儲存的修改時，按那個位置不會多存一次。"""
        self.editor.on_unsaved_clicked(event())
        self.assertEqual(self.app.saves, 0)

    def test_indicator_follows_saves_made_elsewhere(self):
        """別的地方存檔成功或失敗之後（App 會通知），這個視窗的標示跟著更新。"""
        self.app.unsaved = True
        self.editor.refresh_save_state()
        self.assertEqual(self.editor.unsaved_var.get(), table_editor.UNSAVED_TEXT)
        self.assertIn('尚未儲存', self.editor.window.title())
        self.app.unsaved = False
        self.editor.refresh_save_state()
        self.assertEqual(self.editor.unsaved_var.get(), '')
        self.assertEqual(self.editor.window.title(), '表格：素材表')

    def test_a_new_editor_shows_an_already_unsaved_state(self):
        """開啟編輯器時如果 App 本來就有還沒存進磁碟的修改，一開始就標示出來。"""
        self.app.unsaved = True
        editor = self.open(self.make_table())
        self.assertEqual(editor.unsaved_var.get(), table_editor.UNSAVED_TEXT)

    def test_app_without_an_unsaved_flag(self):
        """App 沒有提供 unsaved 時，以編輯器自己最近一次存檔的結果為準。"""
        del self.app.unsaved
        self.app.save = lambda: False
        self.editor.commit_cell(0, 0, '銅礦')
        self.assertTrue(self.editor.is_unsaved())
        self.assertEqual(self.editor.unsaved_var.get(), table_editor.UNSAVED_TEXT)

    def test_update_title_follows_the_table_name(self):
        """主視窗改了表格名稱之後呼叫 update_title：標題換成新名稱。"""
        self.table['name'] = '新的名稱'
        self.editor.update_title()
        self.assertEqual(self.editor.window.title(), '表格：新的名稱')

    def test_app_without_optional_refresh_methods(self):
        """App 沒有 refresh_notes／refresh_search 也可以用（它們是選用的）。"""
        bare = types.SimpleNamespace(
            root=self.app.root, save=lambda: True, backup_before=lambda tag: True,
            register_table_editor=lambda editor: None, unregister_table_editor=lambda editor: None,
            export_table_to=lambda table, path, parent=None: True)
        table = self.make_table()
        editor = self.quiet(table_editor.TableEditor(bare, table))
        self.assertTrue(editor.commit_cell(0, 0, '銅礦'))
        self.assertEqual(editor.add_column('價格'), 3)
        self.assertFalse(editor.is_unsaved())
        editor.close()


# ---------------------------------------------------------------------------
# 選取與方向鍵
# ---------------------------------------------------------------------------

class SelectionTest(EditorCase):
    """多選：Ctrl+A、Shift+方向鍵，以及方向鍵移動目前的儲存格。"""

    def test_first_row_is_selected_when_opened(self):
        """開啟時選取第一列，目前的儲存格在左上角。"""
        self.assertEqual(self.editor.selected_rows(), [0])
        self.assertEqual((self.editor.current_row, self.editor.current_col), (0, 0))

    def test_select_all(self):
        """Ctrl+A 選取所有列。"""
        self.assertEqual(self.editor.on_key_select_all(event()), 'break')
        self.assertEqual(self.editor.selected_rows(), [0, 1, 2])
        self.assertEqual(self.editor.select_all(), 3)
        self.assertIn('已選取 3 列', self.editor.status_var.get())

    def test_shift_arrows_extend_the_selection(self):
        """Shift+下把選取往下延伸，Shift+上縮回來；到邊界就停住。"""
        self.assertEqual(self.editor.extend_selection(1), [0, 1])
        self.assertEqual(self.editor.extend_selection(1), [0, 1, 2])
        self.assertEqual(self.editor.extend_selection(1), [0, 1, 2])
        self.assertEqual(self.editor.selected_rows(), [0, 1, 2])
        self.assertEqual(self.editor.extend_selection(-1), [0, 1])
        self.assertEqual(self.editor.selected_rows(), [0, 1])
        self.assertEqual(self.editor.current_row, 1)

    def test_shift_arrows_extend_upwards_from_the_anchor(self):
        """從下面往上延伸：起點固定在一開始的那一列。"""
        self.editor.set_current(2, 0)
        self.assertEqual(self.editor.extend_selection(-1), [1, 2])
        self.assertEqual(self.editor.extend_selection(-1), [0, 1, 2])
        self.assertEqual(self.editor.extend_selection(1), [1, 2])
        self.assertEqual(self.editor.anchor_row, 2)

    def test_extend_selection_on_an_empty_table(self):
        """沒有任何列時延伸選取不做事。"""
        editor = self.open(self.make_table(rows=[]))
        self.assertEqual(editor.extend_selection(1), [])

    def test_arrow_keys_move_the_current_cell(self):
        """方向鍵移動目前的儲存格（上下換列並只選那一列，左右換欄），到邊界就停住。"""
        self.assertEqual(self.editor.move_current(1, 0), (1, 0))
        self.assertEqual(self.editor.selected_rows(), [1])
        self.assertEqual(self.editor.move_current(0, 1), (1, 1))
        self.assertEqual(self.editor.move_current(5, 5), (2, 2))
        self.assertEqual(self.editor.move_current(-9, -9), (0, 0))
        self.assertEqual(self.editor.selected_rows(), [0])
        self.assertEqual(self.app.saves, 0)

    def test_key_handler_translates_arrows(self):
        """按鍵處理函式：方向鍵移動，Shift+上下延伸選取，其他按鍵不處理。"""
        self.assertEqual(self.editor.on_key_move(event(keysym='Down')), 'break')
        self.assertEqual(self.editor.current_row, 1)
        self.assertEqual(self.editor.on_key_move(event(keysym='Right')), 'break')
        self.assertEqual(self.editor.current_col, 1)
        self.assertEqual(self.editor.on_key_move(event(keysym='Down', state=SHIFT)), 'break')
        self.assertEqual(self.editor.selected_rows(), [1, 2])
        self.assertEqual(self.editor.on_key_move(event(keysym='Up', state=SHIFT)), 'break')
        self.assertEqual(self.editor.selected_rows(), [1])
        self.assertEqual(self.editor.on_key_move(event(keysym='Left', state=SHIFT)), 'break')
        self.assertEqual(self.editor.current_col, 0)
        self.assertIsNone(self.editor.on_key_move(event(keysym='Home')))

    def test_selection_change_updates_the_current_row_and_status(self):
        """用滑鼠改變選取之後：目前的列跟著選取走，狀態列的選取列數更新。"""
        self.editor.tree.selection_set(['1', '2'])
        self.editor.tree.focus('2')
        self.editor.on_select(event())
        self.assertEqual(self.editor.current_row, 2)
        self.assertIn('已選取 2 列', self.editor.status_var.get())
        self.editor.tree.selection_set(())
        self.editor.on_select(event())
        self.assertIn('已選取 0 列', self.editor.status_var.get())

    def test_select_rows_ignores_positions_outside_the_table(self):
        """指定選取時，不存在的位置直接略過。"""
        self.editor.select_rows([1, 7, -3, 1])
        self.assertEqual(self.editor.selected_rows(), [1])
        self.editor.select_rows([])
        self.assertEqual(self.editor.selected_rows(), [])

    def test_keys_are_bound_on_the_grid(self):
        """格線有接上規格列出的快捷鍵與滑鼠事件。"""
        sequences = ['<Return>', '<F2>', '<Delete>', '<Control-a>', '<Control-c>', '<Control-v>',
                     '<Control-V>', '<Control-z>', '<Up>', '<Down>', '<Left>', '<Right>',
                     '<Double-Button-1>', '<Button-3>', '<Button-1>', '<MouseWheel>', '<Configure>']
        for sequence in sequences:
            self.assertTrue(self.editor.tree.bind(sequence), sequence)


# ---------------------------------------------------------------------------
# 滑鼠與右鍵選單
# ---------------------------------------------------------------------------

class MouseTest(EditorCase):
    """滑鼠事件只負責轉成操作（位置的判斷用假的 locate 取代，不靠畫面座標）。"""

    def at(self, region, row, col):
        """讓接下來的滑鼠事件都「按在」指定的位置。"""
        self.editor.locate = lambda x, y: (region, row, col)

    def capture_menu(self):
        """把彈出選單換成只記錄內容，回傳記錄用的清單。"""
        posted = []
        self.editor.post_menu = lambda items, shown_event: posted.append(items)
        return posted

    def test_click_on_a_cell_sets_the_current_cell(self):
        """按一下儲存格：目前的儲存格移過去；選取交給元件原本的行為（所以回傳 None）。"""
        self.at('cell', 2, 1)
        self.assertIsNone(self.editor.on_click(event()))
        self.assertEqual((self.editor.current_row, self.editor.current_col), (2, 1))
        self.assertEqual(self.editor.anchor_row, 2)
        self.assertEqual(str(self.editor.tree.heading('c1', 'text')), table_editor.CURRENT_MARK + '數量')
        self.assertIn('第 3 列・欄「數量」', self.editor.status_var.get())

    def test_shift_click_keeps_the_anchor(self):
        """Shift+點選：延伸選取的起點不變。"""
        self.at('cell', 2, 0)
        self.editor.on_click(event(state=SHIFT))
        self.assertEqual(self.editor.anchor_row, 0)
        self.assertEqual(self.editor.current_row, 2)

    def test_click_on_a_heading_picks_the_current_column(self):
        """按一下標題：把那一欄當成目前欄（之後「重新命名欄」「刪除欄」就是對它）。"""
        self.at('heading', None, 2)
        self.editor.on_click(event())
        self.assertEqual(self.editor.current_col, 2)
        self.assertEqual(self.editor.current_row, 0)

    def test_click_commits_the_entry(self):
        """按格線的任何地方之前，輸入中的那一格先提交。"""
        self.fixed_bbox(self.editor)
        self.editor.begin_edit(0, 0)
        self.type_text(self.editor, '銅礦')
        self.at('nothing', None, None)
        self.editor.on_click(event())
        self.assertEqual(self.table['rows'][0][0], '銅礦')
        self.assertIsNone(self.editor.editing())

    def test_double_click_on_a_heading_renames_the_column(self):
        """雙擊標題等於重新命名那一欄。"""
        self.at('heading', None, 1)
        self.dialogs.string_answers = ['庫存']
        self.assertEqual(self.editor.on_double_click(event()), 'break')
        self.assertEqual(self.table['columns'], ['名稱', '庫存', '備註'])
        self.assertEqual(self.table['rows'], ROWS)
        self.assertEqual(self.editor.current_col, 1)

    def test_double_click_on_a_cell_opens_the_entry(self):
        """雙擊儲存格開啟編輯框。"""
        self.fixed_bbox(self.editor)
        self.at('cell', 1, 2)
        self.assertEqual(self.editor.on_double_click(event()), 'break')
        self.assertEqual(self.editor.editing(), (1, 2))
        self.assertEqual(self.editor.edit_entry().get(), '稀有')

    def test_double_click_elsewhere_is_left_alone(self):
        """雙擊欄與欄之間的分隔線或空白處：不處理。"""
        for region in ('separator', 'nothing'):
            self.at(region, None, 1)
            self.assertIsNone(self.editor.on_double_click(event()))
        self.assertIsNone(self.editor.editing())
        self.assert_untouched()

    def test_right_click_on_a_heading_offers_column_operations(self):
        """在標題上按右鍵：選單有該欄的重新命名、左右插入、搬移與刪除。"""
        posted = self.capture_menu()
        self.at('heading', None, 1)
        self.assertEqual(self.editor.on_right_click(event()), 'break')
        labels = [item[0] for item in posted[0] if item]
        self.assertEqual(labels, ['重新命名欄「數量」…', '在左邊插入欄…', '在右邊插入欄…', '欄左移', '欄右移',
                                  '刪除欄「數量」'])
        self.assertEqual(self.editor.current_col, 1)

    def test_heading_menu_actions_work_on_that_column(self):
        """標題選單的每個項目都是對「那一欄」操作。"""
        actions = dict(item for item in self.editor.heading_menu_items(1) if item)
        self.dialogs.string_answers = ['庫存', '左', '右']
        actions['重新命名欄「數量」…']()
        self.assertEqual(self.table['columns'], ['名稱', '庫存', '備註'])
        actions['在左邊插入欄…']()
        self.assertEqual(self.table['columns'], ['名稱', '左', '庫存', '備註'])
        self.editor.undo()
        actions['在右邊插入欄…']()
        self.assertEqual(self.table['columns'], ['名稱', '庫存', '右', '備註'])
        self.editor.undo()
        actions['欄右移']()
        self.assertEqual(self.table['columns'], ['名稱', '備註', '庫存'])
        self.editor.undo()
        actions['欄左移']()
        self.assertEqual(self.table['columns'], ['庫存', '名稱', '備註'])
        self.editor.undo()
        actions['刪除欄「數量」']()
        self.assertEqual(self.table['columns'], ['名稱', '備註'])

    def test_right_click_on_a_cell_offers_row_and_column_operations(self):
        """在儲存格上按右鍵：選單有列的操作，也有那一欄的操作；按到的列沒被選取時改選它。"""
        posted = self.capture_menu()
        self.at('cell', 2, 1)
        self.assertEqual(self.editor.on_right_click(event()), 'break')
        labels = [item[0] for item in posted[0] if item]
        for wanted in ('編輯儲存格（F2）', '複製（Ctrl+C）', '貼上（Ctrl+V）', '貼上為新列（Ctrl+Shift+V）',
                       '在上方插入列', '在下方插入列', '新增多列…', '刪除選取列（Delete）',
                       '重新命名欄「數量」…', '在左邊插入欄…', '在右邊插入欄…', '欄左移', '欄右移',
                       '刪除欄「數量」'):
            self.assertIn(wanted, labels)
        self.assertEqual(self.editor.selected_rows(), [2])
        self.assertEqual((self.editor.current_row, self.editor.current_col), (2, 1))

    def test_right_click_inside_a_multi_selection_keeps_it(self):
        """在已經選取的多列裡按右鍵：多選保留（才能接著按「刪除選取列」）。"""
        self.capture_menu()
        self.editor.select_all()
        self.at('cell', 1, 0)
        self.editor.on_right_click(event())
        self.assertEqual(self.editor.selected_rows(), [0, 1, 2])
        self.assertEqual(self.editor.current_row, 1)

    def test_cell_menu_actions(self):
        """儲存格選單的項目會執行對應的操作（這裡試插入列與刪除選取列）。"""
        self.editor.set_current(1, 2)
        actions = dict(item for item in self.editor.cell_menu_items() if item)
        actions['在下方插入列']()
        self.assertEqual(self.table['rows'][2], ['', '', ''])
        actions['在上方插入列']()
        self.assertEqual(len(self.table['rows']), 5)
        self.editor.tree.selection_set(['0'])
        actions['刪除選取列（Delete）']()
        self.assertEqual(len(self.table['rows']), 4)
        self.dialogs.string_answers = ['說明']
        actions['重新命名欄「備註」…']()
        self.assertEqual(self.table['columns'][2], '說明')

    def test_build_menu_creates_a_popup_with_separators(self):
        """選單內容會做成真正的彈出選單（含分隔線）；再建一次時上一個會被銷毀。"""
        items = self.editor.heading_menu_items(0)
        menu = self.editor.build_menu(items)
        self.assertIsInstance(menu, tk.Menu)
        self.assertEqual(menu.index('end'), len(items) - 1)
        self.assertEqual(menu.type(1), 'separator')
        self.assertEqual(menu.entrycget(0, 'label'), '重新命名欄「名稱」…')
        menu.invoke(menu.index('end') - 2)
        self.assertEqual(self.table['columns'], ['數量', '名稱', '備註'])
        again = self.editor.build_menu(self.editor.cell_menu_items())
        self.assertFalse(menu.winfo_exists())
        self.assertTrue(again.winfo_exists())

    def test_real_tk_events_reach_the_handlers(self):
        """由 Tk 真的送出滑鼠事件（視窗仍然隱藏）：綁定有接到處理函式，座標也正確傳進來；
        格線大小改變與滾輪事件會先提交編輯框。"""
        seen = []

        def locate(x, y):
            """記下收到的座標，並假裝按在第 3 列第 2 欄。"""
            seen.append((x, y))
            return ('cell', 2, 1)

        self.editor.locate = locate
        posted = self.capture_menu()
        self.fixed_bbox(self.editor)
        self.editor.tree.event_generate('<Button-1>', x=7, y=9)
        self.assertEqual(seen, [(7, 9)])
        self.assertEqual((self.editor.current_row, self.editor.current_col), (2, 1))
        self.editor.tree.event_generate('<Button-3>', x=3, y=4)
        self.assertEqual(seen[-1], (3, 4))
        self.assertEqual(len(posted), 1)
        self.assertEqual(self.editor.selected_rows(), [2])
        self.editor.begin_edit(0, 0)
        self.type_text(self.editor, '甲')
        self.editor.tree.event_generate('<Configure>', width=640, height=300)
        self.assertIsNone(self.editor.editing())
        self.assertEqual(self.table['rows'][0][0], '甲')
        self.editor.begin_edit(0, 0)
        self.type_text(self.editor, '乙')
        self.editor.tree.event_generate('<MouseWheel>', delta=-120)
        self.assertIsNone(self.editor.editing())
        self.assertEqual(self.table['rows'][0][0], '乙')
        self.editor.begin_edit(0, 0)
        self.type_text(self.editor, '丙')
        self.editor.tree.event_generate('<Button-1>', x=1, y=1)
        self.assertIsNone(self.editor.editing())
        self.assertEqual(self.table['rows'][0][0], '丙')

    def test_real_locate_returns_a_region_row_and_column(self):
        """真正的位置判斷：回傳 (區域, 列, 欄) 三個值，視窗隱藏時也不會出錯。"""
        region, row, col = self.editor.locate(5, 5)
        self.assertIsInstance(region, str)
        self.assertTrue(row is None or isinstance(row, int))
        self.assertTrue(col is None or isinstance(col, int))

    def test_locate_translates_what_the_grid_reports(self):
        """位置判斷把元件回報的「第幾個顯示欄」「哪一列的代號」換成從 0 開始的欄與列。"""
        tree = self.editor.tree
        cases = [
            (('cell', '#2', '1'), ('cell', 1, 1)),
            (('cell', '#1', '0'), ('cell', 0, 0)),
            (('heading', '#3', ''), ('heading', None, 2)),
            (('separator', '#1', ''), ('separator', None, 0)),
            (('nothing', '', ''), ('nothing', None, None)),
            (('cell', '#9', '2'), ('cell', 2, None)),
            (('tree', '#0', '2'), ('tree', 2, None)),
            (('cell', '#1', table_editor.PHANTOM_IID), ('cell', 3, 0)),
        ]
        for (region, column, iid), expected in cases:
            with mock.patch.object(tree, 'identify_region', return_value=region), \
                    mock.patch.object(tree, 'identify_column', return_value=column), \
                    mock.patch.object(tree, 'identify_row', return_value=iid):
                self.assertEqual(self.editor.locate(10, 20), expected)
        with mock.patch.object(tree, 'identify_region', side_effect=tk.TclError('gone')):
            self.assertEqual(self.editor.locate(1, 1), ('nothing', None, None))

    def test_post_menu_pops_up_at_the_mouse_position(self):
        """彈出選單：在滑鼠的螢幕座標彈出，結束後放開滑鼠的獨占（這裡不會真的顯示選單）。"""
        with mock.patch.object(tk.Menu, 'tk_popup') as popup, \
                mock.patch.object(tk.Menu, 'grab_release') as release:
            self.editor.post_menu(self.editor.heading_menu_items(0), event(x_root=321, y_root=123))
        popup.assert_called_once_with(321, 123)
        release.assert_called_once_with()

    def test_horizontal_scroll_brings_a_column_into_view(self):
        """目前欄不在看得見的範圍時，水平捲到看得見它；本來就看得見時不捲動。"""
        tree = self.editor.tree
        for column in tree['columns']:
            tree.column(column, width=200)
        moved = []
        with mock.patch.object(tree, 'xview_moveto', side_effect=moved.append):
            with mock.patch.object(tree, 'xview', return_value=(0.0, 0.5)):
                self.editor.ensure_column_visible(0)
                self.assertEqual(moved, [])
                self.editor.ensure_column_visible(2)
                self.assertEqual(moved, [0.5])
            with mock.patch.object(tree, 'xview', return_value=(0.5, 1.0)):
                self.editor.ensure_column_visible(2)
                self.editor.ensure_column_visible(0)
                self.assertEqual(moved, [0.5, 0.0])
            with mock.patch.object(tree, 'xview', return_value=(0.0, 1.0)):
                for index in range(3):
                    self.editor.ensure_column_visible(index)
        self.assertEqual(moved, [0.5, 0.0])


# ---------------------------------------------------------------------------
# 關閉與登記協定
# ---------------------------------------------------------------------------

class CloseTest(EditorCase):
    """close()、lift() 與視窗被銷毀時的行為。"""

    def test_close_unregisters_and_destroys_once(self):
        """close()：取消登記、銷毀視窗；重複呼叫不會出錯，也不會問任何問題。"""
        window = self.editor.window
        self.editor.close()
        self.assertTrue(self.editor.closed)
        self.assertFalse(window.winfo_exists())
        self.assertEqual(self.app.registered, [])
        self.editor.close()
        self.editor.close()
        self.assertEqual(self.dialogs.calls, [])
        self.assertEqual(self.app.saves, 0)

    def test_operations_after_close_do_nothing(self):
        """視窗關掉之後，任何操作都不做事、不丟錯、不改表格。"""
        self.editor.close()
        self.assertEqual(self.editor.add_rows(2), [])
        self.assertEqual(self.editor.delete_rows([0]), 0)
        self.assertEqual(self.editor.delete_selected_rows(), 0)
        self.assertIsNone(self.editor.add_column('價格'))
        self.assertFalse(self.editor.rename_column(0, '甲'))
        self.assertFalse(self.editor.delete_column(0))
        self.assertFalse(self.editor.move_column(0, 1))
        self.assertFalse(self.editor.commit_cell(0, 0, '甲'))
        self.assertIsNone(self.editor.paste_text('甲'))
        self.assertIsNone(self.editor.import_csv_text('1,2,3'))
        self.assertFalse(self.editor.export_csv())
        self.assertFalse(self.editor.undo())
        self.assertFalse(self.editor.begin_edit(0, 0))
        self.assertEqual(self.editor.select_all(), 0)
        self.assertEqual(self.editor.extend_selection(1), [])
        self.assertFalse(self.editor.copy_selection())
        self.assertFalse(self.editor.retry_save())
        self.editor.lift()
        self.editor.update_title()
        self.editor.refresh_save_state()
        self.editor.refresh()
        self.assert_untouched()
        self.assertEqual(self.dialogs.calls, [])

    def test_operations_are_refused_while_closing(self):
        """正在關閉的途中（還在提交最後一格）：其他操作一律不做，不會趁機改到表格。"""
        self.fixed_bbox(self.editor)
        attempts = []
        real_save = self.app.save

        def save_and_try_more():
            """存檔的同時試著再做別的操作（模擬關閉途中又有事件進來）。"""
            attempts.append(self.editor.add_rows(1))
            attempts.append(self.editor.add_column('價格'))
            attempts.append(self.editor.undo())
            return real_save()

        self.app.save = save_and_try_more
        self.editor.begin_edit(0, 0)
        self.type_text(self.editor, '銅礦')
        self.editor.close()
        self.assertEqual(attempts, [[], None, False])
        self.assertEqual(self.table['columns'], COLUMNS)
        self.assertEqual(self.table['rows'], [['銅礦', '10', '']] + ROWS[1:])
        self.assertEqual(self.app.saves, 1)

    def test_close_never_raises(self):
        """提交最後一格時就算出錯，close() 也不會丟錯：視窗照樣關、登記照樣取消，錯誤交給主視窗的錯誤回報。"""
        reports = []
        root = self.app.root.nametowidget('.')
        self.assertIs(root, self.root)
        root.report_callback_exception = lambda *details: reports.append(details)
        self.addCleanup(root.__dict__.pop, 'report_callback_exception', None)
        self.editor.commit_overlay = mock.Mock(side_effect=RuntimeError('模擬錯誤'))
        self.editor.close()
        self.assertFalse(self.editor.window.winfo_exists())
        self.assertEqual(self.app.registered, [])
        self.assertEqual(len(reports), 1)
        self.assertIs(reports[0][0], RuntimeError)

    def test_destroying_the_window_directly_unregisters(self):
        """視窗不是經過 close() 就被銷毀（例如上層視窗先關了）：一樣標記成已關閉並取消登記。"""
        self.editor.window.destroy()
        self.assertTrue(self.editor.closed)
        self.assertEqual(self.app.registered, [])
        self.editor.close()

    def test_destroying_the_parent_window_unregisters(self):
        """主視窗被銷毀時，表格視窗跟著消失，登記也清掉。"""
        self.app.root.destroy()
        self.assertTrue(self.editor.closed)
        self.assertEqual(self.app.registered, [])
        self.assertFalse(self.editor.view_alive())

    def test_lift_brings_the_window_forward(self):
        """lift()：把視窗叫出來並把鍵盤焦點放回格線；已經關閉的不做事。"""
        with mock.patch.object(self.editor.window, 'deiconify') as deiconify, \
                mock.patch.object(self.editor.tree, 'focus_set') as focus_set:
            self.editor.lift()
        deiconify.assert_called_once_with()
        focus_set.assert_called_once_with()
        self.assertEqual(self.editor.window.raised, 1)
        self.editor.close()
        self.editor.lift()

    def test_two_editors_are_independent(self):
        """兩張表各自一個視窗：關掉一個不影響另一個。"""
        other_table = self.make_table()
        other = self.open(other_table)
        self.assertEqual(self.app.registered, [self.editor, other])
        self.editor.close()
        self.assertEqual(self.app.registered, [other])
        self.assertTrue(other.commit_cell(0, 0, '銅礦'))
        self.assertEqual(self.table['rows'], ROWS)


class PromptTest(EditorCase):
    """詢問使用者的地方都經過可以換掉的小方法。"""

    def test_default_prompts_use_the_window_as_parent(self):
        """預設的實作呼叫對應的對話框，並以表格視窗為上層視窗。"""
        window = self.editor.window
        with mock.patch.object(table_editor.messagebox, 'askyesno', return_value=True) as ask:
            self.assertIs(self.editor.confirm('標題', '訊息'), True)
        ask.assert_called_once_with('標題', '訊息', parent=window)
        with mock.patch.object(table_editor.messagebox, 'askyesno', return_value=None):
            self.assertIs(self.editor.confirm('標題', '訊息'), False)
        with mock.patch.object(table_editor.messagebox, 'showwarning') as warn:
            self.editor.warn('標題', '訊息')
        warn.assert_called_once_with('標題', '訊息', parent=window)
        with mock.patch.object(table_editor.messagebox, 'showinfo') as info:
            self.editor.info('標題', '訊息')
        info.assert_called_once_with('標題', '訊息', parent=window)
        with mock.patch.object(table_editor.simpledialog, 'askstring', return_value='答') as ask:
            self.assertEqual(self.editor.ask_text('標題', '訊息', '預設'), '答')
        ask.assert_called_once_with('標題', '訊息', initialvalue='預設', parent=window)
        with mock.patch.object(table_editor.simpledialog, 'askinteger', return_value=7) as ask:
            self.assertEqual(self.editor.ask_int('標題', '訊息', initial=2, minimum=1, maximum=9), 7)
        ask.assert_called_once_with('標題', '訊息', initialvalue=2, minvalue=1, maxvalue=9, parent=window)
        with mock.patch.object(table_editor.filedialog, 'askopenfilename', return_value='a.csv') as ask:
            self.assertEqual(self.editor.ask_open_path(), 'a.csv')
        self.assertIs(ask.call_args.kwargs['parent'], window)
        with mock.patch.object(table_editor.filedialog, 'asksaveasfilename', return_value='b.csv') as ask:
            self.assertEqual(self.editor.ask_save_path(), 'b.csv')
        self.assertIs(ask.call_args.kwargs['parent'], window)
        self.assertEqual(ask.call_args.kwargs['defaultextension'], '.csv')

    def test_stubbing_the_prompt_methods_is_enough(self):
        """把這幾個小方法換掉之後，整個流程不會再碰到任何真正的對話框。"""
        def explode(*args, **options):
            """任何真正的對話框被呼叫就失敗。"""
            raise AssertionError('不應該呼叫真正的對話框')

        owners = [(table_editor.messagebox, ('askyesno', 'showwarning', 'showinfo', 'showerror')),
                  (table_editor.simpledialog, ('askstring', 'askinteger')),
                  (table_editor.filedialog, ('askopenfilename', 'asksaveasfilename'))]
        for owner, names in owners:
            for name in names:
                patcher = mock.patch.object(owner, name, explode)
                patcher.start()
                self.addCleanup(patcher.stop)
        asked = []
        self.editor.confirm = lambda title, message: asked.append(('confirm', title)) or True
        self.editor.warn = lambda title, message: asked.append(('warn', title))
        self.editor.info = lambda title, message: asked.append(('info', title))
        self.editor.ask_text = lambda title, prompt, initial='': asked.append(('text', title)) or '價格'
        self.editor.ask_int = lambda title, prompt, **options: asked.append(('int', title)) or 2
        self.editor.ask_open_path = lambda: asked.append(('open', '')) or ''
        self.editor.ask_save_path = lambda: asked.append(('save', '')) or ''
        self.clipboard = 'x\ty\tz\tw'
        self.editor.prompt_add_rows()
        self.editor.prompt_add_column()
        self.editor.prompt_rename_column(0)
        self.editor.add_column('')
        self.editor.delete_rows([0])
        self.editor.delete_rows([])
        self.editor.delete_column(1)
        self.editor.paste_from_clipboard()
        self.editor.import_csv()
        self.editor.export_csv()
        kinds = [kind for kind, _title in asked]
        for kind in ('confirm', 'warn', 'info', 'text', 'int', 'open', 'save'):
            self.assertIn(kind, kinds)


# ---------------------------------------------------------------------------
# 原始碼本身的規則
# ---------------------------------------------------------------------------

class SourceRulesTest(unittest.TestCase):
    """直接檢查 table_editor.py 的內容。"""

    PROMPT_METHODS = {'ask_text', 'ask_int', 'confirm', 'warn', 'info', 'ask_open_path', 'ask_save_path',
                      'get_clipboard', 'set_clipboard'}

    @classmethod
    def setUpClass(cls):
        """讀進原始碼並解析成語法樹。"""
        cls.raw = SOURCE.read_bytes()
        cls.tree = ast.parse(cls.raw.decode('utf-8'))

    def test_utf8_without_bom_and_lf_line_endings(self):
        """檔案是 UTF-8（沒有 BOM），換行一律是 LF。"""
        self.assertFalse(self.raw.startswith(b'\xef\xbb\xbf'))
        self.assertNotIn(b'\r', self.raw)

    def test_every_function_has_a_chinese_docstring(self):
        """模組、每個類別、每個函式與方法都有繁體中文的說明文字。"""
        self.assertTrue(has_chinese(ast.get_docstring(self.tree)))
        missing = []
        for node in ast.walk(self.tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if not has_chinese(ast.get_docstring(node)):
                    missing.append(f'{node.name}（第 {node.lineno} 行）')
        self.assertEqual(missing, [])

    def test_only_allowed_imports(self):
        """只匯入標準函式庫與 table_ops；沒有第三方表格元件，也沒有匯入主程式 ro_notes。"""
        used = set()
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Import):
                used.update(alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                used.add((node.module or '').split('.')[0])
        self.assertEqual(sorted(used - set(sys.stdlib_module_names)), ['table_ops'])
        self.assertNotIn('ro_notes', used)
        self.assertNotIn('tksheet', used)

    def test_nothing_is_printed_and_nothing_waits_for_the_user(self):
        """沒有 print；除了對話框之外，不呼叫 mainloop、wait_window 這類等待的函式。"""
        names = []
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Call):
                if isinstance(node.func, ast.Name):
                    names.append(node.func.id)
                elif isinstance(node.func, ast.Attribute):
                    names.append(node.func.attr)
        for forbidden in ('print', 'mainloop', 'wait_window', 'wait_variable', 'wait_visibility', 'update'):
            self.assertNotIn(forbidden, names)

    def test_dialogs_and_clipboard_are_only_used_in_the_small_prompt_methods(self):
        """對話框與剪貼簿只出現在那幾個可以換掉的小方法裡，其他地方都是呼叫這些小方法。"""
        offenders = []
        for node in ast.walk(self.tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if node.name in self.PROMPT_METHODS:
                continue
            for inner in ast.walk(node):
                if not isinstance(inner, ast.Attribute):
                    continue
                owner = inner.value.id if isinstance(inner.value, ast.Name) else ''
                if owner in ('messagebox', 'simpledialog', 'filedialog') or inner.attr.startswith('clipboard_'):
                    offenders.append(f'{node.name}（第 {inner.lineno} 行）')
        self.assertEqual(offenders, [])

    def test_every_operation_named_in_the_assignment_exists(self):
        """規格要求可以直接呼叫的操作方法與詢問用的小方法都在。"""
        operations = ['add_rows', 'delete_selected_rows', 'add_column', 'rename_column', 'delete_column',
                      'move_column', 'commit_cell', 'paste_text', 'import_csv_text', 'undo', 'close', 'lift']
        for name in operations + sorted(self.PROMPT_METHODS):
            self.assertTrue(callable(getattr(table_editor.TableEditor, name, None)), name)


# ---------------------------------------------------------------------------
# 與真正的 App 整合（資料在暫存資料夾）
# ---------------------------------------------------------------------------

class AppEditorCase(QuietCase):
    """用真正的 App 與假資料：從主視窗開啟表格編輯器。"""

    def setUp(self):
        """建立 App（視窗全程隱藏）。"""
        super().setUp()
        self.app = self.make_app(sample_data())
        self.data = self.app.data

    def on_disk(self):
        """回傳目前資料檔裡的資料。"""
        return self.read_file(ro_notes.VAULT)

    def open_from_list(self, index=0):
        """在筆記頁的清單選取第 index 張表格並開啟，回傳編輯器。"""
        self.app.library_tree.selection_set('tables:' + str(index))
        editor = self.app.open_table()
        self.assertIsInstance(editor, table_editor.TableEditor)
        return self.quiet(editor)


class RegistryTest(AppEditorCase):
    """登記表：一張表一個視窗（D-07）；刪除表格、關閉主視窗時先關閉編輯器（D-06）。"""

    def test_open_table_opens_the_new_editor(self):
        """從主視窗開啟表格：開的是 TableEditor，編輯的就是資料裡的那個表格物件，並登記在案。"""
        editor = self.open_from_list(0)
        self.assertIs(editor.table, self.data['tables'][0])
        self.assertIs(self.app.find_table_editor(self.data['tables'][0]), editor)
        self.assertEqual(len(self.app.table_editors), 1)
        self.assertEqual(editor.window.title(), '表格：素材表')
        self.assertIsInstance(editor.window, HiddenToplevel)
        self.assertEqual(self.dialogs.calls, [])

    def test_second_open_returns_the_same_editor(self):
        """同一張表再開一次：拿到同一個編輯器，只是把視窗拉到前面，不會多一個視窗。"""
        editor = self.open_from_list(0)
        windows = [child for child in self.app.root.winfo_children() if isinstance(child, tk.Toplevel)]
        self.assertIs(self.app.open_table(), editor)
        self.assertIs(self.app.open_table_editor(self.data['tables'][0]), editor)
        self.assertEqual(editor.window.raised, 2)
        self.assertEqual(len(self.app.table_editors), 1)
        after = [child for child in self.app.root.winfo_children() if isinstance(child, tk.Toplevel)]
        self.assertEqual(after, windows)

    def test_different_tables_get_their_own_editors(self):
        """不同的表各自有自己的編輯器。"""
        first = self.open_from_list(0)
        second = self.open_from_list(1)
        self.assertIsNot(first, second)
        self.assertIs(second.table, self.data['tables'][1])
        self.assertEqual(len(self.app.table_editors), 2)

    def test_reopening_after_close_makes_a_new_editor(self):
        """關掉之後再開：是新的編輯器（登記表裡沒有殘留舊的）。"""
        first = self.open_from_list(0)
        first.close()
        self.assertEqual(self.app.table_editors, {})
        second = self.open_from_list(0)
        self.assertIsNot(second, first)
        self.assertTrue(second.window.winfo_exists())

    def test_deleting_the_table_closes_its_editor(self):
        """在主視窗刪除表格：它的編輯器先被關閉（視窗消失），別張表的編輯器不受影響。"""
        doomed = self.open_from_list(0)
        other = self.open_from_list(1)
        self.app.library_tree.selection_set('tables:0')
        self.app.delete_table()
        self.assertTrue(doomed.closed)
        self.assertFalse(doomed.window.winfo_exists())
        self.assertFalse(other.closed)
        self.assertEqual([table['name'] for table in self.data['tables']], ['價目表'])
        self.assertIs(self.app.find_table_editor(self.data['tables'][0]), other)
        self.assertEqual(len(self.app.table_editors), 1)

    def test_deleting_the_table_commits_the_pending_cell_first(self):
        """刪除表格時編輯器裡還有輸入中的儲存格：先提交（不會丟錯），再刪除。"""
        editor = self.open_from_list(0)
        self.fixed_bbox(editor)
        table = editor.table
        editor.begin_edit(0, 0)
        self.type_text(editor, '銅礦')
        self.app.delete_table()
        self.assertEqual(table['rows'][0][0], '銅礦')
        self.assertNotIn(table, self.data['tables'])
        self.assertTrue(editor.closed)

    def test_closing_the_main_window_commits_and_closes_editors(self):
        """關閉主視窗：編輯器先提交輸入中的儲存格並關閉，內容有寫進資料檔。"""
        editor = self.open_from_list(0)
        self.fixed_bbox(editor)
        editor.begin_edit(0, 1)
        self.type_text(editor, '77')
        self.app.on_close()
        self.assertTrue(editor.closed)
        self.assertFalse(self.app.root.winfo_exists())
        self.assertEqual(self.on_disk()['tables'][0]['rows'], [['鐵礦', '77']])
        self.assertEqual(self.dialogs.calls, [])

    def test_restore_closes_real_editors(self):
        """還原備份時，開著的編輯器全部關閉（之後的編輯不會寫到已經被換掉的舊資料上）。"""
        editor = self.open_from_list(0)
        backup = self.write_backup_file(self.base / 'backup.roenc', sample_data())
        ticket = ro_notes.verify_backup(backup, 'other-pass-456')
        self.assertTrue(self.app.install_restore(ticket))
        self.assertTrue(editor.closed)
        self.assertEqual(self.app.table_editors, {})
        self.assertFalse(editor.commit_cell(0, 0, '不會寫入'))
        self.assertEqual(self.app.data['tables'][0]['rows'], [['鐵礦', '10']])

    def test_notify_table_editors_skips_editors_without_the_method(self):
        """通知編輯器時，沒有那個選用方法的略過；有的才呼叫，並且可以只通知某一張表的。"""
        first, second = self.data['tables']
        self.app.register_table_editor(FakeEditor(first))
        self.assertEqual(self.app.notify_table_editors('update_title'), 0)
        self.app.close_table_editors()
        editor = self.open_from_list(1)
        second['name'] = '改名了'
        self.assertEqual(self.app.notify_table_editors('update_title', first), 0)
        self.assertEqual(editor.window.title(), '表格：價目表')
        self.assertEqual(self.app.notify_table_editors('update_title', second), 1)
        self.assertEqual(editor.window.title(), '表格：改名了')

    def test_notify_table_editors_survives_a_failing_editor(self):
        """其中一個編輯器在通知時出錯：寫進記錄檔（不含帳號密碼），其他的照樣通知。"""
        first, second = self.data['tables']

        class Exploding(FakeEditor):
            """通知時會出錯的假編輯器，錯誤訊息裡故意帶著帳號密碼。"""

            def update_title(self):
                """模擬更新標題時出錯。"""
                raise RuntimeError('main_secret')

        self.app.register_table_editor(Exploding(first))
        editor = self.open_from_list(1)
        second['name'] = '改名了'
        self.assertEqual(self.app.notify_table_editors('update_title'), 2)
        self.assertEqual(editor.window.title(), '表格：改名了')
        log = ro_notes.error_log_path().read_text(encoding='utf-8')
        self.assertIn('RuntimeError', log)
        self.assertNotIn('main_secret', log)


class AppDataTest(AppEditorCase):
    """透過編輯器寫入的資料就是 table['rows'] 裡的內容，而且真的存進了資料檔。"""

    def test_cell_edit_is_saved_and_keeps_the_main_list_selection(self):
        """改一格：資料檔裡是新內容；主視窗筆記頁的清單選取還在同一張表上，也沒有被重畫。"""
        editor = self.open_from_list(0)
        with mock.patch.object(self.app, 'refresh_notes', wraps=self.app.refresh_notes) as refresh:
            self.assertTrue(editor.commit_cell(0, 1, '25'))
        refresh.assert_not_called()
        self.assertEqual(self.app.library_tree.selection(), ('tables:0',))
        self.assertEqual(self.data['tables'][0]['rows'], [['鐵礦', '25']])
        self.assertEqual(self.on_disk()['tables'][0]['rows'], [['鐵礦', '25']])
        self.assertEqual(self.dialogs.calls, [])

    def test_unchanged_cell_does_not_rewrite_the_file(self):
        """內容沒變：資料檔完全沒有被重寫（D-27）。"""
        editor = self.open_from_list(0)
        with mock.patch.object(self.app.vault, 'save', wraps=self.app.vault.save) as save:
            self.assertFalse(editor.commit_cell(0, 1, '10'))
            self.assertFalse(editor.commit_cell(1, 0, ''))
            self.assertFalse(editor.rename_column(0, '名稱'))
            self.assertFalse(editor.move_column(0, -1))
        save.assert_not_called()

    def test_each_operation_writes_the_file_exactly_once(self):
        """每一次操作只寫一次資料檔。"""
        editor = self.open_from_list(0)
        operations = [
            lambda: editor.commit_cell(0, 0, '銅礦'),
            lambda: editor.add_rows(3),
            lambda: editor.add_column('備註'),
            lambda: editor.paste_text('1\t2\t3\n4\t5\t6', 'append'),
            lambda: editor.delete_rows([1, 2], confirm=False),
            lambda: editor.undo(),
        ]
        for number, operation in enumerate(operations):
            with mock.patch.object(self.app.vault, 'save', wraps=self.app.vault.save) as save:
                operation()
            self.assertEqual(save.call_count, 1, number)

    def test_a_session_of_edits_round_trips_through_the_file(self):
        """做一連串操作之後，資料檔裡的表格和記憶體裡的 table 完全相同，其他資料沒有被動到。"""
        editor = self.open_from_list(0)
        table = self.data['tables'][0]
        editor.add_column('備註')
        editor.rename_column(1, '庫存')
        editor.add_rows(2)
        editor.commit_cell(1, 0, '鋼鐵')
        editor.commit_cell(1, 2, '稀有\n很貴')
        editor.set_current(2, 0)
        editor.paste_text('木材\t7\n石頭\t8\t重')
        editor.move_column(2, -2)
        editor.delete_rows([0], confirm=False)
        expected_rows = [['稀有\n很貴', '鋼鐵', ''], ['', '木材', '7'], ['重', '石頭', '8']]
        self.assertEqual(table['columns'], ['備註', '名稱', '庫存'])
        self.assertEqual(table['rows'], expected_rows)
        stored = self.on_disk()
        self.assertEqual(stored['tables'][0], table)
        self.assertEqual(stored['tables'][0]['name'], '素材表')
        self.assertEqual(stored['tables'][0]['category'], '攻略')
        self.assertEqual(stored['tables'][1], sample_data()['tables'][1])
        for key in ('accounts', 'characters', 'routes', 'notes', 'airline_account'):
            self.assertEqual(stored[key], sample_data()[key], key)
        self.assertIs(self.data['tables'][0], editor.table)

    def test_column_changes_update_the_main_list_and_keep_its_selection(self):
        """在編輯器改欄名：主視窗清單上的欄位摘要跟著更新，選取仍在同一張表。"""
        editor = self.open_from_list(0)
        self.assertTrue(editor.rename_column(1, '庫存量'))
        self.assertEqual(self.app.library_tree.selection(), ('tables:0',))
        summary = self.app.library_tree.item('tables:0', 'values')[3]
        self.assertEqual(summary, '名稱、庫存量')
        self.assertEqual(self.on_disk()['tables'][0]['columns'], ['名稱', '庫存量'])

    def test_destructive_operations_leave_a_backup_of_the_old_data(self):
        """刪除列、刪除欄、覆蓋貼上之前各留一份操作前備份，裡面是操作之前的資料。"""
        editor = self.open_from_list(0)
        editor.delete_rows([0], confirm=False)
        names = self.backup_names('pre_*_刪除列.roenc')
        self.assertEqual(len(names), 1)
        old = self.read_file(ro_notes.AUTO_BACKUPS / names[0])
        self.assertEqual(old['tables'][0]['rows'], [['鐵礦', '10']])
        editor.undo()
        editor.delete_column(1, confirm=False)
        self.assertEqual(len(self.backup_names('pre_*_刪除欄.roenc')), 1)
        editor.undo()
        editor.paste_text('銅礦')
        names = self.backup_names('pre_*_貼上.roenc')
        self.assertEqual(len(names), 1)
        self.assertEqual(self.read_file(ro_notes.AUTO_BACKUPS / names[0])['tables'][0]['rows'], [['鐵礦', '10']])
        self.assertEqual(self.on_disk()['tables'][0]['rows'], [['銅礦', '10']])

    def test_other_operations_make_no_backup(self):
        """不會遺失資料的操作（加列、加欄、改名、改儲存格、貼上為新列）不產生操作前備份。"""
        editor = self.open_from_list(0)
        editor.add_rows(2)
        editor.add_column('備註')
        editor.rename_column(0, '品名')
        editor.commit_cell(1, 0, '銅礦')
        editor.paste_text('a\tb', 'append')
        self.assertEqual(self.backup_names('pre_*.roenc'), [])

    def test_export_writes_a_real_csv(self):
        """從編輯器匯出：寫出 Excel 讀得懂的 CSV；目標寫不進去時由 App 顯示「匯出失敗」（D-30）。"""
        editor = self.open_from_list(0)
        target = self.base / 'table.csv'
        self.dialogs.save_path = str(target)
        self.assertTrue(editor.export_csv())
        self.assertTrue(target.read_bytes().startswith(b'\xef\xbb\xbf'))
        self.assertEqual(target.read_bytes().decode('utf-8-sig').splitlines(), ['名稱,數量', '鐵礦,10'])
        blocked = self.base / 'blocked.csv'
        blocked.mkdir()
        self.dialogs.save_path = str(blocked)
        self.assertFalse(editor.export_csv())
        self.assertIn('匯出失敗', self.dialogs.all_text())

    def test_awkward_table_opens_from_the_main_window(self):
        """資料裡有欄名很怪的表格（v2.4 遇到「#5」會永遠打不開）：從主視窗開得起來、也能編輯並存檔。"""
        columns = ['#5', '名稱', '名稱 ', ' 名稱', '字' * 300] + ['欄' + str(number) for number in range(7)]
        self.data['tables'].append({'name': '怪表', 'category': '未分類', 'columns': columns,
                                    'rows': [[str(number) for number in range(12)]]})
        self.app.save()
        self.app.refresh_notes()
        editor = self.open_from_list(2)
        self.assertEqual(list(editor.tree['columns']), ['c' + str(index) for index in range(12)])
        self.assertEqual(self.headings(editor)[:4], ['#5', '名稱', '名稱 ', ' 名稱'])
        self.assertTrue(editor.commit_cell(0, 0, '改過'))
        self.assertTrue(editor.rename_column(0, '編號'))
        stored = self.on_disk()['tables'][2]
        self.assertEqual(stored['columns'], ['編號'] + columns[1:])
        self.assertEqual(stored['rows'][0], ['改過'] + [str(number) for number in range(1, 12)])
        self.assertEqual(self.dialogs.calls, [])


class AppSaveFailureTest(AppEditorCase):
    """真正的 App 存檔失敗時，編輯器要標示「尚未儲存」。"""

    def fail_saving(self):
        """讓接下來的存檔一律失敗（模擬磁碟滿了），使用者選擇不另存。"""
        self.dialogs.yesno_default = False
        patcher = mock.patch.object(self.app.vault, 'save', side_effect=OSError(28, 'No space left on device'))
        patcher.start()
        self.addCleanup(patcher.stop)
        return patcher

    def test_failed_save_marks_the_editor(self):
        """存檔失敗：App 顯示「儲存失敗」，編輯器的狀態列與標題標示「尚未儲存」，修改仍在記憶體裡。"""
        editor = self.open_from_list(0)
        before = ro_notes.VAULT.read_bytes()
        self.fail_saving()
        self.assertTrue(editor.commit_cell(0, 0, '銅礦'))
        self.assertTrue(self.app.unsaved)
        self.assertTrue(editor.unsaved)
        self.assertEqual(editor.unsaved_var.get(), table_editor.UNSAVED_TEXT)
        self.assertEqual(editor.window.title(), '表格：素材表（尚未儲存）')
        self.assertIn('儲存失敗', self.dialogs.texts('askyesno')[0])
        self.assertEqual(self.data['tables'][0]['rows'][0][0], '銅礦')
        self.assertEqual(ro_notes.VAULT.read_bytes(), before)

    def test_retry_from_the_editor_clears_the_mark(self):
        """問題排除之後按「尚未儲存」重試：存檔成功，標示消失，資料寫進資料檔。"""
        editor = self.open_from_list(0)
        patcher = self.fail_saving()
        editor.commit_cell(0, 0, '銅礦')
        patcher.stop()
        editor.on_unsaved_clicked(event())
        self.assertFalse(self.app.unsaved)
        self.assertEqual(editor.unsaved_var.get(), '')
        self.assertEqual(editor.window.title(), '表格：素材表')
        self.assertEqual(self.on_disk()['tables'][0]['rows'][0][0], '銅礦')

    def test_a_save_from_the_main_window_updates_every_editor(self):
        """主視窗那邊存檔成功或失敗，所有開著的編輯器都會跟著更新標示。"""
        first = self.open_from_list(0)
        second = self.open_from_list(1)
        patcher = self.fail_saving()
        self.assertFalse(self.app.save())
        for editor in (first, second):
            self.assertEqual(editor.unsaved_var.get(), table_editor.UNSAVED_TEXT)
        patcher.stop()
        self.assertTrue(self.app.save())
        for editor in (first, second):
            self.assertEqual(editor.unsaved_var.get(), '')
            self.assertNotIn('尚未儲存', editor.window.title())


class MainWindowTableTest(AppEditorCase):
    """主視窗這一側：修改表格只剩名稱與分類、新增表格的欄名檢查、全域搜尋開啟表格。"""

    def test_edit_table_form_has_only_name_and_category(self):
        """「修改表格」的表單只有名稱與分類兩個欄位，內容是目前的值。"""
        self.app.library_tree.selection_set('tables:0')
        with mock.patch.object(ro_notes, 'dialog', return_value=None) as form:
            self.app.edit_table()
        fields, initial = form.call_args.args[2], form.call_args.args[3]
        self.assertEqual(fields, [('name', '表格名稱'), ('category', '分類')])
        self.assertEqual(initial, {'name': '素材表', 'category': '攻略'})
        self.assertEqual(self.data['tables'], sample_data()['tables'])

    def test_renaming_only_updates_the_title_of_an_open_editor(self):
        """表格的編輯器開著時在主視窗改名：編輯器不會被關掉，輸入中的儲存格、選取與復原紀錄都不受影響，
        只有視窗標題換成新名稱。"""
        editor = self.open_from_list(0)
        self.fixed_bbox(editor)
        editor.commit_cell(0, 1, '11')
        editor.begin_edit(0, 0)
        self.type_text(editor, '輸入到一半')
        fields = {'name': '素材總表', 'category': '買賣'}
        with mock.patch.object(ro_notes, 'dialog', return_value=fields):
            self.app.edit_table()
        self.assertFalse(editor.closed)
        self.assertIs(self.app.find_table_editor(self.data['tables'][0]), editor)
        self.assertEqual(editor.window.title(), '表格：素材總表')
        self.assertEqual(editor.editing(), (0, 0))
        self.assertEqual(editor.edit_entry().get(), '輸入到一半')
        self.assertEqual(len(editor.undo_stack), 1)
        table = self.data['tables'][0]
        self.assertEqual((table['name'], table['category']), ('素材總表', '買賣'))
        self.assertEqual(table['columns'], ['名稱', '數量'])
        self.assertEqual(table['rows'], [['鐵礦', '11']])
        self.assertEqual(self.on_disk()['tables'][0]['name'], '素材總表')
        self.assertEqual(self.app.library_tree.selection(), ('tables:0',))
        self.assertEqual(self.backup_names('pre_*.roenc'), [])

    def test_table_settings_are_a_merge_update(self):
        """修改名稱與分類是合併更新：表格上其他的鍵（包含欄位與資料）原樣保留。"""
        table = self.data['tables'][0]
        table['extra'] = {'保留': True}
        self.assertIsNone(self.app.apply_table_settings(0, {'name': ' 新名稱 ', 'category': ''}))
        self.assertEqual(table, {'name': '新名稱', 'category': '未分類', 'columns': ['名稱', '數量'],
                                 'rows': [['鐵礦', '10']], 'extra': {'保留': True}})
        self.assertEqual(self.on_disk()['tables'][0], table)

    def test_unchanged_settings_are_not_saved(self):
        """名稱與分類都沒變：不存檔。"""
        with mock.patch.object(self.app.vault, 'save', wraps=self.app.vault.save) as save:
            self.assertIsNone(self.app.apply_table_settings(0, {'name': '素材表', 'category': '攻略'}))
        save.assert_not_called()

    def test_blank_table_name_is_refused(self):
        """名稱空白：回傳提示，資料不變。"""
        self.assertIn('表格名稱', self.app.apply_table_settings(0, {'name': '   ', 'category': '攻略'}))
        self.assertIn('表格名稱', self.app.validate_table_settings({'name': ''}))
        self.assertIsNone(self.app.validate_table_settings({'name': '可以'}))
        self.assertEqual(self.data['tables'], sample_data()['tables'])

    def test_changed_category_keeps_the_table_visible_and_selected(self):
        """改了分類之後，就算左邊正在篩選原本的分類，這張表仍然看得到並被選取。"""
        names = list(self.app.category_list.get(0, 'end'))
        self.app.category_list.selection_clear(0, 'end')
        self.app.category_list.selection_set(names.index('攻略'))
        self.app.refresh_notes()
        self.app.library_tree.selection_set('tables:0')
        with mock.patch.object(ro_notes, 'dialog', return_value={'name': '素材表', 'category': '買賣'}):
            self.app.edit_table()
        self.assertEqual(self.app.library_tree.selection(), ('tables:0',))
        self.assertEqual(self.app.library_tree.item('tables:0', 'values')[1], '買賣')

    def test_edit_table_through_the_real_form(self):
        """用真正的表單修改：只有兩個輸入框；名稱留空時表單不關並顯示原因，填好後才儲存。"""
        seen = {}

        def script(win):
            """先把名稱清空按儲存，再填新名稱按儲存。"""
            entries = by_row(widgets_of(win, ttk.Entry) + widgets_of(win, ttk.Combobox))
            seen['count'] = len(entries)
            seen['initial'] = (entries[0].get(), entries[1].get())
            set_text(entries[0], '')
            press(win, '儲存')
            seen['still_open'] = bool(win.winfo_exists())
            seen['messages'] = shown_messages(win)
            set_text(entries[0], '礦石表')
            press(win, '儲存')

        self.play_user(self.app, script)
        self.app.library_tree.selection_set('tables:0')
        self.app.edit_table()
        self.assertEqual(seen['count'], 2)
        self.assertEqual(seen['initial'], ('素材表', '攻略'))
        self.assertTrue(seen['still_open'])
        self.assertIn('表格名稱', seen['messages'][0])
        self.assertEqual(self.data['tables'][0]['name'], '礦石表')
        self.assertEqual(self.data['tables'][0]['columns'], ['名稱', '數量'])

    def test_new_table_rejects_blank_and_duplicate_column_names(self):
        """新增表格：欄名空白（多打了逗號）或重複都不接受，並指出是第幾個欄位。"""
        check = self.app.parse_table_form
        cases = [('甲,甲', '第 2 個'), ('甲, 乙 ,甲', '第 3 個'), ('名稱, 名稱 ', '第 2 個'),
                 ('甲,,乙', '第 2 個'), ('甲,乙,', '第 3 個'), (',甲', '第 1 個'), ('甲，，乙', '第 2 個')]
        for columns, where in cases:
            error, table = check({'name': '表', 'category': '', 'columns': columns})
            self.assertIsNone(table, columns)
            self.assertIn(where, error, columns)
        blank = check({'name': '表', 'category': '', 'columns': '甲,,乙'})[0]
        self.assertIn('空白', blank)
        self.assertIn('逗號', blank)
        self.assertNotIn('逗號', check({'name': '表', 'category': '', 'columns': '甲,甲'})[0])
        duplicate = check({'name': '表', 'category': '', 'columns': '甲,甲'})[0]
        self.assertEqual(duplicate, '第 2 個欄位：' + table_ops.validate_column_name({'columns': ['甲', '甲']}, '甲'))
        error, table = check({'name': '表', 'category': '', 'columns': '甲, A ,a'})
        self.assertIsNone(error)
        self.assertEqual(table['columns'], ['甲', 'A', 'a'])
        self.assertEqual(self.app.split_column_names(' 甲 ，乙,'), ['甲', '乙', ''])

    def test_add_table_refuses_bad_columns_even_without_the_form_check(self):
        """就算表單的檢查被跳過，add_table 自己也會再檢查一次：不建立表格，並顯示原因。"""
        for columns in ('甲,甲', '甲,,乙'):
            self.dialogs.calls.clear()
            fields = {'name': '壞表', 'category': '', 'columns': columns}
            with mock.patch.object(ro_notes, 'dialog', return_value=fields):
                self.app.add_table()
            self.assertEqual(self.dialogs.kinds(), ['showinfo'])
        self.assertEqual(len(self.data['tables']), 2)
        self.assertEqual(self.app.table_editors, {})

    def test_add_table_through_the_real_form(self):
        """用真正的表單新增：欄名重複時表單不關並顯示原因；改好後建立表格。
        範圍停在「筆記」、搜尋框有字也沒關係：新表格看得到、被選取，並開啟它的編輯器。"""
        seen = {}

        def script(win):
            """先填重複的欄名按儲存，再改成正確的。"""
            entries = by_row(widgets_of(win, ttk.Entry))
            set_text(entries[0], '新表格')
            set_text(entries[2], '甲,乙,甲')
            press(win, '儲存')
            seen['still_open'] = bool(win.winfo_exists())
            seen['messages'] = shown_messages(win)
            set_text(entries[2], '甲,乙,丙')
            press(win, '儲存')

        self.play_user(self.app, script)
        self.app.library_scope.set('筆記')
        self.app.library_query.set('卡片')
        self.app.add_table()
        self.assertTrue(seen['still_open'])
        self.assertIn('第 3 個', seen['messages'][0])
        table = self.data['tables'][2]
        self.assertEqual(table, {'name': '新表格', 'category': '未分類', 'columns': ['甲', '乙', '丙'], 'rows': []})
        self.assertEqual(self.app.library_scope.get(), '全部資料')
        self.assertEqual(self.app.library_query.get(), '')
        self.assertEqual(self.app.library_tree.selection(), ('tables:2',))
        editor = self.app.find_table_editor(table)
        self.assertIsInstance(editor, table_editor.TableEditor)
        self.quiet(editor)
        self.assertEqual(list(editor.tree['columns']), ['c0', 'c1', 'c2'])
        self.assertEqual(self.on_disk()['tables'][2], table)
        self.assertEqual(self.dialogs.calls, [])

    def test_global_search_opens_the_table_editor(self):
        """在全域搜尋雙擊表格：切到筆記頁、選取那張表，並開啟它的編輯器。"""
        self.app.library_scope.set('筆記')
        self.app.refresh_notes()
        self.app.global_query.set('價目表')
        self.app.search_tree.selection_set('0')
        self.app.open_search_result()
        table = self.data['tables'][1]
        editor = self.app.find_table_editor(table)
        self.assertIsInstance(editor, table_editor.TableEditor)
        self.quiet(editor)
        self.assertEqual(editor.window.title(), '表格：價目表')
        self.assertEqual(self.app.library_tree.selection(), ('tables:1',))
        self.app.open_search_result()
        self.assertIs(self.app.find_table_editor(table), editor)
        self.assertEqual(len(self.app.table_editors), 1)
        self.assertEqual(editor.window.raised, 1)

    def test_cell_edit_updates_the_global_search_results(self):
        """改了儲存格之後，全域搜尋馬上找得到新內容。"""
        editor = self.open_from_list(0)
        self.app.global_query.set('獨特的關鍵字')
        self.assertEqual(list(self.app.search_tree.get_children()), [])
        editor.commit_cell(0, 0, '獨特的關鍵字')
        rows = list(self.app.search_tree.get_children())
        self.assertEqual(len(rows), 1)
        self.assertEqual(self.app.search_tree.item(rows[0], 'values')[0], '表格')

    def test_double_click_on_the_main_list_opens_the_editor(self):
        """筆記頁清單的「開啟」動作（雙擊）對表格開的是編輯器。"""
        self.app.library_tree.selection_set('tables:1')
        self.app.open_library_item()
        editor = self.app.find_table_editor(self.data['tables'][1])
        self.assertIsInstance(editor, table_editor.TableEditor)
        self.quiet(editor)


if __name__ == '__main__':
    unittest.main()
