"""One program per machine that works here but breaks there, and one that is fine anywhere."""

import os
import resource
import shutil
import socket
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from elsewhere.network import NamespaceAirgap, SeatbeltAirgap

from .support import ProjectTest

PYTHON = sys.executable
NEEDS_CORES = "needs a second CPU core that programs can be kept away from"
HAS_CORES = hasattr(os, "sched_getaffinity") and len(os.sched_getaffinity(0)) > 1


class MachineTest(ProjectTest):
    def script(self, text: str) -> str:
        self.write({"check.py": text})
        return "check.py"


class NoFalseAlarmTest(MachineTest):
    def test_a_clean_project_works_everywhere(self):
        self.write(
            {
                "shop/__init__.py": "",
                "shop/prices.py": """
                    import json
                    from pathlib import Path

                    def price(product):
                        path = Path(__file__).with_name("prices.json")
                        return json.loads(path.read_text(encoding="utf-8"))[product]
                """,
                "shop/prices.json": '{"café crème": 3}',
                "test_shop.py": """
                    import os, socket, tempfile, unittest
                    from datetime import datetime, timezone
                    from shop.prices import price

                    class ShopTest(unittest.TestCase):
                        def test_price(self):
                            self.assertEqual(price("caf\\u00e9 cr\\u00e8me"), 3)

                        def test_date(self):
                            day = datetime.fromtimestamp(0, timezone.utc).date().isoformat()
                            self.assertEqual(day, "1970-01-01")

                        def test_files(self):
                            with tempfile.TemporaryDirectory() as folder:
                                for name in "abc":
                                    open(os.path.join(folder, name), "w").close()
                                self.assertEqual(sorted(os.listdir(folder)), ["a", "b", "c"])

                        def test_localhost(self):
                            with socket.create_server(("127.0.0.1", 0)) as server:
                                socket.create_connection(server.getsockname(), 5).close()

                    unittest.main()
                """,
            }
        )
        self.commit()
        report = self.report(PYTHON, "test_shop.py")
        self.assertEqual(len(report["machines"]), 17)
        for verdict in report["machines"]:
            with self.subTest(verdict["id"]):
                self.assertIn(verdict["result"], ("pass", "skip"), verdict)
        self.assertTrue(report["works_elsewhere"])


class FreshCloneTest(MachineTest):
    def test_a_forgotten_file(self):
        self.write({"check.sh": "cat config/rates.json"})
        self.commit()
        self.write({"config/rates.json": "{}", "notes.txt": "", "drafts/one.txt": ""})
        verdict = self.on("clone", "sh", "check.sh")
        self.assertBreaks(verdict, "needs config/rates.json, which is not in git")
        self.assertEqual(verdict["fix"], "git add config/rates.json")
        self.assertIn("config/rates.json", verdict["got"])

    def test_an_ignored_file(self):
        self.write({"check.sh": ". ./.env && test -n $KEY", ".gitignore": ".env\n*.log\n"})
        self.commit()
        self.write({".env": "KEY=1", "debug.log": ""})
        verdict = self.on("clone", "sh", "check.sh")
        self.assertBreaks(verdict, "needs .env, which git ignores")

    def test_the_command_itself(self):
        self.write({"notes.txt": ""})
        self.commit()
        self.write({"check.sh": "#!/bin/sh\n", "drafts/one.txt": ""})
        (self.project / "check.sh").chmod(0o755)
        verdict = self.on("clone", "./check.sh")
        self.assertBreaks(verdict, "needs check.sh, which is not in git")
        self.assertEqual(verdict["got"], "command not found: ./check.sh")

    def test_the_current_directory(self):
        self.write({"notes.txt": ""})
        self.commit()
        self.write({"app/check.sh": "true"})
        verdict = self.on("clone", "sh", "check.sh", cwd=self.project / "app")
        self.assertBreaks(verdict, "needs app/check.sh, which is not in git")
        self.assertEqual(verdict["got"], "no such directory: app")

    def test_two_forgotten_files(self):
        self.write({"check.sh": "cat one.txt && cat two.txt"})
        self.commit()
        self.write({"one.txt": "", "two.txt": "", "three.txt": ""})
        verdict = self.on("clone", "sh", "check.sh")
        self.assertEqual(
            sorted(verdict["why"]),
            ["needs one.txt, which is not in git", "needs two.txt, which is not in git"],
        )

    def test_either_of_two_files(self):
        self.write({"check.sh": "cat one.txt || cat two.txt"})
        self.commit()
        self.write({"one.txt": "", "two.txt": "", "three.txt": ""})
        verdict = self.on("clone", "sh", "check.sh")
        self.assertBreaks(verdict, "needs one.txt or two.txt, which is not in git")

    def test_uncommitted_edits_are_nobodys_fault(self):
        self.write({"check.sh": "false"})
        self.commit()
        self.write({"check.sh": "true", "notes.txt": ""})
        self.assertWorks(self.on("clone", "sh", "check.sh"))

    def test_outside_of_a_repository(self):
        verdict = self.on("clone", "true")
        self.assertEqual(verdict["result"], "skip")
        self.assertEqual(verdict["note"], "not inside a git repository")

    def test_in_a_subdirectory(self):
        self.write({"app/check.sh": "cat ../shared.txt"})
        self.commit()
        self.write({"shared.txt": ""})
        verdict = self.on("clone", "sh", "check.sh", cwd=self.project / "app")
        self.assertBreaks(verdict, "needs shared.txt, which is not in git")


class TeammatesShellTest(MachineTest):
    def test_a_variable(self):
        self.env.update(API_KEY="secret", EDITOR="vim", PAGER="less", NODE_ENV="test")
        verdict = self.on("shell", 'test -n "$API_KEY"')
        self.assertBreaks(verdict, "needs API_KEY from your shell")
        self.assertIn("-u API_KEY", verdict["see"])

    def test_either_of_two_variables(self):
        self.env.update(TOKEN_A="1", TOKEN_B="2", EDITOR="vim")
        verdict = self.on("shell", 'test -n "$TOKEN_A$TOKEN_B"')
        self.assertBreaks(verdict, "needs TOKEN_A or TOKEN_B from your shell")

    def test_does_not_mistake_our_variables_for_yours(self):
        self.env.pop("PYTHONDONTWRITEBYTECODE")
        verdict = self.on("shell", "true")
        self.assertEqual((verdict["runs"], verdict["note"]), (0, "no different from yours"))

    def test_never_shows_the_value(self):
        self.env.update(API_KEY="hunter2")
        result = self.elsewhere("--only", "shell", 'test -n "$API_KEY"')
        self.assertIn("API_KEY", result.stdout)
        self.assertNotIn("hunter2", result.stdout + result.stderr)


class NewLaptopTest(MachineTest):
    def test_a_personal_file(self):
        self.write({".config/shop/token": "", ".netrc": "", ".vimrc": ""}, root=self.home)
        verdict = self.on("laptop", "cat ~/.config/shop/token")
        self.assertBreaks(verdict, "needs ~/.config/shop from your home directory")
        self.assertIn("~/.config/shop/token", verdict["got"])

    def test_installed_tools_are_nobodys_fault(self):
        self.write({".cargo/bin/tool": "", ".netrc": ""}, root=self.home)
        self.assertWorks(self.on("laptop", "cat ~/.cargo/bin/tool"))

    def test_your_files_survive(self):
        # Whatever goes wrong here, nothing outside the folder of this test gets deleted.
        inside = f"case \"$HOME\" in '{self.folder}'/*) ;; *) exit 1 ;; esac"
        self.write({".netrc": "precious", ".nvm/nvm.sh": "precious"}, root=self.home)
        self.assertWorks(self.on("laptop", f"{inside}; rm -rf ~/.nvm ~/.netrc; touch ~/.netrc"))
        self.assertFalse((self.home / ".nvm").exists(), "the run on your own machine deletes it")
        self.write({".nvm/nvm.sh": "precious"}, root=self.home)
        command = f"{inside}; test \"$HOME\" = '{self.home}' || rm -rf ~/.nvm"
        self.assertWorks(self.on("laptop", command))
        self.assertEqual((self.home / ".nvm/nvm.sh").read_text(), "precious")


class AirplaneModeTest(MachineTest):
    @unittest.skipUnless(NamespaceAirgap.works(), "needs network namespaces")
    def test_another_machine(self):
        # Our own address on the local network is as far away as the internet.
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            try:
                probe.connect(("192.0.2.1", 9))
            except OSError:
                self.skipTest("needs a network")
            address = probe.getsockname()[0]
        with socket.create_server((address, 0)) as server:
            port = server.getsockname()[1]
            check = self.script(
                f"import socket; socket.create_connection(({address!r}, {port}), 5)"
            )
            verdict = self.on("airplane", PYTHON, check)
        self.assertBreaks(verdict, "needs the internet")
        self.assertIn("unreachable", verdict["got"])

    @unittest.skipUnless(NamespaceAirgap.works(), "needs network namespaces")
    def test_says_which_host(self):
        check = self.script(
            """
            import socket
            try:
                socket.getaddrinfo("api.example.com", 443)
            except OSError:
                pass
            """
        )
        verdict = self.on("airplane", PYTHON, check)
        self.assertWorks(verdict)
        self.assertEqual(verdict["note"], "works, but looks for api.example.com")

    @unittest.skipUnless(SeatbeltAirgap.works(), "needs the macOS sandbox")
    def test_another_machine_from_a_mac(self):
        # Nobody has this address. It takes forever to connect to it, unless that is forbidden.
        check = self.script(
            """
            import socket
            try:
                socket.create_connection(("192.0.2.1", 9), 0.2)
            except PermissionError:
                raise SystemExit("Could not resolve host: api.example.com")
            except OSError:
                pass
            """
        )
        verdict = self.on("airplane", PYTHON, check)
        self.assertBreaks(verdict, "needs the internet: api.example.com")

    @unittest.skipUnless(SeatbeltAirgap.works(), "needs the macOS sandbox")
    def test_a_command_with_a_sandbox_of_its_own(self):
        profile = "(version 1)(allow default)"
        verdict = self.on("airplane", "sandbox-exec", "-p", profile, "true")
        self.assertEqual(verdict["result"], "skip", verdict)
        self.assertIn("any macOS sandbox", verdict["note"])

    def test_services_on_localhost_stay_reachable(self):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"x" * 300_000)

            def log_message(self, *_):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        check = self.script(
            f"""
            from urllib.request import ProxyHandler, build_opener
            for _ in range(5):
                page = build_opener(ProxyHandler({{}})).open("http://localhost:{server.server_port}")
                assert len(page.read()) == 300_000
            """
        )
        self.assertWorks(self.on("airplane", PYTHON, check))


class SettingsTest(MachineTest):
    def test_ci(self):
        verdict = self.on("ci", 'test -z "$CI"')
        self.assertBreaks(verdict, "behaves differently when CI=true")
        self.assertTrue(verdict["see"].startswith("CI=true "))

    def test_not_ci(self):
        self.env["CI"] = "true"
        verdict = self.on("ci", 'test -n "$CI"')
        self.assertBreaks(verdict, "only works when CI is set")
        self.assertEqual(verdict["name"], "somebody's laptop")

    def test_terminal(self):
        verdict = self.on("ci", 'test "$TERM" != dumb')
        self.assertBreaks(verdict, "needs a terminal that can do more")

    def test_locale(self):
        verdict = self.on("docker", 'test -n "$LC_ALL"')
        self.assertBreaks(verdict, "needs a locale to be set")
        self.assertTrue(verdict["see"].startswith("env -u LC_ALL "), verdict["see"])

    def test_python_does_not_need_a_locale(self):
        self.write({"menu.txt": "café"})
        self.assertWorks(self.on("docker", PYTHON, "-c", "print(open('menu.txt').read())"))

    def test_no_difference_no_run(self):
        self.env["TZ"] = "Pacific/Kiritimati"
        verdict = self.on("kiribati", "true")
        self.assertEqual((verdict["runs"], verdict["note"]), (0, "no different from yours"))

    def test_user(self):
        verdict = self.on("docker", 'test -n "$USER"')
        self.assertBreaks(verdict, "needs the USER variable")

    def test_east_of_midnight(self):
        # New Year's Day, eleven in the morning in Greenwich.
        check = self.script("import time; assert time.localtime(1767265200).tm_mday == 1")
        self.env["TZ"] = "UTC"
        verdict = self.on("kiribati", PYTHON, check)
        self.assertBreaks(verdict, "depends on the local time zone")
        self.assertEqual(verdict["see"], f"TZ=Pacific/Kiritimati {PYTHON} check.py")
        self.assertWorks(self.on("samoa", PYTHON, check))

    def test_west_of_midnight(self):
        # The same day at nine.
        check = self.script("import time; assert time.localtime(1767258000).tm_mday == 1")
        self.env["TZ"] = "UTC"
        self.assertBreaks(self.on("samoa", PYTHON, check), "depends on the local time zone")
        self.assertWorks(self.on("kiribati", PYTHON, check))

    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_language(self):
        verdict = self.on("istanbul", "node", "-e", "if (1.5.toLocaleString() !== '1.5') throw 1")
        self.assertBreaks(verdict, "depends on the language of the system")

    def test_a_language_that_is_not_installed(self):
        command = """case "$LANG" in tr*) echo 'unsupported locale setting'; exit 1 ;; esac"""
        verdict = self.on("istanbul", command)
        self.assertEqual(verdict["result"], "skip")
        self.assertIn("not installed", verdict["note"])


class AnotherFolderTest(MachineTest):
    def setUp(self) -> None:
        super().setUp()
        # Unlike everywhere else, there must be no space in any path to begin with.
        place = Path(os.path.realpath(tempfile.mkdtemp(prefix="elsewhere-test-")))
        self.addCleanup(shutil.rmtree, place, ignore_errors=True)
        self.project = place / "project"
        self.project.mkdir()
        self.env["TMPDIR"] = str(place)

    def test_a_space(self):
        self.write({"check.sh": "cd $PWD && true"})
        self.commit()
        verdict = self.on("folder", "bash", "check.sh")
        self.assertBreaks(verdict, "cannot handle a space in the path of the project")

    def test_an_accent(self):
        self.write({"check.py": "import os; os.getcwd().encode('ascii')"})
        self.commit()
        verdict = self.on("folder", PYTHON, "check.py")
        self.assertBreaks(verdict, "cannot handle a non-ASCII letter in the path of the project")

    def test_an_absolute_path(self):
        self.write({"where.txt": str(self.project), "check.sh": 'test "$PWD" = "$(cat where.txt)"'})
        self.commit()
        verdict = self.on("folder", "sh", "check.sh")
        self.assertBreaks(verdict, "only works in its current directory")
        self.assertIn("absolute paths", verdict["fix"])


class HardwareTest(MachineTest):
    def test_disk(self):
        self.write({f"files/{name}": "" for name in "abcdef"})
        order = os.listdir(self.project / "files")
        check = self.script(f"import os; assert os.listdir('files') == {order}")
        verdict = self.on("disk", PYTHON, check)
        self.assertBreaks(verdict, "depends on the order in which the disk lists files")

    def test_disk_without_any_listing(self):
        verdict = self.on("disk", "true")
        self.assertEqual(verdict["result"], "skip")

    @unittest.skipIf(sys.version_info >= (3, 15), "UTF-8 is the default by now")
    def test_text_files_on_windows(self):
        self.write({"menu.txt": "café"})
        check = self.script("assert open('menu.txt').read() == 'caf\\u00e9'")
        verdict = self.on("windows", PYTHON, check)
        self.assertBreaks(verdict, "reads or writes text without naming its encoding")
        self.assertEqual(verdict["see"], "elsewhere --shell windows")

    @unittest.skipIf(sys.version_info >= (3, 15), "UTF-8 is the default by now")
    def test_output_on_windows(self):
        verdict = self.on("windows", PYTHON, "-c", "print('\u2713')")
        self.assertBreaks(verdict, "leaves the encoding of its output to the system")
        self.assertTrue(verdict["see"].startswith("PYTHONIOENCODING=cp1252 "))

    def test_windows_does_not_matter_to_others(self):
        self.assertEqual(self.on("windows", "echo", "✓")["result"], "skip")

    def test_symlinked_temp(self):
        check = self.script(
            """
            import os, tempfile
            assert os.path.realpath(tempfile.gettempdir()) == tempfile.gettempdir()
            """
        )
        verdict = self.on("mac", PYTHON, check)
        self.assertBreaks(verdict, "gets confused when the temp folder is behind a symlink")

    def test_temp_folder_by_name(self):
        verdict = self.on("mac", f"test \"$TMPDIR\" = '{self.temp}'")
        self.assertBreaks(verdict, "only works if the temp folder stays where it is")

    def test_open_files(self):
        def plenty():
            resource.setrlimit(resource.RLIMIT_NOFILE, (2048, hard))

        _, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        check = self.script("files = [open('check.py') for _ in range(300)]")
        verdict = self.on("mac", PYTHON, check, preexec_fn=plenty)
        self.assertBreaks(verdict, "keeps more than 256 files open at once")
        self.assertIn("Too many open files", verdict["got"])

    @unittest.skipUnless(HAS_CORES, NEEDS_CORES)
    def test_one_core(self):
        check = self.script(
            """
            import os
            from concurrent.futures import ThreadPoolExecutor
            ThreadPoolExecutor(len(os.sched_getaffinity(0)) - 1)
            """
        )
        verdict = self.on("vps", PYTHON, check)
        self.assertBreaks(verdict, "needs more than one CPU")

    def test_busy(self):
        check = self.script(
            """
            import time
            begun, used = time.monotonic(), time.process_time()
            while time.monotonic() < begun + 0.6:
                pass
            assert time.process_time() - used > 0.3, "too slow"
            """
        )
        verdict = self.on("busy", PYTHON, check)
        self.assertBreaks(verdict, "is a race: it fails when the CPU is busy")

    def lock(self) -> str:
        # Not `mkdir`: in Ubuntu 26.04, two of them now and then both succeed.
        check = self.script(
            """
            import os, sys, time
            os.mkdir(sys.argv[1])
            time.sleep(0.5)
            os.rmdir(sys.argv[1])
            """
        )
        self.commit()
        return check

    def test_two_at_once(self):
        verdict = self.on("twins", PYTHON, self.lock(), str(self.temp / "lock"))
        self.assertBreaks(verdict, "cannot run twice at the same time")

    def test_two_at_once_in_checkouts_of_their_own(self):
        self.assertWorks(self.on("twins", PYTHON, self.lock(), "lock"))


@unittest.skipUnless(
    sys.platform == "linux" and shutil.which("faketime"), "needs faketime, on Linux"
)
@unittest.skipIf("FAKETIME" in os.environ, "cannot look a year ahead from next year")
class NextYearTest(MachineTest):
    def test_next_year(self):
        check = self.script(
            """
            import os, time
            today = int(os.environ["TODAY"])
            assert time.time() < today + 100.5 * 86400, "expired"
            """
        )
        self.env.update(TODAY=str(int(time.time())), TZ="UTC")
        verdict = self.on("future", PYTHON, check)
        today = datetime.now(timezone.utc).date()
        last, first = today + timedelta(100), today + timedelta(101)
        self.assertBreaks(verdict, f"works on {last}, but no longer on {first}")

    def test_waiting_takes_no_longer_next_year(self):
        check = self.script(
            """
            import subprocess, threading, time
            begun = time.monotonic()
            time.sleep(0.1)
            threading.Event().wait(0.1)
            subprocess.run(["sleep", "0.1"], timeout=5)
            assert 0.3 <= time.monotonic() - begun < 5
            """
        )
        self.assertWorks(self.on("future", PYTHON, check))

    def test_does_not_blame_the_command_for_faketime(self):
        verdict = self.on("future", 'test -z "$FAKETIME"')
        self.assertEqual(verdict["result"], "skip")
        self.assertIn("faketime", verdict["note"])
