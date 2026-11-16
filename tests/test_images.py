# -*- coding: utf-8 -*-
"""images.py 的自動化測試：開圖、縮小、編碼、解碼、角色照片、筆記圖片。

所有圖片都在記憶體裡用 Image.new 等方式產生；需要檔案路徑的測試只寫到暫存資料夾。
不匯入 Tkinter、不開任何視窗，也不讀寫 data/。
"""
import ast
import base64
import gc
import inspect
import io
import json
import os
import random
import struct
import sys
import tempfile
import unittest
import warnings
import zlib
from pathlib import Path
from unittest import mock

from PIL import Image, ImageFile, features

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import images  # noqa: E402

RED = (255, 0, 0)
BLUE = (0, 0, 255)
WHITE = (255, 255, 255)

# EXIF 方向標記值對應到「轉正」要做的動作（1 表示不用動）。
ORIENTATION_METHODS = {
    1: None,
    2: Image.Transpose.FLIP_LEFT_RIGHT,
    3: Image.Transpose.ROTATE_180,
    4: Image.Transpose.FLIP_TOP_BOTTOM,
    5: Image.Transpose.TRANSPOSE,
    6: Image.Transpose.ROTATE_270,
    7: Image.Transpose.TRANSVERSE,
    8: Image.Transpose.ROTATE_90,
}


def to_bytes(im, fmt, **options):
    """把圖片存成指定格式的位元組內容（只在記憶體裡）。"""
    buffer = io.BytesIO()
    im.save(buffer, format=fmt, **options)
    return buffer.getvalue()


def reopen(text):
    """不經過 images.decode，直接用 Pillow 讀回 base64 圖片；回傳（格式, 已載入的圖片）。"""
    raw = base64.b64decode(text, validate=True)
    im = Image.open(io.BytesIO(raw))
    fmt = im.format
    im.load()
    return fmt, im


def orientation_exif(value):
    """產生只含方向標記的 EXIF。"""
    exif = Image.Exif()
    exif[0x0112] = value
    return exif


def two_tone(size=(64, 32)):
    """左半紅、右半藍的 RGB 圖，用來看方向與縮放有沒有弄反。"""
    width, height = size
    im = Image.new('RGB', size, RED)
    im.paste(BLUE, (width // 2, 0, width, height))
    return im


def unique_pixels(size=(6, 4)):
    """相鄰像素顏色都不同、沒有任何對稱的小圖，用來做逐像素比對。"""
    width, height = size
    values = bytes(index % 251 for index in range(width * height * 3))
    return Image.frombytes('RGB', size, values)


def noise(size, seed=0):
    """固定亂數種子的雜訊圖：JPEG 最難壓縮的內容，用來估最壞情況的大小。"""
    width, height = size
    data = random.Random(seed).randbytes(width * height * 3)
    return Image.frombytes('RGB', size, data)


def fake_png_header(width, height):
    """只有檔頭、幾乎沒有像素資料的灰階 PNG：讀得到寬高，但真的解碼一定失敗。"""
    def chunk(kind, data):
        """組出一個 PNG 區塊（長度、類型、內容、檢查碼）。"""
        crc = zlib.crc32(kind + data) & 0xFFFFFFFF
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', crc)

    header = struct.pack('>IIBBBBB', width, height, 8, 0, 0, 0, 0)
    body = zlib.compress(b'\x00' * 16)
    return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', header) + chunk(b'IDAT', body) + chunk(b'IEND', b'')


def v24_loader(blob):
    """照 v2.4 載入筆記圖片的步驟讀圖（make_rich_window 第 545 行、insert_image 第 500～506 行）。

    只省略建立 Tk 圖片那一步。v2.4 會拒絕顯示時回傳 None，否則回傳預覽圖。
    """
    im = Image.open(io.BytesIO(base64.b64decode(blob)))
    if im.width * im.height > 22000000:
        return None
    im = im.convert('RGB')
    if len(blob) > 5_500_000:
        return None
    preview = im.copy()
    preview.thumbnail((720, 420), Image.Resampling.LANCZOS)
    return preview


class ImageTestCase(unittest.TestCase):
    """共用的檢查工具。"""

    def assert_near(self, pixel, expected, tolerance=8):
        """檢查像素顏色與預期值的差距在容許範圍內（JPEG 是有損壓縮，不會完全相同）。"""
        if isinstance(pixel, int):
            pixel = (pixel,)
        if isinstance(expected, int):
            expected = (expected,)
        self.assertEqual(len(pixel), len(expected), f'{pixel} 與 {expected} 的色版數不同')
        for got, want in zip(pixel, expected):
            self.assertLessEqual(abs(got - want), tolerance, f'{pixel} 與預期的 {expected} 差太多')

    def assert_base64_text(self, text):
        """檢查回傳值是不含換行的標準 base64 字串。"""
        self.assertIsInstance(text, str)
        self.assertTrue(text)
        self.assertNotIn('\n', text)
        self.assertEqual(base64.b64encode(base64.b64decode(text, validate=True)).decode('ascii'), text)


class ModuleRulesTest(ImageTestCase):
    """模組本身的規則：不碰 Tkinter、常數符合規格、每個函式都有中文說明。"""

    def test_only_pillow_and_standard_library_are_imported(self):
        """images.py 只匯入標準函式庫與 PIL，沒有 tkinter、ImageTk、ImageGrab。"""
        tree = ast.parse(Path(images.__file__).read_text(encoding='utf-8'))
        roots = set()
        pil_names = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    roots.add(alias.name.split('.')[0])
            elif isinstance(node, ast.ImportFrom):
                roots.add((node.module or '').split('.')[0])
                if (node.module or '').split('.')[0] == 'PIL':
                    pil_names.update(alias.name for alias in node.names)
        self.assertNotIn('tkinter', roots)
        self.assertEqual(roots - set(sys.stdlib_module_names), {'PIL'})
        self.assertFalse(pil_names & {'ImageTk', 'ImageGrab'})

    def test_limits_match_the_specification(self):
        """尺寸與品質常數與規格第 6、7.3 節一致。"""
        self.assertEqual(images.MAX_PIXELS, 40_000_000)
        self.assertEqual(images.PHOTO_MAX_SIDE, 1280)
        self.assertEqual(images.THUMB_MAX_SIDE, 320)
        self.assertEqual(images.NOTE_MAX_SIDE, 1600)
        self.assertEqual(images.NOTE_IMAGE_FORMAT, 'JPEG')
        self.assertEqual(images.NOTE_JPEG_QUALITY, 88)
        self.assertEqual(inspect.signature(images.encode_jpeg).parameters['quality'].default, 85)

    def test_public_interface_exists(self):
        """規格 7.3 列出的函式都存在而且可以呼叫。"""
        names = ['open_image', 'shrink', 'encode_jpeg', 'encode_png', 'decode',
                 'make_photo', 'fit_size', 'prepare_note_image']
        for name in names:
            with self.subTest(name=name):
                self.assertTrue(callable(getattr(images, name)))

    def test_too_large_error_is_a_value_error(self):
        """ImageTooLarge 是 ValueError 的一種，呼叫端只攔 ValueError 也接得到。"""
        self.assertTrue(issubclass(images.ImageTooLarge, ValueError))

    def test_every_function_has_a_chinese_docstring(self):
        """專案規則：每個函式與類別都要有中文說明。"""
        checked = 0
        for name, obj in vars(images).items():
            if not (inspect.isfunction(obj) or inspect.isclass(obj)):
                continue
            if obj.__module__ != images.__name__:
                continue
            checked += 1
            doc = obj.__doc__ or ''
            has_chinese = any('一' <= ch <= '鿿' for ch in doc)
            self.assertTrue(has_chinese, f'{name} 沒有中文說明')
        self.assertGreaterEqual(checked, 8)


class OpenImageTest(ImageTestCase):
    """open_image：來源種類、像素數上限、EXIF 方向、錯誤處理。"""

    def test_opens_png_bytes_without_changing_pixels(self):
        """從位元組開 PNG：尺寸、模式、像素都與原圖相同，而且已經完整載入。"""
        source = unique_pixels()
        im = images.open_image(to_bytes(source, 'PNG'))
        self.assertIsInstance(im, Image.Image)
        self.assertEqual(im.size, source.size)
        self.assertEqual(im.mode, 'RGB')
        self.assertEqual(im.tobytes(), source.tobytes())

    def test_opens_the_formats_offered_by_the_file_dialog(self):
        """選圖視窗列出的格式（PNG、JPEG、BMP、WebP）與 GIF 都開得起來。"""
        formats = ['PNG', 'JPEG', 'BMP', 'GIF']
        if features.check('webp'):
            formats.append('WEBP')
        for fmt in formats:
            with self.subTest(fmt=fmt):
                im = images.open_image(to_bytes(two_tone(), fmt))
                self.assertEqual(im.size, (64, 32))
                self.assert_near(im.convert('RGB').getpixel((8, 16)), RED, tolerance=12)
                self.assert_near(im.convert('RGB').getpixel((56, 16)), BLUE, tolerance=12)

    def test_animated_image_gives_its_first_frame(self):
        """動畫 GIF 只取第一格，後續流程（縮小、編碼）可以照常使用。"""
        first = Image.new('RGB', (48, 24), RED)
        second = Image.new('RGB', (48, 24), BLUE)
        data = to_bytes(first, 'GIF', save_all=True, append_images=[second], duration=100)
        im = images.open_image(data)
        self.assertEqual(im.size, (48, 24))
        self.assert_near(im.convert('RGB').getpixel((10, 10)), RED, tolerance=12)
        photo = images.decode(images.make_photo(im)['photo'])
        self.assert_near(photo.getpixel((10, 10)), RED, tolerance=12)

    def test_accepts_bytearray_and_memoryview(self):
        """bytearray 與 memoryview 也可以當來源。"""
        data = to_bytes(unique_pixels(), 'PNG')
        for wrapped in (bytearray(data), memoryview(data)):
            with self.subTest(kind=type(wrapped).__name__):
                self.assertEqual(images.open_image(wrapped).size, (6, 4))

    def test_opens_a_path_and_releases_the_file(self):
        """從路徑（str 與 Path）開圖；回傳後檔案已關閉，可以馬上刪除。"""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / '假照片.png'
            for source in (str(path), path):
                with self.subTest(kind=type(source).__name__):
                    path.write_bytes(to_bytes(two_tone(), 'PNG'))
                    im = images.open_image(source)
                    os.remove(path)
                    self.assertFalse(path.exists())
                    self.assertEqual(im.size, (64, 32))
                    self.assertEqual(im.getpixel((5, 5)), RED)

    def test_accepts_an_image_already_in_memory(self):
        """已經在記憶體裡的圖（例如剪貼簿截圖）也可以傳入，回傳的是另一個物件。"""
        source = two_tone()
        im = images.open_image(source)
        self.assertIsNot(im, source)
        self.assertEqual(im.size, source.size)
        self.assertEqual(im.tobytes(), source.tobytes())

    def test_keeps_the_original_mode(self):
        """RGBA、調色盤、灰階、CMYK 開啟後維持原本的色彩模式。"""
        cases = [
            ('RGBA', 'PNG', Image.new('RGBA', (8, 8), (10, 20, 30, 40))),
            ('P', 'PNG', Image.new('P', (8, 8), 3)),
            ('L', 'PNG', Image.new('L', (8, 8), 77)),
            ('LA', 'PNG', Image.new('LA', (8, 8), (77, 128))),
            ('CMYK', 'JPEG', Image.new('CMYK', (8, 8), (0, 255, 255, 0))),
            ('L', 'JPEG', Image.new('L', (8, 8), 77)),
        ]
        for mode, fmt, source in cases:
            with self.subTest(mode=mode, fmt=fmt):
                im = images.open_image(to_bytes(source, fmt))
                self.assertEqual(im.mode, mode)
                self.assertEqual(im.size, (8, 8))

    def test_applies_every_exif_orientation_losslessly(self):
        """PNG 帶 EXIF 方向 1～8：轉正後的像素與預期完全相同，方向標記也被移除。"""
        source = unique_pixels()
        for value, method in ORIENTATION_METHODS.items():
            with self.subTest(orientation=value):
                data = to_bytes(source, 'PNG', exif=orientation_exif(value))
                im = images.open_image(data)
                expected = source if method is None else source.transpose(method)
                self.assertEqual(im.size, expected.size)
                self.assertEqual(im.tobytes(), expected.tobytes())
                self.assertIn(im.getexif().get(0x0112), (None, 1))

    def test_applies_exif_orientation_for_jpeg(self):
        """JPEG 帶方向 6（手機直拍）：轉成直的，原本的左半（紅）跑到上面。"""
        data = to_bytes(two_tone(), 'JPEG', quality=95, exif=orientation_exif(6))
        im = images.open_image(data)
        self.assertEqual(im.size, (32, 64))
        self.assert_near(im.getpixel((16, 8)), RED)
        self.assert_near(im.getpixel((16, 56)), BLUE)
        self.assertIsNone(im.getexif().get(0x0112))

    def test_applies_exif_orientation_for_every_source_kind(self):
        """不論來源是位元組、檔案路徑還是記憶體裡的圖，方向標記都會被套用。"""
        source = unique_pixels()
        expected = source.transpose(Image.Transpose.ROTATE_270)
        data = to_bytes(source, 'PNG', exif=orientation_exif(6))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'rotated.png'
            path.write_bytes(data)
            sources = [
                ('bytes', data),
                ('str', str(path)),
                ('Path', path),
                ('Image', Image.open(io.BytesIO(data))),
            ]
            for label, origin in sources:
                with self.subTest(source=label):
                    im = images.open_image(origin)
                    self.assertEqual(im.size, expected.size)
                    self.assertEqual(im.tobytes(), expected.tobytes())

    def test_orientation_is_applied_only_once(self):
        """轉正過的圖再開一次不會再轉（TIFF 由 Pillow 自己轉正，也不會被轉兩次）。"""
        source = unique_pixels()
        expected = source.transpose(Image.Transpose.ROTATE_270)
        formats = ['PNG', 'TIFF']
        if features.check('webp'):
            formats.append('WEBP')
        for fmt in formats:
            with self.subTest(fmt=fmt):
                options = {'lossless': True} if fmt == 'WEBP' else {}
                data = to_bytes(source, fmt, exif=orientation_exif(6), **options)
                first = images.open_image(data)
                second = images.open_image(first)
                self.assertEqual(first.size, expected.size)
                self.assertEqual(first.tobytes(), expected.tobytes())
                self.assertEqual(second.tobytes(), expected.tobytes())

    def test_image_without_exif_is_not_rotated(self):
        """沒有 EXIF 的圖不會被轉動。"""
        im = images.open_image(to_bytes(two_tone(), 'PNG'))
        self.assertEqual(im.size, (64, 32))
        self.assertEqual(im.getpixel((5, 5)), RED)
        self.assertEqual(im.getpixel((60, 5)), BLUE)

    def test_too_many_pixels_is_rejected_before_decoding(self):
        """超過 4,000 萬像素：只讀檔頭就拒絕，完全沒有進入解碼。"""
        data = fake_png_header(8000, 5001)
        with mock.patch.object(ImageFile.ImageFile, 'load', side_effect=AssertionError('不應該解碼')) as load:
            with self.assertRaises(images.ImageTooLarge):
                images.open_image(data)
        load.assert_not_called()

    def test_pillow_bomb_warning_range_is_rejected_quietly(self):
        """約 1 億像素（Pillow 只會警告的範圍）：一樣拒絕，而且不漏出 Pillow 的警告。"""
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter('always')
            with self.assertRaises(images.ImageTooLarge):
                images.open_image(fake_png_header(10000, 10000))
        leaked = [w for w in caught if issubclass(w.category, Image.DecompressionBombWarning)]
        self.assertEqual(leaked, [])

    def test_pillow_bomb_error_range_is_a_value_error(self):
        """4 億像素（Pillow 直接丟錯的範圍）：轉成 ImageTooLarge，不漏出 Pillow 的例外型別。"""
        with self.assertRaises(images.ImageTooLarge):
            images.open_image(fake_png_header(20000, 20000))

    def test_pixel_limit_boundary(self):
        """剛好等於上限可以開，多一列就拒絕（把上限暫時調小來測，不必真的配置大圖）。"""
        with mock.patch.object(images, 'MAX_PIXELS', 100):
            ok = images.open_image(to_bytes(Image.new('RGB', (10, 10)), 'PNG'))
            self.assertEqual(ok.size, (10, 10))
            with self.assertRaises(images.ImageTooLarge):
                images.open_image(to_bytes(Image.new('RGB', (10, 11)), 'PNG'))
            with self.assertRaises(images.ImageTooLarge):
                images.open_image(Image.new('RGB', (11, 10)))

    def test_too_large_file_on_disk_is_released(self):
        """從路徑開到太大的圖：丟錯之後檔案也已關閉，可以刪除。"""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'huge.png'
            path.write_bytes(fake_png_header(9000, 9000))
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter('always')
                with self.assertRaises(images.ImageTooLarge):
                    images.open_image(path)
                gc.collect()
            unclosed = [w for w in caught if issubclass(w.category, ResourceWarning)]
            self.assertEqual(unclosed, [], '檔案應該由 open_image 自己關閉，而不是等資源回收')
            os.remove(path)
            self.assertFalse(path.exists())

    def test_non_image_content_is_a_value_error(self):
        """不是圖片的內容、空內容：丟 ValueError（但不是「太大」）。"""
        for data in (b'this is not an image', b'', b'\x89PNG\r\n\x1a\n'):
            with self.subTest(data=data):
                with self.assertRaises(ValueError) as caught:
                    images.open_image(data)
                self.assertNotIsInstance(caught.exception, images.ImageTooLarge)

    def test_truncated_image_is_a_value_error(self):
        """圖片檔只有前半段：丟 ValueError。"""
        data = to_bytes(noise((64, 64)), 'PNG')
        with self.assertRaises(ValueError) as caught:
            images.open_image(data[:len(data) // 2])
        self.assertNotIsInstance(caught.exception, images.ImageTooLarge)

    def test_header_only_image_within_limit_fails_as_corrupt(self):
        """尺寸在上限內但沒有像素資料：是「損毀」而不是「太大」。"""
        with self.assertRaises(ValueError) as caught:
            images.open_image(fake_png_header(100, 100))
        self.assertNotIsInstance(caught.exception, images.ImageTooLarge)

    def test_missing_or_non_image_file_is_a_value_error(self):
        """路徑不存在、或檔案不是圖片：丟 ValueError，檔案沒有被占用。"""
        with tempfile.TemporaryDirectory() as folder:
            missing = Path(folder) / '不存在.png'
            with self.assertRaises(ValueError):
                images.open_image(missing)
            with self.assertRaises(ValueError):
                images.open_image(str(missing))
            text_file = Path(folder) / 'note.txt'
            text_file.write_bytes(b'hello, not an image')
            with self.assertRaises(ValueError):
                images.open_image(text_file)
            os.remove(text_file)
            self.assertFalse(text_file.exists())

    def test_unsupported_source_type_is_a_value_error(self):
        """None、數字這類來源：丟 ValueError。"""
        for source in (None, 123, 4.5, ['a.png']):
            with self.subTest(source=source):
                with self.assertRaises(ValueError):
                    images.open_image(source)


class FitSizeTest(ImageTestCase):
    """fit_size：等比例放進框內、不放大。"""

    def test_wide_image_is_limited_by_width(self):
        """橫圖：寬度貼齊框。"""
        self.assertEqual(images.fit_size((1600, 900), (720, 420)), (720, 405))

    def test_tall_image_is_limited_by_height(self):
        """直圖：高度貼齊框。"""
        self.assertEqual(images.fit_size((900, 1600), (720, 420)), (236, 420))

    def test_small_image_is_not_enlarged(self):
        """比框小的圖維持原尺寸；剛好等於框也不變。"""
        self.assertEqual(images.fit_size((100, 50), (720, 420)), (100, 50))
        self.assertEqual(images.fit_size((720, 420), (720, 420)), (720, 420))
        self.assertEqual(images.fit_size((720, 10), (720, 420)), (720, 10))

    def test_extreme_ratio_keeps_at_least_one_pixel(self):
        """極端長寬比：短邊至少 1。"""
        self.assertEqual(images.fit_size((10000, 1), (100, 100)), (100, 1))
        self.assertEqual(images.fit_size((1, 10000), (100, 100)), (1, 100))

    def test_returns_plain_integers(self):
        """回傳值是兩個整數的 tuple；輸入是小數也可以。"""
        result = images.fit_size((1600.0, 900.0), (720.9, 420.2))
        self.assertEqual(result, (720, 405))
        self.assertIsInstance(result, tuple)
        self.assertTrue(all(type(value) is int for value in result))

    def test_never_exceeds_box_or_original_and_keeps_ratio(self):
        """各種尺寸組合：不超過框、不超過原圖、長寬比誤差在 1 像素內。"""
        sizes = [(1, 1), (7, 3), (320, 240), (1280, 720), (1920, 1080), (3000, 4000), (5000, 37), (33, 4999)]
        boxes = [(1, 1), (50, 50), (320, 320), (720, 420), (100, 900), (1600, 1600)]
        for size in sizes:
            for box in boxes:
                with self.subTest(size=size, box=box):
                    width, height = images.fit_size(size, box)
                    self.assertGreaterEqual(width, 1)
                    self.assertGreaterEqual(height, 1)
                    self.assertLessEqual(width, min(box[0], size[0]))
                    self.assertLessEqual(height, min(box[1], size[1]))
                    scale = min(1.0, box[0] / size[0], box[1] / size[1])
                    self.assertLessEqual(abs(width - size[0] * scale), 1.0)
                    self.assertLessEqual(abs(height - size[1] * scale), 1.0)

    def test_empty_box_is_treated_as_one_pixel(self):
        """框的邊長小於 1（視窗還沒排版）：當成 1，不丟錯。"""
        self.assertEqual(images.fit_size((50, 50), (0, 0)), (1, 1))
        self.assertEqual(images.fit_size((50, 50), (-20, 300)), (1, 1))

    def test_invalid_size_is_a_value_error(self):
        """圖片尺寸不是正數、或根本不是（寬, 高）：丟 ValueError。"""
        bad_sizes = [(0, 10), (10, 0), (-1, 5), None, (5,), 'ab', (float('inf'), 3)]
        for size in bad_sizes:
            with self.subTest(size=size):
                with self.assertRaises(ValueError):
                    images.fit_size(size, (100, 100))
        with self.assertRaises(ValueError):
            images.fit_size((10, 10), None)


class ShrinkTest(ImageTestCase):
    """shrink：等比例縮小、不放大、不改動原圖。"""

    def test_landscape_portrait_and_square(self):
        """橫圖、直圖、正方形：長邊剛好等於上限，另一邊照比例。"""
        cases = [((2600, 1300), (1280, 640)), ((1300, 2600), (640, 1280)), ((2000, 2000), (1280, 1280)),
                 ((4000, 3000), (1280, 960))]
        for size, expected in cases:
            with self.subTest(size=size):
                self.assertEqual(images.shrink(Image.new('RGB', size), 1280).size, expected)

    def test_never_enlarges(self):
        """比上限小或剛好等於上限：尺寸與像素不變，但回傳的是複本。"""
        for size in ((64, 32), (1280, 100), (100, 1280)):
            with self.subTest(size=size):
                source = two_tone(size)
                out = images.shrink(source, 1280)
                self.assertIsNot(out, source)
                self.assertEqual(out.size, size)
                self.assertEqual(out.mode, source.mode)
                self.assertEqual(out.tobytes(), source.tobytes())

    def test_does_not_modify_the_input(self):
        """縮小後原圖的尺寸、模式、內容都沒變。"""
        source = two_tone((400, 200))
        before = source.tobytes()
        out = images.shrink(source, 100)
        self.assertEqual(out.size, (100, 50))
        self.assertEqual(source.size, (400, 200))
        self.assertEqual(source.tobytes(), before)

    def test_keeps_the_picture_the_right_way_round(self):
        """縮小後左邊還是紅、右邊還是藍。"""
        out = images.shrink(two_tone((400, 200)), 100)
        self.assert_near(out.getpixel((10, 25)), RED)
        self.assert_near(out.getpixel((90, 25)), BLUE)

    def test_extreme_ratio_keeps_at_least_one_pixel(self):
        """極細長的圖縮小後短邊至少 1。"""
        self.assertEqual(images.shrink(Image.new('RGB', (3000, 2)), 1280).size, (1280, 1))
        self.assertEqual(images.shrink(Image.new('RGB', (2, 3000)), 1280).size, (1, 1280))

    def test_modes_after_resizing(self):
        """縮小後的色彩模式：RGB／RGBA／L／LA 不變，其他轉成適合取樣的模式。"""
        keyed = Image.new('P', (200, 100), 0)
        keyed.info['transparency'] = 0
        cases = [
            (Image.new('RGB', (200, 100)), 'RGB'),
            (Image.new('RGBA', (200, 100)), 'RGBA'),
            (Image.new('L', (200, 100)), 'L'),
            (Image.new('LA', (200, 100)), 'LA'),
            (Image.new('P', (200, 100)), 'RGB'),
            (keyed, 'RGBA'),
            (Image.new('1', (200, 100), 1), 'L'),
            (Image.new('CMYK', (200, 100)), 'RGB'),
            (Image.new('I;16', (200, 100)), 'L'),
            (Image.new('I', (200, 100)), 'L'),
        ]
        for source, expected in cases:
            with self.subTest(mode=source.mode, keyed='transparency' in source.info):
                out = images.shrink(source, 100)
                self.assertEqual(out.size, (100, 50))
                self.assertEqual(out.mode, expected)

    def test_transparency_survives_resizing(self):
        """RGBA 縮小後透明的地方還是透明、不透明的地方還是不透明。"""
        source = Image.new('RGBA', (200, 100), (255, 0, 0, 0))
        source.paste((0, 0, 255, 255), (100, 0, 200, 100))
        out = images.shrink(source, 100)
        self.assertEqual(out.getpixel((10, 25))[3], 0)
        self.assertEqual(out.getpixel((90, 25))[3], 255)

    def test_palette_image_is_resampled_smoothly(self):
        """調色盤圖縮小時有做平滑取樣（黑白相間的直條縮一半會變成灰色，而不是純黑或純白）。"""
        source = Image.new('P', (200, 200), 0)
        source.putpalette([0, 0, 0, 255, 255, 255])
        for x in range(1, 200, 2):
            source.paste(1, (x, 0, x + 1, 200))
        out = images.shrink(source, 100)
        self.assertEqual(out.mode, 'RGB')
        red, green, blue = out.getpixel((50, 50))
        self.assertTrue(60 < red < 195, f'中間應該是灰色，實際是 {red}')
        self.assertEqual(red, green)
        self.assertEqual(green, blue)

    def test_invalid_max_side_is_a_value_error(self):
        """上限不是正整數：丟 ValueError。"""
        source = Image.new('RGB', (10, 10))
        for bad in (0, -5, 'abc', None, float('inf')):
            with self.subTest(max_side=bad):
                with self.assertRaises(ValueError):
                    images.shrink(source, bad)


class EncodeJpegTest(ImageTestCase):
    """encode_jpeg：base64 的 JPEG、透明鋪白、各種色彩模式。"""

    def test_returns_base64_jpeg_in_rgb(self):
        """回傳 base64 字串，內容是同尺寸的 RGB JPEG。"""
        text = images.encode_jpeg(two_tone())
        self.assert_base64_text(text)
        fmt, im = reopen(text)
        self.assertEqual(fmt, 'JPEG')
        self.assertEqual(im.mode, 'RGB')
        self.assertEqual(im.size, (64, 32))
        self.assert_near(im.getpixel((8, 16)), RED)
        self.assert_near(im.getpixel((56, 16)), BLUE)

    def test_transparent_background_becomes_white(self):
        """全透明的地方變白色（而不是黑色或底下藏的顏色），不透明的地方顏色不變。"""
        source = Image.new('RGBA', (64, 32), (255, 0, 0, 0))
        source.paste((0, 0, 255, 255), (32, 0, 64, 32))
        _, im = reopen(images.encode_jpeg(source, 95))
        self.assert_near(im.getpixel((8, 16)), WHITE)
        self.assert_near(im.getpixel((56, 16)), BLUE)

    def test_half_transparent_is_blended_with_white(self):
        """半透明的黑色鋪在白底上變成中間的灰色。"""
        source = Image.new('RGBA', (32, 32), (0, 0, 0, 128))
        _, im = reopen(images.encode_jpeg(source, 95))
        self.assert_near(im.getpixel((16, 16)), (127, 127, 127), tolerance=6)

    def test_palette_transparency_becomes_white(self):
        """調色盤圖的透明色（GIF、PNG8 常見）也鋪成白色。"""
        source = Image.new('P', (32, 32), 0)
        source.putpalette([200, 0, 0, 0, 0, 200])
        source.paste(1, (16, 0, 32, 32))
        source.info['transparency'] = 0
        _, im = reopen(images.encode_jpeg(source, 95))
        self.assert_near(im.getpixel((4, 16)), WHITE)
        self.assert_near(im.getpixel((28, 16)), (0, 0, 200))

    def test_grey_with_alpha_becomes_white(self):
        """帶透明的灰階（LA）一樣鋪白。"""
        _, im = reopen(images.encode_jpeg(Image.new('LA', (16, 16), (0, 0))))
        self.assertEqual(im.mode, 'RGB')
        self.assert_near(im.getpixel((8, 8)), WHITE)

    def test_every_input_mode_can_be_encoded(self):
        """各種色彩模式都能編碼，輸出一律是 RGB，顏色大致正確。"""
        cases = [
            (Image.new('RGB', (16, 16), RED), RED),
            (Image.new('L', (16, 16), 200), (200, 200, 200)),
            (Image.new('1', (16, 16), 1), WHITE),
            (Image.new('CMYK', (16, 16), (0, 255, 255, 0)), RED),
            (Image.new('I;16', (16, 16), 65535), WHITE),
            (Image.new('I', (16, 16), 70000), WHITE),
            (Image.new('F', (16, 16), 300.0), WHITE),
            (Image.new('P', (16, 16), 0), (0, 0, 0)),
            (Image.new('RGB', (16, 16), RED).convert('YCbCr'), RED),
            (Image.new('RGB', (16, 16), RED).convert('HSV'), RED),
            (Image.new('RGB', (16, 16), WHITE).convert('LAB'), WHITE),
        ]
        for source, expected in cases:
            with self.subTest(mode=source.mode):
                fmt, im = reopen(images.encode_jpeg(source, 95))
                self.assertEqual(fmt, 'JPEG')
                self.assertEqual(im.mode, 'RGB')
                self.assertEqual(im.size, (16, 16))
                self.assert_near(im.getpixel((8, 8)), expected, tolerance=12)

    def test_quality_changes_the_size(self):
        """品質越低檔案越小；預設值等於 85。"""
        source = noise((128, 128))
        low = images.encode_jpeg(source, 30)
        high = images.encode_jpeg(source, 95)
        self.assertLess(len(low), len(high))
        self.assertEqual(images.encode_jpeg(source), images.encode_jpeg(source, 85))

    def test_invalid_quality_is_a_value_error(self):
        """品質不在 1～100：丟 ValueError。"""
        for bad in (0, 101, -3, 'high', None):
            with self.subTest(quality=bad):
                with self.assertRaises(ValueError):
                    images.encode_jpeg(Image.new('RGB', (8, 8)), bad)

    def test_does_not_modify_the_input(self):
        """編碼後原圖的模式、附帶資訊、像素都沒變。"""
        source = Image.new('RGBA', (16, 16), (1, 2, 3, 4))
        source.info['keep'] = 'me'
        plain = Image.new('RGB', (16, 16), RED)
        plain.info['keep'] = 'me'
        for im in (source, plain):
            with self.subTest(mode=im.mode):
                before = im.tobytes()
                images.encode_jpeg(im)
                self.assertEqual(im.info, {'keep': 'me'})
                self.assertEqual(im.tobytes(), before)

    def test_metadata_is_not_copied(self):
        """EXIF、註解、色彩描述檔都不會跟著寫進輸出（避免把相機或位置資訊存進資料檔）。"""
        exif = Image.Exif()
        exif[0x010F] = 'TestCameraMaker'
        data = to_bytes(two_tone(), 'JPEG', exif=exif, comment=b'private-comment', icc_profile=b'fake-icc-data' * 20)
        source = Image.open(io.BytesIO(data))
        source.load()
        self.assertIn('exif', source.info)
        self.assertIn('comment', source.info)
        self.assertIn('icc_profile', source.info)
        text = images.encode_jpeg(source)
        raw = base64.b64decode(text)
        _, im = reopen(text)
        for key in ('exif', 'comment', 'icc_profile'):
            self.assertNotIn(key, im.info)
        self.assertNotIn(b'TestCameraMaker', raw)
        self.assertNotIn(b'private-comment', raw)

    def test_too_wide_for_jpeg_is_a_value_error(self):
        """JPEG 單邊上限是 65,500：超過時丟 ValueError 而不是 Pillow 的內部錯誤；剛好等於上限可以編碼。"""
        with self.assertRaises(ValueError):
            images.encode_jpeg(Image.new('L', (65501, 1)))
        with self.assertRaises(ValueError):
            images.encode_jpeg(Image.new('L', (1, 65501)))
        _, im = reopen(images.encode_jpeg(Image.new('L', (65500, 1), 255)))
        self.assertEqual(im.size, (65500, 1))


class EncodePngTest(ImageTestCase):
    """encode_png：base64 的 PNG、無失真。"""

    def test_lossless_round_trip(self):
        """RGB、RGBA、灰階、1 位元：存成 PNG 再讀回，模式與像素完全相同。"""
        rgba = Image.new('RGBA', (16, 8), (10, 20, 30, 0))
        rgba.paste((200, 100, 50, 255), (8, 0, 16, 8))
        cases = [unique_pixels(), rgba, Image.new('L', (8, 8), 99), Image.new('LA', (8, 8), (50, 60)),
                 Image.new('1', (8, 8), 1), Image.new('I;16', (8, 8), 40000)]
        for source in cases:
            with self.subTest(mode=source.mode):
                text = images.encode_png(source)
                self.assert_base64_text(text)
                fmt, im = reopen(text)
                self.assertEqual(fmt, 'PNG')
                self.assertEqual(im.mode, source.mode)
                self.assertEqual(im.size, source.size)
                self.assertEqual(im.tobytes(), source.tobytes())

    def test_palette_image_keeps_its_colours(self):
        """調色盤圖存成 PNG 後顏色不變。"""
        source = Image.new('P', (16, 16), 0)
        source.putpalette([200, 0, 0, 0, 0, 200])
        source.paste(1, (8, 0, 16, 16))
        fmt, im = reopen(images.encode_png(source))
        self.assertEqual(fmt, 'PNG')
        self.assertEqual(im.convert('RGB').tobytes(), source.convert('RGB').tobytes())

    def test_palette_transparency_is_kept_as_alpha(self):
        """調色盤圖的透明色存成 PNG 後還是透明。"""
        source = Image.new('P', (16, 16), 0)
        source.putpalette([200, 0, 0, 0, 0, 200])
        source.paste(1, (8, 0, 16, 16))
        source.info['transparency'] = 0
        _, im = reopen(images.encode_png(source))
        rgba = im.convert('RGBA')
        self.assertEqual(rgba.getpixel((2, 8))[3], 0)
        self.assertEqual(rgba.getpixel((12, 8)), (0, 0, 200, 255))

    def test_modes_png_cannot_store_are_converted(self):
        """CMYK、32 位元灰階等 PNG 不支援的模式會先轉換，不會丟錯。"""
        cases = [
            (Image.new('CMYK', (8, 8), (0, 255, 255, 0)), 'RGB', RED),
            (Image.new('I', (8, 8), 70000), 'L', 255),
            (Image.new('F', (8, 8), 300.0), 'L', 255),
            (Image.new('RGB', (8, 8), RED).convert('YCbCr'), 'RGB', RED),
        ]
        for source, mode, expected in cases:
            with self.subTest(mode=source.mode):
                fmt, im = reopen(images.encode_png(source))
                self.assertEqual(fmt, 'PNG')
                self.assertEqual(im.mode, mode)
                self.assert_near(im.getpixel((4, 4)), expected, tolerance=3)

    def test_wide_range_grey_keeps_its_contrast(self):
        """32 位元灰階的數值超過 255 時按比例壓縮，明暗差別還在（不是全部變成白色）。"""
        source = Image.new('I', (16, 8), 60000)
        source.paste(30000, (0, 0, 8, 8))
        _, im = reopen(images.encode_png(source))
        self.assertEqual(im.mode, 'L')
        self.assert_near(im.getpixel((2, 4)), 127, tolerance=1)
        self.assertEqual(im.getpixel((12, 4)), 255)

    def test_metadata_is_not_copied_and_input_is_untouched(self):
        """EXIF 與色彩描述檔不會寫進輸出；原圖的附帶資訊也沒有被清掉。"""
        exif = Image.Exif()
        exif[0x010F] = 'TestCameraMaker'
        data = to_bytes(unique_pixels(), 'PNG', exif=exif, icc_profile=b'fake-icc-data' * 20)
        source = Image.open(io.BytesIO(data))
        source.load()
        self.assertIn('icc_profile', source.info)
        text = images.encode_png(source)
        self.assertIn('icc_profile', source.info)
        _, im = reopen(text)
        self.assertNotIn('icc_profile', im.info)
        self.assertEqual(len(im.getexif()), 0)
        self.assertNotIn(b'TestCameraMaker', base64.b64decode(text))


class DecodeTest(ImageTestCase):
    """decode：base64 轉回圖片與各種無效內容。"""

    def test_png_round_trip_is_exact(self):
        """encode_png → decode：像素完全相同。"""
        source = unique_pixels()
        im = images.decode(images.encode_png(source))
        self.assertIsInstance(im, Image.Image)
        self.assertEqual(im.mode, 'RGB')
        self.assertEqual(im.size, source.size)
        self.assertEqual(im.tobytes(), source.tobytes())

    def test_jpeg_round_trip_is_close(self):
        """encode_jpeg → decode：尺寸相同、顏色接近。"""
        im = images.decode(images.encode_jpeg(two_tone(), 95))
        self.assertEqual(im.mode, 'RGB')
        self.assertEqual(im.size, (64, 32))
        self.assert_near(im.getpixel((8, 16)), RED)
        self.assert_near(im.getpixel((56, 16)), BLUE)

    def test_accepts_bytes(self):
        """base64 內容以 bytes 傳入也可以。"""
        text = images.encode_png(unique_pixels())
        self.assertEqual(images.decode(text.encode('ascii')).size, (6, 4))

    def test_reads_an_image_block_written_by_v24(self):
        """v2.4 存的筆記圖片（RGB、optimize 的 PNG）可以原樣讀回。"""
        source = unique_pixels((12, 9))
        blob = base64.b64encode(to_bytes(source.convert('RGB'), 'PNG', optimize=True)).decode('ascii')
        im = images.decode(blob)
        self.assertEqual(im.size, (12, 9))
        self.assertEqual(im.tobytes(), source.tobytes())

    def test_tolerates_line_breaks_like_v24(self):
        """base64 中間有換行或空白時仍可讀取（v2.4 的 base64.b64decode 也是這樣）。"""
        text = images.encode_png(unique_pixels())
        wrapped = '\n'.join(text[i:i + 20] for i in range(0, len(text), 20)) + ' \r\n'
        self.assertEqual(images.decode(wrapped).tobytes(), unique_pixels().tobytes())

    def test_stored_image_is_shown_as_stored(self):
        """decode 不套用 EXIF 方向（存進資料檔的圖照原樣顯示）；open_image 才會轉正。"""
        data = to_bytes(two_tone(), 'JPEG', exif=orientation_exif(6))
        blob = base64.b64encode(data).decode('ascii')
        self.assertEqual(images.decode(blob).size, (64, 32))
        self.assertEqual(images.open_image(data).size, (32, 64))

    def test_result_is_fully_loaded(self):
        """回傳的圖已經完整載入，之後取像素不需要原始資料。"""
        im = images.decode(images.encode_png(two_tone()))
        self.assertEqual(im.getpixel((1, 1)), RED)
        self.assertEqual(im.copy().size, (64, 32))

    def test_invalid_base64_is_a_value_error(self):
        """不是 base64、長度不對、空字串、非字串：丟 ValueError。"""
        for bad in ('%%%not base64%%%', 'abc', '', '    ', '圖片', None, 12345, ['QUJD']):
            with self.subTest(value=bad):
                with self.assertRaises(ValueError):
                    images.decode(bad)

    def test_valid_base64_that_is_not_an_image_is_a_value_error(self):
        """base64 正確但內容不是圖片：丟 ValueError。"""
        for raw in (b'hello world, this is text', b'\x00' * 64, b'{"type": "image"}'):
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError) as caught:
                    images.decode(base64.b64encode(raw).decode('ascii'))
                self.assertNotIsInstance(caught.exception, images.ImageTooLarge)

    def test_truncated_image_data_is_a_value_error(self):
        """圖片資料被截斷：丟 ValueError。"""
        data = to_bytes(noise((64, 64)), 'JPEG')
        blob = base64.b64encode(data[:len(data) // 3]).decode('ascii')
        with self.assertRaises(ValueError):
            images.decode(blob)

    def test_too_many_pixels_is_rejected_before_decoding(self):
        """資料檔裡的圖若像素數超過上限：解碼前就拒絕。"""
        blob = base64.b64encode(fake_png_header(8000, 5001)).decode('ascii')
        with mock.patch.object(ImageFile.ImageFile, 'load', side_effect=AssertionError('不應該解碼')) as load:
            with self.assertRaises(images.ImageTooLarge):
                images.decode(blob)
        load.assert_not_called()


class MakePhotoTest(ImageTestCase):
    """make_photo：角色照片與縮圖（規格第 6 節的 photo、photo_thumb）。"""

    def test_returns_exactly_the_two_keys(self):
        """回傳的 dict 只有 photo 與 photo_thumb，都是 base64 的 JPEG，可以寫進 JSON。"""
        result = images.make_photo(two_tone((400, 200)))
        self.assertEqual(set(result), {'photo', 'photo_thumb'})
        for key in ('photo', 'photo_thumb'):
            with self.subTest(key=key):
                self.assert_base64_text(result[key])
                fmt, im = reopen(result[key])
                self.assertEqual(fmt, 'JPEG')
                self.assertEqual(im.mode, 'RGB')
        self.assertEqual(json.loads(json.dumps(result)), result)

    def test_large_picture_is_reduced_to_1280_and_320(self):
        """大圖：photo 長邊 1280、photo_thumb 長邊 320，比例不變。"""
        cases = [((4000, 3000), (1280, 960), (320, 240)), ((1500, 3000), (640, 1280), (160, 320)),
                 ((2000, 2000), (1280, 1280), (320, 320))]
        for size, photo_size, thumb_size in cases:
            with self.subTest(size=size):
                result = images.make_photo(Image.new('RGB', size, (120, 60, 30)))
                self.assertEqual(images.decode(result['photo']).size, photo_size)
                self.assertEqual(images.decode(result['photo_thumb']).size, thumb_size)

    def test_small_picture_is_never_enlarged(self):
        """比上限小的圖不放大：小圖兩份都維持原尺寸，中等的圖只有縮圖變小。"""
        tiny = images.make_photo(two_tone((200, 100)))
        self.assertEqual(images.decode(tiny['photo']).size, (200, 100))
        self.assertEqual(images.decode(tiny['photo_thumb']).size, (200, 100))
        medium = images.make_photo(two_tone((800, 600)))
        self.assertEqual(images.decode(medium['photo']).size, (800, 600))
        self.assertEqual(images.decode(medium['photo_thumb']).size, (320, 240))

    def test_thumbnail_shows_the_same_picture(self):
        """縮圖與大圖是同一張圖（左紅右藍沒有弄反），而且資料比較小。"""
        result = images.make_photo(two_tone((2000, 1000)))
        photo = images.decode(result['photo'])
        thumb = images.decode(result['photo_thumb'])
        self.assert_near(photo.getpixel((100, 300)), RED)
        self.assert_near(photo.getpixel((1180, 300)), BLUE)
        self.assert_near(thumb.getpixel((20, 80)), RED)
        self.assert_near(thumb.getpixel((300, 80)), BLUE)
        self.assertLess(len(result['photo_thumb']), len(result['photo']))

    def test_transparent_screenshot_gets_a_white_background(self):
        """透明背景的截圖：照片與縮圖的透明處都變白色。"""
        source = Image.new('RGBA', (2000, 1000), (0, 0, 0, 0))
        source.paste((0, 0, 255, 255), (1000, 0, 2000, 1000))
        result = images.make_photo(source)
        for key in ('photo', 'photo_thumb'):
            with self.subTest(key=key):
                im = images.decode(result[key])
                width, height = im.size
                self.assert_near(im.getpixel((width // 8, height // 2)), WHITE)
                self.assert_near(im.getpixel((width * 7 // 8, height // 2)), BLUE)

    def test_other_modes_are_accepted(self):
        """調色盤、CMYK、灰階的來源都能做成照片。"""
        for mode in ('P', 'CMYK', 'L', 'LA', '1'):
            with self.subTest(mode=mode):
                result = images.make_photo(Image.new(mode, (1600, 800)))
                self.assertEqual(images.decode(result['photo']).size, (1280, 640))
                self.assertEqual(images.decode(result['photo_thumb']).size, (320, 160))

    def test_leftover_exif_orientation_is_applied_once(self):
        """來源還帶著方向標記（沒經過 open_image）時會先轉正；經過 open_image 的不會再轉。"""
        data = to_bytes(two_tone((640, 320)), 'JPEG', quality=95, exif=orientation_exif(6))
        raw = Image.open(io.BytesIO(data))
        for label, source in (('raw', raw), ('opened', images.open_image(data))):
            with self.subTest(source=label):
                photo = images.decode(images.make_photo(source)['photo'])
                self.assertEqual(photo.size, (320, 640))
                self.assert_near(photo.getpixel((160, 80)), RED)
                self.assert_near(photo.getpixel((160, 560)), BLUE)

    def test_does_not_modify_the_input(self):
        """做照片不會改動來源圖。"""
        source = two_tone((1600, 800))
        before = source.tobytes()
        images.make_photo(source)
        self.assertEqual(source.size, (1600, 800))
        self.assertEqual(source.tobytes(), before)


class PrepareNoteImageTest(ImageTestCase):
    """prepare_note_image：筆記新圖（JPEG、品質 88、長邊 1600），而且 v2.4 讀得到。"""

    def test_returns_base64_jpeg_for_a_note_block(self):
        """回傳 base64 的 JPEG 字串，可以放進筆記圖片區塊並寫成 JSON。"""
        blob = images.prepare_note_image(two_tone((400, 200)))
        self.assert_base64_text(blob)
        fmt, im = reopen(blob)
        self.assertEqual(fmt, 'JPEG')
        self.assertEqual(im.mode, 'RGB')
        block = {'type': 'image', 'data': blob}
        self.assertEqual(json.loads(json.dumps(block)), block)

    def test_large_picture_is_reduced_to_1600(self):
        """大圖縮到長邊 1600，比例不變。"""
        cases = [((3200, 1800), (1600, 900)), ((1800, 3200), (900, 1600)), ((2560, 1440), (1600, 900)),
                 ((1601, 1601), (1600, 1600))]
        for size, expected in cases:
            with self.subTest(size=size):
                blob = images.prepare_note_image(Image.new('RGB', size, (30, 60, 90)))
                self.assertEqual(images.decode(blob).size, expected)

    def test_small_picture_is_never_enlarged(self):
        """比上限小、或剛好等於上限的圖維持原尺寸。"""
        for size in ((320, 200), (1600, 900), (1, 1)):
            with self.subTest(size=size):
                blob = images.prepare_note_image(Image.new('RGB', size, (30, 60, 90)))
                self.assertEqual(images.decode(blob).size, size)

    def test_uses_quality_88(self):
        """編碼結果等同於「縮到 1600 後用品質 88 存 JPEG」，而且與品質 85 不同。"""
        source = noise((2000, 1000))
        blob = images.prepare_note_image(source)
        small = images.shrink(source, 1600)
        self.assertEqual(blob, images.encode_jpeg(small, 88))
        self.assertNotEqual(blob, images.encode_jpeg(small, 85))

    def test_input_modes(self):
        """RGBA、調色盤、CMYK、灰階的來源都能處理；透明處變白色。"""
        rgba = Image.new('RGBA', (2000, 1000), (0, 0, 0, 0))
        rgba.paste((0, 0, 255, 255), (1000, 0, 2000, 1000))
        im = images.decode(images.prepare_note_image(rgba))
        self.assertEqual(im.size, (1600, 800))
        self.assert_near(im.getpixel((200, 400)), WHITE)
        self.assert_near(im.getpixel((1400, 400)), BLUE)
        palette = Image.new('P', (2000, 1000), 1)
        palette.putpalette([0, 0, 0, 200, 0, 0])
        cases = [
            (palette, (200, 0, 0)),
            (Image.new('CMYK', (2000, 1000), (0, 255, 255, 0)), RED),
            (Image.new('L', (2000, 1000), 150), (150, 150, 150)),
            (Image.new('LA', (2000, 1000), (0, 0)), WHITE),
            (Image.new('1', (2000, 1000), 1), WHITE),
        ]
        for source, expected in cases:
            with self.subTest(mode=source.mode):
                out = images.decode(images.prepare_note_image(source))
                self.assertEqual(out.mode, 'RGB')
                self.assertEqual(out.size, (1600, 800))
                self.assert_near(out.getpixel((800, 400)), expected, tolerance=12)

    def test_v24_loader_can_read_the_result(self):
        """v2.4 的載入步驟讀得到：格式自動判斷、像素數與 base64 長度都在 v2.4 的門檻內。"""
        blob = images.prepare_note_image(two_tone((3200, 1600)))
        preview = v24_loader(blob)
        self.assertIsNotNone(preview)
        self.assertEqual(preview.mode, 'RGB')
        self.assertEqual(preview.size, (720, 360))
        self.assert_near(preview.getpixel((100, 180)), RED)
        self.assert_near(preview.getpixel((620, 180)), BLUE)

    def test_worst_case_stays_under_the_v24_size_limit(self):
        """最難壓縮的內容（1600×1600 雜訊）編碼後仍遠低於 v2.4 的 5,500,000 字元門檻。"""
        blob = images.prepare_note_image(noise((1600, 1600)))
        self.assertLess(len(blob), 5_500_000)
        self.assertIsNotNone(v24_loader(blob))

    def test_leftover_exif_orientation_is_applied_once(self):
        """來源還帶著方向標記時會先轉正；經過 open_image 的不會再轉。"""
        data = to_bytes(two_tone((640, 320)), 'JPEG', quality=95, exif=orientation_exif(6))
        raw = Image.open(io.BytesIO(data))
        for label, source in (('raw', raw), ('opened', images.open_image(data))):
            with self.subTest(source=label):
                im = images.decode(images.prepare_note_image(source))
                self.assertEqual(im.size, (320, 640))
                self.assert_near(im.getpixel((160, 80)), RED)
                self.assert_near(im.getpixel((160, 560)), BLUE)

    def test_does_not_modify_the_input(self):
        """處理筆記圖片不會改動來源圖。"""
        source = two_tone((2000, 1000))
        before = source.tobytes()
        images.prepare_note_image(source)
        self.assertEqual(source.size, (2000, 1000))
        self.assertEqual(source.mode, 'RGB')
        self.assertEqual(source.tobytes(), before)

    def test_full_pipeline_from_file_bytes(self):
        """完整流程：圖片檔內容 → open_image → prepare_note_image → decode。"""
        data = to_bytes(two_tone((2400, 1200)), 'PNG')
        blob = images.prepare_note_image(images.open_image(data))
        im = images.decode(blob)
        self.assertEqual(im.size, (1600, 800))
        self.assert_near(im.getpixel((100, 400)), RED)
        self.assert_near(im.getpixel((1500, 400)), BLUE)


if __name__ == '__main__':
    unittest.main()
