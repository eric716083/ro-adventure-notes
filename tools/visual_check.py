# -*- coding: utf-8 -*-
"""畫面檢查：用暫存資料夾與假資料把真正的視窗開出來，逐一截圖存檔（只截本程式自己的視窗）。

用法：python visual_check.py <專案資料夾> <截圖輸出資料夾>
"""
import sys, io, os, tempfile, shutil, secrets, threading, traceback, time, base64, ctypes
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
PROJECT = Path(sys.argv[1])
OUT = Path(sys.argv[2])
OUT.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(PROJECT))

import tkinter as tk
from tkinter import messagebox, filedialog, simpledialog, ttk
import ro_notes
import images
from PIL import Image, ImageDraw, ImageGrab

# 保險：150 秒後不管怎樣都結束，避免卡在某個視窗
threading.Timer(150, lambda: os._exit(3)).start()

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
    tabs = ['03_角色資料', '04_貓貓航空', '05_遊戲筆記', '06_帳號管理']
    for position, name in enumerate(tabs, start=1):
        app.nb.select(position)
        pump(400)
        grab(root, name)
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
    modal_step('13_角色表單_有照片', lambda: app.char_form(photo_char, 0))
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
        form.text.set(OTP_DEMO_SECRET)
        pump(300)
        grab(win, '35_設定OTP_貼上金鑰後')
        print('otp preview', repr(form.preview.get().splitlines()[0]))
        form.use_image(demo_qr(demo_migration_text()))
        pump(300)
        grab(win, '36_設定OTP_QR碼裡有兩個帳戶')
        print('otp choices', list(form.choices.get(0, 'end')))
        form.choices.selection_set(0)
        form.refresh_preview()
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

print('PROBLEMS', len(problems))
for item in problems:
    print('---')
    print(item)
print('project data dir exists:', (PROJECT / 'data').exists())
sys.stdout.flush()
os._exit(0 if not problems else 1)
