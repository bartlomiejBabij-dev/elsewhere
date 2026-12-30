"""The machines that are not yours.

Every machine is a list of *differences* from your own. A command that breaks on
a machine is run again with fewer and fewer of them until it is clear which one
matters, so a machine may differ in several ways and still give one answer.
"""

from __future__ import annotations

import itertools
import os
import re
import resource
import shlex
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Callable, Collection, Dict, Iterator, List, Mapping, Optional, Sequence, Type

from . import detect, home, network, shims
from .evidence import mentioned
from .runner import Command, Outcome
from .sandbox import Sandbox
from .workspace import Workspace, remove


@dataclass(frozen=True)
class Difference:
    """One way in which another machine is not like yours."""

    key: str
    #: What is true about the command if this difference breaks it.
    why: str
    #: What to do about it.
    fix: str = ""
    #: Variables that change; None means the variable is not set at all.
    env: Mapping[str, Optional[str]] = field(default_factory=dict)


_LOCALE = (
    "LANG",
    "LANGUAGE",
    "LC_ALL",
    "LC_ADDRESS",
    "LC_COLLATE",
    "LC_CTYPE",
    "LC_IDENTIFICATION",
    "LC_MEASUREMENT",
    "LC_MESSAGES",
    "LC_MONETARY",
    "LC_NAME",
    "LC_NUMERIC",
    "LC_PAPER",
    "LC_TELEPHONE",
    "LC_TIME",
)

_MOVED = Difference(
    "moved",
    "only works in its current directory",
    "look for absolute paths in configs, caches and generated files",
)


class Context:
    """Your side of the comparison: the command, and the place you run it in."""

    def __init__(self, command: Command, env: Mapping[str, str], cwd: Path, scratch: Path) -> None:
        self.command = command
        self.env = dict(env)
        self.cwd = cwd
        self.workspace = Workspace.find(cwd, env)
        self._scratch = scratch
        self._serial = itertools.count(1)

    def sandbox(self) -> Sandbox:
        return Sandbox(dict(self.env), self.cwd)

    @contextmanager
    def folder(self) -> Iterator[Path]:
        path = self._scratch / str(next(self._serial))
        path.mkdir()
        try:
            yield path
        finally:
            remove(path)

    def readable(self, text: str) -> str:
        """Paths the way one writes them in the project, not where our copies happen to be."""
        copies = re.escape(str(self._scratch)) + r"/\d+/"
        text = re.sub(copies + r"home(?=/)", "~", text)
        if self.workspace is None:
            return text
        return re.sub(copies + rf"(?:.*?/)??{re.escape(self.workspace.root.name)}/", "", text)

    def copy(self, parent: Path, without: Collection[str] = ()) -> Sandbox:
        """Recreate the project below `parent` and return a sandbox that lives there."""
        assert self.workspace is not None
        place = parent / self.workspace.root.name
        self.workspace.recreate(place, without)
        return Sandbox(
            self.workspace.relocated(self.env, place),
            place / self.workspace.subdir,
            moved=(str(self.workspace.root), str(place)),
        )


class Machine:
    """Subclasses say how they differ from your machine and how to build them."""

    id = ""
    name = ""
    blurb = ""
    #: What this machine is good at finding, for `--list`.
    catches = ""
    quick = False
    #: How much longer than usual the command may take here.
    patience = 1.0
    #: Some machines are only a rebuilt version of yours once all their differences
    #: are gone. This is what it means if the command still fails there.
    rebuilt: Optional[Difference] = None

    def unavailable(self, ctx: Context) -> Optional[str]:
        """Why this machine cannot be simulated here, or None if it can."""
        return None

    def differences(self, ctx: Context) -> List[Difference]:
        raise NotImplementedError

    @contextmanager
    def build(self, ctx: Context, active: Sequence[Difference]) -> Iterator[List[Sandbox]]:
        box = ctx.sandbox()
        _apply(box, active)
        yield [box]

    def why(self, cause: Sequence[Difference]) -> str:
        return " and ".join(difference.why for difference in cause)

    def fix(self, cause: Sequence[Difference]) -> str:
        return cause[0].fix

    def see(self, ctx: Context, culprits: Sequence[Difference]) -> str:
        """The shortest command that shows the problem again."""
        changes = {
            name: value
            for item in culprits
            for name, value in item.env.items()
            if value is not None or name in ctx.env
        }
        if changes and all(item.env for item in culprits):
            return _with_env(ctx.command, changes)
        return f"elsewhere --shell {self.id}"

    def study(self, failure: Outcome) -> None:
        """Take a look at a failed run, to have more to say about it later."""

    def pinpoint(self, fails: Callable[[], bool]) -> Optional[str]:
        """Find out how much of its only difference it takes to break the command.

        Returns an excuse if it takes so little that the simulation must be to blame.
        """
        return None

    def excuse(self, failure: Outcome) -> Optional[str]:
        """Why this failure says more about the simulation than about the command."""
        return None

    def doubt(self) -> Optional[str]:
        """Why the last pass does not mean anything."""
        return None

    def remark(self) -> str:
        """Something worth knowing about the last pass."""
        return ""


def _apply(box: Sandbox, active: Sequence[Difference]) -> None:
    for difference in active:
        for name, value in difference.env.items():
            if value is None:
                box.env.pop(name, None)
            else:
                box.env[name] = value


def _with_env(command: Command, changes: Mapping[str, Optional[str]]) -> str:
    unset = [f"-u {name}" for name, value in changes.items() if value is None]
    words = ["env", *unset] if unset else []
    words += [f"{name}={shlex.quote(text)}" for name, text in changes.items() if text is not None]
    return " ".join([*words, shlex.join(command.argv)])


def _either(cause: Sequence[Difference]) -> str:
    """A group of missing things is a set of alternatives: any one of them would do."""
    names = [difference.key for difference in cause]
    if len(names) > 4:
        names = [*names[:3], f"one of {len(names) - 3} more"]
    return " or ".join(filter(None, [", ".join(names[:-1]), names[-1]]))


# -- Things only you have ----------------------------------------------------------------------


class FreshClone(Machine):
    id = "clone"
    name = "fresh clone"
    blurb = "only the files git knows about"
    catches = "a forgotten `git add`, a config file or build output that is in .gitignore"
    quick = True
    patience = 4.0
    rebuilt = _MOVED

    def unavailable(self, ctx: Context) -> Optional[str]:
        return None if ctx.workspace else "not inside a git repository"

    def differences(self, ctx: Context) -> List[Difference]:
        assert ctx.workspace is not None
        return [
            Difference(
                extra.path,
                "which git ignores" if extra.ignored else "which is not in git",
                f"commit an example of {extra.path}, or create it in a setup step"
                if extra.ignored
                else f"git add {shlex.quote(extra.path)}",
            )
            for extra in ctx.workspace.extras
        ]

    @contextmanager
    def build(self, ctx: Context, active: Sequence[Difference]) -> Iterator[List[Sandbox]]:
        with ctx.folder() as folder:
            yield [ctx.copy(folder, without={difference.key for difference in active})]

    def why(self, cause: Sequence[Difference]) -> str:
        return f"needs {_either(cause)}, {cause[0].why}"


class TeammatesShell(Machine):
    id = "shell"
    name = "teammate's shell"
    blurb = "none of your environment variables"
    catches = "variables exported in your .bashrc or .zshrc that nobody else knows about"
    quick = True

    #: Describe the machine, the terminal, the network or an installed tool.
    #: Your teammates have their own values for these.
    _ORDINARY = re.compile(
        r"PATH|HOME|USER|LOGNAME|SHELL|SHLVL|PWD|OLDPWD|_|TERM|COLORTERM|TZ|LANG|LANGUAGE|LC_\w+"
        r"|TMPDIR|TMP|TEMP|DISPLAY|WAYLAND_DISPLAY|XAUTHORITY|DBUS_SESSION_BUS_ADDRESS|XDG_\w+"
        r"|SSH_AUTH_SOCK|VIRTUAL_ENV|CONDA_\w+|PYENV_\w+|NVM_\w+|FNM_\w+|VOLTA_HOME|PNPM_HOME"
        r"|BUN_INSTALL|DENO_\w+|JAVA_HOME|JDK_HOME|ANDROID_\w+|GO(PATH|ROOT|CACHE|MODCACHE|BIN)"
        r"|CARGO_HOME|RUSTUP_\w+|GEM_\w+|BUNDLE_PATH|RBENV_\w+|ASDF_\w+|MISE_\w+|DOTNET_ROOT"
        r"|SDKMAN_\w+|NIX_\w+|HOMEBREW_\w+|WSL\w*|(\w+_)?PROXY|SSL_CERT_\w+|\w*CA_(BUNDLE|CERTS)"
        r"|PIP_CERT|GIT_SSL_CAINFO|__\w+",
        re.IGNORECASE,
    )

    def differences(self, ctx: Context) -> List[Difference]:
        ours = detect.without_caches({})  # set by elsewhere, not by you
        return [
            Difference(name, "", f"document {name}, or give it a default", {name: None})
            for name in sorted(ctx.env)
            if not self._ORDINARY.fullmatch(name) and ctx.env[name] != ours.get(name)
        ]

    def why(self, cause: Sequence[Difference]) -> str:
        return f"needs {_either(cause)} from your shell"


class NewLaptop(Machine):
    id = "laptop"
    name = "new laptop"
    blurb = "an empty home directory"
    catches = "dotfiles, credentials and global settings the project quietly relies on"
    quick = True
    rebuilt = Difference(
        "home moved",
        "only works if your home directory stays where it is",
        "look for absolute paths into it",
    )

    _MOVABLE = ("XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME")

    def unavailable(self, ctx: Context) -> Optional[str]:
        return None if self._home(ctx).is_dir() else "you have no home directory"

    def differences(self, ctx: Context) -> List[Difference]:
        _, personal = home.inventory(self._home(ctx))
        return [
            Difference(f"~/{path}", "", f"document that ~/{path} is needed, or make it optional")
            for path in personal
        ]

    @contextmanager
    def build(self, ctx: Context, active: Sequence[Difference]) -> Iterator[List[Sandbox]]:
        real = self._home(ctx)
        tools, personal = home.inventory(real)
        missing = {difference.key for difference in active}
        with ctx.folder() as folder:
            place = folder / "home"
            place.mkdir()
            for path in tools + [path for path in personal if f"~/{path}" not in missing]:
                (place / path).parent.mkdir(parents=True, exist_ok=True)
                (place / path).symlink_to(real / path)
            box = ctx.sandbox()
            box.env["HOME"] = str(place)
            for name in self._MOVABLE:
                box.env.pop(name, None)
            yield [box]

    def why(self, cause: Sequence[Difference]) -> str:
        return f"needs {_either(cause)} from your home directory"

    @staticmethod
    def _home(ctx: Context) -> Path:
        return Path(ctx.env.get("HOME") or "/nonexistent")


class AirplaneMode(Machine):
    id = "airplane"
    name = "airplane mode"
    blurb = "localhost only, no internet"
    catches = "tests that quietly call a real API, and builds that download something"
    quick = True

    def __init__(self) -> None:
        self.hosts: List[str] = []
        self._airgap: Optional[Type[network.Airgap]] = None

    def differences(self, ctx: Context) -> List[Difference]:
        return [
            Difference(
                "no internet",
                "needs the internet",
                "stub the request, or keep tests that go online apart from the rest",
            )
        ]

    @contextmanager
    def build(self, ctx: Context, active: Sequence[Difference]) -> Iterator[List[Sandbox]]:
        box = ctx.sandbox()
        if not active:
            yield [box]
            return
        airgap = (self._airgap or network.best_airgap())(ctx.env)
        if airgap.note:
            self.blurb = f"no internet ({airgap.note})"
        airgap.attach(box)
        try:
            yield [box]
        finally:
            airgap.close()
            self.hosts = airgap.hosts or self.hosts

    def study(self, failure: Outcome) -> None:
        self.hosts = self.hosts or network.hosts_in(failure.text())

    def pinpoint(self, fails: Callable[[], bool]) -> Optional[str]:
        # macOS allows no sandbox inside a sandbox, but `swift test` and Chrome bring their own.
        if network.best_airgap() is not network.SeatbeltAirgap:
            return None
        self._airgap = network.SeatbeltWithInternet
        try:
            return "fails in any macOS sandbox, even with the internet" if fails() else None
        finally:
            self._airgap = None

    def why(self, cause: Sequence[Difference]) -> str:
        shown = self.hosts[:3] + ([f"{len(self.hosts) - 3} more"] if len(self.hosts) > 3 else [])
        return "needs the internet" + (f": {', '.join(shown)}" if shown else "")

    def remark(self) -> str:
        return f"works, but looks for {', '.join(self.hosts[:3])}" if self.hosts else ""


# -- Places with other settings ----------------------------------------------------------------


class Settings(Machine):
    """A machine that differs from yours in environment variables only."""

    def __init__(
        self,
        id: str,
        name: str,
        blurb: str,
        catches: str,
        *differences: Difference,
        quick: bool = False,
    ) -> None:
        self.id, self.name, self.blurb, self.catches = id, name, blurb, catches
        self.quick = quick
        self._differences = list(differences)

    def differences(self, ctx: Context) -> List[Difference]:
        return [
            item
            for item in self._differences
            if any(ctx.env.get(name) != value for name, value in item.env.items())
        ]


class CIServer(Machine):
    id = "ci"
    name = "CI server"
    blurb = "CI=true and a dumb terminal"
    catches = "tools that treat warnings as errors, skip prompts or drop colours when CI is set"
    quick = True

    def differences(self, ctx: Context) -> List[Difference]:
        fix = "run it with the same setting everywhere, or branch on something else"
        if ctx.env.get("CI"):
            self.name, self.blurb = "somebody's laptop", "CI is not set"
            return [Difference("CI is not set", "only works when CI is set", fix, {"CI": None})]
        return [
            Difference("CI=true", "behaves differently when CI=true", fix, {"CI": "true"}),
            Difference("TERM=dumb", "needs a terminal that can do more", "", {"TERM": "dumb"}),
        ]


class Istanbul(Settings):
    def excuse(self, failure: Outcome) -> Optional[str]:
        complaint = r"(?i)cannot change locale|setting locale failed|unsupported locale setting"
        if re.search(complaint, failure.text()):
            return "the tr_TR.UTF-8 locale is not installed here"
        return None


# -- Other hardware ----------------------------------------------------------------------------


class AnotherFolder(Machine):
    id = "folder"
    name = "another folder"
    blurb = "a path with a space and an accent"
    catches = "absolute paths in configs, unquoted paths in shell scripts"
    patience = 4.0
    rebuilt = _MOVED

    _SPACE = Difference(
        "space",
        "cannot handle a space in the path of the project",
        'quote paths in shell scripts: "$dir" instead of $dir',
    )
    _ACCENT = Difference(
        "accent",
        "cannot handle a non-ASCII letter in the path of the project",
        "name the encoding wherever paths are written to or read from files",
    )

    def unavailable(self, ctx: Context) -> Optional[str]:
        return None if ctx.workspace else "not inside a git repository"

    def differences(self, ctx: Context) -> List[Difference]:
        return [self._SPACE, self._ACCENT]

    @contextmanager
    def build(self, ctx: Context, active: Sequence[Difference]) -> Iterator[List[Sandbox]]:
        with ctx.folder() as parent:
            if self._SPACE in active:
                parent /= "My Projects"
            if self._ACCENT in active:
                parent /= "café"
            yield [ctx.copy(parent)]


class AnotherDisk(Machine):
    id = "disk"
    name = "another disk"
    blurb = "files listed in a different order"
    catches = "code that relies on the order of readdir, listdir or glob (Node and Python)"

    def __init__(self) -> None:
        self._made_a_difference = False

    def differences(self, ctx: Context) -> List[Difference]:
        return [
            Difference(
                "listing order",
                "depends on the order in which the disk lists files",
                "sort what readdir, listdir or glob returns",
            )
        ]

    @contextmanager
    def build(self, ctx: Context, active: Sequence[Difference]) -> Iterator[List[Sandbox]]:
        with ctx.folder() as folder:
            box = ctx.sandbox()
            if active:
                box.env.update(shims.reverse_listings(folder, box.env))
            try:
                yield [box]
            finally:
                self._made_a_difference = shims.was_used(folder)

    def doubt(self) -> Optional[str]:
        return None if self._made_a_difference else "no Node or Python code listed a directory"


class WindowsLaptop(Machine):
    id = "windows"
    name = "Windows laptop"
    blurb = "text is cp1252, not UTF-8 (Python only)"
    catches = "`open()` and `print()` without an encoding, which only breaks for Windows users"

    _FILES = Difference(
        "cp1252 files",
        "reads or writes text without naming its encoding",
        'add encoding="utf-8" to open(), read_text(), subprocess.run() and the like',
    )
    _OUTPUT = Difference(
        "cp1252 output",
        "leaves the encoding of its output to the system",
        'sys.stdout.reconfigure(encoding="utf-8"), or print nothing but ASCII',
    )

    def __init__(self) -> None:
        self._made_a_difference = False

    def differences(self, ctx: Context) -> List[Difference]:
        return [self._FILES, self._OUTPUT]

    @contextmanager
    def build(self, ctx: Context, active: Sequence[Difference]) -> Iterator[List[Sandbox]]:
        with ctx.folder() as folder:
            box = ctx.sandbox()
            files, output = self._FILES in active, self._OUTPUT in active
            box.env.update(shims.default_to_cp1252(folder, box.env, files=files, output=output))
            try:
                yield [box]
            finally:
                self._made_a_difference = shims.was_used(folder)

    def doubt(self) -> Optional[str]:
        return None if self._made_a_difference else "found no Python code that would use cp1252"

    def see(self, ctx: Context, culprits: Sequence[Difference]) -> str:
        if list(culprits) == [self._OUTPUT]:
            return _with_env(ctx.command, {"PYTHONIOENCODING": "cp1252"})
        return super().see(ctx, culprits)


class StockMac(Machine):
    id = "mac"
    name = "stock Mac"
    blurb = "256 open files, symlinked temp folder"
    catches = "leaked file handles, temp paths compared without resolving symlinks"
    rebuilt = Difference(
        "temp moved",
        "only works if the temp folder stays where it is",
        "ask the system for a temp folder instead of writing /tmp or TMPDIR into the code",
    )

    _FILES = Difference(
        "256 files",
        "keeps more than 256 files open at once",
        "close files sooner, or raise the limit first: ulimit -n 4096",
    )
    _TEMP = Difference(
        "temp",
        "gets confused when the temp folder is behind a symlink",
        "resolve temp paths before comparing them (realpath)",
    )

    def differences(self, ctx: Context) -> List[Difference]:
        soft, _ = resource.getrlimit(resource.RLIMIT_NOFILE)
        plenty = soft == resource.RLIM_INFINITY or soft > 256
        return [self._TEMP, self._FILES] if plenty else [self._TEMP]

    @contextmanager
    def build(self, ctx: Context, active: Sequence[Difference]) -> Iterator[List[Sandbox]]:
        with ctx.folder() as folder:
            box = ctx.sandbox()
            (folder / "private").mkdir()
            (folder / "var").symlink_to("private")
            temp = folder / ("var" if self._TEMP in active else "private")
            box.env.update(dict.fromkeys(("TMPDIR", "TMP", "TEMP"), str(temp)))
            if self._FILES in active:
                box.in_child.append(_limit_open_files)
            yield [box]

    def see(self, ctx: Context, culprits: Sequence[Difference]) -> str:
        if list(culprits) == [self._FILES]:
            return f"(ulimit -Sn 256; {ctx.command})"
        return super().see(ctx, culprits)


def _limit_open_files() -> None:
    # Only the soft limit, as on macOS: a program that asks for more still gets it.
    _, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    resource.setrlimit(resource.RLIMIT_NOFILE, (256, hard))


class OneCore(Machine):
    id = "vps"
    name = "one-core VPS"
    blurb = "a single CPU"
    catches = "worker counts like `cpus - 1`, deadlocks that a second core hides"
    patience = 4.0

    def unavailable(self, ctx: Context) -> Optional[str]:
        if not hasattr(os, "sched_setaffinity"):
            return "macOS cannot pin a program to one core"
        return None if len(os.sched_getaffinity(0)) > 1 else "you have only one core yourself"

    def differences(self, ctx: Context) -> List[Difference]:
        return [
            Difference(
                "one core",
                "needs more than one CPU",
                "look for pools sized `cpus - 1` and for busy-waiting",
            )
        ]

    @contextmanager
    def build(self, ctx: Context, active: Sequence[Difference]) -> Iterator[List[Sandbox]]:
        box = ctx.sandbox()
        if active:
            core = {min(os.sched_getaffinity(0))}
            box.in_child.append(lambda: os.sched_setaffinity(0, core))
        yield [box]

    def see(self, ctx: Context, culprits: Sequence[Difference]) -> str:
        return f"taskset -c {min(os.sched_getaffinity(0))} {shlex.join(ctx.command.argv)}"


class BusyRunner(Machine):
    id = "busy"
    name = "busy CI runner"
    blurb = "CPU shared with three other jobs"
    catches = "race conditions, sleeps and timeouts that are only just long enough"
    patience = 8.0

    #: Spins until the process given as $1 is gone, so it can never outlive us.
    _LOAD = """
        while kill -0 $1 2>/dev/null; do
            i=0; while [ $i -lt 20000 ]; do i=$((i+1)); done
        done
    """

    def differences(self, ctx: Context) -> List[Difference]:
        return [
            Difference(
                "busy CPU",
                "is a race: it fails when the CPU is busy",
                "wait for the event itself instead of a fixed amount of time",
            )
        ]

    @contextmanager
    def build(self, ctx: Context, active: Sequence[Difference]) -> Iterator[List[Sandbox]]:
        box = ctx.sandbox()
        if not active:
            yield [box]
            return
        pinned: List[int] = []
        if hasattr(os, "sched_setaffinity"):
            # Two cores, like the usual free runner. The others stay yours.
            pinned = sorted(os.sched_getaffinity(0))[:2]
            box.in_child.append(lambda: os.sched_setaffinity(0, pinned))
        load = [
            subprocess.Popen(
                ["/bin/sh", "-c", self._LOAD, "elsewhere-load", str(os.getpid())],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                # The scheduler shares the CPU between sessions first.
                start_new_session=True,
            )
            for _ in range(3 * (len(pinned) or os.cpu_count() or 1))
        ]
        try:
            for number, process in enumerate(load):
                if pinned:
                    os.sched_setaffinity(process.pid, {pinned[number % len(pinned)]})
            time.sleep(0.05)
            yield [box]
        finally:
            for process in load:
                process.kill()
                process.wait()


class TwoAtOnce(Machine):
    id = "twins"
    name = "two at once"
    blurb = "a second copy running in parallel"
    catches = "fixed ports, shared temp files and databases (parallel CI jobs, git worktrees)"
    patience = 4.0

    def differences(self, ctx: Context) -> List[Difference]:
        return [
            Difference(
                "twin",
                "cannot run twice at the same time",
                "let the system pick: port 0, a fresh temp folder, a unique database name",
            )
        ]

    @contextmanager
    def build(self, ctx: Context, active: Sequence[Difference]) -> Iterator[List[Sandbox]]:
        if not active:
            yield [ctx.sandbox()]
        elif ctx.workspace is None:
            yield [ctx.sandbox(), ctx.sandbox()]
        else:
            with ctx.folder() as folder:
                yield [ctx.sandbox(), ctx.copy(folder)]

    def see(self, ctx: Context, culprits: Sequence[Difference]) -> str:
        return f"{ctx.command} & {ctx.command}"


class NextYear(Machine):
    id = "future"
    name = "next year"
    blurb = "400 days from now"
    catches = "hard-coded dates and certificates that expire (needs Linux and libfaketime)"

    def __init__(self) -> None:
        self._still_works = 0
        self._days = 400

    def unavailable(self, ctx: Context) -> Optional[str]:
        if sys.platform == "darwin":
            # It hides faketime from its own programs and from everything those start, and
            # hardly any command does without them: `npm` is a script for /usr/bin/env.
            return "needs Linux, macOS keeps faketime away from most commands"
        if shutil.which("faketime", path=ctx.env.get("PATH")):
            return None
        return "needs `faketime`: apt install faketime, or libfaketime on other systems"

    def differences(self, ctx: Context) -> List[Difference]:
        return [
            Difference(
                "future", "", "look for hard-coded dates, certificates and tokens that expire"
            )
        ]

    @contextmanager
    def build(self, ctx: Context, active: Sequence[Difference]) -> Iterator[List[Sandbox]]:
        with ctx.folder() as folder:
            box = ctx.sandbox()
            if active:
                box.wrapper += ["faketime", "-f", f"+{self._days}d"]
                # Waiting for something must not take 400 days longer either.
                box.env["FAKETIME_DONT_FAKE_MONOTONIC"] = "1"
                box.env.update(shims.sleep_with_faketime(folder, box.env))
            yield [box]

    def pinpoint(self, fails: Callable[[], bool]) -> Optional[str]:
        breaks, self._days = self._days, 1
        try:
            if fails():
                return "fails even one day ahead, which may be faketime's own fault"
            self._still_works = 1
            while breaks - self._still_works > 1:
                self._days = (self._still_works + breaks) // 2
                if fails():
                    breaks = self._days
                else:
                    self._still_works = self._days
            return None
        finally:
            self._days = breaks

    def why(self, cause: Sequence[Difference]) -> str:
        last, first = (date.today() + timedelta(days) for days in (self._still_works, self._days))
        return f"works on {last}, but no longer on {first}"


def catalogue() -> List[Machine]:
    """All machines, in the order in which they are tried."""
    time_zone = "depends on the local time zone"
    use_utc = "compare dates in UTC, or pin the time zone of the tests"
    return [
        FreshClone(),
        TeammatesShell(),
        NewLaptop(),
        AirplaneMode(),
        CIServer(),
        Settings(
            "docker",
            "bare container",
            "no locale, no USER, no TERM",
            "Ruby, Java and shell scripts that need a UTF-8 locale, scripts that need USER",
            Difference(
                "no locale",
                "needs a locale to be set",
                "set LANG=C.UTF-8 in the image, or name encodings and sort orders in the code",
                dict.fromkeys(_LOCALE),
            ),
            Difference(
                "no USER",
                "needs the USER variable",
                "ask the system who you are, not the environment",
                {"USER": None, "LOGNAME": None, "USERNAME": None},
            ),
            Difference("no TERM", "needs the TERM variable", "give TERM a default", {"TERM": None}),
        ),
        Settings(
            "kiribati",
            "Kiribati",
            "UTC+14, the first to see tomorrow",
            "dates that are parsed, printed or compared in local time",
            Difference("UTC+14", time_zone, use_utc, {"TZ": "Pacific/Kiritimati"}),
            quick=True,
        ),
        Settings(
            "samoa",
            "American Samoa",
            "UTC-11, the last to leave yesterday",
            "the same, on the other side of midnight",
            Difference("UTC-11", time_zone, use_utc, {"TZ": "Pacific/Pago_Pago"}),
        ),
        Istanbul(
            "istanbul",
            "Istanbul",
            "Turkish: 1.234,5 and a dotless i",
            "numbers, dates and upper/lower case that follow the system language",
            Difference(
                "Turkish",
                "depends on the language of the system",
                "pass a locale to everything that formats, sorts or changes case",
                {"LANG": "tr_TR.UTF-8", "LC_ALL": "tr_TR.UTF-8", "LANGUAGE": "tr"},
            ),
        ),
        AnotherFolder(),
        AnotherDisk(),
        WindowsLaptop(),
        StockMac(),
        OneCore(),
        BusyRunner(),
        TwoAtOnce(),
        NextYear(),
    ]


def suspicious(output: str, differences: Sequence[Difference], limit: int = 3) -> List[Difference]:
    """The differences a failed run talks about, for the bisection to try first."""
    found = (item for item in differences if mentioned(output, item.key.replace("~/", "")))
    return list(itertools.islice(found, limit))


def by_id(machines: Sequence[Machine]) -> Dict[str, Machine]:
    return {machine.id: machine for machine in machines}
