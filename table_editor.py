# -*- coding: utf-8 -*-
"""表格編輯器視窗（v2.5 規格第 9 節：功能一「隨時加行列」與功能二「批量新增、刪除」的表格部分）。

一張表一個視窗。資料以傳進來的 table dict 為準（就是 data['tables'] 裡的那個物件，不是複本），
畫面只是顯示；所有欄列運算都呼叫 table_ops，這個檔案不自己動資料的形狀。

【邏輯與畫面分開】
每個操作都是一個不需要視窗座標就能呼叫的方法，測試可以直接呼叫：
    add_rows(n)、insert_row()、delete_rows(位置清單)、delete_selected_rows(confirm=True)、
    add_column(名稱)、rename_column(i, 名稱)、delete_column(i)、move_column(i, 位移)、
    commit_cell(列, 欄, 內容)、paste_text(文字, 方式)、import_csv_text(文字)、undo()、
    copy_text()、select_all()、extend_selection(位移)、move_current(列位移, 欄位移)、step_cell(欄位移)。
滑鼠與鍵盤的處理函式（on_ 開頭）只負責把事件換成上面這些呼叫。

【鍵盤焦點】所有快捷鍵都綁在格線上，所以焦點必須留在格線（或編輯框）：工具列按鈕不接收
焦點（takefocus=False）；工具列與右鍵選單的每個操作都經過 focus_keeper，對話框關掉後呼叫
restore_focus；編輯框握著焦點被關掉時把焦點交還格線；Tab／Shift+Tab 在格線裡是換到下一格／上一格。
焦點不可以停在「視窗本身」（它沒有任何按鍵綁定）：視窗本身一拿到焦點，on_window_focus_in 就轉交給
格線。例如輸入到一半切到別的程式，編輯框因為失去焦點而關掉、被銷毀，切回來時 Tk 會把焦點給視窗本身。
要問使用者的地方都經過小方法（ask_text、ask_int、confirm、warn、info、ask_open_path、
ask_save_path、get_clipboard、set_clipboard），測試可以直接換掉。
需要畫面座標的只有 locate()、cell_bbox()、ensure_column_visible() 與 post_menu()。

【每一次操作的固定流程】
先提交並關閉輸入中的編輯框（D-13）→ 記下操作前的狀態 →（刪除列、刪除欄、覆蓋貼上先請 App 做
操作前備份）→ 呼叫 table_ops → 內容真的有變才記進復原紀錄、更新畫面並存檔一次（D-27）。
存檔失敗（app.save() 回傳 False）時，狀態列與視窗標題會標示「尚未儲存」。

【App 要提供的東西】
    app.root                              主視窗（當成這個視窗的上層）
    app.save() -> bool                    存檔，成功回傳 True
    app.backup_before(標籤)               操作前備份（失敗只提醒，不丟錯）
    app.register_table_editor(editor)     登記；app.unregister_table_editor(editor) 取消登記
    app.export_table_to(table, 路徑, parent=視窗) -> bool   匯出 CSV（失敗時自己顯示訊息）
選用（有才會用）：app.refresh_notes()、app.refresh_search()、app.unsaved。

【登記協定】（ro_notes.py 的 App.table_editors 用到）
    editor.table     正在編輯的表格 dict
    editor.close()   先提交輸入中的儲存格再關閉；不詢問、不丟錯，可以重複呼叫
    editor.lift()    把視窗拉到最前面
這個檔案不可以匯入 ro_notes（主程式是直接執行的檔案，匯入它會多出第二份模組）。
"""
import sys
from pathlib import Path
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog, filedialog

import table_ops

__all__ = ['TableEditor', 'column_id', 'clamp', 'display_text', 'default_column_width', 'saved_widths',
           'short_name', 'read_text_file']

# 復原紀錄最多保留幾步（規格：最近 20 步）。
UNDO_LIMIT = 20
# 「新增多列…」一次最多新增幾列。
MAX_NEW_ROWS = 1000
# 詢問欄名時，輸入了不能用的名稱最多可以重問幾次（避免無止境地問下去）。
NAME_PROMPT_TRIES = 3
# 目前欄的標題前面加上的記號。
CURRENT_MARK = '◆ '
# 儲存格裡的換行在格線上顯示成這個記號（資料本身不變）。
NEWLINE_MARK = ' ⏎ '
# 「新的一列」（還沒寫進表格的暫時空白列）在格線元件裡的代號。
PHANTOM_IID = 'new-row'
# 欄寬（像素）：最小、預設下限與上限。欄位不會自動擠壓，放不下時用水平捲軸（D-12）。
MIN_COLUMN_WIDTH = 60
# 記住的欄寬最多到多寬（資料被改過、或寫壞了時不會把格線撐得離譜）。
MAX_SAVED_WIDTH = 3000
# 表格 dict 裡記欄寬用的鍵（v3.0）：和 columns 一一對應的整數清單；舊版程式不認得，會原樣保留。
WIDTHS_KEY = 'column_widths'
NARROWEST_DEFAULT_WIDTH = 110
WIDEST_DEFAULT_WIDTH = 360
# 匯入的檔案大小上限（位元組）。
IMPORT_MAX_BYTES = 20 * 1024 * 1024
# 鍵盤與滑鼠事件裡代表「按著 Shift」的位元。
SHIFT_MASK = 0x0001
# 存檔失敗時顯示在狀態列右邊的文字。
UNSAVED_TEXT = '⚠ 尚未儲存（按這裡再試一次）'
# 狀態列與選單裡的欄名最多顯示幾個字。
SHORT_NAME_LIMIT = 24
# 方向鍵對應的（列位移, 欄位移）。
ARROW_STEPS = {'Up': (-1, 0), 'Down': (1, 0), 'Left': (0, -1), 'Right': (0, 1)}
# 工具列下方操作說明一開始的換行寬度（像素）。
HINT_WRAP = 1060
# 視窗開啟時的大小（寬, 高）；螢幕放不下時由主程式縮小（v2.9）。
WINDOW_SIZE = (1100, 700)
# 工具列下方的操作說明。
HINT_TEXT = ('雙擊或按 Enter／F2 編輯｜Enter 下一列・Tab 下一欄・Shift+Tab 上一欄・Esc 取消｜'
             'Ctrl+C 複製・Ctrl+V 貼上・Ctrl+Shift+V 貼上為新列｜Ctrl+A 全選・Delete 刪除選取列｜'
             'Ctrl+Z 復原｜雙擊欄名可改名，右鍵有更多操作')


# ---------------------------------------------------------------------------
# 不需要視窗的小工具
# ---------------------------------------------------------------------------

def column_id(index):
    """回傳第 index 欄在格線元件裡的代號（c0、c1…）。欄名只當標題文字，不當代號（D-09）。"""
    return 'c' + str(index)


def clamp(value, low, high):
    """把 value 收進 low～high 的範圍；high 比 low 小時回傳 low。"""
    if high < low:
        return low
    return max(low, min(high, value))


def display_text(value):
    """把儲存格內容轉成格線上顯示的文字：換行改用「⏎」表示，其他原樣（資料本身不會被改）。"""
    if isinstance(value, str):
        text = value
    elif value is None:
        text = ''
    else:
        text = str(value)
    if '\n' not in text and '\r' not in text:
        return text
    return text.replace('\r\n', '\n').replace('\r', '\n').replace('\n', NEWLINE_MARK)


def saved_widths(table):
    """回傳這張表格記住的欄寬（和欄數一樣長的整數清單）；沒有記過或某一欄的值不對時，那一欄用預設寬度。

    值會被限制在 MIN_COLUMN_WIDTH～MAX_SAVED_WIDTH 之間。
    """
    columns = table.get('columns') or []
    stored = table.get(WIDTHS_KEY)
    stored = stored if isinstance(stored, list) else []
    widths = []
    for position, name in enumerate(columns):
        value = stored[position] if position < len(stored) else None
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            widths.append(default_column_width(name))
        else:
            widths.append(clamp(int(value), MIN_COLUMN_WIDTH, MAX_SAVED_WIDTH))
    return widths


def default_column_width(name):
    """依欄名長度估計一開始的欄寬（像素）：中文這類全形字算兩個單位，結果收在 110～360 之間。"""
    units = 0
    for char in str(name):
        units += 2 if ord(char) > 0x2E7F else 1
    return clamp(units * 9 + 50, NARROWEST_DEFAULT_WIDTH, WIDEST_DEFAULT_WIDTH)


def short_name(name, limit=SHORT_NAME_LIMIT):
    """把太長的欄名截短（後面加「…」），並把換行換成空白，給狀態列、選單與確認框使用。"""
    text = ' '.join(str(name).split())
    if len(text) <= limit:
        return text
    return text[:limit] + '…'


def read_text_file(path):
    """讀取要匯入的文字檔並回傳內容。

    有 UTF-16 的 BOM 就用 UTF-16，否則先試 UTF-8（可以有 BOM），再試 Big5（Excel 另存的 CSV 常見）。
    檔案超過 20 MB 或編碼認不出來時丟 ValueError；讀不到檔案丟 OSError。
    """
    path = Path(path)
    if path.stat().st_size > IMPORT_MAX_BYTES:
        raise ValueError('檔案太大（超過 20 MB），無法匯入。')
    raw = path.read_bytes()
    if raw.startswith((b'\xff\xfe', b'\xfe\xff')):
        encodings = ('utf-16',)
    else:
        encodings = ('utf-8-sig', 'cp950')
    for encoding in encodings:
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValueError('檔案的文字編碼無法辨識（支援 UTF-8、UTF-16 與 Big5）。')


def shift_held(event):
    """判斷一個鍵盤或滑鼠事件發生時有沒有按著 Shift；event 是 None 或沒有狀態時當成沒有。"""
    state = getattr(event, 'state', 0)
    return isinstance(state, int) and bool(state & SHIFT_MASK)


def call_if_present(target, name):
    """target 有名叫 name 的方法就呼叫它（沒有就略過）；用在 App 的選用功能上。"""
    method = getattr(target, name, None)
    if callable(method):
        method()


# ---------------------------------------------------------------------------
# 表格編輯器
# ---------------------------------------------------------------------------

class TableEditor:
    """一張表格的編輯視窗：格線、工具列、右鍵選單、儲存格編輯框、復原與存檔狀態。"""

    def __init__(self, app, table):
        """建立視窗並向 App 登記。app 要提供的東西見檔案開頭的說明；table 是要編輯的表格 dict。"""
        self.app = app
        self.table = table
        # closed：視窗已經關閉；_closing：正在關閉（還要提交最後一格）。
        self.closed = False
        self._closing = False
        # 復原紀錄：[(操作名稱, 操作前的狀態), ...]，最多 UNDO_LIMIT 筆。
        self.undo_stack = []
        # 最近一次存檔失敗、修改還沒寫進磁碟時為 True。
        self.unsaved = False
        # 目前的儲存格與 Shift 延伸選取的起點（都是從 0 開始的位置）。
        self.current_row = 0
        self.current_col = 0
        self.anchor_row = 0
        # 各欄的寬度（與 table['columns'] 一一對應）。
        self.widths = []
        # 編輯框：(輸入框元件, (列, 欄), 開啟當下的捲動位置)；沒有開著時都是 None。
        self._overlay = None
        self._overlay_cell = None
        self._overlay_view = None
        # 畫面上是不是正顯示著「新的一列」（還沒寫進表格的暫時空白列）。
        self._phantom_shown = False
        self._tree_size = None
        self._menu = None
        # 操作說明目前的換行寬度（像素）；視窗寬度改變時會跟著調整。
        self._hint_wrap = HINT_WRAP
        self.buttons = {}
        table_ops.normalize(table)
        # v3.0：每張表格記住自己的欄寬（存在表格 dict 的 column_widths），開啟時照記住的寬度排。
        self.widths = saved_widths(table)
        self.window = tk.Toplevel(app.root)
        # 先隱藏，內容建好、放到主視窗正中央之後才顯示（v2.9）。
        self.window.withdraw()
        self.build()
        self.refresh()
        if self.table['rows']:
            self.set_current(0, 0)
        app.register_table_editor(self)
        self.window.protocol('WM_DELETE_WINDOW', self.close)
        self.window.bind('<Destroy>', self.on_window_destroyed)
        # 焦點落在視窗本身時轉交給格線（視窗本身沒有按鍵綁定，快捷鍵都綁在格線上）。
        self.window.bind('<FocusIn>', self.on_window_focus_in)
        self.refresh_save_state()
        self.show_window()
        self.focus_grid()

    def show_window(self):
        """把視窗放到主視窗的正中央後顯示（v2.9）。

        主程式有提供 app.place_child(視窗, (寬, 高)) 時交給它（它會算位置、確保不跑出螢幕）；
        沒有提供時只設定大小，位置交給作業系統。
        """
        place = getattr(self.app, 'place_child', None)
        if callable(place):
            place(self.window, WINDOW_SIZE)
        else:
            self.window.geometry(str(WINDOW_SIZE[0]) + 'x' + str(WINDOW_SIZE[1]))
        self.window.deiconify()

    # ----------------------------------------------------------------- 建立畫面

    def build(self):
        """建立視窗內容：兩排工具列、操作說明、格線（含垂直與水平捲軸）與狀態列。"""
        window = self.window
        self.update_title()
        window.minsize(880, 460)
        toolbar = ttk.Frame(window, padding=(8, 8, 8, 2))
        toolbar.pack(fill='x')
        for group in self.toolbar_actions():
            line = ttk.Frame(toolbar)
            line.pack(fill='x', pady=2)
            for label, command in group:
                style = 'Accent.TButton' if label.startswith('新增') else 'TButton'
                # takefocus=False：用滑鼠按按鈕時鍵盤焦點留在格線（或編輯框）上，不會被按鈕拿走；
                # 做完之後再由 focus_keeper 確認焦點回到格線，快捷鍵才會一直有作用。
                button = ttk.Button(line, text=label, command=self.focus_keeper(command), style=style,
                                    takefocus=False)
                button.pack(side='left', padx=3)
                self.buttons[label] = button
        self.hint_label = ttk.Label(window, text=HINT_TEXT, foreground='#9b7782', wraplength=HINT_WRAP,
                                    justify='left')
        self.hint_label.pack(fill='x', padx=12, pady=(2, 4))
        self.hint_label.bind('<Configure>', self.on_hint_resized)
        # 狀態列要比格線先排進版面，視窗縮小時才不會被擠出去。
        status = ttk.Frame(window)
        status.pack(side='bottom', fill='x')
        self.status_var = tk.StringVar(master=window)
        self.note_var = tk.StringVar(master=window)
        self.unsaved_var = tk.StringVar(master=window)
        ttk.Label(status, textvariable=self.status_var, style='Status.TLabel', anchor='w').pack(
            side='left', fill='x')
        self.unsaved_label = ttk.Label(status, textvariable=self.unsaved_var, style='Status.TLabel',
                                       foreground='#b03a4a', cursor='hand2')
        self.unsaved_label.pack(side='right')
        self.unsaved_label.bind('<Button-1>', self.on_unsaved_clicked)
        ttk.Label(status, textvariable=self.note_var, style='Status.TLabel', anchor='w').pack(
            side='left', fill='x', expand=True)
        self.build_grid(window)

    def build_grid(self, window):
        """建立格線：Treeview 加上垂直與水平捲軸，三者用 grid 排版，捲軸不會被擠出視窗（D-12）。"""
        body = ttk.Frame(window, padding=(8, 2, 8, 6))
        body.pack(fill='both', expand=True)
        self.body = body
        self.tree = ttk.Treeview(body, show='headings', selectmode='extended')
        self.yscroll = ttk.Scrollbar(body, orient='vertical', command=self.scroll_rows)
        self.xscroll = ttk.Scrollbar(body, orient='horizontal', command=self.scroll_columns)
        self.tree.configure(yscrollcommand=self.on_rows_scrolled, xscrollcommand=self.on_columns_scrolled)
        self.tree.grid(row=0, column=0, sticky='nsew')
        self.yscroll.grid(row=0, column=1, sticky='ns')
        self.xscroll.grid(row=1, column=0, sticky='ew')
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=1)
        self.tree.tag_configure('phantom', background='#fbf3ea')
        self.bind_grid()

    def bind_grid(self):
        """把格線的滑鼠與鍵盤事件接到處理函式（處理函式只負責換成操作方法的呼叫）。"""
        bindings = [
            ('<Button-1>', self.on_click),
            ('<Double-Button-1>', self.on_double_click),
            ('<Button-3>', self.on_right_click),
            ('<MouseWheel>', self.on_wheel),
            ('<Configure>', self.on_tree_resized),
            ('<ButtonRelease-1>', self.on_column_resized),
            ('<<TreeviewSelect>>', self.on_select),
            ('<Return>', self.on_key_edit),
            ('<KP_Enter>', self.on_key_edit),
            ('<F2>', self.on_key_edit),
            ('<Delete>', self.on_key_delete),
            ('<Control-a>', self.on_key_select_all),
            ('<Control-A>', self.on_key_select_all),
            ('<Control-c>', self.on_key_copy),
            ('<Control-C>', self.on_key_copy),
            ('<Control-v>', self.on_key_paste),
            ('<Control-V>', self.on_key_paste),
            ('<Control-z>', self.on_key_undo),
            ('<Control-Z>', self.on_key_undo),
            ('<Up>', self.on_key_move),
            ('<Down>', self.on_key_move),
            ('<Left>', self.on_key_move),
            ('<Right>', self.on_key_move),
            ('<Prior>', self.on_key_page),
            ('<Next>', self.on_key_page),
            ('<Tab>', self.on_key_tab),
            ('<Shift-Tab>', self.on_key_back_tab),
            ('<ISO_Left_Tab>', self.on_key_back_tab),
        ]
        for sequence, handler in bindings:
            try:
                self.tree.bind(sequence, handler)
            except tk.TclError:
                # 有些平台沒有 ISO_Left_Tab 這個按鍵名稱，略過即可。
                continue

    def toolbar_actions(self):
        """回傳工具列的內容：兩排 [(按鈕文字, 要執行的方法), ...]（第一排是列與資料，第二排是欄）。"""
        row_tools = [
            ('新增列', self.add_row),
            ('新增多列…', self.prompt_add_rows),
            ('插入列', self.insert_row),
            ('刪除選取列', self.delete_selected_rows),
            ('復原', self.undo),
            ('貼上為新列', self.paste_as_new_rows),
            ('匯入 CSV', self.import_csv),
            ('匯出 CSV', self.export_csv),
        ]
        column_tools = [
            ('新增欄', self.prompt_add_column),
            ('重新命名欄', self.prompt_rename_column),
            ('刪除欄', self.delete_column),
            ('欄左移', self.move_current_column_left),
            ('欄右移', self.move_current_column_right),
        ]
        return [row_tools, column_tools]

    # ----------------------------------------------------------------- 詢問使用者（測試可以換掉）

    # 每一個對話框關掉之後都把鍵盤焦點放回格線（restore_focus），快捷鍵才會繼續有作用。

    def ask_text(self, title, prompt, initial=''):
        """請使用者輸入一段文字；回傳輸入的字串，按取消回傳 None。

        輸入框裡被刪到一半的表情符號（落單的代理字元）會先拿掉，不會變成欄名的一部分。
        """
        answer = simpledialog.askstring(title, prompt, initialvalue=initial, parent=self.window)
        self.restore_focus()
        return table_ops.clean_text(answer)

    def ask_int(self, title, prompt, initial=1, minimum=1, maximum=MAX_NEW_ROWS):
        """請使用者輸入一個整數（限制在 minimum～maximum）；按取消回傳 None。"""
        answer = simpledialog.askinteger(title, prompt, initialvalue=initial, minvalue=minimum,
                                         maxvalue=maximum, parent=self.window)
        self.restore_focus()
        return answer

    def confirm(self, title, message):
        """問使用者一個「是／否」的問題，回傳是否選了「是」。"""
        answer = bool(messagebox.askyesno(title, message, parent=self.window))
        self.restore_focus()
        return answer

    def warn(self, title, message):
        """顯示一則警告訊息（例如欄名不能用、檔案讀不到）。"""
        messagebox.showwarning(title, message, parent=self.window)
        self.restore_focus()

    def info(self, title, message):
        """顯示一則提示訊息（例如還沒選取要刪除的列）。"""
        messagebox.showinfo(title, message, parent=self.window)
        self.restore_focus()

    def ask_open_path(self):
        """請使用者選一個要匯入的 CSV 檔；回傳路徑，按取消回傳空字串。"""
        path = filedialog.askopenfilename(
            parent=self.window, filetypes=[('CSV', '*.csv'), ('文字檔', '*.txt'), ('所有檔案', '*.*')])
        self.restore_focus()
        return path

    def ask_save_path(self):
        """請使用者選匯出 CSV 要存到哪裡；回傳路徑，按取消回傳空字串。"""
        path = filedialog.asksaveasfilename(
            parent=self.window, defaultextension='.csv', filetypes=[('CSV', '*.csv')])
        self.restore_focus()
        return path

    def get_clipboard(self):
        """回傳剪貼簿裡的文字；剪貼簿是空的或不是文字時回傳空字串。"""
        try:
            return self.window.clipboard_get()
        except tk.TclError:
            return ''

    def set_clipboard(self, text):
        """把文字放進剪貼簿。"""
        self.window.clipboard_clear()
        self.window.clipboard_append(text)

    # ----------------------------------------------------------------- 基本狀態

    def view_alive(self):
        """視窗還在（沒有被銷毀）時回傳 True；畫面相關的動作都先問這個。"""
        try:
            return bool(self.window.winfo_exists())
        except tk.TclError:
            return False

    def prepare(self):
        """每個操作開始前呼叫：先提交並關閉輸入中的編輯框（D-13）。視窗已經關閉時回傳 False，操作就不做。"""
        if self.closed or self._closing:
            return False
        self.commit_overlay()
        return not self.closed

    def row_count(self):
        """回傳表格目前有幾列。"""
        return len(self.table['rows'])

    def column_count(self):
        """回傳表格目前有幾欄。"""
        return len(self.table['columns'])

    def valid_column(self, index):
        """判斷 index 是不是一個存在的欄位置。"""
        return isinstance(index, int) and not isinstance(index, bool) and 0 <= index < self.column_count()

    def snapshot(self):
        """複製目前的欄名與所有列（操作前呼叫，之後用來判斷有沒有變、以及復原）。"""
        return table_ops.copy_state(self.table)

    def changed_since(self, before):
        """判斷表格的欄名或內容和 before（snapshot 的結果）比起來有沒有變。"""
        return self.table['columns'] != before['columns'] or self.table['rows'] != before['rows']

    def remember(self, label, before):
        """把一次操作記進復原紀錄（label 是操作名稱，before 是操作前的狀態）；只留最近 20 步。"""
        self.undo_stack.append((label, before))
        del self.undo_stack[:-UNDO_LIMIT]

    def backup(self, tag):
        """破壞性的操作（刪除列、刪除欄、覆蓋貼上）之前，請 App 先留一份操作前備份。回傳備份是否成功。"""
        return bool(self.app.backup_before(tag))

    def save(self):
        """請 App 存檔一次；失敗時把這個視窗標示成「尚未儲存」。回傳是否成功。"""
        ok = bool(self.app.save())
        self.unsaved = not ok
        self.refresh_save_state()
        return ok

    def remember_widths(self, force=False):
        """把目前的欄寬寫進表格 dict（column_widths）；有改變回傳 True。不存檔。

        使用者調過欄寬（force=True）或這張表格本來就記著欄寬時才寫；
        從來沒調過、而且都是預設寬度的表格不多出這個鍵（資料和以前一模一樣）。
        """
        widths = [int(value) for value in self.widths]
        if not force and WIDTHS_KEY not in self.table:
            if widths == [default_column_width(name) for name in self.table['columns']]:
                return False
        if self.table.get(WIDTHS_KEY) == widths:
            return False
        self.table[WIDTHS_KEY] = widths
        return True

    def on_column_resized(self, event=None):
        """在格線上放開滑鼠：如果剛才拖拉改變了欄寬，就記進表格並存檔（v3.0）。回傳是否有存。"""
        if not self.view_alive() or self.closed:
            return False
        self.sync_widths()
        # 和表格裡記住的（沒記過就是預設寬度）一樣：只是點了一下，不用存。
        if self.widths == saved_widths(self.table):
            return False
        if not self.remember_widths(force=True):
            return False
        return self.save()

    def persist(self, columns_changed):
        """一次操作的收尾：存檔一次，再請主視窗更新會受影響的清單（欄位有變時才更新筆記頁的清單）。

        欄位有變（加欄、刪欄、搬欄、復原）時，記住的欄寬也跟著那一欄更新（見 remember_widths）。
        """
        self.remember_widths()
        ok = self.save()
        if columns_changed:
            call_if_present(self.app, 'refresh_notes')
        call_if_present(self.app, 'refresh_search')
        return ok

    def retry_save(self):
        """「尚未儲存」時再存一次（按狀態列的提示文字會呼叫）。回傳是否成功。"""
        if not self.prepare():
            return False
        ok = self.save()
        self.note('已儲存' if ok else '仍然無法儲存')
        return ok

    def is_unsaved(self):
        """回傳目前是不是有修改還沒寫進磁碟（App 有提供 unsaved 時以它為準）。"""
        flag = getattr(self.app, 'unsaved', None)
        if isinstance(flag, bool):
            return flag
        return self.unsaved

    def refresh_save_state(self):
        """依目前的存檔狀態更新「尚未儲存」的標示（狀態列右邊與視窗標題）。App 每次存檔後也會呼叫。"""
        self.unsaved = self.is_unsaved()
        if not self.view_alive():
            return
        self.unsaved_var.set(UNSAVED_TEXT if self.unsaved else '')
        self.update_title()

    def update_title(self):
        """依表格名稱更新視窗標題（主視窗改了表格名稱後會呼叫）；尚未儲存時在後面註明。"""
        if not self.view_alive():
            return
        title = '表格：' + str(self.table.get('name', ''))
        if self.unsaved:
            title += '（尚未儲存）'
        self.window.title(title)

    def note(self, text):
        """在狀態列中間顯示剛才做了什麼（例如「已刪除 3 列」）。"""
        if self.view_alive():
            self.note_var.set(text)

    def focus_grid(self):
        """把鍵盤焦點放回格線（對話框關掉之後快捷鍵才會繼續有作用）。"""
        try:
            self.tree.focus_set()
        except tk.TclError:
            pass

    def has_focus(self, widget):
        """判斷鍵盤焦點現在是不是在 widget 上；焦點在別的程式、視窗沒有顯示或查不到時回傳 False。"""
        try:
            return str(self.window.tk.call('focus')) == str(widget)
        except tk.TclError:
            return False

    def restore_focus(self):
        """把鍵盤焦點放回該在的地方：編輯框開著就給編輯框，否則給格線；視窗已經關閉時不做事。

        所有快捷鍵（Delete、Ctrl+Z、Ctrl+C、Ctrl+V、Enter、F2、方向鍵…）都綁在格線上，
        焦點一旦留在別處（按鈕、視窗本身）它們就全部沒有反應，所以每個操作與對話框結束後都會呼叫。
        """
        if self.closed or self._closing or not self.view_alive():
            return
        entry = self._overlay
        if entry is None:
            self.focus_grid()
            return
        try:
            entry.focus_set()
        except tk.TclError:
            self.focus_grid()

    def run_command(self, command):
        """執行工具列或右鍵選單的一個操作並回傳它的結果；不論成功、取消或出錯，結束後都把焦點放回格線。"""
        try:
            return command()
        finally:
            self.restore_focus()

    def focus_keeper(self, command):
        """把一個操作包成「做完之後把鍵盤焦點放回格線」的函式，給工具列按鈕與右鍵選單使用。"""
        def keeper():
            """執行原本的操作，然後把鍵盤焦點放回格線。"""
            return self.run_command(command)
        return keeper

    def report_error(self):
        """把剛攔下的錯誤交給 Tk 主視窗的錯誤回報（主程式會寫進記錄檔並顯示「操作失敗」）。"""
        try:
            root = self.app.root.nametowidget('.')
            root.report_callback_exception(*sys.exc_info())
        except Exception:
            pass

    # ----------------------------------------------------------------- 顯示

    def refresh(self):
        """依表格目前的內容重畫整個格線：欄位標題、所有列，並把目前位置收進合法範圍。"""
        if not self.view_alive():
            return
        self.configure_columns()
        self.refresh_rows()

    def fit_widths(self):
        """讓 self.widths 的長度等於欄數：多的丟掉，少的依欄名補上預設寬度。"""
        columns = self.table['columns']
        del self.widths[len(columns):]
        for position in range(len(self.widths), len(columns)):
            self.widths.append(default_column_width(columns[position]))

    def sync_widths(self):
        """把使用者拖拉過的欄寬記下來；結構變動（加欄、刪欄、搬欄）重畫之後才能保留原本的寬度。"""
        widths = []
        for position, name in enumerate(self.table['columns']):
            try:
                widths.append(int(self.tree.column(column_id(position), 'width')))
            except (tk.TclError, ValueError):
                widths.append(default_column_width(name))
        self.widths = widths

    def configure_columns(self):
        """依表格的欄位重設格線的欄：代號是 c0、c1…，寬度固定不自動擠壓（放不下就用水平捲軸）。"""
        self.fit_widths()
        count = self.column_count()
        self.current_col = clamp(self.current_col, 0, count - 1)
        self.tree.configure(columns=[column_id(position) for position in range(count)],
                            displaycolumns='#all')
        for position in range(count):
            self.tree.column(column_id(position), width=self.widths[position],
                             minwidth=MIN_COLUMN_WIDTH, stretch=False, anchor='w')
        self.update_headings()

    def heading_text(self, index):
        """回傳第 index 欄的標題文字：目前欄的前面加上「◆」記號。"""
        name = display_text(self.table['columns'][index])
        if index == self.current_col:
            return CURRENT_MARK + name
        return name

    def update_headings(self):
        """更新所有欄的標題文字（欄名有變，或目前欄換了的時候呼叫）。"""
        if not self.view_alive():
            return
        for position in range(self.column_count()):
            try:
                self.tree.heading(column_id(position), text=self.heading_text(position), anchor='w')
            except tk.TclError:
                # 格線的欄數還沒跟上表格（正在重畫的途中）：等一下 refresh 會整個重設。
                return

    def display_row(self, row):
        """把一列資料轉成格線上顯示的文字清單。"""
        return [display_text(cell) for cell in row]

    def refresh_rows(self):
        """重新列出所有列（列的代號就是它的位置），盡量保留原本的選取，並把目前位置收進合法範圍。"""
        if not self.view_alive():
            return
        tree = self.tree
        keep = self.selected_rows()
        tree.delete(*tree.get_children())
        self._phantom_shown = False
        for position, row in enumerate(self.table['rows']):
            tree.insert('', 'end', iid=str(position), values=self.display_row(row))
        total = self.row_count()
        self.current_row = clamp(self.current_row, 0, total - 1)
        self.current_col = clamp(self.current_col, 0, self.column_count() - 1)
        self.anchor_row = clamp(self.anchor_row, 0, total - 1)
        self.select_rows(keep)
        if total:
            tree.focus(str(self.current_row))
        self.update_status()

    def show_row(self, row):
        """只更新格線上的某一列（改了一格之後用，不必整個重畫）。"""
        if not self.view_alive():
            return
        iid = str(row)
        if 0 <= row < self.row_count() and self.tree.exists(iid):
            self.tree.item(iid, values=self.display_row(self.table['rows'][row]))
        else:
            self.refresh_rows()

    def status_text(self):
        """組出狀態列的文字：目前位置、欄名、總列數與選取的列數。"""
        total = self.row_count()
        selected = len(self.selected_rows())
        if self._phantom_shown and self.current_row >= total:
            position = '新的一列（輸入內容後才會建立）'
        elif total == 0:
            position = '還沒有資料列'
        else:
            position = '第 ' + str(self.current_row + 1) + ' 列'
        name = ''
        if self.valid_column(self.current_col):
            name = short_name(self.table['columns'][self.current_col])
        return (position + '・欄「' + name + '」・共 ' + str(total) + ' 列・已選取 '
                + str(selected) + ' 列')

    def update_status(self):
        """更新狀態列左邊的位置說明。"""
        if self.view_alive():
            self.status_var.set(self.status_text())

    # ----------------------------------------------------------------- 選取與目前位置

    def row_of(self, iid):
        """把格線上的列代號換成列的位置（整數）；「新的一列」或看不懂的代號回傳 None。"""
        try:
            return int(iid)
        except (TypeError, ValueError):
            return None

    def iid_of(self, row):
        """回傳某一列在格線上的代號；位置超過最後一列時是「新的一列」的代號。"""
        if row >= self.row_count():
            return PHANTOM_IID
        return str(row)

    def selected_rows(self):
        """回傳目前選取的列的位置（由小到大）；不含「新的一列」。"""
        if not self.view_alive():
            return []
        total = self.row_count()
        found = []
        for iid in self.tree.selection():
            row = self.row_of(iid)
            if row is not None and 0 <= row < total:
                found.append(row)
        return sorted(found)

    def select_rows(self, rows):
        """把選取換成指定的那些列（超出範圍的略過；空清單表示清除選取）。"""
        if not self.view_alive():
            return
        total = self.row_count()
        wanted = sorted({row for row in rows if isinstance(row, int) and 0 <= row < total})
        self.tree.selection_set([str(row) for row in wanted])

    def select_all(self):
        """Ctrl+A：選取所有列。回傳選取了幾列。"""
        if not self.prepare():
            return 0
        total = self.row_count()
        self.select_rows(range(total))
        self.update_status()
        return total

    def set_current(self, row, col, select=True):
        """把目前的儲存格移到 (row, col)（超出範圍會收進來）；select 為 True 時同時只選取那一列。"""
        total = self.row_count()
        self.current_row = clamp(row, 0, total - 1)
        self.current_col = clamp(col, 0, self.column_count() - 1)
        if select and total and self.view_alive():
            iid = str(self.current_row)
            self.tree.selection_set(iid)
            self.tree.focus(iid)
            self.tree.see(iid)
            self.anchor_row = self.current_row
        self.update_headings()
        self.update_status()

    def reselect_current(self):
        """讓選取回到目前的那一列（「新的一列」消失之後用）。"""
        if self.row_count() and self.view_alive():
            iid = str(clamp(self.current_row, 0, self.row_count() - 1))
            self.tree.selection_set(iid)
            self.tree.focus(iid)

    def move_current(self, drow, dcol):
        """方向鍵：把目前的儲存格移動 (drow, dcol)，並只選取那一列。回傳新的 (列, 欄)。"""
        if not self.prepare():
            return (self.current_row, self.current_col)
        self.set_current(self.current_row + drow, self.current_col + dcol)
        if dcol:
            self.ensure_column_visible(self.current_col)
        return (self.current_row, self.current_col)

    def step_cell(self, dcol):
        """Tab（dcol=1）或 Shift+Tab（dcol=-1）：沒有在編輯時，把目前的儲存格往右或往左移一格。

        到了這一列的最後一欄再往右，就換到下一列的第一欄；第一欄再往左，回到上一列的最後一欄。
        已經在最後一格或第一格時留在原地，不會產生新的一列。回傳新的 (列, 欄)。
        """
        if not self.prepare():
            return (self.current_row, self.current_col)
        total = self.row_count()
        if not total:
            return (self.current_row, self.current_col)
        row, col = self.next_cell(self.current_row, self.current_col, 0, dcol)
        if row >= total:
            return (self.current_row, self.current_col)
        self.set_current(row, col)
        self.ensure_column_visible(col)
        return (row, col)

    def extend_selection(self, delta):
        """Shift+上下鍵：從起點延伸選取到往上或往下 delta 列的位置。回傳選取的列的位置清單。"""
        if not self.prepare():
            return []
        total = self.row_count()
        if not total:
            return []
        anchor = clamp(self.anchor_row, 0, total - 1)
        row = clamp(self.current_row + delta, 0, total - 1)
        self.current_row = row
        low, high = min(anchor, row), max(anchor, row)
        chosen = list(range(low, high + 1))
        self.select_rows(chosen)
        self.tree.focus(str(row))
        self.tree.see(str(row))
        self.update_status()
        return chosen

    # ----------------------------------------------------------------- 列的操作

    def add_rows(self, count=1, index=None):
        """新增 count 列空白列：index 為 None 時加在最後，否則插在第 index 列的位置。

        回傳新列的位置清單（沒有新增時是空清單）。一次最多 MAX_NEW_ROWS 列。
        """
        if not self.prepare():
            return []
        try:
            count = int(count)
        except (TypeError, ValueError):
            return []
        if count < 1:
            return []
        count = min(count, MAX_NEW_ROWS)
        before = self.snapshot()
        created = table_ops.insert_rows(self.table, index, count)
        if not created:
            return []
        self.remember('新增 ' + str(len(created)) + ' 列', before)
        self.refresh_rows()
        self.set_current(created[0], self.current_col)
        self.select_rows(created)
        self.update_status()
        self.note('已新增 ' + str(len(created)) + ' 列')
        self.persist(False)
        return created

    def add_row(self):
        """「新增列」：在最後加一列空白列。回傳新列的位置清單。"""
        return self.add_rows(1)

    def prompt_add_rows(self):
        """「新增多列…」：問要新增幾列，然後加在最後。回傳新列的位置清單（取消時是空清單）。"""
        if not self.prepare():
            return []
        count = self.ask_int('新增多列', '要在最後新增幾列？（1～' + str(MAX_NEW_ROWS) + '）',
                             initial=5, minimum=1, maximum=MAX_NEW_ROWS)
        if not count:
            return []
        return self.add_rows(count)

    def insert_row(self, below=False):
        """「插入列」：在目前這一列的上方（below 為 True 時是下方）插入一列空白列。回傳新列的位置清單。"""
        if not self.prepare():
            return []
        if not self.row_count():
            return self.add_rows(1)
        index = clamp(self.current_row, 0, self.row_count() - 1)
        if below:
            index += 1
        return self.add_rows(1, index)

    def insert_row_below(self):
        """右鍵選單「在下方插入列」。"""
        return self.insert_row(below=True)

    def delete_rows(self, indexes, confirm=True):
        """刪除指定位置的多列，回傳實際刪除的列數。

        不論幾列都只確認一次（確認框顯示列數）；刪除前先做操作前備份；沒有可刪的列時顯示提示。
        confirm=False 時不詢問（給測試或已經問過的情況使用）。
        """
        if not self.prepare():
            return 0
        total = self.row_count()
        targets = sorted({index for index in indexes
                          if isinstance(index, int) and not isinstance(index, bool) and 0 <= index < total})
        if not targets:
            self.info('提示', '請先選取要刪除的列。')
            return 0
        if confirm and not self.confirm(
                '刪除列',
                '確定刪除選取的 ' + str(len(targets)) + ' 列？\n'
                '（刪除後可以按「復原」或 Ctrl+Z 還原；表格視窗關閉後就不能復原。）'):
            return 0
        before = self.snapshot()
        self.backup('刪除列')
        removed = table_ops.delete_rows(self.table, targets)
        if not removed:
            return 0
        self.remember('刪除 ' + str(removed) + ' 列', before)
        self.select_rows([])
        self.refresh_rows()
        self.set_current(targets[0], self.current_col)
        self.note('已刪除 ' + str(removed) + ' 列')
        self.persist(False)
        return removed

    def delete_selected_rows(self, confirm=True):
        """「刪除選取列」與 Delete 鍵：刪除目前選取的所有列（只確認一次）。回傳刪除的列數。"""
        if not self.prepare():
            return 0
        return self.delete_rows(self.selected_rows(), confirm)

    # ----------------------------------------------------------------- 欄的操作

    def prompt_column_name(self, title, prompt, initial, ignore_index=None):
        """請使用者輸入欄名；名稱不能用（空白、重複）時說明原因並重問。回傳可用的名稱，取消時回傳 None。"""
        for _attempt in range(NAME_PROMPT_TRIES):
            answer = self.ask_text(title, prompt, initial)
            if answer is None:
                return None
            error = table_ops.validate_column_name(self.table, answer, ignore_index)
            if not error:
                return answer.strip()
            self.warn('欄位名稱不能使用', error)
            initial = answer
        return None

    def add_column(self, name, index=None):
        """新增一欄（index 為 None 時加在最後，否則插在那個位置），每一列補上空白儲存格。

        回傳新欄的位置（可能是 0，請用 is not None 判斷）；欄名不能用時顯示原因並回傳 None。
        """
        if not self.prepare():
            return None
        error = table_ops.validate_column_name(self.table, name)
        if error:
            self.warn('欄位名稱不能使用', error)
            return None
        self.sync_widths()
        before = self.snapshot()
        position = table_ops.add_column(self.table, name, index)
        self.widths.insert(position, default_column_width(self.table['columns'][position]))
        self.remember('新增欄', before)
        self.current_col = position
        self.refresh()
        self.ensure_column_visible(position)
        self.note('已新增欄「' + short_name(self.table['columns'][position]) + '」')
        self.persist(True)
        return position

    def prompt_add_column(self, index=None):
        """「新增欄」：問新欄位的名稱，然後加在最後（index 有給時插在那個位置）。回傳新欄的位置或 None。"""
        if not self.prepare():
            return None
        name = self.prompt_column_name('新增欄', '新欄位的名稱：', table_ops.unique_column_name(self.table))
        if name is None:
            return None
        return self.add_column(name, index)

    def rename_column(self, index, name):
        """把第 index 欄改名，這一欄的資料完全保留（D-08）。回傳是否真的改了。"""
        if not self.prepare():
            return False
        if not self.valid_column(index):
            return False
        error = table_ops.validate_column_name(self.table, name, ignore_index=index)
        if error:
            self.warn('欄位名稱不能使用', error)
            return False
        before = self.snapshot()
        if not table_ops.rename_column(self.table, index, name):
            return False
        self.remember('重新命名欄', before)
        self.update_headings()
        self.update_status()
        self.note('欄位已改名為「' + short_name(self.table['columns'][index]) + '」')
        self.persist(True)
        return True

    def prompt_rename_column(self, index=None):
        """「重新命名欄」與雙擊標題：問新名稱後改名（index 沒給時是目前欄）。回傳是否真的改了。"""
        if not self.prepare():
            return False
        if index is None:
            index = self.current_col
        if not self.valid_column(index):
            return False
        old = self.table['columns'][index]
        name = self.prompt_column_name('重新命名欄', '欄位「' + short_name(old) + '」的新名稱：', old,
                                       ignore_index=index)
        if name is None:
            return False
        return self.rename_column(index, name)

    def delete_column(self, index=None, confirm=True):
        """刪除第 index 欄（沒給時是目前欄）與它的所有儲存格。回傳是否刪除了。

        至少要留 1 欄；確認框會說明這一欄有幾個儲存格有內容；刪除前先做操作前備份。
        """
        if not self.prepare():
            return False
        if index is None:
            index = self.current_col
        if not self.valid_column(index):
            return False
        if self.column_count() <= 1:
            self.warn('無法刪除', '表格至少要保留 1 個欄位，不能把最後一欄刪除。')
            return False
        name = short_name(self.table['columns'][index])
        filled = sum(1 for row in self.table['rows'] if row[index] != '')
        if confirm:
            detail = '這一欄有 ' + str(filled) + ' 個儲存格有內容，會一起刪除。' if filled else '這一欄目前沒有內容。'
            if not self.confirm(
                    '刪除欄',
                    '確定刪除欄「' + name + '」？\n' + detail
                    + '\n（刪除後可以按「復原」或 Ctrl+Z 還原；表格視窗關閉後就不能復原。）'):
                return False
        self.sync_widths()
        before = self.snapshot()
        self.backup('刪除欄')
        try:
            removed = table_ops.delete_columns(self.table, [index])
        except ValueError as exc:
            self.warn('無法刪除', str(exc))
            return False
        if not removed:
            return False
        del self.widths[index]
        self.remember('刪除欄', before)
        if self.current_col > index:
            self.current_col -= 1
        self.refresh()
        self.note('已刪除欄「' + name + '」')
        self.persist(True)
        return True

    def move_column(self, index, delta):
        """把第 index 欄往左（delta 為負）或往右搬 delta 格，資料跟著走。回傳是否有搬動。"""
        if not self.prepare():
            return False
        if not self.valid_column(index):
            return False
        self.sync_widths()
        before = self.snapshot()
        count = self.column_count()
        target = clamp(index + delta, 0, count - 1)
        if not table_ops.move_column(self.table, index, target):
            return False
        self.widths.insert(target, self.widths.pop(index))
        # 目前欄跟著它原本指的那一欄走（不一定是被搬的那一欄）。
        order = list(range(count))
        order.insert(target, order.pop(index))
        if self.current_col in order:
            self.current_col = order.index(self.current_col)
        self.remember('搬移欄', before)
        self.refresh()
        self.ensure_column_visible(self.current_col)
        self.note('欄位已搬移')
        self.persist(True)
        return True

    def move_current_column_left(self):
        """「欄左移」：把目前欄往左搬一格。"""
        return self.move_column(self.current_col, -1)

    def move_current_column_right(self):
        """「欄右移」：把目前欄往右搬一格。"""
        return self.move_column(self.current_col, 1)

    # ----------------------------------------------------------------- 儲存格

    def commit_cell(self, row, col, value):
        """把一格的內容寫進表格。內容有變回傳 True（並存檔一次），沒變回傳 False（不存檔，D-27）。

        row 可以等於目前的列數，代表「新的一列」：只有 value 不是空字串時才會真的產生那一列（D-11）。
        """
        if self.closed:
            return False
        if not self.valid_column(col):
            return False
        if not isinstance(row, int) or isinstance(row, bool) or not 0 <= row <= self.row_count():
            return False
        before = self.snapshot()
        rows_before = self.row_count()
        if not table_ops.set_cell(self.table, row, col, value):
            return False
        self.remember('修改儲存格', before)
        if self.row_count() != rows_before:
            self.current_row = row
            self.refresh_rows()
            self.select_rows([row])
        else:
            self.show_row(row)
        self.persist(False)
        return True

    def next_cell(self, row, col, drow, dcol):
        """算出從 (row, col) 移動 (drow, dcol) 之後要編輯哪一格，回傳 (列, 欄)。

        超過最後一欄就換到下一列的第一欄；第一欄再往前就回到上一列的最後一欄。
        列最多只會比最後一列多 1（也就是「新的一列」），不會一直往下產生空白列。
        """
        columns = self.column_count()
        rows = self.row_count()
        target_row = row + drow
        target_col = col + dcol
        if target_col >= columns:
            target_row += 1
            target_col = 0
        elif target_col < 0:
            if target_row <= 0:
                return (0, 0)
            target_row -= 1
            target_col = columns - 1
        return (clamp(target_row, 0, rows), clamp(target_col, 0, columns - 1))

    # ----------------------------------------------------------------- 編輯框

    def editing(self):
        """回傳正在編輯的 (列, 欄)；沒有編輯框開著時回傳 None。"""
        return self._overlay_cell if self._overlay is not None else None

    def edit_entry(self):
        """回傳編輯框的輸入元件；沒有編輯框開著時回傳 None（主要給測試讀寫輸入中的文字）。"""
        return self._overlay

    def view_position(self):
        """回傳格線目前的捲動位置（水平與垂直），用來判斷編輯框開啟之後畫面有沒有被捲動。"""
        try:
            return (tuple(self.tree.xview()), tuple(self.tree.yview()))
        except tk.TclError:
            return None

    def ensure_column_visible(self, col):
        """（畫面座標）水平捲動到看得見第 col 欄；格線還沒排版好時不做事。"""
        if not self.view_alive() or not self.valid_column(col):
            return
        try:
            widths = [int(self.tree.column(column_id(position), 'width'))
                      for position in range(self.column_count())]
            first, last = self.tree.xview()
        except (tk.TclError, ValueError):
            return
        total = sum(widths)
        if total <= 0:
            return
        left = sum(widths[:col])
        right = left + widths[col]
        view_left = first * total
        view_right = last * total
        if view_right - view_left < MIN_COLUMN_WIDTH:
            return
        if left < view_left:
            self.tree.xview_moveto(left / total)
        elif right > view_right:
            self.tree.xview_moveto(max(0.0, right - (view_right - view_left)) / total)

    def cell_bbox(self, row, col):
        """（畫面座標）把指定的儲存格捲到看得見的位置，回傳它在格線裡的 (x, y, 寬, 高)；看不到時回傳 None。"""
        iid = self.iid_of(row)
        try:
            self.tree.see(iid)
            self.ensure_column_visible(col)
            self.tree.update_idletasks()
            box = self.tree.bbox(iid, column_id(col))
        except tk.TclError:
            return None
        return tuple(box) if box else None

    def show_phantom(self):
        """在格線最後顯示一列暫時的空白列（「新的一列」）；它還沒有寫進表格。"""
        if self._phantom_shown or not self.view_alive():
            return
        self.tree.insert('', 'end', iid=PHANTOM_IID, values=[''] * self.column_count(), tags=('phantom',))
        self._phantom_shown = True

    def hide_phantom(self):
        """把暫時的空白列從格線拿掉（表格資料不受影響）。"""
        if not self._phantom_shown:
            return
        self._phantom_shown = False
        try:
            if self.tree.exists(PHANTOM_IID):
                self.tree.delete(PHANTOM_IID)
        except tk.TclError:
            pass
        self.current_row = clamp(self.current_row, 0, self.row_count() - 1)

    def begin_edit(self, row=None, col=None):
        """在指定的儲存格開啟編輯框（沒指定就是目前的儲存格）。回傳是否成功開啟。

        row 等於目前的列數時是「新的一列」：畫面先顯示一列暫時的空白列，
        等真的輸入了內容才會寫進表格（D-11）。開啟前會先提交上一個編輯框。
        """
        if not self.prepare() or not self.view_alive():
            return False
        if row is None:
            row = self.current_row
        if col is None:
            col = self.current_col
        total = self.row_count()
        if not self.valid_column(col) or not isinstance(row, int) or not 0 <= row <= total:
            return False
        if row == total:
            self.show_phantom()
        self.current_row = row
        self.current_col = col
        iid = self.iid_of(row)
        self.tree.selection_set(iid)
        self.tree.focus(iid)
        self.anchor_row = clamp(row, 0, total - 1)
        self.update_headings()
        box = self.cell_bbox(row, col)
        if not box:
            self.hide_phantom()
            self.reselect_current()
            self.update_status()
            return False
        value = self.table['rows'][row][col] if row < total else ''
        entry = ttk.Entry(self.tree)
        entry.insert(0, value)
        x, y, width, height = box
        entry.place(x=x, y=y, width=max(width, MIN_COLUMN_WIDTH), height=height)
        self._overlay = entry
        self._overlay_cell = (row, col)
        self.bind_overlay(entry)
        entry.focus_set()
        entry.select_range(0, 'end')
        entry.icursor('end')
        self._overlay_view = self.view_position()
        self.update_status()
        return True

    def bind_overlay(self, entry):
        """把編輯框的按鍵接到處理函式：Enter、Tab、Shift+Tab、Esc，以及失去焦點時自動提交。"""
        bindings = [
            ('<Return>', self.on_overlay_enter),
            ('<KP_Enter>', self.on_overlay_enter),
            ('<Tab>', self.on_overlay_tab),
            ('<Shift-Tab>', self.on_overlay_back_tab),
            ('<ISO_Left_Tab>', self.on_overlay_back_tab),
            ('<Escape>', self.on_overlay_escape),
            ('<FocusOut>', self.on_overlay_focus_out),
        ]
        for sequence, handler in bindings:
            try:
                entry.bind(sequence, handler)
            except tk.TclError:
                # 有些平台沒有 ISO_Left_Tab 這個按鍵名稱，略過即可。
                continue

    def discard_entry(self, entry):
        """銷毀編輯框的輸入元件；已經不在了也不會出錯。"""
        try:
            entry.destroy()
        except tk.TclError:
            pass

    def commit_overlay(self):
        """提交並關閉編輯框（沒有開著時不做事）。回傳儲存格的內容是否有變。

        捲動、視窗改變大小、任何結構變動與關閉視窗之前都會先呼叫這個方法（D-13）。
        編輯框關掉時如果鍵盤焦點還在它身上，會把焦點交還給格線。
        焦點已經不在它身上（使用者切到別的視窗或別的程式）時不去搶；
        等使用者切回這個視窗，再由 on_window_focus_in 把焦點交給格線。
        """
        entry = self._overlay
        if entry is None:
            return False
        row, col = self._overlay_cell
        had_focus = self.has_focus(entry)
        self._overlay = None
        self._overlay_cell = None
        self._overlay_view = None
        try:
            # 被刪到一半的表情符號（落單的代理字元）先拿掉，不寫進儲存格。
            value = table_ops.clean_text(entry.get())
        except tk.TclError:
            value = None
        self.discard_entry(entry)
        if had_focus:
            # 編輯框握著鍵盤焦點時被關掉：把焦點交還給格線。不這樣做的話焦點會落到視窗本身，
            # 快捷鍵就全部沒有反應了。焦點已經在別處（使用者點了別的地方）時不去搶；
            # 那種情況下使用者切回這個視窗時焦點會落在視窗本身，由 on_window_focus_in 轉交給格線。
            self.focus_grid()
        was_phantom = self._phantom_shown
        self.hide_phantom()
        changed = False
        if value is not None:
            changed = self.commit_cell(row, col, value)
        if was_phantom:
            self.reselect_current()
        self.update_status()
        return changed

    def cancel_edit(self):
        """Esc：不儲存，直接關閉編輯框。回傳剛才是否有編輯框開著。"""
        entry = self._overlay
        if entry is None:
            return False
        self._overlay = None
        self._overlay_cell = None
        self._overlay_view = None
        self.discard_entry(entry)
        was_phantom = self._phantom_shown
        self.hide_phantom()
        if was_phantom:
            self.reselect_current()
        self.update_status()
        self.focus_grid()
        return True

    def finish_edit(self, drow, dcol):
        """提交目前的編輯框，然後移到相鄰的儲存格繼續編輯（Enter 是下一列，Tab 是下一欄）。

        在「新的一列」沒有輸入任何內容就按 Enter：只關閉編輯框，不產生空白列、也不再往下（D-11）。
        回傳接下來正在編輯的 (列, 欄)，沒有繼續編輯時回傳 None。
        """
        cell = self.editing()
        if cell is None:
            return None
        row, col = cell
        self.commit_overlay()
        if self.closed or self._closing:
            return None
        if row >= self.row_count() and drow > 0:
            self.focus_grid()
            return None
        target = self.next_cell(row, col, drow, dcol)
        if not self.begin_edit(*target):
            self.focus_grid()
            return None
        return target

    def close_overlay_if_moved(self):
        """格線被捲動之後呼叫：捲動位置和編輯框開啟時不一樣，就提交並關閉編輯框（D-13）。"""
        if self._overlay is None:
            return
        if self.view_position() != self._overlay_view:
            self.commit_overlay()

    # ----------------------------------------------------------------- 複製與貼上

    def copy_text(self):
        """回傳複製時要放進剪貼簿的文字；沒有東西可以複製時回傳 None。

        選取多列時是整列（Tab 分隔、每列一行）；只選一列或沒有選取時是目前的儲存格。
        """
        selected = self.selected_rows()
        if len(selected) > 1:
            return table_ops.rows_as_text(self.table, selected)
        row = selected[0] if selected else self.current_row
        if not 0 <= row < self.row_count() or not self.valid_column(self.current_col):
            return None
        return table_ops.rows_as_text(self.table, [row], [self.current_col])

    def copy_selection(self):
        """Ctrl+C：把選取的列（或目前的儲存格）複製到剪貼簿。回傳是否有複製。"""
        if not self.prepare():
            return False
        text = self.copy_text()
        if text is None:
            return False
        self.set_clipboard(text)
        count = len(self.selected_rows())
        self.note('已複製 ' + str(count) + ' 列' if count > 1 else '已複製目前的儲存格')
        return True

    def preview_paste(self, row, col, block, mode, add_columns):
        """在表格的複本上試貼一次，回傳統計（不改動真正的表格）。欄不夠時丟 ColumnShortageError。"""
        probe = table_ops.copy_state(self.table)
        return table_ops.paste_block(probe, row, col, block, mode=mode, add_columns=add_columns)

    def paste_rows(self, block, mode='overwrite', label='貼上'):
        """貼上的共用流程（貼上、貼上為新列、匯入 CSV 都走這裡）。block 是二維清單。

        mode='overwrite' 從目前的儲存格開始覆蓋；mode='append' 加在最後成為新列。
        - 資料比現有欄數寬：先問要不要自動加欄，選「否」就取消。
        - 覆蓋貼上會蓋掉有內容的儲存格：先確認並顯示數量（D-10）；確定後先做操作前備份。
        - 內容完全相同：什麼都不做、不存檔。
        回傳 table_ops.paste_block 的統計 dict；取消或沒有東西可貼時回傳 None。
        """
        if not self.prepare():
            return None
        if mode not in table_ops.PASTE_MODES:
            raise ValueError('不支援的貼上方式。')
        if not block:
            self.info('提示', '沒有可以貼上的內容。')
            return None
        row = None
        col = None
        if mode == 'overwrite':
            row = clamp(self.current_row, 0, self.row_count())
            col = clamp(self.current_col, 0, self.column_count() - 1)
        add_columns = False
        try:
            preview = self.preview_paste(row, col, block, mode, False)
        except table_ops.ColumnShortageError as shortage:
            extra = shortage.needed - shortage.available
            if not self.confirm(
                    '欄位不夠',
                    '這些資料需要 ' + str(shortage.needed) + ' 欄，目前只有 ' + str(shortage.available)
                    + ' 欄。\n要自動在最後加上 ' + str(extra) + ' 欄嗎？\n（選「否」會取消，表格不會改變。）'):
                self.note('已取消' + label)
                return None
            add_columns = True
            preview = self.preview_paste(row, col, block, mode, True)
        if not any(preview.values()):
            self.note('內容相同，沒有變更')
            return preview
        if mode == 'overwrite' and preview['cells_overwritten']:
            if not self.confirm(
                    '確認貼上',
                    '貼上會蓋掉 ' + str(preview['cells_overwritten']) + ' 個已經有內容的儲存格。\n'
                    '確定要貼上嗎？\n（貼上後可以按「復原」或 Ctrl+Z 還原。）'):
                self.note('已取消' + label)
                return None
        self.sync_widths()
        before = self.snapshot()
        rows_before = self.row_count()
        if mode == 'overwrite':
            self.backup('貼上')
        stats = table_ops.paste_block(self.table, row, col, block, mode=mode, add_columns=add_columns)
        if not self.changed_since(before):
            return stats
        self.remember(label, before)
        self.refresh()
        first = rows_before if mode == 'append' else row
        touched = list(range(first, min(first + len(block), self.row_count())))
        if touched:
            self.set_current(touched[0], self.current_col if mode == 'append' else col)
            self.select_rows(touched)
            self.update_status()
        self.note(self.paste_summary(label, stats))
        self.persist(bool(stats['columns_added']))
        return stats

    def paste_summary(self, label, stats):
        """把貼上的統計整理成一句話，顯示在狀態列。"""
        parts = ['已' + label + '：改了 ' + str(stats['cells_changed']) + ' 格']
        if stats['rows_added']:
            parts.append('新增 ' + str(stats['rows_added']) + ' 列')
        if stats['columns_added']:
            parts.append('新增 ' + str(stats['columns_added']) + ' 欄')
        return '，'.join(parts)

    def paste_text(self, text, mode='overwrite'):
        """把一段剪貼簿格式的文字（Tab 分隔、每列一行）貼進表格；規則見 paste_rows。

        文字裡落單的代理字元（被刪掉一半的表情符號）會先拿掉，不寫進儲存格。
        """
        if not self.prepare():
            return None
        label = '貼上為新列' if mode == 'append' else '貼上'
        return self.paste_rows(table_ops.parse_clipboard(table_ops.clean_text(text)), mode, label)

    def paste_from_clipboard(self, mode='overwrite'):
        """Ctrl+V（mode='overwrite'）或 Ctrl+Shift+V（mode='append'）：把剪貼簿的文字貼進表格。"""
        if not self.prepare():
            return None
        text = self.get_clipboard()
        if not text:
            self.info('提示', '剪貼簿裡沒有可以貼上的文字。')
            return None
        return self.paste_text(text, mode)

    def paste_as_new_rows(self):
        """「貼上為新列」：把剪貼簿的內容加在表格最後。"""
        return self.paste_from_clipboard('append')

    # ----------------------------------------------------------------- CSV

    def import_csv_text(self, text):
        """把 CSV 文字的內容加在表格最後（第一列如果就是這張表的欄名，會自動略過）。

        回傳貼上的統計 dict；內容無法解析、沒有資料或使用者取消時回傳 None。
        """
        if not self.prepare():
            return None
        try:
            rows = table_ops.rows_from_csv_text(text, header=self.table['columns'])
        except ValueError:
            self.warn('匯入失敗', 'CSV 的內容無法解析，沒有匯入任何資料。')
            return None
        if not rows:
            self.info('提示', '檔案裡沒有可以匯入的資料列。')
            return None
        return self.paste_rows(rows, 'append', '匯入 CSV')

    def import_csv(self):
        """「匯入 CSV」：選一個檔案，把內容加在表格最後。回傳統計 dict 或 None。"""
        if not self.prepare():
            return None
        path = self.ask_open_path()
        if not path:
            return None
        try:
            text = read_text_file(path)
        except (OSError, ValueError) as exc:
            self.warn('匯入失敗', '無法讀取檔案：\n' + str(path) + '\n原因：' + str(exc))
            return None
        return self.import_csv_text(text)

    def export_csv(self):
        """「匯出 CSV」：選存檔位置後交給 App 匯出（寫不進去時 App 會顯示訊息，D-30）。回傳是否成功。"""
        if not self.prepare():
            return False
        path = self.ask_save_path()
        if not path:
            return False
        ok = bool(self.app.export_table_to(self.table, path, parent=self.window))
        if ok:
            self.note('已匯出 CSV')
        return ok

    # ----------------------------------------------------------------- 復原

    def undo(self):
        """Ctrl+Z：復原最近一次操作（視窗開啟期間最多 20 步）。回傳是否有復原。"""
        if not self.prepare():
            return False
        if not self.undo_stack:
            self.note('沒有可以復原的操作')
            return False
        self.sync_widths()
        label, state = self.undo_stack.pop()
        columns_before = list(self.table['columns'])
        changed = table_ops.restore_state(self.table, state)
        self.widths = self.widths_after_restore(columns_before, self.widths)
        self.select_rows([])
        self.refresh()
        if self.row_count():
            self.set_current(self.current_row, self.current_col)
        self.note('已復原：' + label)
        if changed:
            self.persist(self.table['columns'] != columns_before)
        return True

    def widths_after_restore(self, old_columns, old_widths):
        """復原之後重新對應各欄的寬度：同名的欄沿用原本的寬度；欄數沒變時沿用同位置的寬度；其餘重新估計。"""
        by_name = dict(zip(old_columns, old_widths))
        same_count = len(old_columns) == self.column_count()
        widths = []
        for position, name in enumerate(self.table['columns']):
            if name in by_name:
                widths.append(by_name[name])
            elif same_count and position < len(old_widths):
                widths.append(old_widths[position])
            else:
                widths.append(default_column_width(name))
        return widths

    # ----------------------------------------------------------------- 右鍵選單

    def heading_menu_items(self, col):
        """回傳在第 col 欄的標題按右鍵時的選單內容：[(文字, 要執行的函式) 或 None（分隔線）, ...]。"""
        name = short_name(self.table['columns'][col])
        # 下面的 lambda 都只是把「這一欄」的位置帶進對應的操作方法。
        return [
            ('重新命名欄「' + name + '」…', lambda: self.prompt_rename_column(col)),
            None,
            ('在左邊插入欄…', lambda: self.prompt_add_column(col)),
            ('在右邊插入欄…', lambda: self.prompt_add_column(col + 1)),
            None,
            ('欄左移', lambda: self.move_column(col, -1)),
            ('欄右移', lambda: self.move_column(col, 1)),
            None,
            ('刪除欄「' + name + '」', lambda: self.delete_column(col)),
        ]

    def cell_menu_items(self):
        """回傳在儲存格上按右鍵時的選單內容（列的操作加上目前欄的操作），格式同 heading_menu_items。"""
        col = clamp(self.current_col, 0, self.column_count() - 1)
        name = short_name(self.table['columns'][col])
        # 下面的 lambda 都只是把目前欄的位置帶進對應的操作方法。
        return [
            ('編輯儲存格（F2）', self.begin_edit),
            ('複製（Ctrl+C）', self.copy_selection),
            ('貼上（Ctrl+V）', self.paste_from_clipboard),
            ('貼上為新列（Ctrl+Shift+V）', self.paste_as_new_rows),
            None,
            ('在上方插入列', self.insert_row),
            ('在下方插入列', self.insert_row_below),
            ('新增多列…', self.prompt_add_rows),
            ('刪除選取列（Delete）', self.delete_selected_rows),
            None,
            ('重新命名欄「' + name + '」…', lambda: self.prompt_rename_column(col)),
            ('在左邊插入欄…', lambda: self.prompt_add_column(col)),
            ('在右邊插入欄…', lambda: self.prompt_add_column(col + 1)),
            ('欄左移', lambda: self.move_column(col, -1)),
            ('欄右移', lambda: self.move_column(col, 1)),
            ('刪除欄「' + name + '」', lambda: self.delete_column(col)),
        ]

    def build_menu(self, items):
        """依選單內容建立一個彈出選單並回傳（上一個選單會先銷毀）。

        每個項目做完之後都會把鍵盤焦點放回格線（見 focus_keeper），和工具列按鈕一樣。
        """
        if self._menu is not None:
            try:
                self._menu.destroy()
            except tk.TclError:
                pass
        menu = tk.Menu(self.window, tearoff=0)
        for item in items:
            if item is None:
                menu.add_separator()
            else:
                menu.add_command(label=item[0], command=self.focus_keeper(item[1]))
        self._menu = menu
        return menu

    def post_menu(self, items, event):
        """（畫面座標）在滑鼠的位置彈出選單。"""
        menu = self.build_menu(items)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    # ----------------------------------------------------------------- 滑鼠與鍵盤（只負責轉成上面的呼叫）

    def locate(self, x, y):
        """（畫面座標）把滑鼠位置換成 (區域, 列, 欄)。

        區域是 'cell'（儲存格）、'heading'（標題）、'separator'（欄與欄之間的分隔線）或 'nothing'；
        列、欄找不到時是 None；指到「新的一列」時列是目前的列數。
        """
        try:
            region = str(self.tree.identify_region(x, y))
            column = str(self.tree.identify_column(x))
            iid = self.tree.identify_row(y)
        except tk.TclError:
            return ('nothing', None, None)
        col = None
        if column.startswith('#') and column[1:].isdigit():
            col = int(column[1:]) - 1
            if not self.valid_column(col):
                col = None
        row = None
        if iid == PHANTOM_IID:
            row = self.row_count()
        elif iid:
            row = self.row_of(iid)
        return (region, row, col)

    def on_click(self, event):
        """滑鼠左鍵：先提交編輯框，再把目前的儲存格移到按下的位置（選取交給元件原本的行為）。"""
        self.commit_overlay()
        region, row, col = self.locate(event.x, event.y)
        if region == 'cell' and row is not None and row < self.row_count():
            self.current_row = row
            if col is not None:
                self.current_col = col
            if not shift_held(event):
                self.anchor_row = row
        elif region == 'heading' and col is not None:
            self.current_col = col
        self.update_headings()
        self.update_status()
        return None

    def on_double_click(self, event):
        """滑鼠雙擊：在標題上是重新命名那一欄，在儲存格上是開啟編輯框。"""
        self.commit_overlay()
        region, row, col = self.locate(event.x, event.y)
        if region == 'heading' and col is not None:
            self.current_col = col
            self.update_headings()
            self.prompt_rename_column(col)
            return 'break'
        if region == 'cell' and row is not None and col is not None:
            self.begin_edit(row, col)
            return 'break'
        return None

    def on_right_click(self, event):
        """滑鼠右鍵：在標題上彈出該欄的選單；在其他地方彈出列與欄的選單。"""
        self.commit_overlay()
        region, row, col = self.locate(event.x, event.y)
        if region == 'heading' and col is not None:
            self.current_col = col
            self.update_headings()
            self.update_status()
            self.post_menu(self.heading_menu_items(col), event)
            return 'break'
        if row is not None and row < self.row_count():
            target_col = col if col is not None else self.current_col
            if row in self.selected_rows():
                # 按在已經選取的列上：保留多選，只把目前的儲存格移過去。
                self.current_row = row
                self.current_col = target_col
                self.update_headings()
                self.update_status()
            else:
                self.set_current(row, target_col)
        self.post_menu(self.cell_menu_items(), event)
        return 'break'

    def on_select(self, event=None):
        """選取改變時：讓目前的列跟著選取走，並更新狀態列的選取列數。"""
        rows = self.selected_rows()
        if rows and self._overlay is None and self.current_row not in rows:
            focused = self.row_of(self.tree.focus())
            self.current_row = focused if focused in rows else rows[0]
        self.update_status()

    def on_wheel(self, event=None):
        """滑鼠滾輪：捲動之前先提交編輯框（D-13）；捲動本身交給元件原本的行為。"""
        self.commit_overlay()
        return None

    def on_tree_resized(self, event):
        """格線大小改變（通常是視窗被拉大或縮小）：先提交並關閉編輯框（D-13）。"""
        size = (event.width, event.height)
        if size != self._tree_size:
            self._tree_size = size
            self.commit_overlay()

    def scroll_rows(self, *args):
        """垂直捲軸被拖動：先提交編輯框，再捲動格線。"""
        self.commit_overlay()
        self.tree.yview(*args)

    def scroll_columns(self, *args):
        """水平捲軸被拖動：先提交編輯框，再捲動格線。"""
        self.commit_overlay()
        self.tree.xview(*args)

    def on_rows_scrolled(self, first, last):
        """格線的垂直位置改變時更新垂直捲軸；如果編輯框還開著而畫面被捲動了，就提交並關閉它。"""
        self.yscroll.set(first, last)
        self.close_overlay_if_moved()

    def on_columns_scrolled(self, first, last):
        """格線的水平位置改變時更新水平捲軸；如果編輯框還開著而畫面被捲動了，就提交並關閉它。"""
        self.xscroll.set(first, last)
        self.close_overlay_if_moved()

    def on_key_edit(self, event=None):
        """Enter 或 F2：在目前的儲存格開啟編輯框；表格還沒有任何列時直接開始輸入新的一列。"""
        self.begin_edit()
        return 'break'

    def on_key_delete(self, event=None):
        """Delete：刪除選取的列（等同「刪除選取列」）；做完之後焦點留在格線。"""
        self.run_command(self.delete_selected_rows)
        return 'break'

    def on_key_select_all(self, event=None):
        """Ctrl+A：全選。"""
        self.select_all()
        return 'break'

    def on_key_copy(self, event=None):
        """Ctrl+C：複製。"""
        self.copy_selection()
        return 'break'

    def on_key_paste(self, event=None):
        """Ctrl+V 是從目前儲存格開始覆蓋貼上；同時按著 Shift（Ctrl+Shift+V）是貼上為新列。

        做完之後（包含中途跳出確認框或存檔失敗的訊息）焦點留在格線。
        """
        mode = 'append' if shift_held(event) else 'overwrite'

        def paste():
            """照剛才決定的方式貼上剪貼簿的內容。"""
            return self.paste_from_clipboard(mode)

        self.run_command(paste)
        return 'break'

    def on_key_undo(self, event=None):
        """Ctrl+Z：復原；做完之後焦點留在格線。"""
        self.run_command(self.undo)
        return 'break'

    def on_key_move(self, event):
        """方向鍵移動目前的儲存格；Shift+上下鍵延伸選取。"""
        step = ARROW_STEPS.get(getattr(event, 'keysym', ''))
        if step is None:
            return None
        if step[0] and shift_held(event):
            self.extend_selection(step[0])
        else:
            self.move_current(*step)
        return 'break'

    def on_key_tab(self, event=None):
        """Tab：移到下一格（同時按著 Shift 是上一格）。

        回傳 'break'，鍵盤焦點留在格線上：不這樣做的話 Tab 會把焦點移到別的元件，
        之後 Delete、Ctrl+Z、Enter 這些快捷鍵就全部沒有反應了。
        """
        self.step_cell(-1 if shift_held(event) else 1)
        return 'break'

    def on_key_back_tab(self, event=None):
        """Shift+Tab：移到上一格；焦點同樣留在格線上。"""
        self.step_cell(-1)
        return 'break'

    def on_key_page(self, event=None):
        """PageUp／PageDown：捲動之前先提交編輯框；捲動本身交給元件原本的行為。"""
        self.commit_overlay()
        return None

    def on_overlay_enter(self, event=None):
        """編輯框裡按 Enter：存下這一格，移到下一列。"""
        self.finish_edit(1, 0)
        return 'break'

    def on_overlay_tab(self, event=None):
        """編輯框裡按 Tab：存下這一格，移到下一欄。"""
        self.finish_edit(0, 1)
        return 'break'

    def on_overlay_back_tab(self, event=None):
        """編輯框裡按 Shift+Tab：存下這一格，移到上一欄。"""
        self.finish_edit(0, -1)
        return 'break'

    def on_overlay_escape(self, event=None):
        """編輯框裡按 Esc：取消，不儲存。"""
        self.cancel_edit()
        return 'break'

    def on_overlay_focus_out(self, event=None):
        """編輯框失去焦點（例如點了別的地方）：提交並關閉。

        事件如果來自已經關掉的上一個編輯框（不是目前這一個），就不理它，
        免得剛開啟的新編輯框被上一格遲到的事件關掉。
        """
        widget = getattr(event, 'widget', None)
        if widget is not None and widget is not self._overlay:
            return
        self.commit_overlay()

    def on_window_focus_in(self, event=None):
        """視窗拿到鍵盤焦點時：焦點如果停在「視窗本身」，就轉交給格線（編輯框開著就給編輯框）。

        為什麼會停在視窗本身：輸入到一半切到別的程式（或點了主視窗），編輯框因為失去焦點而提交、
        被銷毀；Tk 記得的「這個視窗上次握著焦點的元件」不在了，使用者切回來時焦點就給了視窗本身。
        視窗本身沒有任何按鍵綁定（快捷鍵都綁在格線上），不轉交的話方向鍵、Enter、F2、Delete、
        Ctrl+C／V／Z 全部沒有反應，要用滑鼠點一下格線才恢復。
        焦點進到視窗裡的子元件時，這個事件也會經過視窗的綁定（子元件的事件一樣會送到所屬的視窗），
        所以只處理「事件是給視窗本身、而且焦點真的停在視窗本身」的情況，不會從別的元件搶走焦點；
        視窗正在關閉或已經關閉時不做事（restore_focus 會擋下來）。
        """
        widget = getattr(event, 'widget', None)
        if widget is not None and widget is not self.window:
            return
        if not self.has_focus(self.window):
            return
        self.restore_focus()

    def on_hint_resized(self, event):
        """操作說明那一行的寬度改變時，跟著調整換行的位置（視窗變窄時說明不會被切掉）。"""
        width = max(int(event.width) - 4, 200)
        if width == self._hint_wrap:
            return
        self._hint_wrap = width
        try:
            self.hint_label.configure(wraplength=width)
        except tk.TclError:
            pass

    def on_unsaved_clicked(self, event=None):
        """按了狀態列的「尚未儲存」：再存一次。"""
        if self.is_unsaved():
            self.retry_save()

    # ----------------------------------------------------------------- 關閉（登記協定）

    def close(self):
        """先提交正在輸入的那一格，再取消登記並關閉視窗。不詢問、不丟錯，可以重複呼叫。"""
        if self.closed or self._closing:
            return
        self._closing = True
        try:
            self.commit_overlay()
        except Exception:
            self.report_error()
        self.closed = True
        try:
            self.app.unregister_table_editor(self)
        except Exception:
            self.report_error()
        try:
            self.window.destroy()
        except tk.TclError:
            pass

    def lift(self):
        """把視窗拉到最前面並讓格線取得鍵盤焦點（同一張表再開一次時呼叫，D-07）。"""
        if self.closed:
            return
        self.window.deiconify()
        self.window.lift()
        self.focus_grid()

    def on_window_destroyed(self, event):
        """視窗不是經過 close() 就被銷毀時（例如上層視窗先被關掉）：標記成已關閉並取消登記。"""
        if event.widget is not self.window or self.closed:
            return
        self.closed = True
        self._overlay = None
        self._overlay_cell = None
        try:
            self.app.unregister_table_editor(self)
        except Exception:
            pass
