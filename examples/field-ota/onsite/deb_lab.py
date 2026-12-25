#!/usr/bin/env python3
"""Run the supplied ARM64 driver DEBs in a rootless, offline Ubuntu test root."""
import hashlib
import io
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

from stage_release import check_files, inputs, regular

PACKAGE = "puppeteer-driver"
LIB = "/lib/aarch64-linux-gnu"
TOOLS = {
    "bin": "sh bash tar cp uname hostname mkdir gzip rm ls mv cat touch chmod ln readlink",
    "usr/bin": "dpkg dpkg-deb dpkg-query dpkg-split diff",
    "usr/sbin": "depmod ldconfig start-stop-daemon",
}


def init_root(root):
    if root.is_symlink():
        raise ValueError("invalid sandbox root")
    if root.exists():
        regular(root / "var/lib/dpkg/status")
        return
    with tempfile.TemporaryDirectory(dir=root.parent, prefix=".sandbox-") as tmp:
        new = Path(tmp)
        for name in ("var/lib/dpkg/updates", "var/lib/dpkg/info", "var/lib/dpkg/parts",
                     "var/log", "etc/udev/rules.d", "etc/dpkg", "lib", "tmp", "root"):
            (new / name).mkdir(parents=True, exist_ok=True)
        for folder, names in TOOLS.items():
            (new / folder).mkdir(parents=True, exist_ok=True)
            for name in names.split():
                shutil.copy("/" + folder + "/" + name, new / folder / name)
        # libc is the only package dependency, mounted read-only below.
        status = subprocess.check_output(["/usr/bin/dpkg-query", "-s", "libc6"], timeout=10)
        (new / "var/lib/dpkg/status").write_bytes(status + b"\n")
        (new / "lib/ld-linux-aarch64.so.1").symlink_to("aarch64-linux-gnu/ld-linux-aarch64.so.1")
        (new / "etc/passwd").write_text("root:x:0:0:root:/root:/bin/sh\n")
        (new / "etc/group").write_text("root:x:0:\n")
        new.rename(root)


def sandbox(root, package, *args):
    # No host /run, /sys, device nodes, management tools or network.
    argv = ["/usr/bin/bwrap", "--unshare-all", "--die-with-parent", "--new-session",
            "--clearenv", "--setenv", "PATH", "/usr/sbin:/usr/bin:/bin",
            "--setenv", "HOME", "/root", "--setenv", "LC_ALL", "C",
            "--uid", "0", "--gid", "0", "--cap-drop", "ALL",
            "--bind", str(root), "/", "--proc", "/proc", "--dev", "/dev",
            "--ro-bind", LIB, LIB, "--ro-bind", str(package), "/input.deb",
            "--chdir", "/", "--", *args]
    proc = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=65)
    if proc.returncode:
        error = (proc.stderr or proc.stdout).decode(errors="replace").strip()
        raise ValueError(f"{args[0]} exited {proc.returncode}: {error[-300:]}")
    return proc.stdout


def package_hash(root, package, name):
    # The two reference packages contain a versioned shared object.
    tar = sandbox(root, package, "dpkg-deb", "--fsys-tarfile", "/input.deb")
    with tarfile.open(fileobj=io.BytesIO(tar)) as stream:
        member = stream.getmember("./usr/local/lib/" + name)
        if not member.isfile():
            raise ValueError("invalid driver library")
        return hashlib.sha256(stream.extractfile(member).read()).hexdigest()


def install(ctx):
    if platform.system() != "Linux" or platform.machine() != "aarch64" or os.geteuid() == 0:
        raise ValueError("use an unprivileged ARM64 Ubuntu account")
    _, rows, receipt = inputs(ctx)
    version = receipt["version"]
    if (ctx["action"] != "install_isolated" or ctx["context"].get("staged") != receipt
            or len(rows) != 1 or rows[0]["name"] != f"{PACKAGE}_V{version}.deb"):
        raise ValueError("expected one verified driver package")
    data = Path(ctx["runtime"]["data_dir"])
    root = data / "lab-root"
    dest = data / "releases" / version
    check_files(dest, rows)
    package = dest / rows[0]["name"]
    init_root(root)
    meta = sandbox(root, package, "dpkg-deb", "-f", "/input.deb", "Package", "Version", "Architecture")
    if set(meta.decode().splitlines()) != {"Package: " + PACKAGE, "Version: " + version, "Architecture: arm64"}:
        raise ValueError("driver package identity mismatch")
    library = "libpuppeteerDriver.so." + version
    digest = package_hash(root, package, library)
    sandbox(root, package, "dpkg", "--log=/var/log/dpkg.log", "-i", "/input.deb")
    query = sandbox(root, package, "dpkg-query", "-W", "-f=${Status} ${Version}", PACKAGE)
    installed = query.decode().strip()
    if installed != "install ok installed " + version:
        raise ValueError("dpkg did not confirm installation")
    actual = hashlib.sha256(regular(root / "usr/local/lib" / library).read_bytes()).hexdigest()
    if actual != digest:
        raise ValueError("installed library differs from package")
    return {"status": "SUCCESS", "progress": 100, "current_version": installed.split()[-1],
            "self_accept_result": {"passed": True, "method": "dpkg_query_and_library_hash"},
            "data": {"operation": "isolated_dpkg", "package": PACKAGE, "dpkg": installed,
                     "library": library, "sha256": actual}}


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--entry", default="")
    args = parser.parse_args()
    request = json.load(sys.stdin)
    try:
        if args.entry and request.get("entrypoint") != args.entry:
            raise ValueError("entrypoint mismatch: expected %s" % args.entry)
        result = install(request)
    except (OSError, ValueError, TypeError, KeyError, tarfile.TarError, subprocess.SubprocessError) as exc:
        result = {"status": "FAILED", "error_code": "FIELD_ENTRY_MISMATCH" if "entrypoint mismatch" in str(exc) else "FIELD_LAB_FAILED", "message": str(exc)[:300]}
    result.update(task_id=request["task_id"], operation_id=request["operation_id"],
                  protocol_version="2.0", timestamp=datetime.now(timezone.utc).isoformat(),
                  nonce=uuid.uuid4().hex)
    print(json.dumps(result))
