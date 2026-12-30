"""The command line."""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Dict, Iterator, List, NoReturn, Optional, Sequence, TextIO, Tuple

if sys.platform == "win32":
    sys.exit("elsewhere simulates Unix-like machines. On Windows, run it inside WSL.")

from . import __version__, demo, detect
from .examine import FAIL, PASS, Lab, NotRepeatable, Verdict
from .machines import Context, Machine, by_id, catalogue
from .report import Screen, as_data, works_elsewhere
from .runner import CannotStart, Command, Outcome, Runner, child_setup
from .workspace import remove

_USAGE = """\
elsewhere [options] [--] [command ...]

It works on my machine. Does it work elsewhere?

  elsewhere npm test             run `npm test` on machines that are not yours
  elsewhere                      the same, guessing how this project runs its tests
  elsewhere "make && ./check"    quote a whole shell line
  elsewhere --shell clone        have a look around on one of those machines
  elsewhere --demo               watch it take a small project apart
"""

_EPILOGUE = """\
exit status: 0 it works everywhere, 1 it breaks somewhere, 2 could not find out
"""


class Trouble(Exception):
    """Something to tell the user before giving up."""


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise Trouble(f"{message} (try elsewhere --help)")


def _seconds(text: str) -> float:
    seconds = float(text)
    if not 0 < seconds < float("inf"):
        raise ValueError(text)
    return seconds


_seconds.__name__ = "number of seconds"  # argparse puts this into its error message


def _parser() -> argparse.ArgumentParser:
    parser = _Parser(
        prog="elsewhere",
        usage=_USAGE,
        epilog=_EPILOGUE,
        allow_abbrev=False,
        add_help=False,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    add = parser.add_argument_group("options").add_argument
    add("--only", metavar="NAMES", help="try only these machines, e.g. --only clone,kiribati")
    add("--skip", metavar="NAMES", help="try all machines but these")
    add("--quick", action="store_true", help="try only the six machines that --list marks")
    add("--list", action="store_true", help="describe all machines")
    add("--shell", metavar="NAME", help="open a shell on this machine")
    add("--timeout", metavar="SECONDS", type=_seconds, help="give up on a run after this long")
    add("--json", action="store_true", help="print the report as JSON")
    add("--color", choices=("auto", "always", "never"), default="auto", help="default: auto")
    add("--demo", action="store_true", help="try it on a small project made for the purpose")
    add("--version", action="version", version=f"elsewhere {__version__}")
    add("-h", "--help", action="help", help="show this message")
    return parser


def _split(words: Sequence[str]) -> Tuple[List[str], List[str]]:
    """Options come first; from the first other word on, it is the command."""
    takes_value = ("--only", "--skip", "--shell", "--timeout", "--color")
    position = 0
    while position < len(words):
        if words[position] == "--":
            return list(words[:position]), list(words[position + 1 :])
        if not words[position].startswith("-"):
            break
        position += 2 if words[position] in takes_value else 1
    return list(words[:position]), list(words[position:])


def main(arguments: Optional[Sequence[str]] = None) -> int:
    ours, words = _split(sys.argv[1:] if arguments is None else arguments)
    try:
        options = _parser().parse_args(ours)
    except Trouble as trouble:
        print(f"elsewhere: {trouble}", file=sys.stderr)
        return 2
    screen = Screen(sys.stderr if options.json else sys.stdout, os.environ, options.color)
    signal.signal(signal.SIGTERM, _terminated)
    try:
        if options.list:
            screen.catalogue(catalogue())
            return 0
        machines = _chosen(options)
        with _scratch() as scratch:
            env, cwd = _your_environment(), Path.cwd()
            if options.demo:
                words, env, cwd = demo.create(scratch, env)
                screen.line()
                screen.line(f"  {screen.paint(demo.introduction(cwd), 'dim')}")
            if options.shell:
                return _open_shell(screen, options.shell, env, cwd, scratch)
            if not words:
                words = _guess(screen, cwd, env)
            return _compare(options, screen, machines, Command.parse(words), env, cwd, scratch)
    except (Trouble, CannotStart) as trouble:
        screen.line(f"elsewhere: {trouble}")
        return 2
    except KeyboardInterrupt:
        screen.line()
        screen.line("  Interrupted.")
        return 130


def _terminated(signum: int, _: object) -> NoReturn:
    sys.exit(128 + signum)  # unwinds, so that everything temporary gets cleaned up


def _chosen(options: argparse.Namespace) -> List[Machine]:
    machines = catalogue()

    def named(option: Optional[str]) -> List[str]:
        names = [name.strip() for name in (option or "").split(",") if name.strip()]
        unknown = [name for name in names if name not in by_id(machines)]
        if unknown:
            known = ", ".join(by_id(machines))
            raise Trouble(f"there is no machine called {unknown[0]!r}, only {known}")
        return names

    only, skip = named(options.only), named(options.skip)
    if options.quick and not only:
        only = [machine.id for machine in machines if machine.quick]
    return [
        machine
        for machine in machines
        if (not only or machine.id in only) and machine.id not in skip
    ]


def _your_environment() -> Dict[str, str]:
    """The environment you have, minus what uvx or pipx added to start us."""
    env = detect.without_caches(os.environ)
    ours = os.path.realpath(os.path.join(sys.prefix, "bin"))
    if sys.prefix != sys.base_prefix and env.get("VIRTUAL_ENV") != sys.prefix:
        entries = env.get("PATH", os.defpath).split(os.pathsep)
        env["PATH"] = os.pathsep.join(entry for entry in entries if os.path.realpath(entry) != ours)
    return env


@contextmanager
def _scratch() -> Iterator[Path]:
    """A temporary directory. Only `logs` in it outlives us, and only if it is not empty."""
    folder = Path(os.path.realpath(tempfile.mkdtemp(prefix="elsewhere-")))
    logs = folder / "logs"
    logs.mkdir()
    try:
        yield folder
    finally:
        for entry in [*folder.iterdir(), *logs.glob("run-*.log")]:
            if entry.is_file():
                entry.unlink()
            elif entry != logs:
                remove(entry)
        if not any(logs.iterdir()):
            remove(folder)


def _guess(screen: Screen, cwd: Path, env: Dict[str, str]) -> List[str]:
    guess = detect.test_command(cwd, env)
    if guess is None:
        raise Trouble("what should I run? For example: elsewhere npm test")
    words, source = guess
    note = f"No command given, so this is `{' '.join(words)}`, because of {source}."
    screen.line()
    screen.line(f"  {screen.paint(note, 'dim')}")
    return words


def _compare(
    options: argparse.Namespace,
    screen: Screen,
    machines: List[Machine],
    command: Command,
    env: Dict[str, str],
    cwd: Path,
    scratch: Path,
) -> int:
    logs = scratch / "logs"
    runner = Runner(command, logs, screen.tick)
    (scratch / "machines").mkdir()
    lab = Lab(Context(command, env, cwd, scratch / "machines"), runner, timeout=options.timeout)
    verdicts: List[Verdict] = []

    screen.line()
    screen.doing("your machine", str(command))
    home = lab.at_home()
    screen.row(PASS if home.ok else FAIL, "your machine", str(command), home.seconds)
    if not home.ok:
        screen.detail("got", lab.explain(home), "red")
        log = _keep(home, "your-machine").log
        screen.line()
        screen.line("  It does not even work on your machine. Fix that first, then come back.")
        screen.line(f"  {screen.paint(f'full output: {log}', 'dim')}")
        return 2
    if detect.replayed(home.text()):
        screen.detail("nb ", "this looks like a cached result, see if there is a flag to rerun")

    screen.line()
    try:
        for machine in machines:
            screen.doing(machine.name, machine.blurb)
            verdicts.append(lab.examine(machine))
            screen.verdict(verdicts[-1])
    except NotRepeatable as trouble:
        screen.row(FAIL, "your machine", "again", trouble.outcome.seconds)
        screen.detail("got", lab.explain(trouble.outcome), "red")
        log = _keep(trouble.outcome, "your-machine").log
        screen.line()
        screen.line("  It worked on your machine once, but not any more: a run leaves something")
        screen.line("  behind that breaks the next one. Clean that up first, then come back.")
        screen.line(f"  {screen.paint(f'full output: {log}', 'dim')}")
        return 2

    for verdict in verdicts:
        if verdict.outcome:
            verdict.outcome = _keep(verdict.outcome, verdict.machine.id)
    screen.summary(verdicts)
    if any(verdict.outcome for verdict in verdicts):
        screen.line(f"  {screen.paint(f'full output of failed runs: {logs}/', 'dim')}")
    screen.line()
    if options.json:
        _print_json(sys.stdout, as_data(str(command), home.seconds, verdicts))
    works = works_elsewhere(verdicts)
    return 2 if works is None else int(not works)


def _keep(outcome: Outcome, name: str) -> Outcome:
    """Give a log a readable name. The ones without go when we are done."""
    log = outcome.log.rename(outcome.log.with_name(f"{name}.log"))
    return replace(outcome, log=log)


def _print_json(stream: TextIO, data: Dict[str, object]) -> None:
    json.dump(data, stream, indent=2)
    stream.write("\n")


def _open_shell(screen: Screen, name: str, env: Dict[str, str], cwd: Path, scratch: Path) -> int:
    machine = by_id(catalogue()).get(name)
    if machine is None:
        raise Trouble(f"there is no machine called {name!r}, only {', '.join(by_id(catalogue()))}")
    (scratch / "machines").mkdir()
    shell = env.get("SHELL") or "/bin/sh"
    ctx = Context(Command((shell,)), env, cwd, scratch / "machines")
    obstacle = machine.unavailable(ctx)
    if obstacle:
        raise Trouble(f"cannot simulate {machine.name}: {obstacle}")
    differences = machine.differences(ctx)
    with machine.build(ctx, differences) as boxes:
        box = boxes[-1]
        missing = [difference.key for difference in differences]
        screen.line(f"  You are on: {machine.name} ({machine.blurb}). Type `exit` to come home.")
        if name in ("clone", "shell", "laptop") and missing:
            shown = ", ".join(missing[:6]) + (", ..." if len(missing) > 6 else "")
            screen.line(f"  {screen.paint(f'missing here: {shown}', 'dim')}")
        before = signal.signal(signal.SIGINT, signal.SIG_IGN)
        try:
            process = subprocess.Popen(
                [*box.wrapper, shell], cwd=box.cwd, env=box.env, preexec_fn=child_setup(box)
            )
            for hook in box.after_start:
                hook()
            return process.wait()
        except subprocess.SubprocessError as error:
            raise Trouble(f"this system does not let me simulate {machine.name}") from error
        finally:
            signal.signal(signal.SIGINT, before)
