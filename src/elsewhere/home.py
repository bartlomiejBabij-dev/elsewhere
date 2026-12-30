"""Telling the tools installed in a home directory from the personal files in it."""

from __future__ import annotations

import os
from pathlib import Path
from typing import List, Tuple

#: Things a new laptop has as soon as the same tools are installed on it. They
#: exist on every simulated machine; anything else is yours alone.
TOOLS = frozenset(
    """
    .nvm .fnm .volta .nodenv .asdf .pyenv .rbenv .rvm .goenv .sdkman .jabba .proto
    .rustup .cargo/bin .cargo/env .cargo/registry .cargo/git
    go .m2/repository .m2/wrapper .gradle/caches .gradle/wrapper .gradle/jdks .gradle/native
    .ivy2/cache .sbt/boot .coursier .deno .bun .dotnet .nuget/packages .pub-cache .mix .hex
    .opam .ghcup .stack .elan .juliaup .julia .gem .node-gyp .pnpm-store .yarn/berry .yarn/cache
    .npm .conda/envs .conda/pkgs .pixi miniconda3 miniforge3 anaconda3 mambaforge
    .local/bin .local/lib .local/pipx .local/share/pipx .local/share/uv .local/share/mise
    .local/share/fnm .local/share/pnpm .local/share/virtualenv .local/share/virtualenvs
    .local/share/gem .local/share/hatch .cache/uv .cache/pip .cache/pypoetry .cache/pdm
    .cache/hatch .cache/pre-commit .cache/virtualenv .cache/yarn .cache/pnpm .cache/node
    .cache/node-gyp .cache/deno .cache/go-build .cache/coursier .cache/ms-playwright
    .cache/puppeteer .cache/selenium .cache/Cypress .cache/electron .cache/bazel
    .cache/bazelisk .cache/zig .cache/ccache .cache/composer .composer/cache .bundle/cache
    Android Library/Android Library/Caches Library/Python Library/pnpm Library/Developer
    """.split()
)

#: Folders where one application's files sit next to another's.
_SHARED = (".config", ".local/share", ".cache", "Library/Application Support")


def _ancestors(path: str) -> List[str]:
    parts = path.split("/")
    return ["/".join(parts[:count]) for count in range(1, len(parts))]


_OPENED = frozenset(_SHARED).union(*(_ancestors(path) for path in (*TOOLS, *_SHARED)))


def inventory(home: Path) -> Tuple[List[str], List[str]]:
    """Return ``(tools, personal files)`` as paths relative to `home`."""
    tools: List[str] = []
    personal: List[str] = []

    def visit(folder: str) -> None:
        try:
            names = sorted(os.listdir(home / folder))
        except OSError:
            return
        for name in names:
            path = f"{folder}/{name}" if folder else name
            if path in TOOLS:
                tools.append(path)
            elif path in _OPENED and (home / path).is_dir():
                visit(path)
            else:
                personal.append(path)

    visit("")
    return tools, personal
