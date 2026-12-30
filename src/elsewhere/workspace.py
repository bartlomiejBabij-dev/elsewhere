"""Recreating your checkout somewhere else, with or without the files git knows nothing about."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Callable, Collection, Dict, List, Mapping, Optional, Set

from .runner import relocate

#: What package managers create, and the files that have to sit next to it for
#: the name to mean that. Your teammates have these too, so they are always
#: carried over and never blamed for anything.
INSTALLED = {
    "node_modules": (),
    "bower_components": (),
    ".yarn": (),
    ".pnp.cjs": (),
    ".pnp.loader.mjs": (),
    "__pypackages__": (),
    ".tox": (),
    ".nox": (),
    ".bundle": (),
    ".dart_tool": (),
    "elm-stuff": (),
    "vendor": ("composer.json", "Gemfile", "go.mod"),
    "target": ("Cargo.toml",),
    "deps": ("mix.exs",),
    "Pods": ("Podfile",),
}

#: Set by git while it runs a hook. They would point our own git commands, and
#: the command under test, back at the original repository.
_GIT_LOCATION = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_COMMON_DIR",
    "GIT_NAMESPACE",
    "GIT_PREFIX",
)

_MOST_FILES_NAMED = 20
_MOST_FILES_COPIED = 2000
_MOST_BYTES_COPIED = 64 * 1024 * 1024

#: Prints every directory below argv[1] that Python imports from on its own.
_FIND_EDITABLE_INSTALLS = r"""
import glob, os, re, sys
root = sys.argv[1]
inside = re.compile(r"['\"](%s[^'\"]*)['\"]" % re.escape(root + os.sep))
found = [entry for entry in sys.path if (entry + os.sep).startswith(root + os.sep)]
for entry in sys.path:
    for finder in glob.glob(os.path.join(glob.escape(entry), "__editable__*finder*.py")):
        with open(finder, encoding="utf-8") as source:
            found += [os.path.dirname(path) for path in inside.findall(source.read())]
print("\0".join(found), end="")
"""


@dataclass(frozen=True)
class Extra:
    """Something in your checkout that a fresh clone would not have."""

    path: str
    ignored: bool


class Workspace:
    """The git checkout the command runs in."""

    def __init__(self, root: Path, cwd: Path, env: Mapping[str, str]) -> None:
        self.root = root
        self.subdir = Path(os.path.relpath(cwd.resolve(), root))
        self._env = {name: value for name, value in env.items() if name not in _GIT_LOCATION}

    @classmethod
    def find(cls, cwd: Path, env: Mapping[str, str]) -> Optional[Workspace]:
        here = cls(cwd, cwd, env)
        try:
            top = here._git(cwd, "rev-parse", "--show-toplevel")
        except (OSError, subprocess.CalledProcessError):
            return None
        root = Path(os.fsdecode(top).rstrip("\n"))
        return cls(root, cwd, env) if root.is_dir() and root != Path(root.anchor) else None

    # -- what is in it ----------------------------------------------------------------

    @cached_property
    def tracked(self) -> List[str]:
        return sorted(set(self._ls_files("--cached", "--recurse-submodules")))

    @cached_property
    def _untracked(self) -> List[str]:
        return self._ls_files("--others", "--directory", "--no-empty-directory")

    @cached_property
    def installed(self) -> List[str]:
        return [path for path in self._untracked if self._is_installed(path)]

    @cached_property
    def extras(self) -> List[Extra]:
        ignored = set(self._ls_files("--others", "--ignored", "--exclude-standard", "--directory"))
        found = []
        for path in self._untracked:
            if self._is_installed(path):
                continue
            # Being told about `config/local.json` beats being told about `config/`.
            for file in self._files_if_few(path) or [path]:
                found.append(Extra(file, path in ignored or file in ignored))
        return found

    def _files_if_few(self, path: str) -> List[str]:
        """The files below a directory, or nothing if there are too many to name."""
        files: List[str] = []
        if path.endswith("/"):
            for folder, folders, names in os.walk(self.root / path):
                links = [name for name in folders if os.path.islink(os.path.join(folder, name))]
                here = os.path.relpath(folder, self.root)
                files += [os.path.join(here, name) for name in sorted([*names, *links])]
                if len(files) > _MOST_FILES_NAMED or len(folders) > _MOST_FILES_NAMED:
                    return []
        return files

    def _is_installed(self, path: str) -> bool:
        place = self.root / path
        if place.name.endswith(".egg-info") or (place / "pyvenv.cfg").is_file():
            return True
        if place.name not in INSTALLED:
            return False
        neighbours = INSTALLED[place.name]
        return not neighbours or any((place.parent / name).is_file() for name in neighbours)

    # -- recreating it ----------------------------------------------------------------

    def recreate(self, dest: Path, without: Collection[str] = ()) -> None:
        """Build a clone of the checkout in `dest`, leaving out the extras in `without`.

        Tracked files are copied as they are on disk, so uncommitted edits are
        part of the copy: the only thing under test is what git does not know.
        """
        dest.parent.mkdir(parents=True, exist_ok=True)
        self._clone_history(dest)
        known: Set[Path] = set()
        for path in self.tracked:
            target = dest / path
            if target.parent not in known:
                target.parent.mkdir(parents=True, exist_ok=True)
                known.add(target.parent)
            _copy_file(self.root / path, target)
        for path in self.installed:
            self._bring_installed(path, dest)
        for extra in self.extras:
            if extra.path not in without:
                _bring(self.root / extra.path, dest / extra.path, dest)

    def _clone_history(self, dest: Path) -> None:
        """Give the copy a repository of its own, so that nothing can touch yours."""
        try:
            self._git(
                self.root, "clone", "--quiet", "--shared", "--no-checkout", "--", ".", str(dest)
            )
        except subprocess.CalledProcessError:
            remove(dest)
            dest.mkdir()
            self._git(dest, "init", "--quiet")
            return
        for arguments in (("reset", "--quiet"), self._origin()):
            try:
                self._git(dest, *arguments)
            except subprocess.CalledProcessError:
                pass  # no commit yet, or no remote: the copy is as bare as the original

    def _origin(self) -> List[str]:
        try:
            url = self._git(self.root, "remote", "get-url", "origin")
        except subprocess.CalledProcessError:
            return ["remote", "remove", "origin"]
        return ["remote", "set-url", "origin", os.fsdecode(url).rstrip("\n")]

    def _bring_installed(self, path: str, dest: Path) -> None:
        """Link to installed packages one by one instead of to the whole folder.

        A linked `node_modules` or `vendor` would lead straight back to your
        checkout: workspace packages and composer's autoloader both resolve
        paths relative to where those folders really are.
        """
        source, target = self.root / path, dest / path
        if source.name not in ("node_modules", "vendor") or not source.is_dir():
            _link(source, target)
            return
        target.mkdir(parents=True, exist_ok=True)
        for entry in _listing(source):
            scoped = entry.name.startswith("@") and entry.is_dir(follow_symlinks=False)
            if scoped:
                (target / entry.name).mkdir(exist_ok=True)
                for package in _listing(Path(entry.path)):
                    self._link_package(package, target / entry.name / package.name, dest)
            elif source.name == "vendor" and entry.name in ("autoload.php", "composer", "bin"):
                _bring(Path(entry.path), target / entry.name, dest)
            else:
                self._link_package(entry, target / entry.name, dest)

    def _link_package(self, entry: os.DirEntry[str], target: Path, dest: Path) -> None:
        source = Path(entry.path)
        if entry.is_symlink():
            real = Path(os.path.realpath(source))
            if self.root in real.parents:
                inside = real.relative_to(self.root)
                if not any(part in INSTALLED for part in inside.parts):
                    source = dest / inside  # a workspace package: use the copy of it
        _link(source, target)

    def relocated(self, env: Mapping[str, str], dest: Path) -> Dict[str, str]:
        """The environment you would have if the project lived in `dest`."""
        moved = {
            name: relocate(value, str(self.root), str(dest))
            for name, value in env.items()
            if name not in _GIT_LOCATION
        }
        moved["PWD"] = str(dest / self.subdir)
        sources = [relocate(path, str(self.root), str(dest)) for path in self._editable_installs]
        if sources:
            existing = moved.get("PYTHONPATH")
            moved["PYTHONPATH"] = os.pathsep.join(sources + ([existing] if existing else []))
        return moved

    @cached_property
    def _editable_installs(self) -> List[str]:
        """Source folders that `pip install -e` hard-wired into Python.

        Without this a copy of a Python project would import the original one
        and pass no matter what is missing from the copy.
        """
        markers = ("pyproject.toml", "setup.py", "setup.cfg")
        if not any((place / name).is_file() for name in markers for place in self._projects()):
            return []
        found: List[str] = []
        for python in self._pythons():
            result = subprocess.run(
                [python, "-c", _FIND_EDITABLE_INSTALLS, str(self.root)],
                cwd="/",
                env=self._env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
            if result.returncode == 0:
                found += [path for path in os.fsdecode(result.stdout).split("\0") if path]
        installed = tuple(str(self.root / path) for path in self.installed)
        return [path for path in dict.fromkeys(found) if not path.startswith(installed)]

    def _projects(self) -> List[Path]:
        return [self.root, self.root / self.subdir]

    def _pythons(self) -> List[str]:
        candidates = [
            str(place / folder / "bin" / "python")
            for place in self._projects()
            for folder in (".venv", "venv")
        ]
        path = self._env.get("PATH")
        candidates += [shutil.which(name, path=path) or "" for name in ("python", "python3")]
        return [python for python in dict.fromkeys(candidates) if python and os.path.exists(python)]

    # -- git --------------------------------------------------------------------------

    def _ls_files(self, *options: str) -> List[str]:
        listing = self._git(self.root, "ls-files", "-z", *options)
        return [os.fsdecode(path) for path in listing.split(b"\0") if path]

    def _git(self, cwd: Path, *arguments: str) -> bytes:
        return subprocess.run(
            ["git", *arguments],
            cwd=cwd,
            env=self._env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=True,
        ).stdout


def remove(path: Path) -> None:
    """Delete a directory we created. Symlinks in it are deleted, never followed."""

    def make_writable_and_retry(function: Callable[[str], object], name: str, _: object) -> None:
        try:
            os.chmod(os.path.dirname(name), stat.S_IRWXU)
            if not os.path.islink(name):
                os.chmod(name, stat.S_IRWXU)
            function(name)
        except OSError:
            pass

    if path.is_symlink() or not path.exists():
        return
    shutil.rmtree(path, onerror=make_writable_and_retry)


def _copy_file(source: Path, target: Path) -> None:
    try:
        shutil.copy2(source, target, follow_symlinks=False)
    except FileNotFoundError:
        pass  # tracked, but deleted from the working tree
    except IsADirectoryError:
        target.mkdir(exist_ok=True)  # a submodule that was never checked out


def _bring(source: Path, target: Path, dest: Path) -> None:
    """Copy a file or a small directory; link to a big one."""
    target.parent.mkdir(parents=True, exist_ok=True)
    if dest.resolve() not in (target.resolve().parent, *target.resolve().parents):
        return  # some parent is a link out of the copy: it is there already
    if source.is_symlink() or not source.is_dir():
        if source.is_symlink() or source.is_file():
            _copy_file(source, target)
    elif _is_small(source):
        shutil.copytree(source, target, symlinks=True, dirs_exist_ok=True, ignore=_special_files)
    else:
        _link(source, target)


def _link(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    if not os.path.lexists(target):
        target.symlink_to(source)


def _listing(directory: Path) -> List[os.DirEntry[str]]:
    with os.scandir(directory) as entries:
        return sorted(entries, key=lambda entry: entry.name)


def _is_small(directory: Path) -> bool:
    files = size = 0
    for folder, _, names in os.walk(directory):
        for name in names:
            files += 1
            size += os.lstat(os.path.join(folder, name)).st_size
            if files > _MOST_FILES_COPIED or size > _MOST_BYTES_COPIED:
                return False
    return True


def _special_files(folder: str, names: List[str]) -> List[str]:
    """Sockets and pipes, which cannot be copied and make no sense in a copy."""
    special = []
    for name in names:
        mode = os.lstat(os.path.join(folder, name)).st_mode
        if stat.S_ISSOCK(mode) or stat.S_ISFIFO(mode):
            special.append(name)
    return special
