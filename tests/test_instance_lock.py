# -*- coding: utf-8 -*-
"""防止重複開啟的測試（D-02）：data/.lock 加上作業系統的檔案鎖。"""
from pathlib import Path
import subprocess
import sys
import unittest
from unittest import mock

# 不論用哪一種方式執行測試，都找得到同資料夾的 ro_support。
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ro_support import DataCase, PROJECT
import ro_notes

# 子程序用的小程式：把資料夾指到參數給的暫存位置，試著取得鎖，印出結果。
CHILD_TRY = r'''
import sys
sys.path.insert(0, sys.argv[1])
from pathlib import Path
import ro_notes
ro_notes.ROOT = Path(sys.argv[2])
lock = ro_notes.try_instance_lock()
print('FREE' if lock is not None else 'BUSY')
'''


def run_child(code, root):
    """用同一個 Python 執行子程序（不開新視窗），回傳它印出的文字。"""
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    done = subprocess.run([sys.executable, '-c', code, str(PROJECT), str(root)],
                          capture_output=True, text=True, timeout=120, creationflags=flags)
    if done.returncode != 0:
        raise AssertionError('子程序失敗：' + done.stderr)
    return done.stdout.strip()


class InstanceLockTest(DataCase):
    """同一個資料夾一次只能有一個執行個體握著鎖。"""

    def acquire(self):
        """取得鎖並登記在測試結束時釋放。"""
        lock = ro_notes.try_instance_lock()
        if lock is not None:
            self.addCleanup(lock.release)
        return lock

    def test_first_acquire_succeeds_and_uses_the_lock_file(self):
        """第一次取得成功，鎖定檔是 data/.lock。"""
        lock = self.acquire()
        self.assertIsNotNone(lock)
        self.assertEqual(ro_notes.lock_path(), ro_notes.ROOT / '.lock')
        self.assertEqual(lock.path, ro_notes.ROOT / '.lock')
        self.assertTrue(lock.path.exists())

    def test_second_acquire_in_the_same_process_fails(self):
        """鎖還握著的時候，同一個程序再取一次也拿不到。"""
        self.assertIsNotNone(self.acquire())
        self.assertIsNone(ro_notes.try_instance_lock())
        self.assertIsNone(ro_notes.try_instance_lock())

    def test_release_lets_the_next_one_in(self):
        """釋放之後可以再取得；重複釋放不會出錯。"""
        first = self.acquire()
        first.release()
        first.release()
        second = self.acquire()
        self.assertIsNotNone(second)
        second.close()
        third = self.acquire()
        self.assertIsNotNone(third)

    def test_another_process_cannot_acquire_while_held(self):
        """鎖被握著時，另一個程序拿不到；釋放之後就拿得到。"""
        lock = self.acquire()
        self.assertIsNotNone(lock)
        self.assertEqual(run_child(CHILD_TRY, ro_notes.ROOT), 'BUSY')
        lock.release()
        self.assertEqual(run_child(CHILD_TRY, ro_notes.ROOT), 'FREE')

    def test_lock_is_released_when_the_holder_exits(self):
        """握著鎖的程序結束（沒有主動釋放）之後，鎖由作業系統自動釋放。"""
        self.assertEqual(run_child(CHILD_TRY, ro_notes.ROOT), 'FREE')
        lock = self.acquire()
        self.assertIsNotNone(lock)

    def test_different_folders_do_not_block_each_other(self):
        """鎖只管同一個資料夾：另一個資料夾的執行個體不受影響。"""
        self.assertIsNotNone(self.acquire())
        other = self.base / 'another' / 'data'
        self.assertEqual(run_child(CHILD_TRY, other), 'FREE')


class AcquireInstanceLockTest(DataCase):
    """acquire_instance_lock：啟動時使用的版本，會顯示訊息並在重複開啟時結束。"""

    def setUp(self):
        """記下模組層級握著的鎖，測試結束時釋放並還原。"""
        super().setUp()
        patcher = mock.patch.object(ro_notes, '_INSTANCE_LOCK', None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_returns_the_lock_and_keeps_it_for_the_process(self):
        """正常啟動：回傳鎖，並存在模組變數裡握到程序結束；不顯示任何訊息。"""
        lock = ro_notes.acquire_instance_lock()
        self.addCleanup(lock.release)
        self.assertIsInstance(lock, ro_notes.InstanceLock)
        self.assertIs(ro_notes._INSTANCE_LOCK, lock)
        self.assertEqual(self.dialogs.calls, [])
        self.assertIsNone(ro_notes.try_instance_lock())

    def test_second_instance_shows_a_message_and_exits(self):
        """已經有另一個執行個體：顯示「已經在執行中」並結束程式。"""
        holder = ro_notes.try_instance_lock()
        self.addCleanup(holder.release)
        with self.assertRaises(SystemExit):
            ro_notes.acquire_instance_lock()
        self.assertEqual(self.dialogs.kinds(), ['showwarning'])
        self.assertIn('已經', self.dialogs.all_text())
        self.assertIsNone(ro_notes._INSTANCE_LOCK)

    def test_unusable_lock_file_only_warns(self):
        """鎖定檔本身出問題時只提醒，程式照常啟動（回傳 None，不結束）。"""
        with mock.patch.object(ro_notes, 'try_instance_lock', side_effect=OSError(5, 'I/O error')):
            self.assertIsNone(ro_notes.acquire_instance_lock())
        self.assertEqual(self.dialogs.kinds(), ['showwarning'])
        self.assertIn('重複開啟', self.dialogs.all_text())


if __name__ == '__main__':
    unittest.main()
