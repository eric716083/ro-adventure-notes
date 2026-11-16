# -*- coding: utf-8 -*-
"""打包後的 exe 冒煙測試：啟動 exe、列出它開的視窗並截圖；再開第二個，確認被「已經在執行中」擋下。

用法：python exe_smoke.py <exe 路徑> <截圖輸出資料夾>
只截這兩個測試程序自己的視窗，結束時把它們關掉。
"""
import sys, io, time, subprocess, ctypes
from ctypes import wintypes
from pathlib import Path
from PIL import ImageGrab

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
EXE = Path(sys.argv[1])
OUT = Path(sys.argv[2])
OUT.mkdir(parents=True, exist_ok=True)
user32 = ctypes.windll.user32
ENUM = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def window_text(hwnd):
    """讀出一個視窗（或控制項）的文字。"""
    length = user32.GetWindowTextLengthW(hwnd)
    buffer = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buffer, length + 1)
    return buffer.value


def windows_of(pid):
    """回傳某個程序所有看得見的最上層視窗：[(hwnd, 標題), ...]。"""
    found = []

    def visit(hwnd, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd):
            found.append((hwnd, window_text(hwnd)))
        return True

    user32.EnumWindows(ENUM(visit), 0)
    return found


def child_texts(hwnd):
    """回傳一個視窗裡所有子控制項的文字（系統訊息框的內文在這裡）。"""
    texts = []

    def visit(child, _):
        text = window_text(child)
        if text:
            texts.append(text)
        return True

    user32.EnumChildWindows(hwnd, ENUM(visit), 0)
    return texts


def report(label, process):
    """列出某個測試程序的視窗、訊息框內文並截圖。"""
    print(label, 'alive:', process.poll() is None)
    for position, (hwnd, title) in enumerate(windows_of(process.pid)):
        print('  WINDOW', repr(title))
        for text in child_texts(hwnd):
            print('    TEXT', repr(text[:200]))
        try:
            image = ImageGrab.grab(window=hwnd)
            name = '%s_%d.png' % (label, position)
            image.save(OUT / name)
            print('    SHOT', name, image.size)
        except Exception as exc:
            print('    SHOT FAILED', repr(exc))


first = subprocess.Popen([str(EXE)], cwd=str(EXE.parent))
second = None
try:
    time.sleep(7)
    report('exe_first', first)
    second = subprocess.Popen([str(EXE)], cwd=str(EXE.parent))
    time.sleep(6)
    report('exe_second', second)
    print('data dir:', sorted(p.name for p in (EXE.parent / 'data').iterdir()))
finally:
    for process in (second, first):
        if process is not None and process.poll() is None:
            process.kill()
    sys.stdout.flush()
