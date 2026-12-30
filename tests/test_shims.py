import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

from elsewhere import shims

from .support import ProjectTest


class ListingsTest(ProjectTest):
    def setUp(self) -> None:
        super().setUp()
        self.write({f"files/{name}.txt": "" for name in "abcdefgh"})
        self.changes = shims.reverse_listings(self.folder, self.env)

    def listing(self, *command: str, reversed: bool) -> str:
        env = {**self.env, **(self.changes if reversed else {})}
        result = subprocess.run(command, cwd=self.project, env=env, capture_output=True, text=True)
        self.assertEqual(result.stderr, "")
        return result.stdout

    def assertReverses(self, *command: str) -> None:
        usual, other = (self.listing(*command, reversed=flag).split() for flag in (False, True))
        self.assertEqual(len(usual), 8)
        self.assertEqual(other, usual[::-1])
        self.assertTrue(shims.was_used(self.folder))

    def assertPython(self, expression: str) -> None:
        self.assertReverses(sys.executable, "-c", f"import glob, os, pathlib; print(*{expression})")

    def test_python_listdir(self):
        self.assertPython("os.listdir('files')")

    def test_python_scandir(self):
        self.assertPython("[entry.name for entry in os.scandir('files')]")

    def test_python_glob(self):
        self.assertPython("glob.glob('files/*')")

    def test_python_walk(self):
        self.assertPython("[name for _, _, names in os.walk('files') for name in names]")

    def test_python_pathlib(self):
        self.assertPython("pathlib.Path('files').iterdir()")

    def test_python_still_deletes_directories(self):
        script = "import shutil; shutil.rmtree('files')"
        self.listing(sys.executable, "-c", script, reversed=True)
        self.assertFalse((self.project / "files").exists())

    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_node(self):
        for script in (
            "console.log(fs.readdirSync('files').join(' '))",
            "fs.readdir('files', (error, names) => console.log(names.join(' ')))",
            "fs.promises.readdir('files').then((names) => console.log(names.join(' ')))",
        ):
            self.assertReverses("node", "-e", script)
        script = "import { readdirSync } from 'fs'; console.log(readdirSync('files').join(' '))"
        self.assertReverses("node", "--input-type=module", "-e", script)

    def test_says_when_nothing_was_listed(self):
        self.listing(sys.executable, "-c", "print(1)", reversed=True)
        self.assertFalse(shims.was_used(self.folder))


class EncodingTest(ProjectTest):
    #: Since version 3.15, Python uses UTF-8 on Windows as well.
    cp1252 = sys.version_info < (3, 15)

    def run_python(self, code: str, **env: str) -> "subprocess.CompletedProcess[bytes]":
        self.write({"menu.txt": "café"})
        folder = Path(tempfile.mkdtemp(dir=self.folder))
        changes = shims.default_to_cp1252(folder, self.env)
        imports = "import io, locale, os, pathlib, pickle, subprocess, sys"
        result = subprocess.run(
            [sys.executable, "-c", f"{imports}\n{textwrap.dedent(code)}"],
            cwd=self.project,
            env={**self.env, **changes, **env},
            capture_output=True,
        )
        self.used = shims.was_used(folder)
        return result

    def assertPrints(self, text: str, code: str, **env: str) -> None:
        result = self.run_python(f"print(ascii({code}))", **env)
        self.assertEqual((result.stdout.strip(), result.stderr), (ascii(text).encode(), b""))

    def test_reading_without_an_encoding(self):
        misread = "cafÃ©" if self.cp1252 else "café"
        for locale in ("C.UTF-8", "POSIX"):
            with self.subTest(locale=locale):
                self.assertPrints(misread, "open('menu.txt').read()", LC_ALL=locale)
                self.assertPrints(misread, "pathlib.Path('menu.txt').read_text()", LC_ALL=locale)
                self.assertPrints(misread, "os.popen('cat menu.txt').read()", LC_ALL=locale)
        self.assertEqual(self.used, self.cp1252)

    def test_naming_the_encoding_helps(self):
        self.assertPrints("café", "open('menu.txt', encoding='utf-8').read()")
        self.assertPrints("café", "pathlib.Path('menu.txt').read_text('utf-8')")
        self.assertPrints("café", "open('menu.txt', 'rb').read().decode()")

    def test_output(self):
        broken = self.run_python("print('\\u2713')")
        self.assertEqual(b"UnicodeEncodeError: 'charmap'" in broken.stderr, self.cp1252)
        self.assertEqual(self.run_python("print('\\u2713', file=sys.stderr)").returncode, 0)
        fixed = self.run_python("print('\\u2713')", PYTHONIOENCODING="utf-8")
        self.assertEqual(fixed.stdout.decode().strip(), "✓")

    def test_both_ends_of_a_pipe_agree(self):
        code = """
        child = [sys.executable, "-c", "print(input() + ' \\\\u2026')"]
        result = subprocess.run(child, input="caf\\u00e9", stdout=subprocess.PIPE, text=True)
        assert result.stdout == "caf\\u00e9 \\u2026\\n", ascii(result)
        """
        for locale in ("C.UTF-8", "POSIX"):
            with self.subTest(locale=locale):
                self.assertEqual(self.run_python(code, LC_ALL=locale).stderr, b"")

    def test_whoever_chose_utf8_gets_it(self):
        self.assertPrints("café", "open('menu.txt').read()", PYTHONUTF8="1")
        self.assertEqual(self.run_python("print('\\u2713')", PYTHONUTF8="1").returncode, 0)
        self.assertFalse(self.used)

    def test_open_is_still_open(self):
        self.assertPrints("open", "open.__name__")
        self.assertPrints(
            "café", "pickle.loads(pickle.dumps(open))('menu.txt', encoding='utf-8').read()"
        )


class SleepTest(ProjectTest):
    def test_sleeps(self):
        changes = shims.sleep_with_faketime(self.folder, self.env)
        code = """
        import pickle, time
        begun = time.monotonic()
        pickle.loads(pickle.dumps(time.sleep))(0.1)
        assert 0.1 <= time.monotonic() - begun < 5
        try:
            time.sleep(-1)
        except ValueError:
            print("fine")
        """
        result = subprocess.run(
            [sys.executable, "-c", textwrap.dedent(code)],
            env={**self.env, **changes},
            capture_output=True,
            text=True,
        )
        self.assertEqual((result.stdout, result.stderr), ("fine\n", ""))
