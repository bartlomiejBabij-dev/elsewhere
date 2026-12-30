import os
import signal
import time
from pathlib import Path

from elsewhere.runner import CannotSimulate, CannotStart, Command, Outcome, Runner, relocate
from elsewhere.sandbox import Sandbox

from .support import ProjectTest


def is_running(process: int) -> bool:
    try:
        os.kill(process, 0)
        state = Path(f"/proc/{process}/stat").read_text().split()[2]
    except ProcessLookupError:
        return False
    except FileNotFoundError:
        return True  # a Mac has no /proc
    return state != "Z"  # a zombie is gone, only nobody has asked for its exit status yet


class CommandTest(ProjectTest):
    def test_one_quoted_line_goes_to_the_shell(self):
        command = Command.parse(["make && ./check"])
        self.assertEqual(command.argv, ("/bin/sh", "-c", "make && ./check"))
        self.assertEqual(str(command), "make && ./check")

    def test_separate_words_do_not(self):
        command = Command.parse(["echo", "a b", "$HOME"])
        self.assertEqual(command.argv, ("echo", "a b", "$HOME"))
        self.assertEqual(str(command), "echo 'a b' '$HOME'")

    def test_variables_may_come_first(self):
        command = Command.parse(["NODE_ENV=test", "npm", "test"])
        self.assertEqual(command.argv, ("env", "NODE_ENV=test", "npm", "test"))

    def test_relocates_whole_directories_only(self):
        text = "/home/me/shop:/home/me/shop/bin:/home/me/shop-old:/home/me/shopping"
        moved = "/tmp/x:/tmp/x/bin:/home/me/shop-old:/home/me/shopping"
        self.assertEqual(relocate(text, "/home/me/shop", "/tmp/x"), moved)


class RunnerTest(ProjectTest):
    def run_command(self, line: str, timeout: float = 30) -> Outcome:
        runner = Runner(Command.parse([line]), self.temp, lambda _: None)
        return runner.run([Sandbox(dict(self.env), self.project)], timeout)

    def test_reports_how_it_went(self):
        outcome = self.run_command("echo out; echo err >&2; exit 3")
        self.assertEqual((outcome.ok, outcome.code), (False, 3))
        self.assertEqual(outcome.text(), "out\nerr\n")
        self.assertEqual(outcome.ending(), "exit code 3")

    def test_strips_colours(self):
        self.assertEqual(self.run_command(r"printf '\033[31mred\033[0m\n'").text(), "red\n")

    def test_reads_old_encodings(self):
        text = self.run_command(r"printf 'caf\303\251, caf\351\n'").text()
        self.assertEqual(text, "café, café\n")

    def test_names_the_signal(self):
        self.assertEqual(self.run_command("kill -SEGV $$; true").ending(), "killed by SIGSEGV")

    def test_gives_up_on_what_takes_too_long(self):
        started = time.monotonic()
        outcome = self.run_command("echo started; sleep 60", timeout=0.3)
        self.assertLess(time.monotonic() - started, 10)
        self.assertIsNone(outcome.code)
        self.assertIn("started", outcome.text())
        self.assertIn("still running", outcome.ending())

    def test_leaves_nothing_running(self):
        outcome = self.run_command("sleep 60 & echo $!")
        self.assertTrue(outcome.ok)
        orphan = int(outcome.text())
        for _ in range(100):
            if not is_running(orphan):
                return
            time.sleep(0.05)
        os.kill(orphan, signal.SIGKILL)
        self.fail("a background process outlived the command")

    def test_nobody_can_answer_questions(self):
        outcome = self.run_command("read answer && echo got $answer; tty < /dev/tty; true")
        self.assertNotIn("got", outcome.text())

    def test_one_failure_among_many_is_a_failure(self):
        runner = Runner(Command.parse(['test "$COPY" != 1']), self.temp, lambda _: None)
        boxes = [Sandbox({**self.env, "COPY": str(copy)}, self.project) for copy in range(3)]
        self.assertEqual(runner.run(boxes, 30).code, 1)
        self.assertEqual(runner.runs, 3)

    def test_explains_what_cannot_be_started(self):
        runner = Runner(Command(("no-such-program",)), self.temp, lambda _: None)
        with self.assertRaisesRegex(CannotStart, "command not found: no-such-program") as caught:
            runner.run([Sandbox(dict(self.env), self.project)], 5)
        self.assertEqual(caught.exception.outcome.text(), "command not found: no-such-program")

    def test_knows_what_the_system_refuses_to_simulate(self):
        def refuse() -> None:
            raise PermissionError("not on this machine")

        runner = Runner(Command(("true",)), self.temp, lambda _: None)
        box = Sandbox(dict(self.env), self.project, in_child=[refuse])
        with self.assertRaises(CannotSimulate):
            runner.run([box], 5)
