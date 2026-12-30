import os
import subprocess
import sys
from pathlib import Path

from elsewhere.workspace import Extra, Workspace, remove

from .support import ProjectTest


def everything_in(folder: Path):
    """All files and links below a directory, except for the insides of .git."""
    found = set()
    for place, folders, names in os.walk(folder):
        folders[:] = [name for name in folders if name != ".git"]
        links = [name for name in folders if os.path.islink(os.path.join(place, name))]
        found |= {os.path.relpath(os.path.join(place, name), folder) for name in names + links}
    return found


class WorkspaceTest(ProjectTest):
    def find(self, cwd: str = ".") -> Workspace:
        workspace = Workspace.find(self.project / cwd, self.env)
        assert workspace is not None
        return workspace

    def test_no_repository_no_workspace(self):
        self.assertIsNone(Workspace.find(self.project, self.env))

    def test_knows_what_git_does_not(self):
        self.write({"a.txt": "a", ".gitignore": ".env\ndist/\n", "sub dir/ż.txt": "ż"})
        self.commit()
        self.write({".env": "KEY=1", "dist/out.js": "", "new/one.txt": "", "new/two/three.txt": ""})
        workspace = self.find()
        self.assertEqual(workspace.tracked, [".gitignore", "a.txt", "sub dir/ż.txt"])
        self.assertEqual(
            sorted(workspace.extras, key=lambda extra: extra.path),
            [
                Extra(".env", True),
                Extra("dist/out.js", True),
                Extra("new/one.txt", False),
                Extra("new/two/three.txt", False),
            ],
        )

    def test_does_not_list_every_file_of_a_big_directory(self):
        self.write({"a.txt": "a"})
        self.commit()
        self.write({f"many/{number}.txt": "" for number in range(50)})
        self.assertEqual(self.find().extras, [Extra("many/", False)])

    def test_installed_packages_are_not_extras(self):
        self.write({"package.json": "{}", "Cargo.toml": "", ".gitignore": "node_modules\ntarget\n"})
        self.commit()
        self.write({"node_modules/ms/index.js": "", "target/debug/x": "", "env/pyvenv.cfg": ""})
        workspace = self.find()
        self.assertEqual(workspace.extras, [])
        self.assertEqual(sorted(workspace.installed), ["env/", "node_modules/", "target/"])

    def test_recreates_everything_but_what_it_is_told_to_leave_out(self):
        self.write({"a.txt": "a", "run.sh": "#!/bin/sh\n", ".gitignore": "*.log\n"})
        (self.project / "run.sh").chmod(0o755)
        (self.project / "link").symlink_to("a.txt")
        self.commit()
        self.write({"a.txt": "edited, not committed", "b.txt": "b", "c/d.txt": "d", "e.log": "e"})
        workspace, copy = self.find(), self.folder / "copy"
        workspace.recreate(copy, without={"b.txt"})
        self.assertEqual(everything_in(copy), everything_in(self.project) - {"b.txt"})
        self.assertEqual((copy / "a.txt").read_text(), "edited, not committed")
        self.assertTrue(os.access(copy / "run.sh", os.X_OK))
        self.assertEqual(os.readlink(copy / "link"), "a.txt")

    def test_the_copy_has_the_history_and_the_origin_but_cannot_touch_yours(self):
        self.write({"a.txt": "a"})
        self.commit()
        self.git("remote", "add", "origin", "https://example.com/project.git")
        copy = self.folder / "copy"
        self.find().recreate(copy)

        def git(*arguments, cwd=copy):
            result = subprocess.run(["git", *arguments], cwd=cwd, env=self.env, capture_output=True)
            return result.stdout.decode().strip()

        self.assertEqual(git("status", "--porcelain"), "")
        self.assertEqual(git("log", "--format=%s"), "Test")
        self.assertEqual(git("remote", "get-url", "origin"), "https://example.com/project.git")
        git("tag", "only-in-the-copy")
        self.assertEqual(git("tag"), "only-in-the-copy")
        self.assertEqual(git("tag", cwd=self.project), "")

    def test_works_before_the_first_commit(self):
        self.write({"a.txt": "a", "b.txt": "b"})
        self.git("init", "--quiet")
        self.git("add", "a.txt")
        workspace, copy = self.find(), self.folder / "copy"
        self.assertEqual(workspace.extras, [Extra("b.txt", False)])
        workspace.recreate(copy, without={"b.txt"})
        self.assertEqual(everything_in(copy), {"a.txt"})

    def test_files_deleted_from_disk_stay_deleted(self):
        self.write({"a.txt": "a", "b.txt": "b"})
        self.commit()
        (self.project / "b.txt").unlink()
        copy = self.folder / "copy"
        self.find().recreate(copy)
        self.assertEqual(everything_in(copy), {"a.txt"})

    def test_packages_of_a_monorepo_lead_to_the_copy(self):
        self.write({"packages/core/index.js": "1", ".gitignore": "node_modules\n"})
        self.commit()
        self.write({"node_modules/ms/index.js": "2", "node_modules/@types/ms/index.d.ts": "3"})
        (self.project / "node_modules/@me").mkdir()
        (self.project / "node_modules/@me/core").symlink_to("../../packages/core")
        copy = self.folder / "copy"
        self.find().recreate(copy)

        def leads_to(path):
            return os.path.realpath(copy / "node_modules" / path)

        self.assertEqual(leads_to("@me/core"), str(copy / "packages/core"))
        self.assertEqual(leads_to("ms"), str(self.project / "node_modules/ms"))
        self.assertEqual(leads_to("@types/ms"), str(self.project / "node_modules/@types/ms"))

    def test_moves_the_environment_along(self):
        self.write({"src/a.txt": "a"})
        self.commit()
        env = {
            **self.env,
            "BIN": f"/usr/bin:{self.project}/bin",
            "OTHER": f"{self.project}-two",
            "GIT_DIR": str(self.project / ".git"),
        }
        workspace = Workspace.find(self.project / "src", env)
        assert workspace is not None
        moved = workspace.relocated(env, Path("/copy"))
        self.assertEqual(moved["BIN"], "/usr/bin:/copy/bin")
        self.assertEqual(moved["OTHER"], f"{self.project}-two")
        self.assertEqual(moved["PWD"], "/copy/src")
        self.assertNotIn("GIT_DIR", moved)

    def test_finds_the_sources_of_editable_installs(self):
        self.write({"pyproject.toml": "", "src/shop/__init__.py": "", ".gitignore": ".venv\n"})
        self.commit()
        subprocess.run([sys.executable, "-m", "venv", "--without-pip", ".venv"], cwd=self.project)
        site = next((self.project / ".venv/lib").glob("python*/site-packages"))
        (site / "shop.pth").write_text(f"{self.project}/src\n")
        moved = self.find().relocated(self.env, Path("/copy"))
        self.assertEqual(moved["PYTHONPATH"], "/copy/src")


class RemoveTest(ProjectTest):
    def test_never_follows_links(self):
        self.write({"keep/me.txt": "precious"}, root=self.folder)
        self.write({"a.txt": "a"})
        (self.project / "link").symlink_to(self.folder / "keep")
        remove(self.project)
        self.assertFalse(self.project.exists())
        self.assertEqual((self.folder / "keep/me.txt").read_text(), "precious")

    def test_copes_with_read_only_directories(self):
        self.write({"locked/a.txt": "a"})
        (self.project / "locked").chmod(0o555)
        remove(self.project)
        self.assertFalse(self.project.exists())
