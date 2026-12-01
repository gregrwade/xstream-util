"""Allow running via `python -m xstream_util`."""

import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main())
