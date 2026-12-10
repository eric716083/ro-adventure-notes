# -*- coding: utf-8 -*-
"""獨立的跨版本檢查（v3.2；資料格式的大改是 v2.9 的圖片搬家，v3.0 多了兩個鍵，v3.1 帳號多一個 otp_secret，v3.2 沒有改資料格式）：全部在暫存資料夾進行，不碰任何人的 data。

用法：python xver_check.py <專案資料夾>

舊版的程式碼從 releases\\<版本>-portable\\ 裡的 ZIP 取出（v2.8、v2.9、v3.0、v3.1；v2.4 的原始碼直接放在 releases\\v2.4-portable\\）。
ZIP 的檔名不限（各版交付時的中文檔名，或從 GitHub Releases 下載的英文檔名都可以），每個資料夾裡要剛好有一個 ZIP。

檢查的事（v2.9 改了資料格式：圖片搬出資料檔，所以「舊版讀得回去」只剩一部分成立）：

1. v2.4 的程式碼建立資料檔（筆記裡有一張原始大小的 PNG）→ v3.2 開啟並自動轉換：
   升級前的完整備份存在、和原檔一模一樣、v2.4 打得開而且圖片看得到；轉換後的圖片檔和原圖一個位元組都不差。
2. v2.4 開啟 v3.2 轉換後的資料檔：打得開、文字都在，但圖片看不到（v2.4 會顯示「[圖片無法讀取]」）。
3. v2.8 的程式碼（從 releases\\v2.8-portable 的 ZIP 取出，另開一個 Python 程序執行）建立有角色照片與筆記圖片的資料檔
   → v3.2 開啟並轉換 → 照片與圖片都在；升級前備份用 v2.8 打得開、照片解得開。
4. v2.8 開啟 v3.2 的資料檔：打得開；用 v2.8 修改角色後存檔，v3.2 再開時照片的鍵還在（合併更新保留不認得的鍵）。
5. v2.8 開啟含「小標題」的筆記：顯示成一般文字，存檔後小標題樣式消失（文字保留）。
6. v3.2 的「備份資料」（.zip）在全新的資料夾（模擬別台電腦）還原：圖片跟著回來。
7. 每日備份是「修改之前」的內容；錯誤記錄不含密碼。
8. v3.0 新增的「分類順序」（category_order）與「欄寬」（column_widths）：v2.9 與 v2.4 開啟、修改、存檔之後
   這兩個鍵還在（舊版不認得，原樣保留），v3.0 再開時照樣使用。
9. v3.1 新增的 OTP 金鑰（帳號上的 otp_secret）：v3.1、v3.0、v2.9、v2.8 開啟、修改帳號、存檔之後金鑰還在，v3.2 再開算得出驗證碼。
   v2.4 改別的資料後存檔，金鑰還在；但是用 v2.4「修改帳號」會把整筆帳號換掉，那個帳號的金鑰會不見（已知限制）。
"""
import sys, io, copy, json, tempfile, importlib.util, secrets, shutil, base64, hashlib, os, subprocess, zipfile
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
PROJECT = Path(sys.argv[1])
sys.path.insert(0, str(PROJECT))
import ro_notes as cur
import images
from PIL import Image, ImageDraw

spec = importlib.util.spec_from_file_location(
    'ro24', PROJECT / 'releases' / 'v2.4-portable' / 'ro_notes_v2.4_portable.py')
v24 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v24)

tmp = Path(tempfile.mkdtemp(prefix='xver_'))
PW = secrets.token_urlsafe(12)   # 測試用主密碼，只存在這次執行的記憶體裡（傳給子程序用環境變數，不印出來）
GAME_PW = 'GamePw-9z-' + secrets.token_hex(3)
LOGIN = 'user_login_' + secrets.token_hex(3)
results = []


def check(name, ok, extra=''):
    """記錄一項檢查的結果並印出來。"""
    results.append(bool(ok))
    print(('PASS' if ok else 'FAIL'), name, extra)


def release_zip(tag):
    """回傳 releases\\<版本>-portable\\ 裡的那一個 ZIP（檔名不限）；沒有或不只一個時說明該怎麼辦並結束。"""
    folder = PROJECT / 'releases' / (tag + '-portable')
    found = sorted(folder.glob('*.zip'))
    if len(found) != 1:
        print('需要 ' + tag + ' 的 ZIP：' + str(folder) + ' 裡要剛好有一個 .zip（現在有 ' + str(len(found)) + ' 個）。'
              '請從 Releases 下載那一版的 ZIP 放進去。')
        sys.exit(2)
    return found[0]


def extract_sources(tag, folder):
    """把某一版 ZIP 裡的 .py 原始碼取出來放到 folder（只取檔名，不管它在 ZIP 裡的資料夾），回傳 folder。"""
    folder.mkdir()
    with zipfile.ZipFile(release_zip(tag)) as archive:
        for info in archive.infolist():
            if info.filename.endswith('.py'):
                (folder / Path(info.filename).name).write_bytes(archive.read(info))
    return folder


def point(module, folder):
    """把某一版程式的資料夾指到 folder（data 的位置）。"""
    module.ROOT = folder
    module.VAULT = folder / 'vault.roenc'
    module.AUTO_BACKUPS = folder / 'auto_backups'


def screenshot(width, height, seed):
    """畫一張像攻略截圖的圖（有文字般的細線條，PNG 壓不太小）。"""
    img = Image.new('RGB', (width, height), (240, 236, 230))
    draw = ImageDraw.Draw(img)
    rng = __import__('random').Random(seed)
    for _ in range(1500):
        x, y = rng.randrange(width), rng.randrange(height)
        draw.rectangle([x, y, x + rng.randrange(2, 40), y + rng.randrange(2, 12)],
                       fill=(rng.randrange(256), rng.randrange(256), rng.randrange(256)))
    return img


def png_bytes(img):
    """把圖片存成 PNG（v2.4 的存法：RGB、PNG、optimize）並回傳位元組。"""
    buffer = io.BytesIO()
    img.save(buffer, format='PNG', optimize=True)
    return buffer.getvalue()


# ---------------------------------------------------------------------------
# 1～2. v2.4 → v3.2
# ---------------------------------------------------------------------------
d24 = tmp / 'from24' / 'data'
point(v24, d24)
point(cur, d24)
original_png = png_bytes(screenshot(2400, 1600, 1))
a = v24.Vault()
check('v2.4 建立新資料檔', a.open(PW) is True and v24.VAULT.exists())
a.data['accounts'].append({'name': '主帳', 'login': LOGIN, 'password': GAME_PW, 'memo': 'n', 'zzz_unknown': 7})
a.data['characters'].append({'name': '角色甲', 'account': '主帳', 'server': '查爾斯', 'job': '騎士',
                             'base': '99', 'memo': '', 'custom_key': 'keep-me'})
a.data['routes'].append({'pilot': '角色甲', 'destination': '吉芬', 'memo': '', 'map': 'gef_fild07'})
a.data['notes'].append({'title': '轉職任務', 'category': '一般', 'body': '第一步第二步',
                        'blocks': [{'type': 'text', 'text': '第一步', 'tags': ['heading']},
                                   {'type': 'image', 'data': base64.b64encode(original_png).decode('ascii')},
                                   {'type': 'text', 'text': '第二步', 'tags': []}]})
a.data['tables'].append({'name': '表一', 'category': '一般', 'columns': ['道具', '數量'], 'rows': [['紅藥', '10']]})
a.save()
raw24 = v24.VAULT.read_bytes()
shutil.rmtree(v24.AUTO_BACKUPS, ignore_errors=True)   # v2.4 存檔後才做快照；模擬「今天還沒存過檔」
check('密文不含明文密碼', GAME_PW.encode() not in raw24 and LOGIN.encode() not in raw24)

b = cur.Vault()
check('v3.2 用同一組主密碼開啟', b.open(PW) is True)
check('v3.2 開啟時還沒寫入（轉換由畫面啟動）', cur.VAULT.read_bytes() == raw24)
check('v3.2 看得出有 1 張舊格式圖片', cur.legacy_picture_count(b.data) == 1)
report = b.upgrade_pictures()
backup24 = report['backup']
check('轉換 1 張圖片', report['pictures'] == 1)
check('升級前備份與原檔一模一樣', backup24.read_bytes() == raw24, str(backup24.relative_to(tmp)))
check('升級前備份不在 auto_backups（不會被保留 N 份的規則刪掉）', cur.AUTO_BACKUPS not in backup24.parents)
block = b.data['notes'][0]['blocks'][1]
name = block.get('file', '')
check('筆記圖片改記檔名', sorted(block) == ['file', 'type'] and cur.is_image_name(name), name)
check('圖片檔和 v2.4 的原圖一個位元組都不差（沒有重新壓縮）',
      (cur.images_dir() / name).read_bytes() == original_png and name.endswith('.png'))
check('文字與樣式都在', b.data['notes'][0]['blocks'][0] == {'type': 'text', 'text': '第一步', 'tags': ['heading']}
      and b.data['notes'][0]['blocks'][2]['text'] == '第二步')
check('角色、帳號、航點原樣（含不認得的鍵）', b.data['characters'][0]['custom_key'] == 'keep-me'
      and b.data['accounts'][0]['zzz_unknown'] == 7 and b.data['routes'][0]['map'] == 'gef_fild07')
raw29 = cur.VAULT.read_bytes()
check('轉換後資料檔變小', len(raw29) < len(raw24), f'{len(raw24):,} → {len(raw29):,} 位元組')
daily = sorted(cur.AUTO_BACKUPS.glob('RO_????????.roenc'))
check('每日備份是轉換之前的內容', len(daily) == 1 and daily[0].read_bytes() == raw24)
check('v3.2 再開一次不需要轉換', cur.Vault().open(PW) and cur.legacy_picture_count(cur.Vault().data or {}) == 0)

# v2.4 開升級前備份（退路）
back = tmp / 'back24' / 'data'
back.mkdir(parents=True)
shutil.copy2(backup24, back / 'vault.roenc')
point(v24, back)
c = v24.Vault()
check('v2.4 打得開升級前備份', c.open(PW) is True)
blob = c.data['notes'][0]['blocks'][1].get('data', '')
check('v2.4 從升級前備份看得到圖片（照 v2.4 的載入步驟解得開）',
      Image.open(io.BytesIO(base64.b64decode(blob))).size == (2400, 1600))

# v2.4 開 v3.2 轉換後的資料檔
point(v24, d24)
e = v24.Vault()
check('v2.4 打得開 v3.2 轉換後的資料檔', e.open(PW) is True)
image_block = e.data['notes'][0]['blocks'][1]
try:
    base64.b64decode(image_block['data'])
    v24_sees_picture = True
except KeyError:
    v24_sees_picture = False
check('v2.4 看不到 v3.2 的圖片（載入時會變成「[圖片無法讀取]」）', not v24_sees_picture)
check('v2.4 看得到 v3.2 的文字', e.data['notes'][0]['blocks'][0]['text'] == '第一步'
      and e.data['characters'][0]['name'] == '角色甲')

# ---------------------------------------------------------------------------
# 3～5. v2.8 ↔ v3.2（v2.8 在另一個 Python 程序裡執行）
# ---------------------------------------------------------------------------
v28_dir = extract_sources('v2.8', tmp / 'v28_program')
CHILD = r'''
import sys, json, os, io, base64
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import ro_notes as v28, images
from PIL import Image
folder = Path(sys.argv[2]); mode = sys.argv[3]
v28.ROOT = folder; v28.VAULT = folder / 'vault.roenc'; v28.AUTO_BACKUPS = folder / 'auto_backups'
pw = os.environ['XVER_PW']
out = {}
vault = v28.Vault()
out['opened'] = bool(vault.open(pw))
if mode == 'create':
    character = {'name': '照片角色', 'job': '祭司', 'account': '', 'memo': ''}
    v28.apply_photo(character, Image.new('RGB', (1600, 900), (40, 120, 200)))
    vault.data['characters'].append(character)
    vault.data['notes'].append({'title': '圖文', 'category': '未分類', 'body': '前後',
        'blocks': [{'type': 'text', 'text': '前', 'tags': []},
                   {'type': 'image', 'data': images.prepare_note_image(Image.new('RGB', (2000, 1200), (200, 60, 90)))},
                   {'type': 'text', 'text': '後', 'tags': []}]})
    vault.save()
elif mode == 'inspect':
    character = vault.data['characters'][0]
    out['keys'] = sorted(character)
    photo = character.get('photo')
    out['photo_size'] = list(images.decode(photo).size) if photo else None
    v28.records.merge_record(character, {'memo': 'v2.8 改的'})
    vault.save()
elif mode == 'account':
    account = vault.data['accounts'][0]
    v28.records.merge_record(account, {'name': account['name'], 'login': account['login'],
                                       'password': 'changed-by-old-version', 'memo': 'old-account-edit'})
    vault.save()
    out['title'] = v28.VERSION
    out['keys'] = sorted(account)
elif mode == 'touch':
    table = vault.data['tables'][0]
    table['rows'][0][0] = 'old-edit'
    vault.data.setdefault('note_categories', []).append('old-category')
    vault.save()
    out['title'] = v28.VERSION
elif mode == 'subheading':
    import tkinter as tk
    root = tk.Tk(); root.withdraw()
    text = tk.Text(root)
    body = v28.NoteBody(text)
    body.load({'blocks': [{'type': 'text', 'text': '小標', 'tags': ['subheading']},
                          {'type': 'text', 'text': '內文', 'tags': []}]})
    out['blocks'] = body.blocks()
    root.destroy()
print(json.dumps(out))
'''
child_file = tmp / 'v28_child.py'
child_file.write_text(CHILD, encoding='utf-8')


def run_v28(folder, mode, program=None):
    """在另一個 Python 程序裡用舊版（預設 v2.8）的程式碼操作 folder 裡的資料檔，回傳它印出的 JSON。"""
    env = dict(os.environ, XVER_PW=PW, PYTHONIOENCODING='utf-8')
    done = subprocess.run([sys.executable, '-I', str(child_file), str(program or v28_dir), str(folder), mode],
                          capture_output=True, env=env, timeout=120)
    if done.returncode != 0:
        print(done.stderr.decode('utf-8', errors='replace')[-2000:])
        return {}
    return json.loads(done.stdout.decode('utf-8').strip().splitlines()[-1])


d28 = tmp / 'from28' / 'data'
d28.mkdir(parents=True)
check('v2.8 建立有照片與筆記圖片的資料檔', run_v28(d28, 'create').get('opened') is True)
point(cur, d28)
f = cur.Vault()
f.open(PW)
raw28 = cur.VAULT.read_bytes()
legacy = copy.deepcopy(f.data)
check('v3.2 看得出 3 張舊格式圖片（照片、縮圖、筆記圖片）', cur.legacy_picture_count(f.data) == 3)
report28 = f.upgrade_pictures()
photo_file = f.data['characters'][0].get('photo_file', '')
check('照片改記檔名，內容就是 v2.8 存的 JPEG',
      cur.read_image_file(photo_file) == base64.b64decode(legacy['characters'][0]['photo'])
      and 'photo' not in f.data['characters'][0])
check('筆記圖片改記檔名，內容不變',
      cur.read_image_file(f.data['notes'][0]['blocks'][1]['file'])
      == base64.b64decode(legacy['notes'][0]['blocks'][1]['data']))
check('升級前備份與 v2.8 的原檔一模一樣', report28['backup'].read_bytes() == raw28)
back28 = tmp / 'back28' / 'data'
back28.mkdir(parents=True)
shutil.copy2(report28['backup'], back28 / 'vault.roenc')
seen = run_v28(back28, 'inspect')
check('v2.8 打得開升級前備份，照片解得開', seen.get('opened') is True and seen.get('photo_size') == [1280, 720])
seen = run_v28(d28, 'inspect')
check('v2.8 打得開 v3.2 的資料檔（但看不到照片）', seen.get('opened') is True and seen.get('photo_size') is None)
g = cur.Vault()
g.open(PW)
check('v2.8 修改後存檔，v3.2 再開時照片還在', g.data['characters'][0].get('photo_file') == photo_file
      and g.data['characters'][0].get('memo') == 'v2.8 改的')
seen = run_v28(d28, 'subheading')
check('v2.8 開含小標題的筆記：文字保留，小標題樣式消失',
      seen.get('blocks') == [{'type': 'text', 'text': '小標內文', 'tags': []}], str(seen.get('blocks')))

# ---------------------------------------------------------------------------
# 6. 備份壓縮檔搬到別台電腦還原
# ---------------------------------------------------------------------------
zip_path = tmp / 'RO備份.zip'
added, problems = g.export_backup(zip_path)
check('備份壓縮檔放進全部圖片', added == 3 and problems == [])
other = tmp / 'other_pc' / 'data'
other.mkdir(parents=True)
point(cur, other)
h = cur.Vault()
h.open('another-pw-123')   # 別台電腦上原本的資料（不同主密碼）
ticket = cur.verify_backup(zip_path, PW)
h.install_backup(ticket)
check('別台電腦還原後圖片都在', all((cur.images_dir() / n).exists() for n in cur.picture_names_in(h.data))
      and len(cur.picture_names_in(h.data)) == 3)
check('別台電腦還原後用備份的主密碼開', cur.Vault().open(PW) is True)

# ---------------------------------------------------------------------------
# 8. v3.0 的分類順序與欄寬：舊版（v2.9、v2.4）存檔後還在
# ---------------------------------------------------------------------------
v29_dir = extract_sources('v2.9', tmp / 'v29_program')
d30 = tmp / 'from30' / 'data'
d30.mkdir(parents=True)
point(cur, d30)
k = cur.Vault()
k.open(PW)
k.data['note_categories'] = ['甲', '乙', '丙']
k.data['category_order'] = {'notes': ['丙', '甲', '乙']}
k.data['tables'].append({'name': 't', 'category': '未分類', 'columns': ['a', 'b'], 'rows': [['1', '2']],
                         'column_widths': [250, 180]})
k.save()
seen = run_v28(d30, 'touch', v29_dir)
check('v2.9 打得開 v3.2 的資料檔，修改後存檔', seen.get('opened') is True and seen.get('title') == 'v2.9 可攜版',
      str(seen.get('title')))
m = cur.Vault()
m.open(PW)
check('v2.9 存檔後分類順序與欄寬都還在', m.data.get('category_order') == {'notes': ['丙', '甲', '乙']}
      and m.data['tables'][0].get('column_widths') == [250, 180] and m.data['tables'][0]['rows'][0][0] == 'old-edit')
# v3.0 的畫面規則：排過的照順序，舊版新增的分類接在後面，未分類最後。
order = cur.ordered_categories(m.data['note_categories'], m.data['category_order']['notes'])
check('v3.0 再開：排過的照順序，舊版新增的分類接在後面', order == ['丙', '甲', '乙', 'old-category', '未分類'], str(order))
point(v24, d30)
n = v24.Vault()
n.open(PW)
n.data['notes'].append({'title': 'v24', 'category': '未分類', 'body': 'x', 'blocks': [{'type': 'text', 'text': 'x', 'tags': []}]})
n.save()
point(cur, d30)
q = cur.Vault()
q.open(PW)
check('v2.4 存檔後分類順序與欄寬都還在', q.data.get('category_order') == {'notes': ['丙', '甲', '乙']}
      and q.data['tables'][0].get('column_widths') == [250, 180])

# ---------------------------------------------------------------------------
# 9. v3.1 的 OTP 金鑰（帳號上的 otp_secret）：舊版修改帳號、存檔之後還在
# ---------------------------------------------------------------------------
import otp
v30_dir = extract_sources('v3.0', tmp / 'v30_program')
v31_dir = extract_sources('v3.1', tmp / 'v31_program')
# RFC 6238 文件裡公開的測試金鑰（不是任何人的真金鑰）；第二個帳號用「不是預設值」的寫法（存成一行 otpauth://）。
OTP_KEY = 'GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ'
OTP_LINE = otp.to_stored(otp.make_entry(OTP_KEY, 8, 'SHA256'))
d31 = tmp / 'from31' / 'data'
d31.mkdir(parents=True)
point(cur, d31)
r = cur.Vault()
r.open(PW)
r.data['accounts'] = [{'name': '甲', 'login': LOGIN, 'password': GAME_PW, 'memo': '', 'otp_secret': OTP_KEY},
                      {'name': '乙', 'login': 'second', 'password': 'p2', 'memo': '', 'otp_secret': OTP_LINE}]
r.save()
for label, program in (('v3.1', v31_dir), ('v3.0', v30_dir), ('v2.9', v29_dir), ('v2.8', v28_dir)):
    seen = run_v28(d31, 'account', program)
    s = cur.Vault()
    s.open(PW)
    first, second = s.data['accounts'][0], s.data['accounts'][1]
    check(label + ' 修改帳號後存檔，OTP 金鑰還在', seen.get('opened') is True
          and str(seen.get('title', '')).startswith(label) and first.get('otp_secret') == OTP_KEY
          and first.get('memo') == 'old-account-edit' and second.get('otp_secret') == OTP_LINE, str(seen.get('title')))
check('v3.2 再開：第一個帳號算得出驗證碼，第二個帳號的設定（SHA256、8 位數）原樣讀回來',
      otp.code_at(cur.App.account_otp(first), 2000000000) == '279037'
      and cur.App.account_otp(second) == otp.make_entry(OTP_KEY, 8, 'SHA256'))
point(v24, d31)
t = v24.Vault()
t.open(PW)
t.data['notes'].append({'title': 'v24', 'category': '未分類', 'body': 'x', 'blocks': [{'type': 'text', 'text': 'x', 'tags': []}]})
t.save()
point(cur, d31)
u = cur.Vault()
u.open(PW)
check('v2.4 改別的資料後存檔，OTP 金鑰還在', u.data['accounts'][0].get('otp_secret') == OTP_KEY
      and u.data['accounts'][1].get('otp_secret') == OTP_LINE)
# v2.4 的「修改帳號」是把整筆帳號換成表單上的四個欄位（它的寫法），不認得的鍵會不見。
point(v24, d31)
w = v24.Vault()
w.open(PW)
w.data['accounts'][0] = {'name': '甲', 'login': LOGIN, 'password': GAME_PW, 'memo': 'v2.4 改的'}
w.save()
point(cur, d31)
x = cur.Vault()
x.open(PW)
check('已知限制：用 v2.4 修改帳號，那個帳號的 OTP 金鑰會不見（別的帳號的還在）',
      'otp_secret' not in x.data['accounts'][0] and x.data['accounts'][1].get('otp_secret') == OTP_LINE)

# ---------------------------------------------------------------------------
# 7. 錯誤記錄不含密碼
# ---------------------------------------------------------------------------
try:
    raise ValueError('secret ' + GAME_PW + ' in message')
except ValueError as exc:
    cur.log_exception(exc, [GAME_PW, LOGIN, PW])
log = cur.error_log_path().read_text(encoding='utf-8')
check('error.log 不含密碼、帳號與主密碼', GAME_PW not in log and LOGIN not in log and PW not in log and 'ValueError' in log)

shutil.rmtree(tmp, ignore_errors=True)
print('TOTAL', len(results), 'PASSED', sum(results), 'FAILED', len(results) - sum(results))
print('project data dir exists:', (PROJECT / 'data').exists())
