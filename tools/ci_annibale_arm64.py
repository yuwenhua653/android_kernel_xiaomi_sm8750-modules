#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Pinned CI build of Annibale Image and source modules. No device access."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time
import zipfile

def digest(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()

def run(command, **kwargs):
    print("+", " ".join(map(str, command)), flush=True)
    subprocess.run(list(map(str, command)), check=True, **kwargs)

def transfer(command, **kwargs):
    """Retry interrupted Git transfers while retaining the exact commit pin."""
    for attempt in range(3):
        try:
            run(command, **kwargs)
            return
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            if attempt == 2:
                raise
            print(f"Retrying pinned Git transfer ({attempt + 2}/3)", flush=True)
            time.sleep(2 ** (attempt + 1))

def verify_oss_profile(kernel_out, report):
    modules = report["modules"]
    for name in ("miev", "ntsync", "mi_rmap_efficiency", "kshrink_slabd", "leds_aw21024",
                 "bootinfo", "hardwareinfo", "mi_thermal_interface", "cs_dsp", "mem_offline", "cpq"):
        if name not in modules:
            raise ValueError("missing OSS kernel module: " + name)
    mca_root = kernel_out / "drivers/power/supply/mca-oss"
    for name in ("mca_sysfs", "mca_log", "mca_platform_fg_ic_ops", "bq27z561", "sc8581",
                 "nuvolta_1652", "sc96281_comp", "mca_ut_test"):
        if name not in modules or not Path(modules[name]["path"]).is_relative_to(mca_root):
            raise ValueError("missing module from the full MCA source: " + name)

def toolchain(root, spec):
    # Gitiles tar.gz bytes are not our content identity. Fetch Git objects for
    # the exact reviewed commit and materialize only the required subtree.
    revision = spec["revision"]
    subdir = Path(spec["subdir"])
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("toolchain requires a full commit ID")
    if subdir.is_absolute() or ".." in subdir.parts:
        raise ValueError("toolchain subtree must be relative")
    checkout = root / spec["name"]
    checkout.mkdir()
    git = ["git", "-C", checkout]
    run([*git, "init", "--quiet"])
    run([*git, "config", "transfer.fsckObjects", "true"])
    run([*git, "remote", "add", "origin", spec["repo"]])
    run([*git, "sparse-checkout", "init", "--cone"])
    run([*git, "sparse-checkout", "set", spec["subdir"]])
    transfer([*git, "-c", "http.lowSpeedLimit=1024", "-c", "http.lowSpeedTime=120",
         "fetch", "--no-tags", "--depth=1", "--filter=blob:none", "origin", revision],
        timeout=1800)
    transfer([*git, "-c", "http.lowSpeedLimit=1024", "-c", "http.lowSpeedTime=120",
              "checkout", "--detach", revision], timeout=1800)
    observed = subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip()
    if observed != revision:
        raise ValueError("toolchain commit mismatch: " + spec["name"])
    destination = checkout / subdir
    if not destination.is_dir() or not destination.resolve().is_relative_to(checkout.resolve()):
        raise ValueError("missing/invalid toolchain subtree: " + spec["name"])
    tree = subprocess.check_output([*git, "rev-parse", f"HEAD:{spec['subdir']}"], text=True).strip()
    print("Verified Git toolchain", spec["name"], "commit", observed, "tree", tree, flush=True)
    return destination

def main():
    from check_annibale_oss_coverage import coverage

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=4, choices=range(1, 9))
    args = parser.parse_args()
    workspace = args.workspace.resolve()
    if len(os.fsencode(workspace)) > 32:
        parser.error("use a short physical build root (at most 32 bytes), e.g. /tmp/ak.XXXXXX; "
                     "long repeated WLAN include paths can exceed the shell argument limit")
    modules = Path(__file__).resolve().parents[1]
    pins = json.loads((modules / "configs/annibale-ci-pins.json").read_text())
    kernel = workspace / "sm8750"
    dt = workspace / "sm8750-devicetrees"
    for key, path in (("kernel", kernel), ("devicetrees", dt)):
        observed = subprocess.check_output(["git", "-C", str(path), "rev-parse", "HEAD"], text=True).strip()
        if observed != pins[key]["commit"]:
            raise ValueError("source pin mismatch: " + key)
    if modules != workspace / "sm8750-modules":
        raise ValueError("requires sibling sm8750, sm8750-modules and sm8750-devicetrees")
    # Run the production C lifecycle and rollback harnesses before compiling.
    tests = ("candidates", "diagnostics", "fan_review", "kgsl", "mi_perf_memory",
             "miscore", "mitee", "rss_monitor", "mi_power", "memory_info", "io_monitor",
             "dump_binder", "optional", "os4_sched", "aosp_sched", "variants", "optional_lifetime", "monitor_trial", "peripherals", "ipc", "restart_wifi", "avdd", "boot_stats",
             "sleepmon", "llcc", "observers", "board_gaps", "ipc_runtime",
             "observers_runtime", "of_tables", "isolated", "diagnostic_inventory",
             "aux_inventory", "trace_inventory", "trace_endpoints")
    run(["python3", "-B", "-m", "unittest", "-v",
         *(f"tools/tests/test_annibale_{name}.py" for name in tests)], cwd=modules)
    run(["python3", "-B", "-m", "unittest", "discover", "-s", "scripts/xiaomi/tests",
         "-p", "test_annibale_gpu_dump.py"], cwd=kernel)
    out = workspace / "out"
    out.mkdir(exist_ok=False)
    toolroot = workspace / "pinned-tools"
    toolroot.mkdir(exist_ok=False)
    paths = {key: toolchain(toolroot, spec) for key, spec in pins["toolchains"].items()}
    env = dict(os.environ)
    env.update(OUT_DIR=str(out / "kernel"),
               CLANG_BIN=str(paths["clang"] / "bin"),
               HOST_TOOLS_BIN=str(paths["build-tools"] / "bin"),
               BISON_PKGDATADIR=str(paths["bison-data"]),
               KERNEL_TOOLS_BIN=str(paths["kernel-tools"] / "bin"),
               JOBS=str(args.jobs))
    for name in ("KBUILD_MODPOST_WARN", "KBUILD_MODPOST_NOFINAL", "KBUILD_EXTRA_SYMBOLS",
                 "KBUILD_MIXED_TREE", "KBUILD_MODPOST_ALLOW_MISSING_NAMESPACE_IMPORTS"):
        if env.get(name):
            raise ValueError("qualification bypass is not permitted: " + name)
    provenance = {
        "schema_version": 1, "pins": pins,
        "kernel_profile": "oss-power",
        "modules_commit": subprocess.check_output(["git", "-C", str(modules), "rev-parse", "HEAD"], text=True).strip(),
        "module_source_dirty": bool(subprocess.check_output(["git", "-C", str(modules), "status", "--porcelain"], text=True).strip()),
        "status": "started", "flashable": False, "runtime_verified": False,
    }
    (out / "provenance.json").write_text(json.dumps(provenance, indent=2) + "\n")
    run(["bash", kernel / "scripts/xiaomi/compile-annibale-board.sh", "oss-power"], env=env)
    run(["python3", "-B", modules / "tools/build_annibale_modules.py",
         "--kernel", kernel, "--kernel-out", out / "kernel",
         "--clang-bin", paths["clang"] / "bin",
         "--kernel-tools-bin", paths["kernel-tools"] / "bin",
         "--output", out / "external", "--profile", "audio", "--experimental-sla",
         "--jobs", str(min(args.jobs, 2))], env=env)
    stages = list((out / "external").glob("modules-*"))
    if len(stages) != 1:
        raise ValueError("ambiguous module build stage")
    stage = stages[0]
    build = json.loads((stage / "build.json").read_text())
    if build["returncode"] != 0 or build["verification_status"] != "passed":
        raise ValueError("module qualification did not pass")
    report = json.loads((stage / "verification.json").read_text())
    verify_oss_profile(out / "kernel", report)
    # Build the reviewed trusted-environment source in a separate temporary
    # directory. Package only the resulting report, never the candidate ELF.
    from qualify_annibale_mitee import REVISION
    trusted = toolchain(toolroot, {
        "name": "mitee-probe", "revision": REVISION,
        "repo": "https://github.com/klarnet2009/dada-closed-modules.git",
        "subdir": "ported/mitee_dlkm",
    })
    probe_env = dict(env)
    probe_env["PATH"] = os.pathsep.join([env["KERNEL_TOOLS_BIN"], env["CLANG_BIN"], env["PATH"]])
    probe_report = out / "mitee-abi.json"
    run(["python3", "-B", modules / "tools/qualify_annibale_mitee.py",
         "--kernel", kernel, "--kernel-out", out / "kernel", "--source", trusted,
         "--pinned-pairs", "--report", probe_report, "--jobs", str(args.jobs)], env=probe_env)
    stock = json.loads((modules / "configs/annibale-os406-stock-module-names.json").read_text())
    from annibale_vendor_coverage import REFERENCE
    inventory = json.loads((modules / "configs" / REFERENCE).read_text())
    stock_coverage = coverage(stock, report, inventory)
    vendor = stock_coverage["vendor_normal"]
    print(f"Vendor gaps: {len(vendor['shared_missing'])} shared, "
          f"{len(vendor['hyperos4_only_missing'])} HyperOS 4 only, "
          f"{len(vendor['aosp_only_missing'])} AOSP reference only.", flush=True)
    coverage_path = out / "source-coverage.json"
    coverage_path.write_text(json.dumps(stock_coverage, indent=2) + "\n")
    if not stock_coverage["stock_unique_names"] or stock_coverage["invalid_source_files"]:
        raise ValueError("empty stock inventory or changed source ELF; see source-coverage.json")
    matched = len(stock_coverage["same_name_covered"])
    total = stock_coverage["stock_unique_names"]
    print(f"Stock module name matches: {matched}/{total} ({total - matched} missing)", flush=True)
    provenance.update(status="kernel_and_modules_verified",
                      kernel_module_count=report["kernel_module_count"],
                      external_module_count=report["external_module_count"],
                      stock_module_names=total, matching_stock_names=matched,
                      release=(out / "kernel/include/config/kernel.release").read_text().strip())
    (out / "provenance.json").write_text(json.dumps(provenance, indent=2) + "\n")
    destination = workspace / "artifacts"
    destination.mkdir(exist_ok=True)
    target = destination / "annibale-oss-ARM64-NOT-FLASHABLE.zip"
    selected = {out / "provenance.json": "provenance.json", coverage_path: "source-coverage.json"}
    selected[probe_report] = "mitee-abi.json"
    for rel in (".config", "Module.symvers", "modules.order", "modules.builtin",
                "modules.builtin.modinfo", "include/generated/autoconf.h",
                "include/config/kernel.release", "vmlinux", "arch/arm64/boot/Image"):
        selected[out / "kernel" / rel] = "kernel/" + rel
    for rel in (out / "kernel/modules.order").read_text().splitlines():
        module = (out / "kernel" / rel).with_suffix(".ko").resolve()
        if not module.is_relative_to((out / "kernel").resolve()):
            raise ValueError("module path escapes kernel output: " + rel)
        selected[module] = "kernel/" + module.relative_to((out / "kernel").resolve()).as_posix()
    for path in stage.rglob("*.ko"):
        selected[path] = "external/" + path.relative_to(stage).as_posix()
    for path in out.rglob("*.log"):
        selected[path] = "logs/" + path.relative_to(out).as_posix()
    for name in ("build.json", "verification.json", "Module.symvers", "modules.order"):
        selected[stage / name] = "external/" + name
    hashes = {}
    with zipfile.ZipFile(target, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=3) as archive:
        for path, name in sorted(selected.items(), key=lambda item: item[1]):
            if not path.is_file():
                raise ValueError("missing build artifact: " + str(path))
            hashes[name] = digest(path)
            archive.write(path, name)
        archive.writestr("SHA256SUMS.json", json.dumps(hashes, indent=2) + "\n")
        archive.writestr("NOT-FLASHABLE.txt",
            "Source qualification only. No boot/vendor_boot/DTBO/DLKM images are assembled.\n"
            "Do not install these source modules over retained-OEM HyperOS modules.\n")
    print("PASS:", target, "sha256", digest(target), flush=True)

if __name__ == "__main__":
    main()
