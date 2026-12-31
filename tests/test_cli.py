import json
import os
import shutil
import signal
import subprocess
import sys
import time
import unittest

from elsewhere import __version__

from .support import SOURCE, ProjectTest


class OptionsTest(ProjectTest):
    def assertComplains(self, message, *arguments):
        result = self.elsewhere(*arguments)
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn(message, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(os.listdir(self.temp), [], "left something behind")

    def test_help_and_version(self):
        self.assertIn("It works on my machine", self.elsewhere("--help").stdout)
        self.assertEqual(self.elsewhere("--version").stdout, f"elsewhere {__version__}\n")

    def test_list(self):
        listing = self.elsewhere("--list").stdout
        for name in ("clone", "kiribati", "future"):
            self.assertRegex(listing, rf"(?m)^  {name} ")

    def test_mistakes(self):
        self.assertComplains("unrecognized arguments: --onyl", "--onyl", "clone", "true")
        self.assertComplains("no machine called 'mars'", "--only", "mars", "true")
        self.assertComplains("no machine called 'mars'", "--skip", "clone,mars", "true")
        self.assertComplains("no machine called 'mars'", "--shell", "mars")
        self.assertComplains("invalid number of seconds", "--timeout", "0", "true")
        self.assertComplains("--timeout", "--timeout", "soon", "true")
        self.assertComplains("command not found: no-such-program", "no-such-program")
        self.assertComplains("what should I run?")

    def test_the_command_keeps_its_own_options(self):
        report = self.report("--only", "ci", "echo", "--only", "--json", "-v")
        self.assertEqual(report["command"], "echo --only --json -v")
        report = self.report("--only", "ci", "--", "echo", "--")
        self.assertEqual(report["command"], "echo --")

    def test_choosing_machines(self):
        def chosen(*options):
            return [machine["id"] for machine in self.report(*options, "true")["machines"]]

        self.assertEqual(chosen("--only", "samoa,clone"), ["clone", "samoa"])
        quick = ["clone", "shell", "laptop", "airplane", "ci", "kiribati"]
        self.assertEqual(chosen("--quick"), quick)
        rest = ["clone", "shell", "airplane", "kiribati"]
        self.assertEqual(chosen("--quick", "--skip", "ci, laptop"), rest)

    @unittest.skipUnless(shutil.which("make"), "needs make")
    def test_guesses_the_command(self):
        self.write({"Makefile": "test:\n\t@echo tested\n"})
        result = self.elsewhere("--only", "ci")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("`make test`, because of Makefile", result.stdout)


class ReportTest(ProjectTest):
    def test_says_why_and_exits_with_1(self):
        self.env["API_KEY"] = "secret"
        self.write({"check.sh": 'echo Error: no key >&2; test -n "$API_KEY"'})
        result = self.elsewhere("--only", "shell,ci", "sh", "check.sh")
        self.assertEqual(result.returncode, 1)
        self.assertRegex(result.stdout, r"✗ teammate's shell .*\n +why  needs API_KEY from your")
        self.assertRegex(result.stdout, r"✓ CI server ")
        self.assertIn("but not on 1 of 2 others: teammate's shell.", result.stdout)
        self.assertNotIn("\x1b", result.stdout, "no colours in a pipe")

    def test_keeps_only_the_logs_of_failed_runs(self):
        result = self.elsewhere("--only", "ci,kiribati", 'echo hello; test -z "$CI"')
        (scratch,) = self.temp.iterdir()
        self.assertEqual([path.name for path in scratch.iterdir()], ["logs"])
        (log,) = (scratch / "logs").iterdir()
        self.assertEqual((log.name, log.read_text()), ("ci.log", "hello\n"))
        self.assertIn(str(log.parent), result.stdout)

    def test_leaves_nothing_behind_when_all_is_well(self):
        self.assertEqual(self.elsewhere("--quick", "true").returncode, 0)
        self.assertEqual(list(self.temp.iterdir()), [])

    def test_json_goes_alone_to_stdout(self):
        result = self.elsewhere("--json", "--only", "ci", "true")
        self.assertTrue(json.loads(result.stdout)["works_elsewhere"])
        self.assertIn("CI server", result.stderr)

    def test_colours_on_demand(self):
        result = self.elsewhere("--color", "always", "--only", "ci", "true")
        self.assertIn("\x1b[32m", result.stdout)

    def test_survives_a_terminal_without_unicode(self):
        self.env.update(LC_ALL="C", PYTHONUTF8="0", PYTHONIOENCODING="ascii")
        result = self.elsewhere("--only", "ci", "echo", "żółć")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("+ CI server", result.stdout)


class HonestyTest(ProjectTest):
    def test_a_command_that_does_not_work_here_either(self):
        result = self.elsewhere("echo 'Error: no luck' >&2; exit 1")
        self.assertEqual(result.returncode, 2)
        self.assertIn("Error: no luck", result.stdout)
        self.assertIn("does not even work on your machine", result.stdout)

    def test_no_machine_to_try_it_on(self):
        result = self.elsewhere("--only", "clone", "true")
        self.assertEqual(result.returncode, 2)
        self.assertIn("not inside a git repository", result.stdout)
        self.assertIn("Nothing could be tried", result.stdout)

    def test_a_command_that_works_only_once(self):
        result = self.elsewhere("--only", "kiribati", "mkdir only-once")
        self.assertEqual(result.returncode, 2)
        self.assertIn("worked on your machine once, but not any more", result.stdout)

    def test_a_command_that_fails_now_and_then(self):
        # Fails on the second run, which happens to be the first one in Kiribati.
        line = f"echo >> '{self.temp}/runs'; test $(wc -l < '{self.temp}/runs') != 2"
        verdict = self.on("kiribati", line)
        self.assertEqual((verdict["result"], verdict["note"]), ("flaky", "failed 1 of 3 runs"))

    def test_a_command_that_hangs(self):
        verdict = self.on("ci", "--timeout", "1", 'test -z "$CI" || sleep 60')
        self.assertBreaks(verdict, "behaves differently when CI=true")
        self.assertIn("still running after 1s", verdict["got"])

    @unittest.skipIf(sys.version_info >= (3, 15), "Windows is no different by now")
    def test_the_demo_finds_what_is_wrong_with_it(self):
        # The demo runs `python3`, which need not be the version that runs this test.
        self.write({"bin/python3": f'#!/bin/sh\nexec "{sys.executable}" "$@"\n'}, self.folder)
        (self.folder / "bin/python3").chmod(0o755)
        self.env["PATH"] = f"{self.folder}/bin:{self.env['PATH']}"
        machines = "clone,shell,windows,kiribati,twins,ci,samoa,docker"
        report = self.report("--demo", "--only", machines)
        failed = (item for item in report["machines"] if item["result"] == "fail")
        broken = {item["id"]: item["why"] for item in failed}
        self.assertEqual(
            broken,
            {
                "clone": ["needs config/rates.json, which is not in git"],
                "shell": ["needs SHOP_API_KEY from your shell"],
                "kiribati": ["depends on the local time zone"],
                "windows": ["reads or writes text without naming its encoding"],
                "twins": ["cannot run twice at the same time"],
            },
        )


class InterruptionTest(ProjectTest):
    def start(self, *arguments):
        self.env["PYTHONPATH"] = str(SOURCE)
        process = subprocess.Popen(
            [sys.executable, "-m", "elsewhere", *arguments],
            cwd=self.project,
            env=self.env,
            stdout=subprocess.PIPE,
            text=True,
            # Shells make background jobs deaf to Ctrl-C, and the tests may run in one.
            preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL),
        )
        self.addCleanup(process.stdout.close)
        deadline = time.monotonic() + 10
        while not (self.project / "started").exists():
            if time.monotonic() > deadline:
                process.kill()
                self.fail("the command never started")
            time.sleep(0.05)
        return process

    def test_ctrl_c(self):
        process = self.start("touch started; sleep 60")
        process.send_signal(signal.SIGINT)
        self.assertEqual(process.wait(timeout=20), 130)
        self.assertIn("Interrupted.", process.stdout.read())
        self.assertEqual(list(self.temp.iterdir()), [])

    def test_kill(self):
        process = self.start("touch started; sleep 60")
        process.terminate()
        self.assertEqual(process.wait(timeout=20), 128 + signal.SIGTERM)
        self.assertEqual(list(self.temp.iterdir()), [])


class ShellTest(ProjectTest):
    def test_opens_a_shell_on_that_machine(self):
        self.write({"a.txt": "a"})
        self.commit()
        self.write({"b.txt": "b", "shell": '#!/bin/sh\necho "files:" *\nexit 7\n'})
        (self.project / "shell").chmod(0o755)
        self.env["SHELL"] = str(self.project / "shell")
        result = self.elsewhere("--shell", "clone")
        self.assertEqual(result.returncode, 7)
        self.assertIn("You are on: fresh clone", result.stdout)
        self.assertIn("missing here: b.txt, shell", result.stdout)
        self.assertIn("files: a.txt\n", result.stdout)
        self.assertEqual(list(self.temp.iterdir()), [])
