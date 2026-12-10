# -*- coding: utf-8 -*-
"""v3.1 的測試：OTP 驗證碼（金鑰、驗證碼、匯出資料、QR 碼、設定視窗）、視窗置頂、30 秒後清除剪貼簿。

全部在暫存資料夾與隱藏的視窗上執行，對話框與剪貼簿都換成假的，不等待任何人操作，
絕不碰專案裡真正的 data，也絕不碰使用者真正的剪貼簿。時間一律用固定的數字，不看現在幾點。
"""
import ast
import base64
import json
import sys
import tkinter as tk
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import quote

from PIL import Image

# 不論用哪一種方式執行測試，都找得到同資料夾的 ro_support。
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ro_support import DataCase, TkCase, PASSWORD, PROJECT, press
import build
import otp
import ro_notes

# RFC 6238 附錄 B 的測試金鑰（「12345678901234567890」）寫成 Base32，以及它在幾個時間點的驗證碼。
RAW_SECRET = b'12345678901234567890'
SECRET = 'GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ'
# 測試用的「現在」：這一刻的 6 位數驗證碼是 279037，這一組還剩 10 秒。
NOW = 2000000000
CODE_NOW = '279037'
# 另一把金鑰（「Hello!」開頭的常見範例）。
OTHER_SECRET = 'JBSWY3DPEHPK3PXP'


def has_chinese(text):
    """判斷一段文字裡有沒有中文字。"""
    return any('一' <= char <= '鿿' for char in text or '')


# ---------------------------------------------------------------------------
# 測試用的小工具：組出「轉移帳戶」的資料、畫出 QR 碼
# ---------------------------------------------------------------------------

def varint(number):
    """把一個整數寫成 protobuf 的可變長度整數。"""
    out = bytearray()
    while True:
        byte = number & 0x7F
        number >>= 7
        if number:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def number_field(number, value):
    """protobuf 的數字欄位。"""
    return varint(number << 3) + varint(value)


def bytes_field(number, payload):
    """protobuf 的長度型欄位（文字、位元組、內層訊息）。"""
    return varint(number << 3 | 2) + varint(len(payload)) + payload


def migration_account(secret, name='', issuer='', algorithm=1, digits=1, kind=2):
    """組出匯出資料裡的一個帳戶（預設：SHA1、6 位數、計時型）。"""
    body = bytes_field(1, secret) + bytes_field(2, name.encode('utf-8')) + bytes_field(3, issuer.encode('utf-8'))
    return body + number_field(4, algorithm) + number_field(5, digits) + number_field(6, kind)


def migration_text(accounts, encode=True):
    """組出一行 otpauth-migration://offline?data=…（accounts 是 migration_account 的清單）。

    encode 為 True 時把 Base64 裡的 +、/、= 寫成 %XX（手機匯出的 QR 碼就是這樣寫的）。
    """
    body = b''.join(bytes_field(1, account) for account in accounts)
    body += number_field(2, 1) + number_field(3, 1) + number_field(4, 0) + number_field(5, 123456)
    data = base64.b64encode(body).decode('ascii')
    return 'otpauth-migration://offline?data=' + (quote(data, safe='') if encode else data)


def qr_image(text, scale=6):
    """把一段文字畫成 QR 碼，回傳 PIL.Image（灰階）。"""
    import zxingcpp
    code = zxingcpp.create_barcode(text, zxingcpp.BarcodeFormat.QRCode)
    raw = zxingcpp.write_barcode_to_image(code, scale=scale)
    return Image.frombuffer('L', (raw.shape[1], raw.shape[0]), bytes(raw), 'raw', 'L', 0, 1).copy()


def phone_screenshot(text):
    """模擬手機截圖：深色背景的長條畫面，中間一塊白底放 QR 碼。"""
    code = qr_image(text, scale=4).convert('RGB')
    shot = Image.new('RGB', (code.width + 240, code.height + 900), (28, 28, 30))
    shot.paste(Image.new('RGB', (code.width + 80, code.height + 80), (255, 255, 255)), (80, 380))
    shot.paste(code, (120, 420))
    return shot


def two_account_text():
    """一份有兩個可用帳戶、一個計次型（不支援）帳戶的匯出資料。"""
    return migration_text([
        migration_account(RAW_SECRET, '主帳號', 'RO'),
        migration_account(b'Hello!\xde\xad\xbe\xef', 'Example:alice', 'Example'),
        migration_account(b'counter-based-key', '計次的', 'Old', kind=1),
    ])


# ---------------------------------------------------------------------------
# otp.py：金鑰
# ---------------------------------------------------------------------------

class SecretTest(unittest.TestCase):
    """金鑰的整理、檢查與 Base32 轉換。"""

    def test_spaces_dashes_case_and_padding_are_cleaned(self):
        """空白、連字號、小寫、結尾的等號都整理掉。"""
        self.assertEqual(otp.normalize_secret(' gezd gnbv-gy3t qojq  GEZDGNBVGY3TQOJQ== '), SECRET)
        self.assertEqual(otp.normalize_secret('jbsw y3dp ehpk 3pxp'), OTHER_SECRET)

    def test_empty_is_refused(self):
        """沒有輸入（或只有空白）說明要輸入金鑰。"""
        for text in ('', '   ', None, '===='):
            with self.subTest(text=text):
                with self.assertRaises(otp.OtpError) as stopped:
                    otp.normalize_secret(text)
                self.assertIn('請輸入', str(stopped.exception))

    def test_wrong_characters_are_named(self):
        """有 Base32 以外的字元（0、1、8、9、符號、中文）時指出是哪些字元。"""
        with self.assertRaises(otp.OtpError) as stopped:
            otp.normalize_secret('JBSWY3DPEHPK3PX1')
        self.assertIn('1', str(stopped.exception))
        self.assertIn('A～Z', str(stopped.exception))
        for text in ('JBSWY3DPEHPK3PX0', 'JBSWY3DPEHPK3P@X', '金鑰金鑰金鑰金鑰金鑰金鑰金鑰金鑰'):
            with self.subTest(text=text):
                with self.assertRaises(otp.OtpError):
                    otp.normalize_secret(text)

    def test_too_short_is_refused(self):
        """少於 16 個字元當成少貼。"""
        with self.assertRaises(otp.OtpError) as stopped:
            otp.normalize_secret('JBSWY3DPEHPK3PX')
        self.assertIn('太短', str(stopped.exception))
        self.assertEqual(len(otp.normalize_secret('JBSWY3DPEHPK3PXP')), otp.MIN_SECRET_CHARS)

    def test_impossible_length_is_refused(self):
        """字元都對、但長度不是 Base32 會有的長度：說明長度不對。"""
        with self.assertRaises(otp.OtpError) as stopped:
            otp.normalize_secret('JBSWY3DPEHPK3PXPA')
        self.assertIn('長度', str(stopped.exception))

    def test_encode_and_decode_round_trip(self):
        """位元組 → Base32（沒有等號）→ 位元組，內容不變。"""
        self.assertEqual(otp.encode_secret(RAW_SECRET), SECRET)
        self.assertEqual(otp.decode_secret(SECRET), RAW_SECRET)
        for raw in (b'Hello!\xde\xad\xbe\xef', bytes(range(1, 12)), b'\x00' * 20):
            with self.subTest(raw=raw):
                text = otp.encode_secret(raw)
                self.assertNotIn('=', text)
                self.assertEqual(otp.decode_secret(text), raw)


# ---------------------------------------------------------------------------
# otp.py：驗證碼
# ---------------------------------------------------------------------------

class CodeTest(unittest.TestCase):
    """驗證碼的算法：用 RFC 6238 附錄 B 的標準測試值核對。"""

    VECTORS = (
        (59, '94287082', '46119246', '90693936'),
        (1111111109, '07081804', '68084774', '25091201'),
        (1111111111, '14050471', '67062674', '99943326'),
        (1234567890, '89005924', '91819424', '93441116'),
        (2000000000, '69279037', '90698825', '38618901'),
        (20000000000, '65353130', '77737706', '47863826'),
    )

    def test_rfc_6238_vectors(self):
        """SHA1、SHA256、SHA512 的 8 位數驗證碼和 RFC 上寫的一樣。"""
        sha1 = otp.make_entry(SECRET, 8, 'SHA1')
        sha256 = otp.make_entry(otp.encode_secret(b'12345678901234567890123456789012'), 8, 'SHA256')
        sha512 = otp.make_entry(
            otp.encode_secret(b'1234567890123456789012345678901234567890123456789012345678901234'), 8, 'SHA512')
        for when, one, two, three in self.VECTORS:
            with self.subTest(when=when):
                self.assertEqual(otp.code_at(sha1, when), one)
                self.assertEqual(otp.code_at(sha256, when), two)
                self.assertEqual(otp.code_at(sha512, when), three)

    def test_six_digits_keep_leading_zeros(self):
        """6 位數是 8 位數的後 6 位；前面的 0 不會不見。"""
        entry = otp.make_entry(SECRET)
        self.assertEqual(otp.code_at(entry, NOW), CODE_NOW)
        self.assertEqual(otp.code_at(entry, 1234567890), '005924')
        self.assertEqual(otp.code_at(entry, 59), '287082')

    def test_code_is_stable_within_a_period_and_changes_after(self):
        """同一個 30 秒內驗證碼不變，過了就換。"""
        entry = otp.make_entry(SECRET)
        self.assertEqual(otp.code_at(entry, 60), otp.code_at(entry, 89.9))
        self.assertNotEqual(otp.code_at(entry, 89.9), otp.code_at(entry, 90))

    def test_default_time_is_now(self):
        """沒有給時間時用現在的時間。"""
        entry = otp.make_entry(SECRET)
        with mock.patch.object(otp.time, 'time', return_value=NOW):
            self.assertEqual(otp.code_at(entry), CODE_NOW)
            self.assertEqual(otp.seconds_left(entry), 10)

    def test_seconds_left(self):
        """剩下的秒數：剛換的時候是 30，最後一秒是 1。"""
        entry = otp.make_entry(SECRET)
        self.assertEqual(otp.seconds_left(entry, 60), 30)
        self.assertEqual(otp.seconds_left(entry, 60.4), 30)
        self.assertEqual(otp.seconds_left(entry, 89), 1)
        self.assertEqual(otp.seconds_left(entry, 89.9), 1)
        self.assertEqual(otp.seconds_left(entry, NOW), 10)
        self.assertEqual(otp.seconds_left(otp.make_entry(SECRET, period=60), 61), 59)

    def test_format_code(self):
        """驗證碼從中間分成兩段。"""
        self.assertEqual(otp.format_code('279037'), '279 037')
        self.assertEqual(otp.format_code('69279037'), '6927 9037')
        self.assertEqual(otp.format_code('12345'), '12345')
        self.assertEqual(otp.format_code(''), '')

    def test_entry_label(self):
        """給人看的名稱：發行者與帳戶名稱；都沒有時說沒有名稱。"""
        self.assertEqual(otp.entry_label(otp.make_entry(SECRET, name='cat', issuer='RO')), 'RO：cat')
        self.assertEqual(otp.entry_label(otp.make_entry(SECRET, name='cat')), 'cat')
        self.assertEqual(otp.entry_label(otp.make_entry(SECRET)), '（沒有名稱）')


class EntryTest(unittest.TestCase):
    """一筆 OTP 設定的檢查。"""

    def test_defaults(self):
        """只給金鑰：SHA1、6 位數、30 秒。"""
        self.assertEqual(otp.make_entry(SECRET.lower()),
                         {'secret': SECRET, 'digits': 6, 'algorithm': 'SHA1', 'period': 30, 'name': '', 'issuer': ''})

    def test_algorithm_spelling(self):
        """演算法不分大小寫，也接受 SHA-256 這種寫法。"""
        self.assertEqual(otp.make_entry(SECRET, algorithm='sha-256')['algorithm'], 'SHA256')
        self.assertEqual(otp.make_entry(SECRET, algorithm='Sha512')['algorithm'], 'SHA512')

    def test_unsupported_settings_are_refused(self):
        """不支援的演算法、位數、秒數都說明原因。"""
        for options in ({'algorithm': 'MD5'}, {'digits': 7}, {'digits': '六'}, {'period': 0}, {'period': 301},
                        {'period': 'abc'}):
            with self.subTest(options=options):
                with self.assertRaises(otp.OtpError):
                    otp.make_entry(SECRET, **options)

    def test_plain_key_is_stored_as_the_key_itself(self):
        """一般的設定只存金鑰本身；讀回來是同一筆設定（不含名稱）。"""
        entry = otp.make_entry(SECRET, name='cat', issuer='RO')
        self.assertEqual(otp.to_stored(entry), SECRET)
        self.assertEqual(otp.from_stored(SECRET), otp.make_entry(SECRET))

    def test_special_settings_are_stored_as_one_line(self):
        """不是預設值的設定存成一行 otpauth://，讀回來設定都還在。"""
        entry = otp.make_entry(SECRET, 8, 'SHA256', 60)
        stored = otp.to_stored(entry)
        self.assertTrue(stored.startswith('otpauth://totp/?secret=' + SECRET))
        self.assertEqual(otp.from_stored(stored), entry)
        self.assertEqual(otp.code_at(otp.from_stored(stored), NOW), otp.code_at(entry, NOW))

    def test_broken_stored_values_read_as_none(self):
        """帳號裡存的內容壞掉、不是文字或是空的：讀成 None，不丟錯。"""
        for value in (None, '', '   ', 42, ['x'], '壞掉的內容', 'otpauth://hotp/x?secret=' + SECRET, 'ABC'):
            with self.subTest(value=value):
                self.assertIsNone(otp.from_stored(value))


# ---------------------------------------------------------------------------
# otp.py：otpauth:// 與「轉移帳戶」的資料
# ---------------------------------------------------------------------------

class OtpauthTest(unittest.TestCase):
    """otpauth://totp/… 的解讀。"""

    def test_full_line(self):
        """名稱、發行者、位數、演算法、秒數都讀得到。"""
        entry = otp.parse_otpauth('otpauth://totp/RO:cat%40mail?secret=' + SECRET.lower()
                                  + '&issuer=Gravity&digits=8&algorithm=SHA256&period=60')
        self.assertEqual(entry, {'secret': SECRET, 'digits': 8, 'algorithm': 'SHA256', 'period': 60,
                                 'name': 'cat@mail', 'issuer': 'Gravity'})

    def test_issuer_from_the_label(self):
        """沒有 issuer 參數時，用名稱裡冒號前面的那一段。"""
        entry = otp.parse_otpauth('otpauth://totp/RO:cat?secret=' + SECRET)
        self.assertEqual((entry['issuer'], entry['name']), ('RO', 'cat'))
        self.assertEqual((entry['digits'], entry['algorithm'], entry['period']), (6, 'SHA1', 30))

    def test_parameter_names_ignore_case(self):
        """參數名稱不分大小寫。"""
        self.assertEqual(otp.parse_otpauth('OTPAUTH://TOTP/x?SECRET=' + SECRET + '&Digits=8')['digits'], 8)

    def test_counter_based_is_explained(self):
        """計次型（hotp）說明不支援。"""
        with self.assertRaises(otp.OtpError) as stopped:
            otp.parse_otpauth('otpauth://hotp/x?secret=' + SECRET + '&counter=3')
        self.assertIn('計次型', str(stopped.exception))

    def test_bad_lines_are_refused(self):
        """沒有金鑰、類型不認得、不是 otpauth 開頭、金鑰打錯：都丟 OtpError。"""
        for text in ('otpauth://totp/x?issuer=RO', 'otpauth://steam/x?secret=' + SECRET, 'https://example.com/',
                     'otpauth://totp/x?secret=ABC', '', None):
            with self.subTest(text=text):
                with self.assertRaises(otp.OtpError):
                    otp.parse_otpauth(text)


class MigrationTest(unittest.TestCase):
    """Google Authenticator「轉移帳戶」匯出資料的解讀。"""

    def test_public_example(self):
        """網路上常見的範例資料：金鑰、名稱、發行者都讀對。"""
        entries, skipped = otp.parse_migration(
            'otpauth-migration://offline?data=CjEKCkhlbGxvId6tvu8SGEV4YW1wbGU6YWxpY2VAZ29vZ2xlLmNvbRoHRXhhbXBsZTAC')
        self.assertEqual(skipped, 0)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]['secret'], OTHER_SECRET)
        self.assertEqual((entries[0]['issuer'], entries[0]['name']), ('Example', 'alice@google.com'))
        self.assertEqual((entries[0]['digits'], entries[0]['algorithm'], entries[0]['period']), (6, 'SHA1', 30))

    def test_several_accounts_and_unsupported_ones(self):
        """好幾個帳戶：可用的照順序列出；計次型、MD5、沒有金鑰的算進略過的個數。"""
        text = migration_text([
            migration_account(RAW_SECRET, '主帳號', 'RO'),
            migration_account(b'counter-based-key', '計次的', 'Old', kind=1),
            migration_account(b'12345678901234567890123456789012', '八位數', 'Bank', algorithm=2, digits=2),
            migration_account(b'md5-is-not-supported', 'md5', 'Old', algorithm=4),
            migration_account(b'', '空的', 'Old'),
        ])
        entries, skipped = otp.parse_migration(text)
        self.assertEqual(skipped, 3)
        self.assertEqual([entry['name'] for entry in entries], ['主帳號', '八位數'])
        self.assertEqual(entries[0], otp.make_entry(SECRET, name='主帳號', issuer='RO'))
        self.assertEqual((entries[1]['digits'], entries[1]['algorithm']), (8, 'SHA256'))
        self.assertEqual(otp.code_at(entries[0], NOW), CODE_NOW)
        self.assertEqual(otp.code_at(entries[1], NOW), '90698825')

    def test_unspecified_settings_use_the_defaults(self):
        """匯出資料沒有寫演算法、位數、類型（都是 0）時，當成 SHA1、6 位數、計時型。"""
        text = migration_text([migration_account(RAW_SECRET, 'x', '', algorithm=0, digits=0, kind=0)])
        entries, skipped = otp.parse_migration(text)
        self.assertEqual((len(entries), skipped), (1, 0))
        self.assertEqual(otp.code_at(entries[0], NOW), CODE_NOW)

    def test_base64_symbols_survive(self):
        """Base64 裡的 +、/、= 不論有沒有寫成 %XX、是不是網址用的寫法，都解得開（+ 不會被當成空白）。"""
        secret = bytes([0xfb, 0xef, 0xbe, 0xfb, 0xef, 0xff] * 4)
        accounts = [migration_account(secret, '符號', 'RO')]
        encoded = migration_text(accounts)
        plain = migration_text(accounts, encode=False)
        data = plain.split('data=')[1]
        self.assertTrue('+' in data or '/' in data)
        url_safe = 'otpauth-migration://offline?data=' + data.replace('+', '-').replace('/', '_').rstrip('=')
        for text in (encoded, plain, url_safe):
            with self.subTest(text=text[:60]):
                entries, skipped = otp.parse_migration(text)
                self.assertEqual(skipped, 0)
                self.assertEqual(otp.decode_secret(entries[0]['secret']), secret)

    def test_no_accounts_is_an_empty_list(self):
        """資料解得開、但裡面一個帳戶都沒有：回傳空清單（由畫面說明）。"""
        text = 'otpauth-migration://offline?data=' + quote(base64.b64encode(number_field(2, 1)).decode(), safe='')
        self.assertEqual(otp.parse_migration(text), ([], 0))

    def test_damaged_data_is_refused(self):
        """資料被截斷、不是 Base64、沒有 data、太大：都說明要重新匯出。"""
        good = migration_text([migration_account(RAW_SECRET, '主帳號', 'RO')], encode=False)
        data = good.split('data=')[1]
        cut = base64.b64encode(base64.b64decode(data)[:9]).decode()
        huge = base64.b64encode(b'\x00' * (otp.MAX_MIGRATION_BYTES * 2)).decode()
        for text in ('otpauth-migration://offline?data=' + cut, 'otpauth-migration://offline?data=%%%',
                     'otpauth-migration://offline?data=', 'otpauth-migration://offline',
                     'otpauth-migration://offline?data=' + huge, 'otpauth-migration://offline?data=AAAA'):
            with self.subTest(text=text[:50]):
                with self.assertRaises(otp.OtpError) as stopped:
                    otp.parse_migration(text)
                self.assertIn('重新匯出', str(stopped.exception))

    def test_other_text_is_not_migration_data(self):
        """不是 otpauth-migration 開頭的文字不當成匯出資料。"""
        with self.assertRaises(otp.OtpError):
            otp.parse_migration('otpauth://totp/x?secret=' + SECRET)


class ParseTextTest(unittest.TestCase):
    """parse_text：依文字的開頭決定用哪一種解讀方式。"""

    def test_three_kinds_of_input(self):
        """金鑰本身、otpauth://、otpauth-migration:// 都接受。"""
        self.assertEqual(otp.parse_text('  ' + SECRET.lower() + '  '), ([otp.make_entry(SECRET)], 0))
        entries, skipped = otp.parse_text('otpauth://totp/x?secret=' + SECRET)
        self.assertEqual((entries[0]['secret'], skipped), (SECRET, 0))
        entries, skipped = otp.parse_text(two_account_text())
        self.assertEqual((len(entries), skipped), (2, 1))

    def test_other_links_are_refused(self):
        """別的網址說明這不是 OTP 的設定。"""
        with self.assertRaises(otp.OtpError) as stopped:
            otp.parse_text('https://example.com/?secret=' + SECRET)
        self.assertIn('不是 OTP', str(stopped.exception))


# ---------------------------------------------------------------------------
# otp.py：讀 QR 碼
# ---------------------------------------------------------------------------

class QrTest(unittest.TestCase):
    """從圖片讀 QR 碼（真的用 zxing-cpp 產生 QR 碼再讀回來）。"""

    def test_clean_code_in_several_image_modes(self):
        """乾淨的 QR 碼：灰階、RGB、RGBA、調色盤、黑白的圖都讀得到。"""
        text = two_account_text()
        code = qr_image(text)
        for mode in ('L', 'RGB', 'RGBA', 'P', '1'):
            with self.subTest(mode=mode):
                self.assertEqual(otp.qr_texts(code.convert(mode)), [text])

    def test_phone_screenshot_and_photo(self):
        """手機截圖（深色背景、QR 碼只佔一部分）與拍歪、模糊的照片都讀得到。"""
        from PIL import ImageFilter
        text = two_account_text()
        shot = phone_screenshot(text)
        self.assertEqual(otp.qr_texts(shot), [text])
        photo = shot.resize((shot.width * 3 // 4, shot.height * 3 // 4)).rotate(7, expand=True, fillcolor=(60, 60, 60))
        self.assertEqual(otp.qr_texts(photo.filter(ImageFilter.GaussianBlur(1))), [text])

    def test_image_without_a_code(self):
        """圖片裡沒有 QR 碼：回傳空清單。"""
        self.assertEqual(otp.qr_texts(Image.new('RGB', (400, 300), (200, 200, 200))), [])

    def test_two_codes_in_one_image(self):
        """一張圖裡有兩個 QR 碼：兩段文字都讀到，同樣的文字不重複。"""
        first = qr_image('otpauth://totp/a?secret=' + SECRET)
        second = qr_image('otpauth://totp/b?secret=' + OTHER_SECRET)
        sheet = Image.new('L', (first.width + second.width + 120, max(first.height, second.height) + 80), 255)
        sheet.paste(first, (40, 40))
        sheet.paste(second, (first.width + 80, 40))
        self.assertEqual(sorted(otp.qr_texts(sheet)),
                         sorted(['otpauth://totp/a?secret=' + SECRET, 'otpauth://totp/b?secret=' + OTHER_SECRET]))
        twice = Image.new('L', (first.width * 2 + 120, first.height + 80), 255)
        twice.paste(first, (40, 40))
        twice.paste(first, (first.width + 80, 40))
        self.assertEqual(otp.qr_texts(twice), ['otpauth://totp/a?secret=' + SECRET])

    def test_big_image_is_shrunk_first(self):
        """長邊超過上限的圖先縮小再讀（這裡把上限調小來測），一樣讀得到。"""
        text = 'otpauth://totp/a?secret=' + SECRET
        big = qr_image(text, scale=12)
        with mock.patch.object(otp, 'MAX_QR_SIDE', big.width // 3):
            self.assertEqual(otp.qr_texts(big), [text])

    def test_missing_component_is_explained(self):
        """這台電腦沒有 zxing-cpp 時：說明可以改用貼文字的方式，不是看不懂的錯誤。"""
        with mock.patch.dict(sys.modules, {'zxingcpp': None}):
            with self.assertRaises(otp.OtpError) as stopped:
                otp.qr_texts(Image.new('L', (50, 50), 255))
        self.assertIn('貼上文字', str(stopped.exception))

    def test_reader_failure_is_explained(self):
        """讀 QR 碼的元件自己出錯時：換成看得懂的訊息。"""
        import zxingcpp
        with mock.patch.object(zxingcpp, 'read_barcodes', side_effect=RuntimeError('boom')):
            with self.assertRaises(otp.OtpError) as stopped:
                otp.qr_texts(Image.new('L', (50, 50), 255))
        self.assertIn('換一張', str(stopped.exception))


# ---------------------------------------------------------------------------
# otp.py 與建置設定的規則
# ---------------------------------------------------------------------------

class OtpSourceRulesTest(unittest.TestCase):
    """otp.py 原始碼本身的規則，以及打包設定有把新的東西帶上。"""

    @classmethod
    def setUpClass(cls):
        """讀進 otp.py 並解析成語法樹。"""
        cls.raw = (PROJECT / 'otp.py').read_bytes()
        cls.tree = ast.parse(cls.raw.decode('utf-8'))

    def test_utf8_without_bom_and_lf(self):
        """檔案是 UTF-8（沒有 BOM），換行一律是 LF。"""
        self.assertFalse(self.raw.startswith(b'\xef\xbb\xbf'))
        self.assertNotIn(b'\r', self.raw)

    def test_every_function_has_a_chinese_docstring(self):
        """每個函式與類別都有繁體中文的說明文字。"""
        missing = [node.name for node in ast.walk(self.tree)
                   if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not has_chinese(ast.get_docstring(node))]
        self.assertEqual(missing, [])

    def test_only_standard_library_and_the_qr_reader(self):
        """只匯入 Python 標準函式庫與 zxingcpp；zxingcpp 只在讀 QR 碼的函式裡匯入（用到才載入）。"""
        used = set()
        top_level = set()
        for node in ast.walk(self.tree):
            names = []
            if isinstance(node, ast.Import):
                names = [alias.name.split('.')[0] for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [(node.module or '').split('.')[0]]
            used.update(names)
            if node in self.tree.body:
                top_level.update(names)
        self.assertEqual(sorted(used - set(sys.stdlib_module_names)), ['zxingcpp'])
        self.assertNotIn('zxingcpp', top_level)

    def test_nothing_is_printed(self):
        """程式裡沒有 print（金鑰不可以被印出來）。"""
        calls = [node.lineno for node in ast.walk(self.tree)
                 if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'print']
        self.assertEqual(calls, [])

    def test_public_names_exist(self):
        """__all__ 列出的名稱都真的存在。"""
        for name in otp.__all__:
            self.assertTrue(hasattr(otp, name), name)

    def test_build_ships_the_module_and_names_the_qr_reader(self):
        """otp.py 在要附上的原始檔清單裡；打包參數點名了 otp 與 zxingcpp。"""
        self.assertIn('otp.py', build.SOURCE_FILES)
        args = [str(item) for item in build.pyinstaller_args()]
        hidden = [args[position + 1] for position, item in enumerate(args) if item == '--hidden-import']
        self.assertIn('otp', hidden)
        self.assertIn('zxingcpp', hidden)
        self.assertEqual(build.QR_MODULE, 'zxingcpp')

    def test_qr_reader_version_and_hash_are_pinned(self):
        """requirements-qr.txt 只有一個套件，寫死版本並附上 SHA-256；建置時用「核對雜湊」的方式安裝。"""
        self.assertEqual(build.QR_REQUIREMENTS, PROJECT / 'requirements-qr.txt')
        lines = [line.strip() for line in build.QR_REQUIREMENTS.read_text(encoding='utf-8').splitlines()
                 if line.strip() and not line.strip().startswith('#')]
        self.assertEqual(len(lines), 1)
        self.assertRegex(lines[0], r'^zxing-cpp==\d+(\.\d+)+( --hash=sha256:[0-9a-f]{64})+$')
        commands = []
        with mock.patch.object(build, 'run', side_effect=lambda *args: commands.append([str(a) for a in args])), \
                mock.patch.object(build, 'PY', PROJECT / 'no-such-python.exe'):
            build.prepare_venv()
        installs = [command for command in commands if str(build.QR_REQUIREMENTS) in command]
        self.assertEqual(len(installs), 1)
        self.assertIn('--require-hashes', installs[0])
        self.assertIn('--only-binary', installs[0])

    def test_installed_qr_reader_is_the_pinned_version(self):
        """這個環境裝的 zxing-cpp 就是 requirements-qr.txt 寫的那一版。"""
        from importlib import metadata
        text = build.QR_REQUIREMENTS.read_text(encoding='utf-8')
        self.assertIn('zxing-cpp==' + metadata.version('zxing-cpp') + ' ', text)


# ---------------------------------------------------------------------------
# 畫面測試共用的東西
# ---------------------------------------------------------------------------

def account_data():
    """測試用資料：三個帳號（有 OTP、沒有 OTP、OTP 內容壞掉），航空帳號是有 OTP 的那一個。"""
    return {
        'accounts': [
            {'name': '主帳號', 'login': 'cat01', 'password': 'pw-one', 'memo': '補師', 'otp_secret': SECRET,
             'extra': '舊版不認得的鍵'},
            {'name': '倉庫', 'login': 'cat02', 'password': 'pw-two', 'memo': ''},
            {'name': '壞掉的', 'login': 'cat03', 'password': 'pw-three', 'memo': '', 'otp_secret': '這不是金鑰'},
        ],
        'airline_account': '主帳號',
    }


class FakeClipboard:
    """假的剪貼簿：取代 Tk 讀寫剪貼簿的函式與「請 Windows 清空剪貼簿」，內容只存在這個物件裡。"""

    def __init__(self):
        """text 是目前的內容（None 表示空的或不是文字）；system_works 為 False 時模擬 Windows 清不掉。"""
        self.text = None
        self.system_works = True
        self.system_calls = 0
        self.tk_clears = 0

    def install(self, case):
        """把四個函式換成假的，測試結束時自動換回來。"""
        replacements = (
            (tk.Misc, 'clipboard_clear', lambda widget, **options: self._tk_clear()),
            (tk.Misc, 'clipboard_append', lambda widget, string, **options: self._append(string)),
            (tk.Misc, 'clipboard_get', lambda widget, **options: self._get()),
            (ro_notes, 'empty_system_clipboard', self._system_empty),
        )
        for owner, name, stub in replacements:
            patcher = mock.patch.object(owner, name, stub)
            patcher.start()
            case.addCleanup(patcher.stop)
        return self

    def _tk_clear(self):
        """Tk 的清除。"""
        self.tk_clears += 1
        self.text = None

    def _append(self, string):
        """Tk 的附加文字。"""
        self.text = (self.text or '') + string

    def _get(self):
        """Tk 的讀取：空的時候和真的一樣丟 TclError。"""
        if self.text is None:
            raise tk.TclError('CLIPBOARD selection doesn\'t exist or form "STRING" not defined')
        return self.text

    def _system_empty(self):
        """請 Windows 清空剪貼簿（假的）。"""
        self.system_calls += 1
        if not self.system_works:
            return False
        self.text = None
        return True


class OtpAppCase(TkCase):
    """建立有三個帳號的 App，時間固定在 NOW，剪貼簿換成假的。"""

    def setUp(self):
        """建立 App 與假的剪貼簿。"""
        super().setUp()
        self.clipboard = FakeClipboard().install(self)
        self.app = self.make_app(account_data())
        self.app.otp_now = lambda: NOW
        self.app.refresh_otp_display()

    def select(self, *positions):
        """選取帳號清單上的幾筆（用資料的位置），並更新下方的角色清單與右上角的 OTP。"""
        self.app.accounts_tree.selection_set([str(position) for position in positions])
        self.app.show_account_characters()

    def on_disk(self):
        """回傳目前資料檔裡的帳號清單。"""
        return self.read_file(ro_notes.VAULT)['accounts']

    def with_dialog(self, script):
        """按「設定 OTP」，視窗開著的時候執行 script(設定視窗物件)；回傳 setup_account_otp 的結果。"""
        def play(window):
            """取代「等視窗關閉」：照劇本操作。"""
            form = self.app.otp_dialog
            self.assertIsNotNone(form)
            self.assertIs(form.win, window)
            script(form)

        self.play_user(self.app, play)
        return self.app.setup_account_otp()


# ---------------------------------------------------------------------------
# 帳號管理與貓貓航空上的 OTP
# ---------------------------------------------------------------------------

class OtpDisplayTest(OtpAppCase):
    """帳號清單的 OTP 欄、右上角的驗證碼與倒數、計時。"""

    def test_list_marks_which_accounts_have_otp(self):
        """帳號清單多一欄「OTP」：設定好的是 ✓、沒有設定的空白、內容壞掉的是 ⚠；金鑰本身不出現在清單上。"""
        tree = self.app.accounts_tree
        self.assertEqual(list(tree['columns']), ['暱稱', '登入帳號', '角色數', 'OTP', '備註'])
        values = [tree.item(iid, 'values') for iid in ('0', '1', '2')]
        self.assertEqual([row[3] for row in values], ['✓', '', '⚠'])
        self.assertEqual([row[4] for row in values], ['補師', '', ''])
        for row in values:
            self.assertNotIn(SECRET, row)

    def test_toolbar_has_the_two_new_buttons(self):
        """帳號管理多了兩顆按鈕：工具列的「複製 OTP」（接在複製密碼後面），與標題列右邊的「設定 OTP」。"""
        labels = [widget.cget('text') for widget in ro_notes.walk_widgets(self.app.pages['帳號管理'])
                  if isinstance(widget, ro_notes.ttk.Button)]
        self.assertEqual(labels, ['設定 OTP', '新增帳號', '修改', '刪除', '複製帳號', '複製密碼', '複製 OTP'])

    def test_nothing_selected_shows_a_dash(self):
        """沒有選帳號：不顯示驗證碼，也不計時。"""
        badge = self.app.account_otp_badge
        self.select()
        self.assertEqual(badge.code.get(), '—')
        self.assertFalse(badge.active)
        self.assertEqual(badge.left.get(), '')

    def test_selected_account_shows_code_and_countdown(self):
        """選到有 OTP 的帳號：顯示現在的驗證碼（分成兩段）、剩下的秒數與進度條。"""
        badge = self.app.account_otp_badge
        self.select(0)
        self.assertEqual(badge.code.get(), '279 037')
        self.assertEqual(badge.left.get(), '10 秒')
        self.assertEqual(float(badge.bar.cget('value')), 10.0)
        self.assertEqual(float(badge.bar.cget('maximum')), 30.0)
        self.assertTrue(badge.active)

    def test_display_follows_the_clock(self):
        """時間往前走：倒數跟著少，換下一組時驗證碼跟著換。"""
        badge = self.app.account_otp_badge
        self.select(0)
        self.app.otp_now = lambda: NOW + 9
        self.app.otp_tick()
        self.assertEqual((badge.code.get(), badge.left.get()), ('279 037', '1 秒'))
        self.app.otp_now = lambda: NOW + 10
        self.app.otp_tick()
        self.assertEqual(badge.left.get(), '30 秒')
        self.assertEqual(badge.code.get(), otp.format_code(otp.code_at(otp.make_entry(SECRET), NOW + 10)))
        self.assertNotEqual(badge.code.get(), '279 037')

    def test_account_without_otp_or_with_broken_otp(self):
        """選到沒有設定（或內容壞掉）的帳號：顯示「未設定」。選取多個帳號：不顯示。"""
        badge = self.app.account_otp_badge
        for position in (1, 2):
            self.select(position)
            self.assertEqual(badge.code.get(), '未設定')
            self.assertFalse(badge.active)
        self.select(0, 1)
        self.assertEqual(badge.code.get(), '—')

    def test_timer_runs_only_while_something_is_shown(self):
        """有驗證碼在顯示時才排定下一次更新；沒有了就停。"""
        self.assertIsNotNone(self.app._otp_job)  # 航空帳號有 OTP
        self.app.data['airline_account'] = ''
        self.select()
        self.assertIsNone(self.app._otp_job)
        self.select(0)
        job = self.app._otp_job
        self.assertIsNotNone(job)
        self.app.refresh_otp_display()
        self.assertEqual(self.app._otp_job, job)  # 已經排了就不重複排

    def test_tick_is_scheduled_with_the_tick_interval(self):
        """下一次更新排在 OTP_TICK_MS 毫秒之後。"""
        self.app.data['airline_account'] = ''
        self.select()
        calls = []
        real_after = self.app.root.after
        self.app.root.after = lambda delay, *args: (calls.append(delay), real_after(delay, *args))[1]
        self.addCleanup(self.app.root.__dict__.pop, 'after', None)
        self.select(0)
        self.assertEqual(calls, [ro_notes.OTP_TICK_MS])
        self.assertLessEqual(ro_notes.OTP_TICK_MS, 1000)

    def test_closing_the_window_cancels_the_timers(self):
        """主視窗關掉時，還沒執行的計時工作都取消。"""
        self.select(0)
        self.app.copy_account(True)
        self.assertIsNotNone(self.app._otp_job)
        self.assertIsNotNone(self.app._clipboard_job)
        self.app.root.destroy()
        self.assertIsNone(self.app._otp_job)
        self.assertIsNone(self.app._clipboard_job)
        self.app.otp_tick()  # 視窗不在了也不會出錯

    def test_airline_tab_shows_the_airline_account_code(self):
        """貓貓航空：顯示航空帳號的驗證碼；換成沒有 OTP 的帳號顯示「未設定」；沒有航空帳號不顯示。"""
        badge = self.app.air_otp_badge
        self.assertEqual(badge.code.get(), '279 037')
        self.app.air_account.set('倉庫')
        self.app.air_changed()
        self.assertEqual(badge.code.get(), '未設定')
        self.app.data['airline_account'] = ''
        self.app.refresh_airline()
        self.assertEqual(badge.code.get(), '—')

    def test_copy_otp_of_the_selected_account(self):
        """「複製 OTP」：把現在的驗證碼（沒有空白）放進剪貼簿，排定 30 秒後清除，狀態列說明還剩幾秒。"""
        self.select(0)
        self.assertEqual(self.app.copy_account_otp(), CODE_NOW)
        self.assertEqual(self.clipboard.text, CODE_NOW)
        self.assertIsNotNone(self.app._clipboard_job)
        status = self.app.status.get()
        self.assertIn('OTP 驗證碼', status)
        self.assertIn('10 秒有效', status)
        self.assertIn('30 秒後會嘗試清除', status)
        self.assertEqual(self.dialogs.calls, [])

    def test_copy_otp_needs_exactly_one_account_with_otp(self):
        """沒有選、選了多個、選到沒有 OTP 的帳號：提示原因，剪貼簿不動。"""
        cases = (((), '請先選擇帳號'), ((0, 1), '請只選取一筆'), ((1,), '還沒有設定 OTP'), ((2,), '還沒有設定 OTP'))
        for positions, phrase in cases:
            with self.subTest(positions=positions):
                self.dialogs.calls.clear()
                self.select(*positions)
                self.assertIsNone(self.app.copy_account_otp())
                self.assertEqual(self.dialogs.kinds(), ['showinfo'])
                self.assertIn(phrase, self.dialogs.all_text())
                self.assertIsNone(self.clipboard.text)

    def test_copy_otp_of_the_airline_account(self):
        """貓貓航空的「複製 OTP」：複製航空帳號的驗證碼；沒有航空帳號或它沒有 OTP 時提示。"""
        self.assertEqual(self.app.copy_air_otp(), CODE_NOW)
        self.assertEqual(self.clipboard.text, CODE_NOW)
        self.clipboard.text = None
        self.app.data['airline_account'] = '倉庫'
        self.assertIsNone(self.app.copy_air_otp())
        self.assertIn('航空帳號還沒有設定 OTP', self.dialogs.all_text())
        self.dialogs.calls.clear()
        self.app.data['airline_account'] = '不存在'
        self.assertIsNone(self.app.copy_air_otp())
        self.assertIn('請先在帳號管理新增航空帳號', self.dialogs.all_text())
        self.assertIsNone(self.clipboard.text)

    def test_airline_tab_has_the_copy_otp_button(self):
        """貓貓航空的那一列多了「複製 OTP」。"""
        labels = [widget.cget('text') for widget in ro_notes.walk_widgets(self.app.pages['貓貓航空﹉∥'])
                  if isinstance(widget, ro_notes.ttk.Button)]
        for label in ('複製帳號', '複製密碼', '複製 OTP'):
            self.assertIn(label, labels)


class OtpSecrecyTest(OtpAppCase):
    """金鑰不外流：搜尋找不到、錯誤記錄會遮掉、一般的修改不會洗掉它。"""

    def test_search_never_matches_the_key(self):
        """全域搜尋不搜尋、也不顯示 OTP 金鑰。"""
        for query in (SECRET, SECRET[:10].lower(), '這不是金鑰'):
            with self.subTest(query=query):
                self.app.global_query.set(query)
                self.app.refresh_search()
                self.assertEqual(self.app.search_tree.get_children(), ())

    def test_error_log_masks_the_key(self):
        """錯誤記錄要遮掉的字串裡有 OTP 金鑰（一般的與存成一行 otpauth:// 的都有）。"""
        special = otp.to_stored(otp.make_entry(OTHER_SECRET, 8, 'SHA256'))
        self.app.data['accounts'][1]['otp_secret'] = special
        words = self.app.sensitive_strings()
        for word in (SECRET, special, OTHER_SECRET, 'pw-one', 'cat01', '這不是金鑰'):
            self.assertIn(word, words)
        text = ro_notes.redact('金鑰 ' + SECRET + ' 與 ' + OTHER_SECRET, words)
        self.assertNotIn(SECRET, text)
        self.assertNotIn(OTHER_SECRET, text)

    def test_editing_the_account_keeps_the_key(self):
        """用一般的「修改」改帳號（含改暱稱）：OTP 金鑰原樣保留（合併更新）。"""
        fields = {'name': '主帳號改名', 'login': 'cat01b', 'password': 'pw-new', 'memo': '法師'}
        self.assertIsNone(self.app.apply_account(fields, 0))
        saved = self.on_disk()[0]
        self.assertEqual(saved['otp_secret'], SECRET)
        self.assertEqual(saved['extra'], '舊版不認得的鍵')
        self.assertEqual(saved['name'], '主帳號改名')
        self.assertEqual(self.app.data['airline_account'], '主帳號改名')
        self.assertEqual(self.app.air_otp_badge.code.get(), '279 037')

    def test_account_form_does_not_show_the_key(self):
        """帳號表單的欄位沒有 OTP 金鑰（它只在「設定 OTP」視窗裡處理）。"""
        self.assertEqual([key for key, label in self.app.ACCOUNT_FIELDS], ['name', 'login', 'password', 'memo'])

    def test_key_survives_reopening_the_vault(self):
        """重新開檔（等於下次開程式）之後金鑰還在，開檔整理不會拿掉它。"""
        vault = ro_notes.Vault()
        self.assertTrue(vault.open(PASSWORD))
        self.assertEqual(vault.data['accounts'][0]['otp_secret'], SECRET)
        self.assertNotIn('otp_secret', vault.data['accounts'][1])

    def test_vault_file_does_not_contain_the_key_in_plain_text(self):
        """資料檔是加密的：檔案裡找不到金鑰的明文。"""
        raw = ro_notes.VAULT.read_bytes()
        self.assertNotIn(SECRET.encode(), raw)
        self.assertNotIn(b'otp_secret', raw)

    def test_settings_file_never_holds_secrets(self):
        """設定檔（不加密）裡沒有金鑰、密碼或驗證碼。"""
        self.select(0)
        self.app.copy_account_otp()
        self.app.toggle_topmost()
        text = ro_notes.settings_path().read_text(encoding='utf-8')
        for word in (SECRET, CODE_NOW, 'pw-one', 'otp'):
            self.assertNotIn(word, text)


# ---------------------------------------------------------------------------
# 「設定 OTP」視窗
# ---------------------------------------------------------------------------

class OtpDialogTest(OtpAppCase):
    """設定、更換、移除 OTP 金鑰。"""

    def test_needs_exactly_one_selected_account(self):
        """沒有選帳號、或選了多個：提示，不開視窗。"""
        for positions, phrase in (((), '請先選取要設定 OTP 的帳號'), ((0, 1), '請只選取一筆')):
            with self.subTest(positions=positions):
                self.dialogs.calls.clear()
                self.select(*positions)
                self.assertFalse(self.app.setup_account_otp())
                self.assertIn(phrase, self.dialogs.all_text())
                self.assertIsNone(self.app.otp_dialog)

    def test_paste_a_key_and_save(self):
        """貼上金鑰（有空白、小寫也可以）：預覽出現驗證碼；按「儲存」後寫進資料檔，清單出現 ✓。"""
        seen = {}

        def script(form):
            """貼上金鑰，看預覽，按儲存。"""
            seen['title'] = form.win.title()
            seen['before'] = form.preview.get()
            seen['masked'] = form.entry.cget('show')
            form.text.set(' gezd gnbv gy3t qojq gezd gnbv gy3t qojq ')
            seen['preview'] = form.preview.get()
            press(form.win, '儲存')

        self.select(1)
        self.assertTrue(self.with_dialog(script))
        self.assertEqual(seen['title'], '設定 OTP')
        self.assertEqual(seen['before'], ro_notes.OtpDialog.EMPTY_PREVIEW)
        self.assertEqual(seen['masked'], '●')
        self.assertIn('279 037', seen['preview'])
        self.assertIn('還有 10 秒', seen['preview'])
        self.assertEqual(self.on_disk()[1]['otp_secret'], SECRET)
        self.assertEqual(self.app.accounts_tree.item('1', 'values')[3], '✓')
        self.assertEqual(self.app.accounts_tree.selection(), ('1',))
        self.assertEqual(self.app.account_otp_badge.code.get(), '279 037')
        self.assertIn('已設定「倉庫」的 OTP', self.app.status.get())
        self.assertIsNone(self.app.otp_dialog)

    def test_first_key_needs_no_backup_and_touches_nothing_else(self):
        """帳號原本沒有金鑰：不必做操作前備份；帳號上只多 otp_secret 一個鍵，其他帳號不變。"""
        before = self.on_disk()
        self.select(1)
        self.assertTrue(self.with_dialog(lambda form: (form.text.set(OTHER_SECRET), form.submit())))
        after = self.on_disk()
        self.assertEqual(after[1], dict(before[1], otp_secret=OTHER_SECRET))
        self.assertEqual(after[0], before[0])
        self.assertEqual(after[2], before[2])
        self.assertEqual(self.backup_names('pre_*'), [])

    def test_otpauth_line_with_special_settings(self):
        """貼上 otpauth:// 的文字（8 位數、SHA256）：存成一行設定，驗證碼照那個設定算。"""
        line = 'otpauth://totp/RO:cat?secret=' + otp.encode_secret(b'12345678901234567890123456789012') \
            + '&algorithm=SHA256&digits=8'
        seen = {}

        def script(form):
            """貼上後看預覽再儲存。"""
            form.text.set(line)
            seen['preview'] = form.preview.get()
            form.submit()

        self.select(1)
        self.assertTrue(self.with_dialog(script))
        self.assertIn('9069 8825', seen['preview'])
        stored = self.on_disk()[1]['otp_secret']
        self.assertTrue(stored.startswith('otpauth://totp/?secret='))
        self.assertEqual(self.app.account_otp_badge.code.get(), '9069 8825')

    def test_wrong_key_keeps_the_dialog_open(self):
        """金鑰打錯：預覽的位置說明原因；按「儲存」不關視窗、不寫資料。"""
        seen = {}

        def script(form):
            """貼上打錯的金鑰再按儲存。"""
            form.text.set('JBSWY3DPEHPK3PX1')
            seen['preview'] = form.preview.get()
            seen['saved'] = form.submit()
            seen['error'] = form.error.get()
            seen['shown'] = bool(form.error_label.winfo_manager())
            seen['open'] = bool(form.win.winfo_exists())

        self.select(1)
        self.assertFalse(self.with_dialog(script))
        self.assertIn('不對的字元', seen['preview'])
        self.assertFalse(seen['saved'])
        self.assertIn('不對的字元', seen['error'])
        self.assertTrue(seen['shown'])
        self.assertTrue(seen['open'])
        self.assertNotIn('otp_secret', self.on_disk()[1])

    def test_saving_with_nothing_entered(self):
        """什麼都沒填就按「儲存」：說明要貼金鑰或讀 QR 圖片，並提到「移除 OTP」。"""
        seen = {}

        def script(form):
            """直接按儲存。"""
            seen['saved'] = form.submit()
            seen['error'] = form.error.get()

        self.select(0)
        self.assertFalse(self.with_dialog(script))
        self.assertFalse(seen['saved'])
        self.assertIn('移除 OTP', seen['error'])
        self.assertEqual(self.on_disk()[0]['otp_secret'], SECRET)

    def test_cancel_and_escape_change_nothing(self):
        """按「取消」：資料不變、不存檔、不備份。"""
        self.select(1)
        with mock.patch.object(self.app, 'save', wraps=self.app.save) as save:
            self.assertFalse(self.with_dialog(lambda form: (form.text.set(SECRET), press(form.win, '取消'))))
        save.assert_not_called()
        self.assertNotIn('otp_secret', self.on_disk()[1])
        self.assertEqual(self.backup_names('pre_*'), [])

    def test_show_checkbox_reveals_the_key(self):
        """勾「顯示」看得到金鑰，取消勾選遮回去。"""
        seen = []

        def script(form):
            """勾選再取消。"""
            form.reveal.set(True)
            form.toggle_reveal()
            seen.append(form.entry.cget('show'))
            form.reveal.set(False)
            form.toggle_reveal()
            seen.append(form.entry.cget('show'))

        self.select(1)
        self.with_dialog(script)
        self.assertEqual(seen, ['', '●'])

    def test_state_line_describes_the_account(self):
        """視窗最上面說明這個帳號目前的狀態；沒有金鑰的帳號「移除 OTP」不能按。"""
        seen = {}

        def script(form):
            """記下狀態文字與移除按鈕能不能按。"""
            seen[form.account['name']] = (form.state_text(), form.remove_button.instate(['disabled']), form.remove())

        for position in (0, 1, 2):
            self.select(position)
            self.dialogs.yesno_default = False
            self.with_dialog(script)
        self.assertIn('已經設定', seen['主帳號'][0])
        self.assertEqual(seen['主帳號'][1:], (False, False))
        self.assertIn('還沒有設定', seen['倉庫'][0])
        self.assertEqual(seen['倉庫'][1:], (True, False))
        self.assertIn('壞掉', seen['壞掉的'][0])
        self.assertFalse(seen['壞掉的'][1])

    def test_replacing_a_key_makes_a_backup_first(self):
        """更換金鑰：先做操作前備份（備份裡是舊的金鑰），再寫入新的。"""
        self.select(0)
        self.assertTrue(self.with_dialog(lambda form: (form.text.set(OTHER_SECRET), form.submit())))
        self.assertEqual(self.on_disk()[0]['otp_secret'], OTHER_SECRET)
        names = self.backup_names('pre_*')
        self.assertEqual(len(names), 1)
        self.assertIn('更換OTP', names[0])
        kept = self.read_file(ro_notes.AUTO_BACKUPS / names[0])['accounts'][0]
        self.assertEqual(kept['otp_secret'], SECRET)

    def test_saving_the_same_key_does_nothing(self):
        """存的金鑰和原本一樣：不存檔、不備份。"""
        self.select(0)
        with mock.patch.object(self.app, 'save', wraps=self.app.save) as save:
            self.assertFalse(self.with_dialog(lambda form: (form.text.set(SECRET.lower()), form.submit())))
        save.assert_not_called()
        self.assertEqual(self.backup_names('pre_*'), [])

    def test_remove_asks_first_and_makes_a_backup(self):
        """「移除 OTP」：先確認（說明手機不受影響、弄丟要重新申請）；確定後先備份再拿掉 otp_secret，其他的鍵還在。"""
        self.select(0)
        self.dialogs.yesno_default = True
        self.assertTrue(self.with_dialog(lambda form: press(form.win, '移除 OTP')))
        self.assertEqual(self.dialogs.kinds(), ['askyesno'])
        question = self.dialogs.all_text()
        self.assertIn('主帳號', question)
        self.assertIn('重新申請', question)
        saved = self.on_disk()[0]
        self.assertNotIn('otp_secret', saved)
        self.assertEqual(saved['extra'], '舊版不認得的鍵')
        self.assertEqual(saved['password'], 'pw-one')
        names = self.backup_names('pre_*')
        self.assertEqual(len(names), 1)
        self.assertIn('移除OTP', names[0])
        self.assertEqual(self.read_file(ro_notes.AUTO_BACKUPS / names[0])['accounts'][0]['otp_secret'], SECRET)
        self.assertEqual(self.app.accounts_tree.item('0', 'values')[3], '')
        self.assertEqual(self.app.air_otp_badge.code.get(), '未設定')
        self.assertIn('已移除「主帳號」的 OTP', self.app.status.get())

    def test_remove_can_be_declined(self):
        """確認時選「否」：視窗留著，金鑰還在。"""
        seen = {}

        def script(form):
            """按移除但反悔。"""
            seen['removed'] = form.remove()
            seen['open'] = bool(form.win.winfo_exists())

        self.select(0)
        self.dialogs.yesno_default = False
        self.assertFalse(self.with_dialog(script))
        self.assertEqual(seen, {'removed': False, 'open': True})
        self.assertEqual(self.on_disk()[0]['otp_secret'], SECRET)
        self.assertEqual(self.backup_names('pre_*'), [])

    def test_broken_key_can_be_removed_or_replaced(self):
        """內容壞掉的金鑰也可以移除（照樣先備份）。"""
        self.select(2)
        self.dialogs.yesno_default = True
        self.assertTrue(self.with_dialog(lambda form: form.remove()))
        self.assertNotIn('otp_secret', self.on_disk()[2])
        self.assertEqual(len(self.backup_names('pre_*')), 1)

    def test_preview_follows_the_clock_while_open(self):
        """視窗開著的時候，主程式的計時會順便更新這裡的驗證碼預覽。"""
        seen = {}

        def script(form):
            """貼上金鑰後讓時間往前走。"""
            form.text.set(SECRET)
            self.app.refresh_otp_display()
            seen['job'] = self.app._otp_job
            seen['first'] = form.preview.get()
            self.app.otp_now = lambda: NOW + 10
            self.app.otp_tick()
            seen['second'] = form.preview.get()
            form.cancel()

        self.app.data['airline_account'] = ''
        self.select(1)
        self.with_dialog(script)
        self.assertIsNotNone(seen['job'])
        self.assertIn('279 037', seen['first'])
        self.assertNotIn('279 037', seen['second'])
        self.assertIn('還有 30 秒', seen['second'])
        self.assertIsNone(self.app.otp_dialog)

    def test_pasting_migration_text_with_several_accounts(self):
        """直接把「轉移帳戶」的那一長串文字貼進金鑰欄也可以：有好幾個帳戶時一樣出現清單讓人選。"""
        seen = {}

        def script(form):
            """貼上文字、選第一個、儲存。"""
            form.text.set(two_account_text())
            seen['labels'] = list(form.choices.get(0, 'end'))
            seen['list_shown'] = bool(form.choices.winfo_manager())
            seen['note'] = form.note.get()
            form.choices.selection_set(0)
            form.refresh_preview()
            seen['preview'] = form.preview.get()
            form.submit()

        self.select(1)
        self.assertTrue(self.with_dialog(script))
        self.assertEqual(seen['labels'], ['RO：主帳號', 'Example：alice'])
        self.assertTrue(seen['list_shown'])
        self.assertNotIn('請把圖片刪掉', seen['note'])  # 不是從圖片讀的，不提醒刪圖
        self.assertIn('279 037', seen['preview'])
        self.assertEqual(self.on_disk()[1]['otp_secret'], SECRET)

    def test_apply_ignores_empty_or_pointless_results(self):
        """apply_account_otp：沒有結果、空的金鑰、移除本來就沒有的金鑰，都不做事。"""
        with mock.patch.object(self.app, 'save', wraps=self.app.save) as save:
            self.assertFalse(self.app.apply_account_otp(1, None))
            self.assertFalse(self.app.apply_account_otp(1, ('set', '')))
            self.assertFalse(self.app.apply_account_otp(1, ('remove', None)))
        save.assert_not_called()


class OtpDialogImageTest(OtpAppCase):
    """從 QR 碼圖片讀出金鑰（選圖檔、貼上截圖）。"""

    def save_image(self, image, name='qr.png'):
        """把圖片存到暫存資料夾，回傳路徑。"""
        path = self.base / name
        image.save(path)
        return path

    def fake_clipboard_image(self, content):
        """把「讀取剪貼簿圖片」換成回傳 content 的假函式。"""
        patcher = mock.patch.object(ro_notes.ImageGrab, 'grabclipboard', lambda: content)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_pick_a_screenshot_with_one_account(self):
        """選一張手機截圖（裡面一個帳戶）：金鑰欄自動填好（遮著）、說明讀到誰、提醒刪圖；儲存後寫入。"""
        text = migration_text([migration_account(RAW_SECRET, 'cat01', 'RO')])
        self.dialogs.open_path = str(self.save_image(phone_screenshot(text)))
        seen = {}

        def script(form):
            """按「選擇 QR 圖片」再儲存。"""
            press(form.win, '選擇 QR 圖片')
            seen['note'] = form.note.get()
            seen['note_shown'] = bool(form.note_label.winfo_manager())
            seen['list_shown'] = bool(form.choices.winfo_manager())
            seen['text'] = form.text.get()
            seen['masked'] = form.entry.cget('show')
            seen['preview'] = form.preview.get()
            press(form.win, '儲存')

        self.select(1)
        self.assertTrue(self.with_dialog(script))
        self.assertIn('RO：cat01', seen['note'])
        self.assertIn('請把圖片刪掉', seen['note'])
        self.assertTrue(seen['note_shown'])
        self.assertFalse(seen['list_shown'])
        self.assertEqual(seen['text'], SECRET)
        self.assertEqual(seen['masked'], '●')
        self.assertIn('279 037', seen['preview'])
        self.assertEqual(self.on_disk()[1]['otp_secret'], SECRET)
        self.assertIn('askopenfilename', self.dialogs.kinds())

    def test_several_accounts_must_be_chosen_from_the_list(self):
        """QR 碼裡有好幾個帳戶：出現清單；還沒選就按儲存會提示；選了第二個就存第二個的金鑰。"""
        self.dialogs.open_path = str(self.save_image(qr_image(two_account_text())))
        seen = {}

        def script(form):
            """讀圖、沒選就存、選第二個再存。"""
            self.assertTrue(form.pick_image())
            seen['labels'] = list(form.choices.get(0, 'end'))
            seen['list_shown'] = bool(form.choices.winfo_manager())
            seen['note'] = form.note.get()
            seen['text'] = form.text.get()
            seen['preview'] = form.preview.get()
            seen['early'] = form.submit()
            seen['error'] = form.error.get()
            form.choices.selection_set(1)
            form.refresh_preview()
            seen['picked_preview'] = form.preview.get()
            seen['saved'] = form.submit()

        self.select(1)
        self.assertTrue(self.with_dialog(script))
        self.assertEqual(seen['labels'], ['RO：主帳號', 'Example：alice'])
        self.assertTrue(seen['list_shown'])
        self.assertIn('讀到 2 個帳戶', seen['note'])
        self.assertIn('1 個帳戶是不支援的類型', seen['note'])
        self.assertEqual(seen['text'], '')
        self.assertIn('清單', seen['preview'])
        self.assertFalse(seen['early'])
        self.assertIn('清單', seen['error'])
        self.assertIn('驗證碼預覽', seen['picked_preview'])
        self.assertTrue(seen['saved'])
        self.assertEqual(self.on_disk()[1]['otp_secret'], otp.encode_secret(b'Hello!\xde\xad\xbe\xef'))

    def test_paste_a_screenshot_from_the_clipboard(self):
        """「貼上 QR 截圖」：讀剪貼簿裡的圖片（網站綁定時的 otpauth:// QR 碼也可以）。"""
        self.fake_clipboard_image(qr_image('otpauth://totp/RO:cat02?secret=' + OTHER_SECRET).convert('RGBA'))
        seen = {}

        def script(form):
            """按「貼上 QR 截圖」再儲存。"""
            press(form.win, '貼上 QR 截圖')
            seen['note'] = form.note.get()
            form.submit()

        self.select(1)
        self.assertTrue(self.with_dialog(script))
        self.assertIn('RO：cat02', seen['note'])
        self.assertEqual(self.on_disk()[1]['otp_secret'], OTHER_SECRET)

    def test_clipboard_holding_a_copied_file(self):
        """剪貼簿裡是「複製的圖片檔」：讀那個檔案。"""
        path = self.save_image(qr_image('otpauth://totp/x?secret=' + SECRET))
        self.fake_clipboard_image([str(path)])
        self.select(1)
        self.assertTrue(self.with_dialog(lambda form: (form.paste_image(), form.submit())))
        self.assertEqual(self.on_disk()[1]['otp_secret'], SECRET)

    def test_clipboard_without_an_image(self):
        """剪貼簿裡沒有圖片：提示要先複製圖片，視窗內容不變。"""
        self.fake_clipboard_image(None)
        seen = {}

        def script(form):
            """按「貼上 QR 截圖」。"""
            seen['result'] = form.paste_image()
            seen['entries'] = list(form.entries)

        self.select(1)
        self.assertFalse(self.with_dialog(script))
        self.assertEqual(seen, {'result': False, 'entries': []})
        self.assertIn('剪貼簿裡沒有圖片', self.dialogs.all_text())

    def test_no_file_chosen(self):
        """開檔視窗按了取消：什麼都不做。"""
        self.dialogs.open_path = ''
        seen = {}
        self.select(1)
        self.with_dialog(lambda form: seen.update(result=form.pick_image(), error=form.error.get()))
        self.assertEqual(seen, {'result': False, 'error': ''})

    def test_problems_with_the_image_are_explained(self):
        """圖片裡沒有 QR 碼、QR 碼不是 OTP、不是圖片檔、匯出資料損壞、全部不支援：各自說明原因，原本填的金鑰不變。"""
        blank = self.save_image(Image.new('RGB', (300, 300), (240, 240, 240)), 'blank.png')
        link = self.save_image(qr_image('https://example.com/'), 'link.png')
        not_image = self.base / 'notes.txt'
        not_image.write_text('這不是圖片', encoding='utf-8')
        broken = self.save_image(qr_image('otpauth-migration://offline?data=AAAA'), 'broken.png')
        only_hotp = self.save_image(
            qr_image(migration_text([migration_account(b'counter-based-key', 'x', 'y', kind=1)])), 'hotp.png')
        cases = ((blank, '找不到 QR 碼'), (link, '不是 OTP 的設定'), (not_image, '無法使用這張圖片'),
                 (broken, '重新匯出'), (only_hotp, '不支援的類型'), (self.base / 'missing.png', '無法使用這張圖片'))
        seen = []

        def script(form):
            """先貼好一把金鑰，再逐一讀有問題的圖片。"""
            form.text.set(OTHER_SECRET)
            for path, phrase in cases:
                self.dialogs.open_path = str(path)
                result = form.pick_image()
                seen.append((path.name, result, phrase in form.error.get(), bool(form.error_label.winfo_manager()),
                             form.text.get(), form.chosen() == otp.make_entry(OTHER_SECRET)))

        self.select(1)
        self.with_dialog(script)
        self.assertEqual(seen, [(path.name, False, True, True, OTHER_SECRET, True) for path, phrase in cases])

    def test_typing_after_reading_an_image_replaces_the_result(self):
        """讀完圖片之後又自己貼金鑰：以後來貼的為準，清單與刪圖的提醒收起來。"""
        self.dialogs.open_path = str(self.save_image(qr_image(two_account_text())))
        seen = {}

        def script(form):
            """讀圖後再貼金鑰。"""
            form.pick_image()
            form.text.set(OTHER_SECRET)
            seen['list_shown'] = bool(form.choices.winfo_manager())
            seen['note'] = form.note.get()
            form.submit()

        self.select(1)
        self.assertTrue(self.with_dialog(script))
        self.assertEqual(seen, {'list_shown': False, 'note': ''})
        self.assertEqual(self.on_disk()[1]['otp_secret'], OTHER_SECRET)

    def test_missing_qr_component_is_explained_in_the_dialog(self):
        """沒有讀 QR 碼的元件時：視窗裡說明可以改用貼文字的方式。"""
        self.dialogs.open_path = str(self.save_image(qr_image('otpauth://totp/x?secret=' + SECRET)))
        seen = {}

        def script(form):
            """在沒有 zxingcpp 的情況下讀圖。"""
            with mock.patch.dict(sys.modules, {'zxingcpp': None}):
                seen['result'] = form.pick_image()
            seen['error'] = form.error.get()

        self.select(1)
        self.with_dialog(script)
        self.assertFalse(seen['result'])
        self.assertIn('貼上文字', seen['error'])


class KeepOnScreenTest(unittest.TestCase):
    """keep_on_screen：子視窗變大之後，超出螢幕可用範圍的部分推回來（用假的視窗物件測，不開真的視窗）。"""

    class FakeWindow:
        """只提供 keep_on_screen 會用到的幾個方法的假視窗。"""

        def __init__(self, x, y, width, height):
            """x、y 是內容區左上角在螢幕上的位置；width、height 是內容需要的大小。"""
            self.box = (x, y, width, height)
            self.moved = []

        def update_idletasks(self):
            """假的：不用做事。"""

        def winfo_rootx(self):
            """內容區左邊的位置。"""
            return self.box[0]

        def winfo_rooty(self):
            """內容區上緣的位置。"""
            return self.box[1]

        def winfo_reqwidth(self):
            """內容需要的寬度。"""
            return self.box[2]

        def winfo_reqheight(self):
            """內容需要的高度。"""
            return self.box[3]

        def geometry(self, value):
            """記下被移到哪裡。"""
            self.moved.append(value)

    def place(self, window):
        """在 1920×1040 的可用範圍、外框 (8, 31) 的條件下執行 keep_on_screen。"""
        with mock.patch.object(ro_notes, 'work_area', return_value=(0, 0, 1920, 1040)),                 mock.patch.object(ro_notes, 'window_decor', return_value=(8, 31)):
            return ro_notes.keep_on_screen(window, object())

    def test_window_inside_the_screen_is_not_moved(self):
        """本來就在範圍內：不動。"""
        window = self.FakeWindow(508, 331, 600, 400)
        self.assertEqual(self.place(window), (500, 300))
        self.assertEqual(window.moved, [])

    def test_window_sticking_out_at_the_bottom_is_pushed_up(self):
        """變高之後下緣超出螢幕：往上推到剛好放得下，左右不動。"""
        window = self.FakeWindow(508, 531, 600, 700)
        self.assertEqual(self.place(window), (500, 1040 - (700 + 31 + 8)))
        self.assertEqual(window.moved, ['+500+301'])

    def test_window_sticking_out_at_the_right_is_pushed_left(self):
        """右緣超出螢幕：往左推；比螢幕還大時貼齊左上角。"""
        window = self.FakeWindow(1608, 131, 600, 400)
        self.assertEqual(self.place(window), (1920 - (600 + 16), 100))
        huge = self.FakeWindow(108, 131, 3000, 2000)
        self.assertEqual(self.place(huge), (0, 0))


# ---------------------------------------------------------------------------
# 30 秒後清除剪貼簿
# ---------------------------------------------------------------------------

class ClipboardClearTest(OtpAppCase):
    """複製密碼或 OTP 驗證碼之後，時間到了嘗試清除剪貼簿。"""

    def record_after(self):
        """記下之後每一次排定計時工作的毫秒數，回傳那個清單。"""
        calls = []
        real_after = self.app.root.after
        self.app.root.after = lambda delay, *args: (calls.append(delay), real_after(delay, *args))[1]
        self.addCleanup(self.app.root.__dict__.pop, 'after', None)
        return calls

    def test_delay_is_thirty_seconds(self):
        """設定值是 30 秒。"""
        self.assertEqual(ro_notes.CLIPBOARD_CLEAR_SECONDS, 30)

    def test_copying_a_password_schedules_the_clear(self):
        """複製密碼：放進剪貼簿、排定 30,000 毫秒後清除，狀態列說明會清除、也說明 Win+V 清不到。"""
        self.app.data['airline_account'] = ''
        self.select(1)
        calls = self.record_after()
        self.app.copy_account(True)
        self.assertEqual(self.clipboard.text, 'pw-two')
        self.assertEqual(calls, [30000])
        self.assertIsNotNone(self.app._clipboard_job)
        status = self.app.status.get()
        self.assertIn('已複製密碼', status)
        self.assertIn('30 秒後會嘗試清除', status)
        self.assertIn('Win+V', status)

    def test_copying_the_login_does_not_schedule_anything(self):
        """複製登入帳號：不排定清除，狀態列和以前一樣。"""
        self.select(1)
        self.app.copy_account(False)
        self.assertEqual(self.clipboard.text, 'cat02')
        self.assertIsNone(self.app._clipboard_job)
        self.assertEqual(self.app.status.get(), '已複製到剪貼簿（請留意其他程式可能讀取剪貼簿）')

    def test_time_up_clears_the_clipboard(self):
        """時間到、剪貼簿裡還是那段密碼：請 Windows 清空，狀態列說明已清除。"""
        self.select(1)
        self.app.copy_account(True)
        self.assertTrue(self.app.clear_copied_secret())
        self.assertIsNone(self.clipboard.text)
        self.assertEqual(self.clipboard.system_calls, 1)
        self.assertIsNone(self.app._clipboard_job)
        self.assertIsNone(self.app._copied_secret)
        self.assertIn('已清除剪貼簿裡的密碼', self.app.status.get())
        self.assertFalse(self.app.clear_copied_secret())  # 再叫一次不會做事

    def test_time_up_after_copying_an_otp(self):
        """OTP 驗證碼也一樣會清，狀態列說清掉的是 OTP 驗證碼。"""
        self.select(0)
        self.app.copy_account_otp()
        self.assertTrue(self.app.clear_copied_secret())
        self.assertIsNone(self.clipboard.text)
        self.assertIn('已清除剪貼簿裡的 OTP 驗證碼', self.app.status.get())

    def test_something_else_in_the_clipboard_is_left_alone(self):
        """使用者後來複製了別的文字：不清除、不動剪貼簿。"""
        self.select(1)
        self.app.copy_account(True)
        self.clipboard.text = '使用者後來複製的文字'
        status = self.app.status.get()
        self.assertFalse(self.app.clear_copied_secret())
        self.assertEqual(self.clipboard.text, '使用者後來複製的文字')
        self.assertEqual(self.clipboard.system_calls, 0)
        self.assertEqual(self.app.status.get(), status)

    def test_empty_or_non_text_clipboard_is_left_alone(self):
        """剪貼簿已經空了，或裡面不是文字（例如圖片）：不做事、不出錯。"""
        self.select(1)
        self.app.copy_account(True)
        self.clipboard.text = None
        self.assertFalse(self.app.clear_copied_secret())
        self.assertEqual(self.clipboard.system_calls, 0)

    def test_falls_back_to_tk_when_windows_refuses(self):
        """請 Windows 清空失敗時，改用 Tk 的清除。"""
        self.select(1)
        self.app.copy_account(True)
        self.clipboard.system_works = False
        clears = self.clipboard.tk_clears
        self.assertTrue(self.app.clear_copied_secret())
        self.assertIsNone(self.clipboard.text)
        self.assertEqual(self.clipboard.tk_clears, clears + 1)

    def test_copying_again_restarts_the_countdown(self):
        """30 秒內又複製一次密碼：前一個計時取消，只留最新的那一個。"""
        self.select(1)
        self.app.copy_account(True)
        first = self.app._clipboard_job
        self.select(0)
        self.app.copy_account(True)
        second = self.app._clipboard_job
        self.assertNotEqual(first, second)
        self.assertEqual(self.app._copied_secret, 'pw-one')
        self.assertNotIn(first, self.app.root.tk.call('after', 'info'))
        self.assertIn(second, self.app.root.tk.call('after', 'info'))

    def test_copying_the_login_cancels_a_pending_clear(self):
        """複製密碼之後又複製登入帳號：剪貼簿裡已經不是密碼，排定的清除取消，登入帳號不會被清掉。"""
        self.select(1)
        self.app.copy_account(True)
        self.app.copy_account(False)
        self.assertIsNone(self.app._clipboard_job)
        self.assertFalse(self.app.clear_copied_secret())
        self.assertEqual(self.clipboard.text, 'cat02')

    def test_empty_password_is_not_treated_as_a_secret(self):
        """密碼是空的：不排定清除。"""
        self.app.data['accounts'][1]['password'] = ''
        self.select(1)
        self.app.copy_account(True)
        self.assertIsNone(self.app._clipboard_job)

    def test_airline_password_is_cleared_too(self):
        """貓貓航空的「複製密碼」一樣會排定清除；「複製帳號」不會。"""
        self.app.copy_air(True)
        self.assertEqual(self.clipboard.text, 'pw-one')
        self.assertIsNotNone(self.app._clipboard_job)
        self.app.copy_air(False)
        self.assertEqual(self.clipboard.text, 'cat01')
        self.assertIsNone(self.app._clipboard_job)

    def test_closing_the_program_clears_a_pending_secret(self):
        """30 秒還沒到就關閉程式：關閉前先清掉剪貼簿裡的密碼。"""
        self.select(1)
        self.app.copy_account(True)
        self.app.on_close()
        self.assertIsNone(self.clipboard.text)
        self.assertEqual(self.clipboard.system_calls, 1)
        self.assertFalse(self.app.root.winfo_exists())

    def test_closing_the_program_leaves_other_content_alone(self):
        """關閉程式時剪貼簿裡已經是別的東西（或沒有複製過密碼）：不動剪貼簿。"""
        self.select(1)
        self.app.copy_account(True)
        self.clipboard.text = '別的'
        self.app.on_close()
        self.assertEqual(self.clipboard.text, '別的')
        self.assertEqual(self.clipboard.system_calls, 0)

    def test_timer_callback_really_fires(self):
        """排定的計時工作真的會執行清除（把等待時間縮成 1 毫秒來測）。"""
        self.select(1)
        with mock.patch.object(ro_notes, 'CLIPBOARD_CLEAR_SECONDS', 0.001):
            self.app.copy_account(True)
            deadline = 200
            while self.clipboard.text is not None and deadline:
                self.app.root.after(5)
                self.app.root.update()
                deadline -= 1
        self.assertIsNone(self.clipboard.text)
        self.assertEqual(self.clipboard.system_calls, 1)


class SystemClipboardTest(unittest.TestCase):
    """empty_system_clipboard：用假的 Windows 函式測，不碰真正的剪貼簿。"""

    def fake_user32(self, open_results):
        """建立假的 user32：OpenClipboard 依序回傳 open_results，其他函式回傳 1。"""
        user32 = mock.MagicMock()
        user32.OpenClipboard.side_effect = list(open_results)
        user32.EmptyClipboard.return_value = 1
        user32.CloseClipboard.return_value = 1
        return user32

    def run_with(self, user32):
        """把 ctypes.windll 換成只有這個 user32 的假物件，執行 empty_system_clipboard，回傳結果。"""
        import ctypes
        with mock.patch.object(ctypes, 'windll', mock.MagicMock(user32=user32), create=True), \
                mock.patch.object(ro_notes.sys, 'platform', 'win32'), \
                mock.patch.object(ro_notes.time, 'sleep'):
            return ro_notes.empty_system_clipboard()

    def test_opens_empties_and_closes(self):
        """正常情況：開啟、清空、關閉，各一次。"""
        user32 = self.fake_user32([1])
        self.assertTrue(self.run_with(user32))
        self.assertEqual(user32.OpenClipboard.call_count, 1)
        self.assertEqual(user32.EmptyClipboard.call_count, 1)
        self.assertEqual(user32.CloseClipboard.call_count, 1)

    def test_retries_while_another_program_holds_the_clipboard(self):
        """別的程式正開著剪貼簿：重試，開到了再清。"""
        user32 = self.fake_user32([0, 0, 1])
        self.assertTrue(self.run_with(user32))
        self.assertEqual(user32.OpenClipboard.call_count, 3)
        self.assertEqual(user32.CloseClipboard.call_count, 1)

    def test_gives_up_quietly(self):
        """一直開不了：回傳 False，不清、不關、不丟錯。"""
        user32 = self.fake_user32([0, 0, 0, 0, 0])
        self.assertFalse(self.run_with(user32))
        self.assertEqual(user32.EmptyClipboard.call_count, 0)
        self.assertEqual(user32.CloseClipboard.call_count, 0)

    def test_closes_even_when_emptying_fails(self):
        """清空時出錯：照樣關閉剪貼簿，回傳 False。"""
        user32 = self.fake_user32([1])
        user32.EmptyClipboard.side_effect = OSError('boom')
        self.assertFalse(self.run_with(user32))
        self.assertEqual(user32.CloseClipboard.call_count, 1)

    def test_other_systems_do_nothing(self):
        """不是 Windows：直接回傳 False。"""
        with mock.patch.object(ro_notes.sys, 'platform', 'darwin'):
            self.assertFalse(ro_notes.empty_system_clipboard())


class ClipboardGuardTest(DataCase):
    """測試的保險：沒有特別換成假的時，「請 Windows 清空剪貼簿」一被呼叫就讓測試失敗。"""

    def test_real_function_is_blocked_in_tests(self):
        """DataCase 與 TkCase 的測試裡，empty_system_clipboard 預設是擋掉的。"""
        with self.assertRaises(AssertionError):
            ro_notes.empty_system_clipboard()


# ---------------------------------------------------------------------------
# 視窗置頂
# ---------------------------------------------------------------------------

class TopmostTest(TkCase):
    """「視窗置頂」按鈕：主視窗與子視窗一起置頂，狀態記在設定檔。"""

    def setUp(self):
        """建立有一張表格的 App。"""
        super().setUp()
        data = account_data()
        data['tables'] = [{'name': '素材表', 'category': '未分類', 'columns': ['名稱', '數量'], 'rows': [['鐵礦', '3']]}]
        self.app = self.make_app(data)

    def saved_settings(self):
        """回傳設定檔目前的內容（還沒有檔案時是空的 dict）。"""
        path = ro_notes.settings_path()
        return json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}

    def test_off_by_default(self):
        """預設不置頂；按鈕在標題列，文字是「視窗置頂」。"""
        self.assertFalse(self.app.topmost)
        self.assertFalse(ro_notes.is_topmost(self.app.root))
        self.assertEqual(self.app.topmost_button.cget('text'), '視窗置頂')
        self.assertEqual(str(self.app.topmost_button.cget('style')) or 'TButton', 'TButton')
        self.assertNotIn('topmost', self.saved_settings())

    def test_button_turns_it_on_and_off(self):
        """按一下置頂（按鈕變成「✓ 視窗置頂」、換成按下的樣子、寫進設定檔、狀態列說明），再按一下取消。"""
        self.app.topmost_button.invoke()
        self.assertTrue(self.app.topmost)
        self.assertTrue(ro_notes.is_topmost(self.app.root))
        self.assertEqual(self.app.topmost_button.cget('text'), '✓ 視窗置頂')
        self.assertEqual(str(self.app.topmost_button.cget('style')), 'StyleOn.TButton')
        self.assertIs(self.saved_settings()['topmost'], True)
        self.assertIn('已開啟', self.app.status.get())
        self.app.topmost_button.invoke()
        self.assertFalse(self.app.topmost)
        self.assertFalse(ro_notes.is_topmost(self.app.root))
        self.assertEqual(self.app.topmost_button.cget('text'), '視窗置頂')
        self.assertEqual(str(self.app.topmost_button.cget('style')), 'TButton')
        self.assertIs(self.saved_settings()['topmost'], False)
        self.assertIn('已關閉', self.app.status.get())

    def test_other_settings_are_kept(self):
        """寫入置頂狀態時，設定檔裡其他的設定（清單排序）還在。"""
        self.app.sort_by('accounts', '暱稱')
        self.app.toggle_topmost()
        saved = self.saved_settings()
        self.assertEqual(saved['sort']['accounts'], ['暱稱', False])
        self.assertIs(saved['topmost'], True)

    def test_remembered_on_the_next_start(self):
        """上次開著置頂：下次開啟時自動置頂，按鈕也是開的樣子。"""
        self.app.toggle_topmost()
        again = ro_notes.App(self.make_window(), vault=self.app.vault)
        self.assertTrue(again.topmost)
        self.assertTrue(ro_notes.is_topmost(again.root))
        self.assertEqual(again.topmost_button.cget('text'), '✓ 視窗置頂')

    def test_odd_setting_values_mean_off(self):
        """設定檔裡的值不是 true（被改成文字、數字）時當成沒有置頂。"""
        for value in ('yes', 1, None, [True]):
            with self.subTest(value=value):
                ro_notes.save_settings({'topmost': value})
                app = ro_notes.App(self.make_window(), vault=self.app.vault)
                self.assertFalse(app.topmost)
                self.assertFalse(ro_notes.is_topmost(app.root))

    def test_unwritable_settings_still_take_effect(self):
        """設定檔寫不進去：置頂照樣生效，只是下次不會記得。"""
        with mock.patch.object(ro_notes, 'save_settings', return_value=False):
            self.assertTrue(self.app.toggle_topmost())
        self.assertTrue(ro_notes.is_topmost(self.app.root))

    def test_windows_opened_later_follow(self):
        """置頂之後才開的子視窗（表格視窗、表單、設定 OTP、搜尋結果清單）也是置頂的，不會被主視窗蓋住。"""
        self.app.toggle_topmost()
        editor = self.app.open_table_editor(self.app.data['tables'][0])
        self.addCleanup(self.destroy_window, editor.window)
        self.assertTrue(ro_notes.is_topmost(editor.window))
        form = ro_notes.FormDialog(self.app.root, '測試', [('name', '名稱')])
        self.addCleanup(self.destroy_window, form.win)
        self.assertTrue(ro_notes.is_topmost(form.win))
        dialog = ro_notes.OtpDialog(self.app, self.app.data['accounts'][0])
        self.addCleanup(self.destroy_window, dialog.win)
        self.assertTrue(ro_notes.is_topmost(dialog.win))
        self.app.global_query.set('主')
        self.app.show_search_popup()
        self.assertTrue(ro_notes.is_topmost(self.app.search_popup))

    def test_windows_already_open_follow_both_ways(self):
        """已經開著的子視窗：開置頂時一起置頂，關掉時一起取消。"""
        editor = self.app.open_table_editor(self.app.data['tables'][0])
        self.addCleanup(self.destroy_window, editor.window)
        self.assertFalse(ro_notes.is_topmost(editor.window))
        self.app.toggle_topmost()
        self.assertTrue(ro_notes.is_topmost(editor.window))
        self.assertTrue(ro_notes.is_topmost(self.app.search_popup))
        self.app.toggle_topmost()
        self.assertFalse(ro_notes.is_topmost(editor.window))
        self.assertFalse(ro_notes.is_topmost(self.app.search_popup))
        self.assertFalse(ro_notes.is_topmost(self.app.root))

    def test_windows_opened_while_off_are_not_topmost(self):
        """沒有置頂時開的子視窗不會置頂（和以前一樣）。"""
        form = ro_notes.FormDialog(self.app.root, '測試', [('name', '名稱')])
        self.addCleanup(self.destroy_window, form.win)
        self.assertFalse(ro_notes.is_topmost(form.win))
        self.assertFalse(ro_notes.follow_topmost(form.win, self.app.root))

    def test_helpers_survive_a_destroyed_window(self):
        """視窗已經關掉時，置頂的小工具回傳 False，不丟錯。"""
        window = tk.Toplevel(self.root)
        window.withdraw()
        other = tk.Toplevel(self.root)
        other.withdraw()
        self.addCleanup(self.destroy_window, other)
        window.destroy()
        self.assertFalse(ro_notes.is_topmost(window))
        self.assertFalse(ro_notes.set_topmost(window, True))
        self.assertFalse(ro_notes.follow_topmost(other, window))

    def test_header_has_the_four_buttons(self):
        """標題列右邊有四顆按鈕：視窗置頂、還原備份、備份資料、變更主密碼。"""
        labels = [widget.cget('text') for widget in ro_notes.walk_widgets(self.app.root)
                  if isinstance(widget, ro_notes.ttk.Button)]
        for label in ('視窗置頂', '還原備份', '備份資料', '變更主密碼'):
            self.assertEqual(labels.count(label), 1, label)


if __name__ == '__main__':
    unittest.main()
