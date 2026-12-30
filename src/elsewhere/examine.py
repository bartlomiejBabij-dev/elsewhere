"""Trying the command on one machine and, if it breaks there, finding out why."""

from __future__ import annotations

import time
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Dict, FrozenSet, List, Optional, Sequence

from .culprits import OutOfPatience, find_causes
from .evidence import telling_line
from .machines import Context, Difference, Machine, suspicious
from .runner import CannotSimulate, CannotStart, Outcome, Runner

PASS, FAIL, FLAKY, SKIP = "pass", "fail", "flaky", "skip"


class NotRepeatable(Exception):
    """The command worked once on your machine and then never again."""

    def __init__(self, outcome: Outcome) -> None:
        super().__init__("the command does not work twice in a row")
        self.outcome = outcome


@dataclass
class Verdict:
    machine: Machine
    result: str
    seconds: float = 0.0
    runs: int = 0
    note: str = ""
    why: List[str] = field(default_factory=list)
    got: str = ""
    fix: str = ""
    see: str = ""
    outcome: Optional[Outcome] = None


class _Patience:
    """How much longer to look for the exact cause of one failure."""

    def __init__(self, runner: Runner, runs: int, seconds: float) -> None:
        self._runner = runner
        self._last_run = runner.runs + runs
        self._deadline = time.monotonic() + seconds

    def check(self) -> None:
        if self._runner.runs >= self._last_run or time.monotonic() > self._deadline:
            raise OutOfPatience


class Lab:
    """Runs experiments: this machine, with these differences: does it still work?"""

    def __init__(
        self,
        ctx: Context,
        runner: Runner,
        *,
        timeout: Optional[float] = None,
        most_runs: int = 40,
        most_seconds: float = 300,
    ) -> None:
        self.ctx = ctx
        self._runner = runner
        self._timeout = timeout
        self._most_runs = most_runs
        self._most_seconds = most_seconds
        self._normal: Optional[Outcome] = None
        self._normal_output = ""

    def at_home(self) -> Outcome:
        """Run the command on your machine, just the way it is."""
        limit = self._timeout or 1800
        outcome = self._runner.run([self.ctx.sandbox()], limit)
        if outcome.ok and self._normal is None:
            self._normal = outcome
            self._normal_output = outcome.text()
        return outcome

    def attempt(self, machine: Machine, differences: Sequence[Difference]) -> Outcome:
        assert self._normal is not None, "at_home() has to succeed first"
        limit = self._timeout or max(60.0, 10 * self._normal.seconds) * machine.patience
        with machine.build(self.ctx, differences) as boxes:
            try:
                return self._runner.run(boxes, limit)
            except CannotStart as trouble:
                return trouble.outcome  # it does start on your machine

    def explain(self, outcome: Outcome) -> str:
        """One line about why a run failed."""
        if outcome.code is None:
            usual = f", {self._normal.seconds:.1f}s on yours" if self._normal else ""
            return f"{outcome.ending()}{usual}"
        line = telling_line(outcome.text(), self._normal_output)
        return self.ctx.readable(line) or outcome.ending()

    def examine(self, machine: Machine) -> Verdict:
        before = self._runner.runs
        try:
            verdict = self._examine(machine)
        except CannotSimulate:
            verdict = Verdict(machine, SKIP, note="this system does not let me simulate it")
        verdict.runs = self._runner.runs - before
        return verdict

    def _examine(self, machine: Machine) -> Verdict:
        obstacle = machine.unavailable(self.ctx)
        if obstacle:
            return Verdict(machine, SKIP, note=obstacle)
        differences = machine.differences(self.ctx)
        if not differences:
            return Verdict(machine, PASS, note="no different from yours")

        first = self.attempt(machine, differences)
        if first.ok:
            doubt = machine.doubt()
            if doubt:
                return Verdict(machine, SKIP, first.seconds, note=doubt)
            return Verdict(machine, PASS, first.seconds, note=machine.remark())
        excuse = machine.excuse(first)
        if excuse:
            return Verdict(machine, SKIP, first.seconds, note=excuse)

        machine.study(first)
        verdict = Verdict(machine, FAIL, first.seconds, got=self.explain(first), outcome=first)
        if machine.rebuilt and not self.attempt(machine, []).ok:
            if self._still_works_at_home():
                verdict.why, verdict.fix = [machine.rebuilt.why], machine.rebuilt.fix
                verdict.see = machine.see(self.ctx, [])
                return verdict
            return self._flaky(verdict, "it now fails on your machine too")
        if not machine.rebuilt and not self._still_works_at_home():
            return self._flaky(verdict, "it now fails on your machine too")

        if len(differences) == 1:
            return self._confirm(verdict, differences)
        return self._narrow_down(verdict, differences)

    def _still_works_at_home(self) -> bool:
        """Guards against blaming a machine for a command that is simply unreliable."""
        if self.at_home().ok:
            return True
        again = self.at_home()
        if not again.ok:
            raise NotRepeatable(again)
        return False

    @staticmethod
    def _flaky(verdict: Verdict, note: str) -> Verdict:
        verdict.result = FLAKY
        verdict.note = note
        return verdict

    def _confirm(self, verdict: Verdict, differences: List[Difference]) -> Verdict:
        machine = verdict.machine
        if self.attempt(machine, differences).ok:
            if self.attempt(machine, differences).ok:
                return self._flaky(verdict, "failed 1 of 3 runs")
            verdict.note = "2 of 3 runs"
            return self._blame(verdict, [differences])
        patience = _Patience(self._runner, self._most_runs, self._most_seconds)

        def fails() -> bool:
            patience.check()
            return not self.attempt(machine, differences).ok

        with suppress(OutOfPatience):
            excuse = machine.pinpoint(fails)
            if excuse:
                return Verdict(machine, SKIP, verdict.seconds, note=excuse)
        return self._blame(verdict, [differences])

    def _narrow_down(self, verdict: Verdict, differences: List[Difference]) -> Verdict:
        machine = verdict.machine
        assert verdict.outcome is not None
        latest = verdict.outcome
        known: Dict[FrozenSet[str], bool] = {
            frozenset(item.key for item in differences): True,
            frozenset(): False,
        }
        patience = _Patience(self._runner, self._most_runs, self._most_seconds)

        def fails(active: List[Difference]) -> bool:
            nonlocal latest
            keys = frozenset(item.key for item in active)
            if keys not in known:
                patience.check()
                outcome = self.attempt(machine, active)
                known[keys] = not outcome.ok
                if not outcome.ok:
                    latest = outcome
            return known[keys]

        def suspects(remaining: List[Difference]) -> List[Difference]:
            return suspicious(latest.text(), remaining)

        causes, finished = find_causes(differences, fails, suspects)
        if not finished:
            verdict.note = "gave up looking for the exact cause"
        elif len(causes[0]) == len(differences) > 3 and self.attempt(machine, differences).ok:
            # No part of the machine breaks the command, and now neither does the whole.
            return self._flaky(verdict, "failed once, then worked")
        return self._blame(verdict, causes)

    def _blame(self, verdict: Verdict, causes: List[List[Difference]]) -> Verdict:
        machine = verdict.machine
        verdict.why = [machine.why(cause) for cause in causes]
        verdict.fix = machine.fix(causes[0])
        verdict.see = machine.see(self.ctx, [item for cause in causes for item in cause])
        return verdict
