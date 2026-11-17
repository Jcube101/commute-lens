#!/usr/bin/env python3
"""
build_demo_site.py — assemble the public demo site from git-tracked files only.

Copies demo-site/ and data/demo/web/ into an output directory OUTSIDE the repo, so
the directory a web server points at can never contain config.yaml, real GPX
or pipeline outputs. Only files that git tracks are copied; anything
untracked or gitignored is left behind.

Usage:
    python3 scripts/build_demo_site.py [OUT_DIR]     # default: ~/sites/commute-lens-demo
"""

import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DEFAULT_OUT = Path.home() / "sites" / "commute-lens-demo"
SOURCES = {"demo-site": "", "data/demo/web": "data"}   # repo path -> path inside the site


def main() -> int:
    out = Path(sys.argv[1]).expanduser().resolve() if len(sys.argv) > 1 else DEFAULT_OUT
    if out == REPO or REPO in out.parents:
        print("ERROR: the output directory must be outside the repository.", file=sys.stderr)
        return 1
    tracked = subprocess.run(["git", "ls-files", "--"] + list(SOURCES), cwd=REPO,
                             capture_output=True, text=True, check=True).stdout.splitlines()
    if not tracked:
        print("ERROR: nothing tracked under demo-site/ or data/demo/web/.", file=sys.stderr)
        return 1
    if out.exists():
        shutil.rmtree(out)
    for rel in tracked:
        for src, dest in SOURCES.items():
            if rel == src or rel.startswith(src + "/"):
                target = out / dest / rel[len(src):].lstrip("/")
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(REPO / rel, target)
    print(f"{len(tracked)} tracked files copied to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
