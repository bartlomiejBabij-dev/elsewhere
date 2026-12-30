"""Entry point for `python -m elsewhere` and for the single-file `elsewhere.pyz`."""

import sys

if sys.version_info < (3, 9):
    sys.exit("elsewhere needs Python 3.9 or newer, but this is Python " + sys.version.split()[0])

from elsewhere.cli import main

if __name__ == "__main__":
    sys.exit(main())
