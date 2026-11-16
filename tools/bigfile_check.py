# -*- coding: utf-8 -*-
"""大檔測試（v2.9）：做一份接近使用者實際情況的舊格式資料（約 70 MB、上百張圖，含原始大小的 PNG），
量「轉換」「轉換後存檔」「備份壓縮檔」「清理」各要多久、檔案多大。全部在暫存資料夾，結束後刪掉。

用法：python bigfile_check.py <專案資料夾> [暫存資料夾的上層（例如隨身碟）]
第二個參數可以指定把暫存資料夾放在哪個磁碟（例如 E:\\），量隨身碟上的速度；不給就用系統的暫存資料夾。
"""
import sys, io, time, base64, random, secrets, shutil, tempfile, json
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
PROJECT = Path(sys.argv[1])
sys.path.insert(0, str(PROJECT))
import ro_notes
import images
from PIL import Image, ImageDraw

parent = Path(sys.argv[2]) if len(sys.argv) > 2 else None
tmp = Path(tempfile.mkdtemp(prefix='bigfile_', dir=str(parent) if parent else None))
ro_notes.ROOT = tmp / 'data'
ro_notes.VAULT = ro_notes.ROOT / 'vault.roenc'
ro_notes.AUTO_BACKUPS = ro_notes.ROOT / 'auto_backups'
rng = random.Random(20261116)


def shot(width, height):
    """畫一張像遊戲攻略截圖的圖：底色、很多小色塊與細線（PNG 壓不太小，和真的截圖差不多）。"""
    img = Image.new('RGB', (width, height), (rng.randrange(200, 255),) * 3)
    draw = ImageDraw.Draw(img)
    for _ in range(2500):
        x, y = rng.randrange(width), rng.randrange(height)
        draw.rectangle([x, y, x + rng.randrange(2, 60), y + rng.randrange(2, 16)],
                       fill=(rng.randrange(256), rng.randrange(256), rng.randrange(256)))
    for _ in range(300):
        draw.line([rng.randrange(width), rng.randrange(height), rng.randrange(width), rng.randrange(height)],
                  fill=(rng.randrange(256),) * 3, width=1)
    return img


def encoded(img, fmt):
    """把圖片編成 v2.8 以前存在資料檔裡的樣子（base64）。PNG 是 v2.4 的存法（原始大小）。"""
    buffer = io.BytesIO()
    if fmt == 'PNG':
        img.save(buffer, format='PNG', optimize=False)
    else:
        img.save(buffer, format='JPEG', quality=88)
    return base64.b64encode(buffer.getvalue()).decode('ascii')


def timed(label, action):
    """執行 action 並印出花了幾秒，回傳 action 的結果。"""
    start = time.perf_counter()
    value = action()
    print(f'{label}: {time.perf_counter() - start:.2f} 秒')
    return value


def size_of(path):
    """回傳檔案或資料夾（含裡面所有檔案）的大小（位元組）。"""
    path = Path(path)
    if path.is_file():
        return path.stat().st_size
    return sum(item.stat().st_size for item in path.rglob('*') if item.is_file())


def mb(value):
    """位元組換成 MB 的文字。"""
    return f'{value / 1024 / 1024:.1f} MB'


print('暫存資料夾', tmp)
data = {'accounts': [{'name': '主帳號 %d' % n, 'login': 'login%d' % n, 'password': 'pw-%d' % n, 'memo': ''}
                     for n in range(8)],
        'characters': [], 'routes': [], 'notes': [], 'tables': [], 'airline_account': ''}
# 目標接近使用者的實際情況（資料檔約 70 MB、上百張圖）：
# 40 篇筆記，每篇 1 張原始大小的 PNG 截圖（v2.4 時期貼的）＋ 1 張 v2.8 縮過的 JPEG；12 隻角色有照片（含縮圖共 24 張）。
pictures = 0
start = time.perf_counter()
for note in range(40):
    blocks = [{'type': 'text', 'text': '第 %d 篇攻略的說明文字。' % note * 5, 'tags': []}]
    width, height = rng.choice([(1920, 1080), (1600, 900), (1366, 768), (2560, 1440)])
    blocks.append({'type': 'image', 'data': encoded(shot(width, height), 'PNG')})
    blocks.append({'type': 'text', 'text': '\n步驟說明\n', 'tags': []})
    blocks.append({'type': 'image', 'data': encoded(shot(1024, 576), 'JPEG')})
    pictures += 2
    data['notes'].append({'title': '攻略 %d' % note, 'category': '攻略', 'body': '', 'blocks': blocks})
for number in range(12):
    made = images.make_photo(shot(1280, 720))
    data['characters'].append({'name': '角色 %d' % number, 'job': '祭司', 'account': '主帳號 0', **made})
    pictures += 2
print(f'產生 {pictures} 張圖片：{time.perf_counter() - start:.1f} 秒')

vault = ro_notes.Vault()
password = secrets.token_urlsafe(12)
vault.salt = secrets.token_bytes(16)
vault.fernet = ro_notes.derive(password, vault.salt)
vault.data = data
timed('舊格式（圖片在資料檔裡）存檔一次', vault.save)
old_size = size_of(ro_notes.VAULT)
print('舊格式資料檔大小', mb(old_size))

opened = ro_notes.Vault()
timed('v2.9 開啟舊格式資料檔（解密）', lambda: opened.open(password))
count = ro_notes.legacy_picture_count(opened.data)
print('需要轉換的圖片', count)
report = timed('轉換（含升級前備份、寫圖片檔、換資料檔）', opened.upgrade_pictures)
new_size = size_of(ro_notes.VAULT)
print('轉換後資料檔大小', mb(new_size), f'（{new_size:,} 位元組）')
print('data\\images', mb(size_of(ro_notes.images_dir())), len(list(ro_notes.images_dir().iterdir())), '個檔案')
print('升級前備份', mb(size_of(report['backup'])))
opened.data['notes'][0]['blocks'][0]['text'] += '改一個字'
timed('轉換後存檔一次', opened.save)
timed('轉換後再存檔一次', opened.save)
again = ro_notes.Vault()
timed('轉換後開啟（解密）', lambda: again.open(password))
zip_path = tmp / 'RO備份.zip'
added, problems = timed('備份資料（.zip，含圖片）', lambda: opened.export_backup(zip_path))
print('備份壓縮檔', mb(size_of(zip_path)), added, '張圖片', len(problems), '張有問題')
removed = timed('清理沒人用的圖片（沒有可刪的）', opened.clean_unused_pictures)
print('清掉', removed)
shutil.rmtree(tmp, ignore_errors=True)
print('project data dir exists:', (PROJECT / 'data').exists())
