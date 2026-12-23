"""Verify both bundled immutable datasets, then become the given command.

The place catalog is opened with immutable=1 at runtime, which instructs SQLite
to trust the file, so its integrity gate is not optional.  The image build runs
that gate in full (SQLite integrity_check and the row read-back) and fails on
any error; here only size and SHA-256 are compared with the manifest pinned in
the same read-only image, which proves the bytes are the ones the build checked.
The image carries no catalogue producer; producer freshness is bound in the
repository.
"""

import os
import subprocess
import sys

CHECKS = (
    ("/app/scripts/verification/verify_ephemeris_integrity.py", "--check"),
    ("/app/scripts/verification/verify_place_catalog.py", "--check", "--installed-image", "--identity-only"),
)


def main(command: list[str]) -> int:
    if not command:
        print("entrypoint: no command given", file=sys.stderr)
        return 2
    for check in CHECKS:
        status = subprocess.run([sys.executable, *check], check=False).returncode
        if status:
            return status if status > 0 else 1
    os.execv(command[0], command)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
