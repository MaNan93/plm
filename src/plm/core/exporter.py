"""
File-I/O orchestration for the RTL/testbench generators: this is the
"write the generated text to disk" layer, sitting between
plm.core.generator.{rtl,tb} (pure text generation) and plm.cli.main
(argparse/CLI concerns). No argparse, no sys.exit here -- callers (the
CLI, or anything else that wants to drive generation programmatically)
own error/exit-code handling.
"""

import hashlib
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import shutil
import tempfile
import uuid

from plm.core.generator import rtl, tb, sdc, clock_diagram, rst_diagram
from plm.core.locking import workspace_lock
from plm.core.naming import GenerationNames
from plm.core.plan import GenerationPlan, MANIFEST_SCHEMA_VERSION
from plm.core.paths import COMMON_DIR, TB_MAKEFILE
from plm.core.validation import ValidationError, ValidationIssue
from plm.core.verible import format_sv


OUTPUT_DIRS = ("rtl", "tb", "sdc", "docs")
MANIFEST_DIR = ".plm"
LEGACY_MANIFEST_DIR = "filelists"
FILELIST_NAME = "flist.f"
INSTALL_DIRS = OUTPUT_DIRS + (MANIFEST_DIR,)
INSTALL_ITEMS = INSTALL_DIRS + (FILELIST_NAME,)
MANIFEST_NAME = "manifest.json"
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def _file_hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _write_text(path, content):
    """Write generated text with stable LF endings on every platform."""
    with Path(path).open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(content)


def _output_files(directory):
    directory = Path(directory)
    return sorted(
        path for path in directory.rglob("*")
        if path.is_file() and path.name != MANIFEST_NAME
    )


def _write_manifest(plan, directory, kind):
    directory = Path(directory)
    manifest = plan.manifest_base()
    manifest["output"] = kind
    managed = (
        {
            "clock_tree.svg",
            "rst_mux.svg",
            *(["rx_clk_tree.svg"] if plan.options.arch == "serdes" else []),
            *(f"clock_mode{mode}.svg" for mode in plan.modes),
        }
        if kind == "docs"
        else None
    )
    manifest["files"] = {
        path.relative_to(directory).as_posix(): _file_hash(path)
        for path in _output_files(directory)
        if managed is None or path.relative_to(directory).as_posix() in managed
    }
    if kind == "rtl":
        manifest["filelist_sha256"] = _file_hash(filelist_path(directory.parent))
    target = manifest_path(directory.parent, kind)
    target.parent.mkdir(parents=True, exist_ok=True)
    _write_text(
        target,
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
    )
    return manifest


def manifest_path(workspace, kind):
    """Keep generation metadata under .plm/ in the workspace."""
    return Path(workspace) / MANIFEST_DIR / f"{kind}-manifest.json"


def legacy_manifest_path(workspace, kind):
    """Legacy pre-migration manifest path under filelists/."""
    return Path(workspace) / LEGACY_MANIFEST_DIR / f"{kind}-manifest.json"


def filelist_path(workspace):
    """Workspace-root RTL filelist path."""
    return Path(workspace) / FILELIST_NAME


def legacy_filelist_path(workspace):
    """Legacy filelists/flist.f path."""
    return Path(workspace) / LEGACY_MANIFEST_DIR / FILELIST_NAME


def _manifest_shape_issues(manifest, kind):
    """Return diagnostics for untrusted manifest JSON without raising."""
    prefix = f"{kind}:"
    if not isinstance(manifest, dict):
        return [f"{prefix} manifest root must be an object"]
    issues = []
    if manifest.get("schema_version") != MANIFEST_SCHEMA_VERSION:
        issues.append(f"{prefix} unsupported manifest schema_version")
    if manifest.get("output") != kind:
        issues.append(f"{prefix} manifest output must be {kind!r}")
    for field in (
        "generation_key",
        "config_hash",
        "generator_fingerprint",
    ):
        if not isinstance(manifest.get(field), str) or not _SHA256_RE.fullmatch(
            manifest.get(field, "")
        ):
            issues.append(f"{prefix} manifest {field} must be a SHA-256 hash")
    for field in ("formatter", "options", "design"):
        if not isinstance(manifest.get(field), dict):
            issues.append(f"{prefix} manifest {field} must be an object")

    files = manifest.get("files")
    if not isinstance(files, dict):
        issues.append(f"{prefix} manifest files must be an object")
        return issues
    for name, expected_hash in files.items():
        if not isinstance(name, str):
            issues.append(f"{prefix} manifest file name must be a string")
            continue
        path = PurePosixPath(name)
        windows_path = PureWindowsPath(name)
        if (
            not name
            or any(ord(character) < 32 for character in name)
            or "\\" in name
            or path.is_absolute()
            or windows_path.drive
            or ".." in path.parts
            or path == PurePosixPath(".")
            or name != path.as_posix()
        ):
            issues.append(f"{prefix} unsafe manifest file name {name!r}")
        if not isinstance(expected_hash, str) or not _SHA256_RE.fullmatch(
            expected_hash
        ):
            issues.append(f"{prefix} invalid SHA-256 for {name!r}")
    return issues


def _self_check_output_set(plan, workspace):
    """Validate staged files before the transactional output swap."""
    workspace = Path(workspace)
    issues = []
    names = GenerationNames.from_options(plan.options)
    required = {
        "rtl": {
            "src/pipe_lane_signal_pkg.sv",
            "src/pipe_lane_mode_dec.sv",
            "src/pipe_lane_sel_gen.sv",
            "src/pipe_lane_clk_router.sv",
            "src/pipe_lane_rst_mux.sv",
            "src/pipe_lane_data_m2p.sv",
            "src/pipe_lane_data_p2m.sv",
            "src/pipe_lane_mapper.sv",
            "src/pipe_lane_mapper_connection.sv",
        },
        "tb": {"tb_pipe_lane_mapper.sv"},
        "sdc": {"pipe_lane_mapper.sdc", "README.txt"},
        "docs": {"clock_tree.svg", "rst_mux.svg"},
    }
    required["docs"].update(f"clock_mode{mode}.svg" for mode in plan.modes)
    if plan.options.arch == "serdes":
        required["docs"].add("rx_clk_tree.svg")
    required = {
        kind: {str(PurePosixPath(path).with_name(names.file(PurePosixPath(path).name)))
               if path.endswith(".sv") else path for path in paths}
        for kind, paths in required.items()
    }
    manifests = {}
    for kind in OUTPUT_DIRS:
        directory = workspace / kind
        metadata_path = manifest_path(workspace, kind)
        try:
            manifest = json.loads(metadata_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            issues.append(ValidationIssue("output", f"{kind}: unreadable manifest: {error}"))
            continue
        shape_issues = _manifest_shape_issues(manifest, kind)
        issues.extend(ValidationIssue("output", message) for message in shape_issues)
        if shape_issues:
            continue
        manifests[kind] = manifest
        for field, expected in plan.manifest_base().items():
            if manifest.get(field) != expected:
                issues.append(
                    ValidationIssue("output", f"{kind}: manifest {field} mismatch")
                )
        listed = manifest.get("files", {})
        if kind == "rtl":
            filelist = filelist_path(workspace)
            if not filelist.is_file() or _file_hash(filelist) != manifest.get("filelist_sha256"):
                issues.append(ValidationIssue("output", f"{FILELIST_NAME} is missing or modified"))
        missing = required[kind] - set(listed)
        for name in sorted(missing):
            issues.append(ValidationIssue("output", f"{kind}: missing expected file {name}"))
        for name, expected_hash in sorted(listed.items()):
            path = directory / name
            if not path.is_file():
                issues.append(ValidationIssue("output", f"{kind}: manifest lists missing file {name}"))
            elif _file_hash(path) != expected_hash:
                issues.append(ValidationIssue("output", f"{kind}: hash mismatch for {name}"))

    if set(manifests) == set(OUTPUT_DIRS):
        rtl_manifest, tb_manifest = manifests["rtl"], manifests["tb"]
        for field in (
            "generation_key",
            "config_hash",
            "generator_fingerprint",
            "formatter",
            "options",
            "design",
        ):
            if rtl_manifest.get(field) != tb_manifest.get(field):
                issues.append(ValidationIssue("output", f"RTL/TB manifest {field} mismatch"))

    top = workspace / "rtl" / "src" / names.file("pipe_lane_mapper.sv")
    testbench = workspace / "tb" / names.file("tb_pipe_lane_mapper.sv")
    if top.is_file():
        text = top.read_text(encoding="utf-8")
        for expected, pattern in (
            (f"module {names.identifier('pipe_lane_mapper')} #(",
             rf"\bmodule\s+{re.escape(names.identifier('pipe_lane_mapper'))}\s*#\s*\("),
            (f"localparam int NL = {plan.lane_count}",
             rf"\blocalparam\s+int\s+NL\s*=\s*{plan.lane_count}\s*(?=[,)])"),
            (f"localparam int NC = {plan.num_ctrl}",
             rf"\blocalparam\s+int\s+NC\s*=\s*{plan.num_ctrl}\s*(?=[,)])"),
        ):
            if not re.search(pattern, text):
                issues.append(ValidationIssue("output", f"top-level port/width check failed: {expected}"))
    if testbench.is_file() and f"module {names.identifier('tb_pipe_lane_mapper')};" not in testbench.read_text(encoding="utf-8"):
        issues.append(ValidationIssue("output", "testbench module declaration is missing"))

    flist = filelist_path(workspace)
    if flist.is_file():
        entries = {
            line.strip()
            for line in flist.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.lstrip().startswith(("//", "+"))
        }
        for name in sorted(entries):
            if not (flist.parent / name).is_file():
                issues.append(ValidationIssue("output", f"flist.f references missing file {name}"))
        generated_sv = {
            path.resolve()
            for path in (workspace / "rtl").rglob("*.sv")
        }
        referenced = {(flist.parent / name).resolve() for name in entries}
        for name in sorted(generated_sv - referenced):
            issues.append(ValidationIssue("output", f"flist.f omits SystemVerilog file {name}"))
    for path in (workspace / "rtl").rglob("*"):
        if path.is_file() and path.suffix != ".sv":
            issues.append(ValidationIssue("output", f"non-RTL file in rtl/: {path.name}"))

    placeholder = re.compile(r"\{\{[^{}]+\}\}|@@[A-Za-z_][A-Za-z0-9_]*@@")
    for kind in OUTPUT_DIRS:
        for path in _output_files(workspace / kind):
            if path.suffix in (".sv", ".f", ".mk") or path.name == "makefile":
                match = placeholder.search(path.read_text(encoding="utf-8"))
                if match:
                    issues.append(
                        ValidationIssue(
                            "output",
                            f"{kind}/{path.relative_to(workspace / kind)} contains template token {match.group(0)}",
                        )
                    )
    if issues:
        raise ValidationError(issues)


def _read_manifests_with(workspace, path_fn):
    manifests = {}
    try:
        for kind in OUTPUT_DIRS:
            manifest = json.loads(
                path_fn(workspace, kind).read_text(encoding="utf-8")
            )
            if _manifest_shape_issues(manifest, kind):
                return {}
            manifests[kind] = manifest
    except (OSError, ValueError, TypeError):
        return {}
    return manifests


def read_manifests(workspace):
    """Return all output manifests (supporting legacy filelists/ reads), or {} if invalid."""
    workspace = Path(workspace)
    new_dir = workspace / MANIFEST_DIR
    if new_dir.exists() or new_dir.is_symlink():
        return _read_manifests_with(workspace, manifest_path)
    return _read_manifests_with(workspace, legacy_manifest_path)


def output_set_matches_plan(plan, workspace, *, verify_files=False):
    """Tell callers whether the installed RTL/TB/SDC set belongs to ``plan``.

    UI freshness checks only need the matched generation keys. Generation uses
    ``verify_files=True`` so a missing or edited output is repaired rather than
    incorrectly treated as a no-op.
    """
    manifests = read_manifests(workspace)
    if set(manifests) != set(OUTPUT_DIRS) or any(
        manifest.get("generation_key") != plan.generation_key
        for manifest in manifests.values()
    ):
        return False
    if verify_files:
        try:
            _self_check_output_set(plan, workspace)
        except (ValidationError, OSError, UnicodeError, ValueError):
            return False
    return True


def _remove_path(path):
    path = Path(path)
    if path.is_dir():
        shutil.rmtree(path)
    elif path.exists():
        path.unlink()


def _stage_output_set(workspace):
    """Create an empty staging directory inside the workspace.

    Inside rather than beside it, like the save path and the commit backups:
    the workspace's parent need not be writable.
    """
    workspace = Path(workspace)
    workspace.mkdir(parents=True, exist_ok=True)
    return Path(
        tempfile.mkdtemp(
            prefix=".plm-generate-",
            dir=workspace,
        )
    )


def _commit_output_set(staged, workspace):
    """Exclude other writers for the complete swap and any rollback."""
    with workspace_lock(workspace):
        _commit_locked_output_set(staged, workspace)


def _commit_locked_output_set(staged, workspace):
    """Install RTL, TB, SDC, docs, .plm manifests and flist.f together, removing legacy filelists/."""
    staged = Path(staged)
    workspace = Path(workspace)
    token = uuid.uuid4().hex
    backups = {}
    installed = []
    backup_names = INSTALL_ITEMS + (LEGACY_MANIFEST_DIR,)
    try:
        for name in backup_names:
            destination = workspace / name
            if destination.exists() or destination.is_symlink():
                backup = workspace / f".{name}-backup-{token}"
                os.replace(destination, backup)
                backups[name] = backup
        for name in INSTALL_ITEMS:
            source = staged / name
            if not source.exists():
                raise RuntimeError(f"staged output is missing {name}")
            destination = workspace / name
            os.replace(source, destination)
            installed.append(destination)
    except BaseException:
        for destination in reversed(installed):
            _remove_path(destination)
        for name, backup in backups.items():
            if backup.exists() or backup.is_symlink():
                os.replace(backup, workspace / name)
        raise
    else:
        for backup in backups.values():
            _remove_path(backup)


def _export_rtl_into(plan, out_dir, *, display_out=None, log=None):
    """Write the full RTL output for plan into out_dir (a <set>/rtl/
    directory): only common/*.sv and src/*.sv."""
    log = log or print
    options = plan.options
    names = GenerationNames.from_options(options)
    src = out_dir / "src"
    common_dst = out_dir / "common"
    # Wipe and recreate both -- otherwise a file that gets renamed or
    # removed from either plm.core's own common/ or this generator's own
    # output (e.g. onehot_mux.sv becoming pipe_lane_data_mux.sv, or --dpr
    # no longer producing its own pipe_lane_dpr_mux.sv) leaves a stale
    # copy sitting in <set>/rtl/ forever, since writing only ever adds
    # files.
    for d in (src, common_dst):
        if d.exists():
            shutil.rmtree(d)
        d.mkdir(parents=True, exist_ok=True)

    # Copy the hand-written common modules into <set>/rtl/common/, so each
    # config set is self-contained and flist.f can just reference the
    # sibling common/ directory. .sv files go through format_sv() too,
    # same as generated files -- otherwise their formatting only ever
    # reflects whoever hand-edited them last, same problem format_sv()
    # exists to solve for the generated files. Only these config-independent
    # modules opt into its bounded cache; generated text is still formatted
    # on each export.
    for f in COMMON_DIR.iterdir():
        if f.is_file():
            if f.suffix == ".sv":
                _write_text(
                    common_dst / names.file(f.name),
                    format_sv(
                        names.sv_source(f.read_text(encoding="utf-8")),
                        options.verible_path,
                        options.verible_flags,
                        cache=True,
                    ),
                )
            else:
                shutil.copy2(f, common_dst / f.name)

    shown_out = Path(display_out) if display_out is not None else out_dir
    log(f"RTL   : {shown_out}")
    files = {
        src / "pipe_lane_signal_pkg.sv": rtl.gen_pkg(plan, options.dpr),
        src / "pipe_lane_mode_dec.sv": rtl.gen_decoder(
            plan, options.dpr, options.default_mode
        ),
        src / "pipe_lane_sel_gen.sv": rtl.gen_sel_gen(
            plan, options.sel_mode, options.pclk_mode, options.dpr
        ),
        src / "pipe_lane_clk_router.sv": rtl.gen_clk_mux(
            plan, options.pclk_mode, options.dpr
        ),
        src / "pipe_lane_rst_mux.sv": rtl.gen_rst_mux(plan, options.dpr, options.pclk_mode),
        src / "pipe_lane_data_m2p.sv": rtl.gen_data_m2p(
            plan, options.pclk_mode, options.dpr
        ),
        src / "pipe_lane_data_p2m.sv": rtl.gen_data_p2m(
            plan, options.pclk_mode, options.dpr
        ),
        src / "pipe_lane_mapper.sv": rtl.gen_top(
            plan, options.pclk_mode, options.sel_mode, options.dpr
        ),
        src / "pipe_lane_mapper_connection.sv": rtl.gen_connection(
            plan, options.pclk_mode, options.dpr, sel_mode=options.sel_mode,
            bus_type=options.bus_type,
        ),
    }
    for p, c in files.items():
        p = p.with_name(names.file(p.name))
        c = format_sv(names.sv_source(c), options.verible_path, options.verible_flags)
        _write_text(p, c)
        log(f"  generated {shown_out / p.relative_to(out_dir)}")




def _export_tb_into(plan, out_rtl, *, display_tb=None, log=None):
    """Write the testbench for plan into out_rtl.parent / "tb" (out_rtl is
    the RTL output dir a set's resolve_set() gives back -- the testbench
    always lives alongside it, not inside it)."""
    log = log or print
    options = plan.options
    names = GenerationNames.from_options(options)
    tb_dir = out_rtl.parent / "tb"
    tb_dir.mkdir(parents=True, exist_ok=True)

    # Keep the shared simulator template aligned with the selected names.
    if TB_MAKEFILE.is_file():
        _write_text(tb_dir / "makefile", names.makefile(TB_MAKEFILE.read_text(encoding="utf-8")))

    shown_tb = Path(display_tb) if display_tb is not None else tb_dir
    log(f"TB    : {shown_tb}")
    tb_file = tb_dir / names.file("tb_pipe_lane_mapper.sv")
    _write_text(
        tb_file,
        format_sv(
            names.sv_source(tb.gen_tb(plan, options.pclk_mode, options.dpr, default_mode=options.default_mode)),
            options.verible_path,
            options.verible_flags,
        ),
    )
    log(f"  generated {shown_tb / tb_file.name}")

def export_all(plan, out_rtl, *, log=None):
    """Generate and install a checked RTL/TB/SDC set under the workspace lock."""
    with workspace_lock(Path(out_rtl).parent):
        return _export_all(plan, out_rtl, log=log)


def _export_all(plan, out_rtl, *, log=None):
    """Generate, self-check and atomically install one matched RTL/TB/SDC set.

    ``log`` receives each progress line (default: print). Callers running in
    a worker thread pass their own sink instead of redirecting sys.stdout,
    which is process-wide.
    """
    log = log or print
    if not isinstance(plan, GenerationPlan):
        raise TypeError("plan must be a GenerationPlan")
    options = plan.options

    workspace = Path(out_rtl).parent
    staged = _stage_output_set(workspace)
    try:
        _export_rtl_into(
            plan, staged / "rtl",
            display_out=workspace / "rtl", log=log,
        )
        _export_tb_into(
            plan, staged / "rtl",
            display_tb=workspace / "tb", log=log,
        )
        sdc_dir = staged / "sdc"
        sdc_dir.mkdir()
        log(f"SDC   : {workspace / 'sdc'}")
        for filename, content in sdc.generation_files(plan).items():
            _write_text(sdc_dir / filename, content)
            log(f"  generated {workspace / 'sdc' / filename}")
        (staged / MANIFEST_DIR).mkdir()
        _write_text(filelist_path(staged), GenerationNames.from_options(options).filelist(rtl.gen_filelist(plan)))
        log(f"FLIST : {filelist_path(workspace)}")
        docs = staged / "docs"
        # Project docs may contain hand-written material. Preserve it while
        # replacing only the diagrams owned by this generator's prior manifest.
        if (workspace / "docs").is_dir():
            shutil.copytree(workspace / "docs", docs, symlinks=True)
            previous = read_manifests(workspace).get("docs")
            if isinstance(previous, dict):
                for name in previous["files"]:
                    path = docs / name
                    if path.is_file() or path.is_symlink():
                        path.unlink()
        else:
            docs.mkdir()
        legacy_docs = workspace / "rtl/docs"
        if legacy_docs.is_dir() and not legacy_docs.is_symlink():
            for png in legacy_docs.glob("*.png"):
                if png.is_file() and not png.is_symlink() and not (docs / png.name).exists():
                    shutil.copy2(png, docs / png.name)
        for generator in (clock_diagram, rst_diagram):
            for filename, content in generator.generation_files(plan).items():
                if (docs / filename).is_symlink():
                    (docs / filename).unlink()
                _write_text(docs / filename, content)
                log(f"  generated {workspace / 'docs' / filename}")
        manifests = {kind: _write_manifest(plan, staged / kind, kind) for kind in OUTPUT_DIRS}
        _self_check_output_set(plan, staged)
        if not options.quiet:
            log("")
            log(plan.report())
        _commit_output_set(staged, workspace)
        return manifests
    finally:
        if staged.exists():
            shutil.rmtree(staged, ignore_errors=True)
