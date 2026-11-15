# -*- coding: utf-8 -*-
"""RO 冒險筆記的圖片工具：開圖、縮小、編碼、解碼（規格 7.3）。

只使用 Pillow 與 Python 標準函式庫，不匯入 Tkinter，所以不需要視窗就能測試。
公開的函式都不會修改傳進來的圖片；回傳圖片的函式一律回傳新的物件。

筆記新圖採用 JPEG 的依據（對照 v2.4 原始碼
releases/v2.4-portable/ro_notes_v2.4_portable.py）：

- make_rich_window 的載入迴圈（第 545 行）是
  ``im=Image.open(io.BytesIO(base64.b64decode(blob)));insert_image(im,blob)``，
  ``Image.open`` 會自己判斷格式，不限定 PNG。
- insert_image（第 503 行）``blob=raw or ...`` 會沿用原本的 base64 資料，
  save_note（第 567 行）再把同一份資料原樣寫回，所以 JPEG 不會被 v2.4 改寫。
- v2.4 另有兩個門檻：像素數不得超過 2,200 萬（第 500 行）、base64 長度不得超過
  5,500,000（第 504 行）。長邊 1600 的 JPEG 遠低於這兩個門檻。

因此 prepare_note_image 存 JPEG（品質 88），v2.4 也讀得到。
"""
import base64
import io
import os
import warnings

from PIL import Image, ImageOps

# 解碼前允許的最大像素數（寬 × 高）。
MAX_PIXELS = 40_000_000
# 角色照片與縮圖的長邊上限。
PHOTO_MAX_SIDE = 1280
THUMB_MAX_SIDE = 320
# 筆記新圖的長邊上限、格式與 JPEG 品質。
NOTE_MAX_SIDE = 1600
NOTE_IMAGE_FORMAT = 'JPEG'
NOTE_JPEG_QUALITY = 88
# encode_jpeg 的預設品質。
DEFAULT_JPEG_QUALITY = 85

# EXIF 的方向標記代號，以及需要轉正的標記值。
_ORIENTATION_TAG = 0x0112
_ORIENTATIONS_TO_FIX = (2, 3, 4, 5, 6, 7, 8)
# 縮圖與編碼前統一使用的四種色彩模式。
_BASIC_MODES = ('L', 'LA', 'RGB', 'RGBA')
# 本身帶透明色版的模式。
_ALPHA_MODES = ('LA', 'La', 'PA', 'RGBA', 'RGBa')
# PNG 可以原樣存放的模式。
_PNG_NATIVE_MODES = ('1', 'L', 'LA', 'P', 'RGB', 'RGBA', 'I;16')
# JPEG 編碼器（libjpeg）允許的單邊最大像素數。
_JPEG_MAX_SIDE = 65500


class ImageTooLarge(ValueError):
    """圖片像素數超過上限時丟出的錯誤（屬於 ValueError，呼叫端攔 ValueError 即可）。"""


def _too_large_message(size=None):
    """組出「圖片太大」的訊息；知道尺寸時把寬高一起寫出來。"""
    limit = f'{MAX_PIXELS // 10000:,} 萬像素'
    if size is None:
        return f'圖片解析度過高，上限是 {limit}，請先縮小再加入。'
    return f'圖片解析度過高（{size[0]}×{size[1]}），上限是 {limit}，請先縮小再加入。'


def _check_pixels(size):
    """檢查像素數有沒有超過 MAX_PIXELS，超過就丟 ImageTooLarge。"""
    width, height = size
    if width * height > MAX_PIXELS:
        raise ImageTooLarge(_too_large_message((width, height)))


def _positive_int(value, label):
    """把參數轉成正整數；不是數字或小於 1 時丟 ValueError。"""
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f'{label}必須是正整數。') from exc
    if number < 1:
        raise ValueError(f'{label}必須是正整數。')
    return number


def _apply_orientation(im):
    """依 EXIF 方向標記把圖轉正並回傳新圖；沒有標記或標記損壞時回傳原物件。

    轉正後方向標記會被移除，所以對同一張圖重複呼叫不會轉第二次。
    """
    try:
        orientation = im.getexif().get(_ORIENTATION_TAG, 1)
    except Exception:
        # EXIF 損壞不應該讓整張圖無法使用，當作沒有方向標記。
        return im
    if orientation not in _ORIENTATIONS_TO_FIX:
        return im
    try:
        return ImageOps.exif_transpose(im)
    except Exception:
        return im


def _finish_open(src, orient):
    """開圖的後半段：檢查像素數 → 完整解碼 →（需要時）依 EXIF 轉正。

    回傳與來源檔案脫鉤的新圖；像素數檢查一定在解碼之前。
    """
    _check_pixels(src.size)
    try:
        src.load()
    except Exception as exc:
        raise ValueError('圖片內容損毀或不完整，無法解碼。') from exc
    result = _apply_orientation(src) if orient else src
    if result is src:
        result = src.copy()
    return result


def _open_source(source, orient):
    """共用的開圖流程：只讀檔頭 → 檢查像素數 → 解碼。source 是路徑或可讀取的位元組串流。"""
    try:
        with warnings.catch_warnings():
            # Pillow 自己的「可能是解壓縮炸彈」警告由下面的像素數檢查取代，不讓它印出來。
            warnings.simplefilter('ignore', Image.DecompressionBombWarning)
            src = Image.open(source)
    except Image.DecompressionBombError as exc:
        raise ImageTooLarge(_too_large_message()) from exc
    except FileNotFoundError as exc:
        raise ValueError('找不到圖片檔。') from exc
    except Exception as exc:
        raise ValueError('無法辨識的圖片格式，或檔案無法開啟。') from exc
    with src:
        return _finish_open(src, orient)


def open_image(path_or_bytes):
    """開啟圖片，回傳已完整載入、已依 EXIF 轉正的 PIL.Image（色彩模式維持原樣）。

    path_or_bytes 可以是檔案路徑（str 或 Path）、圖片檔的位元組內容（bytes、bytearray、
    memoryview），也可以是已經在記憶體裡的 PIL.Image（例如剪貼簿截圖）。
    解碼前先看檔頭的寬高，像素數超過 MAX_PIXELS（4,000 萬）就丟 ImageTooLarge。
    檔案不存在、不是圖片、內容損毀時一律丟 ValueError（ImageTooLarge 也是 ValueError）。
    回傳後檔案已經關閉，可以直接刪除或搬移原檔。
    """
    if isinstance(path_or_bytes, Image.Image):
        return _finish_open(path_or_bytes, orient=True)
    if isinstance(path_or_bytes, (bytes, bytearray, memoryview)):
        data = bytes(path_or_bytes)
        if not data:
            raise ValueError('圖片資料是空的。')
        return _open_source(io.BytesIO(data), orient=True)
    if isinstance(path_or_bytes, (str, os.PathLike)):
        return _open_source(path_or_bytes, orient=True)
    raise ValueError('不支援的圖片來源，請提供檔案路徑或圖片的位元組內容。')


def fit_size(size, box):
    """計算把 size（寬, 高）等比例放進 box（寬, 高）之後的顯示尺寸，回傳整數的 (寬, 高)。

    只縮小、不放大；每一邊至少 1。box 小於 1 的邊當成 1（視窗還沒排版好時不會出錯）；
    size 不是正數時丟 ValueError。
    """
    try:
        width = int(size[0])
        height = int(size[1])
        box_width = max(1, int(box[0]))
        box_height = max(1, int(box[1]))
    except (TypeError, ValueError, IndexError, KeyError, OverflowError) as exc:
        raise ValueError('尺寸必須是（寬, 高）兩個數字。') from exc
    if width < 1 or height < 1:
        raise ValueError('圖片尺寸必須大於 0。')
    if width <= box_width and height <= box_height:
        return (width, height)
    if width * box_height >= height * box_width:
        # 寬度先碰到框：寬度貼齊框，高度照比例算。
        new_width = box_width
        new_height = round(height * box_width / width)
    else:
        # 高度先碰到框：高度貼齊框，寬度照比例算。
        new_height = box_height
        new_width = round(width * box_height / height)
    new_width = max(1, min(box_width, new_width))
    new_height = max(1, min(box_height, new_height))
    return (new_width, new_height)


def _has_transparency(im):
    """判斷圖片有沒有透明資訊（透明色版、帶透明的調色盤，或 info 裡的透明色）。"""
    if im.mode in _ALPHA_MODES:
        return True
    if 'transparency' in im.info:
        return True
    palette = getattr(im, 'palette', None)
    if im.mode == 'P' and palette is not None:
        return str(getattr(palette, 'mode', '')).endswith('A')
    return False


def _scale_to_grey(im):
    """把 32 位元整數或浮點的灰階圖（模式 I、F）轉成 8 位元灰階，超過 255 時按比例壓縮。"""
    highest = im.getextrema()[1]
    if highest > 255:
        scale = 255.0 / highest
        im = im.point(lambda value: value * scale)
    return im.convert('L')


def _to_basic_mode(im):
    """把各種色彩模式整理成 L、LA、RGB、RGBA 其中之一。

    透明資訊一律變成透明色版；調色盤、CMYK、YCbCr 等轉成 RGB；1 位元與 16 位元灰階轉成 L。
    本來就是這四種模式（而且沒有額外的透明色設定）時回傳原物件，不複製。
    """
    mode = im.mode
    if mode in _BASIC_MODES and 'transparency' not in im.info:
        return im
    try:
        if mode == 'La':
            out = im.convert('LA')
        elif _has_transparency(im):
            out = im.convert('RGBA')
        elif mode == '1' or mode.startswith('I;16'):
            out = im.convert('L')
        elif mode in ('I', 'F'):
            out = _scale_to_grey(im)
        else:
            out = im.convert('RGB')
    except Exception as exc:
        raise ValueError(f'不支援的圖片色彩模式：{mode}') from exc
    out.info.pop('transparency', None)
    return out


def shrink(im, max_side):
    """等比例縮小圖片，讓長邊不超過 max_side；本來就夠小時不放大。一律回傳新圖。

    不需要縮小時回傳原圖的複本（色彩模式不變）。需要縮小時，調色盤、1 位元等模式會先轉成
    RGB／RGBA／L 再縮，這樣才能用高品質的取樣（否則 Pillow 只會用最近鄰取樣，文字會破碎）。
    """
    limit = _positive_int(max_side, '長邊上限')
    if im.width < 1 or im.height < 1:
        raise ValueError('圖片尺寸必須大於 0。')
    new_size = fit_size(im.size, (limit, limit))
    if new_size == im.size:
        return im.copy()
    base = _to_basic_mode(im)
    return base.resize(new_size, Image.Resampling.LANCZOS, reducing_gap=3.0)


def _flatten_to_rgb(im):
    """轉成沒有透明的 RGB 新圖：透明的地方鋪成白色，並清掉附帶的中繼資料（EXIF 等）。"""
    base = _to_basic_mode(im)
    if base.mode in ('LA', 'RGBA'):
        rgba = base.convert('RGBA')
        canvas = Image.new('RGB', rgba.size, (255, 255, 255))
        canvas.paste(rgba, (0, 0), rgba)
        return canvas
    if base.mode != 'RGB':
        rgb = base.convert('RGB')
    elif base is im:
        # 已經是 RGB 的原圖：複製一份，才不會動到呼叫端的圖。
        rgb = im.copy()
    else:
        rgb = base
    rgb.info = {}
    return rgb


def _to_base64(data):
    """把位元組內容轉成不含換行的 base64 字串。"""
    return base64.b64encode(data).decode('ascii')


def encode_jpeg(im, quality=DEFAULT_JPEG_QUALITY):
    """把圖片編碼成 JPEG，回傳 base64 字串。

    透明背景會先鋪成白色，輸出一律是 RGB，不帶 EXIF 等中繼資料。
    quality 是 1～100 的整數；不合法或無法編碼時丟 ValueError。
    """
    level = _positive_int(quality, 'JPEG 品質')
    if level > 100:
        raise ValueError('JPEG 品質必須在 1 到 100 之間。')
    if max(im.size) > _JPEG_MAX_SIDE:
        raise ValueError(f'圖片單邊超過 JPEG 的上限（{_JPEG_MAX_SIDE:,} 像素），請先縮小。')
    rgb = _flatten_to_rgb(im)
    buffer = io.BytesIO()
    try:
        rgb.save(buffer, format='JPEG', quality=level, optimize=True)
    except Exception as exc:
        raise ValueError('圖片無法編碼成 JPEG。') from exc
    return _to_base64(buffer.getvalue())


def encode_png(im):
    """把圖片編碼成 PNG（無失真），回傳 base64 字串。

    PNG 本來就支援的模式原樣存放並保留透明色版；調色盤的透明色會轉成透明色版；
    CMYK 等 PNG 不支援的模式先轉成 RGB。不帶 EXIF 等中繼資料。無法編碼時丟 ValueError。
    """
    native = im.mode in _PNG_NATIVE_MODES
    keep_as_is = native and (im.mode in ('LA', 'RGBA') or not _has_transparency(im))
    if keep_as_is:
        out = im.copy()
    else:
        out = _to_basic_mode(im)
        if out is im:
            out = im.copy()
    out.info = {}
    buffer = io.BytesIO()
    try:
        out.save(buffer, format='PNG')
    except Exception as exc:
        raise ValueError('圖片無法編碼成 PNG。') from exc
    return _to_base64(buffer.getvalue())


def decode(b64):
    """把 base64 字串（或位元組）轉回已完整載入的 PIL.Image；內容無效時丟 ValueError。

    解碼方式與 v2.4 相同（base64.b64decode 加上自動判斷格式的 Image.open），所以 PNG、JPEG
    的舊資料都讀得到。這裡不套用 EXIF 方向：存進資料檔的圖要照原樣顯示。
    像素數超過 MAX_PIXELS 時在解碼前丟 ImageTooLarge。
    """
    if isinstance(b64, (bytes, bytearray, memoryview)):
        text = bytes(b64)
    elif isinstance(b64, str):
        text = b64
    else:
        raise ValueError('圖片資料必須是 base64 字串。')
    try:
        raw = base64.b64decode(text)
    except (ValueError, TypeError) as exc:
        raise ValueError('圖片資料不是有效的 base64。') from exc
    if not raw:
        raise ValueError('圖片資料是空的。')
    return _open_source(io.BytesIO(raw), orient=False)


def make_photo(im):
    """把角色照片整理成入庫格式，回傳 {'photo': ..., 'photo_thumb': ...}。

    兩個值都是 base64 的 JPEG：photo 長邊不超過 1280、photo_thumb 長邊不超過 320，
    原圖比較小時不放大。圖片若還帶著 EXIF 方向標記，會先轉正。
    （v2.9 起角色照片存成圖片檔，主程式改用 make_photo_bytes；這個函式留給需要 base64 的地方。）
    """
    return {key: _to_base64(value) for key, value in make_photo_bytes(im).items()}


def make_photo_bytes(im):
    """把角色照片整理成要存成圖片檔的內容，回傳 {'photo': JPEG 位元組, 'photo_thumb': JPEG 位元組}。

    規則與 make_photo 相同：photo 長邊不超過 1280、photo_thumb 長邊不超過 320，原圖比較小時不放大，
    帶著 EXIF 方向標記時先轉正。
    """
    upright = _apply_orientation(im)
    large = shrink(upright, PHOTO_MAX_SIDE)
    thumb = shrink(large, THUMB_MAX_SIDE)
    return {
        'photo': base64.b64decode(encode_jpeg(large)),
        'photo_thumb': base64.b64decode(encode_jpeg(thumb)),
    }


def prepare_note_image(im):
    """把要插入筆記的新圖縮到長邊不超過 1600，編碼成 JPEG（品質 88），回傳 base64 字串。

    選用 JPEG 的依據見本檔開頭的說明（v2.4 用與格式無關的 Image.open 載入，也讀得到）。
    圖片若還帶著 EXIF 方向標記，會先轉正；原圖比較小時不放大。
    （v2.9 起筆記圖片存成圖片檔，主程式改用 prepare_note_image_bytes。）
    """
    return _to_base64(prepare_note_image_bytes(im))


def prepare_note_image_bytes(im):
    """與 prepare_note_image 相同（長邊 1600、品質 88 的 JPEG），但回傳 JPEG 檔案的位元組，用來存成圖片檔。"""
    upright = _apply_orientation(im)
    small = shrink(upright, NOTE_MAX_SIDE)
    return base64.b64decode(encode_jpeg(small, NOTE_JPEG_QUALITY))


def decode_bytes(raw):
    """把圖片檔的位元組轉回已完整載入的 PIL.Image（照原樣、不依 EXIF 轉正）；內容無效時丟 ValueError。

    與 decode 相同，只是輸入是圖片檔本身而不是 base64。像素數超過 MAX_PIXELS 時在解碼前丟 ImageTooLarge。
    """
    if not isinstance(raw, (bytes, bytearray, memoryview)):
        raise ValueError('圖片資料必須是位元組。')
    data = bytes(raw)
    if not data:
        raise ValueError('圖片資料是空的。')
    return _open_source(io.BytesIO(data), orient=False)


# 從檔頭辨認圖片格式用的標記：(開頭的位元組, 副檔名)。
_SIGNATURES = (
    (b'\xff\xd8\xff', 'jpg'),
    (b'\x89PNG\r\n\x1a\n', 'png'),
    (b'GIF87a', 'gif'),
    (b'GIF89a', 'gif'),
    (b'BM', 'bmp'),
)
# 認不出格式時用的副檔名（內容照原樣保存，只是看不出是哪一種圖）。
UNKNOWN_EXTENSION = 'img'


def guess_extension(raw):
    """看圖片檔的開頭幾個位元組，回傳副檔名（jpg、png、gif、webp、bmp）；認不出來時回傳 'img'。

    只看檔頭、不解碼，所以很快，內容損毀的圖也一樣回傳得出來。
    """
    head = bytes(raw[:16]) if raw else b''
    if head[:4] == b'RIFF' and head[8:12] == b'WEBP':
        return 'webp'
    for signature, extension in _SIGNATURES:
        if head.startswith(signature):
            return extension
    return UNKNOWN_EXTENSION
