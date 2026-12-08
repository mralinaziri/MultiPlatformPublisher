"""Insert a debug log line into ``except Exception`` blocks that swallow errors.

Behaviour is unchanged: the block still continues/returns exactly as before, it
just leaves a debug record (with the traceback) instead of disappearing.
"""

from __future__ import annotations

import argparse
import pathlib
import re

ROOT = pathlib.Path("mpp")
EXCEPT = re.compile(r"^(\s*)except Exception[:(]")
LOG_DEF = re.compile(r"^log\s*=\s*", re.MULTILINE)


def enclosing_def(lines: list[str], index: int) -> str:
    for back in range(index, -1, -1):
        match = re.match(r"\s*(?:async )?def (\w+)", lines[back])
        if match:
            return match.group(1)
    return "module"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    options = parser.parse_args()
    changed_files = 0
    inserted = 0
    skipped: list[str] = []
    for path in sorted(ROOT.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        if "except Exception" not in text:
            continue
        lines = text.splitlines(keepends=True)
        out: list[str] = []
        local = 0
        index = 0
        while index < len(lines):
            line = lines[index]
            out.append(line)
            match = EXCEPT.match(line)
            if not match:
                index += 1
                continue
            body_start = index + 1
            if body_start >= len(lines):
                index += 1
                continue
            body_line = lines[body_start]
            if not body_line.strip() or body_line.strip().startswith("#"):
                index += 1
                continue
            lookahead = "".join(lines[body_start:body_start + 4])
            if "log." in lookahead:
                index += 1
                continue
            indent = re.match(r"(\s*)", body_line).group(1)
            operation = enclosing_def(lines, index)
            out.append(
                f'{indent}log.debug("{operation}: ignored error", exc_info=True)\n'
            )
            local += 1
            index += 1
        if not local:
            continue
        if not LOG_DEF.search("".join(lines)):
            skipped.append(str(path))
            continue
        inserted += local
        changed_files += 1
        if options.apply:
            path.write_text("".join(out), encoding="utf-8")
    print(f"files: {changed_files}  inserted: {inserted}  no-log-modules: {skipped}")


if __name__ == "__main__":
    main()
