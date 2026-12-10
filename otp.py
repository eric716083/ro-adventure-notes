# -*- coding: utf-8 -*-
"""OTP（一次性驗證碼）的規則：純函式，不碰畫面、不碰檔案（v3.1 新增）。

這裡處理的是 Google Authenticator 那一種「計時型」驗證碼（TOTP，RFC 6238）：
用一把金鑰加上現在的時間，每 30 秒算出一組 6 位數。這個檔案負責：

- 金鑰的整理與檢查（Base32 文字）
- 算驗證碼、算這一組還剩幾秒
- 解讀三種輸入：金鑰本身、`otpauth://` 開頭的文字、Google Authenticator「轉移帳戶」匯出的
  `otpauth-migration://` 文字（裡面可以有好幾個帳戶）
- 從圖片讀出 QR 碼的文字（用 zxing-cpp；只有這一個函式會用到第三方套件，而且用到時才匯入）

帳號上只多存一個鍵 `otp_secret`（文字）：一般的金鑰（SHA1、6 位數、30 秒）只存 Base32 金鑰本身；
設定不是預設值的，存成一行 `otpauth://totp/?secret=…&algorithm=…&digits=…&period=…`。

這個檔案只能匯入 Python 標準函式庫與 zxingcpp（tests/test_v31.py 有檢查）。
"""
import base64
import binascii
import hashlib
import hmac
import struct
import time
from urllib.parse import quote, unquote, urlsplit

__all__ = [
    'OtpError',
    'DEFAULT_DIGITS', 'DEFAULT_PERIOD', 'DEFAULT_ALGORITHM', 'MIN_SECRET_CHARS',
    'normalize_secret', 'decode_secret', 'encode_secret',
    'make_entry', 'parse_otpauth', 'parse_migration', 'parse_text',
    'to_stored', 'from_stored',
    'code_at', 'seconds_left', 'format_code', 'entry_label',
    'qr_texts',
]

DEFAULT_DIGITS = 6
DEFAULT_PERIOD = 30
DEFAULT_ALGORITHM = 'SHA1'
# 金鑰最少要幾個 Base32 字元（和 Google Authenticator 一樣：少於 16 個當成打錯）。
MIN_SECRET_CHARS = 16
# 支援的雜湊演算法：名稱 → hashlib 的函式。
ALGORITHMS = {'SHA1': hashlib.sha1, 'SHA256': hashlib.sha256, 'SHA512': hashlib.sha512}
# 「轉移帳戶」匯出資料裡的代號（Google Authenticator 的格式）。
_MIGRATION_ALGORITHMS = {0: 'SHA1', 1: 'SHA1', 2: 'SHA256', 3: 'SHA512'}
_MIGRATION_DIGITS = {0: 6, 1: 6, 2: 8}
_MIGRATION_TYPE_HOTP = 1
# 一次匯出的資料最多接受多大（位元組）：正常的匯出只有幾百個位元組，超過這個數字的不是匯出資料。
MAX_MIGRATION_BYTES = 64 * 1024
# 讀 QR 之前，圖片的長邊超過這個數字就先縮小（手機截圖與照片都遠小於它）。
MAX_QR_SIDE = 4000
_BASE32_ALPHABET = set('ABCDEFGHIJKLMNOPQRSTUVWXYZ234567')


class OtpError(ValueError):
    """OTP 的輸入有問題（金鑰打錯、文字不是 OTP 設定、圖片讀不到 QR 碼）。訊息是給使用者看的中文。"""


# ---------------------------------------------------------------------------
# 金鑰
# ---------------------------------------------------------------------------

def normalize_secret(text):
    """把使用者輸入的金鑰整理成標準寫法：去掉空白、連字號與結尾的「=」，英文字母轉大寫。

    金鑰是 Base32 文字（只會有 A～Z 與 2～7）。有其他字元、太短、或解不開時丟 OtpError。
    """
    cleaned = ''.join(str(text or '').split()).replace('-', '').rstrip('=').upper()
    if not cleaned:
        raise OtpError('請輸入 OTP 金鑰。')
    bad = sorted(set(cleaned) - _BASE32_ALPHABET)
    if bad:
        raise OtpError('OTP 金鑰只會有英文字母 A～Z 與數字 2～7，這一串裡有不對的字元：' + ' '.join(bad[:6])
                       + '\n（數字 0、1、8、9 不會出現在金鑰裡，請看是不是把字母 O、I、B 看成了數字。）')
    if len(cleaned) < MIN_SECRET_CHARS:
        raise OtpError('OTP 金鑰太短（至少要 ' + str(MIN_SECRET_CHARS) + ' 個字元），請確認有沒有少貼。')
    decode_secret(cleaned)
    return cleaned


def decode_secret(secret):
    """把 Base32 金鑰（normalize_secret 整理過的寫法）解成位元組；解不開時丟 OtpError。"""
    text = str(secret or '')
    padded = text + '=' * (-len(text) % 8)
    try:
        raw = base64.b32decode(padded, casefold=True)
    except (binascii.Error, ValueError):
        raise OtpError('OTP 金鑰的長度不對，請確認有沒有少貼或多貼字元。') from None
    if not raw:
        raise OtpError('請輸入 OTP 金鑰。')
    return raw


def encode_secret(raw):
    """把金鑰的位元組轉成 Base32 文字（大寫、不帶結尾的「=」）。"""
    return base64.b32encode(bytes(raw)).decode('ascii').rstrip('=')


# ---------------------------------------------------------------------------
# 一筆 OTP 設定
# ---------------------------------------------------------------------------

def make_entry(secret, digits=DEFAULT_DIGITS, algorithm=DEFAULT_ALGORITHM, period=DEFAULT_PERIOD,
               name='', issuer=''):
    """建立一筆 OTP 設定（dict）：secret、digits、algorithm、period、name、issuer；內容不對時丟 OtpError。

    secret 是 Base32 文字（會先整理）；digits 只接受 6 或 8；algorithm 只接受 SHA1、SHA256、SHA512；
    period 是每一組驗證碼有效的秒數（1～300）。name 與 issuer 只是給人看的名稱（匯出資料裡的帳戶名稱與發行者）。
    """
    algorithm = str(algorithm or DEFAULT_ALGORITHM).upper().replace('-', '')
    if algorithm not in ALGORITHMS:
        raise OtpError('不支援這種 OTP 演算法：' + algorithm + '（只支援 SHA1、SHA256、SHA512）。')
    try:
        digits = int(digits)
        period = int(period)
    except (TypeError, ValueError):
        raise OtpError('OTP 設定裡的位數或秒數不是數字。') from None
    if digits not in (6, 8):
        raise OtpError('不支援 ' + str(digits) + ' 位數的驗證碼（只支援 6 位與 8 位）。')
    if not 1 <= period <= 300:
        raise OtpError('OTP 設定裡的更新秒數不合理：' + str(period) + '。')
    return {'secret': normalize_secret(secret), 'digits': digits, 'algorithm': algorithm, 'period': period,
            'name': str(name or ''), 'issuer': str(issuer or '')}


def _query_pairs(query):
    """把網址問號後面的部分拆成 [(名稱, 值), ...]；值只做 %XX 的還原，「+」保持原樣（Base64 裡的 + 不能變成空白）。"""
    pairs = []
    for part in str(query or '').split('&'):
        if not part:
            continue
        key, _, value = part.partition('=')
        pairs.append((unquote(key), unquote(value)))
    return pairs


def _first(pairs, name, default=''):
    """回傳 pairs 裡第一個叫 name 的值（名稱不分大小寫）；沒有時回傳 default。"""
    for key, value in pairs:
        if key.lower() == name:
            return value
    return default


def parse_otpauth(text):
    """解讀一行 `otpauth://totp/名稱?secret=…` 的文字，回傳一筆 OTP 設定；不對時丟 OtpError。

    只支援計時型（totp）；計次型（hotp）會說明不支援。
    """
    parts = urlsplit(str(text or '').strip())
    if parts.scheme.lower() != 'otpauth':
        raise OtpError('這不是 otpauth:// 開頭的 OTP 設定。')
    kind = parts.netloc.lower()
    if kind == 'hotp':
        raise OtpError('這是「計次型」的 OTP（HOTP），這個程式只支援「計時型」（每 30 秒換一組的那一種）。')
    if kind != 'totp':
        raise OtpError('看不懂這一行 OTP 設定（不是 otpauth://totp/ 開頭）。')
    pairs = _query_pairs(parts.query)
    secret = _first(pairs, 'secret')
    if not secret:
        raise OtpError('這一行 OTP 設定裡沒有金鑰（secret）。')
    label = unquote(parts.path.lstrip('/'))
    issuer = _first(pairs, 'issuer')
    name = label
    if ':' in label:
        prefix, _, name = label.partition(':')
        issuer = issuer or prefix
    return make_entry(secret, _first(pairs, 'digits') or DEFAULT_DIGITS,
                      _first(pairs, 'algorithm') or DEFAULT_ALGORITHM,
                      _first(pairs, 'period') or DEFAULT_PERIOD, name.strip(), issuer.strip())


# ---------------------------------------------------------------------------
# Google Authenticator「轉移帳戶」的匯出資料（otpauth-migration://offline?data=…）
# ---------------------------------------------------------------------------

_BROKEN_MIGRATION = '這份「轉移帳戶」的資料不完整或已經損壞，請在手機上重新匯出一次。'


def _read_varint(raw, position):
    """從 raw 的 position 讀一個 protobuf 的可變長度整數，回傳 (數值, 下一個位置)；資料不完整時丟 OtpError。"""
    value = 0
    shift = 0
    while True:
        if position >= len(raw) or shift > 63:
            raise OtpError(_BROKEN_MIGRATION)
        byte = raw[position]
        position += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, position
        shift += 7


def _read_fields(raw):
    """把一段 protobuf 資料拆成 [(欄位編號, 值), ...]：數字欄位的值是 int，長度型欄位的值是 bytes。

    只認得 protobuf 的四種基本寫法（可變長度整數、8 位元組、長度加內容、4 位元組）；其他寫法或長度超出資料時丟 OtpError。
    """
    fields = []
    position = 0
    while position < len(raw):
        key, position = _read_varint(raw, position)
        number, wire = key >> 3, key & 7
        if wire == 0:
            value, position = _read_varint(raw, position)
        elif wire == 2:
            length, position = _read_varint(raw, position)
            if position + length > len(raw):
                raise OtpError(_BROKEN_MIGRATION)
            value = bytes(raw[position:position + length])
            position += length
        elif wire in (1, 5):
            size = 8 if wire == 1 else 4
            if position + size > len(raw):
                raise OtpError(_BROKEN_MIGRATION)
            value = int.from_bytes(raw[position:position + size], 'little')
            position += size
        else:
            raise OtpError(_BROKEN_MIGRATION)
        fields.append((number, value))
    return fields


def _decode_base64(text):
    """解開匯出資料裡的 Base64（一般寫法或網址用的寫法都接受，少了結尾的「=」也可以）；解不開時丟 OtpError。"""
    cleaned = ''.join(str(text or '').split()).replace('-', '+').replace('_', '/').rstrip('=')
    if not cleaned or len(cleaned) > MAX_MIGRATION_BYTES * 2:
        raise OtpError(_BROKEN_MIGRATION)
    try:
        return base64.b64decode(cleaned + '=' * (-len(cleaned) % 4), validate=True)
    except (binascii.Error, ValueError):
        raise OtpError(_BROKEN_MIGRATION) from None


def _text_field(value):
    """把 protobuf 的文字欄位（bytes）轉成文字；不是 bytes 或不是 UTF-8 時回傳空字串。"""
    if not isinstance(value, bytes):
        return ''
    return value.decode('utf-8', errors='replace')


def _migration_entry(raw):
    """把匯出資料裡的一個帳戶（protobuf）轉成一筆 OTP 設定；計次型或內容不對的回傳 None。"""
    values = {}
    for number, value in _read_fields(raw):
        values.setdefault(number, value)
    secret = values.get(1)
    if not isinstance(secret, bytes) or not secret:
        return None
    if values.get(6, 0) == _MIGRATION_TYPE_HOTP:
        return None
    algorithm = _MIGRATION_ALGORITHMS.get(values.get(4, 0))
    digits = _MIGRATION_DIGITS.get(values.get(5, 0))
    if algorithm is None or digits is None:
        return None
    name = _text_field(values.get(2)).strip()
    issuer = _text_field(values.get(3)).strip()
    if ':' in name:
        # 名稱常常寫成「發行者:帳戶」：沒有另外寫發行者時拿前面那一段當發行者；和發行者重複時只留後面那一段。
        prefix, _, rest = name.partition(':')
        if not issuer:
            issuer, name = prefix.strip(), rest
        elif prefix.strip() == issuer:
            name = rest
    try:
        return make_entry(encode_secret(secret), digits, algorithm, DEFAULT_PERIOD, name.strip(), issuer.strip())
    except OtpError:
        return None


def parse_migration(text):
    """解讀 Google Authenticator「轉移帳戶」匯出的 `otpauth-migration://offline?data=…` 文字。

    回傳 (設定清單, 略過的個數)：清單裡每一筆是一個可以用的帳戶；略過的是計次型（HOTP）或內容不對的帳戶。
    整份資料解不開時丟 OtpError。
    """
    parts = urlsplit(str(text or '').strip())
    if parts.scheme.lower() != 'otpauth-migration':
        raise OtpError('這不是 Google Authenticator「轉移帳戶」的資料（應該是 otpauth-migration:// 開頭）。')
    data = _first(_query_pairs(parts.query), 'data')
    if not data:
        raise OtpError(_BROKEN_MIGRATION)
    entries = []
    skipped = 0
    for number, value in _read_fields(_decode_base64(data)):
        if number != 1 or not isinstance(value, bytes):
            continue
        entry = _migration_entry(value)
        if entry is None:
            skipped += 1
        else:
            entries.append(entry)
    return entries, skipped


def parse_text(text):
    """解讀使用者貼上（或從 QR 碼讀到）的文字，回傳 (設定清單, 略過的個數)。

    接受三種：`otpauth-migration://…`（可以有好幾個帳戶）、`otpauth://totp/…`、金鑰本身（Base32）。
    都不是、或內容不對時丟 OtpError。
    """
    cleaned = str(text or '').strip()
    lowered = cleaned.lower()
    if lowered.startswith('otpauth-migration:'):
        return parse_migration(cleaned)
    if lowered.startswith('otpauth:'):
        return [parse_otpauth(cleaned)], 0
    if '://' in cleaned:
        raise OtpError('這段文字不是 OTP 的設定。\n請貼上金鑰、otpauth:// 開頭的文字，或「轉移帳戶」的 otpauth-migration:// 文字。')
    return [make_entry(cleaned)], 0


# ---------------------------------------------------------------------------
# 存進帳號的寫法
# ---------------------------------------------------------------------------

def to_stored(entry):
    """把一筆 OTP 設定轉成存進帳號 `otp_secret` 的文字。

    一般的設定（SHA1、6 位數、30 秒）只存金鑰本身；其他的存成一行 otpauth://totp/?secret=…（不含名稱）。
    """
    if (entry['digits'], entry['algorithm'], entry['period']) == (DEFAULT_DIGITS, DEFAULT_ALGORITHM, DEFAULT_PERIOD):
        return entry['secret']
    return ('otpauth://totp/?secret=' + quote(entry['secret']) + '&algorithm=' + entry['algorithm']
            + '&digits=' + str(entry['digits']) + '&period=' + str(entry['period']))


def from_stored(value):
    """把帳號裡存的 `otp_secret` 讀成一筆 OTP 設定；沒有設定、不是文字或內容壞掉時回傳 None（不丟錯）。"""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        if value.strip().lower().startswith('otpauth:'):
            return parse_otpauth(value)
        return make_entry(value)
    except OtpError:
        return None


# ---------------------------------------------------------------------------
# 驗證碼
# ---------------------------------------------------------------------------

def code_at(entry, when=None):
    """算出某個時間點的驗證碼（文字，前面補 0 到固定位數）。when 是 Unix 時間（秒），預設是現在。"""
    moment = time.time() if when is None else when
    counter = int(moment // entry['period'])
    digest = hmac.new(decode_secret(entry['secret']), struct.pack('>Q', counter),
                      ALGORITHMS[entry['algorithm']]).digest()
    offset = digest[-1] & 0x0F
    number = struct.unpack('>I', digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(number % (10 ** entry['digits'])).zfill(entry['digits'])


def seconds_left(entry, when=None):
    """回傳目前這一組驗證碼還有幾秒有效（1～period 的整數）。when 是 Unix 時間（秒），預設是現在。"""
    moment = time.time() if when is None else when
    period = entry['period']
    return period - int(moment % period)


def format_code(code):
    """把驗證碼從中間分成兩段顯示（123456 → 「123 456」），比較好讀；不是偶數位數的原樣回傳。"""
    code = str(code)
    if len(code) % 2 or not code:
        return code
    half = len(code) // 2
    return code[:half] + ' ' + code[half:]


def entry_label(entry):
    """回傳一筆設定給人看的名稱：「發行者：帳戶名稱」；兩個都沒有時是「（沒有名稱）」。"""
    parts = [part for part in (entry.get('issuer', ''), entry.get('name', '')) if part]
    return '：'.join(parts) if parts else '（沒有名稱）'


# ---------------------------------------------------------------------------
# 從圖片讀 QR 碼
# ---------------------------------------------------------------------------

def qr_texts(image):
    """讀出一張圖片裡所有 QR 碼的文字（清單，照讀到的順序、不重複）；圖片裡沒有 QR 碼時回傳空清單。

    image 是 PIL.Image（截圖或照片都可以）。這裡先轉成灰階再交給 zxing-cpp；太大的圖先縮小。
    這台電腦沒有 zxing-cpp（例如直接用原始碼執行卻沒有安裝）時丟 OtpError，訊息會說明可以改用貼文字的方式。
    """
    try:
        import zxingcpp
    except ImportError:
        raise OtpError('這份程式沒有附上讀 QR 碼的元件（zxing-cpp）。\n'
                       '請改用貼上文字的方式：貼上金鑰，或 otpauth:// 開頭的文字。') from None
    grey = image.convert('L')
    longest = max(grey.size)
    if longest > MAX_QR_SIDE:
        scale = MAX_QR_SIDE / longest
        grey = grey.resize((max(1, int(grey.width * scale)), max(1, int(grey.height * scale))))
    try:
        found = zxingcpp.read_barcodes(grey, formats=zxingcpp.BarcodeFormat.QRCode)
    except Exception:
        raise OtpError('讀取這張圖片的 QR 碼時出錯，請換一張比較清楚的圖片。') from None
    texts = []
    for item in found:
        text = str(getattr(item, 'text', '') or '')
        if text and text not in texts:
            texts.append(text)
    return texts
