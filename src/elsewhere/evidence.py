"""Finding the one line of a failed run that says what went wrong."""

from __future__ import annotations

import re
from typing import List, Optional, Set

_NOISE = re.compile(
    r"^\s*at\s"  # JavaScript and Java stack frames
    r"|^\s*File \""  # Python stack frames
    r"|^\s*(npm|pnpm|yarn|bun)\s*(ERR!|error)\b"
    r"|^\s*error Command failed"
    r"|^\s*error: script .* exited with"
    r"|^Traceback|node:internal"
    r"|^\s*[\w ]*\b\d+ (passed|failed|failures?|errors?)\b"
    r"|^\s*(tests|suites|pass|fail|cancelled|skipped|todo|duration_ms):? [\d.]+$"
    r"|^\s*(Subtest:|error: 'test failed')"
    r"|^\s*(#|//|\*)"
    r"|^\s*[\d>|]+\s*\|"  # source excerpts
    r"|expect\(.*\)\.\w+",
    re.IGNORECASE,
)

#: Most telling first. The first line matching the highest pattern wins.
_TELLING = [
    re.compile(pattern)
    for pattern in (
        r"\b(ENOENT|EACCES|EADDRINUSE|EMFILE|ENOTFOUND|EAI_AGAIN|ECONNREFUSED|ENETUNREACH)\b",
        r"^(?:E\s+)?(?:[\w$]+[.:]+)*\w*(?:Error|Exception)(?: \[\w+\])?: \S",
        r"(?i)cannot find (module|package)|no such file or directory|command not found"
        r"|address already in use|too many open files|could not resolve host"
        r"|connection refused|permission denied|unbound variable|can't open file"
        r"|unsupported locale|invalid byte sequence|name resolution",
        r"(?i)\bexpected\b.*\b(got|received|actual|but|to (be|equal|eql|match|have))\b"
        r"|\bgot\b.*\bwant\b",
        r"_test\.go:\d+:|\bpanic:|\bfatal:|panicked at|Failed asserting",
        r"(?i)\w(Error|Exception)\b|^\s*error\b|\berror(\[\w+\])?:",
        r"(?i)^\s*(FAIL(ED|URE)?\b|not ok\b|[✗✕✖×●])",
        r"(?i)\bfail",
    )
]

_EXPECTED = re.compile(r"^\s*expected\b.*:\s*\S", re.IGNORECASE)
_RECEIVED = re.compile(r"^\s*(received|actual|got|but was)\b.*:\s*\S", re.IGNORECASE)
_DIFF_LINE = re.compile(r"^\s*[-+]\s*(?!actual|expected)\S", re.IGNORECASE)


def telling_line(output: str, normal_output: str = "") -> str:
    """The most informative line of `output` that a successful run does not print."""
    if re.search(r"^TAP version", output, re.MULTILINE):
        # What the tests themselves print ends up behind a "#" in this format.
        output, normal_output = (
            re.sub(r"^\s*# ", "", text, flags=re.MULTILINE) for text in (output, normal_output)
        )
    usual = _fingerprints(normal_output)
    lines = [line.rstrip() for line in output.splitlines()]
    fresh = [
        number
        for number, line in enumerate(lines)
        if line.strip() and not _NOISE.search(line) and _fingerprint(line) not in usual
    ]
    comparison = _comparison(lines, fresh)
    for rank, pattern in enumerate(_TELLING):
        if comparison and rank == 3:
            return comparison
        for number in fresh:
            if pattern.search(lines[number]):
                return _tidy(_with_sequel(lines, number))
    return _tidy(lines[fresh[-1]]) if fresh else ""


def _comparison(lines: List[str], fresh: List[int]) -> Optional[str]:
    """Join `Expected: ...` with the `Received: ...` that follows it."""
    for number in fresh:
        if _EXPECTED.search(lines[number]):
            for follower in lines[number + 1 : number + 3]:
                if _RECEIVED.search(follower):
                    return f"{lines[number].strip()}  {follower.strip()}"
    return None


def _with_sequel(lines: List[str], number: int) -> str:
    """Error messages that end in a colon continue on one of the next lines."""
    line = lines[number]
    if not line.endswith(":"):
        return line
    following = [later for later in lines[number + 1 : number + 8] if later.strip()]
    changed = [later.strip() for later in following if _DIFF_LINE.search(later)]
    if changed:
        return f"{line} {'  '.join(changed[:2])}"
    return f"{line} {following[0].strip()}" if following else line


def _tidy(line: str) -> str:
    """Without the margin that pytest prints, and without extra spaces."""
    return re.sub(r"\s+", " ", re.sub(r"^\s*E\s{2,}", "", line)).strip()


def _fingerprint(line: str) -> str:
    """Two lines that differ only in timings and addresses say the same."""
    return re.sub(r"0x[0-9a-f]+|\d+", "#", line).strip()


def _fingerprints(text: str) -> Set[str]:
    return {_fingerprint(line) for line in text.splitlines()}


def mentioned(output: str, name: str) -> bool:
    """Whether a failing run talks about this file or variable."""
    name = name.rstrip("/")
    base = name.rsplit("/", 1)[-1]
    stem = base.rsplit(".", 1)[0] if "." in base.lstrip(".") else base
    candidates = {name, base} | ({stem} if len(stem) > 3 else set())
    return any(
        re.search(r"(?<![\w-])" + re.escape(candidate) + r"(?![\w-])", output)
        for candidate in candidates
    )
