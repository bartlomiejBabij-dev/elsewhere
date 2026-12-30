from elsewhere.detect import replayed, test_command, without_caches

from .support import ProjectTest


class TestCommandTest(ProjectTest):
    def assertGuesses(self, files, command, source):
        self.write(files)
        guess = test_command(self.project, {"PATH": str(self.folder)})
        self.assertEqual(guess, (command.split(), source))

    def test_npm(self):
        files = {"package.json": '{"scripts": {"test": "jest"}}'}
        self.assertGuesses(files, "npm test", "package.json")

    def test_pnpm(self):
        files = {"package.json": '{"scripts": {"test": "vitest run"}}', "pnpm-lock.yaml": ""}
        self.assertGuesses(files, "pnpm test", "package.json")

    def test_pytest(self):
        files = {"pyproject.toml": "[tool.pytest.ini_options]\n"}
        self.assertGuesses(files, "pytest", "pyproject.toml")

    def test_pytest_in_uv(self):
        files = {"pyproject.toml": '[dependency-groups]\ndev = ["pytest"]\n', "uv.lock": ""}
        self.assertGuesses(files, "uv run pytest", "pyproject.toml")

    def test_unittest(self):
        files = {"tests/test_shop.py": "import unittest\n"}
        command = "python3 -m unittest discover -s tests"
        self.assertGuesses(files, command, "tests/test_shop.py")

    def test_unittest_in_a_package(self):
        files = {"tests/__init__.py": "", "tests/test_shop.py": "import unittest\n"}
        self.assertGuesses(files, "python3 -m unittest", "tests/test_shop.py")

    def test_go(self):
        self.assertGuesses({"go.mod": "module x\n"}, "go test ./...", "go.mod")

    def test_rust(self):
        self.assertGuesses({"Cargo.toml": ""}, "cargo test", "Cargo.toml")

    def test_make(self):
        self.assertGuesses({"Makefile": "all:\n\ncheck: all\n\ttrue\n"}, "make check", "Makefile")

    def test_no_idea(self):
        self.write({"package.json": '{"scripts": {"test": "echo Error: no test specified"}}'})
        self.assertIsNone(test_command(self.project, self.env))

    def test_broken_package_json(self):
        self.write({"package.json": "{"})
        self.assertIsNone(test_command(self.project, self.env))


class CachesTest(ProjectTest):
    def test_tells_go_to_run_the_tests_again(self):
        self.assertEqual(without_caches({"GOFLAGS": "-v"})["GOFLAGS"], "-v -count=1")

    def test_notices_remembered_results(self):
        self.assertTrue(replayed(" Tasks: 3 successful\n Time: 40ms >>> FULL TURBO\n"))
        self.assertTrue(replayed("make: 'test' is up to date.\n"))
        self.assertFalse(replayed("3 passed\n"))
