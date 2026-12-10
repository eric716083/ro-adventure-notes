# -*- coding: utf-8 -*-
"""畫面檢查：用暫存資料夾與假資料把真正的視窗開出來，逐一截圖存檔（只截本程式自己的視窗）。

用法：python visual_check.py <專案資料夾> <截圖輸出資料夾> [README 圖片資料夾]

第三個參數（可以不給）是 README 用的圖片要放的資料夾（專案裡是 docs\\readme）：給了就另外產生
「標註版」的截圖（在同一個畫面上畫紅框與步驟編號）和幾張原圖的英文檔名複本。截圖輸出資料夾裡的原圖不受影響。
"""
import sys, io, os, tempfile, shutil, secrets, threading, traceback, time, base64, ctypes
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
PROJECT = Path(sys.argv[1])
OUT = Path(sys.argv[2])
OUT.mkdir(parents=True, exist_ok=True)
# README 用的圖片資料夾（沒有給第三個參數時是 None，不產生）。
README = Path(sys.argv[3]) if len(sys.argv) > 3 else None
if README is not None:
    README.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(PROJECT))

import tkinter as tk
from tkinter import messagebox, filedialog, simpledialog, ttk
import ro_notes
import images
from PIL import Image, ImageDraw, ImageFont, ImageGrab

# 保險：300 秒後不管怎樣都結束，避免卡在某個視窗
threading.Timer(300, lambda: os._exit(3)).start()

tmp = Path(tempfile.mkdtemp(prefix='vis_'))
ro_notes.ROOT = tmp / 'data'
ro_notes.VAULT = ro_notes.ROOT / 'vault.roenc'
ro_notes.AUTO_BACKUPS = ro_notes.ROOT / 'auto_backups'
problems = []


def quiet(name, default):
    """把會跳出系統對話框的函式換成只記錄不顯示的版本。"""
    def fake(*args, **kwargs):
        text = ' | '.join(str(a) for a in args[:2])
        print('DIALOG', name, text[:200])
        return default
    return fake


for fn, default in (('showinfo', 'ok'), ('showwarning', 'ok'), ('showerror', 'ok'),
                    ('askyesno', False), ('askokcancel', False)):
    setattr(messagebox, fn, quiet(fn, default))
filedialog.askopenfilename = quiet('askopenfilename', '')
filedialog.asksaveasfilename = quiet('asksaveasfilename', '')


def picture(width, height, base):
    """畫一張有漸層與形狀的假照片。"""
    img = Image.new('RGB', (width, height), base)
    draw = ImageDraw.Draw(img)
    for i in range(0, width, 40):
        draw.line([(i, 0), (width - i, height)], fill=(255, 255, 255), width=3)
    draw.ellipse([width * 0.3, height * 0.2, width * 0.7, height * 0.8], outline=(20, 20, 20), width=12)
    draw.rectangle([10, 10, width - 10, height - 10], outline=(200, 40, 40), width=8)
    return img


# v3.1：畫面檢查用的 OTP 金鑰。這是 RFC 6238 文件裡公開的測試金鑰，不是任何人的真金鑰。
OTP_DEMO_SECRET = 'GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ'


def demo_migration_text():
    """組出一行假的 Google Authenticator「轉移帳戶」資料，裡面有兩個帳戶（金鑰都是假的）。"""
    def varint(number):
        """protobuf 的可變長度整數。"""
        out = bytearray()
        while True:
            byte = number & 0x7F
            number >>= 7
            out.append(byte | (0x80 if number else 0))
            if not number:
                return bytes(out)

    def chunk(number, payload):
        """protobuf 的長度型欄位。"""
        return varint(number << 3 | 2) + varint(len(payload)) + payload

    body = b''
    for secret, name in ((b'12345678901234567890', 'demo_login_a'), (b'demo-key-two-0123456', 'demo_login_b')):
        account = chunk(1, secret) + chunk(2, name.encode()) + chunk(3, 'RO 假資料'.encode('utf-8'))
        body += chunk(1, account + varint(4 << 3) + varint(1) + varint(5 << 3) + varint(1) + varint(6 << 3) + varint(2))
    return 'otpauth-migration://offline?data=' + base64.b64encode(body).decode('ascii')


def demo_qr(content):
    """把文字畫成 QR 碼（PIL.Image），外面留一圈白邊。"""
    import zxingcpp
    code = zxingcpp.write_barcode_to_image(zxingcpp.create_barcode(content, zxingcpp.BarcodeFormat.QRCode), scale=5)
    return Image.frombuffer('L', (code.shape[1], code.shape[0]), bytes(code), 'raw', 'L', 0, 1).copy()


def is_above(upper, lower):
    """問 Windows：視窗 upper 是不是疊在視窗 lower 的上面（照最上層視窗由上到下的順序找）。"""
    user32 = ctypes.windll.user32
    user32.GetTopWindow.restype = ctypes.c_void_p
    user32.GetWindow.restype = ctypes.c_void_p
    user32.GetWindow.argtypes = (ctypes.c_void_p, ctypes.c_uint)
    first = int(upper.wm_frame(), 16)
    second = int(lower.wm_frame(), 16)
    hwnd = user32.GetTopWindow(None)
    while hwnd:
        if hwnd == first:
            return True
        if hwnd == second:
            return False
        hwnd = user32.GetWindow(hwnd, 2)
    return None


def build_data():
    """建立假資料：帳號、角色（有的有照片）、航點、筆記（含圖片）與表格。"""
    chars = [
        {'name': '艾莉絲', 'gender': '女', 'job_group': '二轉', 'job': '祭司', 'base': '99', 'joblv': '50',
         'server': '查爾斯', 'account': '主帳號', 'memo': '補師，常駐公會戰'},
        {'name': '名字非常非常長的角色名稱測試用', 'gender': '男', 'job_group': '二轉', 'job': '鍊金術師',
         'base': '87', 'joblv': '44', 'server': '很長的伺服器名稱測試', 'account': '主帳號',
         'memo': '這是一段很長的備註，用來看資料頁會不會被撐得太高或被切掉。' * 4},
        {'name': '小刺', 'gender': '男', 'job_group': '二轉', 'job': '刺客', 'base': '75', 'joblv': '40',
         'server': '查爾斯', 'account': '倉庫帳號', 'memo': ''},
        {'name': '弓弓', 'gender': '女', 'job_group': '一轉', 'job': '弓箭手', 'base': '45', 'joblv': '30',
         'server': '查爾斯', 'account': '主帳號', 'memo': ''},
        {'name': '商人甲', 'gender': '', 'job_group': '一轉', 'job': '商人', 'base': '30', 'joblv': '20',
         'server': '查爾斯', 'account': '倉庫帳號', 'memo': '擺攤'},
    ]
    ro_notes.apply_photo(chars[0], picture(1920, 1080, (60, 110, 190)))
    ro_notes.apply_photo(chars[1], picture(800, 1600, (190, 110, 60)))
    ro_notes.apply_photo(chars[2], picture(600, 600, (70, 160, 90)))
    note_image = ro_notes.store_image_bytes(images.prepare_note_image_bytes(picture(900, 500, (150, 90, 170))))
    columns = ['道具名稱', '數量', '來源', '價格', '備註', '#5', '屬性', '重量', '精煉', '卡片', '位置', '更新日']
    rows = [[('道具%02d' % r) if c == 0 else ('r%d-c%d' % (r, c)) for c in range(len(columns))] for r in range(40)]
    rows[3][4] = '有換行\n的內容'
    return {
        'accounts': [
            {'name': '主帳號', 'login': 'demo_login_a', 'password': 'demo-not-real', 'memo': '測試資料',
             'otp_secret': OTP_DEMO_SECRET},
            {'name': '倉庫帳號', 'login': 'demo_login_b', 'password': 'demo-not-real-2', 'memo': ''},
        ],
        'characters': chars,
        'routes': [{'pilot': '艾莉絲', 'destination': '吉芬 %d 號點' % i, 'memo': '備註 %d' % i} for i in range(6)],
        'notes': [
            {'title': '打寶筆記', 'category': '未分類', 'body': '第一段文字',
             'blocks': [{'type': 'text', 'text': '第一段文字\n', 'tags': []},
                        {'type': 'image', 'file': note_image},
                        {'type': 'text', 'text': '\n大標題', 'tags': ['heading']},
                        {'type': 'text', 'text': '\n小標題', 'tags': ['subheading']},
                        {'type': 'text', 'text': '\n粗體', 'tags': ['bold']},
                        {'type': 'text', 'text': '、玫瑰色', 'tags': ['rose']},
                        {'type': 'text', 'text': '、數字 99 - 182\n下面這張圖的檔案不見了：\n', 'tags': []},
                        {'type': 'image', 'file': '0' * 64 + '.jpg'},
                        {'type': 'text', 'text': '\n圖片後面的文字', 'tags': []}]},
            {'title': '任務流程', 'category': '任務', 'body': '步驟一二三',
             'blocks': [{'type': 'text', 'text': '步驟一二三', 'tags': []}]},
        ],
        'note_categories': ['未分類', '任務', '打寶', '名稱比較長的分類（測試換行）'],
        'tables': [
            {'name': '裝備清單（12 欄）', 'category': '未分類', 'columns': columns, 'rows': rows},
            {'name': '小表', 'category': '未分類', 'columns': ['名稱', '數量'], 'rows': [['紅藥', '10']]},
        ],
        'airline_account': '主帳號',
    }


vault = ro_notes.Vault()
vault.open(secrets.token_urlsafe(12))
vault.data.update(build_data())
vault.save()

root = tk.Tk()


def on_error(exc_type, exc_value, exc_tb):
    """Tk 回呼裡的錯誤：記下來，最後一起報告。"""
    text = ''.join(traceback.format_exception(exc_type, exc_value, exc_tb))
    problems.append(text)
    print('CALLBACK ERROR\n' + text)


root.report_callback_exception = on_error
app = ro_notes.App(root, vault=vault)
root.report_callback_exception = on_error


def pump(ms):
    """讓事件迴圈跑 ms 毫秒（視窗才會真的畫出來）。"""
    end = time.time() + ms / 1000.0
    while time.time() < end:
        try:
            root.update()
        except tk.TclError:
            return
        time.sleep(0.02)


def grab(win, name):
    """截下一個視窗（含標題列）存成 PNG；只截這個視窗本身，不截螢幕上的其他東西。"""
    try:
        win.update_idletasks()
        win.update()
        hwnd = int(win.wm_frame(), 16)
        img = ImageGrab.grab(window=hwnd)
        img.save(OUT / (name + '.png'))
        center = (win.winfo_rootx() + win.winfo_width() // 2, win.winfo_rooty() + win.winfo_height() // 2)
        main = (root.winfo_rootx() + root.winfo_width() // 2, root.winfo_rooty() + root.winfo_height() // 2)
        print('SHOT', name, img.size, 'geometry', win.winfo_geometry(), 'center', center, 'main center', main)
    except Exception as exc:
        problems.append('grab ' + name + ': ' + repr(exc))
        print('SHOT FAILED', name, repr(exc))


def all_toplevels(widget=None):
    """回傳目前所有的子視窗（Toplevel），包含子視窗裡再開的。"""
    widget = widget or root
    found = []
    for child in widget.winfo_children():
        if isinstance(child, tk.Toplevel):
            found.append(child)
        found.extend(all_toplevels(child))
    return found


def descendants(widget):
    """回傳 widget 底下所有的元件（一層一層往下找）。"""
    found = []
    for child in widget.winfo_children():
        found.append(child)
        found.extend(descendants(child))
    return found


# ---------------------------------------------------------------------------
# README 用的標註版截圖：在截圖上畫紅框與編號（位置直接問元件，不寫死座標）
# ---------------------------------------------------------------------------
MARK_COLOR = (214, 40, 70)
# 不加標註、只是換成英文檔名放進 README 資料夾的原圖：{原圖檔名（不含副檔名）: README 用的檔名}。
README_COPIES = {
    '02_全域搜尋_彈出清單': 'search',
    '03_角色資料': 'characters-tab',
    '10_角色資料頁_有照片': 'character-page',
    '15_批量新增航點': 'bulk-routes',
    '17_閱讀筆記_含圖片': 'note-read',
    '30_表格編輯器_記住的欄寬': 'table-width',
}


def mark_font(size):
    """標註編號用的字型（粗體的 Arial；沒有時用 Pillow 內建的）。"""
    for name in ('arialbd.ttf', 'arial.ttf'):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def with_text(win, text, kind=None):
    """回傳 win 底下「文字是 text」的第一個元件（kind 可以限定類別）；找不到回傳 None。"""
    for widget in descendants(win):
        if kind is not None and not isinstance(widget, kind):
            continue
        try:
            if str(widget.cget('text')).strip() == text:
                return widget
        except tk.TclError:
            continue
    return None


def all_with_text(win, texts):
    """回傳 win 底下文字在 texts 裡的每一個元件（找不到的略過）。"""
    return [widget for widget in (with_text(win, text) for text in texts) if widget is not None]


def box_of(win, target, pad=5):
    """回傳 target 在 win 的截圖裡的位置（左、上、右、下）。

    target 可以是一個元件、一組元件（取包住全部的外框），或已經算好的 (左, 上, 右, 下)。
    """
    if isinstance(target, tuple) and len(target) == 4 and all(isinstance(value, (int, float)) for value in target):
        return tuple(int(value) for value in target)
    widgets = list(target) if isinstance(target, (list, tuple)) else [target]
    left = min(widget.winfo_rootx() for widget in widgets) - win.winfo_rootx() - pad
    top = min(widget.winfo_rooty() for widget in widgets) - win.winfo_rooty() - pad
    right = max(widget.winfo_rootx() + widget.winfo_width() for widget in widgets) - win.winfo_rootx() + pad
    bottom = max(widget.winfo_rooty() + widget.winfo_height() for widget in widgets) - win.winfo_rooty() + pad
    return (left, top, right, bottom)


def cell_box(win, tree, item, column, pad=3):
    """回傳清單（Treeview）裡某一格在 win 的截圖裡的位置；那一格不在畫面上時回傳 None。"""
    found = tree.bbox(item, column)
    if not found:
        return None
    x, y, width, height = found
    left = tree.winfo_rootx() - win.winfo_rootx() + x
    top = tree.winfo_rooty() - win.winfo_rooty() + y
    return (left - pad, top - pad, left + width + pad, top + height + pad)


def tabs_box(win, notebook):
    """回傳分頁標籤那一排在 win 的截圖裡的位置（一格一格問分頁元件「這一點是不是標籤」）。"""
    right = bottom = 0
    for x in range(2, notebook.winfo_width(), 6):
        for y in range(2, 70, 4):
            if str(notebook.tk.call(str(notebook), 'identify', 'tab', x, y)) != '':
                right = max(right, x)
                bottom = max(bottom, y)
    left = notebook.winfo_rootx() - win.winfo_rootx()
    top = notebook.winfo_rooty() - win.winfo_rooty()
    return (left, top, left + right + 8, top + bottom + 6)


def marked(win, name, marks):
    """截下視窗、畫上紅框與編號，存到 README 資料夾（沒有指定那個資料夾時什麼都不做）。

    marks 是 [(目標, 編號)] 或 [(目標, 編號, 角)]：目標的寫法見 box_of；目標是 None 或空清單（找不到元件）時記成問題。
    「角」是編號圓點放在紅框的哪一個角：'tl' 左上（預設）、'tr' 右上、'bl' 左下、'br' 右下；
    預設的位置會蓋到字或和別的編號重疊時才需要指定。
    """
    if README is None:
        return
    try:
        win.update_idletasks()
        win.update()
        img = ImageGrab.grab(window=int(win.wm_frame(), 16)).convert('RGB')
        scale = img.width / max(1, win.winfo_width())
        draw = ImageDraw.Draw(img)
        radius = int(15 * scale)
        font = mark_font(int(19 * scale))
        for mark in marks:
            target, label = mark[0], mark[1]
            corner = mark[2] if len(mark) > 2 else 'tl'
            if target is None or (isinstance(target, list) and not target):
                problems.append('README 圖 ' + name + '：找不到要標的元件（編號 ' + str(label) + '）')
                continue
            left, top, right, bottom = [int(value * scale) for value in box_of(win, target)]
            left, top = max(2, left), max(2, top)
            right, bottom = min(img.width - 3, right), min(img.height - 3, bottom)
            draw.rounded_rectangle([left, top, right, bottom], radius=8, outline=MARK_COLOR, width=3)
            cx = min(max(radius + 2, right if corner in ('tr', 'br') else left), img.width - radius - 3)
            cy = min(max(radius + 2, bottom if corner in ('bl', 'br') else top), img.height - radius - 3)
            draw.ellipse([cx - radius, cy - radius, cx + radius, cy + radius], fill=MARK_COLOR,
                         outline=(255, 255, 255), width=2)
            draw.text((cx, cy), str(label), fill=(255, 255, 255), font=font, anchor='mm')
        img.save(README / (name + '.png'))
        print('README', name, img.size, 'marks', len(marks))
    except Exception as exc:
        problems.append('README 圖 ' + name + ': ' + repr(exc))
        print('README FAILED', name, repr(exc))


def copy_readme_originals():
    """把 README_COPIES 列的原圖複製到 README 資料夾（換成英文檔名）；原圖不在時記成問題。"""
    if README is None:
        return
    for original, target in README_COPIES.items():
        source = OUT / (original + '.png')
        if not source.is_file():
            problems.append('README 圖 ' + target + '：找不到原圖 ' + original)
            continue
        shutil.copyfile(source, README / (target + '.png'))
        print('README', target, '(copy of', original + ')')


def modal_step(name, action, extra=None):
    """執行一個會等視窗關閉的操作：先排定「截圖後關掉新開的視窗」，再呼叫它。"""
    before = set(all_toplevels())

    def capture():
        fresh = [w for w in all_toplevels() if w not in before]
        if not fresh:
            problems.append(name + ': 沒有開出任何視窗')
            print('NO WINDOW', name)
            return
        for position, win in enumerate(fresh):
            grab(win, name if position == 0 else name + '_%d' % position)
        if extra:
            try:
                extra(fresh[0])
            except Exception as exc:
                problems.append(name + ' extra: ' + repr(exc))
        for win in reversed([w for w in all_toplevels() if w not in before]):
            try:
                win.destroy()
            except tk.TclError:
                pass

    root.after(1000, capture)
    try:
        action()
    except Exception as exc:
        problems.append(name + ': ' + ''.join(traceback.format_exception(exc)))
        print('STEP ERROR', name, repr(exc))
    pump(1300)


try:
    pump(800)
    grab(root, '01_總覽')
    header = all_with_text(root, ('視窗置頂', '還原備份', '備份資料', '變更主密碼'))
    marked(root, 'overview', [(tabs_box(root, app.nb), 1), (app.search_entry, 2), (header, 3)])
    marked(root, 'backup', [(with_text(root, '備份資料'), 1), (with_text(root, '還原備份'), 2)])
    tabs = ['03_角色資料', '04_貓貓航空', '05_遊戲筆記', '06_帳號管理']
    for position, name in enumerate(tabs, start=1):
        app.nb.select(position)
        pump(400)
        grab(root, name)
        page = app.nb.nametowidget(app.nb.select())
        if name == '04_貓貓航空':
            marked(root, 'airline', [(all_with_text(page, ('複製帳號', '複製密碼', '複製 OTP')), 1),
                                     (with_text(page, '批量新增航點'), 2), (app.air_tree, 3, 'tr')])
        elif name == '05_遊戲筆記':
            marked(root, 'notes-tab', [(app.category_list, 1, 'bl'), (with_text(page, '管理分類'), 2), (app.library_tree, 3)])
    app.nb.select(0)
    pump(300)
    # 全域搜尋：搜尋框在總覽標題列右邊，結果彈出在下方
    app.search_entry.focus_force()
    app.global_query.set('艾莉絲')
    pump(600)
    grab(app.search_popup, '02_全域搜尋_彈出清單')
    print('popup geometry', app.search_popup.winfo_geometry(), 'entry at',
          app.search_entry.winfo_rootx(), app.search_entry.winfo_rooty(), app.search_entry.winfo_width())
    app.global_query.set('')
    pump(300)
    print('popup shown after clear:', app.search_popup_shown, app.search_popup.winfo_viewable())

    # 表格編輯器（12 欄 40 列）
    big = app.data['tables'][0]
    editor = app.open_table_editor(big)
    pump(700)
    grab(editor.window, '07_表格編輯器')
    table_win = editor.window
    heading_edge = (editor.tree.winfo_rootx() - table_win.winfo_rootx() + int(editor.tree.column('c0', 'width')) - 14,
                    editor.tree.winfo_rooty() - table_win.winfo_rooty() + 2,
                    editor.tree.winfo_rootx() - table_win.winfo_rootx() + int(editor.tree.column('c0', 'width')) + 14,
                    editor.tree.winfo_rooty() - table_win.winfo_rooty() + 42)
    marked(table_win, 'table-editor', [
        (all_with_text(table_win, ('新增列', '新增多列…', '插入列', '刪除選取列')), 1),
        (all_with_text(table_win, ('新增欄', '重新命名欄', '刪除欄', '欄左移', '欄右移')), 2),
        (with_text(table_win, '復原'), 3),
        (all_with_text(table_win, ('貼上為新列', '匯入 CSV', '匯出 CSV')), 4),
        (heading_edge, 5)])
    editor.tree.xview_moveto(1.0)
    pump(300)
    grab(editor.window, '08_表格編輯器_捲到最右')
    editor.tree.xview_moveto(0.0)
    try:
        editor.begin_edit(1, 2)
        pump(400)
        grab(editor.window, '09_表格編輯器_編輯中')
        editor.cancel_edit()
    except Exception as exc:
        problems.append('begin_edit: ' + repr(exc))
        print('begin_edit failed', repr(exc))
    editor.close()
    pump(300)

    # v3.0：調過的欄寬會記住（模擬拖拉第一欄、放開滑鼠，關掉再開）
    small = app.data['tables'][1]
    editor = app.open_table_editor(small)
    pump(400)
    editor.tree.column('c0', width=320)
    editor.on_column_resized(None)
    editor.close()
    pump(200)
    editor = app.open_table_editor(small)
    pump(500)
    print('remembered widths', small.get('column_widths'), 'shown', editor.tree.column('c0', 'width'))
    grab(editor.window, '30_表格編輯器_記住的欄寬')
    editor.close()
    pump(300)

    photo_char = app.data['characters'][0]
    long_char = app.data['characters'][1]
    no_photo = app.data['characters'][3]
    modal_step('10_角色資料頁_有照片', lambda: app.open_character_page(photo_char))
    modal_step('11_角色資料頁_長文字', lambda: app.open_character_page(long_char))
    modal_step('12_角色資料頁_沒照片', lambda: app.open_character_page(no_photo))
    modal_step('13_角色表單_有照片', lambda: app.char_form(photo_char, 0),
               extra=lambda win: marked(win, 'character-form', [
                   (all_with_text(win, ('選擇圖片', '貼上截圖', '移除照片')), 1), (with_text(win, '儲存'), 2)]))
    modal_step('14_角色表單_新增', lambda: app.char_form())
    app.nb.select(2)
    pump(300)
    modal_step('15_批量新增航點', app.bulk_add_routes)
    app.nb.select(0)

    viewer = ro_notes.PhotoViewer(root, photo_char['photo_file'])
    pump(600)
    grab(viewer.win, '16_照片放大')
    viewer.win.destroy()
    pump(200)

    before = set(all_toplevels())
    app.show_note(app.data['notes'][0])
    pump(900)
    for win in [w for w in all_toplevels() if w not in before]:
        grab(win, '17_閱讀筆記_含圖片')
        win.destroy()
    def select_heading(win):
        """編輯筆記：選取「大標題」那幾個字，讓工具列的按鈕顯示成已套用，再截一張。"""
        texts = []
        stack = list(win.winfo_children())
        while stack:
            item = stack.pop()
            stack.extend(item.winfo_children())
            if isinstance(item, tk.Text):
                texts.append(item)
        text = texts[0]
        start = text.search('大標題', '1.0')
        text.tag_add('sel', start, start + '+3c')
        text.mark_set('insert', start + '+1c')
        text.event_generate('<<Selection>>')
        pump(300)
        grab(win, '18b_編輯筆記_大標題已套用')
        marked(win, 'note-edit', [
            (all_with_text(win, ('粗體 Ctrl+B', '大標題 Ctrl+1', '小標題 Ctrl+2', '玫瑰色 Ctrl+R')), 1),
            (all_with_text(win, ('插入圖片', '貼上截圖')), 2),
            (with_text(win, '確認儲存'), 3)])

    modal_step('18_編輯筆記', lambda: app.make_rich_window(app.data['notes'][0], False), extra=select_heading)
    modal_step('22_新增帳號表單', app.add_account)
    app.nb.select(2)
    pump(200)
    modal_step('23_新增航點表單', app.add_route)
    app.nb.select(3)
    pump(200)
    before = set(all_toplevels())
    app.manage_categories()
    pump(600)
    for win in [w for w in all_toplevels() if w not in before]:
        grab(win, '24_管理分類')
        # v3.0：選最後一個分類按「▲ 上移」，看選取有沒有留在原本的分類上、順序有沒有存
        listbox = [w for w in descendants(win) if isinstance(w, tk.Listbox)]
        if listbox:
            names = list(listbox[0].get(0, 'end'))
            listbox[0].selection_set(len(names) - 2)
            for button in [w for w in descendants(win) if isinstance(w, ttk.Button)]:
                if str(button.cget('text')) == '▲ 上移':
                    button.invoke()
            pump(300)
            print('category order', app.data.get('category_order'))
            grab(win, '31_管理分類_上移後')
            marked(win, 'categories', [([w for w in descendants(win) if isinstance(w, ttk.Combobox)], 1, 'tr'),
                                       (listbox[0], 2, 'bl'), (all_with_text(win, ('▲ 上移', '▼ 下移')), 3, 'tr')])
        win.destroy()
    pump(200)
    grab(root, '32_遊戲筆記_分類照順序')
    app.nb.select(0)
    print('screen', root.winfo_screenwidth(), root.winfo_screenheight(), 'work area', ro_notes.work_area(root))

    # v3.1：帳號管理選到有 OTP 的帳號（標題列右邊顯示驗證碼與倒數）
    app.nb.select(4)
    app.accounts_tree.selection_set('0')
    app.show_account_characters()
    pump(700)
    grab(root, '33_帳號管理_選取有OTP的帳號')
    account_page = app.nb.nametowidget(app.nb.select())
    marked(root, 'accounts-otp', [(with_text(account_page, '設定 OTP'), 1),
                                  (cell_box(root, app.accounts_tree, '0', 'OTP'), 2),
                                  (app.account_otp_badge.frame, 3),
                                  (with_text(account_page, '複製 OTP'), 4)])
    print('otp badge', repr(app.account_otp_badge.code.get()), repr(app.account_otp_badge.left.get()),
          'air badge', repr(app.air_otp_badge.code.get()))
    shown = app.account_otp_badge.code.get()
    pump(1200)
    print('otp timer running:', app._otp_job is not None, 'countdown moved or same code:',
          shown == app.account_otp_badge.code.get() or len(app.account_otp_badge.code.get()) == 7)

    # v3.1：「設定 OTP」視窗（選沒有 OTP 的帳號）：剛開、貼上金鑰、讀到兩個帳戶的 QR 碼、圖片裡沒有 QR 碼
    app.accounts_tree.selection_set('1')
    app.show_account_characters()

    def otp_steps(win):
        """在「設定 OTP」視窗依序操作並截圖。"""
        form = app.otp_dialog
        marked(win, 'otp-setup-1', [(all_with_text(win, ('選擇 QR 圖片', '貼上 QR 截圖')), 1, 'tr'), (form.entry, 2)])
        form.text.set(OTP_DEMO_SECRET)
        pump(300)
        grab(win, '35_設定OTP_貼上金鑰後')
        print('otp preview', repr(form.preview.get().splitlines()[0]))
        form.use_image(demo_qr(demo_migration_text()))
        pump(300)
        grab(win, '36_設定OTP_QR碼裡有兩個帳戶')
        print('otp choices', list(form.choices.get(0, 'end')))
        marked(win, 'otp-setup-2', [(form.choices, 1, 'tr')])
        form.choices.selection_set(0)
        form.refresh_preview()
        pump(300)
        grab(win, '40_設定OTP_選了帳戶之後的預覽')
        preview = [w for w in descendants(win) if isinstance(w, ttk.Label)
                   and str(w.cget('textvariable')) == str(form.preview)]
        marked(win, 'otp-setup-3', [(form.choices, 1, 'tr'), (preview, 2, 'tr'), (with_text(win, '儲存'), 3)])
        form.use_image(picture(320, 320, (200, 200, 200)))
        pump(300)
        grab(win, '37_設定OTP_圖片裡沒有QR碼')
        print('otp error', repr(form.error.get().splitlines()[0]))

    modal_step('34_設定OTP', app.setup_account_otp, extra=otp_steps)
    print('account 1 still has no otp:', 'otp_secret' not in app.data['accounts'][1])

    # v3.1：視窗置頂。開了之後按鈕變成「✓ 視窗置頂」；之後開的表格視窗要疊在主視窗上面，不能被蓋住
    app.nb.select(0)
    app.toggle_topmost()
    pump(500)
    grab(root, '38_視窗置頂_開啟')
    marked(root, 'topmost', [(with_text(root, '✓ 視窗置頂'), 1)])
    editor = app.open_table_editor(app.data['tables'][1])
    pump(700)
    print('topmost on: main', ro_notes.is_topmost(root), 'table window', ro_notes.is_topmost(editor.window),
          'table window above main:', is_above(editor.window, root))
    if not is_above(editor.window, root):
        problems.append('置頂時表格視窗沒有疊在主視窗上面')
    grab(editor.window, '39_視窗置頂_表格視窗在主視窗上面')
    app.global_query.set('艾莉絲')
    app.search_entry.focus_force()
    pump(500)
    print('search popup topmost', ro_notes.is_topmost(app.search_popup), 'above main:', is_above(app.search_popup, root))
    app.global_query.set('')
    editor.close()
    app.toggle_topmost()
    pump(300)
    print('topmost off: main', ro_notes.is_topmost(root), 'settings', ro_notes.load_settings().get('topmost'))
    if ro_notes.is_topmost(root):
        problems.append('關掉置頂之後主視窗還是置頂')

    # 最小視窗尺寸
    root.geometry('1000x650')
    pump(600)
    grab(root, '19_最小尺寸_總覽')
    app.nb.select(2)
    pump(400)
    grab(root, '20_最小尺寸_貓貓航空')
    app.nb.select(3)
    pump(400)
    grab(root, '21_最小尺寸_遊戲筆記')
    app.nb.select(1)
    pump(400)
    grab(root, '25_最小尺寸_角色資料')
    app.nb.select(4)
    pump(400)
    grab(root, '26_最小尺寸_帳號管理')
    # 主視窗貼在螢幕右下角時，子視窗不能跑出螢幕
    area = ro_notes.work_area(root)
    root.geometry('1000x650+%d+%d' % (area[2] - 1000 - 16, area[3] - 650 - 39))
    pump(500)
    modal_step('27_主視窗在右下角_新增帳號', app.add_account)
    modal_step('28_主視窗在右下角_編輯筆記', lambda: app.make_rich_window(app.data['notes'][1], False))
except Exception as exc:
    problems.append('driver: ' + ''.join(traceback.format_exception(exc)))
    print('DRIVER ERROR', repr(exc))
finally:
    try:
        app.close_table_editors()
        root.destroy()
    except Exception:
        pass
    shutil.rmtree(tmp, ignore_errors=True)

try:
    copy_readme_originals()
except Exception as exc:
    problems.append('README 原圖複本: ' + repr(exc))

print('PROBLEMS', len(problems))
for item in problems:
    print('---')
    print(item)
print('project data dir exists:', (PROJECT / 'data').exists())
sys.stdout.flush()
os._exit(0 if not problems else 1)
