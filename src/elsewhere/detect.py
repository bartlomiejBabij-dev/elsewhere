"""Guessing how a project runs its tests, for when no command is given."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Callable, Dict, List, Mapping, Optional, Tuple

Guess = Tuple[List[str], str]


def test_command(project: Path, env: Mapping[str, str]) -> Optional[Guess]:
    """Return the command and the file that gave it away, or None."""
    rules: Tuple[Callable[[Path, Mapping[str, str]], Optional[Guess]], ...] = (
        _node,
        _deno,
        _python,
        _by_file,
        _make,
    )
    return next(filter(None, (rule(project, env) for rule in rules)), None)


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _node(project: Path, env: Mapping[str, str]) -> Optional[Guess]:
    try:
        script = json.loads(_read(project / "package.json"))["scripts"]["test"]
    except (ValueError, KeyError, TypeError):
        return None
    if "no test specified" in script:
        return None
    managers = {
        "pnpm-lock.yaml": ["pnpm", "test"],
        "yarn.lock": ["yarn", "test"],
        "bun.lock": ["bun", "run", "test"],
        "bun.lockb": ["bun", "run", "test"],
    }
    for lock, command in managers.items():
        if (project / lock).exists():
            return command, "package.json"
    return ["npm", "test"], "package.json"


def _deno(project: Path, env: Mapping[str, str]) -> Optional[Guess]:
    for name in ("deno.json", "deno.jsonc"):
        if (project / name).exists():
            return ["deno", "test", "-A"], name
    return None


def _python(project: Path, env: Mapping[str, str]) -> Optional[Guess]:
    settings = ("pytest.ini", "pyproject.toml", "tox.ini", "setup.cfg", "requirements-dev.txt")
    for name in (*settings, "requirements.txt"):
        if "pytest" not in _read(project / name):
            continue
        for lock, tool in (("uv.lock", "uv"), ("poetry.lock", "poetry"), ("pdm.lock", "pdm")):
            if (project / lock).exists():
                return [tool, "run", "pytest"], name
        local = Path(".venv/bin/pytest")
        if (project / local).exists() and not env.get("VIRTUAL_ENV"):
            return [str(local)], name
        return ["pytest"], name
    tests = [*project.glob("test_*.py"), *project.glob("tests/test_*.py")]
    if tests:
        found = str(tests[0].relative_to(project))
        if shutil.which("pytest", path=env.get("PATH")):
            return ["pytest"], found
        found_by_itself = tests[0].parent == project or (project / "tests/__init__.py").exists()
        options = [] if found_by_itself else ["discover", "-s", "tests"]
        return ["python3", "-m", "unittest", *options], found
    return None


def _by_file(project: Path, env: Mapping[str, str]) -> Optional[Guess]:
    commands: Dict[str, List[str]] = {
        "Cargo.toml": ["cargo", "test"],
        "go.mod": ["go", "test", "./..."],
        ".rspec": ["bundle", "exec", "rspec"],
        "mix.exs": ["mix", "test"],
        "phpunit.xml": ["vendor/bin/phpunit"],
        "phpunit.xml.dist": ["vendor/bin/phpunit"],
        "gradlew": ["./gradlew", "test", "--rerun-tasks"],
        "pom.xml": ["mvn", "-q", "test"],
        "Rakefile": ["bundle", "exec", "rake", "test"],
    }
    for name, command in commands.items():
        if (project / name).exists():
            return command, name
    return None


def _make(project: Path, env: Mapping[str, str]) -> Optional[Guess]:
    target = re.search(r"^(test|check)\s*:(?!=)", _read(project / "Makefile"), re.MULTILINE)
    return (["make", target[1]], "Makefile") if target else None


def without_caches(env: Mapping[str, str]) -> Dict[str, str]:
    """Tell tools that remember test results to run the tests anyway.

    They do not count the time zone or the language among the things a result
    depends on, so they would happily replay a pass from your machine.
    """
    return {
        **env,
        "GOFLAGS": f"{env.get('GOFLAGS', '')} -count=1".strip(),
        "TURBO_FORCE": "true",
        "NX_SKIP_NX_CACHE": "true",
    }


def replayed(output: str) -> bool:
    """Whether the output looks like a remembered result instead of a real run."""
    signs = r"FULL TURBO|^> Task :\S*test UP-TO-DATE|is up to date\.$|^Nothing to be done"
    return re.search(signs, output, re.MULTILINE | re.IGNORECASE) is not None
