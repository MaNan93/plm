"""Run optional RTL regressions with the project's VCS simulator."""

import os
from pathlib import Path
import shutil
import subprocess


def run_vcs(owner, directory, top, sources, marker):
    simulator = os.environ.get('PLM_VCS') or shutil.which('vcs')
    owner.assertTrue(simulator, 'VCS is required when PLM_RUN_RTL_SIM=1; set PLM_VCS if needed')
    directory = Path(directory)
    executable = directory / 'simv'
    build = subprocess.run(
        [simulator, '-full64', '-sverilog', '-timescale=1ns/1ps', '-kdb', '-debug_access+all',
         '-top', top, '-o', str(executable), *sources],
        cwd=directory, capture_output=True, text=True, timeout=240,
    )
    owner.assertEqual(build.returncode, 0, build.stdout[-6000:] + build.stderr[-6000:])
    result = subprocess.run([str(executable)], cwd=directory,
                            capture_output=True, text=True, timeout=60)
    transcript = result.stdout + result.stderr
    owner.assertEqual(result.returncode, 0, transcript[-6000:])
    owner.assertIn(marker, transcript, transcript[-6000:])
    print(f'VCS_SIM_RESULT: PASS top={top} ({marker})', flush=True)
