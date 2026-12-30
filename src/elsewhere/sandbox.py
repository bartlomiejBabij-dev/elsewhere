"""The world one run of the command gets to see."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple


@dataclass
class Sandbox:
    """Starts out identical to your machine; a simulated machine changes some fields."""

    env: Dict[str, str]
    cwd: Path
    #: Programs put in front of the command, e.g. ``["faketime", "-f", "+400d"]``.
    wrapper: List[str] = field(default_factory=list)
    #: Called in the child process, after fork and before the command starts.
    in_child: List[Callable[[], None]] = field(default_factory=list)
    #: Called in our own process as soon as the command is running.
    after_start: List[Callable[[], None]] = field(default_factory=list)
    #: ``(old, new)`` when the project was recreated in another directory.
    moved: Optional[Tuple[str, str]] = None
