# -*- coding: utf-8 -*-
"""RO 冒險筆記 — 離線、加密的 Windows 桌面資料管理工具（v3.1 可攜版）。

這個檔案放 Vault（加密、存檔、備份、還原）、圖片檔（data/images）與 App（畫面）。
資料規則在 records.py、表格欄列運算在 table_ops.py、圖片處理在 images.py、
表格編輯器視窗在 table_editor.py、OTP 驗證碼的規則（含讀 QR 碼）在 otp.py（v3.1）。
角色照片用到的畫面元件也在這裡：照片框（PhotoBox）、放大檢視（PhotoViewer）、
角色資料頁（CharacterPage），以及角色表單的照片狀態（PhotoChoice）。
"""
import base64
import copy
import errno
import hashlib
import json
import os
import re
import secrets
import shutil
import sys
import time
import traceback
import zipfile
from datetime import datetime
from pathlib import Path
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk, messagebox, simpledialog, filedialog

from PIL import Image, ImageTk, ImageGrab
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from cryptography.hazmat.primitives import hashes

import images
import otp
import records
import table_editor
import table_ops

try:
    import msvcrt
except ImportError:  # 不是 Windows（只有開發或測試時會遇到），改用 fcntl 的檔案鎖
    msvcrt = None
    import fcntl

APP = 'RO 冒險筆記'
VERSION = 'v3.1 可攜版'

# 畫面字型與大小（v2.9 整體放大一級：清單與一般文字 11 → 12pt，筆記內文 12 → 13pt）。
UI_FONT = 'Microsoft JhengHei UI'
BASE_SIZE = 12
BODY_SIZE = 13
# 複製密碼或 OTP 驗證碼之後，隔幾秒嘗試把它從剪貼簿清掉（v3.1）。
CLIPBOARD_CLEAR_SECONDS = 30
# 畫面上的 OTP 驗證碼與倒數多久更新一次（毫秒，v3.1）。
OTP_TICK_MS = 500
# OTP 驗證碼用的字型（等寬，數字比較好對）。
OTP_FONT = 'Consolas'


def portable_base():
    """回傳程式所在資料夾：打包成 exe 時是 exe 的位置，否則是 ro_notes.py 的位置。"""
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def legacy_vault_path():
    """回傳舊版（安裝版）資料檔的位置：%LOCALAPPDATA%\\ROAdventureNotes\\vault.roenc。"""
    return Path(os.getenv('LOCALAPPDATA') or Path.home()) / 'ROAdventureNotes' / 'vault.roenc'


# 可攜版：所有資料都放在程式旁邊的 data 資料夾，不再寫入 %LOCALAPPDATA%。
ROOT = portable_base() / 'data'
VAULT = ROOT / 'vault.roenc'
AUTO_BACKUPS = ROOT / 'auto_backups'
# 一份空白資料應有的鍵（與 v2.4 相同，定義在 records.py）。
DEFAULT = records.DEFAULT_DATA


def lock_path():
    """回傳防止重複開啟用的鎖定檔位置（data/.lock）。每次呼叫都重新計算，測試才能換資料夾。"""
    return ROOT / '.lock'


def error_log_path():
    """回傳錯誤記錄檔的位置（data/error.log）。每次呼叫都重新計算，測試才能換資料夾。"""
    return ROOT / 'error.log'


def images_dir():
    """回傳圖片檔的資料夾（data/images）。每次呼叫都重新計算，測試才能換資料夾。"""
    return ROOT / 'images'


# 升級前完整備份的資料夾名稱：不在 auto_backups 裡，所以「保留 N 份」的規則不會刪到它。
UPGRADE_BACKUP_FOLDER = '升級前備份'


def upgrade_backup_dir():
    """回傳升級前完整備份的資料夾（data/升級前備份）。每次呼叫都重新計算，測試才能換資料夾。"""
    return ROOT / UPGRADE_BACKUP_FOLDER


def settings_path():
    """回傳畫面設定檔的位置（data/settings.json，只記清單的排序方式這類不機密的設定）。"""
    return ROOT / 'settings.json'


def now():
    """回傳現在的時間。獨立成函式是為了讓測試可以換成固定的時間。"""
    return datetime.now()


def ensure_data_dir():
    """確認 data 資料夾存在而且可以寫入；不能寫入時丟出 OSError。"""
    ROOT.mkdir(parents=True, exist_ok=True)
    probe = ROOT / '.write_test'
    probe.write_text('ok', encoding='utf-8')
    probe.unlink()


def import_legacy_vault():
    """把舊版資料檔「複製」到可攜資料夾（不刪除原檔）；成功回傳 True，沒有舊檔或已有可攜資料時回傳 False。"""
    src = legacy_vault_path()
    if VAULT.exists() or not src.exists():
        return False
    ROOT.mkdir(parents=True, exist_ok=True)
    tmp = VAULT.with_suffix('.import.tmp')
    shutil.copy2(src, tmp)
    os.replace(tmp, VAULT)
    return True


# 存檔與匯出的最後一道防線：資料裡萬一還有落單的代理字元，就換成 Unicode 的替代字元（U+FFFD，顯示成一個問號方塊）。
REPLACEMENT_CHAR = '\ufffd'


def clean_text(value):
    """把輸入框讀回來的文字裡「落單的代理字元」（被刪掉一半的表情符號）拿掉；其他內容原樣回傳。

    所有會寫進資料的輸入欄位都先經過這裡（規則在 table_ops.clean_text），
    壞字才不會進到資料裡、害之後的存檔失敗。不是字串的值原樣回傳。
    """
    return table_ops.clean_text(value)


def has_broken_characters(text):
    """判斷一段文字裡有沒有落單的代理字元（例如在密碼框裡把表情符號刪到只剩一半）。"""
    return table_ops.clean_text(text) != text


def encode_utf8(text):
    """把文字編成 UTF-8 位元組，而且保證不會失敗：落單的代理字元換成替代字元（U+FFFD）。

    正常的文字（包含完整的表情符號）編出來的結果與 text.encode('utf-8') 完全相同。
    """
    try:
        return text.encode('utf-8')
    except UnicodeEncodeError:
        return table_ops.clean_text(text, REPLACEMENT_CHAR).encode('utf-8')


def derive(password, salt):
    """用主密碼與 salt 算出加解密用的 Fernet 金鑰（PBKDF2-HMAC-SHA256，600,000 次）。

    密碼裡如果夾著落單的代理字元（密碼框裡被刪掉一半的表情符號），照它原本的位元組計算、
    不丟錯：這樣的密碼只會被當成「密碼錯誤」，不會讓解鎖流程誤報成檔案格式有誤。
    一般的密碼算出來的金鑰與 v2.4 完全相同。
    """
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=600000)
    secret = password.encode('utf-8', errors='surrogatepass')
    return Fernet(base64.urlsafe_b64encode(kdf.derive(secret)))


# ---------------------------------------------------------------------------
# 檔案工具：寫入與複製一律「先寫暫存檔，再改名取代」，中途失敗不會留下壞檔
# ---------------------------------------------------------------------------

def remove_quietly(path):
    """刪除檔案；檔案不存在或刪不掉都不丟錯（用來清理暫存檔）。"""
    try:
        Path(path).unlink(missing_ok=True)
    except OSError:
        pass


def write_bytes_atomic(path, data):
    """把 data 寫成 path：先寫到同資料夾的暫存檔並確實寫入磁碟，再改名取代。

    任何一步失敗都會刪掉暫存檔並把錯誤往外丟，原本的 path 保持不變。
    """
    path = Path(path)
    tmp = path.with_name(path.name + '.tmp')
    try:
        with open(tmp, 'wb') as fp:
            fp.write(data)
            fp.flush()
            os.fsync(fp.fileno())
        os.replace(tmp, path)
    except BaseException:
        remove_quietly(tmp)
        raise


def copy_file_atomic(src, dest):
    """把 src 複製成 dest：先複製到暫存檔，再改名取代（D-25：複製到一半失敗不會留下壞的備份）。"""
    dest = Path(dest)
    tmp = dest.with_name(dest.name + '.tmp')
    try:
        shutil.copy2(src, tmp)
        with open(tmp, 'rb+') as fp:
            os.fsync(fp.fileno())
        os.replace(tmp, dest)
    except BaseException:
        remove_quietly(tmp)
        raise


def prune_files(paths, keep):
    """paths 已經由舊到新排好：只留最後 keep 個，其餘刪除；刪不掉的略過。回傳實際刪掉幾個。"""
    removed = 0
    paths = list(paths)
    doomed = paths[:-keep] if keep > 0 else paths
    for path in doomed:
        try:
            path.unlink()
            removed += 1
        except OSError:
            pass
    return removed


def safe_tag(tag):
    """把備份標籤整理成可以放進檔名的文字：去掉檔名不能用的字元與空白，最長 24 個字；空的改用「操作」。"""
    kept = []
    for char in str(tag or ''):
        if char in '\\/:*?"<>|' or char.isspace() or not char.isprintable():
            continue
        kept.append(char)
    text = ''.join(kept).strip('.')[:24]
    return text or '操作'


def pre_backup_order(path):
    """操作前備份的排序依據（由舊到新）：檔名裡的時間 → 檔案的修改時間 → 檔名。"""
    try:
        modified = path.stat().st_mtime_ns
    except OSError:
        modified = 0
    return (path.name[:19], modified, path.name)


def auto_backup_files():
    """回傳自動備份資料夾裡的備份檔（*.roenc），依檔名排序；資料夾不存在時回傳空清單。"""
    try:
        return sorted(path for path in AUTO_BACKUPS.glob('*.roenc') if path.is_file())
    except OSError:
        return []


def backup_hint():
    """組出「自動備份在哪裡、有幾份、怎麼用」的說明文字（D-26），給資料檔損毀或不見時的訊息使用。"""
    files = auto_backup_files()
    lines = ['自動備份資料夾：', str(AUTO_BACKUPS)]
    if not files:
        lines.append('裡面目前沒有備份檔。')
        return '\n'.join(lines)
    lines.append('裡面有 ' + str(len(files)) + ' 份備份'
                 '（RO_日期.roenc 是每天的自動備份，pre_ 開頭的是操作前備份）。')
    daily = [path.name for path in files if path.name.startswith('RO_')]
    if daily:
        lines.append('最新的每日備份：' + daily[-1])
    lines.append('')
    lines.append('復原方法：先關閉程式 → 把有問題的 vault.roenc 改名留著 → '
                 '把要用的備份檔複製到 data 資料夾並改名為 vault.roenc → 重新啟動。')
    lines.append('主密碼是製作那份備份當時的主密碼。')
    lines.append('（圖片放在 data\\images 資料夾，換資料檔時不用動它。）')
    return '\n'.join(lines)


# ---------------------------------------------------------------------------
# 圖片檔（v2.9）：筆記圖片與角色照片存在 data/images/，資料檔裡只記檔名
# ---------------------------------------------------------------------------
#
# 檔名是「圖片內容的 SHA-256（64 個小寫十六進位字）＋副檔名」，同一張圖不論貼幾次都只存一份，
# 檔名本身也能用來核對檔案有沒有壞掉。圖片檔不加密（使用者的決定：只有密碼與文字需要加密）。
# 資料檔裡的寫法：
#   筆記圖片區塊  {'type': 'image', 'file': 檔名}          （v2.8 以前是 'data': base64）
#   角色照片      'photo_file'、'photo_thumb_file': 檔名   （v2.8 以前是 'photo'、'photo_thumb': base64）
# 第一次用 v2.9 開啟舊資料時自動轉換（Vault.upgrade_pictures）；畫面也還認得舊寫法，轉換不完整時照樣顯示。

IMAGE_NAME_PATTERN = re.compile(r'[0-9a-f]{64}\.(?:jpg|png|gif|webp|bmp|img)')
NOTE_IMAGE_FILE_KEY = 'file'
LEGACY_NOTE_IMAGE_KEY = 'data'
# 角色照片：v2.9 的鍵（檔名）→ v2.8 以前的鍵（base64）。
PHOTO_FILE_KEYS = {'photo_file': 'photo', 'photo_thumb_file': 'photo_thumb'}
# 備份壓縮檔（「備份資料」與緊急另存）裡的固定名稱。
BACKUP_VAULT_NAME = 'vault.roenc'
BACKUP_IMAGES_FOLDER = 'images/'
BACKUP_README_NAME = '說明.txt'
BACKUP_README_TEXT = (
    'RO 冒險筆記的備份（v2.9 以後的格式）\n\n'
    'vault.roenc 是加密的資料檔（帳號、密碼、角色、航點、筆記與表格的文字），要用主密碼才能打開。\n'
    'images 資料夾是筆記圖片與角色照片（沒有加密）。\n\n'
    '要讀回來：在程式裡按「還原備份」，直接選這個 .zip 檔就好，不用先解壓縮。\n'
)
# 備份壓縮檔裡單一個檔案的大小上限：壞掉或被改過的壓縮檔不會塞爆磁碟。
BACKUP_MEMBER_LIMIT = 200 * 1024 * 1024
# 這一次執行期間才存進 data/images 的圖片（例如剛插入、還沒按儲存的筆記圖片）：清理沒人用的圖片時絕不刪。
_FRESH_PICTURES = set()


class ImageMissing(ValueError):
    """資料裡記著的圖片檔找不到（被刪掉或沒有一起複製過來）。屬於 ValueError，攔 ValueError 也接得到。"""


def is_image_name(value):
    """判斷 value 是不是 v2.9 的圖片檔名（64 個十六進位字＋認得的副檔名）。不是字串一律回傳 False。"""
    return isinstance(value, str) and IMAGE_NAME_PATTERN.fullmatch(value) is not None


def image_file_path(name):
    """回傳圖片檔的完整路徑；檔名不合規定時丟 ValueError（資料被改過也不會讀到 data/images 以外的檔案）。"""
    if not is_image_name(name):
        raise ValueError('圖片檔名無效。')
    return images_dir() / name


def sha256_of_file(path):
    """一段一段讀取檔案並算出 SHA-256（十六進位字串），大檔也不會一次吃光記憶體。"""
    digest = hashlib.sha256()
    with open(path, 'rb') as fp:
        for chunk in iter(lambda: fp.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def picture_name_for(raw):
    """算出一張圖片（圖片檔的位元組）在 data/images 裡的檔名：內容的 SHA-256 加上依檔頭判斷的副檔名。"""
    return hashlib.sha256(raw).hexdigest() + '.' + images.guess_extension(raw)


def store_image_bytes(raw):
    """把一張圖片照原樣存進 data/images，回傳檔名。內容一模一樣的圖已經在了就不再寫一次。

    寫法與資料檔相同（暫存檔 → 寫入磁碟 → 改名取代），寫完再讀回來核對一次 SHA-256，
    對不上就丟 OSError。圖片內容是空的時丟 ValueError。
    """
    raw = bytes(raw)
    if not raw:
        raise ValueError('圖片資料是空的。')
    name = picture_name_for(raw)
    digest = name.split('.', 1)[0]
    path = images_dir() / name
    try:
        if path.stat().st_size == len(raw) and sha256_of_file(path) == digest:
            _FRESH_PICTURES.add(name)
            return name
    except OSError:
        pass
    images_dir().mkdir(parents=True, exist_ok=True)
    write_bytes_atomic(path, raw)
    if sha256_of_file(path) != digest:
        raise OSError(errno.EIO, '圖片檔寫入後核對不符', str(path))
    _FRESH_PICTURES.add(name)
    return name


def read_image_file(name):
    """讀取 data/images 裡的一張圖片，回傳位元組。檔案不見時丟 ImageMissing，檔名無效時丟 ValueError。"""
    path = image_file_path(name)
    try:
        return path.read_bytes()
    except FileNotFoundError as exc:
        raise ImageMissing('找不到圖片檔：' + name) from exc


def legacy_image_bytes(value):
    """把 v2.8 以前存在資料裡的 base64 圖片轉回圖片檔的位元組；不是字串、解不開或是空的時回傳 None。

    解碼方式與 v2.4 相同（不嚴格的 base64.b64decode），舊版讀得到的圖這裡都讀得到。
    """
    if not isinstance(value, str) or not value or is_image_name(value):
        return None
    try:
        raw = base64.b64decode(value)
    except (ValueError, TypeError):
        return None
    return raw or None


def picture_bytes(ref):
    """依圖片的「參照」取得圖片檔的位元組：ref 是 v2.9 的檔名，或 v2.8 以前的 base64。

    檔名對應的檔案不見時丟 ImageMissing；其他無效的內容丟 ValueError。
    """
    if is_image_name(ref):
        return read_image_file(ref)
    raw = legacy_image_bytes(ref)
    if raw is None:
        raise ValueError('圖片資料無效。')
    return raw


def note_image_ref(block):
    """回傳筆記圖片區塊的參照（檔名，或舊格式的 base64）；都沒有時回傳空字串。"""
    if not isinstance(block, dict):
        return ''
    name = block.get(NOTE_IMAGE_FILE_KEY)
    if is_image_name(name):
        return name
    legacy = block.get(LEGACY_NOTE_IMAGE_KEY)
    return legacy if isinstance(legacy, str) else ''


def _dict_items(data, key):
    """取出 data[key] 這個清單裡的 dict（其他型別略過）；data 或清單不對時回傳空清單。"""
    if not isinstance(data, dict) or not isinstance(data.get(key), list):
        return []
    return [item for item in data[key] if isinstance(item, dict)]


def _note_image_blocks(data):
    """逐一回傳資料裡所有筆記的圖片區塊（dict）。"""
    for note in _dict_items(data, 'notes'):
        blocks = note.get('blocks')
        if not isinstance(blocks, list):
            continue
        for block in blocks:
            if isinstance(block, dict) and block.get('type') == 'image':
                yield block


def picture_names_in(data):
    """回傳一份資料用到的所有圖片檔名（set）：筆記圖片區塊與角色照片。"""
    names = set()
    for block in _note_image_blocks(data):
        if is_image_name(block.get(NOTE_IMAGE_FILE_KEY)):
            names.add(block[NOTE_IMAGE_FILE_KEY])
    for character in _dict_items(data, 'characters'):
        for key in PHOTO_FILE_KEYS:
            if is_image_name(character.get(key)):
                names.add(character[key])
    return names


def _legacy_slots(data):
    """逐一回傳資料裡還是舊寫法（base64）、而且解得開的圖片：(所在的 dict, 舊的鍵, 新的鍵)。"""
    for block in _note_image_blocks(data):
        if legacy_image_bytes(block.get(LEGACY_NOTE_IMAGE_KEY)) is not None:
            yield block, LEGACY_NOTE_IMAGE_KEY, NOTE_IMAGE_FILE_KEY
    for character in _dict_items(data, 'characters'):
        for new_key, old_key in PHOTO_FILE_KEYS.items():
            if legacy_image_bytes(character.get(old_key)) is not None:
                yield character, old_key, new_key


def legacy_picture_count(data):
    """回傳資料裡還有幾張圖片是舊寫法（存在資料檔裡的 base64），也就是需要轉換的數量。

    解不開的 base64 不算（轉換也救不回來，原樣留著，畫面上顯示「圖片無法顯示」）。
    """
    return sum(1 for _slot in _legacy_slots(data))


def convert_legacy_pictures(data, progress=None):
    """把舊寫法的圖片搬到 data/images，回傳 (轉換後的新資料, 搬了幾張)。傳進來的 data 完全不動。

    每張圖都照原樣寫出（不重新壓縮、不改畫質），寫好並核對之後才在新資料裡換成檔名。
    任何一張寫不進去就丟出錯誤，這時新資料直接作廢，呼叫端手上的舊資料不受影響；
    已經寫出的圖片檔留著無妨（檔名就是內容，下一次轉換直接沿用）。
    progress 是選用的函式，每搬好一張就呼叫 progress(第幾張, 總共幾張)。
    """
    result = copy.deepcopy(data)
    slots = list(_legacy_slots(result))
    total = len(slots)
    for number, (owner, old_key, new_key) in enumerate(slots, start=1):
        owner[new_key] = store_image_bytes(legacy_image_bytes(owner[old_key]))
        del owner[old_key]
        if progress is not None:
            progress(number, total)
    return result, total


def picture_index_path(backup):
    """回傳升級前備份旁邊那份圖片清單的路徑（vault_升級前_….roenc → vault_升級前_….pictures.json）。"""
    backup = Path(backup)
    return backup.with_name(backup.stem + '.pictures.json')


def read_picture_index(backup):
    """讀升級前備份旁邊的圖片清單，回傳圖片檔名（set）；沒有清單、內容不對或備份的大小對不上時回傳 None。"""
    try:
        index = json.loads(picture_index_path(backup).read_text(encoding='utf-8'))
        if not isinstance(index, dict) or index.get('size') != Path(backup).stat().st_size:
            return None
        names = index.get('pictures')
        if not isinstance(names, list):
            return None
        return {name for name in names if is_image_name(name)}
    except (OSError, ValueError):
        return None


def write_backup_zip(path, vault_bytes, names):
    """寫出備份壓縮檔（.zip）：加密的資料檔、用到的圖片與一份說明。回傳 (放進幾張圖片, 有問題的圖片檔名清單)。

    圖片找不到、讀不到，或內容和檔名對不上（檔案壞了）時不放進去，列在回傳的清單裡。
    圖片本來就是壓縮過的格式，所以壓縮檔用「只打包、不壓縮」（快，也不會更小）。
    和資料檔一樣先寫暫存檔、確實寫入磁碟再改名取代，中途失敗不會留下壞的備份。
    """
    path = Path(path)
    tmp = path.with_name(path.name + '.tmp')
    added = 0
    problems = []
    try:
        with zipfile.ZipFile(tmp, 'w', compression=zipfile.ZIP_STORED) as archive:
            archive.writestr(BACKUP_README_NAME, BACKUP_README_TEXT.encode('utf-8'))
            archive.writestr(BACKUP_VAULT_NAME, bytes(vault_bytes))
            for name in sorted(names):
                try:
                    raw = read_image_file(name)
                except (ValueError, OSError):
                    problems.append(name)
                    continue
                if hashlib.sha256(raw).hexdigest() != name.split('.', 1)[0]:
                    problems.append(name)
                    continue
                archive.writestr(BACKUP_IMAGES_FOLDER + name, raw)
                added += 1
        with open(tmp, 'rb+') as fp:
            os.fsync(fp.fileno())
        os.replace(tmp, path)
    except BaseException:
        remove_quietly(tmp)
        raise
    return added, problems


# ---------------------------------------------------------------------------
# 資料檔格式：外層 {"version": 1, "salt": ..., "ciphertext": ...}（與 v2.4 完全相同）
# ---------------------------------------------------------------------------

class VaultFormatError(ValueError):
    """資料檔或備份檔的格式不對（與「密碼錯誤」是兩回事；密碼錯誤是 InvalidToken）。"""


class RestoreIncomplete(Exception):
    """還原時備份檔已經取代資料檔，但之後的步驟出錯（不可以當成「密碼錯誤」顯示）。"""


def parse_vault_bytes(raw):
    """拆開資料檔的外層格式，回傳 (salt 位元組, ciphertext 字串)；格式不對丟 VaultFormatError。"""
    try:
        blob = json.loads(bytes(raw).decode('utf-8'))
    except (UnicodeDecodeError, ValueError) as exc:
        raise VaultFormatError('檔案不是有效的加密資料檔。') from exc
    if not isinstance(blob, dict):
        raise VaultFormatError('檔案不是有效的加密資料檔。')
    salt_text = blob.get('salt')
    ciphertext = blob.get('ciphertext')
    if not isinstance(salt_text, str) or not isinstance(ciphertext, str):
        raise VaultFormatError('加密資料檔缺少必要的欄位。')
    try:
        salt = base64.b64decode(salt_text)
    except ValueError as exc:
        raise VaultFormatError('加密資料檔的 salt 欄位無效。') from exc
    return salt, ciphertext


def decrypt_vault_bytes(raw, password):
    """用主密碼解開資料檔的內容，回傳 (salt, fernet, 解密後的位元組)。

    格式不對丟 VaultFormatError；主密碼錯誤丟 InvalidToken。不寫任何檔案。
    """
    salt, ciphertext = parse_vault_bytes(raw)
    fernet = derive(password, salt)
    plaintext = fernet.decrypt(ciphertext.encode('ascii', errors='replace'))
    return salt, fernet, plaintext


def decode_vault_data(plaintext):
    """把解密後的位元組轉成資料 dict；內容不是 JSON 物件時丟 VaultFormatError。"""
    try:
        data = json.loads(plaintext.decode('utf-8'))
    except (UnicodeDecodeError, ValueError) as exc:
        raise VaultFormatError('資料內容無法解析。') from exc
    if not isinstance(data, dict):
        raise VaultFormatError('資料格式不符。')
    return data


def load_vault_file(path, password):
    """讀取並解密一個資料檔或備份檔，回傳 (salt, fernet, 資料 dict)；不做任何整理，也不寫檔。"""
    raw = Path(path).read_bytes()
    salt, fernet, plaintext = decrypt_vault_bytes(raw, password)
    return salt, fernet, decode_vault_data(plaintext)


def vault_payload(salt, fernet, data):
    """把資料加密成資料檔的位元組（外層格式與 v2.4 相同：version、salt、ciphertext）。

    資料裡萬一有落單的代理字元（輸入框裡被刪掉一半的表情符號），寫進檔案時換成替代字元（U+FFFD），
    不會丟 UnicodeEncodeError。正常資料寫出來的內容與以前完全相同。
    """
    text = json.dumps(data, ensure_ascii=False)
    payload = {
        'version': 1,
        'salt': base64.b64encode(salt).decode(),
        'ciphertext': fernet.encrypt(encode_utf8(text)).decode(),
    }
    return json.dumps(payload).encode('utf-8')


def read_backup_file(path):
    """讀取一個備份檔，回傳 (資料檔的位元組, 壓縮檔裡的圖片清單)。不改動任何檔案。

    可以是 .roenc（資料檔本身：每日備份、操作前備份、v2.8 以前的「備份資料」），
    也可以是 v2.9 的備份壓縮檔（.zip，裡面有 vault.roenc 與 images/）。看的是檔案內容，不是副檔名。
    壓縮檔壞掉、裡面沒有資料檔或資料檔大得不合理時丟 VaultFormatError；讀不到檔案丟 OSError。
    圖片清單只收「images/合規定的檔名」，其他東西一律不理。
    """
    path = Path(path)
    if not zipfile.is_zipfile(path):
        return path.read_bytes(), []
    try:
        with zipfile.ZipFile(path) as archive:
            try:
                info = archive.getinfo(BACKUP_VAULT_NAME)
            except KeyError as exc:
                raise VaultFormatError('壓縮檔裡沒有資料檔（vault.roenc）。') from exc
            if info.file_size > BACKUP_MEMBER_LIMIT:
                raise VaultFormatError('壓縮檔裡的資料檔大小不合理。')
            raw = archive.read(info)
            members = [item.filename for item in archive.infolist()
                       if item.filename.startswith(BACKUP_IMAGES_FOLDER)
                       and is_image_name(item.filename[len(BACKUP_IMAGES_FOLDER):])]
    except (zipfile.BadZipFile, zipfile.LargeZipFile, NotImplementedError, RuntimeError) as exc:
        raise VaultFormatError('備份壓縮檔已經損毀，無法讀取。') from exc
    return raw, members


class BackupTicket:
    """已經通過驗證的備份檔內容：還原第一階段（verify_backup）的結果，交給 Vault.install_backup 使用。"""

    def __init__(self, path, raw, salt, fernet, data, pictures=()):
        """記下備份檔的路徑、資料檔的位元組、salt、金鑰、已整理好的資料，以及壓縮檔裡的圖片清單。"""
        self.path = Path(path)
        self.raw = raw
        self.salt = salt
        self.fernet = fernet
        self.data = data
        self.pictures = list(pictures)
        # install_pictures 的結果：放進 data/images 幾張、有幾張壞掉而略過。
        self.pictures_added = 0
        self.pictures_damaged = 0

    def install_pictures(self):
        """把備份壓縮檔裡的圖片放進 data/images（已經有一樣的就略過），回傳放了幾張。

        每張圖都先核對「內容和檔名對得上」，對不上（壓縮檔裡的圖壞了）就略過並計數，不中斷還原。
        寫不進磁碟時丟 OSError（這時資料檔還沒有被換掉）。不是壓縮檔的備份不做事。
        """
        self.pictures_added = 0
        self.pictures_damaged = 0
        if not self.pictures:
            return 0
        with zipfile.ZipFile(self.path) as archive:
            for member in self.pictures:
                name = member[len(BACKUP_IMAGES_FOLDER):]
                try:
                    info = archive.getinfo(member)
                    if info.file_size > BACKUP_MEMBER_LIMIT:
                        raise ValueError('too large')
                    raw = archive.read(info)
                except (KeyError, ValueError, zipfile.BadZipFile, RuntimeError):
                    self.pictures_damaged += 1
                    continue
                if not raw or picture_name_for(raw) != name:
                    self.pictures_damaged += 1
                    continue
                store_image_bytes(raw)
                self.pictures_added += 1
        return self.pictures_added


def verify_backup(path, password):
    """還原的第一階段：讀取備份檔並驗證密碼與格式，回傳 BackupTicket。完全不改動任何檔案。

    備份檔可以是 .roenc 或 v2.9 的備份壓縮檔（.zip，見 read_backup_file）。
    主密碼錯誤丟 InvalidToken；檔案或內容格式不對丟 VaultFormatError；讀不到檔案丟 OSError。
    驗證時就先套用 records.migrate，資料有問題會在動到資料檔之前被擋下來。
    """
    raw, pictures = read_backup_file(path)
    salt, fernet, plaintext = decrypt_vault_bytes(raw, password)
    data = decode_vault_data(plaintext)
    if not all(key in data for key in ('accounts', 'characters', 'routes')):
        raise VaultFormatError('資料格式不符。')
    try:
        records.migrate(data)
    except ValueError as exc:
        raise VaultFormatError('資料格式不符。') from exc
    return BackupTicket(path, raw, salt, fernet, data, pictures)


class Vault:
    """加密資料檔：開檔、存檔、備份與還原的檔案工作（不含任何畫面）。"""

    DAILY_KEEP = 14   # 每日備份保留幾份
    PRE_KEEP = 10     # 操作前備份保留幾份

    def __init__(self):
        """建立還沒開啟的資料庫物件；open 成功後才有 salt、fernet 與 data。"""
        self.salt = None
        self.fernet = None
        self.data = None
        # 最近一次寫入資料檔（存檔、還原）時，每日備份失敗的原因（OSError）；成功或不需要備份時是 None。
        self.backup_error = None

    def open(self, password):
        """開啟資料檔（不存在就建立新的）。主密碼錯誤回傳 False；檔案格式不對丟 VaultFormatError。

        開檔後一律經過 records.migrate 整理（補預設鍵、「一般」轉「未分類」、表格整理），
        v2.4 寫出的資料不需要轉檔。開啟既有檔案時不會寫入任何東西。
        """
        if VAULT.exists():
            try:
                salt, fernet, plaintext = decrypt_vault_bytes(VAULT.read_bytes(), password)
            except InvalidToken:
                return False
            data = records.migrate(decode_vault_data(plaintext))
            self.salt, self.fernet, self.data = salt, fernet, data
        else:
            self.salt = secrets.token_bytes(16)
            self.fernet = derive(password, self.salt)
            self.data = copy.deepcopy(DEFAULT)
            self.save()
        return True

    def _payload(self):
        """把記憶體中的資料加密，回傳要寫進檔案的位元組（外層格式與 v2.4 相同，見 vault_payload）。

        save 與 dump_to（緊急另存）都靠這個方法，所以它不可以因為資料的內容而失敗。
        """
        return vault_payload(self.salt, self.fernet, self.data)

    def save(self):
        """把資料寫回資料檔。寫入「之前」先做每日備份（D-03），備份失敗不擋存檔。

        先完成加密再動檔案，所以加密失敗時磁碟上的東西完全不變。
        每日備份失敗的原因記在 self.backup_error，下次存檔會再試一次（D-25）。
        """
        ROOT.mkdir(parents=True, exist_ok=True)
        payload = self._payload()
        self.backup_error = None
        try:
            self.daily_backup()
        except OSError as exc:
            self.backup_error = exc
        write_bytes_atomic(VAULT, payload)

    def daily_backup(self):
        """每日備份：今天的 RO_YYYYMMDD.roenc 還不存在而且資料檔已存在時，把目前的資料檔複製過去。

        在寫入新內容之前呼叫，所以備份裡是「今天第一次修改之前」的資料。
        保留最近 14 份。有做備份回傳備份檔路徑，不需要做回傳 None。
        """
        if not VAULT.exists():
            return None
        dest = AUTO_BACKUPS / ('RO_' + now().strftime('%Y%m%d') + '.roenc')
        if dest.exists():
            return None
        AUTO_BACKUPS.mkdir(parents=True, exist_ok=True)
        copy_file_atomic(VAULT, dest)
        prune_files(sorted(AUTO_BACKUPS.glob('RO_????????.roenc')), self.DAILY_KEEP)
        return dest

    def backup_before(self, tag):
        """操作前備份：把目前的資料檔複製成 auto_backups/pre_YYYYMMDD_HHMMSS_<tag>.roenc。

        保留最近 10 份；資料檔不存在時不做事並回傳 None。同一秒內同標籤再備份一次時，
        檔名後面加上 _2、_3…，不會蓋掉前一份。回傳備份檔的路徑。
        """
        if not VAULT.exists():
            return None
        AUTO_BACKUPS.mkdir(parents=True, exist_ok=True)
        stem = 'pre_' + now().strftime('%Y%m%d_%H%M%S') + '_' + safe_tag(tag)
        dest = AUTO_BACKUPS / (stem + '.roenc')
        number = 1
        while dest.exists():
            number += 1
            dest = AUTO_BACKUPS / (stem + '_' + str(number) + '.roenc')
        copy_file_atomic(VAULT, dest)
        prune_files(sorted(AUTO_BACKUPS.glob('pre_*.roenc'), key=pre_backup_order), self.PRE_KEEP)
        return dest

    def dump_to(self, path):
        """把記憶體中的資料加密後另存到指定路徑（存檔失敗時的緊急出口），回傳 (放進幾張圖片, 有問題的圖片)。

        路徑是 .zip 時寫成備份壓縮檔（資料檔加上用到的圖片，見 write_backup_zip）；
        其他副檔名只寫資料檔本身（回傳 (0, [])）。兩種都是主密碼相同，可以用「還原備份」讀回來。
        """
        path = Path(path)
        if path.suffix.lower() == '.zip':
            return write_backup_zip(path, self._payload(), picture_names_in(self.data))
        write_bytes_atomic(path, self._payload())
        return 0, []

    def export_backup(self, path):
        """「備份資料」的檔案工作：把磁碟上的資料檔與它用到的圖片寫成備份壓縮檔，回傳 (圖片張數, 有問題的圖片)。

        呼叫前要先存檔成功，資料檔與記憶體中的資料才會一致。
        """
        return write_backup_zip(path, VAULT.read_bytes(), picture_names_in(self.data))

    # ----------------------------------------------------------------- 圖片搬出資料檔（v2.9）

    def keep_upgrade_backup(self):
        """轉換之前，把目前的資料檔完整複製一份到 data/升級前備份，回傳那份備份的路徑。

        這個資料夾不在 auto_backups 裡，「保留 14 份／10 份」的規則不會刪到它。
        轉換中斷後再試時，內容一模一樣的備份已經在了就直接沿用，不會再多佔一份空間。
        複製完會核對內容，對不上就丟 OSError（這時還沒有轉換任何東西）。
        """
        folder = upgrade_backup_dir()
        folder.mkdir(parents=True, exist_ok=True)
        size = VAULT.stat().st_size
        digest = sha256_of_file(VAULT)
        for existing in sorted(folder.glob('*.roenc')):
            try:
                if existing.stat().st_size == size and sha256_of_file(existing) == digest:
                    self._write_picture_index(existing)
                    return existing
            except OSError:
                continue
        stem = 'vault_升級前_' + now().strftime('%Y%m%d_%H%M%S')
        dest = folder / (stem + '.roenc')
        number = 1
        while dest.exists():
            number += 1
            dest = folder / (stem + '_' + str(number) + '.roenc')
        copy_file_atomic(VAULT, dest)
        if sha256_of_file(dest) != digest:
            remove_quietly(dest)
            raise OSError(errno.EIO, '升級前備份寫入後核對不符', str(dest))
        self._write_picture_index(dest)
        return dest

    def _write_picture_index(self, backup):
        """在升級前備份旁邊記一份「這份備份用到哪些圖片檔」（檔名.pictures.json，只有圖片檔名，不機密）。

        升級前備份永遠留著，每天清理圖片時如果都要解開它（可能幾十 MB）會拖慢開啟；有這份清單就不用解。
        寫不進去也沒關係（清理時會改成直接解開備份來看），所以不丟錯。
        """
        try:
            index = {'size': Path(backup).stat().st_size, 'pictures': sorted(picture_names_in(self.data))}
            write_bytes_atomic(picture_index_path(backup), json.dumps(index).encode('utf-8'))
        except (OSError, TypeError, ValueError):
            pass

    def upgrade_pictures(self, progress=None):
        """第一次用 v2.9 開啟舊資料時，把存在資料檔裡的圖片搬到 data/images。不需要轉換時回傳 None。

        順序（每一步都可以被中斷而不弄壞原檔）：
        1. 把目前的資料檔完整複製到 data/升級前備份（keep_upgrade_backup）。
        2. 把每張圖照原樣寫成圖片檔並核對（convert_legacy_pictures）；這時資料檔完全沒動。
        3. 用一般的存檔（先做每日備份、暫存檔改名取代）把資料檔換成新格式。
        任何一步失敗都丟出錯誤，記憶體中的資料與磁碟上的資料檔維持原本的舊格式，下次開啟會再試一次。
        成功時回傳 {'pictures': 搬了幾張, 'backup': 升級前備份的路徑}。
        """
        if not legacy_picture_count(self.data):
            return None
        backup = self.keep_upgrade_backup() if VAULT.exists() else None
        converted, count = convert_legacy_pictures(self.data, progress)
        original = self.data
        self.data = converted
        try:
            self.save()
        except BaseException:
            self.data = original
            raise
        return {'pictures': count, 'backup': backup}

    def clean_unused_pictures(self):
        """刪掉 data/images 裡「目前的資料與所有自動備份都沒用到」的圖片，回傳刪了幾個。

        刪筆記或換照片的當下不刪檔：每日備份與操作前備份裡的舊資料還指著那些圖，還原之後要看得到。
        要讀的檔案：資料檔、auto_backups 裡的每一份、升級前備份。只要有一份自動備份或資料檔讀不出來
        （例如換過主密碼之前做的備份，用現在的金鑰解不開），就無法確定哪些圖還有人用，一張都不刪，回傳 None。
        升級前備份是舊格式（圖片在檔案裡面），解不開時略過即可；它旁邊有圖片清單（.pictures.json）時直接看清單，不用解開。
        這一次執行期間才存進來的圖片（例如還沒按儲存的筆記裡的新圖）絕不刪。
        另外會清掉中斷時留下的暫存檔（*.tmp）。
        """
        folder = images_dir()
        if not folder.is_dir():
            return 0
        used = set(picture_names_in(self.data)) | _FRESH_PICTURES
        required = ([VAULT] if VAULT.exists() else []) + auto_backup_files()
        optional = []
        try:
            optional = sorted(upgrade_backup_dir().glob('*.roenc'))
        except OSError:
            optional = []
        for path in required + optional:
            names = read_picture_index(path) if path in optional else None
            if names is None:
                names = self._picture_names_in_file(path)
            if names is None:
                if path in optional:
                    continue
                return None
            used |= names
        removed = 0
        for entry in list(folder.iterdir()):
            name = entry.name
            if not entry.is_file():
                continue
            if name.endswith('.tmp') or (is_image_name(name) and name not in used):
                try:
                    entry.unlink()
                    removed += 1
                except OSError:
                    pass
        return removed

    def _picture_names_in_file(self, path):
        """讀一個資料檔或備份檔，回傳它用到的圖片檔名（set）；用目前的金鑰解不開或讀不到時回傳 None。

        只用記憶體裡已經有的金鑰（同一個 salt），不重新計算（不需要主密碼，也很快）。
        """
        try:
            salt, ciphertext = parse_vault_bytes(Path(path).read_bytes())
            if salt != self.salt:
                return None
            plaintext = self.fernet.decrypt(ciphertext.encode('ascii', errors='replace'))
            return picture_names_in(decode_vault_data(plaintext))
        except (OSError, VaultFormatError, InvalidToken):
            return None

    def verify_password(self, password):
        """檢查 password 能不能解開磁碟上的資料檔；格式不對丟 VaultFormatError，讀不到檔案丟 OSError。"""
        try:
            decrypt_vault_bytes(VAULT.read_bytes(), password)
        except InvalidToken:
            return False
        return True

    def change_password(self, old_password, new_password):
        """變更主密碼的檔案工作：用舊密碼解開磁碟上的資料，換新密碼加密後取代資料檔。

        舊密碼不對回傳 False（什麼都不改）。寫入失敗時丟出錯誤，資料檔與金鑰都維持原狀。
        寫入之前同樣先做每日備份（備份是用舊密碼加密的）。
        """
        try:
            _salt, _fernet, plaintext = decrypt_vault_bytes(VAULT.read_bytes(), old_password)
        except InvalidToken:
            return False
        salt = secrets.token_bytes(16)
        fernet = derive(new_password, salt)
        payload = {
            'version': 1,
            'salt': base64.b64encode(salt).decode(),
            'ciphertext': fernet.encrypt(plaintext).decode(),
        }
        try:
            self.daily_backup()
        except OSError as exc:
            self.backup_error = exc
        write_bytes_atomic(VAULT, json.dumps(payload).encode('utf-8'))
        self.salt = salt
        self.fernet = fernet
        return True

    def install_backup(self, ticket):
        """還原的第二階段：把通過驗證的備份寫成資料檔（暫存檔 → 改名取代），再換成使用中的資料。

        寫入之前和存檔、變更主密碼一樣先做每日備份（D-03）：還原如果是當天第一次寫入，
        RO_今天.roenc 裡就是「被換掉之前」的資料（用還原前的主密碼加密），
        不會因為操作前備份只留最近 10 份而被擠掉。今天的每日備份已經存在時不會覆蓋它。
        每日備份失敗不擋還原，原因記在 self.backup_error（沒有失敗時是 None）。
        改名取代之前失敗：丟出原本的錯誤，資料檔與記憶體中的資料都沒有變。
        改名取代之後才出錯：丟 RestoreIncomplete，讓畫面如實說明「檔案已經換了」。

        圖片（v2.9）：備份壓縮檔裡的圖片先放進 data/images（ticket.install_pictures）；
        備份是舊格式（圖片存在資料檔裡）時，先把圖片搬成圖片檔，寫進資料檔的是轉換後的新格式
        （用備份本身的 salt 與金鑰加密，主密碼仍是備份的主密碼）。這些都在資料檔被換掉之前完成。
        """
        ROOT.mkdir(parents=True, exist_ok=True)
        self.backup_error = None
        ticket.install_pictures()
        data = ticket.data
        raw = ticket.raw
        if legacy_picture_count(data):
            data, _count = convert_legacy_pictures(data)
            raw = vault_payload(ticket.salt, ticket.fernet, data)
        try:
            self.daily_backup()
        except OSError as exc:
            self.backup_error = exc
        write_bytes_atomic(VAULT, raw)
        try:
            self.salt, self.fernet, self.data = ticket.salt, ticket.fernet, data
            records.migrate(self.data)
        except Exception as exc:
            raise RestoreIncomplete('備份檔已經取代資料檔，但載入資料時發生錯誤。') from exc


# ---------------------------------------------------------------------------
# 防止重複開啟（D-02）
# ---------------------------------------------------------------------------

# 「已經被別人鎖住」時作業系統回報的錯誤代碼。
LOCK_BUSY_ERRNOS = (errno.EACCES, errno.EAGAIN, errno.EDEADLK)
# 程式執行期間一直握著的鎖（由 acquire_instance_lock 設定）。
_INSTANCE_LOCK = None


class InstanceLock:
    """握著 data/.lock 的檔案鎖。release() 之後（或程序結束時）其他執行個體才能取得。"""

    def __init__(self, fd, path):
        """記下已經上鎖的檔案代碼與鎖定檔路徑。"""
        self.fd = fd
        self.path = Path(path)

    def release(self):
        """解鎖並關閉鎖定檔；重複呼叫不會出錯。鎖定檔本身留著不刪。"""
        fd = self.fd
        if fd is None:
            return
        self.fd = None
        try:
            if msvcrt is not None:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        try:
            os.close(fd)
        except OSError:
            pass

    close = release


def try_instance_lock():
    """嘗試取得執行個體鎖：成功回傳 InstanceLock；已經被另一個執行個體鎖住回傳 None。

    用作業系統的檔案鎖（Windows 是 msvcrt.locking）鎖住 data/.lock 的第一個位元組；
    程序不論怎麼結束，鎖都會由作業系統自動釋放。其他問題（例如無法建立檔案）丟 OSError。
    """
    ROOT.mkdir(parents=True, exist_ok=True)
    path = lock_path()
    fd = os.open(str(path), os.O_RDWR | os.O_CREAT)
    try:
        if msvcrt is not None:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        os.close(fd)
        if exc.errno in LOCK_BUSY_ERRNOS:
            return None
        raise
    return InstanceLock(fd, path)


def acquire_instance_lock(root=None):
    """防止重複開啟（D-02）：取得鎖並握到程序結束，回傳 InstanceLock。

    已經有另一個執行個體時顯示訊息並結束程式（丟 SystemExit）。
    鎖定檔本身出問題（極少見）時只提醒這次無法防止重複開啟，回傳 None，程式照常啟動。
    """
    global _INSTANCE_LOCK
    options = {'parent': root} if root is not None else {}
    try:
        lock = try_instance_lock()
    except OSError as exc:
        messagebox.showwarning(
            '無法防止重複開啟',
            '無法建立鎖定檔：\n' + str(lock_path()) + '\n（' + str(exc) + '）\n\n'
            '這次啟動沒辦法防止重複開啟。請不要同時開兩個視窗，否則後存檔的會蓋掉另一個的修改。',
            **options)
        return None
    if lock is None:
        messagebox.showwarning(
            '已經在執行中',
            APP + ' 已經開著了。\n\n'
            '同一份資料同時開兩個視窗時，後存檔的會把另一個的修改整份蓋掉，所以一次只能開一個。\n'
            '請切換到已經開啟的視窗；找不到的話，請從工作管理員結束舊的程式後再試。',
            **options)
        if root is not None:
            try:
                root.destroy()
            except tk.TclError:
                pass
        raise SystemExit(0)
    _INSTANCE_LOCK = lock
    return lock


# ---------------------------------------------------------------------------
# 錯誤回報（D-01）：寫進 data/error.log 並顯示「操作失敗」
# ---------------------------------------------------------------------------

# 記錄檔大小上限（位元組）；超過時丟掉最舊的記錄。
ERROR_LOG_LIMIT = 200_000
# 每一筆記錄開頭的標記。
ERROR_ENTRY_MARK = '==== '
# 這些錯誤的訊息只會出現型別與屬性名稱，不會帶出資料內容，可以原樣寫進記錄檔。
SAFE_MESSAGE_TYPES = (AttributeError, IndexError, NameError, TypeError, ZeroDivisionError,
                      RecursionError, NotImplementedError, ImportError, MemoryError)
# 單一錯誤最多記錄幾層呼叫（太深時只留頭尾）。
ERROR_FRAME_HEAD = 20
ERROR_FRAME_TAIL = 30
# 短於這個長度的字串不拿來遮蔽（太短會把記錄檔遮得亂七八糟）。
REDACT_MIN_LENGTH = 4


def safe_error_text(exc):
    """回傳可以安全寫進記錄檔的錯誤說明：絕不包含資料內容。

    - 作業系統錯誤（OSError）：只寫錯誤代碼、系統說明與檔案路徑。
    - 訊息裡只有型別／屬性名稱的錯誤（SAFE_MESSAGE_TYPES）：寫出訊息（最多 300 字）。
    - 其他錯誤（ValueError、KeyError、TclError…）的訊息可能夾帶資料，一律不寫。
    """
    if isinstance(exc, OSError):
        parts = []
        if exc.errno is not None:
            parts.append('errno ' + str(exc.errno))
        if getattr(exc, 'winerror', None):
            parts.append('winerror ' + str(exc.winerror))
        if exc.strerror:
            parts.append(str(exc.strerror))
        if exc.filename:
            parts.append('檔案 ' + str(exc.filename))
        return '；'.join(parts) or '（沒有說明）'
    if isinstance(exc, SAFE_MESSAGE_TYPES):
        return str(exc)[:300]
    return '（這類錯誤的訊息可能含有資料內容，所以不記錄）'


def _error_chain(exc):
    """把一個例外與它的前因（__cause__／__context__）排成清單，最早發生的排最前面，最多 5 個。"""
    chain = []
    current = exc
    while current is not None and len(chain) < 5:
        if any(current is seen for seen in chain):
            break
        chain.append(current)
        following = current.__cause__
        if following is None and not current.__suppress_context__:
            following = current.__context__
        current = following
    chain.reverse()
    return chain


def _frame_lines(exc):
    """把一個例外的呼叫堆疊轉成文字行：只有檔名、行號、函式名稱與那一行程式碼，不含任何變數的值。"""
    frames = list(traceback.extract_tb(exc.__traceback__))
    skipped = 0
    if len(frames) > ERROR_FRAME_HEAD + ERROR_FRAME_TAIL:
        skipped = len(frames) - ERROR_FRAME_HEAD - ERROR_FRAME_TAIL
        frames = frames[:ERROR_FRAME_HEAD] + [None] + frames[-ERROR_FRAME_TAIL:]
    lines = []
    for frame in frames:
        if frame is None:
            lines.append('  …（中間省略 ' + str(skipped) + ' 層）…')
            continue
        lines.append('  檔案 "' + str(frame.filename) + '"，第 ' + str(frame.lineno)
                     + ' 行，函式 ' + str(frame.name))
        if frame.line:
            lines.append('    ' + frame.line.strip())
    return lines


def format_error_entry(exc, when=None):
    """把一個例外整理成記錄檔的一筆文字：時間、版本、呼叫堆疊、錯誤類型與安全的說明。"""
    when = when or now()
    lines = [ERROR_ENTRY_MARK + when.strftime('%Y-%m-%d %H:%M:%S') + '  ' + APP + ' ' + VERSION + ' ====']
    for position, item in enumerate(_error_chain(exc)):
        if position:
            lines.append('（處理上面的錯誤時又發生：）')
        lines.extend(_frame_lines(item))
        kind = type(item)
        lines.append(kind.__module__ + '.' + kind.__qualname__ + '：' + safe_error_text(item))
    return '\n'.join(lines) + '\n\n'


def redact(text, sensitive):
    """把 text 裡出現的敏感字串（例如遊戲密碼）換成 ***；sensitive 是字串清單，太短的不處理。"""
    words = {str(word) for word in (sensitive or ()) if word and len(str(word)) >= REDACT_MIN_LENGTH}
    for word in sorted(words, key=len, reverse=True):
        text = text.replace(word, '***')
    return text


def trim_error_log(data):
    """記錄檔超過上限時只留後半段，並從一筆完整記錄的開頭切起；回傳整理後的位元組。"""
    keep = data[-(ERROR_LOG_LIMIT // 2):]
    mark = ('\n' + ERROR_ENTRY_MARK).encode('utf-8')
    cut = keep.find(mark)
    if cut >= 0:
        keep = keep[cut + 1:]
    text = keep.decode('utf-8', errors='ignore')
    return ('（較舊的記錄已自動刪除）\n' + text).encode('utf-8')


def append_error_log(text):
    """把一筆記錄附加到 data/error.log；總長度超過約 200 KB 時丟掉最舊的。寫不進去回傳 False，不丟錯。"""
    path = error_log_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            size = path.stat().st_size
        except OSError:
            size = 0
        added = text.encode('utf-8', errors='replace')
        if size + len(added) <= ERROR_LOG_LIMIT:
            with open(path, 'ab') as fp:
                fp.write(added)
            return True
        try:
            old = path.read_bytes()
        except OSError:
            old = b''
        path.write_bytes(trim_error_log(old + added))
        return True
    except OSError:
        return False


def log_exception(exc, sensitive=None):
    """把例外寫進錯誤記錄檔；不寫主密碼、遊戲密碼或解密後的資料，自己也絕不丟出錯誤。

    sensitive 是額外要遮掉的字串清單（例如目前所有帳號的登入帳號與密碼）。回傳是否寫入成功。
    """
    try:
        return append_error_log(redact(format_error_entry(exc), sensitive))
    except Exception:
        return False


class ErrorReporter:
    """接手 Tkinter 回呼（按鈕、雙擊、快捷鍵）裡的錯誤：寫記錄檔，再顯示「操作失敗」（D-01）。"""

    def __init__(self, root):
        """root 是主視窗；sensitive 可以設成一個函式，回傳寫記錄前要遮掉的字串清單。"""
        self.root = root
        self.sensitive = None
        self.showing = False

    def _sensitive_words(self):
        """取得要遮掉的字串清單；取不到（例如資料還沒解鎖）就當成沒有。"""
        if self.sensitive is None:
            return []
        try:
            return list(self.sensitive())
        except Exception:
            return []

    def __call__(self, exc_type, exc_value, exc_tb):
        """Tkinter 回報錯誤時呼叫：寫記錄檔並顯示訊息。已經有一個訊息開著時只寫記錄，不再疊視窗。"""
        if exc_value is None:
            exc_value = exc_type()
        if exc_value.__traceback__ is None and exc_tb is not None:
            exc_value = exc_value.with_traceback(exc_tb)
        logged = log_exception(exc_value, self._sensitive_words())
        if self.showing:
            return
        self.showing = True
        try:
            lines = ['剛才的操作發生錯誤，可能沒有完成。', '', '錯誤類型：' + type(exc_value).__name__]
            if logged:
                lines.append('詳細記錄已寫入：')
                lines.append(str(error_log_path()))
                lines.append('（記錄檔不含密碼與資料內容，回報問題時可以附上。）')
            else:
                lines.append('（錯誤記錄檔無法寫入。）')
            messagebox.showerror('操作失敗', '\n'.join(lines), parent=self.root)
        except Exception:
            pass
        finally:
            self.showing = False


def install_error_reporting(root):
    """接手 Tkinter 的錯誤回報（覆寫 root.report_callback_exception），回傳 ErrorReporter。

    之後按鈕、雙擊、快捷鍵裡發生的錯誤不再無聲無息：會附加到 data/error.log 並顯示「操作失敗」。
    """
    reporter = ErrorReporter(root)
    root.report_callback_exception = reporter
    return reporter


# ---------------------------------------------------------------------------
# 表單小工具
# ---------------------------------------------------------------------------

class FormDialog:
    """幾個文字欄位加上「取消／儲存」的小表單。

    validate 是選用的檢查函式：收到欄位內容（dict），回傳錯誤訊息或 None。
    檢查沒過時把原因顯示在表單裡，表單不關閉、內容不會不見（D-17）。
    show=False 只給自動化測試用：視窗建立後立刻隱藏，也不搶鍵盤焦點。
    choices 是選用的 {鍵: [選項, ...]}：有列出的欄位改用下拉選單，可以選既有的選項，也可以直接輸入新的。
    """

    def __init__(self, parent, title, fields, initial=None, secret_fields=(), validate=None, show=True,
                 choices=None):
        """建立表單視窗。fields 是 [(鍵, 標籤), ...]；secret_fields 裡的欄位用圓點遮住；choices 見類別說明。"""
        choices = choices or {}
        self.validate = validate
        self.result = None
        self.entries = {}
        initial = initial or {}
        self.win = tk.Toplevel(parent)
        # 先隱藏，內容建好、放到主視窗正中央之後才顯示（v2.9），不會先在螢幕左上角閃一下。
        self.win.withdraw()
        self.win.title(title)
        self.win.resizable(False, False)
        if show:
            self.win.transient(parent)
        for row, (key, label) in enumerate(fields):
            ttk.Label(self.win, text=label).grid(row=row, column=0, sticky='w', padx=12, pady=7)
            if key in choices:
                # 下拉選單（可輸入）：寬度比文字欄少 3 個字，留位置給右邊的箭頭，兩種欄位才會一樣寬。
                entry = ttk.Combobox(self.win, width=39, values=[str(item) for item in choices[key]])
            else:
                entry = ttk.Entry(self.win, width=42, show='●' if key in secret_fields else '')
            entry.insert(0, str(initial.get(key, '')))
            entry.grid(row=row, column=1, padx=12, pady=7)
            self.entries[key] = entry
        self.error = tk.StringVar(master=self.win)
        self.error_row = len(fields)
        self.error_label = ttk.Label(self.win, textvariable=self.error, foreground='#b03a4a',
                                     wraplength=430, justify='left')
        ttk.Button(self.win, text='取消', command=self.cancel).grid(row=len(fields) + 1, column=0, pady=12)
        ttk.Button(self.win, text='儲存', command=self.submit).grid(row=len(fields) + 1, column=1, pady=12)
        self.win.bind('<Return>', lambda event: self.submit())
        self.win.bind('<Escape>', lambda event: self.cancel())
        if show:
            show_window(self.win, parent)
        if show and self.entries:
            next(iter(self.entries.values())).focus_set()

    def values(self):
        """回傳目前各欄位的內容（去掉前後空白，也去掉被刪到一半的表情符號留下的壞字）。"""
        return {key: clean_text(entry.get()).strip() for key, entry in self.entries.items()}

    def show_error(self, message):
        """把錯誤訊息顯示在表單裡（按鈕上方）。"""
        self.error.set(message)
        self.error_label.grid(row=self.error_row, column=0, columnspan=2, sticky='w', padx=12, pady=(2, 0))

    def submit(self):
        """按下「儲存」：檢查沒過就顯示原因並留在表單（回傳 False）；通過就記下結果並關閉（回傳 True）。"""
        values = self.values()
        message = self.validate(values) if self.validate else None
        if message:
            self.show_error(message)
            return False
        self.result = values
        self.win.destroy()
        return True

    def cancel(self):
        """按下「取消」或 Esc：不留結果，直接關閉。"""
        self.win.destroy()


def dialog(parent, title, fields, initial=None, secret_fields=(), validate=None, choices=None):
    """開啟表單並等使用者按下儲存或取消；回傳欄位內容（dict），取消時回傳 None。

    choices 是選用的 {鍵: [選項, ...]}，有列出的欄位會變成下拉選單（見 FormDialog）。
    """
    form = FormDialog(parent, title, fields, initial, secret_fields, validate, choices=choices)
    parent.wait_window(form.win)
    return form.result


# 職業階段與名稱可獨立維護，並保留舊資料的原始 job 字串。
JOB_GROUPS = {
    '初心者': ['初心者', '超級初心者', '進階初心者', '超級初學者'],
    '一轉': ['劍士','魔法師','弓箭手','服事','商人','盜賊'],
    '二轉': ['騎士','十字軍','巫師','賢者','獵人','吟遊詩人','舞孃','祭司','武道家','鐵匠','鍊金術師','刺客','流氓'],
    '進階二轉': ['騎士領主','聖殿十字軍','超魔導師','智者','神射手','搞笑藝人','冷豔舞姬','神官','武術宗師','神工匠','創造者','十字刺客','神行太保'],
    '三轉': ['盧恩騎士','皇家禁衛隊','咒術士','妖術師','遊俠','宮廷樂師','浪姬舞者','大主教','修羅','機械工匠','基因學者','十字斬首者','魅影追蹤者'],
    '四轉': ['龍騎士','帝國聖衛軍','禁咒魔導士','元素支配者','風鷹狩獵者','天籟頌者','樂之舞靈','樞機主教','聖裁者','機甲神匠','生命締造者','深淵追跡者','暗影十字'],
    '擴充': ['跆拳少年','跆拳少女','拳聖','悟靈士','神槍手','忍者','反叛者','影狼','朧','召喚師','喵族'],
    '擴充進階': ['星帝','獵靈士','夜行使者','日影忍者','月影忍者','流浪忍者','疾風忍者','天帝','契靈士','魂靈師','德魯伊','卡諾斯','阿利提亞'],
    '自訂': []
}

# 只針對確定依性別區分名稱的職業過濾；其餘職業男女均可選。
GENDER_JOBS = {
    '男性': {'跆拳少女','舞孃','冷豔舞姬','浪姬舞者','樂之舞靈','朧'},
    '女性': {'跆拳少年','吟遊詩人','搞笑藝人','宮廷樂師','天籟頌者','影狼'},
}

# 「自訂」階段可以自由輸入職業名稱；新增角色時預設停在第一個階段（有現成職業可選）。
CUSTOM_JOB_GROUP = '自訂'
DEFAULT_JOB_GROUP = '初心者'


def jobs_for(group, gender):
    """回傳某個職業階段在指定性別下可以選的職業名稱清單。"""
    jobs = JOB_GROUPS.get(group, [])
    return [j for j in jobs if j not in GENDER_JOBS.get(gender, set())]


def infer_job_group(job, saved_group=''):
    """推算職業階段：有存過就用存的，否則看職業名稱屬於哪個階段，都不是就當成「自訂」。"""
    if saved_group in JOB_GROUPS:
        return saved_group
    for group, jobs in JOB_GROUPS.items():
        if job in jobs:
            return group
    return CUSTOM_JOB_GROUP


def initial_job_selection(old):
    """回傳角色表單一開始的（職業階段, 職業名稱）。

    新增角色（沒有職業也沒有存過階段）時，預設階段是「初心者」並帶出第一個職業，
    下拉選單不會是空的（D-18）。既有角色照原本的資料顯示。
    """
    job = str(old.get('job') or '')
    saved_group = old.get('job_group', '')
    if not job and saved_group not in JOB_GROUPS:
        group = DEFAULT_JOB_GROUP
    else:
        group = infer_job_group(job, saved_group)
    if not job and group != CUSTOM_JOB_GROUP:
        choices = jobs_for(group, old.get('gender', '未指定'))
        job = choices[0] if choices else ''
    return group, job


def job_choices(group, gender, job, previous_group='', custom=''):
    """切換性別或職業階段後，算出職業欄應該長什麼樣子（D-18）。

    回傳 (下拉選項, 可否自由輸入, 職業名稱, 要記住的自訂職業)。
    - 停在「自訂」時不論怎麼切換性別，輸入的職業都不會被清空。
    - 從「自訂」換到其他階段時記住原本輸入的自訂職業；再換回「自訂」時放回來。
    - 其他階段：原本的職業還在清單裡就保留，否則換成清單的第一個。
    """
    job = (job or '').strip()
    if previous_group == CUSTOM_JOB_GROUP:
        custom = job
    if group == CUSTOM_JOB_GROUP:
        if previous_group != CUSTOM_JOB_GROUP:
            job = custom
        return [], True, job, custom
    choices = jobs_for(group, gender)
    if job not in choices:
        job = choices[0] if choices else ''
    return choices, False, job, custom


# ---------------------------------------------------------------------------
# 筆記與表格清單（遊戲筆記頁）的篩選規則
# ---------------------------------------------------------------------------

LIBRARY_LABELS = {'notes': '筆記', 'tables': '表格'}
ALL_CATEGORIES = '全部'
ALL_SCOPE = '全部資料'
# v3.0：使用者在「管理分類」排好的分類順序，存在資料的這個鍵：{'notes': [...], 'tables': [...]}。
# 舊版程式不認得這個鍵，會原樣保留；沒有排過的分類照筆畫排在後面，「未分類」固定最後。
CATEGORY_ORDER_KEY = 'category_order'
UNCATEGORIZED = '未分類'


def library_item_parts(key, item):
    """回傳一篇筆記或一張表格在清單上用的（分類, 名稱, 內容文字）。key 是 'notes' 或 'tables'。"""
    category = str(item.get('category', '未分類') or '未分類')
    if key == 'notes':
        name = item.get('title', '')
        body = item.get('body', '')
        if item.get('blocks'):
            body = ' '.join(str(block.get('text', '')) for block in item['blocks']
                            if isinstance(block, dict) and block.get('type') == 'text')
    else:
        name = item.get('name', '')
        body = '、'.join(str(column) for column in item.get('columns', []))
    return category, str(name or ''), str(body or '')


def library_item_matches(key, item, category, query):
    """判斷一篇筆記或一張表格符不符合目前的分類與搜尋文字（query 要先轉小寫並去掉前後空白）。"""
    item_category, name, body = library_item_parts(key, item)
    if category != ALL_CATEGORIES and item_category != category:
        return False
    return query in (item_category + ' ' + name + ' ' + body).casefold()


def export_table_csv(table, path):
    """把表格匯出成 CSV 檔（UTF-8 加 BOM，Excel 才認得中文）；寫不進去丟 OSError。

    儲存格裡萬一有落單的代理字元，匯出時換成替代字元（U+FFFD）：不會因為編碼失敗而留下 0 位元組的檔案。
    """
    text = table_ops.clean_text(table_ops.to_csv_text(table), REPLACEMENT_CHAR)
    with open(path, 'w', encoding='utf-8-sig', newline='') as fp:
        fp.write(text)


# ---------------------------------------------------------------------------
# 清單排序與畫面設定（v2.9）
# ---------------------------------------------------------------------------
#
# 點清單的欄位標題就照那一欄排序，再點一次反過來。排序只改「畫面上的順序」，資料本身的順序不動
# （冒險總覽的角色卡片仍然照資料的順序，用卡片上的 ◀ ▶ 調整）。最後一次的排序方式記在 data/settings.json，
# 下次開啟還是那樣。清單每一列的代號仍然是資料的位置，所以排序之後修改、刪除、多選都作用在正確的那一筆。

# 每張可以排序的清單：記在設定檔裡的名稱 → 沒有設定過時的預設排序 (欄位標題, 是否反向)；None 表示照資料的順序。
SORT_DEFAULTS = {'accounts': None, 'characters': ('所屬帳號', False), 'routes': None, 'library': None}
# 排序結果相同時，再用哪一欄分先後（沒有列出的清單照資料的順序）。
SORT_TIEBREAK = {'characters': '角色名稱'}
SORT_UP = ' ▲'
SORT_DOWN = ' ▼'


def load_settings():
    """讀取 data/settings.json，回傳 dict；檔案不存在、讀不到或內容不對時回傳空的 dict（不丟錯）。"""
    try:
        value = json.loads(settings_path().read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def save_settings(settings):
    """把畫面設定寫進 data/settings.json（暫存檔改名取代）。成功回傳 True；寫不進去時回傳 False，不丟錯。"""
    try:
        ROOT.mkdir(parents=True, exist_ok=True)
        text = json.dumps(settings, ensure_ascii=False, indent=1)
        write_bytes_atomic(settings_path(), text.encode('utf-8'))
        return True
    except (OSError, TypeError, ValueError):
        return False


def sort_state_from(settings):
    """從設定裡取出各清單的排序方式 {清單名稱: (欄位標題, 是否反向) 或 None}，沒有設定的用 SORT_DEFAULTS。"""
    state = dict(SORT_DEFAULTS)
    saved = settings.get('sort') if isinstance(settings, dict) else None
    if isinstance(saved, dict):
        for key in SORT_DEFAULTS:
            value = saved.get(key)
            if (isinstance(value, (list, tuple)) and len(value) == 2 and isinstance(value[0], str)
                    and isinstance(value[1], bool)):
                state[key] = (value[0], value[1])
    return state


# 文字排序用的 Windows 排序鍵快取：{文字: 排序鍵}（清單每次重新整理都會排序，同樣的字不必重算）。
_COLLATION_CACHE = {}
# Windows 的排序選項：產生排序鍵、不分大小寫、不分全半形、文字裡的數字照大小（道具2 排在 道具10 前面）。
_LCMAP_SORTKEY = 0x400
_NORM_IGNORECASE = 0x1
_NORM_IGNOREWIDTH = 0x20000
_SORT_DIGITSASNUMBERS = 0x8


def windows_sort_key(text):
    """用 Windows 的繁體中文（台灣）排序規則算出排序鍵（位元組）；算不出來（不是 Windows 等）時回傳 None。

    繁體中文照筆畫排（和檔案總管排檔名的順序相同），英文不分大小寫，文字裡的數字照大小。
    """
    if sys.platform != 'win32':
        return None
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        flags = _LCMAP_SORTKEY | _NORM_IGNORECASE | _NORM_IGNOREWIDTH | _SORT_DIGITSASNUMBERS
        size = kernel32.LCMapStringEx('zh-TW', flags, text, len(text), None, 0, None, None, 0)
        if size <= 0:
            return None
        buffer = ctypes.create_string_buffer(size)
        written = kernel32.LCMapStringEx('zh-TW', flags, text, len(text), buffer, size, None, None, 0)
        if written <= 0:
            return None
        return buffer.raw[:written]
    except Exception:
        return None


def collation_key(text):
    """文字排序用的鍵（位元組）：Windows 上照繁體中文的筆畫順序；不行的話退回「不分大小寫的字碼順序」。"""
    if text not in _COLLATION_CACHE:
        if len(_COLLATION_CACHE) > 20000:
            _COLLATION_CACHE.clear()
        key = windows_sort_key(text)
        _COLLATION_CACHE[text] = key if key is not None else text.casefold().encode('utf-8')
    return _COLLATION_CACHE[text]


def ordered_categories(names, order):
    """把分類名稱照使用者排的順序排好（v3.0），回傳新的清單（最後一個一定是「未分類」）。

    names 是目前存在的分類名稱（可重複、可以含「未分類」）；order 是記住的順序，
    裡面已經不存在、重複或格式不對的值會略過。order 裡沒有的分類照筆畫排在後面。
    """
    existing = {name for name in names if isinstance(name, str) and name}
    existing.discard(UNCATEGORIZED)
    result = []
    for name in order if isinstance(order, list) else []:
        if isinstance(name, str) and name in existing and name not in result:
            result.append(name)
    result += sorted((name for name in existing if name not in result), key=collation_key)
    return result + [UNCATEGORIZED]


def sort_value(value):
    """把清單上的一格整理成排序用的值：空白回傳 None；數字（例如等級）照大小；其他照文字。

    數字排在文字前面，所以同一欄混著數字與文字時也排得出來，不會出錯。
    文字照 Windows 繁體中文的排序（筆畫順序、不分大小寫、文字裡的數字照大小，見 collation_key）。
    """
    text = str('' if value is None else value).strip()
    if not text or text == '—':
        return None
    try:
        number = float(text.replace(',', ''))
    except ValueError:
        number = None
    if number is not None and number == number and number not in (float('inf'), float('-inf')):
        return (0, number, b'')
    return (1, 0.0, collation_key(text))


def sort_rows(rows, position, descending=False, tiebreak=None):
    """把清單的列 [(代號, 顯示值, 資料物件), ...] 照第 position 欄排序，回傳新的清單（原清單不動）。

    descending 為 True 時由大到小。空白的格子不論哪個方向都排在最後。
    值相同時：有給 tiebreak（另一欄的位置）就再照那一欄由小到大，否則維持原本的先後（資料的順序）。
    """
    def cell(row, column):
        """取出一列的第 column 欄並整理成排序用的值。"""
        values = row[1]
        return sort_value(values[column] if column < len(values) else '')

    filled = [row for row in rows if cell(row, position) is not None]
    blank = [row for row in rows if cell(row, position) is None]
    if tiebreak is not None:
        filled.sort(key=lambda row: cell(row, tiebreak) or (2, 0.0, b''))
        blank.sort(key=lambda row: cell(row, tiebreak) or (2, 0.0, b''))
    # Python 的反向排序也會保留「值相同時原本的先後」，所以值相同的幾列不論哪個方向都照 tiebreak 由小到大。
    filled.sort(key=lambda row: cell(row, position), reverse=descending)
    return filled + blank


def heading_text(column, state):
    """回傳欄位標題要顯示的文字：目前照這一欄排序時，後面加上 ▲（由小到大）或 ▼（由大到小）。"""
    if state and state[0] == column:
        return column + (SORT_DOWN if state[1] else SORT_UP)
    return column


# ---------------------------------------------------------------------------
# 筆記編輯區（D-19～D-22）
# ---------------------------------------------------------------------------

# NoteBody 請 Tk 在筆記的 Text 元件執行刪除指令（delete／replace）的前後各通知一次，用的是 Tcl 的
# 指令追蹤（trace add execution）：元件原本的行為完全不變，通知的處理就算出錯也不會影響刪除。
NOTE_WATCH_PROC = '::ro_notes_watch_text'
NOTE_WATCH_SCRIPT = '''
proc ::ro_notes_watch_text {before after command args} {
    set operation [lindex $command 1]
    if {$operation ne "delete" && $operation ne "replace"} {
        return
    }
    if {[lindex $args end] eq "enter"} {
        catch {uplevel #0 [linsert [lrange $command 1 end] 0 $before]}
    } else {
        catch {uplevel #0 [list $after]}
    }
}
'''


# 筆記編輯工具列的樣式按鈕：(樣式名稱, 按鈕上的文字（含快捷鍵）, 快捷鍵的綁定)。
# 一定要有 Ctrl+B 粗體；大小寫鍵都綁，大寫鎖定開著也按得到。
NOTE_STYLE_BUTTONS = (
    ('bold', '粗體 Ctrl+B', ('<Control-b>', '<Control-B>')),
    ('heading', '大標題 Ctrl+1', ('<Control-Key-1>',)),
    ('subheading', '小標題 Ctrl+2', ('<Control-Key-2>',)),
    ('rose', '玫瑰色 Ctrl+R', ('<Control-r>', '<Control-R>')),
)
# 筆記內文各種樣式的字級：小標題介於內文（BODY_SIZE）與大標題之間。
SUBHEADING_SIZE = 15
HEADING_SIZE = 18
# 閱讀與編輯筆記視窗開啟時的大小（螢幕放不下時自動縮小）。
NOTE_WINDOW_SIZE = (960, 720)


def configure_note_styles(text):
    """設定筆記內文（tk.Text）的四種文字樣式：粗體、大標題、小標題、玫瑰色。

    設定的先後就是重疊時的優先順序（後設定的優先）：同時有粗體與標題時，字級照標題。
    """
    text.tag_configure('bold', font=(UI_FONT, BODY_SIZE, 'bold'))
    text.tag_configure('subheading', font=(UI_FONT, SUBHEADING_SIZE, 'bold'), foreground='#9a6f7d')
    text.tag_configure('heading', font=(UI_FONT, HEADING_SIZE, 'bold'), foreground='#986777')
    text.tag_configure('rose', foreground='#b36e86')


class NoteBody:
    """筆記編輯區的資料邏輯：把區塊載入 Text 元件、插入新圖片、把畫面內容轉回區塊。

    這個類別不建立視窗，只操作傳進來的 tk.Text，所以可以用隱藏的主視窗測試。
    既有的圖片區塊從頭到尾都是「同一個 dict」：載入時只解碼來顯示預覽，不重新編碼（D-21），
    存檔時把原本的 dict 原樣放回去，所以沒改過的筆記存檔後圖片資料完全相同。

    【復原與圖片】Tk 內建的復原紀錄只認得文字，而且是照「位置」重播的：圖片的插入不在紀錄裡，
    刪掉含圖片的範圍再復原時圖片也不會回來，之後的復原還會因為位置錯開而刪到不相干的字。
    所以與圖片有關的兩種操作（插入新圖片、刪掉含圖片的範圍）改由這個類別自己負責：
    操作完成後清掉 Tk 的復原紀錄（位置才不會錯開），並記下怎麼把這一次操作還原。
    按 Ctrl+Z 時先讓 Tk 復原之後打的字；Tk 沒有東西可以復原了，才輪到這一筆（見 undo）。
    代價：只記最近一次與圖片有關的操作，在那之前打的字不能再用 Ctrl+Z 復原。
    """

    STYLE_TAGS = ('bold', 'heading', 'subheading', 'rose')
    # Tk 一般打字時用的程序（數字鍵盤的「-」也交給它，行為才會和一般按鍵一樣）。
    TEXT_INSERT_PROC = 'tk::TextInsert'
    # 大標題與小標題同一段文字只能有一種：套用其中一種時拿掉另一種。
    EXCLUSIVE_STYLES = {'heading': ('subheading',), 'subheading': ('heading',)}
    PREVIEW_BOX = (720, 420)
    # 記住「被刪掉的內容原本在哪裡」的標記，以及把內容放回去時用的暫時標記。
    RECORD_MARK = 'ro_note_removed_here'
    REPLAY_MARK = 'ro_note_replay'

    def __init__(self, text):
        """text 是筆記內容用的 tk.Text 元件。"""
        self.text = text
        # 嵌在文字裡的東西（圖片名稱或佔位標籤的路徑）→ 它代表的區塊 dict。
        self.kept = {}
        # 預覽圖的 PhotoImage 要留著參考，否則會被回收而變成空白。
        self.photos = {}
        self.counter = 0
        # 最近一次要由這個類別自己復原的操作（插入圖片，或刪掉含圖片的範圍）；沒有時是 None。
        self._record = None
        # 刪除指令執行前先記下的內容，執行後由 _after_removal 核對；沒有時是 None。
        self._pending = None
        # 程式自己正在放回或拿掉內容時為 True（這時的刪除不必再記）。
        self._replaying = False
        # 讓元件留著這個物件：預覽圖要跟著元件活著。唯讀的閱讀視窗沒有任何按鈕參考 NoteBody，
        # 少了這一行，視窗一開好圖片就會被回收、變成空白。
        text.note_body = self
        self._watch_removals()
        # 這個元件的「復原」一律走 NoteBody.undo：Ctrl+Z（<<Undo>>）與 text.edit_undo() 都一樣。
        text.edit_undo = self.undo
        text.bind('<<Undo>>', self.on_undo_key)
        # 數字鍵盤的「-」（v2.9）：使用者回報用微軟新注音時只有筆記內文打不出來，原因還沒找到，
        # 所以在這裡明確處理這個鍵，直接插入半形的「-」。
        text.bind('<KP_Subtract>', self.on_keypad_minus)

    def on_keypad_minus(self, event=None):
        """數字鍵盤的「-」：在游標位置插入「-」，回傳 'break'（不再交給其他處理，才不會變成兩個）。

        用 Tk 一般打字時用的同一個程序（tk::TextInsert）插入，所以行為和按一般的按鍵完全一樣：
        游標在選取範圍裡時先把選取的文字換掉、復原（Ctrl+Z）的分段也一樣；唯讀的閱讀視窗不會被改。
        """
        text = self.text
        try:
            text.tk.call(self.TEXT_INSERT_PROC, str(text), '-')
        except tk.TclError:
            # 萬一 Tk 沒有這個程序：自己做同樣的事。
            if str(text.cget('state')) == 'disabled':
                return 'break'
            try:
                if text.compare('sel.first', '<=', 'insert') and text.compare('insert', '<=', 'sel.last'):
                    text.delete('sel.first', 'sel.last')
            except tk.TclError:
                pass
            text.insert('insert', '-')
            text.see('insert')
        return 'break'

    # ----------------------------------------------------------------- 文字樣式（v2.9）

    def style_range(self):
        """回傳樣式要作用的範圍 (開始, 結束)：有選取文字時是選取範圍；沒有選取時是游標前一個字。

        游標在行首（前面沒有同一行的字）時改看游標後面那個字；整篇都是空的時回傳 None。
        """
        text = self.text
        try:
            return text.index('sel.first'), text.index('sel.last')
        except tk.TclError:
            pass
        insert = text.index('insert')
        if insert.endswith('.0'):
            if text.compare(insert, '>=', 'end-1c'):
                return None
            return insert, text.index(insert + '+1c')
        return text.index(insert + '-1c'), insert

    def has_style(self, tag, start=None, end=None):
        """判斷 start～end 的每一個字是不是都有 tag 這種樣式（沒給範圍時用 style_range）。"""
        if start is None:
            found = self.style_range()
            if found is None:
                return False
            start, end = found
        text = self.text
        ranges = text.tag_ranges(tag)
        for position in range(0, len(ranges), 2):
            first, last = str(ranges[position]), str(ranges[position + 1])
            if text.compare(first, '<=', start) and text.compare(last, '>=', end):
                return True
        return False

    def active_styles(self):
        """回傳游標或選取文字目前「已套用」的樣式（set），給工具列的按鈕顯示狀態用。"""
        found = self.style_range()
        if found is None:
            return set()
        return {tag for tag in self.STYLE_TAGS if self.has_style(tag, *found)}

    def toggle_style(self, tag):
        """切換選取文字的樣式：選取的文字全部都有這種樣式就拿掉，否則整段加上。回傳切換後是否「已套用」。

        沒有選取文字時不做事（回傳目前的狀態）。大標題與小標題互斥：加上其中一種時拿掉另一種。
        """
        text = self.text
        try:
            start, end = text.index('sel.first'), text.index('sel.last')
        except tk.TclError:
            return self.has_style(tag)
        if self.has_style(tag, start, end):
            text.tag_remove(tag, start, end)
            return False
        for other in self.EXCLUSIVE_STYLES.get(tag, ()):
            text.tag_remove(other, start, end)
        text.tag_add(tag, start, end)
        return True

    def load(self, note):
        """把一篇筆記的內容放進編輯區，然後清掉復原紀錄（D-19：Ctrl+Z 不會把整篇清空）。

        舊版純文字筆記（沒有 blocks）直接顯示 body。圖片後面不再自動多加換行（D-20）。
        看不懂或解不開的區塊用佔位標籤顯示，原本的資料會保留到存檔。
        """
        blocks = note.get('blocks')
        if blocks is None:
            blocks = [{'type': 'text', 'text': note.get('body', ''), 'tags': []}]
        for block in blocks:
            kind = block.get('type') if isinstance(block, dict) else None
            if kind == 'text':
                tags = tuple(tag for tag in (block.get('tags') or []) if tag in self.STYLE_TAGS)
                self.text.insert('end', str(block.get('text', '')), tags)
            else:
                self._embed(block, 'end')
        self._forget_record()
        self.text.edit_reset()
        self.text.edit_modified(False)

    def _preview(self, picture):
        """把圖片縮成預覽大小，回傳 Tk 可以顯示的 PhotoImage（不影響存檔的資料）。"""
        return ImageTk.PhotoImage(display_copy(picture, self.PREVIEW_BOX), master=self.text)

    # 圖片檔不見、或圖片解不開時，佔位標籤上的文字。
    MISSING_CAPTION = '［圖片遺失：找不到這張圖片的檔案，位置會保留］'
    BROKEN_CAPTION = '［圖片無法顯示，資料仍保留］'
    OTHER_CAPTION = '［無法顯示的內容，資料仍保留］'

    def _embed(self, block, index, photo=None):
        """把一個非文字區塊嵌進編輯區：圖片顯示預覽，其他（或解不開、找不到的圖）顯示佔位標籤。

        不論哪一種，原本的區塊都記在 self.kept，存檔時原樣寫回：圖片檔不見時佔位標籤留在原位，
        存檔也不會把那個位置洗掉（之後把圖片檔放回 data\\images 就又看得到）。
        回傳它在編輯區裡的名稱（圖片的名稱或佔位標籤的路徑，也就是 self.kept 的鍵）。
        photo 是已經做好的預覽圖（把刪掉的圖片放回去時沿用，不必再讀一次檔）。
        """
        is_image = isinstance(block, dict) and block.get('type') == 'image'
        caption = self.OTHER_CAPTION
        if photo is None and is_image:
            caption = self.BROKEN_CAPTION
            try:
                photo = self._preview(images.decode_bytes(picture_bytes(note_image_ref(block))))
            except ImageMissing:
                caption = self.MISSING_CAPTION
                photo = None
            except Exception:
                # 解不開或太大的圖：改用佔位標籤，資料照樣保留（v2.4 會把這種區塊丟掉）。
                photo = None
        self.counter += 1
        if photo is not None:
            name = self.text.image_create(index, image=photo, name='picture_' + str(self.counter),
                                          padx=6, pady=8)
            self.photos[name] = photo
            self.kept[name] = block
            return name
        label = tk.Label(self.text, text=caption, bg='#f4e7e7', fg='#8b5a66', padx=8, pady=4,
                         font=(UI_FONT, BODY_SIZE))
        self.text.window_create(index, window=label, padx=6, pady=8)
        self.kept[str(label)] = block
        return str(label)

    def insert_new_image(self, source):
        """在游標位置插入一張新圖片；source 是檔案路徑、位元組或 PIL.Image。

        新圖先經過 images.prepare_note_image_bytes 縮小並編碼（長邊 1600 的 JPEG，D-22），
        存成 data/images 裡的圖片檔之後，筆記裡只記檔名（v2.9）。
        圖片太大、損毀或不是圖片時丟 ValueError（訊息是中文，可以直接顯示）；圖片檔寫不進去時丟 OSError。
        插入之後清掉 Tk 的復原紀錄並記下這一次插入：之後按 Ctrl+Z 只會拿掉這張圖片
        （和它後面補的換行），不會因為位置錯開而刪到旁邊的字。
        """
        picture = images.open_image(source)
        name = store_image_bytes(images.prepare_note_image_bytes(picture))
        block = {'type': 'image', NOTE_IMAGE_FILE_KEY: name}
        embedded = self._embed(block, 'insert')
        self.text.insert('insert', '\n')
        self._forget_record()
        self.text.edit_reset()
        self._record = {'kind': 'inserted', 'name': embedded}
        return block

    def blocks(self):
        """把編輯區目前的內容轉回區塊清單（依畫面順序保存文字、文字樣式與圖片）。

        文字先經過 clean_text：萬一貼進了落單的代理字元（半個表情符號），不會寫進資料。
        """
        parts = []
        active = set()
        # 目前還可以繼續往後接的文字區塊（樣式相同的相鄰文字合併成一塊）；遇到圖片就重新開始。
        open_text = None
        for kind, value, _index in self.text.dump('1.0', 'end-1c', text=True, image=True,
                                                  window=True, tag=True):
            if kind == 'tagon':
                active.add(value)
            elif kind == 'tagoff':
                active.discard(value)
            elif kind == 'text':
                value = clean_text(value)
                if not value:
                    continue
                tags = sorted(active.intersection(self.STYLE_TAGS))
                if open_text is not None and open_text['tags'] == tags:
                    open_text['text'] += value
                else:
                    open_text = {'type': 'text', 'text': value, 'tags': tags}
                    parts.append(open_text)
            elif kind in ('image', 'window'):
                if value in self.kept:
                    parts.append(self.kept[value])
                    open_text = None
        return parts

    @staticmethod
    def plain_text(blocks):
        """把區塊清單裡的文字接起來，回傳純文字（存成筆記的 body，給搜尋與摘要使用）。"""
        return ''.join(str(block.get('text', '')) for block in blocks
                       if isinstance(block, dict) and block.get('type') == 'text')

    # ----------------------------------------------------------------- 復原（與圖片有關的操作）

    def _watch_removals(self):
        """請 Tk 在這個元件每次執行刪除指令的前後通知 _before_removal 與 _after_removal。

        元件被銷毀時，追蹤與登記的函式會跟著消失，不必另外清理。
        """
        text = self.text
        before = text.register(self._before_removal)
        after = text.register(self._after_removal)
        text.tk.eval(NOTE_WATCH_SCRIPT)
        text.tk.call('trace', 'add', 'execution', str(text), ('enter', 'leave'),
                     (NOTE_WATCH_PROC, before, after))

    def _embedded_names(self):
        """回傳目前還嵌在編輯區裡的圖片名稱與佔位標籤路徑（set）。"""
        text = self.text
        names = set(text.tk.splitlist(text.tk.call(str(text), 'image', 'names')))
        names.update(text.tk.splitlist(text.tk.call(str(text), 'window', 'names')))
        return names

    def _embedded_in(self, start, end):
        """回傳 start～end 之間由這個類別管理的圖片與佔位標籤的名稱（照畫面順序）。"""
        found = []
        for _kind, value, _index in self.text.dump(start, end, image=True, window=True):
            if value in self.kept:
                found.append(value)
        return found

    def _removal_spans(self, operation, args):
        """把刪除指令的參數換成實際會被刪掉的範圍 [(開始, 結束), ...]（都是「行.字」的位置）。

        規則照 Tk 的做法：只給一個位置就是刪那一個字；範圍碰到文件結尾時最後的換行不會被刪，
        而且範圍如果是從行首開始，改成刪掉前一行結尾的換行。位置無效時丟 tk.TclError
        （真正的刪除指令也會失敗）。
        """
        text = self.text
        if operation == 'replace':
            pairs = [(args[0], args[1])]
        else:
            pairs = []
            for position in range(0, len(args), 2):
                second = args[position + 1] if position + 1 < len(args) else None
                pairs.append((args[position], second))
        spans = []
        for first, second in pairs:
            start = text.index(first)
            end = text.index(second) if second is not None else text.index(start + '+1 indices')
            if end == text.index('end'):
                end = text.index('end-1c')
                if start.endswith('.0') and not start.startswith('1.'):
                    start = text.index(start + '-1 indices')
            if text.compare(start, '<', end):
                spans.append((start, end))
        return spans

    def _capture(self, start, end):
        """記下 start～end 之間的內容，回傳 [('text', 文字, 樣式), ('object', 名稱, 區塊), ...]。

        之後可以用 _put_back 把文字、文字樣式與嵌入的圖片照原本的順序放回去。
        """
        active = set(self.text.tag_names(start)).intersection(self.STYLE_TAGS)
        pieces = []
        for kind, value, _index in self.text.dump(start, end, text=True, image=True,
                                                  window=True, tag=True):
            if kind == 'tagon':
                active.add(value)
            elif kind == 'tagoff':
                active.discard(value)
            elif kind == 'text':
                pieces.append(('text', value, tuple(sorted(active.intersection(self.STYLE_TAGS)))))
            elif kind in ('image', 'window') and value in self.kept:
                pieces.append(('object', value, self.kept[value]))
        return pieces

    def _before_removal(self, operation, *args):
        """（Tk 通知）刪除指令執行之前：要刪的範圍裡有嵌入的圖片時，先把那段內容記下來。

        只記「一次刪一個範圍」的刪除；其他情形（一次刪好幾段、取代）只記下哪些圖片會不見，
        事後清掉復原紀錄，不嘗試還原。這裡只是旁觀：不論發生什麼錯誤都不往外丟，不影響刪除本身。
        """
        self._pending = None
        if self._replaying:
            return
        text = self.text
        try:
            spans = self._removal_spans(operation, args)
            names = []
            for start, end in spans:
                names.extend(self._embedded_in(start, end))
            if not names:
                return
            pending = {'names': names, 'pieces': None}
            if operation == 'delete' and len(spans) == 1:
                start, end = spans[0]
                pending['index'] = start
                pending['pieces'] = self._capture(start, end)
                pending['expected'] = text.get('1.0', start) + text.get(end, 'end-1c')
            self._pending = pending
        except Exception:
            # 位置無效（真正的刪除指令也會失敗）或其他意外：當成沒有東西要記。
            self._pending = None

    def _after_removal(self):
        """（Tk 通知）刪除指令執行之後：圖片真的被刪掉了，就清掉 Tk 的復原紀錄，改由這裡負責復原。

        Tk 的復原只會把文字放回去、圖片不會回來，所以這一次刪除不能留在 Tk 的紀錄裡。
        刪除的結果和事前記下的內容對得起來，才會留下可以還原的紀錄；對不起來就只清掉紀錄。
        """
        pending = self._pending
        self._pending = None
        if pending is None or self._replaying:
            return
        text = self.text
        try:
            present = self._embedded_names()
            if all(name in present for name in pending['names']):
                # 指令沒有刪掉任何圖片（例如唯讀的閱讀視窗，或指令本身失敗）。
                return
            self._forget_record()
            text.edit_reset()
            if pending['pieces'] is None:
                return
            if any(name in present for name in pending['names']):
                return
            if text.get('1.0', 'end-1c') != pending['expected']:
                return
            text.mark_set(self.RECORD_MARK, pending['index'])
            text.mark_gravity(self.RECORD_MARK, 'left')
            self._record = {'kind': 'removed', 'pieces': pending['pieces']}
        except tk.TclError:
            # 元件正在被銷毀之類的情形：不留紀錄即可。
            self._record = None

    def _forget_record(self):
        """丟掉目前記著的那一筆圖片操作（連同它在編輯區裡的位置標記）。"""
        self._record = None
        try:
            self.text.mark_unset(self.RECORD_MARK)
        except tk.TclError:
            pass

    def can_undo_image_change(self):
        """回傳目前是不是記著一筆可以復原的圖片操作（插入圖片，或刪掉含圖片的範圍）。"""
        return self._record is not None

    def undo(self):
        """復原一步；沒有東西可以復原時丟 tk.TclError（和 Text 元件原本的 edit_undo 一樣）。

        先交給 Tk 復原文字的修改。Tk 已經沒有紀錄可以復原時，才復原最近一次與圖片有關的操作：
        - 插入的新圖片：把那張圖片（和它後面補的換行）拿掉。
        - 被刪掉的含圖片範圍：把文字、文字樣式與圖片照原本的順序放回原來的位置。
        Tk 的紀錄在那次操作之後才開始累積，所以輪到這裡時，內容一定正好是那次操作剛做完的樣子。
        """
        try:
            tk.Text.edit_undo(self.text)
            return
        except tk.TclError:
            if self._record is None:
                raise
        record = self._record
        self._replaying = True
        try:
            if record['kind'] == 'inserted':
                self._take_back_image(record['name'])
            else:
                self._put_back(record['pieces'])
        finally:
            self._replaying = False
            self._forget_record()
            self.text.edit_reset()

    def _take_back_image(self, name):
        """復原「插入新圖片」：把那張圖片與它後面補的換行拿掉。圖片已經不在編輯區時不做事。"""
        text = self.text
        if name not in self._embedded_names():
            return
        end = name + '+1 indices'
        if text.get(end, name + '+2 indices') == '\n' and text.compare(name + '+2 indices', '<', 'end'):
            end = name + '+2 indices'
        text.delete(name, end)
        self.kept.pop(name, None)
        self.photos.pop(name, None)

    def _put_back(self, pieces):
        """復原「刪掉含圖片的範圍」：把記下的文字、樣式與圖片照原本的順序放回原來的位置。"""
        text = self.text
        text.mark_set(self.REPLAY_MARK, self.RECORD_MARK)
        text.mark_gravity(self.REPLAY_MARK, 'right')
        try:
            for kind, value, extra in pieces:
                if kind == 'text':
                    text.insert(self.REPLAY_MARK, value, extra)
                    continue
                self.kept.pop(value, None)
                self._embed(extra, self.REPLAY_MARK, photo=self.photos.pop(value, None))
            text.mark_set('insert', self.REPLAY_MARK)
            text.see('insert')
        finally:
            text.mark_unset(self.REPLAY_MARK)

    def on_undo_key(self, event=None):
        """Ctrl+Z：復原一步（見 undo）；沒有東西可以復原時不做事。回傳 'break'，不再交給 Tk 原本的處理。

        前後各放一個分隔點，做法與 Tk 原本的復原相同：復原之後打的字不會和前一步併在一起。
        """
        text = self.text
        separate = bool(text.cget('undo')) and bool(text.cget('autoseparators'))
        if separate:
            text.edit_separator()
        try:
            self.undo()
        except tk.TclError:
            pass
        if separate:
            text.edit_separator()
        return 'break'


# ---------------------------------------------------------------------------
# 角色照片（規格第 11 節）：照片欄位、照片框、放大檢視與角色資料頁
# ---------------------------------------------------------------------------

# 角色紀錄裡與照片有關的鍵（都是選用的；v2.4 的資料沒有這些鍵）。
# v2.9 的 photo_file／photo_thumb_file 記圖片檔名；photo／photo_thumb 是 v2.8 存在資料檔裡的 base64。
PHOTO_KEYS = ('photo_file', 'photo_thumb_file', 'photo', 'photo_thumb')
# 冒險總覽卡片上角色名稱最窄的換行寬度（像素）；卡片比較寬時會依實際寬度放寬。
CARD_NAME_MIN_WRAP = 130
# 各處照片框的邊長（像素）：冒險總覽的卡片、角色表單的預覽、角色資料頁。
CARD_THUMB_SIDE = 96
FORM_PREVIEW_SIDE = 180
PAGE_PHOTO_SIDE = 360
# 放大檢視：螢幕四周留給視窗邊框、說明文字與工作列的空間，以及照片框最小要有多大。
VIEWER_MARGIN = (80, 170)
VIEWER_MIN_BOX = (320, 240)
PICTURE_FILE_TYPES = [('圖片', '*.png *.jpg *.jpeg *.webp *.bmp *.gif'), ('所有檔案', '*.*')]
# 角色資料頁顯示的欄位（與角色表單相同，照表單的順序）。
CHARACTER_PAGE_FIELDS = [
    ('name', '角色名稱'), ('gender', '角色性別'), ('job_group', '職業階段'), ('job', '職業名稱'),
    ('base', 'Base 等級'), ('joblv', 'Job 等級'), ('server', '伺服器'), ('account', '所屬帳號'),
    ('memo', '備註'),
]
# 冒險總覽卡片區專用的綁定標籤：只有卡片區裡的元件帶這個標籤，滾輪才不會影響其他分頁（D-24）。
CARDS_WHEEL_TAG = 'ROCardsWheel'
# 滾輪每轉一格捲動幾個單位（一個單位的高度是卡片區的 yscrollincrement）。
CARDS_WHEEL_UNITS = 2
CARDS_SCROLL_INCREMENT = 40


def make_photo_fields(source):
    """把一張圖片整理成角色的照片欄位，回傳 {'photo_file': 檔名, 'photo_thumb_file': 檔名}。

    source 可以是檔案路徑、圖片檔的位元組，或已經在記憶體裡的 PIL.Image（例如剪貼簿的截圖）。
    一律經過 images.open_image（先檢查像素數、依 EXIF 轉正）與 images.make_photo_bytes（縮到長邊 1280 與 320），
    兩張 JPEG 存進 data/images（v2.9），資料裡只記檔名。
    圖片太大、損毀或不是圖片時丟 ValueError（訊息是中文，可以直接顯示給使用者）；圖片檔寫不進去時丟 OSError。
    """
    made = images.make_photo_bytes(images.open_image(source))
    return {'photo_file': store_image_bytes(made['photo']),
            'photo_thumb_file': store_image_bytes(made['photo_thumb'])}


def apply_photo(character, source):
    """把選好的圖片套用到角色 dict（就地修改，只動照片的鍵），回傳同一個 dict。

    舊格式的照片鍵（photo、photo_thumb）一併拿掉，才不會新舊兩張並存。圖片有問題時丟 ValueError，角色資料完全不變。
    """
    fields = make_photo_fields(source)
    remove_photo(character)
    character.update(fields)
    return character


def remove_photo(character):
    """把角色 dict 的照片與縮圖（新舊格式的鍵都算）拿掉（就地修改），其他鍵不動；真的有拿掉東西時回傳 True。

    只拿掉資料裡的檔名，不刪圖片檔：自動備份裡的舊資料可能還用到它（見 Vault.clean_unused_pictures）。
    """
    removed = False
    for key in PHOTO_KEYS:
        if key in character:
            del character[key]
            removed = True
    return removed


def stored_photo(character, prefer_thumb=False):
    """回傳角色照片的「參照」：v2.9 的圖片檔名，或 v2.8 以前的 base64；沒有照片時回傳空字串。

    預設先找大圖，沒有才用縮圖；prefer_thumb 為 True 時反過來（卡片與預覽用）。新格式（檔名）優先於舊格式。
    """
    if not isinstance(character, dict):
        return ''
    if prefer_thumb:
        keys = ('photo_thumb_file', 'photo_file', 'photo_thumb', 'photo')
    else:
        keys = ('photo_file', 'photo_thumb_file', 'photo', 'photo_thumb')
    for key in keys:
        value = character.get(key)
        if isinstance(value, str) and value:
            return value
    return ''


def display_copy(picture, box):
    """把一張 PIL 圖片整理成適合顯示的樣子：轉成 RGB（有透明就用 RGBA），並縮到放得進 box。

    只縮小、不放大；回傳的圖只用來顯示，不影響存檔的資料。
    """
    has_alpha = picture.mode in ('RGBA', 'LA', 'PA') or 'transparency' in picture.info
    wanted = 'RGBA' if has_alpha else 'RGB'
    view = picture if picture.mode == wanted else picture.convert(wanted)
    size = images.fit_size(view.size, box)
    if size != view.size:
        view = view.resize(size, Image.Resampling.LANCZOS, reducing_gap=2.0)
    return view


def photo_image_from_ref(ref, box, master):
    """依圖片的參照（圖片檔名或舊格式的 base64）讀出圖片、縮到放得進 box，回傳 Tk 可以顯示的 PhotoImage。

    圖片檔不見時丟 ImageMissing；資料無效、損毀或太大時丟 ValueError（ImageMissing 也是 ValueError）。
    回傳的物件要有人留著參考，否則會被回收而變成空白。
    """
    return ImageTk.PhotoImage(display_copy(images.decode_bytes(picture_bytes(ref)), box), master=master)


def viewer_box(screen_size):
    """算出放大檢視時照片最多可以多大：螢幕大小扣掉邊框、說明文字與工作列，但至少 320×240。"""
    width = max(VIEWER_MIN_BOX[0], int(screen_size[0]) - VIEWER_MARGIN[0])
    height = max(VIEWER_MIN_BOX[1], int(screen_size[1]) - VIEWER_MARGIN[1])
    return (width, height)


def wheel_steps(delta):
    """把滑鼠滾輪事件的 delta 換算成要捲動幾格：往下捲是正數、往上捲是負數，沒有轉動是 0。

    Windows 的滾輪一格是 120；觸控板可能送出比較小的數字，這時至少算一格。
    """
    try:
        delta = int(delta)
    except (TypeError, ValueError):
        return 0
    if delta == 0:
        return 0
    steps = abs(delta) // 120 or 1
    return -steps if delta > 0 else steps


def walk_widgets(widget):
    """逐一回傳 widget 本身，以及它裡面所有的元件（包含元件裡的元件）。"""
    yield widget
    for child in widget.winfo_children():
        yield from walk_widgets(child)


# ---------------------------------------------------------------------------
# 子視窗的位置（v2.9）：每次開啟都放在主視窗的正中央，而且不跑出螢幕
# ---------------------------------------------------------------------------

# 視窗外框（左右邊框、上方標題列）的預設寬度：量不到時用（Windows 11 一般的大小）。
DEFAULT_DECOR = (8, 31)


def work_area(widget):
    """回傳 widget 所在的那一個螢幕可以放視窗的範圍 (左, 上, 右, 下)（扣掉工作列）。

    Windows 上問作業系統「主視窗在哪一個螢幕、那個螢幕扣掉工作列的範圍」，多螢幕也算得對；
    問不到（或不是 Windows）時用整個主螢幕的大小。
    """
    try:
        if sys.platform == 'win32':
            import ctypes
            from ctypes import wintypes

            class MonitorInfo(ctypes.Structure):
                """Windows 的 MONITORINFO 結構：螢幕的範圍與扣掉工作列之後的範圍。"""
                _fields_ = [('cbSize', wintypes.DWORD), ('rcMonitor', wintypes.RECT),
                            ('rcWork', wintypes.RECT), ('dwFlags', wintypes.DWORD)]

            user32 = ctypes.windll.user32
            user32.MonitorFromWindow.restype = ctypes.c_void_p
            user32.MonitorFromWindow.argtypes = (ctypes.c_void_p, wintypes.DWORD)
            user32.GetMonitorInfoW.argtypes = (ctypes.c_void_p, ctypes.c_void_p)
            hwnd = int(widget.winfo_toplevel().wm_frame(), 16)
            monitor = user32.MonitorFromWindow(hwnd, 2)  # 2 = 最靠近的螢幕
            info = MonitorInfo()
            info.cbSize = ctypes.sizeof(info)
            if monitor and user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
                rect = info.rcWork
                if rect.right > rect.left and rect.bottom > rect.top:
                    return (rect.left, rect.top, rect.right, rect.bottom)
    except Exception:
        pass
    return (0, 0, int(widget.winfo_screenwidth()), int(widget.winfo_screenheight()))


def window_decor(anchor):
    """量出視窗外框的大小 (左右邊框寬, 上方標題列加邊框高)；量不到或不合理時用 DEFAULT_DECOR。"""
    try:
        side = int(anchor.winfo_rootx()) - int(anchor.winfo_x())
        top = int(anchor.winfo_rooty()) - int(anchor.winfo_y())
    except (tk.TclError, ValueError):
        return DEFAULT_DECOR
    if 0 < side <= 30 and 0 < top <= 80:
        return (side, top)
    return DEFAULT_DECOR


def fit_into_area(size, decor, area):
    """把視窗的內容大小 (寬, 高) 縮到連外框一起放得進 area（左, 上, 右, 下）；本來就放得下時不變。"""
    width, height = int(size[0]), int(size[1])
    room_width = max(200, area[2] - area[0] - decor[0] * 2)
    room_height = max(150, area[3] - area[1] - decor[1] - decor[0])
    return (min(width, room_width), min(height, room_height))


def centered_position(parent_box, size, decor, area):
    """算出子視窗外框左上角的位置 (x, y)：子視窗的內容區中心對準主視窗內容區的中心。

    parent_box 是主視窗內容區的 (左, 上, 寬, 高)，size 是子視窗內容區的 (寬, 高)，
    decor 是外框的 (左右邊框寬, 上方標題列加邊框高)，area 是螢幕可用範圍 (左, 上, 右, 下)。
    主視窗靠近螢幕邊緣時往內推，子視窗（含外框）不會跑出 area；子視窗比 area 還大時貼齊左上角。
    """
    left, top, width, height = (int(value) for value in parent_box)
    child_width, child_height = (int(value) for value in size)
    side, title = (int(value) for value in decor)
    x = left + (width - child_width) // 2 - side
    y = top + (height - child_height) // 2 - title
    outer_width = child_width + side * 2
    outer_height = child_height + title + side
    x = max(area[0], min(x, area[2] - outer_width))
    y = max(area[1], min(y, area[3] - outer_height))
    return (x, y)


# ---------------------------------------------------------------------------
# 視窗置頂（v3.1）：主視窗置頂時，子視窗也要跟著置頂，不然會被主視窗蓋住
# ---------------------------------------------------------------------------

def is_topmost(win):
    """回傳視窗目前是不是「置頂」（固定在其他視窗上面）；問不到時當成不是。"""
    try:
        return bool(int(win.attributes('-topmost')))
    except (tk.TclError, TypeError, ValueError):
        return False


def set_topmost(win, on):
    """把視窗設成置頂（on 為 True）或取消置頂；成功回傳 True，視窗已經關掉之類的情況回傳 False。"""
    try:
        win.attributes('-topmost', bool(on))
    except tk.TclError:
        return False
    return True


def follow_topmost(win, anchor):
    """讓子視窗 win 跟著主視窗 anchor 的置頂狀態：主視窗置頂時子視窗也置頂。回傳主視窗是否置頂。

    主視窗置頂之後，沒有跟著置頂的子視窗（例如表格視窗、全域搜尋的結果清單）會被主視窗蓋住。
    """
    try:
        on = is_topmost(anchor.winfo_toplevel())
    except tk.TclError:
        return False
    if on:
        set_topmost(win, True)
    return on


def empty_system_clipboard():
    """請 Windows 把剪貼簿整個清空（v3.1）；成功回傳 True，不是 Windows 或清不掉時回傳 False（不丟錯）。

    清不到的地方：Windows 的剪貼簿歷史（Win+V）與雲端剪貼簿裡已經留下的那一份。
    """
    if sys.platform != 'win32':
        return False
    try:
        import ctypes
        user32 = ctypes.windll.user32
        user32.OpenClipboard.argtypes = (ctypes.c_void_p,)
        opened = False
        for _ in range(5):
            # 別的程式正好開著剪貼簿時會失敗，隔一下再試。
            if user32.OpenClipboard(None):
                opened = True
                break
            time.sleep(0.02)
        if not opened:
            return False
        try:
            return bool(user32.EmptyClipboard())
        finally:
            user32.CloseClipboard()
    except Exception:
        return False


def place_window(win, anchor, size=None):
    """把子視窗 win 放到主視窗 anchor 的正中央（不跑出螢幕），回傳 (x, y)。

    size 是 (寬, 高)：有給時一併設定視窗大小（太大時縮到螢幕放得下）；沒給時用視窗內容需要的大小。
    最好在視窗還隱藏（withdraw）時呼叫，排好位置再顯示，視窗才不會先在左上角閃一下。
    主視窗置頂時，子視窗也跟著置頂（v3.1，見 follow_topmost）。
    """
    win.update_idletasks()
    follow_topmost(win, anchor)
    area = work_area(anchor)
    decor = window_decor(anchor)
    if size is None:
        wanted = (win.winfo_reqwidth(), win.winfo_reqheight())
    else:
        wanted = fit_into_area(size, decor, area)
    try:
        parent_box = (anchor.winfo_rootx(), anchor.winfo_rooty(), anchor.winfo_width(), anchor.winfo_height())
    except tk.TclError:
        parent_box = (area[0], area[1], area[2] - area[0], area[3] - area[1])
    if parent_box[2] <= 1 or parent_box[3] <= 1:
        # 主視窗還沒顯示（量不到大小）：改成放在螢幕中央。
        parent_box = (area[0], area[1], area[2] - area[0], area[3] - area[1])
    x, y = centered_position(parent_box, wanted, decor, area)
    if size is None:
        win.geometry('+' + str(x) + '+' + str(y))
    else:
        win.geometry(str(wanted[0]) + 'x' + str(wanted[1]) + '+' + str(x) + '+' + str(y))
    return (x, y)


def keep_on_screen(win, anchor):
    """子視窗的內容變多、視窗變大之後呼叫：下緣或右緣超出螢幕可用範圍時推回來，回傳外框左上角的位置 (x, y)。

    本來就在範圍內時不動（視窗不會無故跳動）。anchor 是主視窗，用來決定是哪一個螢幕、外框有多大。
    """
    win.update_idletasks()
    area = work_area(anchor)
    side, title = window_decor(anchor)
    try:
        x = int(win.winfo_rootx()) - side
        y = int(win.winfo_rooty()) - title
        width, height = int(win.winfo_reqwidth()), int(win.winfo_reqheight())
    except tk.TclError:
        return None
    new_x = max(area[0], min(x, area[2] - (width + side * 2)))
    new_y = max(area[1], min(y, area[3] - (height + title + side)))
    if (new_x, new_y) != (x, y):
        win.geometry('+' + str(new_x) + '+' + str(new_y))
    return (new_x, new_y)


def set_named_fonts(root):
    """把 Tk 的具名字型（輸入框、下拉選單、選單與小對話框預設用的）換成 UI_FONT、BASE_SIZE（v2.9 放大一級）。

    原本這些地方用的是系統預設的小字；字型的粗細等其他設定不變。個別字型換不了時略過。
    """
    for name in ('TkDefaultFont', 'TkTextFont', 'TkMenuFont', 'TkHeadingFont', 'TkCaptionFont'):
        try:
            tkfont.nametofont(name, root=root).configure(family=UI_FONT, size=BASE_SIZE)
        except (tk.TclError, RuntimeError):
            pass


def show_window(win, anchor, size=None, modal=True):
    """把建好內容、還隱藏著的子視窗放到主視窗正中央後顯示；modal 為 True 時獨占輸入（其他視窗暫時不能操作）。"""
    place_window(win, anchor, size)
    win.deiconify()
    if modal:
        win.grab_set()


def character_rows(character):
    """回傳角色資料頁要顯示的內容：[(鍵, 標籤, 文字), ...]，照 CHARACTER_PAGE_FIELDS 的順序。

    包含表單上的所有欄位（含性別、職業階段、備註）。沒有填的欄位顯示成「—」；
    性別沒有紀錄時是「未指定」，職業階段沒有存過時從職業名稱推算，所屬帳號空白時是「（未指定）」。
    """
    rows = []
    for key, label in CHARACTER_PAGE_FIELDS:
        value = character.get(key)
        if key == 'gender':
            value = value or '未指定'
        elif key == 'job_group':
            job = str(character.get('job') or '')
            if job or value in JOB_GROUPS:
                value = infer_job_group(job, value or '')
            else:
                value = ''
        elif key == 'account':
            value = value or '（未指定）'
        text = '' if value is None else str(value).strip()
        rows.append((key, label, text or '—'))
    return rows


class PhotoChoice:
    """角色表單裡「照片」這一項的狀態（不含畫面）：保留原樣、換成新照片，或移除。

    按下「儲存」之前什麼都不會寫進角色資料；form_fields() 回傳要併進表單結果的鍵，
    由 App.apply_character 套用（保留原樣時完全不碰照片，所以編輯其他欄位照片不會遺失）。
    """

    KEEP = 'keep'
    SET = 'set'
    REMOVE = 'remove'

    def __init__(self, character=None):
        """character 是正在編輯的角色（新增角色時是 None 或沒有照片的 dict）。"""
        character = character if isinstance(character, dict) else {}
        # 角色原本的照片欄位（只是記下來比對與預覽，不會修改）。
        self.original = {key: character[key] for key in PHOTO_KEYS if key in character}
        self.action = self.KEEP
        self.fields = {}

    def choose(self, source):
        """換成新照片：source 是檔案路徑、位元組或 PIL.Image。圖片有問題時丟 ValueError，狀態維持不變。"""
        self.fields = make_photo_fields(source)
        self.action = self.SET

    def remove(self):
        """移除照片。原本就沒有照片時，等於回到「保留原樣」（也會丟掉剛才選的新照片）。"""
        self.fields = {}
        self.action = self.REMOVE if self.original else self.KEEP

    def preview_data(self):
        """回傳預覽要顯示的圖片參照（圖片檔名，或舊格式的 base64）；目前的狀態沒有照片時回傳空字串。"""
        if self.action == self.SET:
            return self.fields.get('photo_thumb_file') or self.fields.get('photo_file') or ''
        if self.action == self.REMOVE:
            return ''
        return stored_photo(self.original, prefer_thumb=True)

    def describe(self):
        """回傳顯示在預覽下方的一行說明，讓使用者知道照片目前的狀態。"""
        if self.action == self.SET:
            return '已選擇新照片，按「儲存」後生效。'
        if self.action == self.REMOVE:
            return '照片會在按「儲存」後移除。'
        if stored_photo(self.original):
            return '可以用「選擇圖片」或「貼上截圖」更換照片。'
        return '可以選擇圖片檔，或貼上剪貼簿裡的截圖。'

    def form_fields(self):
        """回傳要併進表單結果的鍵。

        保留原樣：空的 dict（表單結果裡沒有照片的鍵，合併更新時照片原樣保留）。
        新照片：photo_file 與 photo_thumb_file 兩個圖片檔名（圖片檔在選圖時就已經存好）。
        移除：所有照片的鍵都是 None（apply_character 會把鍵刪掉）。
        """
        if self.action == self.SET:
            return dict(self.fields)
        if self.action == self.REMOVE:
            return {key: None for key in PHOTO_KEYS}
        return {}


class PhotoBox:
    """固定大小的照片框（一個 Canvas）：有照片就置中顯示，沒有照片就畫佔位圖樣（人像剪影）。

    不論有沒有照片，框的大小都一樣，所以卡片與表單的版面不會因為照片而變動。
    顯示中的 PhotoImage 留在 self.image，不會被回收。
    """

    BACKGROUND = '#f4e7e7'
    BORDER = '#d8c3ba'
    FIGURE = '#dfc9cd'
    CAPTION = '#8b6f78'

    def __init__(self, parent, side):
        """在 parent 裡建立邊長 side 像素的照片框（還沒排進版面，由呼叫端對 self.canvas 排版）。"""
        self.side = int(side)
        self.image = None
        # 目前顯示的是照片（'photo'）還是佔位圖樣（'placeholder'）。
        self.kind = 'placeholder'
        self.caption = ''
        self.canvas = tk.Canvas(parent, width=self.side, height=self.side, bg=self.BACKGROUND,
                                highlightthickness=0, bd=0)
        self.show(None)

    def show(self, image=None, caption=''):
        """顯示一張 PhotoImage；image 是 None 時畫佔位圖樣，caption 是圖樣下方的一行小字。"""
        self.canvas.delete('all')
        self.image = image
        self.caption = caption if image is None else ''
        if image is None:
            self.kind = 'placeholder'
            self._draw_placeholder(caption)
        else:
            self.kind = 'photo'
            self.canvas.create_image(self.side // 2, self.side // 2, image=image, tags='photo')
        self.canvas.create_rectangle(0, 0, self.side - 1, self.side - 1, outline=self.BORDER, tags='border')

    def _draw_placeholder(self, caption):
        """畫出佔位圖樣：一個簡單的人像剪影（頭與肩膀），下方可以加一行小字。"""
        side = self.side
        middle = side / 2
        head = side * 0.16
        top = side * 0.18
        self.canvas.create_oval(middle - head, top, middle + head, top + head * 2,
                                fill=self.FIGURE, outline='', tags='placeholder')
        shoulders = side * 0.30
        self.canvas.create_arc(middle - shoulders, side * 0.56, middle + shoulders, side * 1.16,
                               start=0, extent=180, style='pieslice',
                               fill=self.FIGURE, outline='', tags='placeholder')
        if caption:
            size = 10 if side >= 150 else 9
            self.canvas.create_text(middle, side - 5, anchor='s', text=caption, fill=self.CAPTION,
                                    font=(UI_FONT, size), tags='caption')


class PhotoViewer:
    """照片放大檢視視窗：照片縮放到螢幕放得下（只縮小、不放大）。

    點一下照片、按 Esc 或按視窗的關閉鈕都會關閉。開啟時會暫時獨占輸入（因為是從強制回應的
    角色資料頁開出來的），關閉時把獨占權還給原本的視窗。
    """

    def __init__(self, parent, data, title='照片', screen_size=None, anchor=None):
        """parent 是開啟它的視窗，data 是照片的參照（圖片檔名，或舊格式的 base64）。

        screen_size 是 (寬, 高)，不給就用照片所在螢幕扣掉工作列的大小。照片無效或圖片檔不見時丟 ValueError，
        而且不會留下空白的視窗（先讀圖成功才建立視窗）。anchor 是主視窗：放大檢視開在它的正中央（不跑出螢幕）。
        """
        if screen_size is None:
            area = work_area(anchor if anchor is not None else parent)
            screen_size = (area[2] - area[0], area[3] - area[1])
        self.parent = parent
        self.image = photo_image_from_ref(data, viewer_box(screen_size), parent)
        self.size = (self.image.width(), self.image.height())
        try:
            self.previous_grab = parent.grab_current()
        except (tk.TclError, KeyError):
            self.previous_grab = None
        self.win = tk.Toplevel(parent)
        self.win.withdraw()
        self.win.title(title)
        self.win.configure(bg='#3d3338')
        self.win.resizable(False, False)
        self.win.transient(parent)
        picture = tk.Label(self.win, image=self.image, bd=0, bg='#3d3338', cursor='hand2')
        picture.pack()
        note = tk.Label(self.win, text='點一下照片或按 Esc 關閉', bg='#3d3338', fg='#e9dcdf',
                        font=(UI_FONT, BASE_SIZE - 1), pady=6)
        note.pack(fill='x')
        picture.bind('<Button-1>', lambda event: self.close())
        note.bind('<Button-1>', lambda event: self.close())
        self.win.bind('<Escape>', lambda event: self.close())
        self.win.protocol('WM_DELETE_WINDOW', self.close)
        show_window(self.win, anchor if anchor is not None else parent)
        self.win.focus_set()

    def is_open(self):
        """回傳放大檢視的視窗是不是還開著。"""
        try:
            return bool(self.win.winfo_exists())
        except tk.TclError:
            return False

    def close(self):
        """關閉放大檢視，並把輸入的獨占權還給開啟前握有它的視窗；重複呼叫不會出錯。"""
        if self.is_open():
            self.win.destroy()
        previous = self.previous_grab
        self.previous_grab = None
        if previous is None:
            return
        try:
            if previous.winfo_exists():
                previous.grab_set()
        except tk.TclError:
            pass


class CharacterPage:
    """角色資料頁（規格第 11 節）：唯讀的強制回應視窗，顯示較大的照片與角色的所有欄位。

    提供「編輯」與「關閉」；點照片可以放大檢視。這個類別只建立視窗，不等待（等待由
    App.open_character_page 負責）。頁面記住的是角色的「資料物件」而不是它在清單裡的位置，
    每次要用到位置時都重新找一次（locate），所以編輯之後不會指到別隻角色。
    """

    def __init__(self, app, character):
        """建立視窗並顯示 character（data['characters'] 裡的那個 dict）。"""
        self.app = app
        self.character = character
        self.viewer = None
        # 可以放大檢視的照片資料；沒有照片或照片解不開時是空字串。
        self.photo_data = ''
        # 目前畫面上的照片是用哪一份資料畫的（None 表示還沒畫過），資料沒變就不重新解碼。
        self.photo_shown = None
        self.value_labels = {}
        self.win = tk.Toplevel(app.root)
        self.win.withdraw()
        self.win.title('角色資料')
        self.win.transient(app.root)
        self.win.resizable(False, False)
        body = ttk.Frame(self.win, padding=20)
        body.pack(fill='both', expand=True)
        left = ttk.Frame(body)
        left.grid(row=0, column=0, sticky='n')
        self.photo_box = PhotoBox(left, PAGE_PHOTO_SIDE)
        self.photo_box.canvas.pack()
        self.photo_box.canvas.bind('<Button-1>', lambda event: self.view_photo())
        self.photo_note = ttk.Label(left, foreground='#9b7782')
        self.photo_note.pack(pady=(6, 0))
        right = ttk.Frame(body)
        right.grid(row=0, column=1, sticky='nw', padx=(24, 0))
        self.name_label = ttk.Label(right, font=(UI_FONT, 19, 'bold'), foreground='#885d70',
                                    wraplength=380, justify='left')
        self.name_label.grid(row=0, column=0, columnspan=2, sticky='w', pady=(0, 14))
        for row, (key, label) in enumerate(CHARACTER_PAGE_FIELDS, start=1):
            ttk.Label(right, text=label, foreground='#9b7782').grid(
                row=row, column=0, sticky='nw', padx=(0, 18), pady=5)
            value = ttk.Label(right, wraplength=300, justify='left')
            value.grid(row=row, column=1, sticky='w', pady=5)
            self.value_labels[key] = value
        bar = ttk.Frame(self.win, padding=(20, 0, 20, 18))
        bar.pack(fill='x')
        ttk.Button(bar, text='關閉', command=self.close).pack(side='right', padx=4)
        ttk.Button(bar, text='編輯', command=self.edit, style='Accent.TButton').pack(side='right', padx=4)
        self.win.bind('<Escape>', lambda event: self.close())
        self.win.protocol('WM_DELETE_WINDOW', self.close)
        self.refresh()
        show_window(self.win, app.root)
        self.win.focus_set()

    def is_open(self):
        """回傳角色資料頁的視窗是不是還開著。"""
        try:
            return bool(self.win.winfo_exists())
        except tk.TclError:
            return False

    def locate(self):
        """重新找出這隻角色目前在名冊裡的位置（不沿用先前記下的位置）；找不到回傳 None。

        找到時順便把 self.character 換成名冊裡現在的那個資料物件。
        """
        index = self.app.character_index(self.character)
        if index is not None:
            self.character = self.app.data['characters'][index]
        return index

    def refresh(self):
        """依角色目前的資料更新畫面（標題、所有欄位與照片）；照片資料沒變時不重新解碼。"""
        character = self.character
        name = str(character.get('name') or '未命名')
        self.win.title('角色資料 · ' + name)
        self.name_label.configure(text='✧  ' + name)
        for key, _label, text in character_rows(character):
            self.value_labels[key].configure(text=text)
        data = stored_photo(character)
        if data == self.photo_shown:
            return
        self.photo_shown = data
        image = None
        missing = False
        if data:
            try:
                image = photo_image_from_ref(data, (PAGE_PHOTO_SIDE, PAGE_PHOTO_SIDE), self.win)
            except ImageMissing:
                missing = True
            except Exception:
                # 照片資料解不開：顯示佔位圖樣，資料本身不動。
                image = None
        if image is not None:
            self.photo_data = data
            self.photo_box.show(image)
            self.photo_box.canvas.configure(cursor='hand2')
            self.photo_note.configure(text='點照片可以放大檢視')
            return
        self.photo_data = ''
        self.photo_box.canvas.configure(cursor='')
        if missing:
            self.photo_box.show(None, '照片遺失')
            self.photo_note.configure(text='找不到照片的圖片檔（data\\images 裡的檔案不見了）')
        elif data:
            self.photo_box.show(None, '照片無法顯示')
            self.photo_note.configure(text='照片資料無法顯示（資料仍保留）')
        else:
            self.photo_box.show(None, '尚未設定照片')
            self.photo_note.configure(text='按「編輯」可以加入照片')

    def view_photo(self):
        """點照片：開啟放大檢視並回傳它；沒有照片或照片無法顯示時不做事，回傳 None。"""
        if not self.photo_data:
            return None
        if self.viewer is not None and self.viewer.is_open():
            return self.viewer
        title = str(self.character.get('name') or '未命名') + ' 的照片'
        try:
            self.viewer = PhotoViewer(self.win, self.photo_data, title=title, anchor=self.app.root)
        except ValueError as exc:
            messagebox.showerror('圖片錯誤', '無法顯示這張照片：\n' + str(exc), parent=self.win)
            return None
        return self.viewer

    def edit(self):
        """「編輯」：開啟角色表單；儲存後重新找出這隻角色並更新畫面。回傳是否有儲存。

        表單開啟前、儲存前、儲存後各重新找一次角色的位置（用資料物件找，不用先前的位置），
        找不到（角色已經不在名冊裡）就說明原因並關閉這一頁。
        """
        index = self.locate()
        if index is None:
            self.app.hint('這隻角色已經不在角色名冊裡了。', parent=self.win)
            self.close()
            return False
        fields = self.app.char_form(self.character, index, parent=self.win)
        saved = False
        if fields:
            index = self.locate()
            if index is None:
                self.app.hint('這隻角色已經不在角色名冊裡了，剛才的修改沒有儲存。', parent=self.win)
                self.close()
                return False
            error = self.app.apply_character(fields, index)
            if error:
                self.app.hint(error, parent=self.win)
            else:
                saved = True
        if not self.is_open():
            return saved
        if self.locate() is None:
            self.close()
            return saved
        self.win.grab_set()
        self.refresh()
        return saved

    def close(self):
        """關閉角色資料頁（放大檢視開著的話一起關）；重複呼叫不會出錯。"""
        if self.viewer is not None:
            self.viewer.close()
            self.viewer = None
        if self.is_open():
            self.win.destroy()


# ---------------------------------------------------------------------------
# OTP 驗證碼的畫面元件（v3.1）
# ---------------------------------------------------------------------------

class OtpBadge:
    """顯示一個帳號目前的 OTP 驗證碼與倒數的小區塊：「OTP  123 456  ▇▇▇░  12 秒」。

    沒有驗證碼可以顯示時（沒有選帳號、帳號沒有設定 OTP），數字的位置顯示一段短短的說明。
    """

    def __init__(self, parent):
        """在 parent 裡建立元件。只建立、不排版：由呼叫的人把 self.frame 排進版面。"""
        self.frame = ttk.Frame(parent)
        ttk.Label(self.frame, text='OTP').pack(side='left', padx=(0, 8))
        self.code = tk.StringVar(master=parent)
        ttk.Label(self.frame, textvariable=self.code, font=(OTP_FONT, BASE_SIZE + 5, 'bold'),
                  foreground='#9d6478').pack(side='left')
        self.bar = ttk.Progressbar(self.frame, orient='horizontal', length=90, mode='determinate',
                                   style='Otp.Horizontal.TProgressbar')
        self.bar.pack(side='left', padx=(12, 6))
        self.left = tk.StringVar(master=parent)
        ttk.Label(self.frame, textvariable=self.left, width=6).pack(side='left')
        # 目前有沒有在顯示驗證碼（有的話主程式要每隔一下更新一次）。
        self.active = False
        self.clear()

    def show(self, entry, now):
        """顯示 entry（一筆 OTP 設定）在時間 now 的驗證碼，以及這一組還剩幾秒。"""
        remaining = otp.seconds_left(entry, now)
        self.code.set(otp.format_code(otp.code_at(entry, now)))
        self.bar.configure(maximum=entry['period'], value=remaining)
        self.left.set(str(remaining) + ' 秒')
        self.active = True

    def clear(self, note='—'):
        """不顯示驗證碼：數字的位置改顯示 note（短短的說明），倒數歸零。"""
        self.code.set(note)
        self.bar.configure(value=0)
        self.left.set('')
        self.active = False


class OtpDialog:
    """「設定 OTP」視窗：替一個帳號設定、更換或移除 OTP 金鑰。

    金鑰有三種給法：貼上金鑰本身、貼上 otpauth:// 開頭的文字、讀取 QR 碼圖片
    （Google Authenticator「轉移帳戶」匯出的 QR 碼，或綁定 OTP 時網站顯示的 QR 碼；選圖檔或貼上截圖）。
    一張「轉移帳戶」的 QR 碼裡可以有好幾個帳戶，這時要在清單上選一個。
    選定之後視窗會顯示現在的驗證碼，讓使用者和手機上的比對。

    按下「儲存」或確認「移除 OTP」後視窗關閉，結果放在 self.result：
    ('set', 要存進帳號的文字)、('remove', None)，取消時是 None。真正寫進資料的是 App.apply_account_otp。
    """

    # 說明文字自己斷行（每一行都比 WRAP 短）：Tk 自動換行只會在空白的地方斷，中英文夾雜時會斷得很怪。
    GUIDE = ('金鑰有兩種給法：\n'
             '① 貼上 OTP 金鑰（綁定時顯示的那一串英數字），或 otpauth:// 開頭的文字。\n'
             '② 讀取 QR 碼圖片：手機的 Google Authenticator →「轉移帳戶」→「匯出帳戶」，\n'
             '　 把畫面上 QR 碼的截圖或照片傳到電腦，再按「選擇 QR 圖片」或「貼上 QR 截圖」。')
    EMPTY_PREVIEW = '貼上金鑰或讀取 QR 圖片之後，這裡會顯示驗證碼，讓你和手機上的比對。'
    NOTHING_USABLE = '讀到的帳戶都是這個程式不支援的類型（計次型的 HOTP，或不支援的演算法），\n沒有可以用的。'
    NOT_OTP_QR = ('這張圖片裡的 QR 碼不是 OTP 的設定。\n'
                  '請用 Google Authenticator「轉移帳戶」→「匯出帳戶」畫面上的 QR 碼，\n'
                  '或綁定 OTP 時網站顯示的 QR 碼。')
    NO_QR = '這張圖片裡找不到 QR 碼。\n請確認整個 QR 碼都在圖片裡、沒有被裁掉或反光，再試一次。'
    IMAGE_REMINDER = '這張 QR 圖片等於金鑰本身，設定完成後請把圖片刪掉（傳輸留下的副本也是）。'
    WRAP = 640

    def __init__(self, app, account):
        """建立並顯示視窗。app 是主程式（App），account 是要設定的帳號（dict，這裡只讀不改）。"""
        self.app = app
        self.account = account
        self.result = None
        # 目前讀到、可以選的 OTP 設定；略過了幾個不支援的帳戶；輸入的文字解不開時的原因。
        self.entries = []
        self.skipped = 0
        self.problem = ''
        # 最近一次是不是從圖片讀到的（是的話提醒把圖片刪掉）。
        self.from_image = False
        # 程式自己把文字填進金鑰欄時為 True，這時不重新解讀。
        self._filling = False
        parent = app.root
        self.win = tk.Toplevel(parent)
        # 先隱藏，內容建好、放到主視窗正中央之後才顯示。
        self.win.withdraw()
        self.win.title('設定 OTP')
        self.win.resizable(False, False)
        self.win.transient(parent)
        body = ttk.Frame(self.win, padding=(18, 14))
        body.pack(fill='both', expand=True)
        ttk.Label(body, text='帳號：' + str(account.get('name', '')) + '（' + self.state_text() + '）',
                  font=(UI_FONT, BASE_SIZE, 'bold')).grid(row=0, column=0, columnspan=3, sticky='w')
        ttk.Label(body, text=self.GUIDE, wraplength=self.WRAP, justify='left').grid(
            row=1, column=0, columnspan=3, sticky='w', pady=(6, 12))
        ttk.Label(body, text='OTP 金鑰').grid(row=2, column=0, sticky='w')
        self.text = tk.StringVar(master=self.win)
        self.entry = ttk.Entry(body, textvariable=self.text, width=44, show='●')
        self.entry.grid(row=2, column=1, sticky='we', padx=8)
        self.reveal = tk.BooleanVar(master=self.win, value=False)
        ttk.Checkbutton(body, text='顯示', variable=self.reveal, command=self.toggle_reveal).grid(
            row=2, column=2, sticky='w')
        tools = ttk.Frame(body)
        tools.grid(row=3, column=0, columnspan=3, sticky='w', pady=(10, 0))
        ttk.Button(tools, text='選擇 QR 圖片', command=self.pick_image).pack(side='left', padx=(0, 6))
        ttk.Button(tools, text='貼上 QR 截圖', command=self.paste_image).pack(side='left')
        # 讀到幾個帳戶、要不要選的說明；有好幾個帳戶時下面才出現清單。
        self.note = tk.StringVar(master=self.win)
        self.note_label = ttk.Label(body, textvariable=self.note, wraplength=self.WRAP, justify='left')
        self.choices = tk.Listbox(body, height=5, exportselection=False, activestyle='none',
                                  font=(UI_FONT, BASE_SIZE), bg='#fff9f6', fg='#765661',
                                  selectbackground='#e8cbd2', selectforeground='#593b48', relief='flat',
                                  highlightthickness=1, highlightbackground='#d8c3ba')
        self.choices.bind('<<ListboxSelect>>', lambda event: self.refresh_preview())
        self.preview = tk.StringVar(master=self.win)
        ttk.Label(body, textvariable=self.preview, wraplength=self.WRAP, justify='left').grid(
            row=6, column=0, columnspan=3, sticky='w', pady=(12, 0))
        self.error = tk.StringVar(master=self.win)
        self.error_label = ttk.Label(body, textvariable=self.error, foreground='#b03a4a',
                                     wraplength=self.WRAP, justify='left')
        buttons = ttk.Frame(body)
        buttons.grid(row=8, column=0, columnspan=3, sticky='e', pady=(14, 0))
        ttk.Button(buttons, text='取消', command=self.cancel).pack(side='left', padx=4)
        self.remove_button = ttk.Button(buttons, text='移除 OTP', command=self.remove)
        self.remove_button.pack(side='left', padx=4)
        if not account.get('otp_secret'):
            self.remove_button.state(['disabled'])
        ttk.Button(buttons, text='儲存', command=self.submit, style='Accent.TButton').pack(side='left', padx=4)
        self.text.trace_add('write', lambda *_: self.on_text_changed())
        self.win.bind('<Return>', lambda event: self.submit())
        self.win.bind('<Escape>', lambda event: self.cancel())
        self.win.bind('<Destroy>', self.on_destroyed)
        # 登記到主程式：主程式每隔一下會來更新這裡的驗證碼預覽（見 App.refresh_otp_display）。
        app.otp_dialog = self
        self.refresh_preview()
        show_window(self.win, parent)
        self.entry.focus_set()

    def state_text(self):
        """回傳這個帳號目前的 OTP 狀態（顯示在視窗最上面）。"""
        stored = self.account.get('otp_secret')
        if otp.from_stored(stored) is not None:
            return '已經設定 OTP，儲存新的金鑰會取代原本的'
        if stored:
            return '原本的 OTP 金鑰內容壞掉了，請重新設定'
        return '還沒有設定 OTP'

    def on_destroyed(self, event=None):
        """視窗關閉時從主程式的登記拿掉（只處理視窗本身的事件，不理裡面的元件）。"""
        if event is not None and event.widget is not self.win:
            return
        if getattr(self.app, 'otp_dialog', None) is self:
            self.app.otp_dialog = None

    def toggle_reveal(self):
        """勾選「顯示」時把金鑰顯示成文字，取消勾選時遮回圓點。"""
        self.entry.configure(show='' if self.reveal.get() else '●')

    def show_error(self, message):
        """把錯誤訊息顯示在視窗裡（按鈕上方），回傳 False。"""
        self.error.set(message)
        self.error_label.grid(row=7, column=0, columnspan=3, sticky='w', pady=(8, 0))
        keep_on_screen(self.win, self.app.root)
        return False

    def hide_error(self):
        """收起視窗裡的錯誤訊息。"""
        self.error.set('')
        self.error_label.grid_remove()

    def on_text_changed(self):
        """金鑰欄的文字改變（打字或貼上）：重新解讀成 OTP 設定。程式自己填入文字時不處理。"""
        if self._filling:
            return
        self.hide_error()
        text = clean_text(self.text.get()).strip()
        if not text:
            self.set_entries([], 0)
            return
        try:
            entries, skipped = otp.parse_text(text)
        except otp.OtpError as exc:
            self.set_entries([], 0, str(exc))
            return
        self.set_entries(entries, skipped, '' if entries else self.NOTHING_USABLE)

    def set_entries(self, entries, skipped, problem='', from_image=False):
        """換上一批讀到的 OTP 設定，更新說明、清單（有好幾個帳戶時才出現）與驗證碼預覽。

        skipped 是略過的帳戶個數（不支援的類型）；problem 是解不開時的原因；from_image 表示是從圖片讀到的。
        """
        self.entries = list(entries)
        self.skipped = int(skipped)
        self.problem = problem
        self.from_image = bool(from_image) and bool(self.entries)
        self.choices.delete(0, 'end')
        lines = []
        if len(self.entries) > 1:
            for entry in self.entries:
                self.choices.insert('end', otp.entry_label(entry))
            lines.append('讀到 ' + str(len(self.entries)) + ' 個帳戶，請選擇這個遊戲帳號要用的那一個：')
        elif self.entries and self.from_image:
            lines.append('已經從圖片讀到 1 個帳戶：' + otp.entry_label(self.entries[0]))
        if self.entries and self.skipped:
            lines.append('（另外有 ' + str(self.skipped) + ' 個帳戶是不支援的類型，已經略過。）')
        if self.from_image:
            lines.append(self.IMAGE_REMINDER)
        self.note.set('\n'.join(lines))
        if lines:
            self.note_label.grid(row=4, column=0, columnspan=3, sticky='w', pady=(10, 0))
        else:
            self.note_label.grid_remove()
        if len(self.entries) > 1:
            self.choices.grid(row=5, column=0, columnspan=3, sticky='we', pady=(6, 0))
        else:
            self.choices.grid_remove()
        self.refresh_preview()
        # 視窗因為多了說明與清單而變高時，不要讓下面的按鈕跑出螢幕。
        keep_on_screen(self.win, self.app.root)

    def chosen(self):
        """回傳目前要用的那一筆 OTP 設定；還沒有（沒輸入、解不開、有好幾個卻還沒選）時回傳 None。"""
        if len(self.entries) == 1:
            return self.entries[0]
        picked = self.choices.curselection()
        if len(self.entries) > 1 and picked and int(picked[0]) < len(self.entries):
            return self.entries[int(picked[0])]
        return None

    def refresh_preview(self):
        """更新「驗證碼預覽」那一行：選定了金鑰就顯示現在的驗證碼與剩下的秒數，否則顯示該做什麼。"""
        entry = self.chosen()
        if entry is not None:
            now = self.app.otp_now()
            text = ('驗證碼預覽：' + otp.format_code(otp.code_at(entry, now))
                    + '（還有 ' + str(otp.seconds_left(entry, now)) + ' 秒）\n'
                    + '請和手機上顯示的驗證碼比對，數字一樣才是對的。')
        elif len(self.entries) > 1:
            text = '請在上面的清單選一個帳戶，這裡會顯示它的驗證碼。'
        elif self.problem:
            text = self.problem
        else:
            text = self.EMPTY_PREVIEW
        self.preview.set(text)

    def use_image(self, source):
        """從一張圖片（檔案路徑或 PIL.Image）讀出 QR 碼裡的 OTP 設定並填進視窗；回傳是否讀到。

        讀不到（不是圖片、沒有 QR 碼、QR 碼不是 OTP 的設定）時在視窗裡顯示原因，原本填的內容不變。
        """
        self.hide_error()
        try:
            texts = otp.qr_texts(images.open_image(source))
        except otp.OtpError as exc:
            return self.show_error(str(exc))
        except ValueError as exc:
            return self.show_error('無法使用這張圖片：' + str(exc))
        if not texts:
            return self.show_error(self.NO_QR)
        entries = []
        skipped = 0
        problem = ''
        for text in texts:
            if not text.strip().lower().startswith('otpauth'):
                continue
            try:
                found, missed = otp.parse_text(text)
            except otp.OtpError as exc:
                problem = problem or str(exc)
                continue
            entries.extend(found)
            skipped += missed
        if not entries:
            return self.show_error(problem or (self.NOTHING_USABLE if skipped else self.NOT_OTP_QR))
        # 只有一個帳戶時把它填進金鑰欄（遮著的）；有好幾個時金鑰欄留空，由清單決定。
        self._filling = True
        try:
            self.text.set(otp.to_stored(entries[0]) if len(entries) == 1 else '')
        finally:
            self._filling = False
        self.set_entries(entries, skipped, from_image=True)
        return True

    def pick_image(self):
        """「選擇 QR 圖片」：選一個圖片檔，讀出裡面的 QR 碼。沒有選檔案時回傳 False。"""
        path = filedialog.askopenfilename(parent=self.win, title='選擇 QR 碼的圖片', filetypes=PICTURE_FILE_TYPES)
        if not path:
            return False
        return self.use_image(path)

    def paste_image(self):
        """「貼上 QR 截圖」：讀出剪貼簿裡那張圖片的 QR 碼；剪貼簿裡沒有圖片時提示。"""
        clip = self.app.clipboard_image()
        if clip is None:
            messagebox.showinfo('提示', '剪貼簿裡沒有圖片。\n請先複製 QR 碼的圖片（或用 Win+Shift+S 截圖），再按「貼上 QR 截圖」。',
                                parent=self.win)
            return False
        return self.use_image(clip)

    def submit(self):
        """按下「儲存」：還沒有選定金鑰時顯示原因並留在視窗（回傳 False）；選定了就記下結果並關閉（回傳 True）。"""
        entry = self.chosen()
        if entry is None:
            if len(self.entries) > 1:
                return self.show_error('請先在清單上選一個帳戶（這個遊戲帳號要用的那一個）。')
            if self.problem:
                return self.show_error(self.problem)
            return self.show_error('請貼上 OTP 金鑰，或讀取 QR 圖片。\n要拿掉這個帳號的 OTP，請按「移除 OTP」。')
        self.result = ('set', otp.to_stored(entry))
        self.win.destroy()
        return True

    def remove(self):
        """按下「移除 OTP」：確認之後記下結果並關閉（回傳 True）；帳號本來就沒有金鑰或使用者反悔時回傳 False。"""
        if not self.account.get('otp_secret'):
            return False
        sure = messagebox.askyesno(
            '移除 OTP',
            '確定要拿掉「' + str(self.account.get('name', '')) + '」的 OTP 金鑰嗎？\n\n'
            '拿掉之後，這個程式就不能再產生這個帳號的驗證碼。\n'
            '手機上的 Google Authenticator 不受影響。\n'
            '如果手機上也已經沒有這個帳號，就只能到遊戲官網重新申請 OTP。',
            default='no', parent=self.win)
        if not sure:
            return False
        self.result = ('remove', None)
        self.win.destroy()
        return True

    def cancel(self):
        """按下「取消」或 Esc：不留結果，直接關閉。"""
        self.win.destroy()


# ---------------------------------------------------------------------------
# 表格編輯器的登記協定（App.table_editors）
# ---------------------------------------------------------------------------
#
# App.table_editors 是 {id(表格 dict): 編輯器物件}，同一張表只會有一個編輯器（D-07）。
# 編輯器是 table_editor.TableEditor（表格視窗在 table_editor.py）。登記在裡面的物件必須提供：
#
#   editor.table     正在編輯的表格 dict（就是 data['tables'] 裡的那個物件，不是複本）。
#   editor.close()   先提交正在輸入的儲存格，再關閉視窗。不可以詢問使用者、不可以丟出錯誤，
#                    重複呼叫也不可以出錯。
#   editor.lift()    把視窗拉到最前面並取得輸入焦點。
#
# 選用（有提供才會被呼叫）：
#
#   editor.update_title()         主視窗改了表格名稱之後，更新視窗標題。
#   editor.refresh_save_state()   App 每次存檔之後，更新「尚未儲存」的標示。
#
# 視窗建立時呼叫 app.register_table_editor(editor)；視窗被使用者關閉時呼叫
# app.unregister_table_editor(editor)。刪除表格與還原備份時，App 會呼叫
# app.close_table_editors(table=None)，它先把編輯器從登記表拿掉，再呼叫 editor.close()（D-06）。

class App:
    """主視窗：五個分頁（冒險總覽、角色資料、貓貓航空、遊戲筆記、帳號管理）與所有操作。

    全域搜尋不是分頁：搜尋框在冒險總覽的標題列右邊，結果彈出在搜尋框下方。
    """

    ACCOUNT_FIELDS = [('name', '帳號暱稱'), ('login', '登入帳號'), ('password', '登入密碼'), ('memo', '備註')]
    # 「視窗置頂」按鈕上的文字（關、開）。
    TOPMOST_OFF_TEXT = '視窗置頂'
    TOPMOST_ON_TEXT = '✓ 視窗置頂'

    def __init__(self, root, vault=None):
        """建立主視窗。vault 可以傳入已經開啟的 Vault（測試用）；沒有傳就詢問主密碼解鎖。"""
        self.root = root
        root.title(APP + ' ' + VERSION)
        root.geometry('1260x820')
        root.minsize(1000, 650)
        root.configure(bg='#f8f1f1')
        # 已開啟的表格編輯器登記表：{id(表格 dict): 編輯器}，協定見 App 上方「登記協定」的說明。
        self.table_editors = {}
        # 各清單「代號 → 資料物件」的對照，用來在重新整理後還原選取（D-14）。
        self._tree_records = {}
        # 冒險總覽卡片的縮圖快取：{縮圖的 base64 內容: PhotoImage 或 None（解不開）}。
        # 依內容快取，重新整理時不重複解碼；圖片物件留在這裡也不會被回收（規格第 11 節）。
        self._thumb_cache = {}
        # 目前畫面上每張角色卡片的照片框（順序與 data['characters'] 相同）。
        self.card_boxes = []
        # 最近一次存檔失敗、記憶體裡的修改還沒寫進磁碟時為 True。
        self.unsaved = False
        # 畫面是否已經建立完成（解鎖被取消時維持 False）。
        self.ready = False
        # 畫面設定（各清單的排序方式），存在 data/settings.json。
        self.settings = load_settings()
        self.sort_state = sort_state_from(self.settings)
        # 各清單的排序方式要記在哪個名稱底下 → 那張清單的欄位標題（建立清單時登記）。
        self.sort_columns = {}
        # v3.1：視窗是不是置頂；OTP 更新與清剪貼簿的計時工作；剛複製、時間到要清掉的那段文字；開著的「設定 OTP」視窗。
        self.topmost = False
        self._otp_job = None
        self._clipboard_job = None
        self._copied_secret = None
        self._copied_what = ''
        self.otp_dialog = None
        self.vault = vault if vault is not None else Vault()
        if self.vault.data is None:
            self.unlock()
            if self.vault.data is not None and not self.upgrade_pictures():
                self.vault.data = None
        if self.vault.data is None:
            root.destroy()
            return
        self.build()
        root.protocol('WM_DELETE_WINDOW', self.on_close)
        # v3.1：主視窗不見時取消還沒執行的計時工作；上次開著「視窗置頂」的話這次照舊。
        root.bind('<Destroy>', self.on_root_destroyed, add='+')
        if self.settings.get('topmost') is True:
            self.apply_topmost(True)
        self.ready = True
        if vault is None:
            # 正式啟動時：畫面出來之後再清理沒人用的圖片（一天最多一次，見 clean_pictures_quietly）。
            root.after(800, self.clean_pictures_quietly)

    @property
    def data(self):
        """解密後的整份資料（dict）。"""
        return self.vault.data

    # ----------------------------------------------------------------- 解鎖

    def unlock(self):
        """啟動時解鎖或建立資料庫；使用者取消時直接返回（vault.data 維持 None）。"""
        if not VAULT.exists():
            # D-26：資料檔不見了但自動備份還在，先說清楚再決定要不要建立新的。
            if auto_backup_files() and not self.confirm_missing_vault():
                return
            # 可攜版第一次啟動：這台電腦若有舊版資料，詢問是否複製一份過來（原檔保留）。
            if legacy_vault_path().exists():
                wanted = messagebox.askyesno(
                    '找到舊版資料',
                    '這台電腦有舊版（安裝版）的資料：\n' + str(legacy_vault_path())
                    + '\n\n要複製一份到可攜版資料夾嗎？\n（原本的檔案不會被刪除；主密碼不變）'
                    + '\n\n選「否」會建立全新的空白資料庫。',
                    parent=self.root)
                if wanted:
                    try:
                        import_legacy_vault()
                    except OSError as exc:
                        messagebox.showerror('複製失敗', str(exc), parent=self.root)
                        return
        if VAULT.exists():
            self.ask_master_password()
        else:
            self.create_master_password()

    def confirm_missing_vault(self):
        """資料檔不見但自動備份還在時（D-26）：說明備份的位置與數量，回傳使用者是否仍要建立新資料庫。"""
        return messagebox.askyesno(
            '找不到資料檔',
            '找不到資料檔：\n' + str(VAULT) + '\n\n' + backup_hint()
            + '\n\n要改成建立全新的空白資料庫嗎？\n（選「否」會結束程式，讓你先把備份檔放回去。）',
            default='no', parent=self.root)

    # 密碼框裡把表情符號刪到只剩一半時的說明（這種密碼之後很難再打出一模一樣的，所以不接受）。
    BROKEN_PASSWORD_TEXT = ('密碼裡有不完整的字元（例如被刪到只剩一半的表情符號）。\n'
                            '請把密碼整個清掉後重新輸入。')

    def create_master_password(self):
        """第一次使用：請使用者設定主密碼（輸入兩次），然後建立空白資料庫。

        太短、含有不完整的字元（刪到一半的表情符號）或兩次輸入不同，都說明原因後重新問。
        """
        messagebox.showinfo('首次使用', '請建立主密碼（至少 6 個字元）。\n遺失主密碼將無法復原加密資料。',
                            parent=self.root)
        while True:
            first = simpledialog.askstring('建立主密碼', '設定主密碼：', show='●', parent=self.root)
            if first is None:
                return
            if len(first) < 6:
                messagebox.showerror('密碼太短', '請至少輸入 6 個字元。', parent=self.root)
                continue
            if has_broken_characters(first):
                messagebox.showerror('密碼無法使用', self.BROKEN_PASSWORD_TEXT, parent=self.root)
                continue
            second = simpledialog.askstring('確認主密碼', '再次輸入：', show='●', parent=self.root)
            if first != second:
                messagebox.showerror('不一致', '兩次輸入不同。', parent=self.root)
                continue
            self.vault.open(first)
            return

    # 啟動時最多可以輸入幾次主密碼。
    UNLOCK_ATTEMPTS = 5

    def ask_master_password(self):
        """詢問主密碼並開啟資料檔，最多 5 次。資料檔損毀時提示自動備份的位置與數量（D-26）。

        資料檔裡加密的內容如果壞了（外層格式還看得懂），解密失敗的樣子和「密碼打錯」一模一樣，
        程式分不出來。所以最後一次失敗時，訊息會說明資料檔也可能是損毀了，並附上自動備份的
        位置、數量與復原方法，使用者才不會以為只是自己忘了密碼。
        """
        for attempt in range(1, self.UNLOCK_ATTEMPTS + 1):
            password = simpledialog.askstring('解鎖資料庫', '請輸入主密碼：', show='●', parent=self.root)
            if password is None:
                return
            try:
                if self.vault.open(password):
                    return
            except OSError as exc:
                messagebox.showerror(
                    '無法讀取資料檔',
                    '無法讀取資料檔：\n' + str(VAULT) + '\n（' + str(exc) + '）\n\n' + backup_hint(),
                    parent=self.root)
                return
            except (ValueError, KeyError):
                messagebox.showerror(
                    '檔案錯誤',
                    '加密資料庫的格式有誤，無法開啟：\n' + str(VAULT) + '\n\n' + backup_hint(),
                    parent=self.root)
                return
            messagebox.showerror('解鎖失敗', self.unlock_failure_text(attempt), parent=self.root)

    def unlock_failure_text(self, attempt):
        """組出第 attempt 次解鎖失敗時的訊息。

        還有機會時只說密碼錯誤與剩下的次數；最後一次失敗時加上「資料檔也可能已經損毀」
        的說明與 backup_hint()（自動備份資料夾的位置、數量與復原方法，D-26）。
        """
        left = self.UNLOCK_ATTEMPTS - attempt
        if left > 0:
            return '主密碼錯誤。（還可以再試 ' + str(left) + ' 次）'
        return ('還是無法解鎖（已經連續 ' + str(self.UNLOCK_ATTEMPTS) + ' 次），程式即將結束。\n\n'
                '最常見的原因是主密碼錯誤。\n'
                '如果確定主密碼沒有打錯，資料檔可能已經損毀\n'
                '（加密的內容壞掉時，看起來和密碼錯誤一模一樣）：\n' + str(VAULT) + '\n\n'
                + backup_hint())

    # ----------------------------------------------------------------- 圖片搬出資料檔（v2.9）

    def upgrade_pictures(self):
        """解鎖之後：資料裡還有存在資料檔裡的舊圖片時自動轉換（Vault.upgrade_pictures），回傳可不可以繼續開啟。

        轉換期間顯示「正在升級」的小視窗；成功後說明搬了幾張、升級前的完整備份在哪裡。
        失敗時說明原本的資料檔沒有改變、下次開啟會再試，然後回傳 False（程式結束，不拿半套的資料繼續用）。
        """
        count = legacy_picture_count(self.vault.data)
        if not count:
            return True
        busy = tk.Toplevel(self.root)
        busy.withdraw()
        busy.title('正在升級資料')
        busy.resizable(False, False)
        busy.transient(self.root)
        busy.protocol('WM_DELETE_WINDOW', lambda: None)
        message = tk.StringVar(master=busy)
        intro = ('第一次用 ' + VERSION + ' 開啟這份資料：\n正在把 ' + str(count) + ' 張圖片搬出資料檔，'
                 '請稍候，不要關閉程式或拔掉隨身碟。')
        message.set(intro)
        ttk.Label(busy, textvariable=message, padding=24, justify='left').pack()

        def progress(number, total):
            """每搬好一張就更新小視窗上的進度（只重畫，不處理滑鼠與鍵盤）。"""
            if number == total or number % 5 == 0:
                message.set(intro + '\n\n已完成 ' + str(number) + ' ／ ' + str(total) + ' 張')
                busy.update_idletasks()

        try:
            show_window(busy, self.root, modal=False)
            busy.update_idletasks()
        except tk.TclError:
            pass
        try:
            report = self.vault.upgrade_pictures(progress)
        except Exception as exc:
            log_exception(exc)
            busy.destroy()
            messagebox.showerror(
                '升級沒有完成',
                '把圖片搬出資料檔的過程沒有完成。\n原本的資料檔沒有任何改變，資料都還在。\n\n'
                '原因：' + type(exc).__name__ + '：' + str(exc) + '\n\n'
                '程式會先結束。排除問題（例如隨身碟空間不夠、被拔掉）之後再開一次，會自動重新轉換。',
                parent=self.root)
            return False
        busy.destroy()
        lines = ['資料已經升級成 ' + VERSION + ' 的格式。', '',
                 '・' + str(report['pictures']) + ' 張筆記圖片與角色照片，搬到了 data\\images 資料夾。']
        if report.get('backup'):
            lines += ['・升級前的完整資料檔另外存了一份：', str(report['backup']),
                      '  這一份不會被自動刪除；用舊版程式或「還原備份」都打得開。']
        if self.vault.backup_error is not None:
            lines += ['', '（今天的每日備份沒有成功：' + str(self.vault.backup_error) + '）']
        messagebox.showinfo('升級完成', '\n'.join(lines), parent=self.root)
        return True

    def clean_pictures_quietly(self):
        """清理 data/images 裡沒人用的圖片（Vault.clean_unused_pictures），一天最多一次，不顯示任何訊息。

        回傳刪了幾個；今天已經清過、無法確定（例如有自動備份讀不出來）或出錯時回傳 None。
        出錯只寫進錯誤記錄檔。確實檢查過才記下日期，無法確定的話下次開啟會再試。
        """
        if self.data is None:
            return None
        today = now().strftime('%Y-%m-%d')
        if self.settings.get('picture_cleanup') == today:
            return None
        try:
            removed = self.vault.clean_unused_pictures()
        except Exception as exc:
            log_exception(exc, self.sensitive_strings())
            return None
        if removed is not None:
            self.settings['picture_cleanup'] = today
            save_settings(self.settings)
        return removed

    # ----------------------------------------------------------------- 存檔與安全網

    def save(self):
        """把資料寫回資料檔，成功回傳 True。

        失敗時顯示原因、詢問是否把資料另存到其他位置（緊急出口），並回傳 False；
        這時修改還在記憶體裡，self.unsaved 會是 True，狀態列也會提示。
        """
        try:
            self.vault.save()
        except Exception as exc:
            self.unsaved = True
            self.set_status('⚠ 尚未儲存：最近的修改還沒有寫入資料檔')
            self.notify_table_editors('refresh_save_state')
            self.offer_emergency_save(exc)
            return False
        if self.unsaved:
            self.unsaved = False
            self.set_status('✦ 已儲存：資料已寫入資料檔')
        if self.vault.backup_error is not None:
            # 資料本身已經存好；只是今天的自動備份沒做成，下次存檔會再試（D-25）。
            self.set_status('⚠ 資料已儲存，但今天的自動備份沒有成功（下次存檔時會再試）')
        self.notify_table_editors('refresh_save_state')
        return True

    def set_status(self, text):
        """更新視窗最下方的狀態列；畫面還沒建立時不做事。"""
        status = getattr(self, 'status', None)
        if status is not None:
            status.set(text)

    def offer_emergency_save(self, exc):
        """存檔失敗時的緊急出口：說明原因，詢問要不要把記憶體中的資料另存到別的位置。回傳是否另存成功。"""
        wanted = messagebox.askyesno(
            '儲存失敗',
            '無法寫入資料檔：\n' + str(VAULT) + '\n原因：' + str(exc)
            + '\n\n剛才的修改還在程式裡，但還沒有寫入磁碟。'
            + '\n要先把目前的資料另存到其他位置嗎？（備份壓縮檔：資料檔是加密的、主密碼相同，圖片一起帶走）',
            parent=self.root)
        while wanted:
            path = filedialog.asksaveasfilename(
                parent=self.root, defaultextension='.zip',
                initialfile='RO緊急另存_' + now().strftime('%Y%m%d_%H%M') + '.zip',
                filetypes=[('備份壓縮檔', '*.zip'), ('只有資料檔（不含圖片）', '*.roenc')])
            if not path:
                return False
            try:
                _added, problems = self.vault.dump_to(path)
            except Exception as error:
                wanted = messagebox.askyesno(
                    '另存失敗', '無法寫入：\n' + str(path) + '\n原因：' + str(error) + '\n\n要換一個位置再試嗎？',
                    parent=self.root)
                continue
            kind = ('完整的備份（加密的資料檔加上圖片）' if Path(path).suffix.lower() == '.zip'
                    else '加密的資料檔（不含圖片，圖片仍在 data\\images）')
            messagebox.showinfo(
                '已另存',
                '目前的資料已另存到：\n' + str(path)
                + '\n\n這是' + kind + '。排除問題（例如磁碟已滿、隨身碟被拔除）之後，'
                + '可以用「還原備份」把它讀回來。' + self._picture_problem_note(problems),
                parent=self.root)
            return True
        return False

    @staticmethod
    def _picture_problem_note(problems):
        """組出「有幾張圖片沒有放進備份」的提醒；全部都有放進去時回傳空字串。"""
        if not problems:
            return ''
        return ('\n\n注意：有 ' + str(len(problems)) + ' 張圖片找不到或已經損毀，沒有放進備份'
                '（畫面上那些位置會顯示「圖片遺失」或「無法顯示」）。')

    def backup_before(self, tag):
        """操作前備份（呼叫 Vault.backup_before）。失敗只提醒、不中斷操作；回傳備份是否成功。"""
        try:
            self.vault.backup_before(tag)
        except Exception as exc:
            messagebox.showwarning(
                '備份未完成',
                '操作前的自動備份沒有成功，操作會繼續進行。\n原因：' + str(exc),
                parent=self.root)
            return False
        return True

    def sensitive_strings(self):
        """回傳不可以出現在錯誤記錄檔裡的字串（所有帳號的登入帳號、密碼與 OTP 金鑰），給錯誤回報遮蔽用。"""
        words = []
        for account in (self.data or {}).get('accounts', []):
            if isinstance(account, dict):
                words.append(account.get('password'))
                words.append(account.get('login'))
                # v3.1：OTP 金鑰（存的那一行，以及裡面的金鑰本身）。
                words.append(account.get('otp_secret'))
                entry = otp.from_stored(account.get('otp_secret'))
                if entry is not None:
                    words.append(entry['secret'])
        return [str(word) for word in words if word]

    def hint(self, text, parent=None):
        """顯示一則「提示」訊息（例如沒有選取就按了修改或刪除，D-14）。

        parent 是訊息要依附的視窗（從子視窗提示時傳入，訊息才會出現在那個視窗前面），預設是主視窗。
        """
        messagebox.showinfo('提示', text, parent=parent if parent is not None else self.root)

    # ----------------------------------------------------------------- 表格編輯器登記表

    def register_table_editor(self, editor):
        """登記一個表格編輯器（協定見 App 上方「登記協定」的說明）；同一張表原本的登記會被取代。"""
        self.table_editors[id(editor.table)] = editor

    def unregister_table_editor(self, editor):
        """把一個編輯器從登記表拿掉（視窗關閉時呼叫）；沒有登記過也不會出錯。"""
        for key, value in list(self.table_editors.items()):
            if value is editor:
                del self.table_editors[key]

    def find_table_editor(self, table):
        """回傳正在編輯這張表格的編輯器；沒有就回傳 None。"""
        editor = self.table_editors.get(id(table))
        if editor is not None and getattr(editor, 'table', None) is table:
            return editor
        return None

    def close_table_editors(self, table=None):
        """關閉指定表格（table 是表格 dict）或全部表格的編輯器，回傳關閉了幾個（D-06）。

        每個編輯器的 close() 會先提交正在輸入的那一格再關視窗。
        其中一個關閉時出錯也不會擋住其他的：錯誤寫進記錄檔後繼續。
        """
        closed = 0
        for key, editor in list(self.table_editors.items()):
            if table is not None and getattr(editor, 'table', None) is not table:
                continue
            self.table_editors.pop(key, None)
            try:
                editor.close()
            except Exception as exc:
                log_exception(exc, self.sensitive_strings())
            closed += 1
        return closed

    def place_child(self, win, size=None):
        """把子視窗（例如表格編輯器）放到主視窗的正中央、不跑出螢幕（見 place_window），回傳 (x, y)。"""
        return place_window(win, self.root, size)

    def open_table_editor(self, table):
        """開啟某張表格的編輯器並回傳它；已經開著時只把原本的視窗拉到前面，不會開第二個（D-07）。"""
        existing = self.find_table_editor(table)
        if existing is not None:
            existing.lift()
            return existing
        return table_editor.TableEditor(self, table)

    def notify_table_editors(self, method, table=None):
        """呼叫已開啟的編輯器上名叫 method 的選用方法（例如 update_title、refresh_save_state）。

        table 有給時只通知那張表格的編輯器。編輯器沒有這個方法就略過；
        其中一個出錯也不影響其他的，錯誤寫進記錄檔。回傳通知了幾個。
        """
        notified = 0
        for editor in list(self.table_editors.values()):
            if table is not None and getattr(editor, 'table', None) is not table:
                continue
            action = getattr(editor, method, None)
            if not callable(action):
                continue
            try:
                action()
            except Exception as exc:
                log_exception(exc, self.sensitive_strings())
            notified += 1
        return notified

    def export_table_to(self, table, path, parent=None):
        """把表格匯出成 CSV；檔案寫不進去（例如正被 Excel 開著）時顯示訊息。回傳是否成功（D-30）。"""
        try:
            export_table_csv(table, path)
        except OSError as exc:
            messagebox.showerror(
                '匯出失敗',
                '無法寫入檔案：\n' + str(path) + '\n\n檔案可能正被其他程式（例如 Excel）開啟，'
                + '或是這個位置不能寫入。請關閉該檔案或換一個檔名再試。\n原因：' + str(exc),
                parent=parent or self.root)
            return False
        return True

    def copy(self, text, secret=False, what=''):
        """把文字放進剪貼簿，並在狀態列提醒剪貼簿可能被其他程式讀取。

        secret 為 True（密碼、OTP 驗證碼）時，CLIPBOARD_CLEAR_SECONDS 秒後會嘗試把它從剪貼簿清掉
        （v3.1，見 clear_copied_secret）；what 是狀態列上對這段文字的稱呼（例如「密碼」）。
        複製不需要清除的文字（登入帳號）時，之前排定的清除一併取消：剪貼簿裡已經不是那段密碼了。
        """
        self.cancel_clipboard_clear()
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.root.update()
        if secret and text:
            self._copied_secret = text
            self._copied_what = what
            self._clipboard_job = self.root.after(int(CLIPBOARD_CLEAR_SECONDS * 1000), self.clear_copied_secret)
            self.status.set('已複製' + what + '，' + str(CLIPBOARD_CLEAR_SECONDS)
                            + ' 秒後會嘗試清除剪貼簿（剪貼簿歷史 Win+V 清不到；其他程式也可能讀取剪貼簿）')
        else:
            self.status.set('已複製到剪貼簿（請留意其他程式可能讀取剪貼簿）')

    def cancel_clipboard_clear(self):
        """取消排定的「清除剪貼簿」，並忘掉剛才複製的那段文字（不動剪貼簿）。"""
        job, self._clipboard_job = self._clipboard_job, None
        self._copied_secret = None
        if job is not None:
            try:
                self.root.after_cancel(job)
            except tk.TclError:
                pass

    def clear_copied_secret(self):
        """時間到（或程式要關閉）時嘗試清除剪貼簿，回傳是否清除（v3.1）。

        剪貼簿裡還是剛才複製的那一段（密碼或 OTP 驗證碼）才清掉；使用者已經複製了別的東西就不動。
        Windows 的剪貼簿歷史（Win+V）裡已經留下的那一份清不到。
        """
        secret, what = self._copied_secret, self._copied_what
        self.cancel_clipboard_clear()
        if not secret:
            return False
        try:
            current = self.root.clipboard_get()
        except tk.TclError:
            # 剪貼簿是空的，或裡面不是文字（例如使用者後來複製了一張圖）。
            return False
        if current != secret:
            return False
        if not empty_system_clipboard():
            try:
                self.root.clipboard_clear()
                self.root.update()
            except tk.TclError:
                return False
        self.set_status('已清除剪貼簿裡的' + (what or '內容') + '（剪貼簿歷史 Win+V 裡的要自己清）')
        return True

    def cancel_timers(self):
        """取消還沒執行的計時工作（OTP 的更新、清除剪貼簿）；不動剪貼簿。"""
        job, self._otp_job = self._otp_job, None
        if job is not None:
            try:
                self.root.after_cancel(job)
            except tk.TclError:
                pass
        self.cancel_clipboard_clear()

    def on_root_destroyed(self, event=None):
        """主視窗被銷毀時取消計時工作，免得視窗不見之後才被叫到（只處理主視窗本身的事件）。"""
        if event is not None and event.widget is not self.root:
            return
        self.cancel_timers()

    # ----------------------------------------------------------------- 視窗置頂（v3.1）

    def toggle_topmost(self):
        """按下「視窗置頂」：開著就關掉、關著就打開，並記在設定裡（下次開啟照舊）。回傳新的狀態。"""
        return self.apply_topmost(not self.topmost, remember=True)

    def apply_topmost(self, on, remember=False):
        """把主視窗設成置頂（on 為 True）或取消，已經開著的子視窗一起跟著改，並更新按鈕的樣子。回傳新的狀態。

        remember 為 True 時把狀態寫進 data/settings.json；寫不進去也照樣生效，只是下次開啟不會記得。
        """
        self.topmost = bool(on)
        set_topmost(self.root, self.topmost)
        for widget in walk_widgets(self.root):
            if isinstance(widget, tk.Toplevel) and widget is not self.root:
                set_topmost(widget, self.topmost)
        button = getattr(self, 'topmost_button', None)
        if button is not None:
            button.configure(text=self.TOPMOST_ON_TEXT if self.topmost else self.TOPMOST_OFF_TEXT,
                             style='StyleOn.TButton' if self.topmost else 'TButton')
        if remember:
            self.settings['topmost'] = self.topmost
            save_settings(self.settings)
            self.set_status('視窗置頂：' + ('已開啟（這個視窗會固定在其他視窗上面）' if self.topmost else '已關閉'))
        return self.topmost

    def build(self):
        """建立主視窗的外觀：配色與字型、標題列、右上角的按鈕、六個分頁與狀態列。"""
        # 乾燥玫瑰 × 奶油鉑金：Tk 的 ttk 控制項使用仿透光的淺色層次。
        # v2.9 字體整體放大一級（BASE_SIZE）；輸入框、下拉選單與小對話框用的是 Tk 的具名字型，也一起放大。
        rose='#e7c5cc'; paper='#fffaf5'; ink='#65535b'; platinum='#c8b7a5'
        set_named_fonts(self.root)
        style=ttk.Style(self.root);style.theme_use('clam')
        style.configure('.',font=(UI_FONT,BASE_SIZE),background=paper,foreground=ink)
        style.configure('TFrame',background=paper)
        style.configure('TLabel',background=paper,foreground=ink)
        style.configure('TButton',padding=(13,8),background='#f7e9e9',foreground='#6b4e5b',borderwidth=1,relief='flat',bordercolor='#d7c0b9',lightcolor='#fffdf9',darkcolor='#d7c0b9')
        style.map('TButton',background=[('active','#f0d9df'),('pressed','#e7c4ce')])
        style.configure('Accent.TButton',background='#e9c9d0',foreground='#65424f',font=(UI_FONT,BASE_SIZE,'bold'),bordercolor='#cbb7a5')
        style.map('Accent.TButton',background=[('active','#f0d4db')])
        # 筆記編輯工具列的樣式按鈕：游標所在（或選取）的文字已經有這個樣式時，按鈕換成「已套用」的顏色。
        style.configure('StyleOn.TButton',background='#d9a3b4',foreground='#4f2f3c',bordercolor='#9e6b7a',relief='sunken')
        style.map('StyleOn.TButton',background=[('active','#e0b2c0')])
        style.configure('TNotebook',background='#f5e9e9',borderwidth=0,tabmargins=(10,6,0,0))
        style.configure('TNotebook.Tab',padding=(18,11),background='#efe0e1',foreground='#765d65',font=(UI_FONT,BASE_SIZE,'bold'))
        style.map('TNotebook.Tab',background=[('selected',paper),('active','#f8edef')],foreground=[('selected','#9d6478')])
        style.configure('Treeview',background='#fffdfb',fieldbackground='#fffdfb',foreground=ink,rowheight=40,borderwidth=0,font=(UI_FONT,BASE_SIZE))
        style.configure('Treeview.Heading',background='#f0e1e1',foreground='#765d65',padding=(1,10),font=(UI_FONT,BASE_SIZE,'bold'),relief='flat')
        style.configure('Compact.Treeview',rowheight=32)
        style.map('Treeview.Heading',background=[('active','#ead3d7')])
        style.map('Treeview',background=[('selected','#eed0d8')],foreground=[('selected','#593b48')])
        style.configure('TEntry',padding=6,fieldbackground='#fffdfa')
        style.configure('TCombobox',padding=5,fieldbackground='#fffdfa')
        style.configure('TScrollbar',background='#edd9dc',troughcolor='#fff8f6')
        style.configure('Move.TButton',padding=(4,5),font=('Segoe UI Symbol',BASE_SIZE+2))
        style.configure('Status.TLabel',background='#efe1e2',foreground='#765d65',padding=(16,8))
        # v3.1：OTP 倒數的進度條。
        style.configure('Otp.Horizontal.TProgressbar',troughcolor='#f3e6e6',background='#d9a3b4',bordercolor='#d7c0b9',lightcolor='#e4b8c5',darkcolor='#c98ea1')
        header=tk.Frame(self.root,bg='#f1dfe1',height=92,highlightbackground='#c8b7a5',highlightthickness=2)
        header.pack(fill='x');header.pack_propagate(False)
        title=tk.Frame(header,bg='#f1dfe1');title.pack(side='left',padx=22,pady=9)
        tk.Label(title,text='✦  RO 冒險筆記',font=(UI_FONT,22,'bold'),bg='#f1dfe1',fg='#885d70').pack(anchor='w')
        tk.Label(title,text='RO 冒險資料管理  ·  '+VERSION,font=('Segoe UI',10),bg='#f1dfe1',fg='#967b81').pack(anchor='w',pady=(1,0))
        actions=ttk.Frame(header);actions.pack(side='right',padx=18,pady=18)
        ttk.Button(actions,text='變更主密碼',command=self.change_master_password).pack(side='right',padx=4)
        ttk.Button(actions,text='備份資料',command=self.backup).pack(side='right',padx=4)
        ttk.Button(actions,text='還原備份',command=self.restore).pack(side='right',padx=4)
        # v3.1：「視窗置頂」開關，按一下固定在其他視窗上面，再按一下取消。
        self.topmost_button=ttk.Button(actions,text=self.TOPMOST_OFF_TEXT,command=self.toggle_topmost)
        self.topmost_button.pack(side='right',padx=4)
        self.nb=ttk.Notebook(self.root);self.nb.pack(fill='both',expand=True,padx=16,pady=(10,6))
        self.pages={}
        for name in ('冒險總覽','角色資料','貓貓航空﹉∥','遊戲筆記','帳號管理'):
            frame=ttk.Frame(self.nb,padding=(22,16));self.nb.add(frame,text={'冒險總覽':'✧ 冒險總覽','帳號管理':'✦ 帳號管理','角色資料':'♜ 角色資料','遊戲筆記':'✎ 遊戲筆記','貓貓航空﹉∥':'✈ 貓貓航空﹉∥'}[name]);self.pages[name]=frame
        self.status=tk.StringVar(value='✦ 本機加密資料庫   ·   主密碼保護已啟用   ·   不連線、不自動登入遊戲')
        ttk.Label(self.root,textvariable=self.status,style='Status.TLabel',anchor='w').pack(fill='x',side='bottom',before=self.nb)  # 狀態列先排進版面（貼在最下面），視窗變矮時才不會被分頁擠掉（v2.9）
        self.account_page();self.character_page();self.notes_page();self.airline_page();self.dashboard_page();self.nb.bind('<<NotebookTabChanged>>',self.tab_changed)

    def tree(self, parent, cols, widths=None, selectmode='browse', sort_key=None):
        """建立一個帶垂直捲軸的清單（Treeview）並回傳；cols 是欄位標題，widths 是各欄寬度。

        selectmode 預設是單選（'browse'），沒有特別指定的清單都不受影響；
        可以批量操作的清單傳 'extended'（Ctrl／Shift 加滑鼠點選多筆，Ctrl+A 全選，規格第 10 節）。
        sort_key 有給時（SORT_DEFAULTS 裡的名稱），點欄位標題就照那一欄排序，再點一次反過來（v2.9）。
        """
        frame = ttk.Frame(parent)
        frame.pack(fill='both', expand=True, pady=6)
        tree = ttk.Treeview(frame, columns=cols, show='headings', selectmode=selectmode)
        if sort_key is not None:
            self.sort_columns[sort_key] = (tree, list(cols))
        for position, column in enumerate(cols):
            # 標題與內容都靠左，欄位標題才會對齊下面的資料
            tree.heading(column, text=column, anchor='w')
            if sort_key is not None:
                tree.heading(column, command=lambda name=column: self.sort_by(sort_key, name))
            tree.column(column, width=(widths[position] if widths else 150), minwidth=70, anchor='w')
        scroll = ttk.Scrollbar(frame, orient='vertical', command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        tree.pack(side='left', fill='both', expand=True)
        scroll.pack(side='right', fill='y')
        if selectmode == 'extended':
            tree.bind('<Control-a>', lambda event: self.select_all_rows(tree))
            tree.bind('<Control-A>', lambda event: self.select_all_rows(tree))
        return tree

    # ----------------------------------------------------------------- 清單排序（v2.9）

    # 各清單排序方式改變之後，要呼叫哪一個方法重新整理。
    SORT_REFRESH = {'accounts': 'refresh_accounts', 'characters': 'refresh_characters',
                    'routes': 'refresh_airline', 'library': 'refresh_notes'}

    def sort_by(self, key, column):
        """點了清單 key 的欄位標題 column：改成照這一欄排序（已經是這一欄時反過來），記住並重新整理。

        只改畫面上的順序，資料的順序（以及冒險總覽卡片的順序）不動。回傳新的排序方式 (欄位標題, 是否反向)。
        排序方式寫進 data/settings.json；寫不進去也照樣排序，只是下次開啟不會記得。
        """
        current = self.sort_state.get(key)
        descending = (not current[1]) if current and current[0] == column else False
        self.sort_state[key] = (column, descending)
        self.settings['sort'] = {name: [state[0], state[1]] for name, state in self.sort_state.items() if state}
        save_settings(self.settings)
        getattr(self, self.SORT_REFRESH[key])()
        return self.sort_state[key]

    def arrange_rows(self, key, rows):
        """照清單 key 目前的排序方式排好 rows（[(代號, 顯示值, 資料物件), ...]），並更新欄位標題上的 ▲ ▼。

        沒有排序（照資料的順序）時原樣回傳。代號不變，所以選取、修改、刪除仍然作用在同一筆資料。
        """
        tree, cols = self.sort_columns.get(key, (None, []))
        state = self.sort_state.get(key)
        if state and state[0] not in cols:
            state = None
        if tree is not None:
            for column in cols:
                tree.heading(column, text=heading_text(column, state))
        if not state:
            return list(rows)
        tiebreak = SORT_TIEBREAK.get(key)
        tie_position = cols.index(tiebreak) if tiebreak in cols else None
        return sort_rows(rows, cols.index(state[0]), state[1], tie_position)

    # ----------------------------------------------------------------- 清單的選取

    def selected(self, tree):
        """回傳清單目前選取的第一筆的索引（整數）；沒有選取回傳 None。"""
        sel = tree.selection()
        return int(sel[0]) if sel else None

    def selected_indexes(self, tree):
        """回傳清單上所有選取項目的索引（整數，由小到大）；沒有選取回傳空清單。

        只能用在「代號就是資料索引」的清單（帳號、角色、航點）。
        """
        return sorted(int(iid) for iid in tree.selection())

    def select_all_rows(self, tree):
        """選取清單上的每一筆（Ctrl+A）。回傳 'break'，不再交給其他按鍵處理。"""
        tree.selection_set(tree.get_children())
        return 'break'

    def only_one_hint(self, count, noun):
        """選取多筆卻按了一次只能處理一筆的功能（例如修改）時的提示（規格第 10 節）。"""
        self.hint('請只選取一筆' + noun + '（目前選取了 ' + str(count) + ' 筆）。')

    def pick_one(self, tree, noun, action='修改'):
        """給一次只能處理一筆的功能用：剛好選取一筆時回傳它的索引，否則提示並回傳 None。

        沒有選取：提示「請先選取要…的…」（D-14）；選取多筆：提示「請只選取一筆」（規格第 10 節）。
        """
        indexes = self.selected_indexes(tree)
        if not indexes:
            self.hint('請先選取要' + action + '的' + noun + '。')
            return None
        if len(indexes) > 1:
            self.only_one_hint(len(indexes), noun)
            return None
        return indexes[0]

    # ----------------------------------------------------------------- 批量刪除（規格第 10 節）

    # 各類資料刪除前備份用的標籤，以及實際執行刪除的 records 函式名稱。
    DELETE_TAGS = {'accounts': '刪除帳號', 'characters': '刪除角色', 'routes': '刪除航點',
                   'library': '刪除筆記表格'}
    DELETE_FUNCTIONS = {'accounts': 'delete_accounts', 'characters': 'delete_characters',
                        'routes': 'delete_routes', 'library': 'delete_library_items'}

    def delete_records(self, kind, indexes):
        """批量刪除的執行階段（不詢問）：操作前備份 → 刪除 → 存檔 → 重新整理，回傳 records 的刪除摘要。

        kind 是 'accounts'、'characters'、'routes'（indexes 是索引清單），或 'library'
        （indexes 是 [('notes', 索引), ('tables', 索引), ...]）。連動規則全部在 records.delete_*，
        與 v2.4 逐筆刪除的結果相同。要刪的表格如果開著編輯視窗，會先關閉（D-06，
        關閉時會先提交輸入中的那一格），然後才備份與刪除。
        """
        delete = getattr(records, self.DELETE_FUNCTIONS[kind])
        indexes = list(indexes)
        if kind == 'library':
            for table in self.tables_about_to_be_deleted(indexes):
                self.close_table_editors(table)
        self.backup_before(self.DELETE_TAGS[kind])
        summary = delete(self.data, indexes)
        self.save()
        self.refresh_after_delete(kind)
        return summary

    def tables_about_to_be_deleted(self, items):
        """回傳這一批刪除會刪掉哪些表格（資料物件本身），不修改任何資料。

        做法是拿筆記與表格清單的複本，用 records.delete_library_items 試刪一次，
        所以「哪些索引有效」的判斷與真正刪除時完全相同。
        """
        probe = {'notes': list(self.data['notes']), 'tables': list(self.data['tables'])}
        records.delete_library_items(probe, items)
        return [table for table in self.data['tables']
                if not any(table is kept for kept in probe['tables'])]

    def refresh_after_delete(self, kind):
        """刪除之後重新整理受影響的畫面（帳號與角色的刪除會連動到其他分頁，所以全部重畫）。"""
        if kind in ('accounts', 'characters'):
            self.refresh_all()
            return
        if kind == 'routes':
            self.refresh_airline()
        else:
            self.refresh_notes()
        self.refresh_dashboard()
        self.refresh_search()

    def confirm_and_delete(self, kind, indexes):
        """確認「一次」之後批量刪除：確認框的文字來自 records.describe_delete（筆數與連帶影響）。

        回傳刪除摘要；沒有有效的項目、或使用者在確認框按「否」時回傳 None（什麼都不動，也不備份）。
        """
        indexes = list(indexes)
        question = records.describe_delete(self.data, kind, indexes)
        if question == records.NOTHING_SELECTED:
            self.hint('請先選取要刪除的項目。')
            return None
        if not messagebox.askyesno('刪除確認', question, parent=self.root):
            return None
        return self.delete_records(kind, indexes)

    def fill_tree(self, tree, rows):
        """重新填入一個清單，並還原原本的選取與捲動位置（D-14）。

        rows 是 [(代號, 顯示值, 資料物件), ...]。選取是用「資料物件是不是同一個」來還原的，
        不是用位置：被刪掉的那一筆不會讓選取跳到別筆，編輯過的那一筆則會維持選取。
        """
        key = str(tree)
        previous = self._tree_records.get(key, {})
        chosen = [previous[iid] for iid in tree.selection() if iid in previous]
        focused = previous.get(tree.focus())
        top = tree.yview()[0]
        tree.delete(*tree.get_children())
        current = {}
        for iid, values, record in rows:
            tree.insert('', 'end', iid=iid, values=values)
            current[iid] = record
        self._tree_records[key] = current
        keep = [iid for iid, record in current.items() if any(record is one for one in chosen)]
        tree.yview_moveto(top)
        if not keep:
            return
        tree.selection_set(keep)
        focus_iid = keep[0]
        for iid in keep:
            if current[iid] is focused:
                focus_iid = iid
        tree.focus(focus_iid)
        tree.see(focus_iid)

    def select_item(self, tree, iid):
        """選取清單上的某一筆並捲到看得見的位置；那一筆不在清單上時回傳 False。"""
        if not tree.exists(iid):
            return False
        tree.selection_set(iid)
        tree.focus(iid)
        tree.see(iid)
        return True

    def refresh_all(self):
        """重新整理所有分頁的清單與卡片。"""
        self.refresh_accounts()
        self.refresh_characters()
        self.refresh_notes()
        self.refresh_airline()
        self.refresh_dashboard()
        self.refresh_search()

    # ----------------------------------------------------------------- 帳號管理

    def account_page(self):
        """建立「帳號管理」分頁：工具列、帳號清單，以及所選帳號旗下的角色清單。"""
        p = self.pages['帳號管理']
        title = ttk.Frame(p)
        title.pack(fill='x', pady=(0, 6))
        ttk.Label(title, text='✦  冒險者帳號簿', font=(UI_FONT, 18, 'bold')).pack(side='left')
        # v3.1：標題列的右邊是所選帳號的 OTP 驗證碼與倒數，以及「設定 OTP」。
        # （「設定 OTP」不常用，放這裡；工具列只多一顆「複製 OTP」，視窗縮到最小也放得下。）
        ttk.Button(title, text='設定 OTP', command=self.setup_account_otp).pack(side='right', padx=(10, 4))
        self.account_otp_badge = OtpBadge(title)
        self.account_otp_badge.frame.pack(side='right')
        ttk.Label(p, text='一組帳密可連結多隻角色；選取帳號可查看旗下角色。清單不顯示密碼。'
                          'Ctrl 或 Shift 可多選；點欄位標題可排序。').pack(anchor='w', pady=(0, 6))
        bar = ttk.Frame(p)
        bar.pack(fill='x', pady=6)
        buttons = [('新增帳號', self.add_account), ('修改', self.edit_account), ('刪除', self.delete_account),
                   ('複製帳號', lambda: self.copy_account(False)), ('複製密碼', lambda: self.copy_account(True)),
                   ('複製 OTP', self.copy_account_otp)]
        for label, action in buttons:
            style = 'Accent.TButton' if label.startswith('新增') else 'TButton'
            ttk.Button(bar, text=label, command=action, style=style).pack(side='left', padx=4)
        self.accounts_tree = self.tree(p, ['暱稱', '登入帳號', '角色數', 'OTP', '備註'], [180, 250, 90, 70, 330],
                                       selectmode='extended', sort_key='accounts')
        self.accounts_tree.bind('<<TreeviewSelect>>', self.show_account_characters)
        self.accounts_tree.bind(
            '<Double-1>', lambda e: self.edit_account() if self.accounts_tree.identify_row(e.y) else None)
        # 下方的「所選帳號的角色」先排進版面（貼在底部），視窗變矮時才不會被上面的清單擠出去。
        lower = ttk.Frame(p)
        lower.pack(side='bottom', fill='x')
        ttk.Label(lower, text='所選帳號的角色', font=(UI_FONT, 14, 'bold')).pack(anchor='w', pady=(8, 4))
        self.account_characters = ttk.Treeview(lower, columns=('角色', '職業', '等級'), show='headings', height=3,
                                               style='Compact.Treeview')
        for col in ('角色', '職業', '等級'):
            self.account_characters.heading(col, text=col, anchor='w')
            self.account_characters.column(col, width=190, anchor='w')
        self.account_characters.pack(fill='x', pady=(0, 4))
        self.accounts_tree.master.pack_configure(after=lower)
        self.refresh_accounts()

    def refresh_accounts(self):
        """重新整理帳號清單（照目前的排序方式，保留原本的選取），再更新下方的旗下角色清單。"""
        rows = []
        for index, account in enumerate(self.data['accounts']):
            name = account.get('name', '')
            linked = sum(c.get('account') == name for c in self.data['characters'])
            rows.append((str(index), (name, account.get('login', ''), linked, self.otp_mark(account),
                                      account.get('memo', '')), account))
        self.fill_tree(self.accounts_tree, self.arrange_rows('accounts', rows))
        self.show_account_characters()

    def show_account_characters(self, event=None):
        """在帳號清單下方列出所選帳號旗下的角色（選取多個帳號時，依序列出每個帳號的角色）。"""
        if not hasattr(self, 'account_characters'):
            return
        t = self.account_characters
        t.delete(*t.get_children())
        accounts = self.data['accounts']
        names = []
        for i in self.selected_indexes(self.accounts_tree):
            if i < len(accounts) and accounts[i].get('name', '') not in names:
                names.append(accounts[i].get('name', ''))
        for name in names:
            for c in self.data['characters']:
                if c.get('account') == name:
                    levels = str(c.get('base', '—')) + ' / ' + str(c.get('joblv', '—'))
                    t.insert('', 'end', values=(c.get('name', ''), c.get('job', ''), levels))
        # v3.1：選取的帳號變了，右上角的 OTP 驗證碼跟著換。
        self.refresh_otp_display()

    def validate_account(self, fields, index=None):
        """檢查帳號表單，回傳錯誤訊息或 None。index 是正在修改的帳號位置，新增時為 None（D-17、D-23）。"""
        if not fields.get('name') or not fields.get('login'):
            return '請輸入帳號暱稱與登入帳號（兩個都不可空白）。'
        if records.name_taken(self.data['accounts'], fields['name'], ignore_index=index):
            return '帳號暱稱不能重複，已經有一個同名的帳號。'
        return None

    def apply_account(self, fields, index=None):
        """新增（index 為 None）或修改一個帳號，然後存檔並重新整理。回傳錯誤訊息或 None。

        修改是「合併更新」（D-05）：只改表單上有的欄位，帳號上其他的鍵原樣保留；
        暱稱有變時，角色的所屬帳號與航空帳號設定會跟著改（規則同 v2.4）。
        """
        error = self.validate_account(fields, index)
        if error:
            return error
        accounts = self.data['accounts']
        if index is None:
            accounts.append(dict(fields))
            index = len(accounts) - 1
        else:
            account = accounts[index]
            old_name = account.get('name', '')
            records.rename_account(self.data, old_name, fields['name'])
            records.merge_record(account, fields)
        self.save()
        self.refresh_all()
        self.select_item(self.accounts_tree, str(index))
        return None

    def add_account(self):
        """新增帳號：資料不完整或暱稱重複時，在表單裡提示而不關閉表單。"""
        fields = dialog(self.root, '新增帳號', self.ACCOUNT_FIELDS, secret_fields=('password',),
                        validate=self.validate_account)
        if fields:
            self.apply_account(fields)

    def edit_account(self):
        """修改選取的帳號；沒有選取時提示（D-14），選取多筆時提示「請只選取一筆」。"""
        index = self.pick_one(self.accounts_tree, '帳號')
        if index is None:
            return
        old = self.data['accounts'][index]
        fields = dialog(self.root, '修改帳號', self.ACCOUNT_FIELDS, old, ('password',),
                        validate=lambda values: self.validate_account(values, index))
        if fields:
            self.apply_account(fields, index)

    def delete_account(self):
        """刪除選取的帳號，可以一次刪除多個（只確認一次、先備份）；沒有選取時提示（D-14）。

        連動規則在 records.delete_accounts（角色保留、清除帳號連結）。
        """
        indexes = self.selected_indexes(self.accounts_tree)
        if not indexes:
            return self.hint('請先選取要刪除的帳號。')
        self.confirm_and_delete('accounts', indexes)

    def copy_account(self, secret):
        """把選取帳號的登入帳號（secret 為 True 時是密碼）複製到剪貼簿；一次只能複製一個帳號的。"""
        indexes = self.selected_indexes(self.accounts_tree)
        if not indexes:
            return self.hint('請先選擇帳號。')
        if len(indexes) > 1:
            return self.only_one_hint(len(indexes), '帳號')
        self.copy(self.data['accounts'][indexes[0]].get('password' if secret else 'login', ''),
                  secret=bool(secret), what='密碼' if secret else '')

    # ----------------------------------------------------------------- OTP 驗證碼（v3.1）

    def otp_now(self):
        """回傳現在的時間（Unix 秒），算 OTP 驗證碼用。獨立成一個方法，測試可以換成固定的時間。"""
        return time.time()

    @staticmethod
    def account_otp(account):
        """回傳帳號的 OTP 設定（見 otp.from_stored）；沒有設定或內容壞掉時回傳 None。"""
        if not isinstance(account, dict):
            return None
        return otp.from_stored(account.get('otp_secret'))

    def otp_mark(self, account):
        """回傳帳號清單「OTP」欄要顯示的記號：設定好了是 ✓，內容壞掉是 ⚠，沒有設定是空白。"""
        if self.account_otp(account) is not None:
            return '✓'
        return '⚠' if account.get('otp_secret') else ''

    def airline_account_record(self):
        """回傳目前設定的航空帳號（dict）；沒有設定、或那個帳號已經不在時回傳 None。"""
        name = self.data.get('airline_account', '')
        return next((a for a in self.data['accounts'] if a.get('name') == name), None)

    def refresh_otp_display(self):
        """更新畫面上的 OTP 驗證碼與倒數：帳號管理（所選帳號）、貓貓航空（航空帳號）、開著的「設定 OTP」視窗。

        只要有一個地方正在顯示驗證碼，就排定 OTP_TICK_MS 毫秒後再更新一次；都沒有時停止計時。
        """
        now = self.otp_now()
        active = False
        badge = getattr(self, 'account_otp_badge', None)
        if badge is not None:
            accounts = self.data['accounts']
            indexes = [i for i in self.selected_indexes(self.accounts_tree) if i < len(accounts)]
            entry = self.account_otp(accounts[indexes[0]]) if len(indexes) == 1 else None
            if entry is not None:
                badge.show(entry, now)
                active = True
            else:
                badge.clear('未設定' if len(indexes) == 1 else '—')
        badge = getattr(self, 'air_otp_badge', None)
        if badge is not None:
            account = self.airline_account_record()
            entry = self.account_otp(account)
            if entry is not None:
                badge.show(entry, now)
                active = True
            else:
                badge.clear('未設定' if account is not None else '—')
        form = self.otp_dialog
        if form is not None:
            form.refresh_preview()
            active = active or form.chosen() is not None
        if not active:
            job, self._otp_job = self._otp_job, None
            if job is not None:
                self.root.after_cancel(job)
        elif self._otp_job is None:
            self._otp_job = self.root.after(OTP_TICK_MS, self.otp_tick)

    def otp_tick(self):
        """計時到了：更新一次 OTP 的顯示（需要的話會再排下一次）。主視窗已經不在時不做事。"""
        self._otp_job = None
        try:
            if self.root.winfo_exists():
                self.refresh_otp_display()
        except tk.TclError:
            pass

    def copy_otp_of(self, account, missing_hint):
        """把一個帳號現在的 OTP 驗證碼複製到剪貼簿（30 秒後嘗試清除）；帳號沒有設定 OTP 時提示 missing_hint。

        回傳複製的驗證碼；沒有複製時回傳 None。
        """
        entry = self.account_otp(account)
        if entry is None:
            self.hint(missing_hint)
            return None
        now = self.otp_now()
        code = otp.code_at(entry, now)
        self.copy(code, secret=True,
                  what=' OTP 驗證碼（這一組還有 ' + str(otp.seconds_left(entry, now)) + ' 秒有效）')
        self._copied_what = ' OTP 驗證碼'
        return code

    def copy_account_otp(self):
        """「複製 OTP」：把選取帳號現在的驗證碼複製到剪貼簿；一次只能複製一個帳號的。"""
        indexes = self.selected_indexes(self.accounts_tree)
        if not indexes:
            return self.hint('請先選擇帳號。')
        if len(indexes) > 1:
            return self.only_one_hint(len(indexes), '帳號')
        return self.copy_otp_of(self.data['accounts'][indexes[0]],
                                '這個帳號還沒有設定 OTP。\n請按「設定 OTP」，貼上金鑰或讀取 QR 圖片。')

    def setup_account_otp(self):
        """「設定 OTP」：替選取的帳號設定、更換或移除 OTP 金鑰（一次一個帳號）。回傳資料有沒有更動。"""
        index = self.pick_one(self.accounts_tree, '帳號', action='設定 OTP ')
        if index is None:
            return False
        form = OtpDialog(self, self.data['accounts'][index])
        # 視窗一開就更新一次（開始計時），驗證碼預覽才會跟著時間走。
        self.refresh_otp_display()
        self.root.wait_window(form.win)
        self.refresh_otp_display()
        return self.apply_account_otp(index, form.result)

    def apply_account_otp(self, index, result):
        """把「設定 OTP」視窗的結果寫進帳號並存檔，回傳資料有沒有更動。

        result 是 ('set', 要存的文字) 或 ('remove', None)；None（取消）或內容和原本一樣時不做事。
        帳號原本就有金鑰（更換或移除）時先做操作前備份：金鑰弄丟了就只能到遊戲官網重新申請 OTP。
        帳號上只動 otp_secret 這一個鍵，其他的鍵原樣保留。
        """
        if not result:
            return False
        action, value = result
        account = self.data['accounts'][index]
        old = account.get('otp_secret')
        if action == 'set':
            if not value or value == old:
                return False
        elif not old:
            return False
        if old:
            self.backup_before('更換OTP' if action == 'set' else '移除OTP')
        if action == 'set':
            account['otp_secret'] = value
        else:
            account.pop('otp_secret', None)
        saved = self.save()
        self.refresh_all()
        self.select_item(self.accounts_tree, str(index))
        self.refresh_otp_display()
        if saved:
            self.set_status('✦ 已' + ('設定' if action == 'set' else '移除') + '「' + str(account.get('name', ''))
                            + '」的 OTP')
        return True

    # ----------------------------------------------------------------- 角色資料

    def character_page(self):
        """建立「角色資料」分頁：工具列與角色清單。"""
        p = self.pages['角色資料']
        ttk.Label(p, text='♜  角色名冊   /   職業、等級與帳號對應', font=(UI_FONT, 14, 'bold')).pack(anchor='w')
        bar = ttk.Frame(p)
        bar.pack(fill='x', pady=6)
        buttons = [('新增角色', self.add_character), ('修改角色', self.edit_character), ('刪除角色', self.delete_character)]
        for label, action in buttons:
            style = 'Accent.TButton' if label.startswith('新增') else 'TButton'
            ttk.Button(bar, text=label, command=action, style=style).pack(side='left', padx=4)
        ttk.Label(p, text='雙擊角色可開啟角色資料頁（含照片）。Ctrl 或 Shift 可多選、一次刪除。'
                          '點欄位標題可排序（再點一次反過來）。').pack(anchor='w')
        self.chars_tree = self.tree(p, ['角色名稱', '職業', 'Base 等級', 'Job 等級', '伺服器', '所屬帳號', '備註'],
                                    [180, 130, 105, 100, 100, 150, 240], selectmode='extended',
                                    sort_key='characters')
        self.chars_tree.bind('<Double-1>', self.on_character_double_click)
        self.refresh_characters()

    def refresh_characters(self):
        """重新整理角色清單（照目前的排序方式，預設照「所屬帳號」；保留原本的選取）。

        排序只改清單上的順序，data['characters'] 的順序（冒險總覽卡片的順序）不動。
        """
        rows = []
        for index, character in enumerate(self.data['characters']):
            values = tuple(character.get(k, '') for k in ('name', 'job', 'base', 'joblv', 'server', 'account', 'memo'))
            rows.append((str(index), values, character))
        self.fill_tree(self.chars_tree, self.arrange_rows('characters', rows))

    def validate_character(self, fields, index=None):
        """檢查角色表單，回傳錯誤訊息或 None。index 是正在修改的角色位置，新增時為 None。

        名稱不可空白（D-17）；新增或改名時不可與其他角色同名（D-23，航點是靠角色名稱對應的）。
        舊資料裡本來就同名的角色，不改名稱時仍然可以修改其他欄位。
        """
        name = fields.get('name', '')
        if not name:
            return '請輸入角色名稱（不可空白）。'
        characters = self.data['characters']
        unchanged = (index is not None and 0 <= index < len(characters)
                     and characters[index].get('name') == name)
        if not unchanged and records.name_taken(characters, name, ignore_index=index):
            return '已經有同名的角色，角色名稱不可重複（航點是靠角色名稱對應的）。'
        if not fields.get('job'):
            return '請選擇或輸入職業名稱。'
        account = fields.get('account', '')
        if account and not records.name_taken(self.data['accounts'], account):
            return '所屬帳號不存在。請先在帳號管理新增這個帳號，或把所屬帳號改成（未指定）。'
        return None

    def apply_character(self, fields, index=None):
        """新增（index 為 None）或修改一隻角色，然後存檔並重新整理。回傳錯誤訊息或 None。

        修改是「合併更新」（D-05）：角色上表單以外的鍵原樣保留；
        名稱有變時，航點的角色名稱會跟著改（規則同 v2.4）。

        照片（規格第 11 節）：fields 裡沒有照片的鍵時，照片原樣保留（編輯其他欄位不會遺失照片）；
        photo_file 有給檔名就換成新照片（舊格式的 photo、photo_thumb 一併拿掉）；
        照片的大圖鍵（photo_file 或舊的 photo）給 None 或空字串表示「移除照片」，所有照片的鍵都會刪掉。
        """
        error = self.validate_character(fields, index)
        if error:
            return error
        fields = dict(fields)
        # 空的照片欄位絕不寫進資料：從表單結果拿掉，並記下要從角色上刪掉哪些鍵。
        dropped = [key for key in PHOTO_KEYS if key in fields and not fields[key]]
        for key in dropped:
            del fields[key]
        if fields.get('photo_file'):
            # 換成新照片（v2.9 的圖片檔）：舊格式的照片鍵不再需要。
            dropped.extend(key for key in PHOTO_FILE_KEYS.values() if key not in fields)
        characters = self.data['characters']
        if index is None:
            character = fields
            characters.append(character)
            index = len(characters) - 1
        else:
            character = characters[index]
            old_name = character.get('name', '')
            records.rename_character(self.data, old_name, fields['name'])
            records.merge_record(character, fields)
        if 'photo_file' in dropped or ('photo' in dropped and 'photo_file' not in fields):
            # 移除照片：沒有大圖就不留縮圖，新舊格式的鍵一起刪掉。
            remove_photo(character)
        for key in dropped:
            character.pop(key, None)
        self.save()
        self.refresh_all()
        self.select_item(self.chars_tree, str(index))
        return None

    def clipboard_image(self):
        """讀取剪貼簿裡的圖片（「貼上截圖」用）：回傳 PIL.Image 或圖片檔的路徑；剪貼簿裡不是圖片時回傳 None。

        複製的是檔案（例如在檔案總管按了複製）時回傳第一個檔案的路徑。讀取失敗一律當成沒有圖片。
        """
        try:
            clip = ImageGrab.grabclipboard()
        except Exception:
            return None
        if isinstance(clip, Image.Image):
            return clip
        if isinstance(clip, (list, tuple)) and clip:
            return clip[0]
        return None

    def char_form(self, old=None, index=None, parent=None):
        """開啟角色表單，回傳表單欄位（dict）；取消時回傳 None。

        old 是既有角色的資料（新增時為 None），index 是它在清單裡的位置（給重名檢查用），
        parent 是開啟表單的視窗（從角色資料頁開啟時傳入，預設是主視窗）。
        檢查沒過時把原因顯示在表單裡，表單不關閉（D-17）。職業欄的行為見 job_choices（D-18）。

        右側是照片區（規格第 11 節）：預覽加上「選擇圖片」「貼上截圖」「移除照片」。
        照片有異動時，回傳的 dict 才會帶 photo 與 photo_thumb（移除時兩個都是 None）；
        沒動照片就不帶這兩個鍵，合併更新時原本的照片原樣保留。
        """
        old = old or {'server': '查爾斯'}
        owner = parent if parent is not None else self.root
        win = tk.Toplevel(owner)
        win.withdraw()
        win.title('角色資料｜職業選擇')
        win.transient(owner)
        win.resizable(False, False)
        win.columnconfigure(1, weight=1)
        entries = {}

        def field(row, key, label, default=''):
            """在表單的第 row 列放一個文字欄位。"""
            ttk.Label(win, text=label).grid(row=row, column=0, sticky='w', padx=14, pady=7)
            ent = ttk.Entry(win, width=43)
            ent.insert(0, str(old.get(key, default)))
            ent.grid(row=row, column=1, sticky='ew', padx=14, pady=7)
            entries[key] = ent

        field(0, 'name', '角色名稱')
        ttk.Label(win, text='角色性別').grid(row=1, column=0, sticky='w', padx=14, pady=7)
        gender_var = tk.StringVar(value=old.get('gender', '未指定'))
        gender_cb = ttk.Combobox(win, textvariable=gender_var, values=['未指定', '男性', '女性'], state='readonly', width=40)
        gender_cb.grid(row=1, column=1, sticky='ew', padx=14, pady=7)
        start_group, start_job = initial_job_selection(old)
        ttk.Label(win, text='職業階段').grid(row=2, column=0, sticky='w', padx=14, pady=7)
        group_var = tk.StringVar(value=start_group)
        group_cb = ttk.Combobox(win, textvariable=group_var, values=list(JOB_GROUPS), state='readonly', width=40)
        group_cb.grid(row=2, column=1, sticky='ew', padx=14, pady=7)
        ttk.Label(win, text='職業名稱').grid(row=3, column=0, sticky='w', padx=14, pady=7)
        job_var = tk.StringVar(value=start_job)
        job_cb = ttk.Combobox(win, textvariable=job_var, width=40)
        job_cb.grid(row=3, column=1, sticky='ew', padx=14, pady=7)
        ttk.Label(win, text='自訂職業可直接輸入；選擇其他階段會更新清單。', foreground='#667e92').grid(
            row=4, column=0, columnspan=2, sticky='w', padx=14)
        # 記住上一次的職業階段與輸入過的自訂職業，切換時才不會把自訂職業弄丟。
        memory = {'group': start_group, 'custom': start_job if start_group == CUSTOM_JOB_GROUP else ''}

        def update_jobs(*_):
            """性別或職業階段改變時，更新職業下拉選單（自訂職業不會被清空）。"""
            choices, editable, job, custom = job_choices(
                group_var.get(), gender_var.get(), job_var.get(), memory['group'], memory['custom'])
            job_cb.configure(values=choices, state='normal' if editable else 'readonly')
            job_var.set(job)
            memory['group'] = group_var.get()
            memory['custom'] = custom

        group_cb.bind('<<ComboboxSelected>>', update_jobs)
        gender_cb.bind('<<ComboboxSelected>>', update_jobs)
        job_cb.configure(values=jobs_for(group_var.get(), gender_var.get()),
                         state='normal' if group_var.get() == CUSTOM_JOB_GROUP else 'readonly')
        field(5, 'base', 'Base 等級')
        field(6, 'joblv', 'Job 等級')
        field(7, 'server', '伺服器', '查爾斯')
        ttk.Label(win, text='所屬帳號').grid(row=8, column=0, sticky='w', padx=14, pady=7)
        account_values = ['（未指定）'] + [a.get('name', '') for a in self.data['accounts']]
        account_var = tk.StringVar(value=old.get('account', '') or '（未指定）')
        account_cb = ttk.Combobox(win, textvariable=account_var, values=account_values, state='readonly', width=40)
        account_cb.grid(row=8, column=1, sticky='ew', padx=14, pady=7)
        field(9, 'memo', '備註')
        # 照片區（規格第 11 節）：預覽與三個按鈕。照片的狀態由 PhotoChoice 管理，
        # 按下「儲存」之前不會動到角色資料。
        choice = PhotoChoice(old)
        photo_frame = ttk.Frame(win)
        photo_frame.grid(row=0, column=2, rowspan=10, sticky='n', padx=(4, 14), pady=7)
        ttk.Label(photo_frame, text='角色照片').pack(anchor='w')
        preview = PhotoBox(photo_frame, FORM_PREVIEW_SIDE)
        preview.canvas.pack(pady=(4, 6))
        photo_note = ttk.Label(photo_frame, foreground='#9b7782', wraplength=FORM_PREVIEW_SIDE, justify='left')

        def show_preview():
            """依照片目前的狀態更新預覽與下方的說明文字。"""
            data = choice.preview_data()
            image = None
            caption = '尚未設定照片'
            if data:
                try:
                    image = photo_image_from_ref(data, (FORM_PREVIEW_SIDE, FORM_PREVIEW_SIDE), win)
                except ImageMissing:
                    caption = '照片遺失'
                except Exception:
                    # 原本的照片資料解不開：顯示佔位圖樣，資料本身不動。
                    caption = '照片無法顯示'
            preview.show(image, caption)
            photo_note.configure(text=choice.describe())

        def use_picture(source):
            """把選到的圖片設成新照片；圖片有問題（太大、損毀、不是圖片）或存不進去時顯示原因，原本的照片不變。"""
            try:
                choice.choose(source)
            except ValueError as exc:
                messagebox.showerror('圖片錯誤', '無法使用這張圖片：\n' + str(exc), parent=win)
                return False
            except OSError as exc:
                messagebox.showerror('圖片錯誤', '無法把照片存進 data\\images：\n' + str(exc), parent=win)
                return False
            show_preview()
            return True

        def pick_picture():
            """「選擇圖片」：選一個圖片檔當照片。"""
            path = filedialog.askopenfilename(parent=win, filetypes=PICTURE_FILE_TYPES)
            if path:
                use_picture(path)

        def paste_picture():
            """「貼上截圖」：把剪貼簿裡的圖片當照片；剪貼簿裡沒有圖片時提示。"""
            clip = self.clipboard_image()
            if clip is None:
                messagebox.showinfo('提示', '剪貼簿裡沒有圖片。\n請先截圖（例如按 Win+Shift+S）或複製一張圖片，再按「貼上截圖」。',
                                    parent=win)
                return
            use_picture(clip)

        def drop_picture():
            """「移除照片」：按下「儲存」後照片才會真的移除。"""
            choice.remove()
            show_preview()

        for label, action in (('選擇圖片', pick_picture), ('貼上截圖', paste_picture), ('移除照片', drop_picture)):
            ttk.Button(photo_frame, text=label, command=action).pack(fill='x', pady=2)
        photo_note.pack(anchor='w', pady=(4, 0))
        show_preview()
        error_var = tk.StringVar(master=win)
        error_label = ttk.Label(win, textvariable=error_var, foreground='#b03a4a', wraplength=430, justify='left')
        result = []

        def live_index():
            """回傳正在修改的角色「現在」在名冊裡的位置（新增角色時是 None）。

            用資料物件去找，不沿用開啟表單時的位置；找不到時才退回原本的位置。
            """
            if index is None:
                return None
            for position, item in enumerate(self.data['characters']):
                if item is old:
                    return position
            return index

        def submit():
            """按下「儲存」：檢查沒過就在表單裡顯示原因並留在表單，通過才關閉。"""
            d = {k: clean_text(e.get()).strip() for k, e in entries.items()}
            d['gender'] = gender_var.get()
            d['job_group'] = group_var.get()
            d['job'] = clean_text(job_var.get()).strip()
            d['account'] = '' if account_var.get() == '（未指定）' else account_var.get()
            error = self.validate_character(d, live_index())
            if error:
                error_var.set(error)
                error_label.grid(row=10, column=0, columnspan=2, sticky='w', padx=14, pady=(4, 0))
                return
            # 照片有異動才帶照片的鍵；沒動就不帶，合併更新時原本的照片原樣保留。
            d.update(choice.form_fields())
            result.append(d)
            win.destroy()

        ttk.Button(win, text='取消', command=win.destroy).grid(row=11, column=0, padx=14, pady=12)
        ttk.Button(win, text='儲存', command=submit, style='Accent.TButton').grid(row=11, column=1, padx=14, pady=12, sticky='e')
        win.bind('<Escape>', lambda _: win.destroy())
        show_window(win, self.root)
        entries['name'].focus_set()
        self.root.wait_window(win)
        return result[0] if result else None

    def add_character(self):
        """新增角色。"""
        fields = self.char_form()
        if fields:
            self.apply_character(fields)

    def edit_character(self):
        """修改選取的角色；沒有選取時提示（D-14），選取多筆時提示「請只選取一筆」。"""
        index = self.pick_one(self.chars_tree, '角色')
        if index is None:
            return
        fields = self.char_form(self.data['characters'][index], index)
        if fields:
            self.apply_character(fields, index)

    def delete_character(self):
        """刪除選取的角色，可以一次刪除多隻（只確認一次、先備份）；沒有選取時提示（D-14）。

        連動規則在 records.delete_characters：照片存在角色紀錄裡，所以跟著角色一起移除；航點保留。
        """
        indexes = self.selected_indexes(self.chars_tree)
        if not indexes:
            return self.hint('請先選取要刪除的角色。')
        self.confirm_and_delete('characters', indexes)

    # ----------------------------------------------------------------- 角色資料頁（規格第 11 節）

    def character_index(self, character):
        """回傳這隻角色目前在角色名冊裡的位置；找不到回傳 None。

        先找「同一個資料物件」（編輯是合併更新，物件不會換），所以清單順序變了也找得到；
        找不到時（例如整份資料被還原換掉）才用名稱找，而且那個名稱必須剛好只有一隻角色。
        """
        characters = self.data['characters']
        for index, item in enumerate(characters):
            if item is character:
                return index
        name = character.get('name') if isinstance(character, dict) else None
        if not name:
            return None
        matches = [index for index, item in enumerate(characters)
                   if isinstance(item, dict) and item.get('name') == name]
        return matches[0] if len(matches) == 1 else None

    def open_character_page(self, character):
        """開啟某隻角色的資料頁（強制回應的唯讀視窗）並等它關閉，回傳 CharacterPage。

        character 是角色的資料物件。開啟前先在角色清單上選取它；角色已經不在名冊裡時提示並回傳 None。
        """
        index = self.character_index(character)
        if index is None:
            self.hint('找不到這隻角色，它可能已經被刪除了。')
            return None
        self.select_item(self.chars_tree, str(index))
        page = CharacterPage(self, self.data['characters'][index])
        self.root.wait_window(page.win)
        return page

    def open_character_row(self, iid):
        """開啟角色清單上代號為 iid 的那一列的角色資料頁；那一列不存在時回傳 None。"""
        record = self._tree_records.get(str(self.chars_tree), {}).get(str(iid))
        if record is None:
            return None
        return self.open_character_page(record)

    def on_character_double_click(self, event):
        """雙擊角色清單的某一列：開啟那隻角色的資料頁（D-24）；點在空白處或標題列不做事。"""
        iid = self.chars_tree.identify_row(event.y)
        if iid:
            self.open_character_row(iid)

    # ----------------------------------------------------------------- 遊戲筆記（筆記與表格）

    def library_categories(self, kind=None):
        """回傳分類清單（第一個一定是「全部」，最後一個一定是「未分類」）。

        筆記和表格各自管理分類，順序照「管理分類」排好的（見 ordered_categories）。
        kind 為 None 時回傳兩者的聯集：先照筆記分類的順序，再接只有表格才有的分類。
        """
        if kind is None:
            notes = self.library_categories('notes')[1:-1]
            tables = [name for name in self.library_categories('tables')[1:-1] if name not in notes]
            return [ALL_CATEGORIES] + notes + tables + [UNCATEGORIZED]
        names = [item.get('category', UNCATEGORIZED) or UNCATEGORIZED for item in self.data[kind]]
        key = 'note_categories' if kind == 'notes' else 'table_categories'
        names += self.data.setdefault(key, [])
        # 保留舊版分類名稱作為筆記分類。
        if kind == 'notes':
            names += self.data.get('library_categories', [])
        return [ALL_CATEGORIES] + ordered_categories(names, self.category_order(kind))

    def category_order(self, kind):
        """回傳記住的分類順序（v3.0，資料的 category_order）；kind 是 'notes' 或 'tables'。沒有排過回傳空清單。"""
        order = self.data.get(CATEGORY_ORDER_KEY)
        order = order.get(kind) if isinstance(order, dict) else None
        return list(order) if isinstance(order, list) else []

    def set_category_order(self, kind, names):
        """把 kind 的分類順序記成 names（「未分類」不記，它固定在最後）。只改資料，不存檔。"""
        order = self.data.get(CATEGORY_ORDER_KEY)
        if not isinstance(order, dict):
            order = self.data[CATEGORY_ORDER_KEY] = {}
        kept = []
        for name in names:
            if isinstance(name, str) and name and name != UNCATEGORIZED and name not in kept:
                kept.append(name)
        order[kind] = kept

    def move_category(self, kind, name, step):
        """把分類往上（step=-1）或往下（step=1）移一格，存檔並更新左邊的分類清單；回傳是否有移動。

        「未分類」固定在最後：它不能移，別的分類也不能移到它後面。已經在最上面或最下面時不動。
        """
        names = self.library_categories(kind)[1:-1]
        if name not in names:
            return False
        position = names.index(name)
        target = position + step
        if step not in (-1, 1) or not 0 <= target < len(names):
            return False
        names[position], names[target] = names[target], names[position]
        self.set_category_order(kind, names)
        self.save()
        self.refresh_notes()
        return True

    def notes_page(self):
        """建立「遊戲筆記」分頁：工具列、搜尋列、左側的範圍與分類篩選、右側的筆記與表格清單。"""
        p = self.pages['遊戲筆記']
        ttk.Label(p, text='✧  冒險圖書館  /  圖文筆記與自訂表格', font=(UI_FONT, 17, 'bold')).pack(anchor='w', pady=(0, 8))
        toolbar = ttk.Frame(p)
        toolbar.pack(fill='x', pady=(0, 8))
        buttons = [('新增筆記', self.add_note), ('新增表格', self.add_table),
                   ('修改表格', self.edit_table), ('刪除選取', self.delete_library_item), ('管理分類', self.manage_categories)]
        for label, cmd in buttons:
            style = 'Accent.TButton' if label.startswith('新增') else 'TButton'
            ttk.Button(toolbar, text=label, command=cmd, style=style).pack(side='left', padx=3)
        findbar = ttk.Frame(p)
        findbar.pack(fill='x', pady=(0, 8))
        ttk.Label(findbar, text='搜尋標題、分類、內文：').pack(side='left')
        self.library_query = tk.StringVar()
        self.library_query.trace_add('write', lambda *_: self.refresh_notes())
        ttk.Entry(findbar, textvariable=self.library_query, width=40).pack(side='left', padx=8)
        ttk.Label(findbar, text='雙擊開啟；可多選；點標題排序', foreground='#9b7782').pack(side='left', padx=8)
        content = ttk.Frame(p)
        content.pack(fill='both', expand=True)
        sidebar = ttk.Frame(content, width=190)
        sidebar.pack(side='left', fill='y', padx=(0, 12))
        sidebar.pack_propagate(False)
        ttk.Label(sidebar, text='分類篩選', font=(UI_FONT, BASE_SIZE + 1, 'bold')).pack(anchor='w', pady=(0, 7))
        self.library_scope = tk.StringVar(value=ALL_SCOPE)
        scope = ttk.Combobox(sidebar, textvariable=self.library_scope, values=[ALL_SCOPE, '筆記', '表格'], state='readonly', width=15)
        scope.pack(fill='x', pady=(0, 8))
        scope.bind('<<ComboboxSelected>>', lambda e: self.refresh_notes())
        self.category_list = tk.Listbox(sidebar, font=(UI_FONT, BASE_SIZE), bg='#fff9f6', fg='#765661',
                                        selectbackground='#e8cbd2', relief='flat', highlightthickness=1,
                                        highlightbackground='#d8c3ba', exportselection=False)
        self.category_list.pack(fill='both', expand=True)
        self.category_list.bind('<<ListboxSelect>>', lambda e: self.refresh_notes())
        main = ttk.Frame(content)
        main.pack(side='left', fill='both', expand=True)
        self.library_tree = self.tree(main, ['類型', '分類', '名稱', '內容摘要／欄位'], [90, 150, 230, 500],
                                      selectmode='extended', sort_key='library')
        self.library_tree.bind('<Double-1>', lambda e: self.open_library_item() if self.library_tree.identify_row(e.y) else None)
        self.library_index = {}
        self.refresh_notes()

    def current_library_category(self):
        """回傳左側分類清單目前選的分類；沒有選取時回傳「全部」。"""
        chosen = self.category_list.curselection()
        return self.category_list.get(chosen[0]) if chosen else ALL_CATEGORIES

    def refresh_notes(self):
        """重新整理筆記與表格清單（保留原本的選取）。

        分類篩選在任何範圍下都有作用（D-15）：範圍是「全部資料」時，分類清單是筆記與表格分類的聯集，
        選了分類就同時篩選兩類。切換範圍後原本的分類不存在時，自動回到「全部」。
        """
        if not hasattr(self, 'library_tree'):
            return
        current = self.current_library_category()
        scope = self.library_scope.get()
        only = {'筆記': 'notes', '表格': 'tables'}.get(scope)
        categories = self.library_categories(only)
        if current not in categories:
            current = ALL_CATEGORIES
        top = self.category_list.yview()[0]
        self.category_list.delete(0, 'end')
        for c in categories:
            self.category_list.insert('end', c)
        self.category_list.selection_set(categories.index(current))
        self.category_list.yview_moveto(top)
        query = self.library_query.get().casefold().strip()
        rows = []
        self.library_index = {}
        for key in ('notes', 'tables'):
            if only is not None and key != only:
                continue
            for i, item in enumerate(self.data[key]):
                if not library_item_matches(key, item, current, query):
                    continue
                category, name, body = library_item_parts(key, item)
                iid = f'{key}:{i}'
                self.library_index[iid] = (key, i)
                rows.append((iid, (LIBRARY_LABELS[key], category, name, body.replace('\n', ' ')[:110]), item))
        self.fill_tree(self.library_tree, self.arrange_rows('library', rows))

    def reveal_library_item(self, key, index):
        """讓指定的筆記或表格出現在清單上並選取它（D-16）。key 是 'notes' 或 'tables'。

        目前的範圍、分類或搜尋文字會把它篩掉時才調整：範圍改成「全部資料」、分類改成「全部」、
        清掉搜尋文字。回傳是否成功選取。
        """
        item = self.data[key][index]
        if self.library_scope.get() not in (ALL_SCOPE, LIBRARY_LABELS[key]):
            self.library_scope.set(ALL_SCOPE)
        category = self.current_library_category()
        if category != ALL_CATEGORIES and category != library_item_parts(key, item)[0]:
            self.category_list.selection_clear(0, 'end')
            self.category_list.selection_set(0)
        query = self.library_query.get().casefold().strip()
        if query and not library_item_matches(key, item, ALL_CATEGORIES, query):
            self.library_query.set('')
        self.refresh_notes()
        return self.select_item(self.library_tree, f'{key}:{index}')

    def library_selection(self):
        """回傳清單上所有選取的項目 [(類型, 索引), ...]（照清單的順序），類型是 'notes' 或 'tables'。"""
        return [self.library_index[iid] for iid in self.library_tree.selection() if iid in self.library_index]

    def library_selected(self):
        """回傳清單上選取的第一個項目 (類型, 索引)，類型是 'notes' 或 'tables'；沒有選取回傳 None。"""
        items = self.library_selection()
        return items[0] if items else None

    def library_one(self, missing_hint):
        """給一次只能處理一筆的功能用：剛好選取一筆時回傳 (類型, 索引)，否則提示並回傳 None。

        沒有選取時顯示 missing_hint；選取多筆時提示「請只選取一筆」（規格第 10 節）。
        """
        items = self.library_selection()
        if not items:
            self.hint(missing_hint)
            return None
        if len(items) > 1:
            self.only_one_hint(len(items), '筆記或表格')
            return None
        return items[0]

    def open_library_item(self):
        """開啟選取的項目：筆記用閱讀視窗，表格用表格視窗；選取多筆時提示「請只選取一筆」。"""
        items = self.library_selection()
        if not items:
            return
        if len(items) > 1:
            return self.only_one_hint(len(items), '筆記或表格')
        if items[0][0] == 'notes':
            self.read_note()
        else:
            self.open_table()

    def manage_categories(self):
        """開啟「管理分類」視窗：筆記分類與表格分類分開新增、重新命名、刪除、上移、下移（v3.0）。"""
        w=tk.Toplevel(self.root);w.withdraw();w.title('管理分類');w.transient(self.root)
        ttk.Label(w,text='筆記分類與表格分類分開管理。\n選一個分類按「上移」「下移」調整順序；「未分類」固定在最後。',
                  padding=12,wraplength=440,justify='left').pack(anchor='w')
        kindvar=tk.StringVar(value='筆記')
        kindbox=ttk.Combobox(w,textvariable=kindvar,values=['筆記','表格'],state='readonly')
        kindbox.pack(fill='x',padx=12,pady=6)
        middle=ttk.Frame(w);middle.pack(fill='both',expand=True,padx=12,pady=6)
        lb=tk.Listbox(middle,font=(UI_FONT,BASE_SIZE),exportselection=False);lb.pack(side='left',fill='both',expand=True)
        side=ttk.Frame(middle);side.pack(side='left',fill='y',padx=(8,0))
        def kind():
            """回傳目前管理的是哪一類：'notes' 或 'tables'。"""
            return 'notes' if kindvar.get()=='筆記' else 'tables'
        def key():
            """回傳目前這一類的分類清單在資料裡的鍵名。"""
            return 'note_categories' if kind()=='notes' else 'table_categories'
        def reload(*_,select=None):
            """重新列出目前這一類的所有分類；有給 select 時選取並捲到那個分類。"""
            lb.delete(0,'end')
            names=self.library_categories(kind())[1:]
            for c in names:lb.insert('end',c)
            if select in names:
                lb.selection_set(names.index(select));lb.activate(names.index(select));lb.see(names.index(select))
        kindbox.bind('<<ComboboxSelected>>',reload)
        def chosen():
            """回傳清單上選取的分類名稱；沒有選取回傳 None。"""
            return lb.get(lb.curselection()[0]) if lb.curselection() else None
        def add():
            """新增一個分類。"""
            val=clean_text(simpledialog.askstring('新增分類','分類名稱：',parent=w))
            if val and val.strip():
                val=val.strip()
                current=self.library_categories(kind())[1:-1]
                if val not in self.data.setdefault(key(),[]):self.data[key()].append(val)
                # 新的分類排在最後（「未分類」前面）；先把目前看到的順序記下來，原本的分類才不會跟著換位置。
                if val not in current:self.set_category_order(kind(),current+[val])
                self.save();reload(select=val);self.refresh_notes()
        def rename():
            """把選取的分類改名，屬於它的筆記或表格跟著改；「未分類」不能改。"""
            old=chosen()
            if not old or old=='未分類':return
            val=clean_text(simpledialog.askstring('重新命名','新分類名稱：',initialvalue=old,parent=w))
            if not val or not val.strip():return
            val=val.strip()
            # 改名後留在原來的位置（v2.9 以前會跑到最後）。
            current=self.library_categories(kind())[1:-1]
            self.set_category_order(kind(),[val if c==old else c for c in current])
            for item in self.data[kind()]:
                if item.get('category','未分類')==old:item['category']=val
            cs=self.data.setdefault(key(),[])
            if old in cs:cs.remove(old)
            if val not in cs:cs.append(val)
            # 舊版共用分類只作為筆記分類保留，改名時同步遷移。
            if kind()=='notes':
                legacy=self.data.setdefault('library_categories',[])
                if old in legacy:legacy.remove(old)
            self.save();reload(select=val);self.refresh_notes()
        def delete():
            """刪除選取的分類，屬於它的筆記或表格移到「未分類」；「未分類」不能刪。"""
            old=chosen()
            if not old or old=='未分類':return
            if not messagebox.askyesno('刪除分類',f'刪除「{old}」分類？\n所屬資料會保留，移到「未分類」。',parent=w):return
            for item in self.data[kind()]:
                if item.get('category','未分類')==old:item['category']='未分類'
            cs=self.data.setdefault(key(),[])
            if old in cs:cs.remove(old)
            order=self.category_order(kind())
            if old in order:self.set_category_order(kind(),[c for c in order if c!=old])
            if kind()=='notes':
                legacy=self.data.setdefault('library_categories',[])
                if old in legacy:legacy.remove(old)
            self.save();reload();self.refresh_notes()
        def move(step):
            """把選取的分類往上（-1）或往下（1）移一格，移完仍選著它。"""
            name=chosen()
            if name and self.move_category(kind(),name,step):reload(select=name)
        bar=ttk.Frame(w);bar.pack(side='bottom',pady=10);middle.pack_configure(after=bar)
        for label,cmd in [('新增',add),('重新命名',rename),('刪除',delete)]:ttk.Button(bar,text=label,command=cmd).pack(side='left',padx=4)
        for label,step in [('▲ 上移',-1),('▼ 下移',1)]:
            ttk.Button(side,text=label,command=lambda s=step:move(s)).pack(fill='x',pady=(0,6))
        reload()
        # 管理分類不是強制回應的視窗（v2.8 就是這樣），只是放到主視窗正中央。
        show_window(w,self.root,size=(480,480),modal=False)

    def make_rich_window(self, old=None, readonly=False, on_edit=None):
        """開啟筆記視窗：readonly 為 True 是閱讀（不等待），否則是編輯（等使用者儲存或取消）。

        編輯時回傳表單欄位 {'category', 'title', 'body', 'blocks'}，取消回傳 None。
        閱讀時若有傳 on_edit（不帶參數的函式），視窗下方多一顆「編輯」按鈕：按下後關閉閱讀視窗並呼叫它。
        內容的載入、插入圖片與轉回區塊都交給 NoteBody（D-19～D-22）。
        """
        old = old or {}
        w = tk.Toplevel(self.root)
        w.withdraw()
        w.title(('閱讀' if readonly else '編輯') + '筆記 · ' + old.get('title', '新筆記'))
        w.minsize(880, 500)
        w.transient(self.root)
        head = ttk.Frame(w, padding=12)
        head.pack(fill='x')
        ttk.Label(head, text='分類').grid(row=0, column=0, padx=5)
        category = ttk.Combobox(head, values=self.library_categories('notes')[1:], width=17)
        category.set(old.get('category', '未分類'))
        category.grid(row=0, column=1, padx=5)
        ttk.Label(head, text='標題').grid(row=0, column=2, padx=5)
        title = ttk.Entry(head, width=44)
        title.insert(0, old.get('title', ''))
        title.grid(row=0, column=3, padx=5, sticky='ew')
        head.columnconfigure(3, weight=1)
        tools = ttk.Frame(w, padding=(12, 2))
        tools.pack(fill='x')
        footer = ttk.Frame(w, padding=(12, 10))
        footer.pack(side='bottom', fill='x')
        editor_frame = ttk.Frame(w, padding=(12, 5))
        editor_frame.pack(fill='both', expand=True)
        body = tk.Text(editor_frame, wrap='word', undo=True, font=(UI_FONT, BODY_SIZE), bg='#fffaf7',
                       fg='#5d4d55', padx=16, pady=14, spacing1=3, spacing3=6)
        sc = ttk.Scrollbar(editor_frame, command=body.yview)
        body.configure(yscrollcommand=sc.set)
        body.pack(side='left', fill='both', expand=True)
        sc.pack(side='right', fill='y')
        configure_note_styles(body)
        note_body = NoteBody(body)

        def add_image(source):
            """插入一張新圖片；圖片有問題（太大、損毀、不是圖片）或存不進 data\\images 時顯示原因。"""
            try:
                note_body.insert_new_image(source)
            except ValueError as exc:
                messagebox.showerror('圖片錯誤', str(exc), parent=w)
            except OSError as exc:
                messagebox.showerror('圖片錯誤', '無法把圖片存進 data\\images：\n' + str(exc), parent=w)

        def add_file():
            """「插入圖片」按鈕：選一個圖片檔插入。"""
            path = filedialog.askopenfilename(
                parent=w, filetypes=[('圖片', '*.png *.jpg *.jpeg *.webp *.bmp'), ('所有檔案', '*.*')])
            if path:
                add_image(path)

        def paste_image(event=None):
            """貼上剪貼簿裡的圖片。剪貼簿不是圖片時：按鈕會提示，Ctrl+V 則交還給一般的文字貼上。"""
            try:
                clip = ImageGrab.grabclipboard()
            except Exception:
                clip = None
            if isinstance(clip, Image.Image):
                add_image(clip)
                return 'break'
            if isinstance(clip, list) and clip:
                try:
                    note_body.insert_new_image(clip[0])
                    return 'break'
                except OSError as exc:
                    messagebox.showerror('圖片錯誤', '無法把圖片存進 data\\images：\n' + str(exc), parent=w)
                    return 'break'
                except ValueError as exc:
                    if event is None:
                        messagebox.showerror('圖片錯誤', str(exc), parent=w)
                        return 'break'
                    return None
            if event is None:
                messagebox.showinfo('提示', '剪貼簿裡沒有圖片。請先截圖或複製一張圖片。', parent=w)
            return None

        style_buttons = {}

        def show_style_state(event=None):
            """依游標所在（或選取）的文字更新樣式按鈕：已經有那種樣式的按鈕顯示成「已套用」。"""
            try:
                active = note_body.active_styles()
                for tag, button in style_buttons.items():
                    button.configure(style='StyleOn.TButton' if tag in active else 'TButton')
            except tk.TclError:
                pass

        def format_selection(tag):
            """套用或拿掉一種樣式（見 NoteBody.toggle_style），然後更新按鈕狀態。回傳 'break' 給快捷鍵用。"""
            note_body.toggle_style(tag)
            show_style_state()
            return 'break'

        if not readonly:
            for tag, label, _keys in NOTE_STYLE_BUTTONS:
                button = ttk.Button(tools, text=label, command=lambda name=tag: format_selection(name))
                button.pack(side='left', padx=3)
                style_buttons[tag] = button
            ttk.Separator(tools, orient='vertical').pack(side='left', fill='y', padx=8, pady=4)
            for label, cmd in (('插入圖片', add_file), ('貼上截圖', paste_image)):
                ttk.Button(tools, text=label, command=cmd).pack(side='left', padx=3)
            for tag, _label, keys in NOTE_STYLE_BUTTONS:
                for key in keys:
                    body.bind(key, lambda event, name=tag: format_selection(name))
            for sequence in ('<<Selection>>', '<KeyRelease>', '<ButtonRelease-1>'):
                body.bind(sequence, show_style_state, add='+')
            body.bind('<Control-v>', paste_image)
            body.bind('<Control-V>', paste_image)
        else:
            category.configure(state='disabled')
            title.configure(state='readonly')
        note_body.load(old)
        if readonly:
            body.configure(state='disabled')
        result = []

        def save_note():
            """「確認儲存」：標題空白時提示並留在視窗，否則把內容轉成區塊後關閉視窗。"""
            heading = clean_text(title.get()).strip()
            if not heading:
                return messagebox.showwarning('請輸入標題', '標題不可空白。', parent=w)
            parts = note_body.blocks()
            result.append({'category': clean_text(category.get()).strip() or '未分類', 'title': heading,
                           'body': NoteBody.plain_text(parts), 'blocks': parts})
            w.destroy()

        if readonly:
            ttk.Button(footer, text='關閉閱讀', command=w.destroy).pack(side='right', padx=5)
            if on_edit is not None:
                def start_edit():
                    """「編輯」按鈕：先關閉閱讀視窗，再開啟這篇筆記的編輯視窗。"""
                    w.destroy()
                    on_edit()

                ttk.Button(footer, text='編輯', command=start_edit, style='Accent.TButton').pack(side='right', padx=5)
                ttk.Label(footer, text='要修改內容請按「編輯」').pack(side='left', padx=5)
        else:
            ttk.Button(footer, text='確認儲存', command=save_note, style='Accent.TButton').pack(side='right', padx=5)
            ttk.Button(footer, text='取消', command=w.destroy).pack(side='right', padx=5)
            ttk.Label(footer, text='Ctrl+S 也可以儲存').pack(side='left', padx=5)
            w.bind('<Control-s>', lambda event: save_note())
            w.bind('<Control-S>', lambda event: save_note())
        # 放到主視窗正中央再顯示（v2.9）；螢幕比較矮時視窗會自動縮到放得下。
        show_window(w, self.root, size=NOTE_WINDOW_SIZE, modal=not readonly)
        if not readonly:
            show_style_state()
            body.focus_set()
            self.root.wait_window(w)
        return result[0] if result else None

    def note_form(self, old=None):
        """開啟筆記編輯視窗，回傳表單欄位或 None。"""
        return self.make_rich_window(old, False)

    def apply_note(self, fields, index=None):
        """新增（index 為 None）或修改一篇筆記並存檔，回傳筆記的位置。

        修改是「合併更新」（D-05）：筆記上表單以外的鍵原樣保留。
        """
        notes = self.data['notes']
        if index is None:
            notes.append(dict(fields))
            index = len(notes) - 1
        else:
            records.merge_record(notes[index], fields)
        self.save()
        return index

    def add_note(self):
        """新增筆記；存檔後讓新筆記出現在清單上並被選取（D-16）。"""
        fields = self.note_form()
        if fields:
            index = self.apply_note(fields)
            self.reveal_library_item('notes', index)
            self.refresh_dashboard()

    def read_note(self):
        """用閱讀視窗開啟選取的筆記；閱讀視窗裡有「編輯」按鈕可以直接改這一篇。"""
        selected = self.library_selected()
        if selected and selected[0] == 'notes':
            self.show_note(self.data['notes'][selected[1]])

    def show_note(self, note):
        """開啟一篇筆記的閱讀視窗（note 是筆記的資料物件），附「編輯」按鈕。"""
        self.make_rich_window(note, True, on_edit=lambda: self.edit_note_record(note))

    def note_index(self, note):
        """回傳筆記資料物件在清單裡的位置（比對同一個物件）；已經不在清單裡時回傳 None。"""
        for position, item in enumerate(self.data['notes']):
            if item is note:
                return position
        return None

    def edit_note_record(self, note):
        """從閱讀視窗按「編輯」：開啟這篇筆記的編輯視窗；儲存或取消之後直接回到筆記清單，不再開閱讀視窗。

        有儲存回傳 True。筆記在這段期間被刪掉時提示並回傳 False。
        """
        index = self.note_index(note)
        if index is None:
            self.hint('找不到這篇筆記，它可能已經被刪除了。')
            return False
        fields = self.note_form(note)
        saved = False
        if fields:
            self.apply_note(fields, index)
            self.refresh_notes()
            self.refresh_search()
            saved = True
        return saved

    def edit_note(self):
        """直接編輯選取的筆記（畫面上已經沒有這顆按鈕，改從閱讀視窗的「編輯」進入；保留給程式內部呼叫）。

        沒有選取（或選到的是表格）時提示（D-14），選取多筆時提示「請只選取一筆」。"""
        selected = self.library_one('請先選取要編輯的筆記。')
        if not selected:
            return
        if selected[0] != 'notes':
            return self.hint('目前選取的是表格。請先選取一篇筆記，或改按「修改表格」。')
        index = selected[1]
        fields = self.note_form(self.data['notes'][index])
        if fields:
            self.apply_note(fields, index)
            self.refresh_notes()
            self.refresh_search()

    def delete_library_items(self, items):
        """刪除筆記與表格的共用流程：確認一次 → 關閉相關的表格視窗 → 操作前備份 → 刪除 → 存檔。

        items 是 [('notes', 索引), ('tables', 索引), ...]，可以一次很多筆、筆記與表格混在一起。
        回傳是否真的刪了（使用者取消時為 False）。實際的步驟在 confirm_and_delete 與 delete_records。
        """
        return self.confirm_and_delete('library', items) is not None

    def delete_note(self):
        """刪除選取的筆記（選了多篇就一次刪除）；選取裡沒有筆記時提示。選到的表格不會被刪。"""
        notes = [item for item in self.library_selection() if item[0] == 'notes']
        if not notes:
            return self.hint('請先選取要刪除的筆記。')
        self.delete_library_items(notes)

    def delete_library_item(self):
        """「刪除選取」按鈕：刪除選取的筆記與表格，可以一次刪除多筆（只確認一次）；沒有選取時提示（D-14）。"""
        items = self.library_selection()
        if not items:
            return self.hint('請先選取要刪除的筆記或表格。')
        self.delete_library_items(items)

    TABLE_FORM_FIELDS = [('name', '表格名稱'), ('category', '分類'), ('columns', '欄位名稱（用逗號分隔）')]
    TABLE_SETTINGS_FIELDS = [('name', '表格名稱'), ('category', '分類')]

    @staticmethod
    def split_column_names(text):
        """把「用逗號分隔」的欄位名稱拆成清單（全形逗號也算），每個名稱去掉前後空白。

        空白的名稱會留在清單裡，交給 parse_table_form 檢查並提示，不會被默默丟掉。
        """
        return [piece.strip() for piece in str(text or '').replace('，', ',').split(',')]

    def parse_table_form(self, values):
        """檢查「新增表格」表單，回傳 (錯誤訊息或 None, 整理好的表格 dict 或 None)（D-17、D-08）。

        表格名稱不可空白；每個欄位名稱都用 table_ops.validate_column_name 檢查，
        空白或重複的都不接受（v2.4 會默默丟掉空白的，重複的欄位則互相覆蓋）。
        """
        name = values.get('name', '').strip()
        if not name:
            return '請輸入表格名稱（不可空白）。', None
        columns = self.split_column_names(values.get('columns', ''))
        if not any(columns):
            return '至少需要一個欄位。', None
        for position, column in enumerate(columns):
            # 只和排在它前面的欄位比對，這樣被指出來的是「後面那個重複的」。
            probe = {'columns': columns[:position + 1], 'rows': []}
            error = table_ops.validate_column_name(probe, column, ignore_index=position)
            if error:
                if not column:
                    error += '（請檢查是不是多打了一個逗號）'
                return '第 ' + str(position + 1) + ' 個欄位：' + error, None
        table = {'name': name, 'category': values.get('category', '').strip() or '未分類',
                 'columns': columns, 'rows': []}
        return None, table

    def table_category_choices(self):
        """回傳表格表單「分類」下拉選單的選項：目前所有的表格分類（含「未分類」，不含「全部」）。"""
        return self.library_categories('tables')[1:]

    def add_table(self):
        """新增表格：名稱空白、欄位名稱空白或重複時在表單裡提示（D-17、D-08）。

        建立後自動調整範圍、分類與搜尋條件，讓新表格看得到並被選取，然後開啟它的編輯器（D-16）。
        """
        fields = dialog(self.root, '新增自訂表格', self.TABLE_FORM_FIELDS,
                        {'category': '未分類', 'columns': '名稱,數量,備註'},
                        validate=lambda values: self.parse_table_form(values)[0],
                        choices={'category': self.table_category_choices()})
        if not fields:
            return
        error, table = self.parse_table_form(fields)
        if error:
            return self.hint(error)
        self.data['tables'].append(table)
        self.save()
        self.reveal_library_item('tables', len(self.data['tables']) - 1)
        self.refresh_search()
        self.open_table()

    def validate_table_settings(self, values):
        """檢查「修改表格」表單（只有名稱與分類），回傳錯誤訊息或 None。"""
        if not str(values.get('name', '')).strip():
            return '請輸入表格名稱（不可空白）。'
        return None

    def apply_table_settings(self, index, fields):
        """修改一張表格的名稱與分類並存檔，回傳錯誤訊息或 None。

        這是合併更新：欄位、資料與表格上其他的鍵完全不動；內容沒變就不存檔。
        這張表的編輯器如果開著，不會被關掉，只更新它的視窗標題。
        """
        error = self.validate_table_settings(fields)
        if error:
            return error
        table = self.data['tables'][index]
        changes = {'name': str(fields['name']).strip(),
                   'category': str(fields.get('category', '')).strip() or '未分類'}
        if all(table.get(key) == value for key, value in changes.items()):
            return None
        records.merge_record(table, changes)
        self.save()
        self.reveal_library_item('tables', index)
        self.refresh_search()
        self.notify_table_editors('update_title', table)
        return None

    def edit_table(self):
        """「修改表格」：只修改選取表格的名稱與分類（規格第 9 節）；沒有選取表格時提示（D-14）。

        欄位的新增、改名、刪除與搬移都在表格視窗裡做，改欄名不會再清掉那一欄的資料（D-08）。
        選取多筆時提示「請只選取一筆」（規格第 10 節）。
        """
        selected = self.library_one('請先選取要修改的表格。')
        if not selected:
            return
        if selected[0] != 'tables':
            return self.hint('請先選取要修改的表格。')
        index = selected[1]
        table = self.data['tables'][index]
        fields = dialog(self.root, '修改表格的名稱與分類（欄位請在表格視窗內調整）', self.TABLE_SETTINGS_FIELDS,
                        {'name': table.get('name', ''), 'category': table.get('category', '未分類')},
                        validate=self.validate_table_settings,
                        choices={'category': self.table_category_choices()})
        if fields:
            self.apply_table_settings(index, fields)

    def delete_table(self):
        """刪除選取的表格（連同所有資料，選了多張就一次刪除）；選取裡沒有表格時提示。

        刪除前會關閉那些表格的視窗（D-06）。選到的筆記不會被刪。
        """
        tables = [item for item in self.library_selection() if item[0] == 'tables']
        if not tables:
            return self.hint('請先選取要刪除的表格。')
        self.delete_library_items(tables)

    def open_table(self):
        """開啟選取表格的編輯器（table_editor.TableEditor）並回傳它；沒有選取表格時提示。

        同一張表只開一個視窗：已經開著就把它拉到前面（D-07）。編輯器登記在 self.table_editors，
        刪除表格、還原備份或關閉主視窗時會先被關閉（D-06），關閉前會提交正在輸入的那一格。
        選取多筆時提示「請只選取一筆」。
        """
        selected = self.library_one('請先選擇表格。')
        if not selected:
            return None
        if selected[0] != 'tables':
            return self.hint('請先選擇表格。')
        return self.open_table_editor(self.data['tables'][selected[1]])

    # ----------------------------------------------------------------- 貓貓航空

    def airline_page(self):
        """建立「貓貓航空」分頁：航空帳號選擇、搜尋列、工具列與航點清單。"""
        p = self.pages['貓貓航空﹉∥']
        title = ttk.Frame(p)
        title.pack(fill='x')
        ttk.Label(title, text='✈  貓貓航空﹉∥   /   傳送航線管理', font=(UI_FONT, 16, 'bold')).pack(side='left')
        # v3.1：標題列的右邊是航空帳號的 OTP 驗證碼與倒數。
        self.air_otp_badge = OtpBadge(title)
        self.air_otp_badge.frame.pack(side='right')
        head = ttk.Frame(p)
        head.pack(fill='x', pady=6)
        ttk.Label(head, text='固定航空帳號：').pack(side='left')
        self.air_account = tk.StringVar()
        self.air_combo = ttk.Combobox(head, textvariable=self.air_account, state='readonly', width=26)
        self.air_combo.pack(side='left', padx=4)
        self.air_combo.bind('<<ComboboxSelected>>', self.air_changed)
        ttk.Button(head, text='複製帳號', command=lambda: self.copy_air(False)).pack(side='left', padx=3)
        ttk.Button(head, text='複製密碼', command=lambda: self.copy_air(True)).pack(side='left', padx=3)
        ttk.Button(head, text='複製 OTP', command=self.copy_air_otp).pack(side='left', padx=3)
        line = ttk.Frame(p)
        line.pack(fill='x', pady=6)
        ttk.Label(line, text='搜尋：').pack(side='left')
        self.air_search = tk.StringVar()
        self.air_search.trace_add('write', lambda *_: self.refresh_airline())
        ttk.Entry(line, textvariable=self.air_search, width=18).pack(side='left', padx=5)
        buttons = [('新增航點', self.add_route), ('批量新增航點', self.bulk_add_routes),
                   ('修改航點', self.edit_route), ('刪除航點', self.delete_route)]
        for label, action in buttons:
            ttk.Button(line, text=label, command=action).pack(side='left', padx=3)
        ttk.Label(p, text='搜尋角色、目的地或備註；雙擊航線即可編輯。'
                          'Ctrl 或 Shift 可多選、一次刪除；點欄位標題可排序。').pack(anchor='w')
        self.air_tree = self.tree(p, ['角色名稱', '目的地', '備註'], [220, 300, 450], selectmode='extended',
                                  sort_key='routes')
        self.air_tree.bind('<Double-1>', lambda e: self.edit_route() if self.air_tree.identify_row(e.y) else None)
        self.refresh_airline()

    def air_changed(self, *_):
        """航空帳號下拉選單改變時，記下新的航空帳號並存檔。"""
        self.data['airline_account'] = self.air_account.get()
        self.save()
        self.refresh_airline()

    def refresh_airline(self):
        """重新整理航空帳號下拉選單與航點清單（保留原本的選取）。"""
        names = [a.get('name', '') for a in self.data['accounts']]
        self.air_combo['values'] = names
        current = self.data.get('airline_account', '')
        if current not in names:
            current = ''
        self.air_account.set(current)
        q = self.air_search.get().strip().casefold()
        rows = []
        for i, r in enumerate(self.data['routes']):
            visible = (r.get('pilot', ''), r.get('destination', ''), r.get('memo', ''))
            if q in ' '.join(str(v) for v in visible).casefold():
                rows.append((str(i), visible, r))
        self.fill_tree(self.air_tree, self.arrange_rows('routes', rows))
        # v3.1：航空帳號可能換了，OTP 驗證碼跟著換。
        self.refresh_otp_display()

    def copy_air(self, secret):
        """把航空帳號的登入帳號（secret 為 True 時是密碼）複製到剪貼簿；密碼 30 秒後會嘗試清除（v3.1）。"""
        account = self.airline_account_record()
        if not account:
            return self.hint('請先在帳號管理新增航空帳號，並在此選擇。')
        self.copy(account.get('password' if secret else 'login', ''), secret=bool(secret),
                  what='密碼' if secret else '')

    def copy_air_otp(self):
        """「複製 OTP」（貓貓航空）：把航空帳號現在的 OTP 驗證碼複製到剪貼簿。"""
        account = self.airline_account_record()
        if not account:
            return self.hint('請先在帳號管理新增航空帳號，並在此選擇。')
        return self.copy_otp_of(account, '航空帳號還沒有設定 OTP。\n請到「帳號管理」選取這個帳號，按「設定 OTP」。')

    def route_pilot_choices(self, previous=''):
        """回傳航點表單的角色下拉選項（D-29）：有設定航空帳號時只列出那個帳號的角色。

        previous 是正在修改的航點原本的角色名稱；它不在名單裡時補在最後，才不會改不回去。
        """
        names = records.airline_pilots(self.data)
        if previous and previous not in names:
            names.append(previous)
        return names

    def airline_restriction(self):
        """回傳 (航空帳號暱稱, 航點的角色下拉是否只列出這個帳號的角色)。

        有設定航空帳號、而且那個帳號還存在時才會限制（與 records.airline_pilots 的規則相同）。
        """
        airline = self.data.get('airline_account', '')
        restricted = bool(airline) and records.name_taken(self.data['accounts'], airline)
        return airline, restricted

    def explain_no_pilots(self):
        """沒有角色可以當航點的角色時，說明原因與該怎麼做（新增航點與批量新增航點共用）。"""
        airline, restricted = self.airline_restriction()
        if restricted:
            self.hint('航空帳號「' + airline + '」底下還沒有角色。\n請先到「角色資料」把角色的所屬帳號設成這個帳號，'
                      '或在上方改選其他航空帳號。')
        else:
            self.hint('還沒有任何角色。請先到「角色資料」新增角色。')

    def route_form(self, old=None):
        """開啟航點表單，回傳表單欄位 {'pilot', 'destination', 'memo'}；取消或沒有角色可選時回傳 None。"""
        old = old or {}
        previous = old.get('pilot', '')
        names = self.route_pilot_choices(previous)
        airline, restricted = self.airline_restriction()
        if not names:
            self.explain_no_pilots()
            return None
        win = tk.Toplevel(self.root)
        win.withdraw()
        win.title('新增航點' if not old else '修改航點')
        win.transient(self.root)
        win.resizable(False, False)
        win.columnconfigure(1, weight=1)
        ttk.Label(win, text='角色名稱').grid(row=0, column=0, padx=16, pady=12, sticky='w')
        pilot = tk.StringVar(value=previous)
        cb = ttk.Combobox(win, textvariable=pilot, values=names, state='readonly', width=42)
        cb.grid(row=0, column=1, padx=16, pady=12, sticky='ew')
        if restricted:
            ttk.Label(win, text='只列出航空帳號「' + airline + '」的角色。', foreground='#9b7782').grid(
                row=1, column=1, padx=16, sticky='w')
        ttk.Label(win, text='目的地').grid(row=2, column=0, padx=16, pady=12, sticky='w')
        destination = ttk.Entry(win, width=45)
        destination.insert(0, old.get('destination', ''))
        destination.grid(row=2, column=1, padx=16, pady=12, sticky='ew')
        ttk.Label(win, text='備註').grid(row=3, column=0, padx=16, pady=12, sticky='nw')
        memo = tk.Text(win, width=45, height=5, wrap='word', font=(UI_FONT, BASE_SIZE), bg='#fffdfa', fg='#765d65')
        memo.insert('1.0', old.get('memo', ''))
        memo.grid(row=3, column=1, padx=16, pady=12, sticky='ew')
        result = []

        def submit():
            """按下「儲存」：角色或目的地沒填時提示並留在表單。"""
            name = pilot.get().strip()
            place = clean_text(destination.get()).strip()
            if not name or not place:
                messagebox.showwarning('資料不足', '請選擇角色名稱並填寫目的地。', parent=win)
                return
            note = clean_text(memo.get('1.0', 'end-1c')).strip()
            result.append({'pilot': name, 'destination': place, 'memo': note})
            win.destroy()

        ttk.Button(win, text='取消', command=win.destroy).grid(row=4, column=0, padx=16, pady=16)
        ttk.Button(win, text='儲存', command=submit, style='Accent.TButton').grid(row=4, column=1, padx=16, pady=16, sticky='e')
        win.bind('<Escape>', lambda _: win.destroy())
        show_window(win, self.root)
        (destination if previous else cb).focus_set()
        self.root.wait_window(win)
        return result[0] if result else None

    def apply_route(self, fields, index=None):
        """新增（index 為 None）或修改一個航點並存檔，回傳航點的位置。

        修改是合併更新：舊版留下的隱藏欄位（例如地圖代號、座標）原樣保留。
        """
        routes = self.data['routes']
        if index is None:
            routes.append(dict(fields))
            index = len(routes) - 1
        else:
            records.merge_record(routes[index], fields)
        self.save()
        self.refresh_airline()
        self.refresh_dashboard()
        self.refresh_search()
        self.select_item(self.air_tree, str(index))
        return index

    def add_route(self):
        """新增航點。"""
        fields = self.route_form()
        if fields:
            self.apply_route(fields)

    def edit_route(self):
        """修改選取的航點；沒有選取時提示（D-14），選取多筆時提示「請只選取一筆」。"""
        index = self.pick_one(self.air_tree, '航點')
        if index is None:
            return
        fields = self.route_form(self.data['routes'][index])
        if fields:
            self.apply_route(fields, index)

    def delete_route(self):
        """刪除選取的航點，可以一次刪除多個（只確認一次、先備份）；沒有選取時提示（D-14）。"""
        indexes = self.selected_indexes(self.air_tree)
        if not indexes:
            return self.hint('請先選取要刪除的航點。')
        self.confirm_and_delete('routes', indexes)

    # ----------------------------------------------------------------- 批量新增航點（規格第 10 節）

    def validate_bulk_routes(self, pilot, text):
        """檢查「批量新增航點」的輸入，回傳錯誤訊息或 None：要選角色，而且至少要有一行目的地。"""
        pilot = str(pilot or '').strip()
        if not pilot:
            return '請先選擇角色名稱。'
        if pilot not in self.route_pilot_choices():
            return '角色「' + pilot + '」不在可以選的名單裡，請重新選擇。'
        if not records.parse_routes_text(text):
            return '沒有可以新增的航點。請每行輸入一個目的地（後面可以用 Tab 或逗號接備註）。'
        return None

    def add_routes(self, pilot, text):
        """批量新增航點（不含畫面）：把多行文字交給 records.parse_routes_text，每行變成 pilot 的一個航點。

        全部加在最後、只存檔一次，然後重新整理並選取新增的航點。回傳新增了幾個；
        輸入有問題（沒選角色、沒有任何目的地）時什麼都不做並回傳 0。
        """
        if self.validate_bulk_routes(pilot, text):
            return 0
        pilot = str(pilot).strip()
        routes = self.data['routes']
        first = len(routes)
        for item in records.parse_routes_text(text):
            routes.append({'pilot': pilot, 'destination': item['destination'], 'memo': item['memo']})
        added = len(routes) - first
        self.save()
        self.refresh_airline()
        self.refresh_dashboard()
        self.refresh_search()
        visible = [str(index) for index in range(first, len(routes)) if self.air_tree.exists(str(index))]
        if visible:
            self.air_tree.selection_set(visible)
            self.air_tree.focus(visible[0])
            self.air_tree.see(visible[-1])
            self.air_tree.see(visible[0])
        self.set_status('✦ 已新增 ' + str(added) + ' 個航點（角色：' + pilot + '）')
        return added

    def bulk_routes_form(self):
        """開啟「批量新增航點」表單，回傳 {'pilot': 角色名稱, 'text': 貼上的文字}；取消或沒有角色可選時回傳 None。

        角色下拉的選項來自 records.airline_pilots（與新增航點相同，D-29）。
        輸入有問題時把原因顯示在表單裡，表單不關閉、貼上的內容不會不見。
        """
        names = self.route_pilot_choices()
        if not names:
            self.explain_no_pilots()
            return None
        airline, restricted = self.airline_restriction()
        win = tk.Toplevel(self.root)
        win.withdraw()
        win.title('批量新增航點')
        win.transient(self.root)
        win.resizable(False, False)
        win.columnconfigure(1, weight=1)
        ttk.Label(win, text='角色名稱').grid(row=0, column=0, padx=16, pady=(14, 6), sticky='w')
        pilot = tk.StringVar(master=win, value=names[0] if len(names) == 1 else '')
        pilot_box = ttk.Combobox(win, textvariable=pilot, values=names, state='readonly', width=42)
        pilot_box.grid(row=0, column=1, padx=16, pady=(14, 6), sticky='ew')
        note = '每行一個航點：「目的地」、「目的地<Tab>備註」或「目的地,備註」；空行會略過。\n' \
               '可以直接從 Excel 複製兩欄（目的地、備註）貼上。'
        if restricted:
            note = '只列出航空帳號「' + airline + '」的角色。\n' + note
        ttk.Label(win, text=note, foreground='#9b7782', justify='left').grid(
            row=1, column=0, columnspan=2, padx=16, pady=(0, 6), sticky='w')
        body = ttk.Frame(win)
        body.grid(row=2, column=0, columnspan=2, padx=16, pady=4, sticky='nsew')
        text = tk.Text(body, width=58, height=12, wrap='none', undo=True, font=(UI_FONT, BASE_SIZE),
                       bg='#fffdfa', fg='#765d65')
        scroll = ttk.Scrollbar(body, orient='vertical', command=text.yview)
        text.configure(yscrollcommand=scroll.set)
        text.pack(side='left', fill='both', expand=True)
        scroll.pack(side='right', fill='y')
        error_var = tk.StringVar(master=win)
        error_label = ttk.Label(win, textvariable=error_var, foreground='#b03a4a', wraplength=520, justify='left')
        result = []

        def submit():
            """按下「新增」：輸入有問題就在表單裡顯示原因並留在表單，沒問題才關閉。"""
            content = clean_text(text.get('1.0', 'end-1c'))
            error = self.validate_bulk_routes(pilot.get(), content)
            if error:
                error_var.set(error)
                error_label.grid(row=3, column=0, columnspan=2, sticky='w', padx=16, pady=(4, 0))
                return
            result.append({'pilot': pilot.get().strip(), 'text': content})
            win.destroy()

        ttk.Button(win, text='取消', command=win.destroy).grid(row=4, column=0, padx=16, pady=14, sticky='w')
        ttk.Button(win, text='新增', command=submit, style='Accent.TButton').grid(
            row=4, column=1, padx=16, pady=14, sticky='e')
        win.bind('<Escape>', lambda _: win.destroy())
        show_window(win, self.root)
        (text if pilot.get() else pilot_box).focus_set()
        self.root.wait_window(win)
        return result[0] if result else None

    def bulk_add_routes(self):
        """「批量新增航點」按鈕：選一名角色、貼上多行文字，每行新增一個航點（規格第 10 節）。"""
        fields = self.bulk_routes_form()
        if fields:
            self.add_routes(fields['pilot'], fields['text'])

    def tab_changed(self, event=None):
        """切換分頁時，更新冒險總覽的內容，並收起全域搜尋的結果清單。"""
        name = self.nb.tab(self.nb.select(), 'text')
        self.hide_search_popup()
        if '總覽' in name:
            self.refresh_dashboard()

    # ----------------------------------------------------------------- 冒險總覽

    CARD_COLUMNS = 3
    CARDS_BACKGROUND = '#fbf4f0'

    def dashboard_page(self):
        """建立「冒險總覽」分頁：標題列（右邊是全域搜尋框）、統計數字、快速按鈕與可捲動的角色卡片區。

        卡片區可以用滑鼠滾輪捲動（D-24）。
        """
        p = self.pages['冒險總覽']
        head = ttk.Frame(p)
        head.pack(fill='x')
        titles = ttk.Frame(head)
        titles.pack(side='left', anchor='w')
        ttk.Label(titles, text='✧  冒險者大廳', font=(UI_FONT, 19, 'bold')).pack(anchor='w', pady=(0, 2))
        ttk.Label(titles, text='角色卡片、帳號概況與貓貓航空快速入口').pack(anchor='w')
        self.search_box(head)
        self.stats = ttk.Label(p, text='', font=(UI_FONT, BASE_SIZE + 1, 'bold'))
        self.stats.pack(anchor='w', pady=(10, 6))
        bar = ttk.Frame(p)
        bar.pack(fill='x', pady=5)
        ttk.Button(bar, text='＋ 新增角色', command=self.add_character, style='Accent.TButton').pack(side='left', padx=4)
        ttk.Button(bar, text='✈ 前往貓貓航空',
                   command=lambda: self.nb.select(self.pages['貓貓航空﹉∥'])).pack(side='left', padx=4)
        outer = ttk.Frame(p)
        outer.pack(fill='both', expand=True)
        self.cards_canvas = tk.Canvas(outer, bg=self.CARDS_BACKGROUND, highlightthickness=0,
                                      yscrollincrement=CARDS_SCROLL_INCREMENT)
        scroll = ttk.Scrollbar(outer, orient='vertical', command=self.cards_canvas.yview)
        self.cards_canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        self.cards_canvas.pack(side='left', fill='both', expand=True)
        self.cards_area = tk.Frame(self.cards_canvas, bg=self.CARDS_BACKGROUND)
        self.cards_canvas.create_window((0, 0), window=self.cards_area, anchor='nw', tags='content')
        self.cards_area.bind(
            '<Configure>', lambda e: self.cards_canvas.configure(scrollregion=self.cards_canvas.bbox('all')))
        self.cards_canvas.bind('<Configure>', lambda e: self.cards_canvas.itemconfigure('content', width=e.width))
        # 滾輪（D-24）：處理函式綁在「卡片區專用的綁定標籤」上，只有卡片區裡的元件帶這個標籤。
        # 指標停在卡片（或卡片之間的空白）上才會捲動；沒有用 bind_all，所以不會影響其他分頁。
        self.root.bind_class(CARDS_WHEEL_TAG, '<MouseWheel>', self.on_cards_wheel)
        self.enable_cards_wheel(self.cards_canvas)
        self.refresh_dashboard()

    def enable_cards_wheel(self, widget):
        """讓 widget 與它裡面所有的元件都能用滾輪捲動卡片區（加上卡片區專用的綁定標籤）。"""
        for item in walk_widgets(widget):
            tags = item.bindtags()
            if CARDS_WHEEL_TAG not in tags:
                item.bindtags((CARDS_WHEEL_TAG,) + tuple(tags))

    def on_cards_wheel(self, event):
        """滑鼠滾輪捲動角色卡片區（D-24）；所有卡片本來就看得到（不需要捲動）時不動。"""
        steps = wheel_steps(getattr(event, 'delta', 0))
        if not steps:
            return None
        first, last = self.cards_canvas.yview()
        if first <= 0.0 and last >= 1.0:
            return 'break'
        self.cards_canvas.yview_scroll(steps * CARDS_WHEEL_UNITS, 'units')
        return 'break'

    def thumbnail_image(self, data):
        """回傳角色卡片用的縮圖（PhotoImage）；沒有照片、圖片檔不見或資料解不開時回傳 None。

        data 是縮圖的參照（v2.9 的圖片檔名，或舊格式的 base64）。依參照快取（規格第 11 節）：
        圖片檔名就是內容的雜湊，參照相同內容就相同，重新整理時不重複讀檔解碼；
        圖片物件留在快取裡，所以不會被回收而變成空白。讀不到的也會記下來，不會每次重試。
        """
        if not isinstance(data, str) or not data:
            return None
        if data in self._thumb_cache:
            return self._thumb_cache[data]
        try:
            image = photo_image_from_ref(data, (CARD_THUMB_SIDE, CARD_THUMB_SIDE), self.root)
        except Exception:
            image = None
        self._thumb_cache[data] = image
        return image

    @staticmethod
    def thumbnail_caption(data, image):
        """卡片照片框沒有圖時下方的小字：圖片檔不見是「照片遺失」，解不開是「無法顯示」，沒有照片是空白。"""
        if not data or image is not None:
            return ''
        if is_image_name(data) and not image_file_path(data).exists():
            return '照片遺失'
        return '無法顯示'

    def prune_thumbnail_cache(self):
        """只留目前角色還在用的縮圖：換掉或刪掉的照片不會一直佔著記憶體。回傳清掉了幾個。"""
        used = {stored_photo(character, prefer_thumb=True) for character in self.data['characters']}
        stale = [key for key in self._thumb_cache if key not in used]
        for key in stale:
            del self._thumb_cache[key]
        return len(stale)

    def build_character_card(self, parent, character):
        """建立一張角色卡片（還沒排進版面），回傳 (卡片外框, 照片框)。

        左邊是固定大小的照片框（有縮圖顯示縮圖，沒有就畫佔位圖樣），右邊是名稱、職業與等級，
        所以不論有沒有照片，每張卡片的版面都一樣。卡片只呈現角色名冊裡的同一份資料，不另存一份。
        按鈕與照片都會開啟角色資料頁；記住的是角色的資料物件，不是它在清單裡的位置。
        """
        paper = '#fffaf5'
        ink = '#765661'
        soft = '#8b7076'

        def open_page(event=None):
            """開啟這張卡片的角色資料頁。"""
            self.open_character_page(character)

        card = tk.Frame(parent, bg=paper, highlightbackground='#c7b6a2', highlightthickness=2)
        card.grid_columnconfigure(1, weight=1)
        tk.Frame(card, bg='#c7b6a2', height=3).grid(row=0, column=0, columnspan=2, sticky='ew')
        box = PhotoBox(card, CARD_THUMB_SIDE)
        data = stored_photo(character, prefer_thumb=True)
        image = self.thumbnail_image(data)
        box.show(image, self.thumbnail_caption(data, image))
        box.canvas.configure(cursor='hand2')
        box.canvas.grid(row=1, column=0, rowspan=3, sticky='n', padx=(14, 12), pady=(14, 6))
        box.canvas.bind('<Button-1>', open_page)
        name = str(character.get('name') or '未命名')
        name_label = tk.Label(card, text='✧  ' + name, font=(UI_FONT, 15, 'bold'), bg=paper,
                              fg=ink, anchor='w', justify='left', wraplength=CARD_NAME_MIN_WRAP)
        name_label.grid(row=1, column=1, sticky='ew', padx=(0, 14), pady=(14, 6))
        # 名稱依卡片實際的寬度換行：視窗變寬或變窄時跟著調整，長名稱不會被切掉。
        name_label.bind('<Configure>', lambda event: self.fit_card_label(name_label, event.width))
        job_line = '✦  ' + str(character.get('job') or '—') + '  ·  ' + str(character.get('server') or '查爾斯')
        job_label = tk.Label(card, text=job_line, font=(UI_FONT, BASE_SIZE), bg='#f4e7e7', fg=ink,
                             anchor='w', justify='left', wraplength=CARD_NAME_MIN_WRAP)
        job_label.grid(row=2, column=1, sticky='ew', padx=(0, 14), ipady=4)
        levels = 'Base  ' + str(character.get('base') or '—') + '      Job  ' + str(character.get('joblv') or '—')
        levels_label = tk.Label(card, text=levels, font=(UI_FONT, BASE_SIZE), bg=paper, fg=soft,
                                anchor='w', justify='left', wraplength=CARD_NAME_MIN_WRAP)
        levels_label.grid(row=3, column=1, sticky='new', padx=(0, 14), pady=(8, 0))
        # v2.9 字放大之後，視窗縮到最小寬度時這兩行也可能放不下：一樣依實際寬度換行，不會被切掉。
        for label in (job_label, levels_label):
            label.bind('<Configure>', lambda event, item=label: self.fit_card_label(item, event.width))
        card.grid_rowconfigure(3, weight=1)
        tk.Label(card, text='所屬帳號  ·  ' + str(character.get('account') or '未指定'),
                 font=(UI_FONT, BASE_SIZE), bg=paper, fg=soft, anchor='w').grid(
                     row=4, column=0, columnspan=2, sticky='ew', padx=14, pady=(4, 0))
        ttk.Button(card, text='查看／編輯角色  ›', command=open_page).grid(
            row=5, column=0, columnspan=2, sticky='e', padx=14, pady=8)
        footer = tk.Frame(card, bg=paper)
        footer.grid(row=5, column=0, columnspan=2, sticky='w', padx=14, pady=8)
        # 自訂順序：往前／往後移一格。已經在最前面或最後面時，那一顆按鈕不能按。
        position = self.character_index(character)
        last = len(self.data['characters']) - 1
        earlier = ttk.Button(footer, text='◀', width=3, style='Move.TButton',
                             command=lambda: self.move_character(character, -1))
        earlier.pack(side='left')
        later = ttk.Button(footer, text='▶', width=3, style='Move.TButton',
                           command=lambda: self.move_character(character, 1))
        later.pack(side='left', padx=(4, 0))
        if position is not None and position <= 0:
            earlier.state(['disabled'])
        if position is not None and position >= last:
            later.state(['disabled'])
        return card, box

    def move_character(self, character, step):
        """把一隻角色在名冊裡往前（step=-1）或往後（step=1）移一格並存檔；有移動回傳 True。

        冒險總覽的卡片照名冊的順序顯示（卡片上的 ◀ ▶）。v2.9 起「角色資料」分頁的清單用欄位標題排序，
        不跟著卡片的順序走（值相同時用角色名稱分先後，所以移動卡片不會改變清單的順序）。
        只調整順序，角色的內容（含照片）與航點都不動；已經在最前面或最後面時不做事。
        """
        characters = self.data['characters']
        index = self.character_index(character)
        if index is None:
            return False
        target = index + (1 if step > 0 else -1)
        if not 0 <= target < len(characters):
            return False
        characters[index], characters[target] = characters[target], characters[index]
        self.save()
        self.refresh_all()
        return True

    @staticmethod
    def fit_card_label(label, width):
        """把卡片上角色名稱的換行寬度調成它實際拿到的寬度（至少 CARD_NAME_MIN_WRAP）；有調整回傳 True。

        差距在 2 像素以內就不動，避免版面來回重排。
        """
        wanted = max(CARD_NAME_MIN_WRAP, int(width) - 2)
        current = int(str(label.cget('wraplength')))
        if abs(current - wanted) <= 2:
            return False
        label.configure(wraplength=wanted)
        return True

    def refresh_dashboard(self):
        """重新整理冒險總覽：更新統計數字並重畫所有角色卡片（縮圖取自快取，不重複解碼）。"""
        if not hasattr(self, 'cards_area'):
            return
        for widget in self.cards_area.winfo_children():
            widget.destroy()
        self.card_boxes = []
        characters = self.data['characters']
        self.stats.configure(text='帳號 ' + str(len(self.data['accounts'])) + ' 個     角色 ' + str(len(characters))
                             + ' 隻     航點 ' + str(len(self.data['routes'])) + ' 個     筆記 '
                             + str(len(self.data['notes'])) + ' 篇')
        if not characters:
            tk.Label(self.cards_area, text='目前沒有角色，點選「新增角色」建立第一張角色卡片。',
                     bg=self.CARDS_BACKGROUND, fg='#886d78', font=(UI_FONT, BODY_SIZE)).pack(pady=50)
        else:
            for position, character in enumerate(characters):
                row, column = divmod(position, self.CARD_COLUMNS)
                card, box = self.build_character_card(self.cards_area, character)
                card.grid(row=row, column=column, padx=12, pady=12, sticky='nsew')
                self.card_boxes.append(box)
            # 三欄等寬；同一列的卡片一樣高（sticky='nsew'），有沒有照片版面都整齊。
            for column in range(self.CARD_COLUMNS):
                self.cards_area.grid_columnconfigure(column, weight=1, uniform='cards')
        self.enable_cards_wheel(self.cards_area)
        self.prune_thumbnail_cache()

    def open_character_card(self, idx):
        """開啟角色名冊裡第 idx 隻角色的資料頁（規格第 11 節），回傳 CharacterPage；idx 超出範圍時回傳 None。

        v2.4 是切到「角色資料」分頁並直接開啟編輯表單；v2.8 改成先開唯讀的角色資料頁，
        要修改再按頁面上的「編輯」。角色清單上的選取會跟著移到這隻角色。
        """
        characters = self.data['characters']
        if not isinstance(idx, int) or not 0 <= idx < len(characters):
            return None
        return self.open_character_page(characters[idx])

    # ----------------------------------------------------------------- 全域搜尋

    SEARCH_POPUP_SIZE = (760, 380)
    SEARCH_HINT = '雙擊或按 Enter 開啟；按 Esc 收起。不會搜尋或顯示密碼。'
    SEARCH_EMPTY = '找不到符合的資料。'

    def search_box(self, parent):
        """在冒險總覽標題列的右邊建立全域搜尋框，並準備好彈出在它下方的結果清單（平常隱藏）。

        打字就搜尋；按 ↓ 移到結果清單，Enter 開啟（沒有選取時開第一筆），Esc 收起。
        """
        holder = ttk.Frame(parent)
        holder.pack(side='right', anchor='e', pady=(6, 0))
        ttk.Label(holder, text='⌕ 全域搜尋').pack(side='left', padx=(0, 8))
        self.global_query = tk.StringVar()
        self.search_entry = ttk.Entry(holder, textvariable=self.global_query, width=30,
                                      font=(UI_FONT, BASE_SIZE + 1))
        self.search_entry.pack(side='left')
        popup = tk.Toplevel(self.root)
        popup.withdraw()
        popup.overrideredirect(True)
        self.search_popup = popup
        self.search_popup_shown = False
        frame = tk.Frame(popup, bg='#fffaf5', highlightbackground='#c7b6a2', highlightthickness=2)
        frame.pack(fill='both', expand=True)
        # 說明文字先放在最下面，清單再佔滿剩下的空間（順序反過來的話說明會被清單擠出視窗）。
        self.search_note = tk.StringVar(value=self.SEARCH_HINT)
        ttk.Label(frame, textvariable=self.search_note).pack(side='bottom', anchor='w', padx=10, pady=(0, 8))
        self.search_tree = self.tree(frame, ['類型', '名稱／目的地', '相關資訊'], [80, 220, 420])
        self.search_results = []
        self.global_query.trace_add('write', lambda *_: self.on_search_typed())
        self.search_tree.bind('<Double-1>', self.open_search_result)
        self.search_tree.bind('<Return>', self.open_search_result)
        self.search_tree.bind('<Escape>', lambda event: self.hide_search_popup(to_entry=True))
        self.search_tree.bind('<FocusOut>', self.on_search_focus_out)
        self.search_entry.bind('<Down>', self.focus_search_results)
        self.search_entry.bind('<Return>', self.open_search_result)
        self.search_entry.bind('<Escape>', lambda event: self.hide_search_popup())
        self.search_entry.bind('<FocusOut>', self.on_search_focus_out)
        self.search_entry.bind('<FocusIn>', lambda event: self.on_search_typed())
        self.root.bind('<Configure>', self.on_root_moved, add='+')
        self.refresh_search()

    def on_search_typed(self):
        """搜尋框的文字改變（或搜尋框拿到焦點）：更新結果；有輸入文字就彈出清單，清空就收起。"""
        self.refresh_search()
        if self.global_query.get().strip():
            self.show_search_popup()
        else:
            self.hide_search_popup()

    def search_popup_geometry(self):
        """算出結果清單的位置：貼在搜尋框正下方、右邊對齊搜尋框，回傳 Tk 的 geometry 字串。"""
        width, height = self.SEARCH_POPUP_SIZE
        entry = self.search_entry
        right = entry.winfo_rootx() + entry.winfo_width()
        left = max(0, right - width)
        top = entry.winfo_rooty() + entry.winfo_height() + 2
        return str(width) + 'x' + str(height) + '+' + str(left) + '+' + str(top)

    def show_search_popup(self):
        """把結果清單顯示在搜尋框下方（已經顯示時只更新位置）；鍵盤焦點留在搜尋框。"""
        self.search_popup.geometry(self.search_popup_geometry())
        # v3.1：主視窗置頂時，結果清單也要置頂，不然會被主視窗蓋住。
        follow_topmost(self.search_popup, self.root)
        self.search_popup_shown = True
        self.search_popup.deiconify()
        self.search_popup.lift()

    def hide_search_popup(self, to_entry=False):
        """收起結果清單；to_entry 為 True 時把鍵盤焦點放回搜尋框。還沒建立搜尋框時不做事。"""
        if not hasattr(self, 'search_popup'):
            return
        self.search_popup_shown = False
        try:
            self.search_popup.withdraw()
            if to_entry:
                self.search_entry.focus_set()
        except tk.TclError:
            pass

    def focus_search_results(self, event=None):
        """在搜尋框按 ↓：把鍵盤焦點移到結果清單並選取第一筆（原本有選取就維持）。"""
        rows = self.search_tree.get_children()
        if not rows or not self.search_popup_shown:
            return 'break'
        if not self.search_tree.selection():
            self.search_tree.selection_set(rows[0])
        self.search_tree.focus(self.search_tree.selection()[0])
        self.search_tree.focus_force()
        return 'break'

    def on_search_focus_out(self, event=None):
        """搜尋框或結果清單失去焦點：稍等一下再檢查，焦點不在這兩者身上就收起清單。"""
        self.root.after(150, self.close_search_if_unfocused)

    def close_search_if_unfocused(self):
        """鍵盤焦點已經離開搜尋框與結果清單時收起清單（點到別的地方、切到別的程式）。"""
        if not getattr(self, 'search_popup_shown', False):
            return
        try:
            focused = self.root.tk.call('focus')
            focused = str(focused) if focused else ''
            if focused not in (str(self.search_entry), str(self.search_tree)):
                self.hide_search_popup()
        except tk.TclError:
            pass

    def on_root_moved(self, event=None):
        """主視窗移動或改變大小時，讓顯示中的結果清單跟著搜尋框走。"""
        if event is not None and event.widget is not self.root:
            return
        if getattr(self, 'search_popup_shown', False):
            try:
                self.search_popup.geometry(self.search_popup_geometry())
            except tk.TclError:
                pass

    def refresh_search(self):
        """依搜尋文字重新整理全域搜尋的結果（保留原本的選取）。不搜尋也不顯示密碼。"""
        if not hasattr(self, 'search_tree'):
            return
        self.search_results = []
        rows = []
        q = self.global_query.get().strip().casefold()

        def add(kind, title, detail, page, index, record):
            """符合搜尋文字的項目加進結果清單。"""
            title = str(title)
            if q in (title + ' ' + detail).casefold():
                iid = str(len(self.search_results))
                self.search_results.append((page, index))
                rows.append((iid, (kind, title, detail[:180]), record))

        if q:
            for i, a in enumerate(self.data['accounts']):
                add('帳號', a.get('name', ''), str(a.get('login', '')) + ' ' + str(a.get('memo', '')), '帳號管理', i, a)
            for i, c in enumerate(self.data['characters']):
                detail = ' '.join(str(c.get(k, '')) for k in ('job', 'server', 'account', 'memo', 'base', 'joblv'))
                add('角色', c.get('name', ''), detail, '角色資料', i, c)
            for i, r in enumerate(self.data['routes']):
                add('航點', r.get('destination', ''), ' '.join(str(v) for v in r.values()), '貓貓航空﹉∥', i, r)
            for i, n in enumerate(self.data['notes']):
                add('筆記', n.get('title', ''), str(n.get('category', '')) + ' ' + str(n.get('body', '')), '遊戲筆記', i, n)
            for i, x in enumerate(self.data['tables']):
                detail = (str(x.get('category', '未分類')) + ' ' + ' '.join(map(str, x.get('columns', []))) + ' '
                          + ' '.join(' '.join(map(str, row)) for row in x.get('rows', [])))
                add('表格', x.get('name', ''), detail, '遊戲筆記／表格', i, x)
        self.fill_tree(self.search_tree, rows)
        self.search_note.set(self.SEARCH_EMPTY if q and not rows else self.SEARCH_HINT)

    def open_search_result(self, event=None):
        """雙擊搜尋結果或按 Enter：收起清單、切到對應的分頁並選取那一筆；筆記與表格會直接開啟。

        在搜尋框按 Enter 而清單沒有選取時，開啟第一筆。
        """
        i = self.selected(self.search_tree)
        if i is None and self.search_results:
            i = 0
        if i is None or i >= len(self.search_results):
            return
        page, idx = self.search_results[i]
        self.hide_search_popup()
        target = '遊戲筆記' if page == '遊戲筆記／表格' else page
        self.nb.select(self.pages[target])
        if page.startswith('遊戲筆記'):
            key = 'notes' if page == '遊戲筆記' else 'tables'
            if self.reveal_library_item(key, idx):
                self.open_library_item()
            return
        if page == '貓貓航空﹉∥':
            self.air_search.set('')
            self.refresh_airline()
        tree = {'帳號管理': self.accounts_tree, '角色資料': self.chars_tree, '貓貓航空﹉∥': self.air_tree}[page]
        self.select_item(tree, str(idx))

    # ----------------------------------------------------------------- 主密碼、備份與還原

    def change_master_password(self):
        """變更主密碼：驗證目前的密碼 → 輸入兩次新密碼 → 確認 → 交給 Vault.change_password 寫檔。

        新密碼太短、含有不完整的字元（刪到一半的表情符號）、與舊密碼相同或兩次輸入不同，
        都說明原因後結束，資料檔不變。
        """
        old = simpledialog.askstring('驗證身分', '請輸入目前的主密碼：', show='●', parent=self.root)
        if old is None:
            return
        try:
            verified = self.vault.verify_password(old)
        except VaultFormatError:
            messagebox.showerror('無法驗證', '資料檔的格式有誤，無法驗證主密碼。\n\n' + backup_hint(), parent=self.root)
            return
        except OSError as exc:
            messagebox.showerror('無法驗證', '無法讀取資料檔：' + str(exc), parent=self.root)
            return
        if not verified:
            messagebox.showerror('驗證失敗', '目前的主密碼不正確。', parent=self.root)
            return
        new = simpledialog.askstring('設定新主密碼', '請輸入新的主密碼（至少 6 個字元）：', show='●', parent=self.root)
        if new is None:
            return
        if len(new) < 6:
            messagebox.showerror('密碼太短', '新主密碼至少需要 6 個字元。', parent=self.root)
            return
        if has_broken_characters(new):
            messagebox.showerror('密碼無法使用', self.BROKEN_PASSWORD_TEXT, parent=self.root)
            return
        if new == old:
            messagebox.showerror('密碼未變更', '新密碼不可與舊密碼相同。', parent=self.root)
            return
        confirm = simpledialog.askstring('確認新主密碼', '請再次輸入新主密碼：', show='●', parent=self.root)
        if confirm is None:
            return
        if new != confirm:
            messagebox.showerror('確認失敗', '兩次輸入的新密碼不同。', parent=self.root)
            return
        if not messagebox.askyesno('確認變更', '確定更換主密碼？\n既有的舊備份仍需使用舊密碼解鎖。', parent=self.root):
            return
        try:
            changed = self.vault.change_password(old, new)
        except Exception as exc:
            messagebox.showerror('變更失敗', '原資料未變更：' + str(exc), parent=self.root)
            return
        if not changed:
            messagebox.showerror('驗證失敗', '目前的主密碼不正確。', parent=self.root)
            return
        messagebox.showinfo('變更成功', '主密碼已更新，原有資料保留。\n建議現在使用「備份資料」製作新備份。', parent=self.root)

    def backup(self):
        """「備份資料」：先存檔，再把加密的資料檔與用到的圖片存成一個備份壓縮檔（.zip，v2.9）。

        壓縮檔裡的資料檔是加密的（主密碼相同）；圖片沒有加密（與 data\\images 相同）。
        找不到或壞掉的圖片不會放進去，完成訊息會說有幾張。回傳是否備份成功。
        """
        if not self.save():
            return False
        path = filedialog.asksaveasfilename(
            parent=self.root, defaultextension='.zip',
            initialfile='RO備份_' + now().strftime('%Y%m%d_%H%M') + '.zip',
            filetypes=[('備份壓縮檔', '*.zip')])
        if not path:
            return False
        if Path(path).suffix.lower() != '.zip':
            path = str(path) + '.zip'
        try:
            added, problems = self.vault.export_backup(path)
        except Exception as e:
            messagebox.showerror('備份失敗', str(e), parent=self.root)
            return False
        messagebox.showinfo(
            '備份完成',
            '備份已儲存：\n' + str(path) + '\n\n裡面有加密的資料檔與 ' + str(added) + ' 張圖片，'
            '要讀回來時在「還原備份」直接選這個 .zip 檔。\n請妥善保管主密碼。'
            + self._picture_problem_note(problems),
            parent=self.root)
        return True

    def restore(self):
        """「還原備份」的對話流程（D-04）：選檔 → 驗證密碼與格式 → 確認 → 交給 install_restore。

        密碼錯誤、檔案無效、讀不到檔案各有各的訊息；這個階段不會動到任何資料。
        """
        path = filedialog.askopenfilename(
            parent=self.root,
            filetypes=[('備份檔（.zip 或 .roenc）', '*.zip *.roenc'), ('所有檔案', '*.*')])
        if not path:
            return
        try:
            parse_vault_bytes(read_backup_file(path)[0])
        except VaultFormatError:
            messagebox.showerror('還原失敗', '這個檔案不是有效的備份檔。\n目前的資料沒有變更。', parent=self.root)
            return
        except OSError as exc:
            messagebox.showerror('還原失敗', '無法讀取備份檔：' + str(exc) + '\n目前的資料沒有變更。', parent=self.root)
            return
        password = simpledialog.askstring('驗證備份', '輸入此備份的主密碼：', show='●', parent=self.root)
        if not password:
            return
        try:
            ticket = verify_backup(path, password)
        except InvalidToken:
            messagebox.showerror('還原失敗', '備份的主密碼錯誤。\n目前的資料沒有變更。', parent=self.root)
            return
        except VaultFormatError:
            messagebox.showerror('還原失敗', '備份檔的內容無效（資料格式不符）。\n目前的資料沒有變更。', parent=self.root)
            return
        except OSError as exc:
            messagebox.showerror('還原失敗', '無法讀取備份檔：' + str(exc) + '\n目前的資料沒有變更。', parent=self.root)
            return
        if not messagebox.askyesno(
                '重要確認',
                '還原會用備份取代目前所有的資料！\n\n'
                '程式會先把目前的資料另存一份到自動備份資料夾（pre_ 開頭的檔案）。\n確定還原？',
                parent=self.root):
            return
        self.install_restore(ticket)

    def install_restore(self, ticket):
        """還原的執行階段（D-04），回傳資料檔是否已經換成備份。

        順序：關閉所有表格編輯器（輸入中的儲存格先寫進舊資料）→ 操作前備份 → 寫暫存檔並改名取代
        → 換成備份的資料並套用 migrate → 再確認沒有表格編輯器開著 → 重新整理畫面。
        取代之前失敗：說明「目前的資料沒有變更」。取代之後才出錯：如實說明檔案已經換了，
        絕不顯示成「密碼錯誤」。
        還原如果是當天第一次寫入，Vault.install_backup 會先做每日備份（被換掉的資料留在 RO_今天 裡）；
        那份每日備份沒做成時不擋還原，只在完成訊息裡如實說明。
        """
        self.close_table_editors()
        saved_as = None
        try:
            saved_as = self.vault.backup_before('還原')
        except Exception as exc:
            if not messagebox.askyesno(
                    '無法先備份目前的資料',
                    '還原之前要先把目前的資料另存一份，但是沒有成功。\n原因：' + str(exc)
                    + '\n\n仍然要繼續還原嗎？（繼續的話，目前的資料會被備份取代，無法復原。）',
                    default='no', parent=self.root):
                return False
        try:
            self.vault.install_backup(ticket)
        except RestoreIncomplete as exc:
            log_exception(exc)
            messagebox.showerror(
                '還原沒有完成',
                '備份檔已經取代了資料檔，但是載入資料時發生錯誤。\n'
                '請關閉程式後重新開啟，並使用那份備份的主密碼登入。'
                + self._restore_backup_note(saved_as),
                parent=self.root)
            return True
        except Exception as exc:
            messagebox.showerror(
                '還原失敗',
                '寫入資料檔時發生錯誤，目前的資料沒有變更。\n原因：' + str(exc),
                parent=self.root)
            return False
        self.unsaved = False
        try:
            self.close_table_editors()
            self.refresh_all()
        except Exception as exc:
            log_exception(exc)
            messagebox.showerror(
                '還原已完成，但畫面更新失敗',
                '資料檔已經換成備份的內容，但是更新畫面時發生錯誤（' + type(exc).__name__ + '）。\n'
                '請關閉程式後重新開啟，並使用那份備份的主密碼登入。'
                + self._restore_backup_note(saved_as),
                parent=self.root)
            return True
        messagebox.showinfo(
            '還原完成',
            '資料已還原，之後請使用備份的主密碼登入。' + self._restore_backup_note(saved_as)
            + self._restore_daily_note(self.vault.backup_error, saved_as)
            + self._restore_picture_note(ticket),
            parent=self.root)
        return True

    def _restore_picture_note(self, ticket):
        """組出還原後圖片的提醒（v2.9）：壓縮檔裡壞掉的圖片，以及資料用到、這台電腦卻沒有的圖片。都沒問題時回傳空字串。"""
        lines = []
        if ticket.pictures_damaged:
            lines.append('備份壓縮檔裡有 ' + str(ticket.pictures_damaged) + ' 張圖片已經損毀，沒有放回來。')
        missing = [name for name in picture_names_in(self.data) if not image_file_path(name).exists()]
        if missing:
            lines.append('有 ' + str(len(missing)) + ' 張圖片在這台電腦找不到（備份裡沒有帶圖片，或圖片不在 data\\images），'
                         '畫面上那些位置會顯示「圖片遺失」。要看得到，請改用含圖片的備份壓縮檔（.zip）還原。')
        if not lines:
            return ''
        return '\n\n注意：' + '\n'.join(lines)

    @staticmethod
    def _restore_backup_note(saved_as):
        """組出「還原前的資料另存在哪裡」的說明文字；沒有另存時回傳空字串。"""
        if not saved_as:
            return ''
        return '\n\n還原前的資料已另存為：\n' + str(saved_as) + '\n（要用還原前的主密碼才能開啟）'

    @staticmethod
    def _restore_daily_note(backup_error, saved_as=None):
        """組出「還原時今天的每日備份沒做成」的提醒文字；每日備份正常（或今天已經有了）時回傳空字串。

        backup_error 是 Vault.install_backup 記下的失敗原因（沒有失敗時是 None）；
        saved_as 是還原前那份操作前備份的路徑，有的話順便提醒它只會保留一陣子。
        """
        if backup_error is None:
            return ''
        text = ('\n\n注意：今天的每日備份沒有做成（原因：' + str(backup_error) + '），'
                '還原前的資料不在每日備份裡。')
        if saved_as:
            text += ('\n上面那份操作前備份（pre_ 開頭）只保留最近 ' + str(Vault.PRE_KEEP)
                     + ' 份，需要留著的話請另外複製到別的地方。')
        return text

    def on_close(self):
        """關閉主視窗：先關閉表格編輯器（提交輸入中的儲存格）；資料還沒寫進磁碟時再存一次並確認。"""
        self.close_table_editors()
        if self.unsaved and not self.save():
            if not messagebox.askyesno(
                    '尚未儲存',
                    '最近的修改還沒有寫入資料檔。\n現在結束會失去這些修改，確定要結束嗎？',
                    default='no', parent=self.root):
                return
        # v3.1：關閉前，剪貼簿裡如果還是剛才複製的密碼或 OTP 驗證碼就清掉；取消還沒執行的計時工作。
        self.clear_copied_secret()
        self.cancel_timers()
        self.root.destroy()


def main():
    """程式進入點：檢查資料夾 → 防止重複開啟 → 接手錯誤回報 → 建立主視窗並開始執行。"""
    root = tk.Tk()
    try:
        ensure_data_dir()
    except OSError as exc:
        # 可攜版不偷偷改寫到別處：資料夾不能寫入就明確告知並結束。
        messagebox.showerror(
            '無法寫入資料夾',
            '可攜版需要把資料存放在程式旁邊的資料夾：\n' + str(ROOT) + '\n\n目前無法寫入（' + str(exc) + '）。\n'
            '請把整個資料夾放到可寫入的位置（例如隨身碟或桌面），不要放在 Program Files 或唯讀媒體。')
        root.destroy()
        sys.exit(1)
    lock = acquire_instance_lock(root)
    reporter = install_error_reporting(root)
    try:
        app = App(root)
        if app.ready:
            reporter.sensitive = app.sensitive_strings
            root.mainloop()
    except Exception as exc:
        log_exception(exc)
        messagebox.showerror('啟動失敗', type(exc).__name__ + '：' + str(exc))
    finally:
        if lock is not None:
            lock.release()


if __name__ == '__main__':
    main()
