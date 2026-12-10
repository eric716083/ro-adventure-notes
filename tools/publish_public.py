# -*- coding: utf-8 -*-
"""發布工具：把「可以公開的檔案」複製到公開版的工作目錄，並檢查裡面有沒有不該公開的東西。

用法：
    python tools\\publish_public.py copy <專案資料夾> <公開版的工作目錄> [--terms <清單檔>]
        先清掉目的地原有的檔案（.git 留著），複製公開範圍的檔案，再檢查目的地。
        有任何一項沒過就列出來並以 1 結束。這個工具不會 commit，也不會推送：那兩步要看過結果之後自己做。
    python tools\\publish_public.py check <資料夾或 zip>… [--terms <清單檔>]
        只檢查（可以一次給好幾個）。zip 會連裡面的 exe、_internal 與壓縮在 exe 裡的模組一起看。
    python tools\\publish_public.py history <git 工作目錄> [--terms <清單檔>]
        檢查 git 歷史：每一個 commit 的每一個檔案、每一則 commit 訊息與作者信箱。

檢查的內容（詳見各個 check_ 函式）：
- 「不可以出現的字串」：一行一個，寫在另一個清單檔裡（--terms；預設是 <專案資料夾>\\docs\\private_terms.txt）。
  那份清單本身就是私人資訊，所以不放在這個檔案裡，也不在公開範圍內。
  copy 一定要有這份清單；check 與 history 沒有清單時只做下面的通用檢查，並在結果裡說明。
- 通用檢查：含使用者名稱的 Windows 路徑、指定網段的 IP、像 token 或私鑰的字串、
  不在允許名單裡的信箱、像 OTP 金鑰的字串、不該出現的檔案（data、.roenc、settings.json、error.log、.lock、
  docs 裡的 .md、zip、.venv、__pycache__）。

清單檔的格式：UTF-8，一行一個字串；# 開頭是註解；
行首寫 text: 的字串只在「我們自己寫的文字檔」裡找（英文還會要求前後不是英文字母或數字），
適合很短、在別人的程式庫裡常見的字（例如一個中文字、三個字母的縮寫）。
"""
import ast
import base64
import io
import re
import shutil
import subprocess
import sys
import zipfile
import zlib
from pathlib import Path

# ---------------------------------------------------------------------------
# 公開的檔案範圍
# ---------------------------------------------------------------------------
# 專案根目錄一定要有、而且要公開的檔案。
ROOT_FILES = ('.gitattributes', '.gitignore', 'LICENSE', 'README.md', 'requirements-qr.txt',
              '使用說明.txt', '更新說明.txt', '第三方授權.txt', '開發說明.md')
# 整個資料夾裡符合樣式的檔案（只看那一層，不往下找）。
FOLDER_PATTERNS = (
    ('', '*.py'),
    ('tests', '*.py'),
    ('tools', '*.py'),
    ('tools/third_party', '*'),
    ('docs/screenshots', '*.png'),
    ('docs/readme', '*.png'),
)
# v2.4 的原始碼與說明（測試與跨版本檢查會讀）。同一個資料夾裡的 README.md 與 build.py 是當時的開發筆記與建置腳本，
# 裡面有開發時的本機路徑，不公開。
V24_FILES = ('releases/v2.4-portable/ro_notes_v2.4_portable.py', 'releases/v2.4-portable/使用說明.txt')
MAIN_SOURCE = 'ro_notes.py'
DEFAULT_TERMS = 'docs/private_terms.txt'
# 目的地裡有這些資料夾就不清（裡面可能是真的資料或開發環境）。
KEEP_OUT = ('.venv', 'data', 'dist', 'build')

# ---------------------------------------------------------------------------
# 檢查規則
# ---------------------------------------------------------------------------
# 當成文字檔檢查的副檔名與檔名；其他的當成二進位檔（只找字串，不做信箱與 OTP 的檢查）。
TEXT_SUFFIXES = ('.py', '.txt', '.md', '.rst', '.json', '.toml', '.cfg', '.ini', '.bat', '.ps1', '.csv', '.yml', '.yaml')
TEXT_NAMES = ('LICENSE', '.gitignore', '.gitattributes')
# 別人的授權條款原文：裡面本來就有原作者的信箱，所以不做信箱與 OTP 的檢查（其他檢查照做）。
THIRD_PARTY_TEXT = ('第三方授權.txt',)
THIRD_PARTY_FOLDERS = ('tools/third_party/',)
# 允許出現的信箱（小寫）：GitHub 的 noreply、提交訊息裡的共同作者、測試用的假信箱。
ALLOWED_EMAIL_SUFFIXES = ('@users.noreply.github.com',)
ALLOWED_EMAILS = ('noreply@' + 'anthropic.com', 'alice@' + 'google.com')
# 別人的建置機器留在函式庫裡的路徑（不是這台電腦的），以及 Windows 內建的資料夾名稱。
# 「barney」是 Python 標準函式庫 ntpath 模組說明裡的範例路徑。
ALLOWED_PATH_USERS = ('runneradmin', 'public', 'default', 'all users', 'appveyor', 'vssadministrator', 'buildbot',
                      'runner', 'user', 'username', '<user>', '%username%', 'barney')
# 同一個檔案裡最多列出幾個不同的使用者名稱（再多就不列了，反正已經沒過）。
MAX_PATH_USERS = 5
# 像 OTP 金鑰的字串裡，允許的公開範例：RFC 6238 的測試金鑰（由「1234567890」重複組成）、常見的公開範例、Base32 字母表。
PUBLIC_OTP_EXAMPLE = 'JBSWY3DP' + 'EHPK3PXP'
BASE32_ALPHABET = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ' + '234567'
# 全部大寫、長度剛好像金鑰、但其實是一般名稱的字。
NOT_SECRETS = ('PYTHONIOENCODING',)
# 檔案名稱的規則：這些不可以出現在公開的資料夾或交付的 zip 裡。
FORBIDDEN_SUFFIXES = ('.roenc',)
FORBIDDEN_NAMES = ('settings.json', 'error.log', '.lock')
MAX_EXCERPT = 90


class Finding:
    """一筆檢查結果：在哪裡（where）、違反哪一條（rule）、看到的片段（excerpt）。"""

    def __init__(self, where, rule, excerpt=''):
        """記下位置、規則與片段（片段太長時截短，換行換成空白）。"""
        self.where = str(where)
        self.rule = str(rule)
        text = str(excerpt).replace('\r', ' ').replace('\n', ' ')
        self.excerpt = text if len(text) <= MAX_EXCERPT else text[:MAX_EXCERPT] + '…'

    def __repr__(self):
        """除錯時顯示的文字。"""
        return 'Finding(' + self.where + ' | ' + self.rule + ' | ' + self.excerpt + ')'

    def line(self):
        """排成一行給人看。"""
        return self.where + '：' + self.rule + (('｜' + self.excerpt) if self.excerpt else '')


class Terms:
    """「不可以出現的字串」清單：everywhere 是所有檔案都要找的，text_only 只在我們自己的文字檔裡找。"""

    def __init__(self, everywhere=(), text_only=(), source=''):
        """建立清單；source 是清單檔的路徑（只用來在結果裡說明）。"""
        self.everywhere = tuple(everywhere)
        self.text_only = tuple(text_only)
        self.source = str(source)

    def __len__(self):
        """清單裡一共有幾個字串。"""
        return len(self.everywhere) + len(self.text_only)


def load_terms(path):
    """讀清單檔，回傳 Terms；檔案不存在時回傳 None。格式見這個檔案開頭的說明。"""
    path = Path(path)
    if not path.is_file():
        return None
    everywhere, text_only = [], []
    for raw in path.read_text(encoding='utf-8-sig').splitlines():
        line = raw.strip()
        if not line or line.startswith('#'):
            continue
        if line.lower().startswith('text:'):
            word = line[5:].strip()
            if word:
                text_only.append(word)
        else:
            everywhere.append(line)
    return Terms(everywhere, text_only, path)


def read_version_tag(project):
    """從專案的 ro_notes.py 讀出版本代號（例如「v3.2」）；讀不出來時丟 ValueError。"""
    tree = ast.parse((Path(project) / MAIN_SOURCE).read_text(encoding='utf-8'))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'VERSION' for t in node.targets):
            if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str) and node.value.value.split():
                return node.value.value.split()[0]
    raise ValueError('在 ' + MAIN_SOURCE + ' 裡找不到 VERSION。')


def public_files(project):
    """回傳專案裡要公開的檔案（相對路徑，用 / 分隔，排序過）。少了必要的檔案時丟 FileNotFoundError。

    公開範圍是「列出來的才放」：沒有列在 ROOT_FILES、FOLDER_PATTERNS、V24_FILES 的檔案一律不複製
    （所以 docs 裡的 .md、data、.venv、dist、releases 裡的 zip 都不會被帶出去）。
    """
    project = Path(project)
    names = set(ROOT_FILES) | set(V24_FILES)
    names.add(read_version_tag(project) + '更新說明.txt')
    missing = sorted(name for name in names if not (project / name).is_file())
    if missing:
        raise FileNotFoundError('要公開的檔案不存在：' + '、'.join(missing))
    for folder, pattern in FOLDER_PATTERNS:
        base = project / folder if folder else project
        if not base.is_dir():
            continue
        for path in base.glob(pattern):
            if path.is_file():
                names.add(path.relative_to(project).as_posix())
    return sorted(names)


def check_destination(project, target):
    """確認目的地可以清空再複製；不可以時回傳原因（文字），可以時回傳 None。

    擋下這些情況：目的地就是專案本身、兩者互相包含、目的地裡有 .venv／data／dist／build、
    或目的地不是空的卻也不是 git 的工作目錄（多半是給錯資料夾）。
    """
    project = Path(project).resolve()
    target = Path(target).resolve()
    if target == project or project in target.parents or target in project.parents:
        return '目的地不可以是專案資料夾本身，也不可以互相包含：' + str(target)
    if not target.exists():
        return None
    if not target.is_dir():
        return '目的地不是資料夾：' + str(target)
    for name in KEEP_OUT:
        if (target / name).exists():
            return '目的地裡有 ' + name + '，為了安全不清空這個資料夾：' + str(target)
    entries = [item.name for item in target.iterdir()]
    if entries and '.git' not in entries:
        return '目的地不是空的，也不是 git 的工作目錄（沒有 .git）：' + str(target)
    return None


def clear_destination(target):
    """清掉目的地裡的所有檔案與資料夾，只留下 .git；回傳清掉了幾個項目（最上層）。"""
    target = Path(target)
    removed = 0
    if not target.is_dir():
        return removed
    for item in target.iterdir():
        if item.name == '.git':
            continue
        if item.is_dir() and not item.is_symlink():
            shutil.rmtree(item)
        else:
            item.unlink()
        removed += 1
    return removed


def copy_public(project, target):
    """把公開範圍的檔案從專案複製到目的地（先清掉目的地原有的檔案，.git 留著），回傳複製了哪些相對路徑。

    目的地不安全時丟 ValueError（見 check_destination）；專案少了必要的檔案時丟 FileNotFoundError。
    """
    project = Path(project)
    target = Path(target)
    problem = check_destination(project, target)
    if problem:
        raise ValueError(problem)
    names = public_files(project)
    target.mkdir(parents=True, exist_ok=True)
    clear_destination(target)
    for name in names:
        destination = target / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(project / name, destination)
    return names


# ---------------------------------------------------------------------------
# 私人資訊檢查
# ---------------------------------------------------------------------------
EMAIL = re.compile(r'[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}')
BASE32_RUN = re.compile(r'(?<![A-Za-z0-9])[A-Z2-7]{16,}(?![A-Za-z0-9])')
# 含使用者名稱的 Windows 路徑（磁碟代號後面接 Users 資料夾與名稱；正斜線的寫法也算）。
USER_PATH = re.compile(rb'[A-Za-z]:[\\/]{1,2}Users[\\/]{1,2}([^\\/\x00-\x1f"\'<>|:*?]{1,40})', re.IGNORECASE)
# 內部網段的 IP 位址（兩種開頭）。樣式寫成兩段相接，這個檔案自己才不會被當成違規。
PRIVATE_IP = re.compile(rb'(?<![0-9.])(?:100\.' + rb'100|192\.' + rb'168)\.[0-9]{1,3}\.[0-9]{1,3}(?![0-9])')
# 標準函式庫裡本來就有的網段寫法（ipaddress 模組），不是誰的位址。
ALLOWED_IPS = (b'192.' + b'168.0.0', b'192.' + b'168.1.1', b'192.' + b'168.0.1')
# 像 token 或私鑰的字串（樣式拆開寫，理由同上）。
TOKEN_PATTERNS = (
    ('GitHub token', re.compile(rb'gh' + rb'[pousr]_[A-Za-z0-9]{30,}')),
    ('GitHub token', re.compile(rb'github' + rb'_pat_[A-Za-z0-9_]{30,}')),
    ('API 金鑰', re.compile(rb'(?<![A-Za-z0-9])s' + rb'k-[A-Za-z0-9_\-]{32,}')),
    ('AWS 金鑰', re.compile(rb'(?<![A-Z0-9])AK' + rb'IA[0-9A-Z]{16}(?![A-Z0-9])')),
    ('私鑰', re.compile(rb'-----BEGIN [A-Z ]*PRIVATE ' + rb'KEY-----[\s\\rn]*[A-Za-z0-9+/=\s\\]{200,}')),
)


def is_text_name(name):
    """照檔名判斷是不是文字檔（要做信箱、OTP 這些只對文字有意義的檢查）。"""
    base = name.replace('\\', '/').rsplit('/', 1)[-1]
    return base in TEXT_NAMES or base.lower().endswith(TEXT_SUFFIXES)


def is_third_party_text(name):
    """判斷是不是別人的授權條款原文（裡面有原作者的信箱是正常的）。"""
    normal = name.replace('\\', '/')
    return normal.rsplit('/', 1)[-1] in THIRD_PARTY_TEXT or any(folder in normal for folder in THIRD_PARTY_FOLDERS)


def allowed_base32():
    """回傳允許出現的「像 OTP 金鑰」的公開範例（RFC 6238 的三把測試金鑰與常見的範例）。"""
    keys = {PUBLIC_OTP_EXAMPLE, BASE32_ALPHABET}
    for length in (20, 32, 64):
        seed = (b'1234567890' * 7)[:length]
        keys.add(base64.b32encode(seed).decode('ascii').rstrip('='))
    return keys


def is_public_otp_example(candidate):
    """判斷一段像金鑰的字串是不是公開的範例（或拿公開範例加減幾個字做成的測試資料）、或其實是一般的名稱。"""
    if candidate in NOT_SECRETS:
        return True
    repeated = base64.b32encode(b'1234567890' * 20).decode('ascii').rstrip('=')
    if candidate in repeated:
        return True
    return any(candidate.startswith(key) or key.startswith(candidate) for key in allowed_base32())


def excerpt_around(data, start, end, margin=24):
    """取出 data 裡 start～end 前後的一小段，轉成看得懂的文字（看不懂的位元組換成「·」）。"""
    piece = data[max(0, start - margin):min(len(data), end + margin)]
    text = piece.decode('utf-8', errors='replace')
    return ''.join(char if char.isprintable() and char != '\ufffd' else '·' for char in text)


def find_terms(data, terms, text_mode):
    """在一段位元組裡找清單上的字串，回傳 [(字串, 片段)]。

    每個字串都用 UTF-8 與 UTF-16（Windows 的 exe 常用）兩種寫法找，英文不分大小寫。
    text_mode 為 True 時（我們自己的文字檔）才找 text: 的字串，而且英文的前後不可以是英文字母或數字。
    """
    found = []
    if terms is None:
        return found
    lowered = data.lower()
    for term in terms.everywhere:
        needle = term.lower()
        for encoded in (needle.encode('utf-8'), needle.encode('utf-16-le')):
            position = lowered.find(encoded)
            if position >= 0:
                found.append((term, excerpt_around(data, position, position + len(encoded))))
                break
    if text_mode:
        text = data.decode('utf-8', errors='replace')
        for term in terms.text_only:
            if term.isascii():
                match = re.search(r'(?<![A-Za-z0-9])' + re.escape(term) + r'(?![A-Za-z0-9])', text, re.IGNORECASE)
            else:
                match = re.search(re.escape(term), text)
            if match:
                found.append((term, text[max(0, match.start() - 20):match.end() + 20]))
    return found


def user_paths(where, data, rule, seen):
    """在一段位元組裡找含使用者名稱的 Windows 路徑，回傳 Finding 的清單（每個不同的名稱列一次）。

    seen 是這個檔案已經列過的名稱（會被更新）；允許名單裡的名稱不算；最多列 MAX_PATH_USERS 個。
    """
    found = []
    for match in USER_PATH.finditer(data):
        user = match.group(1).decode('utf-8', errors='replace').strip().lower()
        if user in ALLOWED_PATH_USERS or user in seen or len(seen) >= MAX_PATH_USERS:
            continue
        seen.add(user)
        found.append(Finding(where, rule, excerpt_around(data, match.start(), match.end())))
    return found


def check_bytes(where, data, terms, text_mode, third_party):
    """檢查一個檔案的內容，回傳 Finding 的清單。

    where 是給人看的位置；text_mode 表示它是我們自己的文字檔；third_party 表示是別人的東西
    （授權條款原文、函式庫、exe），這時不做信箱與 OTP 的檢查，因為裡面本來就有原作者的信箱與各種編碼表。
    """
    findings = []
    for term, piece in find_terms(data, terms, text_mode and not third_party):
        findings.append(Finding(where, '出現清單上的字串「' + term + '」', piece))
    seen_users = set()
    for item in user_paths(where, data, '含使用者名稱的路徑', seen_users):
        findings.append(item)
    # 二進位檔另外當成 UTF-16 讀一次（Windows 的 exe 常這樣存字串）；從第 0 與第 1 個位元組各對齊一次。
    for offset in ((0, 1) if not text_mode else ()):
        utf16 = data[offset:].decode('utf-16-le', errors='ignore').encode('utf-8', errors='ignore')
        for item in user_paths(where, utf16, '含使用者名稱的路徑（UTF-16）', seen_users):
            findings.append(item)
    for match in PRIVATE_IP.finditer(data):
        if match.group(0) not in ALLOWED_IPS:
            findings.append(Finding(where, '內部網段的 IP 位址', excerpt_around(data, match.start(), match.end())))
            break
    for label, pattern in TOKEN_PATTERNS:
        match = pattern.search(data)
        if match:
            findings.append(Finding(where, '像' + label + '的字串', excerpt_around(data, match.start(), match.start() + 12, 8)))
    if text_mode and not third_party:
        text = data.decode('utf-8', errors='replace')
        for match in EMAIL.finditer(text):
            address = match.group(0).lower()
            if address in ALLOWED_EMAILS or address.endswith(ALLOWED_EMAIL_SUFFIXES):
                continue
            findings.append(Finding(where, '不在允許名單裡的信箱', match.group(0)))
        for match in BASE32_RUN.finditer(text):
            if not is_public_otp_example(match.group(0)):
                findings.append(Finding(where, '像 OTP 金鑰的字串', match.group(0)))
    return findings


def check_name(where, name, in_zip=False):
    """檢查一個檔案的名稱與位置（相對路徑，用 / 分隔），回傳 Finding 的清單。

    in_zip 為 True 時是交付用的 zip：第一層是可攜資料夾，它底下不可以有 data；
    否則是要公開的資料夾：另外不可以有 docs 裡的 .md、zip、.venv、__pycache__。
    """
    findings = []
    normal = name.replace('\\', '/').strip('/')
    parts = normal.split('/')
    base = parts[-1]
    low = base.lower()
    if low.endswith(FORBIDDEN_SUFFIXES):
        findings.append(Finding(where, '不可以有資料檔（.roenc）', normal))
    if low in FORBIDDEN_NAMES and '_internal' not in parts:
        findings.append(Finding(where, '不可以有設定檔、錯誤記錄或鎖定檔', normal))
    if in_zip:
        if len(parts) >= 2 and parts[1].lower() == 'data':
            findings.append(Finding(where, 'zip 裡不可以有 data 資料夾', normal))
    else:
        if parts[0].lower() == 'data':
            findings.append(Finding(where, '不可以有 data 資料夾', normal))
        if parts[0].lower() == 'docs' and low.endswith('.md'):
            findings.append(Finding(where, '開發文件（docs 裡的 .md）不公開', normal))
        if low.endswith('.zip'):
            findings.append(Finding(where, '各版的 zip 不進原始碼庫（放在 Releases）', normal))
        if any(part in ('.venv', '__pycache__', 'dist', 'build') for part in parts[:-1]) or low.endswith('.pyc'):
            findings.append(Finding(where, '不可以有執行環境或建置產出', normal))
    return findings


def carved_streams(data, minimum=32):
    """從一段位元組（例如 exe）裡找出用 zlib 壓縮的區塊並解開，逐一回傳 (位置, 解開後的位元組)。

    PyInstaller 把模組一個一個用 zlib 壓縮放在 exe 裡；不必懂它的格式，直接找 zlib 的開頭試著解開。
    解不開的位置略過；解開後太短的（minimum 以下）也略過。
    """
    position = 0
    size = len(data)
    while True:
        position = data.find(b'\x78', position)
        if position < 0 or position + 2 > size:
            return
        header = data[position:position + 2]
        if (header[0] * 256 + header[1]) % 31 != 0:
            position += 1
            continue
        unpacker = zlib.decompressobj()
        try:
            plain = unpacker.decompress(data[position:])
        except zlib.error:
            position += 1
            continue
        if not unpacker.eof:
            position += 1
            continue
        used = size - position - len(unpacker.unused_data)
        if len(plain) >= minimum:
            yield position, plain
        position += max(used, 1)


def check_member(where, name, data, terms, depth=0):
    """檢查 zip 裡的一個檔案（data 是它的內容），回傳 Finding 的清單。

    文字檔照文字檢查；exe 另外把壓縮在裡面的模組解開來看；zip（例如 base_library.zip）再往裡面看一層。
    """
    low = name.lower()
    third_party = '/_internal/' in ('/' + low) or low.endswith(('.exe', '.dll', '.pyd')) or is_third_party_text(name)
    findings = check_bytes(where, data, terms, is_text_name(name), third_party)
    if low.endswith('.exe'):
        for position, plain in carved_streams(data):
            for item in check_bytes(where + '（壓縮在 exe 裡，位置 ' + str(position) + '）', plain, terms, False, True):
                findings.append(item)
    elif data[:4] == b'PK\x03\x04' and depth < 2:
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as inner:
                for info in inner.infolist():
                    if not info.is_dir():
                        findings.extend(check_member(where + '!' + info.filename, name + '/' + info.filename,
                                                     inner.read(info), terms, depth + 1))
        except zipfile.BadZipFile:
            pass
    return findings


def check_zip(path, terms):
    """檢查一個交付用的 zip：每個檔案的名稱與內容（含 exe 裡壓縮的模組）。回傳 (Finding 清單, 檢查了幾個檔案)。"""
    path = Path(path)
    findings = []
    count = 0
    with zipfile.ZipFile(path) as archive:
        for info in archive.infolist():
            if info.is_dir():
                continue
            count += 1
            where = path.name + '!' + info.filename
            findings.extend(check_name(where, info.filename, in_zip=True))
            findings.extend(check_member(where, info.filename, archive.read(info), terms))
    return findings, count


def check_tree(folder, terms):
    """檢查一個要公開的資料夾（不看 .git）：每個檔案的名稱與內容。回傳 (Finding 清單, 檢查了幾個檔案)。"""
    folder = Path(folder)
    findings = []
    count = 0
    for path in sorted(folder.rglob('*')):
        relative = path.relative_to(folder).as_posix()
        if relative == '.git' or relative.startswith('.git/') or not path.is_file():
            continue
        count += 1
        findings.extend(check_name(relative, relative))
        findings.extend(check_bytes(relative, path.read_bytes(), terms, is_text_name(relative), is_third_party_text(relative)))
    return findings, count


def find_git():
    """找 git 的執行檔（PATH 裡的，或 Windows 上常見的安裝位置）；找不到回傳 None。"""
    found = shutil.which('git')
    if found:
        return found
    for candidate in (r'C:\Program Files\Git\cmd\git.exe', r'C:\Program Files\Git\bin\git.exe'):
        if Path(candidate).is_file():
            return candidate
    return None


def git_output(repo, *args):
    """在 repo 執行一個 git 指令，回傳標準輸出的位元組；失敗時丟 RuntimeError。"""
    git = find_git()
    if git is None:
        raise RuntimeError('找不到 git。')
    done = subprocess.run([git, '-C', str(repo)] + list(args), capture_output=True)
    if done.returncode != 0:
        raise RuntimeError('git ' + ' '.join(args) + ' 失敗：' + done.stderr.decode('utf-8', errors='replace')[:300])
    return done.stdout


def check_history(repo, terms):
    """檢查 git 歷史：所有 commit 的所有檔案（每個內容只看一次）、commit 訊息與作者／提交者。

    回傳 (Finding 清單, 檢查了幾個 commit, 檢查了幾個不同的檔案內容)。
    """
    findings = []
    commits = git_output(repo, 'rev-list', '--all').decode('ascii').split()
    seen = {}
    for commit in commits:
        short = commit[:7]
        meta = git_output(repo, 'show', '-s', '--format=%an%n%ae%n%cn%n%ce%n%B', commit)
        findings.extend(check_bytes('commit ' + short + ' 的訊息與作者', meta, terms, True, False))
        listing = git_output(repo, 'ls-tree', '-r', '-z', commit).decode('utf-8', errors='replace')
        for row in listing.split('\0'):
            if not row.strip():
                continue
            info, name = row.split('\t', 1)
            blob = info.split()[2]
            findings.extend(check_name('commit ' + short + '：' + name, name))
            if (blob, name) in seen:
                continue
            seen[(blob, name)] = True
            data = git_output(repo, 'cat-file', 'blob', blob)
            findings.extend(check_bytes('commit ' + short + '：' + name, data, terms, is_text_name(name),
                                        is_third_party_text(name)))
    return findings, len(commits), len(seen)


def report(findings, checked, terms):
    """把檢查結果印出來，回傳結束代碼（0 全部通過，1 有沒過的）。"""
    if terms is None:
        print('注意：沒有「不可以出現的字串」清單，只做了通用檢查。')
    else:
        print('清單上的字串：' + str(len(terms)) + ' 個。')
    print('檢查了 ' + checked + '。')
    if not findings:
        print('私人資訊檢查：通過。')
        return 0
    print('私人資訊檢查：沒過，共 ' + str(len(findings)) + ' 筆：')
    for item in findings:
        print('  - ' + item.line())
    return 1


def main(argv):
    """照參數執行 copy、check 或 history，回傳結束代碼（0 通過，1 檢查沒過，2 用法或環境有問題）。"""
    args = list(argv)
    terms_path = None
    if '--terms' in args:
        position = args.index('--terms')
        if position + 1 >= len(args):
            print('--terms 後面要接清單檔的路徑。')
            return 2
        terms_path = Path(args[position + 1])
        del args[position:position + 2]
    if len(args) < 2:
        print(__doc__)
        return 2
    command, rest = args[0], args[1:]
    if command == 'copy' and len(rest) == 2:
        project, target = Path(rest[0]), Path(rest[1])
        terms = load_terms(terms_path or project / DEFAULT_TERMS)
        if terms is None:
            print('找不到「不可以出現的字串」清單：' + str(terms_path or project / DEFAULT_TERMS) + '\n沒有清單就不複製。')
            return 2
        try:
            names = copy_public(project, target)
        except (ValueError, FileNotFoundError) as exc:
            print(str(exc))
            return 2
        print('複製了 ' + str(len(names)) + ' 個檔案到 ' + str(target))
        findings, count = check_tree(target, terms)
        code = report(findings, str(count) + ' 個檔案', terms)
        if code:
            print('有沒過的項目：請不要 commit，先把來源修好再重新複製。')
        else:
            print('接下來請自己看過差異，再 commit 與推送（這個工具不會做這兩步）。')
        return code
    if command == 'check':
        terms = load_terms(terms_path) if terms_path else load_terms(Path(__file__).resolve().parent.parent / DEFAULT_TERMS)
        findings, parts = [], []
        for item in rest:
            path = Path(item)
            if path.is_dir():
                found, count = check_tree(path, terms)
                parts.append(path.name + ' ' + str(count) + ' 個檔案')
            elif path.is_file() and zipfile.is_zipfile(path):
                found, count = check_zip(path, terms)
                parts.append(path.name + ' ' + str(count) + ' 個檔案')
            else:
                print('不是資料夾也不是 zip：' + item)
                return 2
            findings.extend(found)
        return report(findings, '、'.join(parts), terms)
    if command == 'history' and len(rest) == 1:
        terms = load_terms(terms_path) if terms_path else load_terms(Path(__file__).resolve().parent.parent / DEFAULT_TERMS)
        try:
            findings, commits, blobs = check_history(rest[0], terms)
        except RuntimeError as exc:
            print(str(exc))
            return 2
        return report(findings, str(commits) + ' 個 commit、' + str(blobs) + ' 個不同的檔案內容', terms)
    print(__doc__)
    return 2


if __name__ == '__main__':
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
    sys.exit(main(sys.argv[1:]))
