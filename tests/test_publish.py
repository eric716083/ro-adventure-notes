# -*- coding: utf-8 -*-
"""發布工具（tools/publish_public.py）的測試：公開的檔案範圍、複製、私人資訊檢查。

全部使用暫存資料夾與假資料。會被檢查擋下的字串都是在測試裡「拼出來」的（不直接寫在這個檔案裡），
因為這個檔案本身也在公開範圍內，也要通過同一套檢查。
"""
import sys
from pathlib import Path
import ast
import base64
import contextlib
import io
import subprocess
import tempfile
import unittest
import zipfile
import zlib

# 不論用哪一種方式執行測試，都找得到同資料夾的 ro_support 與 tools 裡的工具。
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ro_support import PROJECT

sys.path.insert(0, str(PROJECT / 'tools'))
import make_licenses
import publish_public as pub

# 測試用的「不可以出現的字串」：拼起來才是完整的字，這個檔案裡找不到它們。
SECRET_WORD = 'zq' + 'private' + 'name' + 'xk'
SHORT_WORD = 'q' + 'zx'
CJK_WORD = '測' + '禁' + '詞'
FAKE_USER = 'Some' + 'body'


def has_chinese(text):
    """判斷一段文字裡有沒有中文字。"""
    return any('\u4e00' <= char <= '\u9fff' for char in (text or ''))


def sample_terms():
    """回傳測試用的清單：兩個到處都找的字串，一個只在文字檔裡找的短字。"""
    return pub.Terms([SECRET_WORD, CJK_WORD], [SHORT_WORD], 'test')


def rules(findings):
    """把檢查結果整理成「規則」的清單，方便比對。"""
    return [item.rule for item in findings]


class FakeProject(unittest.TestCase):
    """建立一個假的專案資料夾：有該公開的檔案，也有不該公開的檔案。"""

    PUBLIC = ['.gitattributes', '.gitignore', 'LICENSE', 'README.md', 'build.py', 'docs/readme/overview.png',
              'docs/screenshots/01.png',
              'releases/v2.4-portable/ro_notes_v2.4_portable.py', 'releases/v2.4-portable/使用說明.txt',
              'requirements-qr.txt', 'ro_notes.py', 'tests/test_x.py', 'tools/third_party/x-LICENSE.txt', 'tools/y.py',
              'v9.9更新說明.txt', '使用說明.txt', '更新說明.txt', '第三方授權.txt', '開發說明.md']
    PRIVATE = ['docs/notes.md', 'docs/private_terms.txt', 'data/vault.roenc', 'data/settings.json', '.venv/pyvenv.cfg',
               'dist/out/app.exe', 'build/work.txt', '__pycache__/ro_notes.cpython-312.pyc', 'tests/__pycache__/t.pyc',
               'releases/v2.4-portable/README.md', 'releases/v2.4-portable/build.py',
               'releases/v2.4-portable/old.zip', 'releases/v9.8-portable/old.zip',
               'v9.8更新說明.txt', 'scratch.tmp']

    def setUp(self):
        """建立暫存資料夾與假專案。"""
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.project = self.base / 'project'
        for name in self.PUBLIC + self.PRIVATE:
            path = self.project / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('plain content of ' + name + '\n', encoding='utf-8')
        (self.project / 'ro_notes.py').write_text("APP = 'x'\nVERSION = 'v9.9 測試版'\n", encoding='utf-8')
        (self.project / 'docs' / 'private_terms.txt').write_text(
            '# 註解\n\n' + SECRET_WORD + '\n' + CJK_WORD + '\ntext: ' + SHORT_WORD + '\n', encoding='utf-8')
        self.target = self.base / 'public'

    def run_main(self, *args):
        """執行工具的 main，回傳 (結束代碼, 印出來的文字)。"""
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = pub.main([str(arg) for arg in args])
        return code, out.getvalue()

    def listing(self, folder):
        """列出資料夾裡的所有檔案（相對路徑，不含 .git）。"""
        return sorted(path.relative_to(folder).as_posix() for path in Path(folder).rglob('*')
                      if path.is_file() and '.git' not in path.relative_to(folder).parts)


class PublicFilesTest(FakeProject):
    """公開的檔案範圍：列出來的才放，其他的一律不複製。"""

    def test_only_listed_files_are_public(self):
        """公開的清單剛好是該公開的檔案：沒有 docs 的 .md、data、.venv、建置產出、zip、v2.4 的開發筆記與建置腳本、舊的更新說明。"""
        self.assertEqual(pub.public_files(self.project), sorted(self.PUBLIC))
        self.assertEqual(pub.read_version_tag(self.project), 'v9.9')

    def test_missing_required_file_is_an_error(self):
        """少了必要的檔案（例如 LICENSE、這一版的更新說明）就報錯，不會發布缺檔的版本。"""
        for name in ('LICENSE', '第三方授權.txt', 'v9.9更新說明.txt', 'releases/v2.4-portable/使用說明.txt'):
            with self.subTest(name=name):
                path = self.project / name
                saved = path.read_bytes()
                path.unlink()
                with self.assertRaises(FileNotFoundError) as caught:
                    pub.public_files(self.project)
                self.assertIn(name, str(caught.exception))
                path.write_bytes(saved)
        (self.project / 'ro_notes.py').write_text("APP = 'x'\n", encoding='utf-8')
        with self.assertRaises(ValueError):
            pub.public_files(self.project)

    def test_copy_brings_exactly_the_public_files(self):
        """複製到空的目的地：該複製的都有、內容相同，不該複製的一個都沒有。"""
        copied = pub.copy_public(self.project, self.target)
        self.assertEqual(copied, sorted(self.PUBLIC))
        self.assertEqual(self.listing(self.target), sorted(self.PUBLIC))
        for name in self.PUBLIC:
            self.assertEqual((self.target / name).read_bytes(), (self.project / name).read_bytes(), name)
        for name in self.PRIVATE:
            self.assertFalse((self.target / name).exists(), name)

    def test_copy_clears_old_files_but_keeps_git(self):
        """再複製一次：目的地上一版留下的檔案會被清掉，.git 原封不動。"""
        pub.copy_public(self.project, self.target)
        (self.target / '.git').mkdir()
        (self.target / '.git' / 'HEAD').write_text('ref: refs/heads/main\n', encoding='utf-8')
        (self.target / 'v9.8更新說明.txt').write_text('old', encoding='utf-8')
        (self.target / 'old_folder').mkdir()
        (self.target / 'old_folder' / 'gone.py').write_text('old', encoding='utf-8')
        (self.target / 'README.md').write_text('stale', encoding='utf-8')
        pub.copy_public(self.project, self.target)
        self.assertEqual(self.listing(self.target), sorted(self.PUBLIC))
        self.assertEqual((self.target / '.git' / 'HEAD').read_text(encoding='utf-8'), 'ref: refs/heads/main\n')
        self.assertEqual((self.target / 'README.md').read_bytes(), (self.project / 'README.md').read_bytes())

    def test_unsafe_destinations_are_refused(self):
        """目的地是專案本身、互相包含、裡面有 data 或 .venv、不是空的又沒有 .git：一律不動它。"""
        self.assertIsNone(pub.check_destination(self.project, self.target))
        for target in (self.project, self.project / 'sub', self.base):
            with self.subTest(target=str(target)):
                self.assertIsNotNone(pub.check_destination(self.project, target))
                with self.assertRaises(ValueError):
                    pub.copy_public(self.project, target)
        for name in pub.KEEP_OUT:
            folder = self.base / ('has_' + name.strip('.'))
            (folder / name).mkdir(parents=True)
            (folder / '.git').mkdir()
            (folder / name / 'keep.txt').write_text('precious', encoding='utf-8')
            with self.subTest(name=name):
                self.assertIn(name, pub.check_destination(self.project, folder))
                with self.assertRaises(ValueError):
                    pub.copy_public(self.project, folder)
                self.assertEqual((folder / name / 'keep.txt').read_text(encoding='utf-8'), 'precious')
        other = self.base / 'someone_else'
        other.mkdir()
        (other / 'important.txt').write_text('precious', encoding='utf-8')
        self.assertIn('.git', pub.check_destination(self.project, other))
        with self.assertRaises(ValueError):
            pub.copy_public(self.project, other)
        self.assertEqual((other / 'important.txt').read_text(encoding='utf-8'), 'precious')
        self.assertTrue(all((self.project / name).is_file() for name in self.PUBLIC + self.PRIVATE))

    def test_main_copy_passes_on_a_clean_project(self):
        """乾淨的專案：複製完檢查通過，結束代碼是 0，而且提醒 commit 與推送要自己做。"""
        code, text = self.run_main('copy', self.project, self.target)
        self.assertEqual(code, 0, text)
        self.assertIn('通過', text)
        self.assertIn('不會做這兩步', text)
        self.assertEqual(self.listing(self.target), sorted(self.PUBLIC))
        self.assertFalse((self.target / '.git').exists())

    def test_main_copy_stops_on_a_forbidden_string(self):
        """故意在要公開的檔案裡放一個清單上的字串：複製後的檢查會指出是哪個檔案，結束代碼是 1。"""
        (self.project / '開發說明.md').write_text('前面的字 ' + SECRET_WORD.upper() + ' 後面的字\n', encoding='utf-8')
        code, text = self.run_main('copy', self.project, self.target)
        self.assertEqual(code, 1, text)
        self.assertIn('開發說明.md', text)
        self.assertIn(SECRET_WORD, text)
        self.assertIn('不要 commit', text)

    def test_main_copy_needs_the_term_list(self):
        """沒有「不可以出現的字串」清單時不複製（結束代碼 2），目的地不會被建立。"""
        (self.project / 'docs' / 'private_terms.txt').unlink()
        code, text = self.run_main('copy', self.project, self.target)
        self.assertEqual(code, 2, text)
        self.assertFalse(self.target.exists())
        code, text = self.run_main('copy', self.project, self.target, '--terms', self.base / 'nowhere.txt')
        self.assertEqual(code, 2, text)
        code, text = self.run_main('copy', self.project)
        self.assertEqual(code, 2)

    def test_term_list_format(self):
        """清單檔：註解與空行略過；text: 開頭的只在文字檔裡找；檔案不存在時回傳 None。"""
        terms = pub.load_terms(self.project / 'docs' / 'private_terms.txt')
        self.assertEqual(terms.everywhere, (SECRET_WORD, CJK_WORD))
        self.assertEqual(terms.text_only, (SHORT_WORD,))
        self.assertEqual(len(terms), 3)
        self.assertIsNone(pub.load_terms(self.base / 'nowhere.txt'))


class ContentChecksTest(unittest.TestCase):
    """私人資訊檢查的每一條規則。"""

    def check(self, text, name='notes.txt', third_party=False):
        """把一段文字當成我們自己的文字檔來檢查，回傳規則的清單。"""
        data = text if isinstance(text, bytes) else text.encode('utf-8')
        return rules(pub.check_bytes(name, data, sample_terms(), pub.is_text_name(name), third_party))

    def test_clean_text_passes(self):
        """一般的說明文字、程式碼、允許的信箱與公開的測試金鑰都不會被擋。"""
        text = ('RO 冒險筆記 v9.9\n資料放在 data\\vault.roenc，%LOCALAPPDATA%\\ROAdventureNotes 不會被建立。\n'
                'Co-Authored-By: someone <noreply@' + 'anthropic.com>\n12345+someone@users.noreply.github.com\n'
                'otpauth://totp/Example:alice@' + 'google.com?secret=' + pub.PUBLIC_OTP_EXAMPLE + '\n'
                + base64.b32encode(b'12345678901234567890').decode('ascii') + '\n' + pub.BASE32_ALPHABET + '\n'
                'PYTHONIOENCODING=utf-8\nC:\\Users\\runneradmin\\work\\x.rs\nC:\\Users\\Public\\Desktop\n'
                '網段 192.' + '168.0.0/16 是標準函式庫裡的寫法\n-----BEGIN OPENSSH PRIVATE ' + 'KEY-----\n')
        self.assertEqual(self.check(text), [])

    def test_listed_strings_are_found_in_any_form(self):
        """清單上的字串：大小寫不同、夾在二進位資料裡、用 UTF-16 寫（exe 常見）都找得到。"""
        self.assertEqual(len(self.check('abc ' + SECRET_WORD.upper() + ' def')), 1)
        self.assertEqual(len(self.check('這裡有' + CJK_WORD + '。')), 1)
        binary = b'\x00\x01\xff' + SECRET_WORD.encode('utf-16-le') + b'\xfe\x00'
        self.assertEqual(len(self.check(binary, 'lib.dll')), 1)
        binary = b'\x00\x01\xff' + CJK_WORD.encode('utf-8') + b'\xfe\x00'
        self.assertEqual(len(self.check(binary, 'app.exe', third_party=True)), 1)

    def test_text_only_strings_need_word_boundaries(self):
        """text: 的短字只在我們自己的文字檔裡找，而且前後不可以是英文字母或數字。"""
        self.assertEqual(len(self.check('see ' + SHORT_WORD.upper() + ' here')), 1)
        self.assertEqual(self.check('a' + SHORT_WORD + 'b and ' + SHORT_WORD + '9'), [])
        self.assertEqual(self.check((' ' + SHORT_WORD + ' ').encode('utf-8'), 'lib.dll'), [])
        self.assertEqual(self.check(' ' + SHORT_WORD + ' ', '第三方授權.txt', third_party=True), [])

    def test_user_paths(self):
        """含使用者名稱的 Windows 路徑會被擋（正斜線、UTF-16 也一樣）；別人建置機器的路徑不算。"""
        for text in ('C:\\Users\\' + FAKE_USER + '\\Desktop\\x.py', 'c:/users/' + FAKE_USER + '/x', 'D:\\\\Users\\\\' + FAKE_USER + '\\\\a'):
            with self.subTest(text=text):
                self.assertEqual(self.check(text), ['含使用者名稱的路徑'])
        wide = b'\x01\x02' + ('C:\\Users\\' + FAKE_USER + '\\AppData').encode('utf-16-le') + b'\x00\x00'
        self.assertEqual(self.check(wide, 'lib.pyd'), ['含使用者名稱的路徑（UTF-16）'])
        self.assertEqual(self.check('C:\\Users\\runneradmin\\.cargo\\registry', 'lib.pyd'), [])

    def test_private_addresses(self):
        """內部網段的 IP 位址會被擋；一般的版本號與公開的位址不會。"""
        self.assertEqual(self.check('ssh root@host 100.' + '100.20.7'), ['內部網段的 IP 位址'])
        self.assertEqual(self.check('router 192.' + '168.16.251 ok'), ['內部網段的 IP 位址'])
        self.assertEqual(self.check('version 3.100.100.2 and 8.8.8.8 and 1192.168.1'), [])

    def test_tokens_and_keys(self):
        """像 token、API 金鑰、AWS 金鑰、私鑰內容的字串會被擋；只有私鑰的標頭（程式庫裡的常數）不算。"""
        samples = ('gh' + 'p_' + 'A1b2C3d4' * 5, 'github' + '_pat_' + 'A1b2C3d4_' * 5, 's' + 'k-' + 'a1B2c3D4' * 5,
                   'AK' + 'IA' + 'ABCDEFGH12345678',
                   '-----BEGIN RSA PRIVATE ' + 'KEY-----\n' + 'MIIEvQIBADANBgkqhkiG9w0BAQEFAASC' * 8)
        for text in samples:
            with self.subTest(text=text[:12]):
                found = self.check('x = "' + text + '"')
                self.assertEqual(len(found), 1, found)
                self.assertTrue(found[0].startswith('像'), found)

    def test_emails_and_otp_like_strings(self):
        """不在允許名單裡的信箱、不是公開範例的 OTP 金鑰會被擋；別人的授權條款原文不做這兩項。"""
        address = 'some.one@' + 'example.org'
        key = base64.b32encode(b'not-a-public-key-123').decode('ascii')
        self.assertEqual(self.check('mail ' + address), ['不在允許名單裡的信箱'])
        self.assertEqual(self.check('secret=' + key), ['像 OTP 金鑰的字串'])
        self.assertEqual(self.check('mail ' + address + ' secret=' + key, '第三方授權.txt', third_party=True), [])
        self.assertEqual(self.check('mail ' + address, 'tools/third_party/x-LICENSE.txt',
                                    third_party=pub.is_third_party_text('tools/third_party/x-LICENSE.txt')), [])
        self.assertTrue(pub.is_public_otp_example(pub.PUBLIC_OTP_EXAMPLE + 'A'))
        self.assertFalse(pub.is_public_otp_example(key))

    def test_file_names(self):
        """檔案名稱的規則：資料檔、設定檔、記錄檔、鎖定檔、data、docs 的 .md、zip、執行環境都不可以。"""
        bad = ('data/vault.roenc', 'backup/old.roenc', 'settings.json', 'sub/error.log', '.lock', 'docs/plan.md',
               'releases/v1-portable/app.zip', '.venv/pyvenv.cfg', 'tests/__pycache__/x.pyc')
        for name in bad:
            with self.subTest(name=name):
                self.assertTrue(pub.check_name(name, name), name)
        good = ('README.md', '開發說明.md', 'docs/readme/overview.png', 'docs/screenshots/01.png', 'build.py',
                'releases/v2.4-portable/ro_notes_v2.4_portable.py', 'tools/third_party/x.txt', 'tests/test_x.py')
        for name in good:
            with self.subTest(name=name):
                self.assertEqual(pub.check_name(name, name), [], name)
        self.assertTrue(pub.check_name('z', 'App_v1/data/vault.bin', in_zip=True))
        self.assertEqual(pub.check_name('z', 'App_v1/_internal/_tcl_data/tzdata/x', in_zip=True), [])
        self.assertEqual(pub.check_name('z', 'App_v1/_internal/pkg/settings.json', in_zip=True), [])


class ArchiveChecksTest(FakeProject):
    """交付用的 zip、exe 裡壓縮的模組、資料夾與 git 歷史。"""

    def make_zip(self, entries):
        """用 {檔名: 內容} 做一個 zip，回傳路徑。"""
        path = self.base / 'App_v1.zip'
        with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as archive:
            for name, data in entries.items():
                archive.writestr(name, data)
        return path

    def test_clean_zip_passes(self):
        """乾淨的 zip（exe、函式庫、說明、原始碼）通過，並回報檢查了幾個檔案。"""
        packed = b'MZ' + bytes(200) + zlib.compress(b'def main():\n    return "hello world, nothing to see"\n' * 4, 9) + bytes(50)
        path = self.make_zip({'App_v1/App.exe': packed, 'App_v1/_internal/lib.dll': bytes(300) + b'vendor@' + b'upstream.org',
                              'App_v1/使用說明.txt': '說明'.encode('utf-8'), 'App_v1/ro_notes.py': b'VERSION = "v1"\n'})
        findings, count = pub.check_zip(path, sample_terms())
        self.assertEqual(findings, [])
        self.assertEqual(count, 4)

    def test_zip_with_data_or_forbidden_content_fails(self):
        """zip 裡有 data、資料檔，或說明文件裡有清單上的字串：都會被指出來。"""
        path = self.make_zip({'App_v1/App.exe': b'MZ', 'App_v1/data/vault.roenc': b'x',
                              'App_v1/更新說明.txt': ('謝謝 ' + SECRET_WORD).encode('utf-8')})
        findings, _count = pub.check_zip(path, sample_terms())
        found = rules(findings)
        self.assertIn('zip 裡不可以有 data 資料夾', found)
        self.assertIn('不可以有資料檔（.roenc）', found)
        self.assertTrue(any(SECRET_WORD in rule for rule in found), found)

    def test_strings_compressed_inside_the_exe_are_found(self):
        """清單上的字串被壓縮在 exe 裡（PyInstaller 的模組就是這樣放的）也找得到；base_library.zip 這種內層的 zip 也會打開來看。"""
        module = b'x = 1\n' * 30 + ('path = "C:\\\\work\\\\' + SECRET_WORD + '\\\\app.py"\n').encode('utf-8')
        exe = b'MZ' + bytes(range(256)) * 3 + zlib.compress(module, 9) + b'tail' * 20
        self.assertNotIn(SECRET_WORD.encode('utf-8'), exe)
        self.assertEqual([plain for _position, plain in pub.carved_streams(exe)], [module])
        inner = io.BytesIO()
        with zipfile.ZipFile(inner, 'w', zipfile.ZIP_DEFLATED) as archive:
            archive.writestr('os.pyc', b'\x00' * 40 + CJK_WORD.encode('utf-8') + b'\x00' * 40)
        path = self.make_zip({'App_v1/App.exe': exe, 'App_v1/_internal/base_library.zip': inner.getvalue()})
        findings, _count = pub.check_zip(path, sample_terms())
        where = [item.where for item in findings]
        self.assertEqual(len(findings), 2, findings)
        self.assertTrue(any('壓縮在 exe 裡' in text for text in where), where)
        self.assertTrue(any('base_library.zip!os.pyc' in text for text in where), where)

    def test_tree_check_and_main_check(self):
        """檢查資料夾：不看 .git；有問題的檔案會被指出來。main 的 check 可以一次給資料夾與 zip。"""
        pub.copy_public(self.project, self.target)
        (self.target / '.git').mkdir()
        (self.target / '.git' / 'config').write_text(SECRET_WORD, encoding='utf-8')
        findings, count = pub.check_tree(self.target, sample_terms())
        self.assertEqual(findings, [])
        self.assertEqual(count, len(self.PUBLIC))
        (self.target / 'docs' / 'plan.md').write_text('內部規劃', encoding='utf-8')
        (self.target / 'tools' / 'y.py').write_text('# ' + CJK_WORD + '\n', encoding='utf-8')
        findings, _count = pub.check_tree(self.target, sample_terms())
        self.assertEqual(sorted(item.where for item in findings), ['docs/plan.md', 'tools/y.py'])
        path = self.make_zip({'App_v1/使用說明.txt': b'ok'})
        terms_file = self.project / 'docs' / 'private_terms.txt'
        code, text = self.run_main('check', self.target, path, '--terms', terms_file)
        self.assertEqual(code, 1, text)
        self.assertIn('docs/plan.md', text)
        (self.target / 'docs' / 'plan.md').unlink()
        (self.target / 'tools' / 'y.py').write_text('# ok\n', encoding='utf-8')
        code, text = self.run_main('check', self.target, path, '--terms', terms_file)
        self.assertEqual(code, 0, text)
        code, text = self.run_main('check', self.base / 'nowhere')
        self.assertEqual(code, 2, text)

    def test_history_check_sees_files_removed_in_later_commits(self):
        """git 歷史的檢查：後來的 commit 把檔案拿掉或改乾淨了，以前的 commit 裡的內容還是會被找到。"""
        git = pub.find_git()
        if git is None:
            self.skipTest('這台電腦找不到 git')
        repo = self.base / 'repo'
        repo.mkdir()

        def run(*args):
            """在測試用的 repo 執行 git（作者固定用 noreply 信箱）。"""
            done = subprocess.run([git, '-C', str(repo), '-c', 'user.name=tester',
                                   '-c', 'user.email=1+tester@users.noreply.github.com',
                                   '-c', 'commit.gpgsign=false', '-c', 'core.autocrlf=false'] + list(args),
                                  capture_output=True)
            self.assertEqual(done.returncode, 0, done.stderr.decode('utf-8', errors='replace'))

        run('init', '-q', '-b', 'main')
        (repo / 'README.md').write_text('first ' + SECRET_WORD + '\n', encoding='utf-8')
        (repo / 'ok.py').write_text('x = 1\n', encoding='utf-8')
        run('add', '-A')
        run('commit', '-q', '-m', 'one')
        (repo / 'README.md').write_text('clean now\n', encoding='utf-8')
        run('add', '-A')
        run('commit', '-q', '-m', 'two')
        findings, _count = pub.check_tree(repo, sample_terms())
        self.assertEqual(findings, [])
        findings, commits, blobs = pub.check_history(repo, sample_terms())
        self.assertEqual(commits, 2)
        self.assertEqual(blobs, 3)
        self.assertEqual(len(findings), 1, findings)
        self.assertIn('README.md', findings[0].where)
        code, text = self.run_main('history', repo, '--terms', self.project / 'docs' / 'private_terms.txt')
        self.assertEqual(code, 1, text)
        (repo / 'note.txt').write_text('x\n', encoding='utf-8')
        run('add', '-A')
        run('commit', '-q', '-m', 'three ' + CJK_WORD)
        findings, _commits, _blobs = pub.check_history(repo, sample_terms())
        self.assertEqual(len(findings), 2, findings)
        self.assertTrue(any('訊息' in item.where for item in findings), findings)


class RealProjectTest(unittest.TestCase):
    """這個專案本身：公開範圍裡沒有不該公開的檔案，每個檔案都通過檢查；工具的每個函式都有中文說明。"""

    def test_public_scope_of_this_project(self):
        """公開的清單包含原始碼、測試、工具、說明、授權與截圖；不含 docs 的 .md、zip 與 v2.4 的開發筆記。"""
        names = pub.public_files(PROJECT)
        for name in ('ro_notes.py', 'otp.py', 'build.py', 'LICENSE', 'README.md', '開發說明.md', '第三方授權.txt',
                     '使用說明.txt', '更新說明.txt', 'tools/publish_public.py', 'tools/make_licenses.py',
                     'tests/test_publish.py', 'releases/v2.4-portable/ro_notes_v2.4_portable.py'):
            self.assertIn(name, names)
        self.assertIn(pub.read_version_tag(PROJECT) + '更新說明.txt', names)
        self.assertTrue(any(name.startswith('docs/screenshots/') for name in names))
        self.assertTrue(any(name.startswith('docs/readme/') for name in names))
        for name in names:
            self.assertEqual(pub.check_name(name, name), [], name)
            self.assertFalse(name.startswith('docs/') and not name.endswith('.png'), name)
            self.assertFalse(name.startswith('releases/') and not name.startswith('releases/v2.4-portable/'), name)
        self.assertNotIn('releases/v2.4-portable/README.md', names)
        self.assertNotIn('releases/v2.4-portable/build.py', names)

    def test_every_public_file_passes_the_checks(self):
        """要公開的每一個檔案都通過私人資訊檢查（有私人的字串清單時一起用；公開版沒有那份清單，只做通用檢查）。"""
        terms = pub.load_terms(PROJECT / pub.DEFAULT_TERMS)
        findings = []
        for name in pub.public_files(PROJECT):
            data = (PROJECT / name).read_bytes()
            findings.extend(pub.check_bytes(name, data, terms, pub.is_text_name(name), pub.is_third_party_text(name)))
        self.assertEqual([item.line() for item in findings], [])

    def test_tools_have_chinese_docstrings(self):
        """發布工具與授權條款產生工具：模組、每個類別與函式都有中文說明。"""
        for name in ('publish_public.py', 'make_licenses.py'):
            tree = ast.parse((PROJECT / 'tools' / name).read_text(encoding='utf-8'))
            self.assertTrue(has_chinese(ast.get_docstring(tree)), name)
            missing = [node.name for node in ast.walk(tree)
                       if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not has_chinese(ast.get_docstring(node))]
            self.assertEqual(missing, [], name)

    def test_license_notice_lists_what_is_bundled(self):
        """「第三方授權.txt」：列出每一個包進 exe 的元件、說明 PyInstaller 的例外條款，並附上條款原文與這個程式自己的 MIT 授權。"""
        text = (PROJECT / make_licenses.OUTPUT_NAME).read_text(encoding='utf-8')
        own = (PROJECT / make_licenses.OWN_LICENSE).read_text(encoding='utf-8')
        self.assertTrue(own.startswith('MIT License'))
        self.assertIn('Copyright (c) 2026', own)
        self.assertIn(own.strip(), text)
        for name in ('Python', 'OpenSSL', 'Tcl/Tk', 'libffi', 'zlib', 'bzip2', 'Expat', 'libmpdec', 'Pillow', 'libaom',
                     'cryptography', 'cffi', 'zxing-cpp', 'nanobind', 'zint', 'libzueci', 'PyInstaller',
                     'pyinstaller-hooks-contrib', 'Microsoft Visual C++'):
            self.assertIn('] ' + name, text, name)
        for phrase in ('PYTHON SOFTWARE FOUNDATION LICENSE VERSION 2', 'Apache License', 'Bootloader Exception',
                       'The Python Imaging Library', 'Alliance for Open Media Patent License 1.0',
                       'Licenses and Acknowledgements for Incorporated Software', 'MIT No Attribution',
                       'GNU GENERAL PUBLIC LICENSE', '啟動程式例外'):
            self.assertIn(phrase, text, phrase)
        import importlib.metadata
        self.assertIn('] zxing-cpp ' + importlib.metadata.version('zxing-cpp'), text)
        for name in make_licenses.THIRD_PARTY_SOURCES:
            self.assertTrue((make_licenses.EXTRA_DIR / name).is_file(), name)


if __name__ == '__main__':
    unittest.main()
