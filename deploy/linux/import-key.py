#!/usr/bin/env python3
"""Move the Windows master key into the Linux server's ``.env``.

Run this on the server, after copying the escrow file made on Windows with
``mpp key-export <file>``:

    /opt/mpp/.venv/bin/python /opt/mpp/deploy/linux/import-key.py \\
        ~/mpp-key-escrow.json /opt/mpp/.env

The passphrase is asked interactively. Only the fingerprint is printed.
The escrow file is never written to the repository and is deleted afterwards.
"""

from __future__ import annotations

import getpass
import os
import stat
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mpp.security.key_escrow import key_fingerprint, import_key  # noqa: E402

ENV_KEY = "MPP_MASTER_KEY"


def write_env_key(key: bytes, env_path: Path) -> None:
    """Set ``MPP_MASTER_KEY`` in ``env_path`` without touching other lines."""
    if len(key) != 32:
        raise ValueError("master key must be 32 bytes")
    env_path = Path(env_path)
    env_path.parent.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    if env_path.exists():
        lines = env_path.read_text(encoding="utf-8").splitlines()
    found = False
    for index, line in enumerate(lines):
        if line.startswith(ENV_KEY + "="):
            lines[index] = f"{ENV_KEY}={key.hex()}"
            found = True
    if not found:
        lines.append(f"{ENV_KEY}={key.hex()}")
    tmp = env_path.with_name(env_path.name + ".tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.replace(tmp, env_path)
    try:
        env_path.chmod(stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        # Windows has no POSIX mode; the replace is still complete.
        pass


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(f"usage: {Path(argv[0]).name} <escrow.json> <.env path>", file=sys.stderr)
        return 2
    escrow = Path(argv[1])
    env_path = Path(argv[2])
    if not escrow.is_file():
        print(f"error: escrow file not found: {escrow}", file=sys.stderr)
        return 1
    # MPP_ESCROW_PASSPHRASE lets a panel console run without an interactive
    # prompt; set it only for that one start and remove it right after.
    passphrase = os.environ.get("MPP_ESCROW_PASSPHRASE", "")
    if not passphrase:
        passphrase = getpass.getpass("گذرواژهٔ escrow: ")
    try:
        key = import_key(escrow, passphrase)
    except Exception as exc:  # noqa: BLE001 - never echo the passphrase
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    write_env_key(key, env_path)
    print(f"master key written to {env_path} (fingerprint {key_fingerprint(key)})")
    print(f"delete the escrow file now: rm {escrow}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
