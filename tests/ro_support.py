# -*- coding: utf-8 -*-
"""v2.9 測試共用的工具：暫存資料夾、假對話框、隱藏的 Tk 視窗。

所有測試都只用暫存資料夾與假資料，絕不讀寫專案的 data 資料夾；
需要 Tk 的測試使用隱藏的主視窗，所有對話框都換成假的，不會跳出任何視窗。
"""
import atexit
import copy
import json
import os
import sys
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
import ro_notes  # noqa: E402

# 保險（v2.9）：程式預設的資料夾（專案旁邊的 data）先記下來，然後把整個測試程序的預設資料夾換成暫存資料夾。
# 個別測試照樣會再換成自己的暫存資料夾；就算有測試忘了換（例如沒有繼承 DataCase 的測試存了圖片檔），
# 也只會寫進這個暫存資料夾，絕不會碰到專案裡真正的 data。
REAL_ROOT = ro_notes.ROOT
_GUARD = tempfile.TemporaryDirectory(prefix='ro_notes_tests_')
atexit.register(_GUARD.cleanup)
ro_notes.ROOT = Path(_GUARD.name) / 'data'
ro_notes.VAULT = ro_notes.ROOT / 'vault.roenc'
ro_notes.AUTO_BACKUPS = ro_notes.ROOT / 'auto_backups'

PASSWORD = 'test-pass-123'
OTHER_PASSWORD = 'other-pass-456'
# 同一個密碼只算一次金鑰：PBKDF2 跑 600,000 次很慢，測試不需要每次重算。
_KEYS = {}

MESSAGE_FUNCTIONS = ('showinfo', 'showwarning', 'showerror')
QUESTION_FUNCTIONS = ('askyesno', 'askokcancel', 'askretrycancel', 'askyesnocancel', 'askquestion')


def cached_key(password=PASSWORD):
    """回傳某個密碼固定使用的 (salt, fernet)；第一次才真的計算。"""
    if password not in _KEYS:
        salt = bytes(range(16)) if password == PASSWORD else bytes(range(16, 32))
        _KEYS[password] = (salt, ro_notes.derive(password, salt))
    return _KEYS[password]


def without_legacy_photos(data):
    """把假資料裡 v2.8 寫法的角色照片（photo、photo_thumb）拿掉後回傳同一個 dict。

    v2.9 解鎖時遇到舊寫法的圖片會自動升級並改寫資料檔；只想測解鎖本身的測試用這個，資料檔才不會被改。
    """
    for character in data.get('characters', []):
        character.pop('photo', None)
        character.pop('photo_thumb', None)
    return data


class Dialogs:
    """取代所有對話框：記下每一次呼叫，並照事先設定的答案回答。"""

    def __init__(self):
        """calls 是 [(函式名稱, 標題, 訊息), ...]；其餘是各種問題的預設答案。"""
        self.calls = []
        self.yesno_answers = []
        self.yesno_default = True
        self.string_answers = []
        self.open_path = ''
        self.save_path = ''

    def _message(self, kind):
        """產生一個假的訊息框函式（showinfo 之類），只記錄不顯示。"""
        def stub(title=None, message=None, **options):
            """記下這次呼叫。"""
            self.calls.append((kind, title, message))
            return 'ok'
        return stub

    def _question(self, kind):
        """產生一個假的詢問框函式（askyesno 之類），照 yesno_answers 的順序回答。"""
        def stub(title=None, message=None, **options):
            """記下這次呼叫並回傳事先設定的答案。"""
            self.calls.append((kind, title, message))
            if self.yesno_answers:
                return self.yesno_answers.pop(0)
            return self.yesno_default
        return stub

    def _askstring(self, title=None, prompt=None, **options):
        """假的文字輸入框：照 string_answers 的順序回答，用完了就當成按取消。"""
        self.calls.append(('askstring', title, prompt))
        if self.string_answers:
            return self.string_answers.pop(0)
        return None

    def _open_file(self, **options):
        """假的開檔對話框：回傳事先設定的路徑。"""
        self.calls.append(('askopenfilename', None, None))
        return self.open_path

    def _save_file(self, **options):
        """假的存檔對話框：回傳事先設定的路徑。"""
        self.calls.append(('asksaveasfilename', None, None))
        return self.save_path

    def _forbidden(self, *args, **options):
        """測試不應該用到的功能（例如讀取使用者的剪貼簿）被呼叫時直接失敗。"""
        raise AssertionError('測試不可以呼叫這個函式')

    def install(self, case):
        """把 ro_notes 用到的對話框全部換成假的；測試結束時自動換回來。"""
        targets = []
        for name in MESSAGE_FUNCTIONS:
            targets.append((ro_notes.messagebox, name, self._message(name)))
        for name in QUESTION_FUNCTIONS:
            targets.append((ro_notes.messagebox, name, self._question(name)))
        targets.append((ro_notes.simpledialog, 'askstring', self._askstring))
        targets.append((ro_notes.simpledialog, 'askinteger', self._forbidden))
        targets.append((ro_notes.simpledialog, 'askfloat', self._forbidden))
        targets.append((ro_notes.filedialog, 'askopenfilename', self._open_file))
        targets.append((ro_notes.filedialog, 'asksaveasfilename', self._save_file))
        targets.append((ro_notes.filedialog, 'askopenfilenames', self._forbidden))
        targets.append((ro_notes.filedialog, 'askdirectory', self._forbidden))
        targets.append((ro_notes.ImageGrab, 'grabclipboard', self._forbidden))
        # v3.1：「請 Windows 清空剪貼簿」也一律擋掉，測試絕不動到使用者真正的剪貼簿（要測的測試自己換成假的）。
        targets.append((ro_notes, 'empty_system_clipboard', self._forbidden))
        for owner, name, stub in targets:
            patcher = mock.patch.object(owner, name, stub)
            patcher.start()
            case.addCleanup(patcher.stop)

    def kinds(self):
        """回傳到目前為止出現過的對話框種類（照順序）。"""
        return [call[0] for call in self.calls]

    def texts(self, kind=None):
        """回傳訊息文字清單（標題與內文接在一起）；kind 有給時只回傳那一種對話框的。"""
        found = []
        for name, title, message in self.calls:
            if kind is None or name == kind:
                found.append(str(title or '') + '\n' + str(message or ''))
        return found

    def all_text(self):
        """回傳所有對話框的文字，接成一個字串。"""
        return '\n'.join(self.texts())


class DataCase(unittest.TestCase):
    """每個測試都把資料路徑指到暫存資料夾，並把所有對話框換成假的。"""

    def setUp(self):
        """建立暫存資料夾，換掉 ro_notes 的路徑常數、LOCALAPPDATA 與對話框。"""
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        root = self.base / 'portable' / 'data'
        replacements = {'ROOT': root, 'VAULT': root / 'vault.roenc', 'AUTO_BACKUPS': root / 'auto_backups'}
        for name, value in replacements.items():
            patcher = mock.patch.object(ro_notes, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        env = mock.patch.dict(os.environ, {'LOCALAPPDATA': str(self.base / 'localappdata')})
        env.start()
        self.addCleanup(env.stop)
        self.dialogs = Dialogs()
        self.dialogs.install(self)

    def make_vault(self, data=None, password=PASSWORD):
        """在暫存資料夾建立一個已開啟、已存檔的資料庫（不重算金鑰），回傳 Vault。"""
        vault = ro_notes.Vault()
        vault.salt, vault.fernet = cached_key(password)
        vault.data = copy.deepcopy(ro_notes.DEFAULT)
        if data:
            vault.data.update(copy.deepcopy(data))
        vault.save()
        return vault

    def write_backup_file(self, path, data, password=OTHER_PASSWORD):
        """在指定路徑寫出一個加密的備份檔（不經過資料檔），回傳路徑。"""
        vault = ro_notes.Vault()
        vault.salt, vault.fernet = cached_key(password)
        vault.data = copy.deepcopy(data)
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        vault.dump_to(path)
        return Path(path)

    def read_file(self, path, password=PASSWORD):
        """解開一個加密檔並回傳裡面的資料（不做任何整理）。"""
        raw = Path(path).read_bytes()
        salt, ciphertext = ro_notes.parse_vault_bytes(raw)
        known_salt, fernet = cached_key(password)
        if salt != known_salt:
            fernet = ro_notes.derive(password, salt)
        return json.loads(fernet.decrypt(ciphertext.encode()).decode('utf-8'))

    def backup_names(self, pattern='*.roenc'):
        """回傳自動備份資料夾裡符合 pattern 的檔名（排序過）。"""
        return sorted(path.name for path in ro_notes.AUTO_BACKUPS.glob(pattern))

    def leftovers(self):
        """回傳資料夾裡殘留的暫存檔（*.tmp）；正常情況應該是空的。"""
        return sorted(str(path) for path in ro_notes.ROOT.rglob('*.tmp'))


class HiddenToplevel(tk.Toplevel):
    """一建立就隱藏的子視窗：測試期間用它換掉 tk.Toplevel，程式開的視窗就不會出現在螢幕上。"""

    def __init__(self, *args, **options):
        """建立視窗後立刻隱藏。"""
        super().__init__(*args, **options)
        self.withdraw()

    def grab_set(self):
        """測試時不獨占輸入（不搶使用者的鍵盤與滑鼠）。"""

    def wm_deiconify(self):
        """測試時不把視窗顯示出來。"""

    deiconify = wm_deiconify

    def focus_force(self):
        """測試時不搶輸入焦點。"""


def descendants(widget):
    """逐一回傳一個視窗裡所有的子元件（包含子元件的子元件）。"""
    for child in widget.winfo_children():
        yield child
        yield from descendants(child)


def widgets_of(window, kind):
    """回傳視窗裡類別「剛好是」kind 的元件（不含子類別，例如找 Entry 時不會找到 Combobox）。"""
    return [widget for widget in descendants(window) if type(widget) is kind]


def by_row(widgets):
    """把用 grid 排版的元件整理成 {列號: 元件}。"""
    return {int(widget.grid_info()['row']): widget for widget in widgets if widget.grid_info()}


def press(window, label):
    """按下視窗裡指定文字的按鈕。"""
    found = [widget for widget in descendants(window)
             if isinstance(widget, (tk.Button, ro_notes.ttk.Button)) and widget.cget('text') == label]
    if len(found) != 1:
        raise AssertionError('找不到唯一的按鈕：' + label)
    found[0].invoke()


def set_text(entry, text):
    """把輸入框的內容換成 text。"""
    entry.delete(0, 'end')
    entry.insert(0, text)


def choose(combobox, value):
    """在下拉選單選一個值，並送出「已選取」事件（就像使用者用滑鼠選的一樣）。"""
    combobox.set(value)
    combobox.event_generate('<<ComboboxSelected>>')


def shown_messages(window):
    """回傳視窗裡用文字變數顯示、而且已經排進版面的標籤文字（表單內的錯誤訊息）。"""
    texts = []
    for label in widgets_of(window, ro_notes.ttk.Label):
        name = str(label.cget('textvariable'))
        if name and label.winfo_manager():
            texts.append(str(window.getvar(name)))
    return texts


_SHARED_ROOT = None


def _destroy_shared_root():
    """測試程式結束時銷毀共用的主視窗。"""
    global _SHARED_ROOT
    root = _SHARED_ROOT
    _SHARED_ROOT = None
    if root is not None:
        try:
            root.destroy()
        except tk.TclError:
            pass


def shared_root():
    """回傳所有 Tk 測試共用的隱藏主視窗：第一次用到時建立並立刻隱藏，測試程式結束時銷毀。

    整個測試過程只建立一個 Tk 主視窗，避免反覆建立、銷毀 Tcl 直譯器。
    """
    global _SHARED_ROOT
    if _SHARED_ROOT is None:
        _SHARED_ROOT = tk.Tk()
        _SHARED_ROOT.withdraw()
        atexit.register(_destroy_shared_root)
    return _SHARED_ROOT


def forbid_waiting(*args, **options):
    """測試期間取代 wait_window、mainloop 這類「等使用者」的函式：一被呼叫就讓測試失敗，絕不停下來等人。"""
    raise AssertionError('測試不可以等待使用者操作（wait_window 或 mainloop 被呼叫了）')


class TkCase(DataCase):
    """需要 Tk 的測試：共用一個隱藏的主視窗（見 shared_root），不會有任何視窗出現在螢幕上。

    每個測試都有兩道保險：程式開的子視窗一律隱藏；任何「等使用者」的呼叫會直接讓測試失敗，
    所以就算程式改壞了，測試也只會失敗，不會跳出視窗或卡住不動。
    """

    WAITING_CALLS = ('wait_window', 'wait_variable', 'wait_visibility', 'mainloop')

    @classmethod
    def setUpClass(cls):
        """取得共用的隱藏主視窗。"""
        super().setUpClass()
        cls.root = shared_root()

    def setUp(self):
        """除了暫存資料夾與假對話框，再加上「子視窗一律隱藏」與「禁止等待使用者」。"""
        super().setUp()
        self.hide_new_windows()
        for name in self.WAITING_CALLS:
            patcher = mock.patch.object(tk.Misc, name, forbid_waiting)
            patcher.start()
            self.addCleanup(patcher.stop)

    def make_window(self):
        """建立一個隱藏的子視窗（當成 App 的主視窗使用），測試結束時自動銷毀。"""
        window = tk.Toplevel(self.root)
        window.withdraw()
        self.addCleanup(self.destroy_window, window)
        return window

    @staticmethod
    def destroy_window(window):
        """銷毀視窗；已經被銷毀的略過。"""
        try:
            if window.winfo_exists():
                window.destroy()
        except tk.TclError:
            pass

    def make_app(self, data=None):
        """建立資料庫與 App（畫面建在隱藏的視窗上），回傳 App。"""
        vault = self.make_vault(data)
        return ro_notes.App(self.make_window(), vault=vault)

    def hide_new_windows(self):
        """程式建立的子視窗一律隱藏（把 tk.Toplevel 換成 HiddenToplevel），測試結束時還原。setUp 會自動呼叫。"""
        patcher = mock.patch.object(ro_notes.tk, 'Toplevel', HiddenToplevel)
        patcher.start()
        self.addCleanup(patcher.stop)

    def play_user(self, app, script):
        """假扮使用者操作表單：程式原本要「等視窗關閉」的地方，改成立刻執行 script(視窗)。

        script 執行完之後視窗還開著的話就把它關掉（等於使用者按了取消）。
        回傳一個清單，裡面會陸續放進出現過的視窗。
        """
        seen = []

        def instead_of_waiting(window):
            """取代 wait_window：不等待，直接照劇本操作。"""
            seen.append(window)
            script(window)
            self.destroy_window(window)

        app.root.wait_window = instead_of_waiting
        self.addCleanup(app.root.__dict__.pop, 'wait_window', None)
        return seen


class FakeEditor:
    """符合表格編輯器登記協定的假物件（table、close()、lift()），記下被呼叫的情況。"""

    def __init__(self, table, on_close=None):
        """table 是表格 dict；on_close 是關閉時要執行的函式（可以用來檢查當下的狀態）。"""
        self.table = table
        self.closed = 0
        self.lifted = 0
        self.on_close = on_close

    def close(self):
        """記下被關閉一次，並執行 on_close。"""
        self.closed += 1
        if self.on_close:
            self.on_close()

    def lift(self):
        """記下被拉到前面一次。"""
        self.lifted += 1
