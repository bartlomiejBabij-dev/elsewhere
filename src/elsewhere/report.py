"""Showing what happened, to people and to programs."""

from __future__ import annotations

import itertools
import os
import shutil
from typing import Any, Dict, List, Mapping, Optional, Sequence, TextIO

from .examine import FAIL, FLAKY, PASS, SKIP, Verdict
from .machines import Machine

_COLORS = {"bold": "1", "dim": "2", "red": "31", "green": "32", "yellow": "33", "cyan": "36"}
_PRETTY = {PASS: "✓", FAIL: "✗", FLAKY: "~", SKIP: "-", "spin": "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"}
_PLAIN = {PASS: "+", FAIL: "x", FLAKY: "~", SKIP: "-", "spin": "|/-\\"}
_TINT = {PASS: ("green",), FAIL: ("red", "bold"), FLAKY: ("yellow",), SKIP: ("dim",)}


class Screen:
    """Prints one row per machine, with a live row for the one being tried."""

    def __init__(self, stream: TextIO, env: Mapping[str, str], color: str = "auto") -> None:
        self._stream = stream
        terminal = stream.isatty()
        if color == "auto":
            wanted = bool(env.get("FORCE_COLOR")) or (terminal and env.get("TERM") != "dumb")
            self._color = wanted and not env.get("NO_COLOR")
        else:
            self._color = color == "always"
        self._live = terminal and env.get("TERM") != "dumb"
        self.width = min(shutil.get_terminal_size((100, 24)).columns, 110) if terminal else 100
        encoding = (stream.encoding or "ascii").lower().replace("-", "")
        self._signs = _PRETTY if encoding == "utf8" else _PLAIN
        self._spinner = itertools.cycle(self._signs["spin"])
        self._drawn = 0.0
        self._doing = ("", "")

    def paint(self, text: str, *styles: str) -> str:
        if not self._color or not styles or not text:
            return text
        return f"\x1b[{';'.join(_COLORS[style] for style in styles)}m{text}\x1b[0m"

    def line(self, text: str = "") -> None:
        self._clear()
        try:
            print(text, file=self._stream, flush=True)
        except UnicodeEncodeError:
            encoding = self._stream.encoding or "ascii"
            plain = text.encode(encoding, "replace").decode(encoding)
            print(plain, file=self._stream, flush=True)

    # -- the live row ---------------------------------------------------------------------

    def doing(self, name: str, blurb: str) -> None:
        self._doing = (name, blurb)
        self._drawn = 0.0
        self.tick(0.0)

    def tick(self, elapsed: float) -> None:
        if not self._live or 0 < elapsed < self._drawn + 0.08:
            return
        self._drawn = elapsed
        name, blurb = self._doing
        row = self._row(next(self._spinner), ("cyan",), name, blurb, elapsed)
        self._stream.write(f"\r{row}\x1b[K")
        self._stream.flush()

    def _clear(self) -> None:
        if self._live:
            self._stream.write("\r\x1b[K")

    # -- finished rows --------------------------------------------------------------------

    def _row(self, sign: str, tint: Sequence[str], name: str, blurb: str, seconds: float) -> str:
        room = self.width - 24 - 10
        blurb = _crop(blurb, room)
        clock = f"{seconds:.1f}s" if seconds else ""
        title = self.paint(f"{name:<20}", *(("bold",) if "red" in tint else ()))
        return (
            f"  {self.paint(sign, *tint)} {title}"
            f"{self.paint(f'{blurb:<{room}}', 'dim')}{self.paint(f'{clock:>8}', 'dim')}"
        ).rstrip()

    def row(self, result: str, name: str, blurb: str, seconds: float) -> None:
        self.line(self._row(self._signs[result], _TINT[result], name, blurb, seconds))

    def detail(self, label: str, text: str, *styles: str) -> None:
        if text:
            self.line(f"      {self.paint(label, 'dim')}  {self.paint(text, *styles)}")

    def verdict(self, verdict: Verdict) -> None:
        machine = verdict.machine
        if verdict.result == SKIP or not verdict.runs:
            self.row(verdict.result, machine.name, verdict.note, verdict.seconds)
            return
        self.row(verdict.result, machine.name, machine.blurb, verdict.seconds)
        for number, reason in enumerate(verdict.why):
            note = f"  ({verdict.note})" if verdict.note and number == 0 else ""
            self.detail("why", reason + note, "yellow")
        if not verdict.why:
            self.detail("nb ", verdict.note, "dim")
        self.detail("got", _crop(verdict.got, self.width - 11), "red")
        self.detail("fix", verdict.fix)
        self.detail("see", verdict.see, "cyan")

    def summary(self, verdicts: Sequence[Verdict]) -> None:
        tried = [verdict for verdict in verdicts if verdict.result != SKIP]
        broken = [verdict for verdict in tried if verdict.result == FAIL]
        flaky = [verdict for verdict in tried if verdict.result == FLAKY]
        self.line()
        others = "the other one" if len(tried) == 1 else f"{len(tried)} others"
        if broken:
            names = ", ".join(verdict.machine.name for verdict in broken)
            share = f"{len(broken)} of {others}" if len(tried) > 1 else others
            count = f"It works on your machine, but not on {share}"
            self.line(f"  {self.paint(count, 'bold')}: {names}.")
        elif not tried:
            self.line("  Nothing could be tried on any other machine.")
        else:
            self.line(f"  {self.paint(f'It works on your machine, and on {others}.', 'bold')}")
        if flaky:
            names = ", ".join(verdict.machine.name for verdict in flaky)
            self.line(f"  {self.paint(f'Not always, though: {names}.', 'yellow')}")

    def catalogue(self, machines: Sequence[Machine]) -> None:
        for machine in machines:
            quick = self.paint(" (--quick)", "dim") if machine.quick else ""
            self.line(f"  {self.paint(f'{machine.id:<10}', 'bold')}{machine.name}{quick}")
            self.line(f"  {'':<10}{self.paint(machine.blurb, 'dim')}")
            self.line(f"  {'':<10}finds {machine.catches}")


def _crop(text: str, room: int) -> str:
    return text if len(text) <= room else text[: max(room - 1, 0)] + "…"


def works_elsewhere(verdicts: Sequence[Verdict]) -> Optional[bool]:
    """The answer in one word. None if there was no machine to try it on."""
    results = [verdict.result for verdict in verdicts if verdict.result != SKIP]
    return FAIL not in results if results else None


def as_data(command: str, seconds: float, verdicts: Sequence[Verdict]) -> Dict[str, Any]:
    """The report for programs; `elsewhere --json` prints it."""
    results: List[Dict[str, Any]] = [
        {
            "id": verdict.machine.id,
            "name": verdict.machine.name,
            "difference": verdict.machine.blurb,
            "result": verdict.result,
            "seconds": round(verdict.seconds, 3),
            "runs": verdict.runs,
            "why": verdict.why,
            "got": verdict.got,
            "fix": verdict.fix,
            "see": verdict.see,
            "note": verdict.note,
            "log": os.fspath(verdict.outcome.log) if verdict.outcome else None,
        }
        for verdict in verdicts
    ]
    return {
        "command": command,
        "seconds": round(seconds, 3),
        "works_elsewhere": works_elsewhere(verdicts),
        "machines": results,
    }
