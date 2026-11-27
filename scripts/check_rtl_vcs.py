"""Run the PLM clock/reset RTL regressions with an installed, licensed VCS."""

import os
from pathlib import Path
import shutil
import subprocess
import sys


def main():
    if not (os.environ.get('PLM_VCS') or shutil.which('vcs')):
        raise SystemExit('VCS was not found on PATH; set PLM_VCS to its executable path.')
    root = Path(__file__).resolve().parents[1]
    env = dict(os.environ, PLM_RUN_RTL_SIM='1', PYTHONPATH=str(root / 'tests'))
    return subprocess.run([sys.executable, '-m', 'unittest', '-v',
                           'test_comb_clock_mux', 'test_dpr_phy_input', 'test_perst_reset'],
                          cwd=root, env=env).returncode


if __name__ == '__main__':
    raise SystemExit(main())
