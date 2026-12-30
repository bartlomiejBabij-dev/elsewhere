"""Small throw-away projects to try `elsewhere` on."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from typing import Any, Dict, Mapping, Optional

SOURCE = Path(__file__).resolve().parent.parent / "src"


class ProjectTest(unittest.TestCase):
    """Gives every test an empty project, a home directory and a clean environment."""

    def setUp(self) -> None:
        # The space makes sure that nothing in elsewhere itself trips over one.
        self.folder = Path(os.path.realpath(tempfile.mkdtemp(prefix="elsewhere test ")))
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)
        self.project = self.folder / "project"
        self.home = self.folder / "home"
        self.temp = self.folder / "temp"
        for place in (self.project, self.home, self.temp):
            place.mkdir()
        self.env = {
            "PATH": os.environ["PATH"],
            "HOME": str(self.home),
            "TMPDIR": str(self.temp),
            "USER": "somebody",
            "TERM": "xterm",
            "LC_ALL": "C.UTF-8",
            "PYTHONDONTWRITEBYTECODE": "1",
        }

    def write(self, files: Mapping[str, str], root: Optional[Path] = None) -> None:
        for name, text in files.items():
            path = (root or self.project) / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(textwrap.dedent(text).lstrip("\n"), encoding="utf-8")

    def git(self, *arguments: str) -> None:
        me = ["-c", "user.name=Test", "-c", "user.email=test@example.com"]
        subprocess.run(
            ["git", *me, "-c", "commit.gpgsign=false", *arguments],
            cwd=self.project,
            env=self.env,
            check=True,
            capture_output=True,
        )

    def commit(self, *paths: str) -> None:
        """Commit only these paths; everything else is what a clone does not have."""
        if not (self.project / ".git").exists():
            self.git("init", "--quiet")
        self.git("add", *(paths or ["."]))
        self.git("commit", "--quiet", "--message", "Test")

    def elsewhere(
        self, *arguments: str, cwd: Optional[Path] = None, **options: Any
    ) -> subprocess.CompletedProcess[str]:
        start = f"import sys; sys.path.insert(0, {str(SOURCE)!r}); "
        start += "from elsewhere.cli import main; sys.exit(main())"
        return subprocess.run(
            [sys.executable, "-B", "-c", start, *arguments],
            cwd=cwd or self.project,
            env=self.env,
            encoding="utf-8",
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=120,
            **options,
        )

    def report(self, *arguments: str, **options: Any) -> Dict[str, Any]:
        result = self.elsewhere("--json", *arguments, **options)
        self.assertTrue(result.stdout, result.stderr)
        report: Dict[str, Any] = json.loads(result.stdout)
        answer = {0: True, 1: False, 2: None}[result.returncode]
        self.assertIs(report["works_elsewhere"], answer)
        return report

    def on(self, machine: str, *command: str, **options: Any) -> Dict[str, Any]:
        """What elsewhere has to say about a command on one machine."""
        verdict: Dict[str, Any] = self.report("--only", machine, *command, **options)["machines"][0]
        self.assertEqual(verdict["id"], machine)
        return verdict

    def assertBreaks(self, verdict: Mapping[str, Any], *why: str) -> None:
        self.assertEqual(verdict["result"], "fail", verdict)
        self.assertEqual(verdict["why"], list(why))

    def assertWorks(self, verdict: Mapping[str, Any]) -> None:
        self.assertEqual(verdict["result"], "pass", verdict)
