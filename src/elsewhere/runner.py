"""Running the command and finding out how it went."""

from __future__ import annotations

import codecs
import os
import re
import shlex
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional, Sequence, Tuple

from .sandbox import Sandbox

_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-_]")
_MOST_BYTES_READ = 512 * 1024


def _or_cp1252(error: UnicodeError) -> Tuple[str, int]:
    """Read single bytes that are not UTF-8 the way Windows and old programs mean them."""
    assert isinstance(error, UnicodeDecodeError)
    return error.object[error.start : error.end].decode("cp1252", "replace"), error.end


codecs.register_error("or-cp1252", _or_cp1252)


class CannotStart(Exception):
    """The command could not even be started."""

    def __init__(self, reason: str, log: Path) -> None:
        super().__init__(reason)
        #: The same thing the way a shell would report it.
        self.outcome = Outcome(127, 0.0, log)


class CannotSimulate(Exception):
    """This system does not let us change what the simulated machine needs changed."""


@dataclass(frozen=True)
class Command:
    """What the user wants to run; `shell` means it was given as one quoted line."""

    argv: Tuple[str, ...]
    shell: bool = False

    @classmethod
    def parse(cls, words: Sequence[str]) -> Command:
        if len(words) == 1 and re.search(r"\s", words[0]):
            return cls(("/bin/sh", "-c", words[0]), shell=True)
        if re.match(r"[A-Za-z_]\w*=", words[0]):
            words = ["env", *words]  # what a shell does with `NODE_ENV=test npm test`
        return cls(tuple(words))

    def __str__(self) -> str:
        return self.argv[2] if self.shell else shlex.join(self.argv)


@dataclass(frozen=True)
class Outcome:
    """How one run ended. `code` is None when the run had to be killed."""

    code: Optional[int]
    seconds: float
    log: Path

    @property
    def ok(self) -> bool:
        return self.code == 0

    def text(self) -> str:
        """The output without colour codes; only the two ends of a very long one."""
        try:
            with open(self.log, "rb") as stream:
                size = os.fstat(stream.fileno()).st_size
                data = stream.read(_MOST_BYTES_READ)
                if size > 2 * _MOST_BYTES_READ:
                    stream.seek(size - _MOST_BYTES_READ)
                    data += b"\n"
                data += stream.read()
        except OSError:
            return ""
        return _ANSI.sub("", data.decode("utf-8", "or-cp1252")).replace("\r", "\n")

    def ending(self) -> str:
        if self.code is None:
            return f"still running after {self.seconds:.0f}s"
        if self.code < 0:
            try:
                return f"killed by {signal.Signals(-self.code).name}"
            except ValueError:
                return f"killed by signal {-self.code}"
        return f"exit code {self.code}"


@dataclass
class _Job:
    process: subprocess.Popen[bytes]
    log: Path
    started: float
    finished: Optional[float] = None


class Runner:
    """Starts the command in one or more sandboxes and waits for all of them."""

    def __init__(self, command: Command, logs: Path, tick: Callable[[float], None]) -> None:
        self.command = command
        self.runs = 0
        self._logs = logs
        self._tick = tick

    def run(self, boxes: Sequence[Sandbox], timeout: float) -> Outcome:
        """Run the command once in every box, all at the same time.

        Returns the first failure, or the slowest success if there is none.
        """
        jobs: List[_Job] = []
        begun = time.monotonic()
        try:
            for box in boxes:
                jobs.append(self._start(box))
            self._wait(jobs, begun, begun + timeout)
        finally:
            for job in jobs:
                _stop(job.process)
        outcomes = [
            Outcome(
                job.process.returncode if job.finished is not None else None,
                (job.finished or time.monotonic()) - job.started,
                job.log,
            )
            for job in jobs
        ]
        failures = [outcome for outcome in outcomes if not outcome.ok]
        if failures:
            return min(failures, key=lambda outcome: outcome.seconds)
        return max(outcomes, key=lambda outcome: outcome.seconds)

    def _start(self, box: Sandbox) -> _Job:
        self.runs += 1
        log = self._logs / f"run-{self.runs:03}.log"
        with open(log, "wb") as output:
            try:
                process = subprocess.Popen(
                    box.wrapper + argv_for(self.command, box),
                    cwd=box.cwd,
                    env=box.env,
                    stdin=subprocess.DEVNULL,
                    stdout=output,
                    stderr=subprocess.STDOUT,
                    # A session of its own: no prompt can wait for a human on
                    # /dev/tty, and everything it leaves behind can be stopped.
                    start_new_session=True,
                    preexec_fn=child_setup(box),
                )
            except subprocess.SubprocessError as error:
                raise CannotSimulate(str(error)) from error
            except OSError as error:
                reason = _obstacle(error, box)
                output.write(reason.encode("utf-8", "replace"))
                raise CannotStart(reason, log) from error
        for hook in box.after_start:
            hook()
        return _Job(process, log, time.monotonic())

    def _wait(self, jobs: List[_Job], begun: float, deadline: float) -> None:
        pause = 0.002
        while True:
            now = time.monotonic()
            for job in jobs:
                if job.finished is None and job.process.poll() is not None:
                    job.finished = now
            if all(job.finished is not None for job in jobs) or now >= deadline:
                return
            self._tick(now - begun)
            time.sleep(pause)
            pause = min(pause * 1.5, 0.05)


def _obstacle(error: OSError, box: Sandbox) -> str:
    if not box.cwd.is_dir():
        return f"no such directory: {box.cwd}"
    if isinstance(error, FileNotFoundError):
        return f"command not found: {error.filename}"
    return f"cannot run {error.filename or 'the command'}: {error.strerror}"


def argv_for(command: Command, box: Sandbox) -> List[str]:
    """The command line, with paths into the project pointing at the copy of it."""
    if box.moved is None:
        return list(command.argv)
    return [relocate(word, *box.moved) for word in command.argv]


def relocate(text: str, old: str, new: str) -> str:
    """Replace the directory `old` with `new`, but leave `old-and-more` alone."""
    return re.sub(re.escape(old) + r"(?![\w.-])", lambda _: new, text)


def child_setup(box: Sandbox) -> Optional[Callable[[], None]]:
    if not box.in_child:
        return None
    hooks = list(box.in_child)

    def setup() -> None:
        for hook in hooks:
            hook()

    return setup


def _stop(process: subprocess.Popen[bytes]) -> None:
    """Stop the command and whatever it left running in the background."""
    if process.poll() is None:
        _signal_group(process.pid, signal.SIGTERM)
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            pass
    _signal_group(process.pid, signal.SIGKILL)
    process.wait()


def _signal_group(group: int, signum: signal.Signals) -> None:
    try:
        os.killpg(group, signum)
    except (ProcessLookupError, PermissionError):
        pass
