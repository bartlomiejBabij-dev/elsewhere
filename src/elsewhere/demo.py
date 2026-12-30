"""A tiny project whose tests pass, but only on the machine that wrote them."""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, List, Mapping, Tuple

_SHOP = """\
import json
import os
import socket
from datetime import datetime


def price_in_euro(dollars):
    with open("config/rates.json") as file:
        return round(dollars * json.load(file)["EUR"], 2)


def menu():
    with open("menu.txt") as file:
        return file.read().splitlines()


def api_key():
    return os.environ["SHOP_API_KEY"]


def receipt_date(timestamp):
    return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d")


def open_shop():
    return socket.create_server(("127.0.0.1", {port}))
"""

_TESTS = """\
import time
import unittest

import shop


class ShopTest(unittest.TestCase):
    def test_converts_prices(self):
        self.assertEqual(shop.price_in_euro(10), 9.2)

    def test_reads_the_menu(self):
        self.assertIn("café crème", shop.menu())

    def test_has_an_api_key(self):
        self.assertTrue(shop.api_key())

    def test_dates_receipts(self):
        self.assertEqual(shop.receipt_date({timestamp}), "2026-01-01")

    def test_opens(self):
        with shop.open_shop():
            time.sleep(0.2)


unittest.main()
"""


def create(folder: Path, env: Mapping[str, str]) -> Tuple[List[str], Dict[str, str], Path]:
    """Build the project; return the command, the environment and the directory to run it in."""
    project = folder / "corner-shop"
    (project / "config").mkdir(parents=True)
    with socket.create_server(("127.0.0.1", 0)) as spare:
        port = spare.getsockname()[1]
    # Half past eleven in the morning in Greenwich is the same day almost
    # everywhere. Where it is not, half past ten is.
    ahead = time.localtime().tm_gmtoff > 12 * 3600
    timestamp = 1767263400 if ahead else 1767267000
    files = {
        "shop.py": _SHOP.replace("{port}", str(port)),
        "test_shop.py": _TESTS.replace("{timestamp}", str(timestamp)),
        "menu.txt": "espresso\ncafé crème\n",
        "config/rates.json": '{"EUR": 0.92}\n',
        ".gitignore": "__pycache__/\n",
    }
    for name, text in files.items():
        (project / name).write_text(text, encoding="utf-8")
    committed = sorted(set(files) - {"config/rates.json"})  # somebody forgot to `git add` it
    me = ["-c", "user.name=You", "-c", "user.email=you@example.com", "-c", "commit.gpgsign=false"]
    for step in (["init", "--quiet"], ["add", *committed], [*me, "commit", "-qm", "Open shop"]):
        subprocess.run(["git", *step], cwd=project, check=True, stdin=subprocess.DEVNULL)
    python = "python3" if shutil.which("python3", path=env.get("PATH")) else sys.executable
    return [python, "test_shop.py"], {**env, "SHOP_API_KEY": "only-on-your-machine"}, project


def introduction(project: Path) -> str:
    return f"{os.fspath(project)} is a small project with a few bugs in it."
