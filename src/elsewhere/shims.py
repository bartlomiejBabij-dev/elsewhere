"""Changing what no setting changes, by having Node and Python load a few lines of code first.

* Another order of files: ext4, APFS, NTFS and overlayfs all list the same
  directory differently, and nothing short of another disk changes that.
* Another default encoding: before version 3.15, Python on Windows reads and
  writes text as cp1252 unless it is told otherwise.

And one only repairs what a simulation would break: `time.sleep` with libfaketime.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Dict, Mapping

#: Names the file a shim creates once it has actually changed something.
MARKER = "ELSEWHERE_MARKER"

_NODE = """\
"use strict";
const fs = require("fs");
const marker = process.env.ELSEWHERE_MARKER;
let marked = !marker;
function reversed(names) {
  if (!Array.isArray(names) || names.length < 2) return names;
  if (!marked) {
    marked = true;
    try { fs.closeSync(fs.openSync(marker, "w")); } catch {}
  }
  return names.reverse();
}
const { readdir, readdirSync } = fs;
const promised = fs.promises.readdir;
fs.readdirSync = function (...args) {
  return reversed(readdirSync.apply(this, args));
};
fs.readdir = function (...args) {
  const callback = args[args.length - 1];
  if (typeof callback === "function") {
    args[args.length - 1] = (error, names) => callback(error, error ? names : reversed(names));
  }
  return readdir.apply(this, args);
};
fs.promises.readdir = async function (...args) {
  return reversed(await promised.apply(this, args));
};
require("module").syncBuiltinESMExports();
"""

_PYTHON = '''\
import os
import sys


class _Builtin:
    """Behaves like the built-in function it replaces: it does not turn into a method
    when a class borrows it, as the pathlib of Python 3.9 does, and it can be pickled,
    as multiprocessing does."""

    def __init__(self, module, name, function):
        self.__module__, self.__name__ = module.__name__, name
        self._function = function

    def __call__(self, *args, **kwargs):
        return self._function(*args, **kwargs)

    def __reduce__(self):
        return self.__name__


def _replace(module, name, function):
    setattr(module, name, _Builtin(module, name, function))


def _mark():
    try:
        os.close(os.open(os.environ["ELSEWHERE_MARKER"], os.O_CREAT | os.O_WRONLY))
    except (KeyError, OSError):
        pass


def _load_the_real_one():
    """Homebrew, Debian and coverage.py ship a sitecustomize of their own."""
    here = os.path.dirname(os.path.abspath(__file__))
    for entry in sys.path:
        path = os.path.join(entry or ".", "sitecustomize.py")
        if os.path.abspath(entry or ".") != here and os.path.isfile(path):
            with open(path, "rb") as source:
                code = compile(source.read(), path, "exec")
            exec(code, {"__name__": "sitecustomize", "__file__": path})
            return


'''

_PYTHON_LISTINGS = """\
def _reverse_listings():
    listdir, scandir = os.listdir, os.scandir

    def reversed_listdir(*args, **kwargs):
        names = listdir(*args, **kwargs)
        if len(names) > 1:
            _mark()
        names.reverse()
        return names

    class ReversedScandir:
        def __init__(self, entries):
            self._source, self._entries = entries, None

        def __iter__(self):
            return self

        def __next__(self):
            if self._entries is None:
                self._entries = list(self._source)
                if len(self._entries) > 1:
                    _mark()
            if not self._entries:
                raise StopIteration
            return self._entries.pop()

        def __enter__(self):
            return self

        def __exit__(self, *_):
            self.close()

        def close(self):
            self._source.close()

    def reversed_scandir(*args, **kwargs):
        return ReversedScandir(scandir(*args, **kwargs))

    _replace(os, "listdir", reversed_listdir)
    _replace(os, "scandir", reversed_scandir)
    os.supports_fd.update({os.listdir, os.scandir})


_reverse_listings()
_load_the_real_one()
"""

_PYTHON_ENCODING = '''\
def _prefers_utf8():
    """Whether this Python would not use cp1252 on Windows either."""
    choice = sys._xoptions.get("utf8") or os.environ.get("PYTHONUTF8")
    return choice != "0" if choice else sys.version_info >= (3, 15)


def _files_in_cp1252():
    import builtins
    import io
    import locale

    original = io.open

    def cp1252_open(
        file, mode="r", buffering=-1, encoding=None, errors=None, newline=None, *args, **kwargs
    ):
        if "b" not in mode and encoding in (None, "locale"):
            encoding = "cp1252"
        return original(file, mode, buffering, encoding, errors, newline, *args, **kwargs)

    _replace(builtins, "open", cp1252_open)
    io.open = builtins.open
    if hasattr(io, "text_encoding"):
        io.text_encoding = lambda encoding, stacklevel=2: encoding or "cp1252"
    locale.getpreferredencoding = lambda do_setlocale=True: "cp1252"
    if hasattr(locale, "getencoding"):
        locale.getencoding = lambda: "cp1252"
    _pipes_in_cp1252(io, locale)


def _pipes_in_cp1252(io, locale):
    """Both ends of a pipe have to agree. Since version 3.11, subprocess asks the locale
    module, but not in the UTF-8 mode that Python turns on when there is no locale."""
    if sys.version_info < (3, 10):
        import _bootlocale

        _bootlocale.getpreferredencoding = locale.getpreferredencoding
        return
    if sys.version_info >= (3, 11) and not sys.flags.utf8_mode:
        return
    import subprocess

    class Io:
        def __getattr__(self, name):
            return getattr(io, name)

        def TextIOWrapper(self, *args, encoding=None, **kwargs):
            encoding = "cp1252" if encoding in (None, "locale") else encoding
            return io.TextIOWrapper(*args, encoding=encoding, **kwargs)

    subprocess.io = Io()
    subprocess._text_encoding = lambda: "cp1252"


def _output_in_cp1252():
    if os.environ.get("PYTHONIOENCODING"):
        return
    for stream in filter(None, [sys.stdin, sys.stdout]):
        stream.reconfigure(encoding="cp1252", errors="surrogateescape")
    if sys.stderr:
        sys.stderr.reconfigure(encoding="cp1252", errors="backslashreplace")


if not _prefers_utf8():
    _mark()
    for change in CHANGES:
        change()
_load_the_real_one()
'''

_PYTHON_SLEEP = '''\
def _sleep_without_a_deadline():
    """Since version 3.11, time.sleep waits for a certain moment of the monotonic
    clock. libfaketime 0.9 confuses it with the clock on the wall and fails."""
    import select
    import time

    def sleep(seconds):
        if seconds < 0:
            raise ValueError("sleep length must be non-negative")
        select.select([], [], [], seconds)

    _replace(time, "sleep", sleep)


if sys.version_info >= (3, 11):
    _sleep_without_a_deadline()
_load_the_real_one()
'''


def reverse_listings(folder: Path, env: Mapping[str, str]) -> Dict[str, str]:
    """Write the shims to `folder` and return the variables that switch them on."""
    node = folder / "reverse-listings.cjs"
    node.write_text(_NODE, encoding="utf-8")
    quoted = str(node).replace("\\", "\\\\").replace('"', '\\"')
    return {
        **_python_shim(folder, env, _PYTHON_LISTINGS),
        "NODE_OPTIONS": f'{env.get("NODE_OPTIONS", "")} --require "{quoted}"'.strip(),
    }


def default_to_cp1252(
    folder: Path, env: Mapping[str, str], *, files: bool = True, output: bool = True
) -> Dict[str, str]:
    changes = ["_files_in_cp1252"] * files + ["_output_in_cp1252"] * output
    code = _PYTHON_ENCODING.replace("CHANGES", f"[{', '.join(changes)}]")
    return _python_shim(folder, env, code)


def sleep_with_faketime(folder: Path, env: Mapping[str, str]) -> Dict[str, str]:
    return _python_shim(folder, env, _PYTHON_SLEEP)


def was_used(folder: Path) -> bool:
    """Whether a shim in `folder` has made any difference to anybody."""
    return (folder / "used").exists()


def _python_shim(folder: Path, env: Mapping[str, str], code: str) -> Dict[str, str]:
    place = folder / "python"
    place.mkdir()
    (place / "sitecustomize.py").write_text(_PYTHON + code, encoding="utf-8")
    return {
        MARKER: str(folder / "used"),
        "PYTHONPATH": os.pathsep.join(filter(None, [str(place), env.get("PYTHONPATH")])),
    }
