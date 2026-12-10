# -*- coding: utf-8 -*-
"""產生「第三方授權.txt」：列出打包進 exe 的每一個第三方元件（名稱、版本、授權、網址），後面附各授權條款的原文。

用法（要用專案的 .venv 執行，因為版本與條款都是從「實際安裝的那一份」讀出來的）：
    python tools\\make_licenses.py <專案資料夾>            重新產生 <專案資料夾>\\第三方授權.txt
    python tools\\make_licenses.py <專案資料夾> --check    只核對：現有的檔案和現在的環境產生的內容一樣嗎（不一樣就以 1 結束）

資料來源：
- 版本：Python 與它內含的函式庫問執行中的直譯器；pip 套件問 importlib.metadata。
- 條款原文：Python 安裝資料夾的 LICENSE.txt、各套件 dist-info 裡的授權檔。
- 套件沒有附條款的元件（Python 文件裡列的內含軟體、Pillow 的 libaom、zxing-cpp 內含的 nanobind／zint／libzueci）：
  原文放在 tools\\third_party\\（從各專案的原始碼庫取得，出處寫在 THIRD_PARTY_SOURCES）。
- zxing-cpp 內含哪些元件沒辦法從安裝的檔案問出來，所以照版本寫在 ZXING_EXTRAS；
  zxing-cpp 換版本時這個工具會停下來，要重新確認之後補上新版本的清單。

build.py 打包前會用 --check 執行這個工具：套件升級了卻沒有重新產生這份文件時，建置會停下來。
"""
import importlib.metadata
import io
import json
import re
import sys
from pathlib import Path

OUTPUT_NAME = '第三方授權.txt'
OWN_LICENSE = 'LICENSE'
EXTRA_DIR = Path(__file__).resolve().parent / 'third_party'

# tools\third_party\ 裡每個檔案的出處（寫進產生的文件，方便日後核對）。
THIRD_PARTY_SOURCES = {
    'cpython-incorporated-software.rst': 'https://github.com/python/cpython/blob/v3.12.10/Doc/license.rst'
                                         '（「Licenses and Acknowledgements for Incorporated Software」一節）',
    'libaom-LICENSE.txt': 'https://aomedia.googlesource.com/aom/+/refs/tags/v3.14.1/LICENSE',
    'libaom-PATENTS.txt': 'https://aomedia.googlesource.com/aom/+/refs/tags/v3.14.1/PATENTS',
    'nanobind-LICENSE.txt': 'https://github.com/wjakob/nanobind/blob/v2.11.0/LICENSE',
    'robin-map-LICENSE.txt': 'https://github.com/Tessil/robin-map/blob/master/LICENSE',
    'zint-LICENSE.txt': 'https://github.com/zint/zint（zxing-cpp v3.1.1 用的那個版本：LICENSE 與 backend 原始檔開頭的聲明）',
    'libzueci-LICENSE.txt': 'https://github.com/zxing-cpp/zxing-cpp/tree/v3.1.1/core/src/libzueci（原始檔開頭的聲明）',
}

# zxing-cpp 的 Python 套件裡另外編進去的元件（照 zxing-cpp 的版本列；出處是它原始碼庫那個版本的建置設定）。
# 每一筆：(名稱, 版本, 授權, 網址, 說明, tools\third_party\ 裡的條款檔)
ZXING_EXTRAS = {
    '3.1.1': [
        ('nanobind', '2.11.0', 'BSD-3-Clause', 'https://github.com/wjakob/nanobind',
         'C++ 與 Python 之間的接合程式', 'nanobind-LICENSE.txt'),
        ('robin-map', '（nanobind 2.11.0 內含的版本）', 'MIT', 'https://github.com/Tessil/robin-map',
         'nanobind 內部用的雜湊表', 'robin-map-LICENSE.txt'),
        ('zint（libzint）', '2.16.0', 'BSD-3-Clause', 'https://github.com/zint/zint',
         '產生條碼用的函式庫（本程式只讀 QR 碼，沒有用到產生的功能，但它在同一個檔案裡）', 'zint-LICENSE.txt'),
        ('libzueci', '1.0.1', 'BSD-3-Clause', 'https://sourceforge.net/projects/libzueci/',
         '文字編碼轉換', 'libzueci-LICENSE.txt'),
    ],
}

RULE = '=' * 78
THIN = '-' * 78


def read_text(path):
    """讀一個文字檔並把換行統一成 LF；不是 UTF-8 的（少數舊的授權檔）改用 Latin-1 讀。"""
    raw = Path(path).read_bytes()
    try:
        text = raw.decode('utf-8')
    except UnicodeDecodeError:
        text = raw.decode('latin-1')
    if text.startswith('﻿'):
        text = text[1:]
    return text.replace('\r\n', '\n').replace('\r', '\n')


def extra_text(name):
    """讀 tools\\third_party\\ 裡的一份條款原文；檔案不在時明確報錯。"""
    path = EXTRA_DIR / name
    if not path.is_file():
        raise SystemExit('找不到條款原文：' + str(path))
    return read_text(path)


def package_version(name):
    """回傳已安裝套件的版本；沒有安裝時明確報錯（這個工具要用專案的 .venv 執行）。"""
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        raise SystemExit('這個環境沒有安裝 ' + name + '。請用專案的 .venv 執行這個工具。')


def package_files(name, folder):
    """回傳已安裝套件 dist-info 裡某個子資料夾（licenses、sboms）底下的檔案：{檔名: 路徑}。"""
    found = {}
    for item in importlib.metadata.files(name) or []:
        parts = item.parts
        if len(parts) >= 3 and parts[0].endswith('.dist-info') and parts[1] == folder:
            found['/'.join(parts[2:])] = Path(item.locate())
    return found


def license_texts(name):
    """回傳已安裝套件附的每一份授權檔：[(檔名, 內容)]，照檔名排序；一份都沒有時明確報錯。"""
    files = package_files(name, 'licenses')
    if not files:
        raise SystemExit(name + ' 的 dist-info 裡找不到授權檔，請確認之後再產生。')
    return [(key, read_text(files[key])) for key in sorted(files)]


def python_license_path():
    """回傳 Python 安裝資料夾裡 LICENSE.txt 的路徑（.venv 是從那個安裝建立的）；找不到時明確報錯。"""
    path = Path(sys.base_prefix) / 'LICENSE.txt'
    if not path.is_file():
        raise SystemExit('找不到 Python 的授權檔：' + str(path))
    return path


def runtime_versions():
    """問執行中的直譯器：Python 與它內含的函式庫各是什麼版本，回傳 dict。"""
    import decimal
    import platform
    import pyexpat
    import ssl
    import tkinter
    import zlib
    openssl = re.search(r'(\d+\.\d+\.\d+[a-z]?)', ssl.OPENSSL_VERSION)
    bzip2 = re.search(r'bzip2/libbzip2 version (\d+\.\d+\.\d+)', read_text(python_license_path()))
    return {
        'python': platform.python_version(),
        'openssl': openssl.group(1) if openssl else ssl.OPENSSL_VERSION,
        'tcl': str(tkinter.Tcl().call('info', 'patchlevel')),
        'zlib': zlib.ZLIB_RUNTIME_VERSION,
        'expat': pyexpat.EXPAT_VERSION.replace('expat_', ''),
        'mpdec': decimal.__libmpdec_version__,
        'bzip2': bzip2.group(1) if bzip2 else '（隨 Python 附的版本）',
    }


def pillow_bundled(license_text):
    """從 Pillow 授權檔的小標題（===== 名稱-版本 =====）讀出 wheel 裡附帶的函式庫：[(名稱, 版本)]。"""
    found = []
    for match in re.finditer(r'^===== (.+?)-(\d[\w.]*) =====$', license_text, re.MULTILINE):
        found.append((match.group(1), match.group(2)))
    return found


def libaom_version():
    """看 Pillow 的 AVIF 模組裡有沒有 libaom（AV1 編碼器）；有就回傳版本文字，沒有回傳 None。

    Pillow 的授權檔沒有列 libaom，所以直接看編譯好的模組裡的版本字樣。
    """
    for item in importlib.metadata.files('pillow') or []:
        if item.name.startswith('_avif') and item.name.endswith('.pyd'):
            data = Path(item.locate()).read_bytes()
            match = re.search(rb'AOMedia Project AV1 Encoder (\d+\.\d+\.\d+)', data)
            if match:
                return match.group(1).decode('ascii')
            if b'libaom' in data or b'aom_codec' in data:
                return '（版本不明）'
    return None


def sbom_components(name):
    """讀已安裝套件附的 SBOM（CycloneDX 的 JSON），回傳 [(檔名, 名稱, 版本, 授權)]。"""
    rows = []
    for key, path in sorted(package_files(name, 'sboms').items()):
        try:
            document = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        for item in document.get('components', []):
            licenses = []
            for entry in item.get('licenses', []):
                inner = entry.get('license') or {}
                licenses.append(entry.get('expression') or inner.get('id') or inner.get('name') or '')
            rows.append((key, str(item.get('name', '')), str(item.get('version', '')),
                         '、'.join(text for text in licenses if text)))
    return rows


def entry(number, name, version, license_name, url, where, text_ref, note=''):
    """排出清單裡的一個元件（幾行文字）。"""
    lines = ['[' + number + '] ' + name + ' ' + version,
             '      授權：' + license_name,
             '      網址：' + url,
             '      位置：' + where,
             '      條款：' + text_ref]
    if note:
        lines.append('      說明：' + note)
    return '\n'.join(lines) + '\n'


def section(letter, title, source, body):
    """排出「授權條款原文」裡的一段：標題、出處、原文。"""
    return '\n'.join([RULE, letter + '. ' + title, '出處：' + source, RULE, '', body.rstrip('\n'), '', ''])


def build_text(project):
    """組出整份「第三方授權.txt」的內容（文字，LF 換行）。project 是專案資料夾（讀它的 LICENSE）。"""
    project = Path(project)
    own = read_text(project / OWN_LICENSE)
    run = runtime_versions()
    pillow = package_version('pillow')
    crypt = package_version('cryptography')
    cffi = package_version('cffi')
    zxing = package_version('zxing-cpp')
    installer = package_version('pyinstaller')
    hooks = package_version('pyinstaller-hooks-contrib')
    if zxing not in ZXING_EXTRAS:
        raise SystemExit('zxing-cpp 的版本是 ' + zxing + '，tools\\make_licenses.py 的 ZXING_EXTRAS 沒有這一版。\n'
                         '請到它的原始碼庫確認這一版內含的元件（nanobind、zint、libzueci）與版本，補上之後再產生。')
    pillow_licenses = license_texts('pillow')
    pillow_libs = pillow_bundled(pillow_licenses[0][1])
    aom = libaom_version()
    crypt_sbom = sbom_components('cryptography')
    crypt_openssl = [row for row in crypt_sbom if row[1].lower() == 'openssl' and not row[0].endswith('cyclonedx.json')]
    crates = [row for row in crypt_sbom if row[0].endswith('cyclonedx.json')]

    out = io.StringIO()
    write = out.write
    write('RO 冒險筆記　第三方元件與授權條款\n')
    write('==================================\n\n')
    write('「RO冒險筆記.exe」和旁邊的 _internal 資料夾裡，除了這個程式自己的程式碼，還包了一些別人寫的元件，\n'
          '這樣才能在沒有安裝 Python 的電腦上直接執行。這些元件各自依它們自己的授權條款散布。\n'
          '這份文件列出每一個元件的名稱、版本、授權與網址，後面附上各授權條款的原文\n'
          '（原文是英文，照原樣附上，沒有翻譯；如果說明和原文有出入，以原文為準）。\n\n'
          '只是使用這個程式的話，不需要做任何事；這份文件是散布這些元件時依規定要附上的。\n\n\n')

    write('一、這個程式自己的授權（MIT）\n')
    write(THIN + '\n')
    write('RO 冒險筆記自己的程式碼（ro_notes.py、images.py、otp.py、records.py、table_editor.py、table_ops.py）\n'
          '以 MIT 授權釋出：\n\n')
    write(own.rstrip('\n') + '\n\n\n')

    write('二、第三方元件清單\n')
    write(THIN + '\n')
    write('這份清單是照打包環境裡實際安裝的版本產生的（工具：tools\\make_licenses.py）。\n'
          '「位置」寫的是它在可攜版資料夾裡的哪些檔案；「條款」寫的是原文在第四節的哪一段。\n\n')
    write(entry('1', 'Python', run['python'], 'Python Software Foundation License Version 2（PSF-2.0）',
                'https://www.python.org/',
                '_internal\\python312.dll、python3.dll、base_library.zip、各個 .pyd，以及 exe 裡的標準函式庫模組',
                'A；併入標準函式庫的其他程式碼見 B'))
    write('\n    下面幾個是隨 Python 的 Windows 版一起來的函式庫：\n\n')
    write(entry('1-1', 'OpenSSL', run['openssl'], 'Apache-2.0', 'https://www.openssl.org/',
                '_internal\\libcrypto-3.dll、libssl-3.dll（_ssl.pyd、_hashlib.pyd 會用到）', 'A（裡面的 Apache License）、B'))
    write(entry('1-2', 'Tcl/Tk', run['tcl'], 'Tcl/Tk License（BSD 式的寬鬆授權）', 'https://www.tcl-lang.org/',
                '_internal\\tcl86t.dll、tk86t.dll、_tcl_data\\、_tk_data\\、tcl8\\（畫面用的工具組）',
                'A；另見 _internal\\_tk_data\\license.terms'))
    write(entry('1-3', 'libffi', '（隨 Python ' + run['python'] + ' 附的版本）', 'MIT', 'https://github.com/libffi/libffi',
                '_internal\\libffi-8.dll（_ctypes.pyd 會用到）', 'A、B'))
    write(entry('1-4', 'zlib', run['zlib'], 'zlib License', 'https://zlib.net/',
                '_internal\\zlib1.dll，以及 python312.dll 裡', 'B'))
    write(entry('1-5', 'bzip2', run['bzip2'], 'bzip2 License（BSD 式的寬鬆授權）', 'https://sourceware.org/bzip2/',
                '_internal\\_bz2.pyd', 'A'))
    write(entry('1-6', 'XZ Utils（liblzma）', '（隨 Python ' + run['python'] + ' 附的版本）', '公有領域（public domain）',
                'https://tukaani.org/xz/', '_internal\\_lzma.pyd', '公有領域，沒有需要附上的條款'))
    write(entry('1-7', 'Expat', run['expat'], 'MIT', 'https://libexpat.github.io/', '_internal\\pyexpat.pyd', 'B'))
    write(entry('1-8', 'libmpdec', run['mpdec'], 'BSD-2-Clause', 'https://www.bytereef.org/mpdecimal/',
                '_internal\\_decimal.pyd', 'B'))
    write('\n')
    write(entry('2', 'Pillow', pillow, 'MIT-CMU（又稱 HPND）', 'https://python-pillow.org/',
                '_internal\\PIL\\*.pyd，以及 exe 裡的 PIL 模組（處理圖片）', 'C'))
    if pillow_libs:
        write('\n    Pillow 的安裝檔裡附帶下面這些函式庫（各自的授權條款都在 C 裡，每個有自己的小標題）：\n')
        write('    ' + '、'.join(name + ' ' + version for name, version in pillow_libs) + '\n')
        write('    （本程式的 exe 只包了 Pillow 的 _imaging、_imagingcms、_imagingtk、_webp、_avif 這幾個模組，\n'
              '      所以上面的函式庫不一定每一個都真的在 exe 裡；條款照 Pillow 附的整份附上。）\n\n')
    if aom:
        write(entry('2-1', 'libaom', aom, 'BSD-2-Clause，另有 Alliance for Open Media Patent License 1.0',
                    'https://aomedia.googlesource.com/aom/', '_internal\\PIL\\_avif.*.pyd（AVIF 圖片格式）', 'D',
                    'Pillow 的授權檔沒有列它，這裡另外附上'))
    write('\n')
    write(entry('3', 'cryptography', crypt, 'Apache-2.0 或 BSD-3-Clause（兩種擇一）', 'https://github.com/pyca/cryptography',
                '_internal\\cryptography\\hazmat\\bindings\\_rust.pyd，以及 exe 裡的 cryptography 模組（加密資料檔）', 'E'))
    for position, row in enumerate(crypt_openssl, start=1):
        write(entry('3-' + str(position), 'OpenSSL', row[2], 'Apache-2.0', 'https://www.openssl.org/',
                    '編在 _rust.pyd 裡（cryptography 自己帶的那一份，和 1-1 是不同的版本）', 'E 裡的 LICENSE.APACHE'))
    if crates:
        write('\n    cryptography 的 _rust.pyd 是用 Rust 寫的，建置時用到下面這些 Rust 套件（名稱 版本：授權）。\n'
              '    清單取自它附的 SBOM（_internal\\cryptography-' + crypt + '.dist-info\\sboms\\），裡面也包含只在建置時用到的工具；\n'
              '    cryptography 的安裝檔沒有附這些套件各自的條款原文，原始碼都在 https://crates.io/ 。\n')
        for row in crates:
            write('      ' + row[1] + ' ' + row[2] + '：' + (row[3] or '（SBOM 沒有寫）') + '\n')
    write('\n')
    write(entry('4', 'cffi', cffi, 'MIT-0（MIT No Attribution）', 'https://github.com/python-cffi/cffi',
                '_internal\\_cffi_backend.*.pyd（cryptography 需要它）', 'F'))
    write('\n')
    write(entry('5', 'zxing-cpp', zxing, 'Apache-2.0', 'https://github.com/zxing-cpp/zxing-cpp',
                '_internal\\zxingcpp\\zxingcpp.pyd（讀 QR 碼圖片）', 'G'))
    write('\n    zxing-cpp 的這個檔案裡另外編進了下面幾個元件：\n\n')
    for position, extra in enumerate(ZXING_EXTRAS[zxing], start=1):
        write(entry('5-' + str(position), extra[0], extra[1], extra[2], extra[3],
                    '編在 _internal\\zxingcpp\\zxingcpp.pyd 裡', 'H', extra[4]))
    write('\n')
    write(entry('6', 'PyInstaller（啟動程式與執行時需要的小模組）', installer,
                'GPL-2.0-or-later，附「啟動程式例外條款」；執行階段的掛鉤是 Apache-2.0（見第三節）',
                'https://pyinstaller.org/',
                'RO冒險筆記.exe 本身（啟動程式），以及 exe 裡的 pyimod*、pyi_rth_* 模組', 'I'))
    write(entry('6-1', 'pyinstaller-hooks-contrib（執行階段的掛鉤）', hooks, 'Apache-2.0（執行階段掛鉤的部分）',
                'https://github.com/pyinstaller/pyinstaller-hooks-contrib',
                'exe 裡的 pyi_rth_cryptography_openssl 模組', 'J'))
    write('\n')
    write(entry('7', 'Microsoft Visual C++ 執行階段', '（打包當時電腦上的版本）',
                'Microsoft 的軟體授權條款（可轉散布的元件；不是開放原始碼）',
                'https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist',
                '_internal\\MSVCP140.dll、VCRUNTIME140.dll、VCRUNTIME140_1.dll', '見第三節的說明'))
    write('\n\n')

    write('三、補充說明\n')
    write(THIN + '\n')
    write('1. PyInstaller 與 GPL\n'
          '   這個程式是用 PyInstaller 打包的。PyInstaller 本身的授權是 GPL 第 2 版（或之後的版本），\n'
          '   但它的授權條款裡有一條「啟動程式例外」（Bootloader Exception）：\n'
          '   允許把編譯好的啟動程式和相關檔案嵌進別的程式一起散布，而且不因此受 GPL 的限制。\n'
          '   所以用 PyInstaller 打包出來的程式可以用自己選的授權散布（這個程式是 MIT）。\n'
          '   放進 exe 的「執行階段掛鉤」（run-time hooks）則是 Apache-2.0。完整的條款在第四節的 I 與 J。\n\n'
          '2. Microsoft Visual C++ 執行階段\n'
          '   MSVCP140.dll、VCRUNTIME140.dll、VCRUNTIME140_1.dll 是 Microsoft 的元件，著作權屬於 Microsoft，\n'
          '   依 Microsoft 對「可轉散布程式碼」的條款散布，不是開放原始碼，這裡沒有附它的條款全文。\n'
          '   Python 的授權檔最後一段「Additional Conditions for this Windows binary build」（第四節 A）\n'
          '   說明了連同這些元件一起散布時要遵守的限制。\n\n'
          '3. 這份清單的範圍\n'
          '   清單是照打包產出實際盤點的（exe 裡的模組與 _internal 資料夾裡的檔案），已經盡量列全。\n'
          '   各元件的原始碼裡可能還有更小的、以相容條款授權的程式片段，以各元件自己的授權檔為準。\n'
          '   如果發現有漏列或寫錯的地方，以各元件原作者公布的授權為準。\n\n'
          '4. 商標\n'
          '   這裡提到的產品與專案名稱是各自所有人的商標或名稱，列出來只是為了說明來源。\n\n\n')

    write('四、授權條款原文\n')
    write(THIN + '\n\n')
    write(section('A', 'Python ' + run['python'] + ' 的授權檔（LICENSE.txt）',
                  'Python 安裝資料夾的 LICENSE.txt', read_text(python_license_path())))
    write(section('B', '併入 Python 的其他軟體（Licenses and Acknowledgements for Incorporated Software）',
                  THIRD_PARTY_SOURCES['cpython-incorporated-software.rst'],
                  extra_text('cpython-incorporated-software.rst')))
    for name, text in pillow_licenses:
        write(section('C', 'Pillow ' + pillow + ' 的授權檔（' + name + '）', 'pillow-' + pillow + '.dist-info\\licenses\\' + name, text))
    if aom:
        write(section('D', 'libaom 的授權（LICENSE）', THIRD_PARTY_SOURCES['libaom-LICENSE.txt'], extra_text('libaom-LICENSE.txt')))
        write(section('D', 'libaom 的專利授權（PATENTS）', THIRD_PARTY_SOURCES['libaom-PATENTS.txt'], extra_text('libaom-PATENTS.txt')))
    for name, text in license_texts('cryptography'):
        write(section('E', 'cryptography ' + crypt + ' 的授權檔（' + name + '）',
                      'cryptography-' + crypt + '.dist-info\\licenses\\' + name, text))
    for name, text in license_texts('cffi'):
        write(section('F', 'cffi ' + cffi + ' 的授權檔（' + name + '）', 'cffi-' + cffi + '.dist-info\\licenses\\' + name, text))
    for name, text in license_texts('zxing-cpp'):
        write(section('G', 'zxing-cpp ' + zxing + ' 的授權檔（' + name + '）', 'zxing_cpp-' + zxing + '.dist-info\\licenses\\' + name, text))
    for extra in ZXING_EXTRAS[zxing]:
        write(section('H', extra[0] + ' 的授權', THIRD_PARTY_SOURCES[extra[5]], extra_text(extra[5])))
    for name, text in license_texts('pyinstaller'):
        write(section('I', 'PyInstaller ' + installer + ' 的授權檔（' + name + '）',
                      'pyinstaller-' + installer + '.dist-info\\licenses\\' + name, text))
    for name, text in license_texts('pyinstaller-hooks-contrib'):
        write(section('J', 'pyinstaller-hooks-contrib ' + hooks + ' 的授權檔（' + name + '）',
                      'pyinstaller_hooks_contrib-' + hooks + '.dist-info\\licenses\\' + name, text))
    return out.getvalue().rstrip('\n') + '\n'


def main(argv):
    """照參數重新產生或核對「第三方授權.txt」，回傳結束代碼（0 成功，1 核對不符，2 用法錯誤）。"""
    args = [item for item in argv if not item.startswith('--')]
    if len(args) != 1:
        print(__doc__)
        return 2
    project = Path(args[0])
    target = project / OUTPUT_NAME
    text = build_text(project).encode('utf-8')
    if '--check' in argv:
        if target.is_file() and target.read_bytes() == text:
            print(OUTPUT_NAME + '：和現在的環境一致。')
            return 0
        print(OUTPUT_NAME + ' 和現在安裝的套件不一致（套件升級了，或檔案被改過）。\n'
              '請重新產生：python tools\\make_licenses.py <專案資料夾>')
        return 1
    target.write_bytes(text)
    print('已產生', target, len(text), '位元組')
    return 0


if __name__ == '__main__':
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
    sys.exit(main(sys.argv[1:]))
