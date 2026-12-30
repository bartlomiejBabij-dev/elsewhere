# elsewhere

### It works on my machine. Does it work `elsewhere`?

[![CI](https://github.com/bartlomiejBabij-dev/elsewhere/actions/workflows/ci.yml/badge.svg)](https://github.com/bartlomiejBabij-dev/elsewhere/actions/workflows/ci.yml)
[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-3776ab)](pyproject.toml)
[![No dependencies](https://img.shields.io/badge/dependencies-none-3fb950)](pyproject.toml)
[![MIT license](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

`elsewhere` runs any command, such as `npm test`, on 17 simulated machines that are not yours: a
fresh clone, a teammate's shell, a laptop with an empty home directory, an airplane, Kiribati. If the
command breaks on one of them, `elsewhere` narrows it down to **the one file, variable or setting
that makes the difference**.

<p align="center">
  <img src="docs/demo.svg" width="860" alt="elsewhere runs the tests of a small project on six simulated machines. They fail on three: the fresh clone needs config/rates.json, which is not in git; the teammate's shell lacks the variable SHOP_API_KEY; and in Kiribati a date is off by one because it depends on the local time zone.">
</p>

## Quick start

```bash
curl -fsSL https://github.com/bartlomiejBabij-dev/elsewhere/releases/latest/download/elsewhere.pyz -o elsewhere && chmod +x elsewhere
./elsewhere --demo       # watch it take a small broken project apart
./elsewhere npm test     # now yours: pytest, cargo test, make, ./script.sh, anything goes
```

That is one file of about 40 KB. It needs Python 3.9 or newer and git, which you most likely have, and
nothing else: no Docker, no root, no account, no config file.

<details>
<summary>Other ways to install it</summary>

```bash
# try it without installing anything
uvx --from git+https://github.com/bartlomiejBabij-dev/elsewhere elsewhere --demo

# install it as a command
pipx install git+https://github.com/bartlomiejBabij-dev/elsewhere

# from a checkout, to ~/.local/bin
make install
```

On Windows, run it inside WSL.

</details>

## The problem

The tests are green, so you push. Eight minutes later CI is red. Or CI is green too, and it is the new
colleague who cannot get the project to start.

It is always something only your machine has. A file you forgot to `git add`. A variable exported in
your `.zshrc` two years ago. A token in your home directory. A time zone. The usual way to find out
which is a series of commits called "fix ci", "fix ci again" and "please".

`elsewhere` finds out before you push, by running your command a few more times.

## Why elsewhere?

- **It names the culprit, not the symptom.** Not "fails in a fresh clone" but "needs
  `config/rates.json`, which is not in git".
- **It works with whatever you use.** If you can type it in a shell, you can run it `elsewhere`.
- **There is nothing to set up.** No config file, nothing added to your project.
- **It does not cry wolf.** Before it blames a machine, it checks that the command still works on
  yours. A test that fails now and then is reported as flaky, not as broken.
- **It stays on your machine.** No telemetry, no uploads, and `elsewhere` never prints the value of a
  variable, only its name.

## What it finds

The first project it proved wrong was this one: a test of `elsewhere` only passed in the time zone it
was written in. Here are a few more things that go unnoticed until somebody else runs them.

A file that nobody else has. This one hides in a monorepo, behind a symlink in `node_modules`:

```console
$ elsewhere --only clone npm test

  ✓ your machine        npm test                                                              0.2s

  ✗ fresh clone         only the files git knows about                                        0.2s
      why  needs packages/core/index.js, which is not in git
      got  Error: Cannot find module 'node_modules/@jsmono/core/index.js'. Please verify that the p…
      fix  git add packages/core/index.js
      see  elsewhere --shell clone
```

A script that somebody will run in `~/My Projects`:

```console
$ elsewhere --only folder ./check.sh

  ✓ your machine        ./check.sh                                                            0.0s

  ✗ another folder      a path with a space and an accent                                     0.0s
      why  cannot handle a space in the path of the project
      got  cp: target '/tmp/tmp.IEsxrq9LKK/copy': No such file or directory
      fix  quote paths in shell scripts: "$dir" instead of $dir
      see  elsewhere --shell folder
```

A test with an expiry date, down to the day:

```console
$ elsewhere --only future python3 expires.py

  ✓ your machine        python3 expires.py                                                    0.0s

  ✗ next year           400 days from now                                                     0.0s
      why  works on 2027-05-31, but no longer on 2027-06-01
      got  AssertionError: the licence has expired
      fix  look for hard-coded dates, certificates and tokens that expire
      see  elsewhere --shell future
```

`see` is always something you can paste to see the problem for yourself.

### The machines

| `--only` | Machine | How it differs from yours | What it finds |
| :-- | :-- | :-- | :-- |
| `clone` | Fresh clone | Only the files git knows about | A forgotten `git add`, a config file or build output in `.gitignore` |
| `shell` | Teammate's shell | None of your environment variables | Exports in your `.bashrc` or `.zshrc` that nobody knows about |
| `laptop` | New laptop | An empty home directory, same tools | Dotfiles, credentials and global settings the project relies on |
| `airplane` | Airplane mode | `localhost` works, the internet does not | Tests that quietly call a real API, and which one |
| `ci` | CI server | `CI=true` and a dumb terminal | Tools that behave differently in CI |
| `docker` | Bare container | No locale, no `USER`, no `TERM` | Ruby, Java and shell scripts that need a UTF-8 locale |
| `kiribati` | Kiribati | UTC+14, the first to see tomorrow | Dates parsed, printed or compared in local time |
| `samoa` | American Samoa | UTC-11, the last to leave yesterday | The same, on the other side of midnight |
| `istanbul` | Istanbul | Turkish: `1.234,5` and a dotless i | Numbers, dates and upper case that follow the system language |
| `folder` | Another folder | A path with a space and an accent | Absolute paths in configs, unquoted paths in scripts |
| `disk` | Another disk | Files listed in a different order | Code that relies on the order of `readdir` or `glob` |
| `windows` | Windows laptop | Python reads and prints cp1252, not UTF-8 | `open()` and `print()` without an encoding, until Python 3.15 |
| `mac` | Stock Mac | 256 open files, symlinked temp folder | Leaked file handles, temp paths that do not match |
| `vps` | One-core VPS | A single CPU | Worker counts like `cpus - 1`, hidden deadlocks |
| `busy` | Busy CI runner | The CPU is shared with three other jobs | Race conditions, timeouts that are only just long enough |
| `twins` | Two at once | A second copy running in parallel | Fixed ports, shared temp files and databases |
| `future` | Next year | 400 days from now | Hard-coded dates and certificates that expire |

`--quick` sticks to six of them: `clone`, `shell`, `laptop`, `airplane`, `ci` and `kiribati`.

## Everyday use

**Look around on a machine.** `--shell` opens a shell there:

```console
$ elsewhere --shell clone
  You are on: fresh clone (only the files git knows about). Type `exit` to come home.
  missing here: config/rates.json
```

**Check every push.** Put this in `.git/hooks/pre-push` and make it executable:

```sh
#!/bin/sh
exec elsewhere --only clone,shell npm test
```

**Use it in scripts.** `--json` prints a report for programs. The exit status is 0 if the command
works everywhere, 1 if it breaks somewhere and 2 if there is no way to tell, for example because it
does not work on your machine either.

```bash
elsewhere --json --quick npm test | jq -r '.machines[] | select(.result == "fail") | .why[]'
```

**Run it in CI.** Your CI server has a time zone, a network and a CPU of its own, so ask it about the
machines that are not CI servers:

```yaml
- run: |
    curl -fsSL https://github.com/bartlomiejBabij-dev/elsewhere/releases/latest/download/elsewhere.pyz -o /tmp/elsewhere
    python3 /tmp/elsewhere --only airplane,kiribati,samoa,istanbul,folder,twins npm test
```

`elsewhere --help` lists all options. Without a command, `elsewhere` guesses how your project runs its
tests from files such as `package.json`, `pyproject.toml`, `go.mod`, `Cargo.toml` or `Makefile`.

## How it works

1. It runs the command on your machine, to make sure that it works and to learn what its output
   normally looks like.
2. Every simulated machine is a list of *differences* from yours. For a fresh clone, that is every
   file git does not know about; for a teammate's shell, every variable that is not a standard one.
   Your command runs once with all of them.
3. If that fails, your machine gets another try, to rule out a flaky command. Then `elsewhere` runs the
   command with half of the differences, a quarter, and so on, until none can be taken away: Andreas
   Zeller's [delta debugging](https://en.wikipedia.org/wiki/Delta_debugging). Whatever the error
   message mentions is tried first. If that is the culprit, four runs settle the matter. If the error
   message is no help at all, finding one file among 2,500 takes 19.

On Linux, airplane mode is a private network without a way out. Services on your `localhost`, such as
a database in Docker, are passed through to it. A tiny name server in there refuses every lookup and
writes down who the command wanted to talk to.

## Good to know

- **Your command runs many times**, at least once per machine. That is what you want for tests, and
  not at all what you want for `./deploy.sh`.
- **Nothing holds it back.** Most machines run it in your own checkout, just as you would, and it can
  change files there. Only `clone`, `folder` and the second of the `twins` work on a temporary copy.
- **They are not virtual machines.** Your operating system, your CPU and your installed tools stay
  the same, so `elsewhere` cannot tell you that something does not compile on ARM or that a system
  library is missing.
- **Some need help from your system.** Airplane mode uses Linux user namespaces or the macOS sandbox.
  Ubuntu 24.04 and newer restrict the former; there it falls back to a proxy that refuses everything,
  and says so. `vps` and `future` only exist on Linux, and `future` needs
  [libfaketime](https://github.com/wolfcw/libfaketime), which does not fool Go programs. `disk` only
  affects Node and Python, `windows` only Python.
- **macOS needs testers.** Every change is tested on macOS, but only by a robot: nobody has used
  version 0.1.0 on a Mac by hand yet. If something looks wrong on yours, please
  [say so](https://github.com/bartlomiejBabij-dev/elsewhere/issues).

## Similar tools

- [onlyhere](https://github.com/bartlomiejBabij-dev/onlyhere), by the same author, goes deeper into one
  of these machines, the fresh clone. It also reads your code, so it finds a `./Button` that is really
  called `button.tsx`, or versions of Node that disagree. `onlyhere` looks for what your repository
  lacks, `elsewhere` for what your code takes for granted: a time zone, a network, an encoding, a CPU of
  its own.
- [otherbox](https://github.com/flossypurse-studios/otherbox) (npm) is the closest relative. It
  changes one environment setting at a time: the time zone, the locale, the home directory, the width
  of the terminal, even the version of Node. `elsewhere` also takes away files, the network and CPU
  cores, and when a machine differs in many ways, it finds the one that matters.
- [reprotest](https://pypi.org/project/reprotest/) from Debian builds a package under varying
  conditions and compares the results. It is the tool of choice for reproducible builds.
- Docker and dev containers give everybody the same machine. `elsewhere` tells you what goes wrong for
  everybody who does not use yours.

## Contributing

Bug reports about wrong answers are the most valuable contribution: a tool that blames the wrong file
is worse than no tool. New machines are welcome too, and most take about 20 lines.
[CONTRIBUTING.md](CONTRIBUTING.md) walks you through one.

```bash
git clone https://github.com/bartlomiejBabij-dev/elsewhere && cd elsewhere
make test    # no packages needed
make demo
```

Does your project work elsewhere? Show it:
[![works elsewhere](https://img.shields.io/badge/works-elsewhere-3fb950)](https://github.com/bartlomiejBabij-dev/elsewhere)

```markdown
[![works elsewhere](https://img.shields.io/badge/works-elsewhere-3fb950)](https://github.com/bartlomiejBabij-dev/elsewhere)
```

## License

[MIT](LICENSE)
