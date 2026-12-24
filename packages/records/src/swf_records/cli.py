"""`swf-records check FILE...` says whether files are valid records; `swf-records schema [KIND]` prints a format."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .io import RecordError, read
from .models import KINDS, schema_of


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="swf-records", description="The six records the factory's parts exchange")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check", help="are these files valid records?")
    c.add_argument("files", nargs="+", type=Path)
    s = sub.add_parser("schema", help="a format as JSON Schema")
    s.add_argument("kind", nargs="?", choices=list(KINDS))
    s.add_argument("--out", type=Path, help="write every format into this folder")
    a = p.parse_args(argv)
    if a.cmd == "schema":
        for kind in [a.kind] if a.kind else KINDS:
            text = json.dumps(schema_of(kind), indent=2) + "\n"
            if a.out:
                a.out.mkdir(parents=True, exist_ok=True)
                (a.out / f"{kind}-{KINDS[kind].version_}.json").write_text(text)
            else:
                print(text, end="")
        return 0
    rc = 0
    for f in a.files:
        try:
            print(f"{f}: ok, a {read(f).kind_} record")
        except (RecordError, OSError) as e:
            print(f"{f}: {e}", file=sys.stderr)
            rc = 1
    return rc


if __name__ == "__main__":
    sys.exit(main())
