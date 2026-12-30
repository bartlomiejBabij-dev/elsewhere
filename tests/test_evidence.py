import textwrap
import unittest

from elsewhere.evidence import mentioned, telling_line


class TellingLineTest(unittest.TestCase):
    def assertTells(self, output, line, normal=""):
        self.assertEqual(telling_line(textwrap.dedent(output), textwrap.dedent(normal)), line)

    def test_python_traceback(self):
        self.assertTells(
            """
            Traceback (most recent call last):
              File "shop.py", line 3, in <module>
                open("rates.json")
            FileNotFoundError: [Errno 2] No such file or directory: 'rates.json'
            """,
            "FileNotFoundError: [Errno 2] No such file or directory: 'rates.json'",
        )

    def test_pytest(self):
        self.assertTells(
            """
            ============================= test session starts ==============================
            collected 2 items

            tests/test_dates.py .F                                                   [100%]

            =================================== FAILURES ===================================
            __________________________________ test_date ___________________________________

                def test_date():
            >       assert day(0) == "1970-01-01"
            E       AssertionError: assert '1970-01-02' == '1970-01-01'
            E         - 1970-01-01
            E         + 1970-01-02

            tests/test_dates.py:7: AssertionError
            =========================== short test summary info ============================
            FAILED tests/test_dates.py::test_date - AssertionError: assert '1970-01-02' == ...
            ========================= 1 failed, 1 passed in 0.02s ==========================
            """,
            "AssertionError: assert '1970-01-02' == '1970-01-01'",
        )

    def test_unittest(self):
        self.assertTells(
            """
            .F
            ======================================================================
            FAIL: test_date (test_dates.DateTest)
            ----------------------------------------------------------------------
            Traceback (most recent call last):
              File "test_dates.py", line 9, in test_date
                self.assertEqual(day(0), "1970-01-01")
            AssertionError: '1970-01-02' != '1970-01-01'
            - 1970-01-02
            + 1970-01-01

            ----------------------------------------------------------------------
            Ran 2 tests in 0.001s

            FAILED (failures=1)
            """,
            "AssertionError: '1970-01-02' != '1970-01-01'",
        )

    def test_jest(self):
        self.assertTells(
            """
             FAIL  test/date.test.js
              ✕ formats dates (3 ms)

              ● formats dates

                expect(received).toBe(expected) // Object.is equality

                Expected: "1/1/2026"
                Received: "1/2/2026"

                  4 | test("formats dates", () => {
                > 5 |   expect(format(0)).toBe("1/1/2026");
                    |                     ^

            Tests:       1 failed, 1 total
            """,
            'Expected: "1/1/2026"  Received: "1/2/2026"',
        )

    def test_mocha(self):
        self.assertTells(
            """
              1 passing (4ms)
              1 failing

              1) dates
                   formats:

                  AssertionError [ERR_ASSERTION]: Expected values to be strictly equal:
                  + actual - expected

                  + '02.01.2026'
                  - '01.01.2026'

                  at Context.<anonymous> (test/date.js:5:12)
            """,
            "AssertionError [ERR_ASSERTION]: Expected values to be strictly equal: "
            "+ '02.01.2026' - '01.01.2026'",
        )

    def test_node_test_runner(self):
        self.assertTells(
            """
            TAP version 13
            # Error: Cannot find module './rates.json'
            # Require stack:
            #     at Module._load (node:internal/modules/cjs/loader:1104:12)
            # Subtest: test/shop.test.js
            not ok 1 - test/shop.test.js
              ---
              duration_ms: 56.21
              failureType: 'testCodeFailure'
              error: 'test failed'
              ...
            1..1
            # tests 1
            # pass 0
            # fail 1
            """,
            "Error: Cannot find module './rates.json'",
        )

    def test_go(self):
        self.assertTells(
            """
            --- FAIL: TestDay (0.00s)
                day_test.go:8: got "2026-01-02", want "2026-01-01"
            FAIL
            FAIL	example.com/day	0.003s
            """,
            'day_test.go:8: got "2026-01-02", want "2026-01-01"',
        )

    def test_rust(self):
        self.assertTells(
            """
            running 1 test
            test tests::reads_config ... FAILED

            ---- tests::reads_config stdout ----
            thread 'tests::reads_config' panicked at src/lib.rs:12:41:
            called `Result::unwrap()` on an `Err` value: Os { message: "No such file" }

            test result: FAILED. 0 passed; 1 failed; 0 ignored
            """,
            "thread 'tests::reads_config' panicked at src/lib.rs:12:41: "
            'called `Result::unwrap()` on an `Err` value: Os { message: "No such file" }',
        )

    def test_shell(self):
        self.assertTells(
            """
            building...
            ./build.sh: line 4: cd: /home/me/My: No such file or directory
            """,
            "./build.sh: line 4: cd: /home/me/My: No such file or directory",
        )

    def test_npm_has_nothing_to_say(self):
        self.assertTells(
            """
            > test
            > node check.js

            ReferenceError: colour is not defined
                at Object.<anonymous> (check.js:1:1)
            npm ERR! code 1
            npm ERR! Lifecycle script `test` failed with error:
            """,
            "ReferenceError: colour is not defined",
        )

    def test_ignores_what_a_successful_run_says_too(self):
        normal = "warning: failed to load the optional plugin (0.12s)\nall good\n"
        self.assertTells(
            """
            warning: failed to load the optional plugin (0.34s)
            something else is off
            """,
            "something else is off",
            normal,
        )

    def test_silence(self):
        self.assertTells("", "")


class MentionedTest(unittest.TestCase):
    def test_recognises_files_and_variables(self):
        self.assertTrue(mentioned("KeyError: 'API_KEY'", "API_KEY"))
        self.assertTrue(mentioned("cannot open config/rates.json", "config/rates.json"))
        self.assertTrue(mentioned("cannot open rates.json", "config/rates.json"))
        self.assertTrue(mentioned("No module named 'shop.helpers'", "src/shop/helpers.py"))
        self.assertTrue(mentioned("ENOENT: dist", "dist/"))

    def test_is_not_fooled_by_longer_names(self):
        self.assertFalse(mentioned("KeyError: 'MY_API_KEY_2'", "API_KEY"))
        self.assertFalse(mentioned("distribution", "dist/"))
