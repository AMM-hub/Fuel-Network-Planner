"""Legacy entrypoint forwarding to `python -m fuelnet.cli seed-demo`."""
from __future__ import annotations

import sys

from fuelnet.cli.__main__ import main as cli_main


def main() -> None:
    cli_main(["seed-demo", *sys.argv[1:]])


if __name__ == "__main__":
    main()
