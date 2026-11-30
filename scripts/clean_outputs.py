"""Remove generated outputs while preserving project documentation."""

import argparse
from pathlib import Path
import re
import shutil

from plm.core.locking import workspace_lock


_GENERATED_DIAGRAM = re.compile(r"(?:clock_(?:tree|mode[0-9]+)|rx_clk_tree|rst_mux)\.svg\Z")


def clean_outputs(workspace):
    workspace = Path(workspace)
    with workspace_lock(workspace):
        for name in ("rtl", "tb", "sdc", ".plm", "filelists"):
            path = workspace / name
            if path.is_symlink():
                path.unlink()
            elif path.is_dir():
                shutil.rmtree(path)
            elif path.exists():
                path.unlink()
        flist = workspace / "flist.f"
        if flist.is_file() or flist.is_symlink():
            flist.unlink()
        docs = workspace / "docs"
        if docs.is_dir() and not docs.is_symlink():
            for path in docs.iterdir():
                if _GENERATED_DIAGRAM.fullmatch(path.name) and (path.is_file() or path.is_symlink()):
                    path.unlink()
            if not any(docs.iterdir()):
                docs.rmdir()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    args = parser.parse_args()
    clean_outputs(args.workspace)


if __name__ == "__main__":
    main()
