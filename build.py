# -*- coding: utf-8 -*-
"""建置可攜版：建立專用 venv、安裝套件（含讀 QR 碼的 zxing-cpp）、跑測試、核對第三方授權條款檔、用 PyInstaller 打包、產生 ZIP。

用法（PowerShell）：
    python D:\\ro-adventure-notes\\build.py

版本只寫在一個地方：ro_notes.py 的 VERSION（例如「v3.2 可攜版」）。
輸出資料夾的名稱、ZIP 的檔名與「這一版更新說明」的檔名都從它算出來，這個檔案沒有寫死任何版本號。

產出（<版本> 是版本代號，例如 v3.0）：
    dist\\RO冒險筆記_<版本>_可攜版\\        可以直接使用的資料夾（exe、說明文件、全部的原始碼）
    dist\\RO冒險筆記_<版本>_可攜版.zip     交付用的壓縮檔（不含任何 data 資料）
"""
import ast
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
VENV = HERE / '.venv'
PY = VENV / 'Scripts' / 'python.exe'
NAME = 'RO冒險筆記'
# 主程式與它匯入的模組：全部都要包進 exe，也全部都要附在可攜資料夾裡（「python ro_notes.py」才跑得起來）。
# 主程式多匯入了一個專案內的模組卻沒有加進這裡時，tests/test_review_fixes.py 會失敗，建置就不會往下做。
MAIN_SOURCE = 'ro_notes.py'
SOURCE_FILES = (MAIN_SOURCE, 'images.py', 'otp.py', 'records.py', 'table_editor.py', 'table_ops.py')
# 讀 QR 碼圖片用的第三方套件（v3.1 新增，只有 otp.py 會用到）：版本與檔案的 SHA-256 固定在這個檔案裡。
QR_REQUIREMENTS = HERE / 'requirements-qr.txt'
# 上面那個套件匯入時用的名稱：otp.py 是用到時才匯入的，所以打包時要點名，確定它被包進 exe。
QR_MODULE = 'zxingcpp'


def read_version(source=None):
    """從主程式的原始碼讀出 VERSION 常數（例如「v3.0 可攜版」），不必匯入主程式。

    建置腳本是用系統的 Python 執行的，那裡不一定有 Pillow 與 cryptography，所以用讀原始碼的方式。
    source 是原始碼的路徑，預設是旁邊的 ro_notes.py。找不到 VERSION 時丟 ValueError。
    """
    path = Path(source) if source is not None else HERE / MAIN_SOURCE
    tree = ast.parse(path.read_text(encoding='utf-8'))
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        names = [target.id for target in node.targets if isinstance(target, ast.Name)]
        if 'VERSION' in names and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            return node.value.value
    raise ValueError('在 ' + str(path) + ' 裡找不到 VERSION 常數。')


def version_tag(version):
    """把版本文字（例如「v3.0 可攜版」）換成放進檔名的版本代號（「v3.0」）；讀不出來時丟 ValueError。"""
    words = str(version).split()
    if not words:
        raise ValueError('版本文字是空的。')
    return words[0]


def portable_name(version=None):
    """回傳可攜資料夾的名稱：RO冒險筆記_<版本代號>_可攜版（版本預設取自 ro_notes.py）。

    名稱帶著版本，解壓縮時才不會和上一版的資料夾（裡面有使用者的 data）混在一起。
    """
    tag = version_tag(read_version() if version is None else version)
    return NAME + '_' + tag + '_可攜版'


def zip_path(version=None):
    """回傳交付用 ZIP 的路徑：dist\\RO冒險筆記_<版本代號>_可攜版.zip（版本預設取自 ro_notes.py）。"""
    return HERE / 'dist' / (portable_name(version) + '.zip')


def release_notes_name(version=None):
    """回傳「這一版更新說明」的檔名：<版本代號>更新說明.txt，例如 v3.0更新說明.txt（版本預設取自 ro_notes.py）。

    版本改了卻還沒寫那一版的更新說明時，這個檔案不存在，建置會停下來（見 missing_extras）。
    """
    tag = version_tag(read_version() if version is None else version)
    return tag + '更新說明.txt'


# 版本只讀一次，下面的名稱都從它算出來。
VERSION = read_version()
OUT = HERE / 'dist' / portable_name(VERSION)
ZIP = zip_path(VERSION)
RELEASE_NOTES = release_notes_name(VERSION)
# 第三方元件的授權條款（v3.2）：exe 裡包了別人寫的元件，散布時要附上它們的授權條款。
# 這個檔案由 tools\make_licenses.py 依實際安裝的套件產生；打包前會核對它和現在的環境一致（見 check_licenses）。
LICENSE_NOTICE = '第三方授權.txt'
# 給使用者看的說明文件（會放進可攜資料夾與 ZIP）：
# 使用說明（怎麼用）、這一版的更新說明（重點版）、更新說明（每一項修改的完整清單）、第三方元件的授權條款。
DOC_FILES = ('使用說明.txt', RELEASE_NOTES, '更新說明.txt', LICENSE_NOTICE)


def run(*args):
    """執行一個子程序，失敗就中止建置。"""
    print('>', ' '.join(str(a) for a in args), flush=True)
    subprocess.run([str(a) for a in args], check=True, cwd=HERE)


def prepare_venv():
    """建立專用的虛擬環境並安裝執行與打包需要的套件（不動到系統的 Python）。"""
    if not PY.exists():
        run(sys.executable, '-m', 'venv', VENV)
    run(PY, '-m', 'pip', 'install', '--quiet', '--upgrade', 'pip')
    run(PY, '-m', 'pip', 'install', '--quiet', 'pillow', 'cryptography', 'pyinstaller')
    # 讀 QR 碼的套件：只裝 requirements-qr.txt 指定的那一版，下載的檔案和裡面寫的 SHA-256 對不上就不裝。
    run(PY, '-m', 'pip', 'install', '--quiet', '--require-hashes', '--only-binary', ':all:', '-r', QR_REQUIREMENTS)


def run_tests():
    """打包前先跑自動化測試，沒過就不打包。"""
    run(PY, '-m', 'unittest', 'discover', '-s', 'tests', '-v')


def check_licenses():
    """打包前核對「第三方授權.txt」和現在安裝的套件一致；不一致（例如套件升級了）就中止建置。

    核對由 tools\\make_licenses.py --check 做（用專用環境的 Python 執行，它要讀那裡實際安裝的版本與授權檔）。
    中止時照訊息重新產生那個檔案，看過內容之後再建置一次。
    """
    run(PY, HERE / 'tools' / 'make_licenses.py', HERE, '--check')


def sibling_modules():
    """回傳主程式要匯入的專案內模組名稱（SOURCE_FILES 裡主程式以外的每一個，不含副檔名）。"""
    return [Path(name).stem for name in SOURCE_FILES if name != MAIN_SOURCE]


def pyinstaller_args():
    """回傳交給 PyInstaller 的參數清單：資料夾型（onedir）、無黑窗的 exe。

    主程式會匯入旁邊的模組（images、otp、records、table_editor、table_ops）：用 --paths 指明到專案資料夾找，
    再用 --hidden-import 逐一點名，確定每一個都會被包進 exe，不只靠自動偵測。
    讀 QR 碼的 zxingcpp 是 otp.py 用到時才匯入的，也一併點名（v3.1）。
    """
    args = ['-m', 'PyInstaller', '--noconfirm', '--clean', '--windowed', '--onedir',
            '--name', NAME, '--distpath', HERE / 'dist', '--workpath', HERE / 'build',
            '--specpath', HERE / 'build', '--paths', HERE]
    for module in sibling_modules() + [QR_MODULE]:
        args.extend(['--hidden-import', module])
    args.append(HERE / MAIN_SOURCE)
    return args


def missing_extras(source=None):
    """回傳要放進可攜資料夾、但是在來源資料夾裡找不到的檔名清單（說明文件與原始碼）；都在時是空清單。

    source 是來源資料夾，預設是這個專案。打包之前先檢查，才不會等 PyInstaller 跑完才發現少了檔案。
    """
    source = Path(source) if source is not None else HERE
    return [name for name in DOC_FILES + SOURCE_FILES if not (source / name).is_file()]


def copy_extras(folder, source=None):
    """把說明文件與全部的原始碼複製到 folder（可攜資料夾），回傳複製了哪些檔名。

    source 是來源資料夾，預設是這個專案。任何一個檔案不存在都會丟錯，不會交付缺檔的資料夾。
    """
    source = Path(source) if source is not None else HERE
    folder = Path(folder)
    copied = []
    for name in DOC_FILES + SOURCE_FILES:
        shutil.copy2(source / name, folder / name)
        copied.append(name)
    return copied


def user_data_in(folder=None):
    """回傳可攜資料夾裡的 data 資料夾路徑（有人直接在 dist 裡執行過程式就會有）；沒有時回傳 None。

    打包會先把整個 dist 清空，所以打包之前要先確認裡面沒有使用者的資料。
    """
    data = (Path(folder) if folder is not None else OUT) / 'data'
    return data if data.exists() else None


def leftover_data():
    """回傳 dist 裡所有的 data 資料夾（裡面可能是真正的資料）；一個都沒有時回傳空清單。

    除了這一版的輸出資料夾，也檢查 dist 底下其他的資料夾（例如上一版留下的「RO冒險筆記_可攜版」）：
    打包會把整個 dist 清空，任何一個資料夾裡有 data 都不可以動。只看資料夾在不在，不讀裡面的內容。
    """
    folders = [OUT]
    dist = HERE / 'dist'
    if dist.is_dir():
        folders.extend(sorted(path for path in dist.iterdir() if path.is_dir()))
    found = []
    for folder in folders:
        data = user_data_in(folder)
        if data is not None and data not in found:
            found.append(data)
    return found


def package():
    """用 PyInstaller 打包成資料夾型（onedir）、無黑窗的 exe，並放入說明文件與全部的原始碼。

    dist 裡任何一個資料夾已經有 data（裡面可能是真正的資料）就中止，不會把它連同 dist 一起刪掉。
    要附上的檔案（說明文件、這一版的更新說明、原始碼）少了任何一個也中止，什麼都不刪。
    """
    found = leftover_data()
    if found:
        raise SystemExit('dist 裡已經有資料：\n' + '\n'.join(str(path) for path in found)
                         + '\n打包會清空 dist。請先把上面的 data 資料夾搬到別的地方，再重新執行。')
    missing = missing_extras()
    if missing:
        raise SystemExit('缺少要放進可攜資料夾的檔案：' + '、'.join(missing)
                         + '\n（版本改了的話，記得寫那一版的更新說明：' + RELEASE_NOTES + '）')
    for folder in (HERE / 'build', HERE / 'dist'):
        shutil.rmtree(folder, ignore_errors=True)
    run(PY, *pyinstaller_args())
    (HERE / 'dist' / NAME).rename(OUT)
    copy_extras(OUT)


def make_zip(folder=None, target=None):
    """把可攜資料夾壓成 ZIP（不包含任何 data 資料），回傳 ZIP 的路徑。

    folder 與 target 預設是 dist 裡的可攜資料夾與交付用 ZIP（測試時可以換成暫存位置）。
    ZIP 裡最上層的資料夾名稱就是 folder 的名稱（預設帶著版本代號）。
    """
    folder = Path(folder) if folder is not None else OUT
    target = Path(target) if target is not None else ZIP
    with zipfile.ZipFile(target, 'w', zipfile.ZIP_DEFLATED) as z:
        for path in sorted(folder.rglob('*')):
            if path.is_file() and 'data' not in path.relative_to(folder).parts[:1]:
                z.write(path, Path(folder.name) / path.relative_to(folder))
    print('ZIP:', target, round(target.stat().st_size / 1e6, 1), 'MB')
    return target


if __name__ == '__main__':
    prepare_venv()
    run_tests()
    check_licenses()
    package()
    make_zip()
