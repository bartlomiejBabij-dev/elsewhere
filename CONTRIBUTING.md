# Contributing

Thank you for being here. You need Python 3.9 or newer and git; there is nothing to install.

```bash
make test    # all tests, about half a minute
make lint    # style and types, needs uv
make demo    # a run on a project with bugs in it
```

To run a single test: `python3 -m unittest tests.test_machines.FreshCloneTest`.

## Wrong answers

If `elsewhere` blames the wrong thing, please open an issue, even if you have no idea why. The best
report is a command and a few files that show it. The best pull request adds them as a test: have a
look at `tests/test_machines.py`, where every test is a small project that breaks in one particular
way.

## Adding a machine

A machine is a class in `src/elsewhere/machines.py`. It says how it differs from yours, and it knows
how to change a sandbox accordingly. This one is a server where new files are private:

```python
class ParanoidServer(Machine):
    id = "umask"
    name = "paranoid server"
    blurb = "umask 077, new files are private"
    catches = "files that another user has to read, like those a web server delivers"

    def differences(self, ctx: Context) -> List[Difference]:
        return [
            Difference(
                "umask",
                "needs the files it creates to be readable by everybody",
                "set the permissions of files that others have to read",
            )
        ]

    @contextmanager
    def build(self, ctx: Context, active: Sequence[Difference]) -> Iterator[List[Sandbox]]:
        box = ctx.sandbox()
        if active:
            box.in_child.append(lambda: os.umask(0o077))
        yield [box]
```

Add an instance of it to `catalogue()`, and that is all. `build` is called with some of the
differences, and with none to see whether the machine itself is to blame. Finding the smallest set
that breaks the command is not your problem.

If the machine only changes environment variables, `Settings` needs no class at all.

A machine is a good one if

- somebody has lost an hour to it. Real stories beat clever ideas.
- it works without root, without a virtual machine and without installing anything.
- a well-written project passes. `NoFalseAlarmTest` runs one on every machine.
- it comes with a test in `tests/test_machines.py`: a script that works here and breaks there.

## Where things are

| File | What it does |
| :-- | :-- |
| `cli.py` | Options, exit codes, putting it all together |
| `machines.py` | The machines |
| `examine.py` | One machine, one command: does it work, and if not, why? |
| `culprits.py` | The bisection |
| `evidence.py` | Picks the one line of the output that says what went wrong |
| `workspace.py` | Recreates a checkout in another place, with or without some files |
| `network.py` | Takes the internet away |
| `home.py` | Which files in a home directory are tools, and which are personal |
| `shims.py` | Lines of code that make Node and Python see another disk or another encoding |
| `runner.py`, `sandbox.py` | Starts processes and cleans up after them |
| `report.py` | What you see |
| `detect.py`, `demo.py` | Guesses the test command; builds the project for `--demo` |

## Releasing

Set the version in `src/elsewhere/__init__.py`, describe it in `CHANGELOG.md`, commit, and push a tag
such as `v0.2.0`. The release workflow runs the tests, builds everything and publishes the release.
