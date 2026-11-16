# -*- coding: utf-8 -*-
"""v3.0 的測試：表格視窗記住調整過的欄寬、「管理分類」可以上移／下移調整分類順序。

全部在暫存資料夾與隱藏的視窗上執行，對話框換成假的，不等待任何人操作，絕不碰專案裡真正的 data。
"""
import copy
import sys
import tkinter as tk
import unittest
from pathlib import Path
from unittest import mock

# 不論用哪一種方式執行測試，都找得到同資料夾的 ro_support。
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ro_support import TkCase, PASSWORD, press, widgets_of
import ro_notes
import table_editor


COLUMNS = ['名稱', '數量', '備註']


def library_data():
    """測試用資料：筆記分類有「攻略、打寶、心得」，表格分類有「素材、攻略」，另有一張表格。"""
    return {
        'notes': [
            {'title': '王怪', 'category': '攻略', 'blocks': [{'type': 'text', 'text': '甲'}]},
            {'title': '掉寶', 'category': '打寶', 'blocks': [{'type': 'text', 'text': '乙'}]},
            {'title': '日記', 'category': '心得', 'blocks': [{'type': 'text', 'text': '丙'}]},
            {'title': '雜記', 'category': '未分類', 'blocks': [{'type': 'text', 'text': '丁'}]},
        ],
        'note_categories': ['攻略', '打寶', '心得'],
        'tables': [
            {'name': '素材表', 'category': '素材', 'columns': list(COLUMNS),
             'rows': [['鐵礦', '3', ''], ['鋼鐵', '1', '精煉']]},
            {'name': '王表', 'category': '攻略', 'columns': ['王', '地點'], 'rows': [['A', 'B']]},
        ],
        'table_categories': ['素材', '攻略'],
    }


def stroke_sorted(names):
    """照程式用的中文排序（筆畫順序）排好一串分類名稱。"""
    return sorted(names, key=ro_notes.collation_key)


# ---------------------------------------------------------------------------
# 欄寬
# ---------------------------------------------------------------------------

class SavedWidthsTest(unittest.TestCase):
    """saved_widths：把表格記住的欄寬整理成和欄數一樣長的清單；不對的值改用預設寬度。"""

    def test_no_saved_widths_use_defaults(self):
        """沒有記過欄寬：每一欄都是預設寬度。"""
        table = {'columns': list(COLUMNS), 'rows': []}
        self.assertEqual(table_editor.saved_widths(table),
                         [table_editor.default_column_width(name) for name in COLUMNS])

    def test_saved_widths_are_used(self):
        """記過的欄寬照用。"""
        table = {'columns': list(COLUMNS), 'rows': [], 'column_widths': [250, 120, 400]}
        self.assertEqual(table_editor.saved_widths(table), [250, 120, 400])

    def test_bad_values_fall_back_or_are_clamped(self):
        """格式不對（字串、True、None）用預設寬度；太窄、太寬的限制在範圍內；清單太短的補預設、太長的不理。"""
        defaults = [table_editor.default_column_width(name) for name in COLUMNS]
        table = {'columns': list(COLUMNS), 'rows': [], 'column_widths': ['寬', True, 99999, 10]}
        self.assertEqual(table_editor.saved_widths(table), [defaults[0], defaults[1], table_editor.MAX_SAVED_WIDTH])
        table['column_widths'] = [5, 150.7]
        self.assertEqual(table_editor.saved_widths(table), [table_editor.MIN_COLUMN_WIDTH, 150, defaults[2]])
        for broken in (None, 'abc', {'0': 100}, 42):
            table['column_widths'] = broken
            self.assertEqual(table_editor.saved_widths(table), defaults, broken)


class RememberWidthsTest(TkCase):
    """表格視窗：拖拉欄寬、放開滑鼠就記住並存檔；關掉再開，欄寬還是調好的樣子（v3.0）。"""

    def setUp(self):
        """建立有兩張表格的 App，打開第一張表格。"""
        super().setUp()
        self.app = self.make_app(library_data())
        self.table = self.app.data['tables'][0]
        self.editor = self.open_editor()

    def open_editor(self):
        """打開第一張表格的視窗（隱藏的），測試結束時關掉，回傳編輯器。"""
        editor = self.app.open_table_editor(self.table)
        self.addCleanup(self.destroy_window, editor.window)
        return editor

    def on_disk(self):
        """回傳目前資料檔裡第一張表格的資料。"""
        return self.read_file(ro_notes.VAULT)['tables'][0]

    def drag(self, editor, position, width):
        """模擬使用者把第 position 欄拖成 width 寬，然後放開滑鼠；回傳是否有存檔。"""
        editor.tree.column(table_editor.column_id(position), width=width)
        return editor.on_column_resized(None)

    def width_of(self, editor, position):
        """回傳格線上第 position 欄目前的寬度。"""
        return int(editor.tree.column(table_editor.column_id(position), 'width'))

    def defaults(self, names):
        """回傳一串欄名的預設寬度。"""
        return [table_editor.default_column_width(name) for name in names]

    def test_release_is_bound_on_the_grid(self):
        """格線上有綁「放開滑鼠左鍵」。"""
        self.assertTrue(self.editor.tree.bind('<ButtonRelease-1>'))

    def test_dragged_width_is_saved_and_reopened(self):
        """拖寬第一欄 → 寫進資料檔；關掉視窗再開，第一欄還是那個寬度。"""
        self.assertTrue(self.drag(self.editor, 0, 260))
        self.assertEqual(self.on_disk()['column_widths'], [260] + self.defaults(COLUMNS[1:]))
        self.editor.close()
        reopened = self.open_editor()
        self.assertIsNot(reopened, self.editor)
        self.assertEqual(self.width_of(reopened, 0), 260)
        self.assertEqual(self.width_of(reopened, 1), self.defaults(COLUMNS)[1])

    def test_width_survives_reopening_the_vault(self):
        """記住的欄寬存在加密資料檔裡：重新開檔（等於下次開程式）之後還在，開檔整理也不會拿掉它。"""
        self.drag(self.editor, 2, 333)
        vault = ro_notes.Vault()
        self.assertTrue(vault.open(PASSWORD))
        self.assertEqual(vault.data['tables'][0]['column_widths'][2], 333)

    def test_plain_click_does_not_save(self):
        """只是點一下儲存格（沒有改欄寬）放開滑鼠：不存檔，也不多出 column_widths。"""
        with mock.patch.object(self.app, 'save', wraps=self.app.save) as save:
            self.assertFalse(self.editor.on_column_resized(None))
        save.assert_not_called()
        self.assertNotIn('column_widths', self.on_disk())

    def test_untouched_table_keeps_old_shape(self):
        """從來沒調過欄寬的表格，改儲存格存檔時不會多出 column_widths（資料和 v2.9 一樣）。"""
        self.assertTrue(self.editor.commit_cell(0, 0, '銅礦'))
        disk = self.on_disk()
        self.assertEqual(disk['rows'][0][0], '銅礦')
        self.assertNotIn('column_widths', disk)

    def test_widths_follow_columns(self):
        """記住欄寬之後搬欄、加欄、刪欄、復原：記住的寬度一直跟著原本那一欄。"""
        self.drag(self.editor, 0, 260)
        self.assertTrue(self.editor.move_column(0, 1))
        self.assertEqual(self.on_disk()['columns'], ['數量', '名稱', '備註'])
        self.assertEqual(self.on_disk()['column_widths'][1], 260)
        self.editor.add_column('價格', 0)
        self.assertEqual(self.on_disk()['columns'], ['價格', '數量', '名稱', '備註'])
        self.assertEqual(self.on_disk()['column_widths'][2], 260)
        self.assertEqual(len(self.on_disk()['column_widths']), 4)
        self.assertTrue(self.editor.delete_column(1, confirm=False))
        self.assertEqual(self.on_disk()['columns'], ['價格', '名稱', '備註'])
        self.assertEqual(self.on_disk()['column_widths'][1], 260)
        self.assertTrue(self.editor.undo())
        self.assertEqual(self.on_disk()['columns'], ['價格', '數量', '名稱', '備註'])
        self.assertEqual(self.on_disk()['column_widths'][2], 260)

    def test_each_table_has_its_own_widths(self):
        """每張表格各自記：調第一張的欄寬不會改到第二張。"""
        self.drag(self.editor, 0, 260)
        other = self.app.open_table_editor(self.app.data['tables'][1])
        self.addCleanup(self.destroy_window, other.window)
        self.assertEqual(self.width_of(other, 0), table_editor.default_column_width('王'))
        self.assertNotIn('column_widths', self.read_file(ro_notes.VAULT)['tables'][1])

    def test_release_after_close_does_nothing(self):
        """視窗關掉之後才收到的放開滑鼠事件：不出錯、不存檔。"""
        self.editor.close()
        self.assertFalse(self.editor.on_column_resized(None))

    def test_bad_stored_widths_open_fine(self):
        """資料裡的欄寬是壞的（字串、太寬）：表格照樣打得開，用預設或限制過的寬度。"""
        self.editor.close()
        self.table['column_widths'] = ['寬', 99999]
        editor = self.open_editor()
        self.assertEqual(self.width_of(editor, 0), table_editor.default_column_width('名稱'))
        self.assertEqual(self.width_of(editor, 1), table_editor.MAX_SAVED_WIDTH)
        self.assertEqual(self.width_of(editor, 2), table_editor.default_column_width('備註'))


# ---------------------------------------------------------------------------
# 分類順序
# ---------------------------------------------------------------------------

class OrderedCategoriesTest(unittest.TestCase):
    """ordered_categories：照記住的順序排，沒排過的照筆畫接在後面，「未分類」固定最後。"""

    def test_order_then_rest_then_uncategorized(self):
        """有記順序的照順序；沒記到的照筆畫；未分類最後。"""
        names = ['攻略', '打寶', '心得', '未分類', '任務']
        result = ro_notes.ordered_categories(names, ['心得', '攻略'])
        self.assertEqual(result[:2], ['心得', '攻略'])
        self.assertEqual(result[2:-1], stroke_sorted(['打寶', '任務']))
        self.assertEqual(result[-1], '未分類')

    def test_bad_order_values_are_ignored(self):
        """順序裡已經不存在、重複、不是文字、或是「未分類」的值都略過；順序不是清單時當成沒排過。"""
        names = ['攻略', '打寶']
        self.assertEqual(ro_notes.ordered_categories(names, ['打寶', '打寶', 3, None, '已刪除', '未分類', '攻略']),
                         ['打寶', '攻略', '未分類'])
        for broken in (None, 'abc', {'notes': []}):
            self.assertEqual(ro_notes.ordered_categories(names, broken), stroke_sorted(names) + ['未分類'])

    def test_uncategorized_always_present(self):
        """沒有任何分類時也有「未分類」；空白名稱不算分類。"""
        self.assertEqual(ro_notes.ordered_categories([], []), ['未分類'])
        self.assertEqual(ro_notes.ordered_categories(['', None], []), ['未分類'])


class CategoryOrderTest(TkCase):
    """「管理分類」的上移／下移：順序存進資料檔，左邊的分類篩選跟著變（v3.0）。"""

    def setUp(self):
        """建立 App。"""
        super().setUp()
        self.app = self.make_app(library_data())
        self.data = self.app.data

    def on_disk(self):
        """回傳目前資料檔裡的資料。"""
        return self.read_file(ro_notes.VAULT)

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

    def chosen(self, listbox):
        """回傳分類清單上選取的分類名稱。"""
        return listbox.get(listbox.curselection()[0]) if listbox.curselection() else None

    def sidebar(self):
        """回傳主視窗「遊戲筆記」左邊分類篩選清單的內容。"""
        return list(self.app.category_list.get(0, 'end'))

    def test_without_saved_order_categories_are_stroke_sorted(self):
        """還沒排過：照筆畫排、未分類在最後；只是打開程式不會改資料。"""
        notes = self.app.library_categories('notes')
        self.assertEqual(notes, ['全部'] + stroke_sorted(['攻略', '打寶', '心得']) + ['未分類'])
        self.assertNotIn('category_order', self.on_disk())

    def test_move_up_and_down(self):
        """選一個分類按上移、下移：一次移一格，存進資料檔；左邊的分類篩選也照新順序。"""
        start = self.app.library_categories('notes')[1:-1]
        last = start[-1]
        window, listbox = self.open_categories()
        self.pick(listbox, last)
        press(window, '▲ 上移')
        expected = start[:-2] + [last, start[-2]]
        self.assertEqual(list(listbox.get(0, 'end')), expected + ['未分類'])
        self.assertEqual(self.chosen(listbox), last)
        self.assertEqual(self.on_disk()['category_order']['notes'], expected)
        # 左邊的分類篩選（範圍是「全部資料」）：先照筆記分類的新順序，再接只有表格才有的「素材」。
        self.assertEqual(self.sidebar(), ['全部'] + expected + ['素材', '未分類'])
        press(window, '▲ 上移')
        self.assertEqual(list(listbox.get(0, 'end'))[0], last)
        self.assertEqual(self.chosen(listbox), last)
        press(window, '▲ 上移')
        self.assertEqual(list(listbox.get(0, 'end'))[0], last)
        press(window, '▼ 下移')
        self.assertEqual(list(listbox.get(0, 'end'))[1], last)
        self.assertEqual(self.on_disk()['category_order']['notes'][1], last)

    def test_uncategorized_stays_last(self):
        """「未分類」不能移，最後一個分類也不能移到它後面。"""
        names = self.app.library_categories('notes')[1:-1]
        self.assertFalse(self.app.move_category('notes', '未分類', -1))
        self.assertFalse(self.app.move_category('notes', names[-1], 1))
        self.assertFalse(self.app.move_category('notes', names[0], -1))
        self.assertFalse(self.app.move_category('notes', '不存在', 1))
        self.assertEqual(self.app.library_categories('notes')[-1], '未分類')
        self.assertNotIn('category_order', self.on_disk())

    def test_nothing_selected_does_nothing(self):
        """沒選分類就按上移：什麼都不做，也不存檔。"""
        window, listbox = self.open_categories()
        listbox.selection_clear(0, 'end')
        with mock.patch.object(self.app, 'save', wraps=self.app.save) as save:
            press(window, '▲ 上移')
        save.assert_not_called()

    def test_new_category_goes_last(self):
        """新增的分類排在最後（未分類前面）；原本的分類順序不變。"""
        before = self.app.library_categories('notes')[1:-1]
        window, listbox = self.open_categories()
        self.dialogs.string_answers = ['一一任務']
        press(window, '新增')
        self.assertEqual(list(listbox.get(0, 'end')), before + ['一一任務', '未分類'])
        self.assertEqual(self.chosen(listbox), '一一任務')
        self.assertEqual(self.on_disk()['category_order']['notes'], before + ['一一任務'])

    def test_rename_keeps_position(self):
        """重新命名的分類留在原本的位置；底下的筆記跟著改名。"""
        before = self.app.library_categories('notes')[1:-1]
        middle = before[1]
        window, listbox = self.open_categories()
        self.pick(listbox, middle)
        self.dialogs.string_answers = ['一一新名']
        press(window, '重新命名')
        after = list(listbox.get(0, 'end'))
        self.assertEqual(after[1], '一一新名')
        self.assertEqual(after[0], before[0])
        self.assertEqual(after[2], before[2])
        self.assertEqual(self.chosen(listbox), '一一新名')
        self.assertIn('一一新名', [note['category'] for note in self.on_disk()['notes']])

    def test_delete_removes_from_order(self):
        """刪除的分類也從順序裡拿掉；之後再新增同名分類，會排在最後。"""
        self.assertTrue(self.app.move_category('notes', self.app.library_categories('notes')[2], -1))
        first = self.app.library_categories('notes')[1]
        window, listbox = self.open_categories()
        self.pick(listbox, first)
        press(window, '刪除')
        self.assertNotIn(first, self.on_disk()['category_order']['notes'])
        self.dialogs.string_answers = [first]
        press(window, '新增')
        self.assertEqual(list(listbox.get(0, 'end'))[-2:], [first, '未分類'])

    def test_notes_and_tables_are_ordered_separately(self):
        """筆記分類和表格分類各自排；「全部資料」的分類篩選先照筆記的順序，再接只有表格才有的分類。"""
        window, listbox = self.open_categories()
        ro_notes_tables = self.app.library_categories('tables')[1:-1]
        self.assertEqual(ro_notes_tables, stroke_sorted(['素材', '攻略']))
        combo = [widget for widget in widgets_of(window, ro_notes.ttk.Combobox)][0]
        combo.set('表格')
        combo.event_generate('<<ComboboxSelected>>')
        self.assertEqual(list(listbox.get(0, 'end')), ro_notes_tables + ['未分類'])
        self.pick(listbox, ro_notes_tables[-1])
        press(window, '▲ 上移')
        tables = self.app.library_categories('tables')[1:-1]
        self.assertEqual(tables, list(reversed(ro_notes_tables)))
        self.assertEqual(self.on_disk()['category_order']['tables'], tables)
        self.assertNotIn('notes', self.on_disk()['category_order'])
        notes = self.app.library_categories('notes')[1:-1]
        union = self.app.library_categories()
        self.assertEqual(union, ['全部'] + notes + [name for name in tables if name not in notes] + ['未分類'])

    def test_note_form_follows_order(self):
        """編輯筆記時的分類下拉選單也照排好的順序。"""
        names = self.app.library_categories('notes')[1:-1]
        self.app.move_category('notes', names[-1], -1)
        reordered = self.app.library_categories('notes')[1:]
        self.assertEqual(reordered[-3:-1], [names[-1], names[-2]])

    def test_order_survives_reopen_and_bad_order_is_ignored(self):
        """順序存在加密資料檔裡，重新開檔還在；資料裡的順序如果是壞的，照筆畫排，不出錯。"""
        names = self.app.library_categories('notes')[1:-1]
        self.app.move_category('notes', names[-1], -1)
        vault = ro_notes.Vault()
        self.assertTrue(vault.open(PASSWORD))
        self.assertEqual(vault.data['category_order'], self.data['category_order'])
        self.data['category_order'] = 'broken'
        self.assertEqual(self.app.library_categories('notes')[1:-1], stroke_sorted(names))
        self.data['category_order'] = {'notes': 'broken'}
        self.assertEqual(self.app.library_categories('notes')[1:-1], stroke_sorted(names))
        self.assertTrue(self.app.move_category('notes', stroke_sorted(names)[-1], -1))
        self.assertIsInstance(self.data['category_order']['notes'], list)

    def test_window_has_move_buttons(self):
        """管理分類視窗有「▲ 上移」「▼ 下移」兩顆按鈕。"""
        window, _ = self.open_categories()
        labels = [str(widget.cget('text')) for widget in widgets_of(window, ro_notes.ttk.Button)]
        for label in ('新增', '重新命名', '刪除', '▲ 上移', '▼ 下移'):
            self.assertIn(label, labels)


if __name__ == '__main__':
    unittest.main()
