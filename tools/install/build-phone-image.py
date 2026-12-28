"""Assemble a new complete first-install image from explicit authenticated inputs.

Run as Linux build-host root. This never reads a phone, user home or login state.
The output descriptor is a release input for the APK, not download metadata.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time

import guest_bundle
import official_client_package as client
import phone_image as image

ROOT = Path(__file__).resolve().parents[2]
CLIENT_FINGERPRINT = "3BFA0E4AE8B8CC16A2D9BA684A3B4A566C4660E4"


def run(args, **kwargs):
    subprocess.run(list(map(str, args)), check=True, **kwargs)


REVIEWED_PINNED_CLIENT = {
    "version": "26.1209.41427",
    "sha256": "5ec94c33be766d11005ff7b7928a9a947c08acc72c47bb7fff08c73b79c39b9b",
    "bytes": 515044130,
    "filename": "chatgpt_26.1209.41427_arm64.deb",
    "asarSha256": "50311be07a8acb64d398f860854641871a9581c2ecfd03d8c0ac63d3b87b2650",
}


def pinned_client(upstream, output):
    """Authenticate a reviewed package version removed from the live index.

    The repository key is still obtained from the signed repository package;
    package bytes are bound to an independently reviewed SHA-256, and the ASAR
    inside must match its reviewed fingerprint before any install runs.
    """
    import importlib.util
    import tempfile
    # Verify the official signing key against the signed repository metadata.
    if not (upstream / "repository-key.gpg").is_file() or not (upstream / "InRelease").is_file():
        raise ValueError("Official repository key and InRelease are required")
    verified = subprocess.check_output([
        "gpgv", "--status-fd", "1", "--keyring", str(upstream / "repository-key.gpg"),
        str(upstream / "InRelease")], text=True)
    if f"[GNUPG:] VALIDSIG {CLIENT_FINGERPRINT} " not in verified:
        raise ValueError("Unexpected official repository signer")
    source = upstream / REVIEWED_PINNED_CLIENT["filename"]
    if (image.digest(source) != REVIEWED_PINNED_CLIENT["sha256"]
            or source.stat().st_size != REVIEWED_PINNED_CLIENT["bytes"]):
        raise ValueError("Pinned official client package digest differs")
    # Extract app.asar from the deb's data archive to verify its ASAR fingerprint.
    with tempfile.TemporaryDirectory(prefix="codex-client-check-") as temporary:
        check = Path(temporary)
        subprocess.run(["dpkg-deb", "--extract", str(source), str(check)], check=True)
        asar = check / "usr/lib/chatgpt/resources/app.asar"
        if image.digest(asar) != REVIEWED_PINNED_CLIENT["asarSha256"]:
            raise ValueError("Pinned official client ASAR is not the reviewed revision")
        # Also confirm the adapter accepts this exact ASAR before building the image.
        run([sys.executable, "-B", ROOT / "tools/runtime/install-workspace-provider.py",
             "--asar", asar, "--state", check / "adapter", "--check"])
    descriptor = client.descriptor({
        "format": client.FORMAT, "sourceUrl": client.SOURCE_URL,
        "sourceDocument": client.SOURCE_DOCUMENT, "package": "chatgpt", "architecture": "arm64",
        "version": REVIEWED_PINNED_CLIENT["version"], "sha256": REVIEWED_PINNED_CLIENT["sha256"],
        "bytes": REVIEWED_PINNED_CLIENT["bytes"],
        "maxTarBytes": 3 * 1024 ** 3, "maxMembers": 100000})
    with source.open("rb") as stream:
        inspected = client.inspect(stream, descriptor)
    (output / "official-client-inspection.json").write_bytes(image.canonical(inspected))
    for name in ("InRelease", "repository-key.gpg"):
        shutil.copy2(upstream / name, output / name)
    return source, descriptor


def authenticated_client(upstream, output, expected_version=None):
    """The pinned official signing identity authenticates index and package bytes."""
    verified = subprocess.check_output([
        "gpgv", "--status-fd", "1", "--keyring", str(upstream / "repository-key.gpg"),
        str(upstream / "InRelease")], text=True)
    if f"[GNUPG:] VALIDSIG {CLIENT_FINGERPRINT} " not in verified:
        raise ValueError("Unexpected official repository signer")
    index = (upstream / "Packages.arm64").read_bytes()
    binding = f" {hashlib.sha256(index).hexdigest()} {len(index):16d} main/binary-arm64/Packages"
    # Whitespace is representational; the signed SHA-256 and length are exact.
    signed = (upstream / "InRelease").read_text().split("SHA256:\n", 1)[1].split("SHA512:", 1)[0]
    if not any(line.split() == binding.split() for line in signed.splitlines()):
        raise ValueError("Official ARM64 package index is not bound by the signature")
    records = [client.deb822(record) for record in index.split(b"\n\n") if record.strip()]
    records = [record for record in records if record.get("package") == "chatgpt" and record.get("architecture") == "arm64"]
    if expected_version:
        records = [record for record in records if record.get("version") == expected_version]
    if len(records) != 1:
        raise ValueError("Official package index is ambiguous")
    record = records[0]
    source = upstream / Path(record["filename"]).name
    descriptor = client.descriptor({"format": client.FORMAT, "sourceUrl": client.SOURCE_URL,
        "sourceDocument": client.SOURCE_DOCUMENT, "package": "chatgpt", "architecture": "arm64",
        "version": record["version"], "sha256": record["sha256"], "bytes": int(record["size"]),
        "maxTarBytes": 3 * 1024 ** 3, "maxMembers": 100000})
    with source.open("rb") as stream:
        inspected = client.inspect(stream, descriptor)
    (output / "official-client-inspection.json").write_bytes(image.canonical(inspected))
    for name in ("InRelease", "Packages.arm64", "repository-key.gpg"):
        shutil.copy2(upstream / name, output / name)
    return source, descriptor


def install_guest_sources(root):
    graphics = root / "usr/local/lib/codex/codex-graphics.sh"
    graphics.parent.mkdir(parents=True, exist_ok=True)
    graphics.write_bytes((ROOT / "runtime/guest/codex-graphics.sh").read_bytes().replace(b"\r\n", b"\n"))
    graphics.chmod(0o644)
    probe = root / "usr/local/lib/codex/codex-software-probe.py"
    probe.write_bytes((ROOT / "runtime/guest/codex-software-probe.py").read_bytes().replace(b"\r\n", b"\n"))
    probe.chmod(0o644)
    for source, (destination, mode) in guest_bundle.SOURCES.items():
        if not destination.startswith("payload/"):
            continue
        target = root / destination.removeprefix("payload/")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((ROOT / source).read_bytes().replace(b"\r\n", b"\n"))
        target.chmod(0o600 if target.name in ("initialize_keyring.py", "supervise_keyring.py") else mode)
    for name in ("install-workspace-provider.py", "codex-workspace-provider.cjs",
                 "workspace-node-check.cjs", "workspace-python-check.py", "workspace-render-check.py",
                 "codex_phone_profile.py", "install_phone_mcp.py", "codex_native_dialogs.py",
                 "codex-phone-dialogs.css"):
        target = root / "usr/local/lib/codex" / name
        target.write_bytes((ROOT / "tools/runtime" / name).read_bytes().replace(b"\r\n", b"\n"))
        target.chmod(0o644)
    pulse = root / "usr/local/share/codex/pulseaudio.pa"
    pulse.parent.mkdir(parents=True, exist_ok=True)
    pulse.write_bytes((ROOT / "config/pulseaudio/codex-pulse.pa").read_bytes().replace(b"\r\n", b"\n"))
    pulse.chmod(0o644)
    # Enable the reviewed workspace adapter without forcing a private bundle:
    # the client still resolves and installs its official ARM64 distribution,
    # while the adapter rewrites launch paths for this Android guest.
    provider = root / "usr/local/share/codex/workspace-runtime/provider.json"
    provider.parent.mkdir(parents=True, exist_ok=True)
    provider.write_bytes((b'{"schema":"codex.workspace-provider.v1",'
                         b'"source":"official-catalog","targetPlatform":"linux",'
                         b'"targetArch":"arm64"}\n'))
    provider.chmod(0o644)


def engine_inputs(args):
    """Verify a pinned GNU engine directory or package without rebuilding it."""
    state = json.loads(args.engine_state.read_text())
    engine = Path(state["build"])
    manifest = json.load((engine / "manifest.json").open("r", encoding="utf-8"))
    if state.get("packageSha256") != image.digest(engine / "manifest.json"):
        raise ValueError("GNU engine manifest differs from its pinned digest")
    for expected in manifest["files"]:
        name = image.path_name(expected.get("path") or expected["name"])
        if ("sha256" not in expected or (engine / name).is_symlink()
                or image.digest(engine / name) != expected["sha256"]
                or (engine / name).stat().st_size != expected["bytes"]):
            raise ValueError("GNU engine package changed: " + name)
    return state, engine


def assemble(args):
    if sys.platform != "linux" or os.geteuid() != 0:
        raise RuntimeError("Use build-host Linux root; no Android root is needed")
    if args.output.exists():
        raise FileExistsError("Output must be a new release directory")
    args.output.mkdir(mode=0o755)
    evidence = args.output / "evidence"
    evidence.mkdir()
    if image.digest(args.base) != args.base_sha256 or image.digest(args.gpu) != args.gpu_sha256:
        raise ValueError("Explicit base/GPU release input digest differs")
    if getattr(args, "pinned_reviewed_client", False):
        package_source, descriptor = pinned_client(args.official_input, evidence)
    else:
        package_source, descriptor = authenticated_client(args.official_input, evidence,
            getattr(args, "client_version", None))
    work = Path(tempfile.mkdtemp(prefix="codex-phone-image-", dir="/var/tmp"))
    root = work / "rootfs"
    root.mkdir()
    (evidence / "build-directory.txt").write_text(str(work) + "\n")
    run(["tar", "--extract", "--gzip", "--file", args.base, "--directory", root, "--numeric-owner"])
    run([sys.executable, "-B", ROOT / "tools/install/verify_rootfs.py", root],
        stdout=(evidence / "pristine-base-verification.json").open("w"))
    # Complete the package dependency closure on the disposable build host.
    # APT keeps signature validation enabled and saves every downloaded .deb.
    dns = root / "etc/resolv.conf"
    original_dns = dns.read_bytes()
    dns.write_bytes(Path("/etc/resolv.conf").read_bytes())
    source = root / "tmp/codex-official-client.deb"
    shutil.copyfile(package_source, source)
    env = dict(os.environ, DEBIAN_FRONTEND="noninteractive", LC_ALL="C.UTF-8")
    for name in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "all_proxy"):
        env.pop(name, None)
    apt = ["chroot", root, "/usr/bin/apt-get", "-o", "Acquire::ForceIPv4=true",
           "-o", "Acquire::AllowInsecureRepositories=false", "-o", "APT::Get::AllowUnauthenticated=false",
           "-o", "Binary::apt::APT::Keep-Downloaded-Packages=true"]
    with (evidence / "client-apt.log").open("w") as log:
        run([*apt, "update"], env=env, stdout=log, stderr=subprocess.STDOUT)
        run([*apt, "install", "-y", "--no-install-recommends", "/tmp/codex-official-client.deb"],
            env=env, stdout=log, stderr=subprocess.STDOUT)
    source.unlink()
    dns.write_bytes(original_dns)
    installed = subprocess.check_output(["dpkg-query", "--admindir=" + str(root / "var/lib/dpkg"),
        "-W", "-f=${binary:Package}\t${Version}\t${Architecture}\t${db:Status-Abbrev}\n"])
    (evidence / "complete-installed-packages.tsv").write_bytes(installed)
    extra = evidence / "additional-debs"
    extra.mkdir()
    for archive in (root / "var/cache/apt/archives").glob("*.deb"):
        shutil.copy2(archive, extra / archive.name)
        archive.unlink()
    shutil.copytree(root / "var/lib/apt/lists", evidence / "complete-apt-lists", symlinks=True)
    # Keep the official client unchanged. Its adapter is admitted at launch;
    # optional workspace distribution selection remains an explicit later input.
    with package_source.open("rb") as stream:
        inspected = client.inspect(stream, descriptor)
    for item in inspected["files"]:
        if item["kind"] == "file" and image.digest(root / item["path"]) != item["sha256"]:
            raise ValueError("Installed official client differs: " + item["path"])
    print("Official client installed and revalidated; waiting for the separate GNU engine package", flush=True)
    state, engine = engine_inputs(args)
    install_guest_sources(root)
    # Check the actual selected client before publishing an installable image.
    # Future versions are selected by metadata, but still need a compatible adapter.
    run([sys.executable, "-B", ROOT / "tools/runtime/install-workspace-provider.py",
         "--asar", root / "usr/lib/chatgpt/resources/app.asar", "--state", work / "adapter-check", "--check"])
    with tarfile.open(args.gpu, "r:gz") as archive:
        if any(not x.name.startswith("opt/codex-gpu/mesa-26.2.2-codex5") for x in archive.getmembers()):
            raise ValueError("GPU payload has an unexpected prefix")
        archive.extractall(root, filter="data")
    destination = root / "usr/local/libexec/codex"
    destination.mkdir(parents=True, exist_ok=True)
    for name, target in (("codex", "codex-native"), ("codex-code-mode-host", "codex-code-mode-host")):
        shutil.copy2(engine / name, destination / target)
        (destination / target).chmod(0o755)
    image.require_pristine_profile(root)
    immutable = image.inventory(root)
    assets = args.output / "assets/phone-runtime"
    assets.mkdir(parents=True)
    inventory = image.canonical(immutable)
    (assets / "inventory.json").write_bytes(inventory)
    archive = args.output / "codex-phone-rootfs.tar.gz"
    # Materialize hardlinked files in this separate image. This avoids requiring
    # Android link(2) and preserves guest symlinks without following host paths.
    with archive.open("xb") as output:
        tar = subprocess.Popen(["tar", "--sort=name", "--hard-dereference", "--numeric-owner",
            "--format=posix", "--pax-option=delete=atime,delete=ctime", "-C", root, "-cf", "-", "."], stdout=subprocess.PIPE)
        run(["gzip", "-n", "-6"], stdin=tar.stdout, stdout=output)
        tar.stdout.close()
        if tar.wait() != 0:
            raise RuntimeError("Phone image tar failed")
    spec = image.inspect_archive(archive, image.digest(archive))
    release = {"format": image.FORMAT, "archive": archive.name, "spec": spec,
        "inventorySha256": hashlib.sha256(inventory).hexdigest(), "inventoryBytes": len(inventory),
        "initializerSha256": image.digest(root / "usr/local/lib/codex/install/initialize_keyring.py"),
        "supervisorSha256": image.digest(root / "usr/local/lib/codex/install/supervise_keyring.py"),
        "baseSha256": args.base_sha256, "gpuSha256": args.gpu_sha256,
        "client": descriptor, "enginePackageSha256": state["packageSha256"],
        "accountIncluded": False, "keyringIncluded": False, "androidExecuted": False}
    (assets / "release.json").write_bytes(image.canonical(release))
    if getattr(args, "embed_archive", False):
        # Both outputs share a build filesystem. Keep one archive's disk blocks.
        os.link(archive, assets / archive.name)
    shutil.copy2(args.engine_state, evidence / "engine-build-state.json")
    (evidence / "source-files.json").write_bytes(image.canonical({
        str(p.relative_to(ROOT)): image.digest(p) for p in [Path(__file__), ROOT / "tools/install/phone_image.py",
        *[ROOT / source for source in guest_bundle.SOURCES]]}))
    print(json.dumps({"output": str(args.output), "image": spec, "androidExecuted": False}), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("base", "gpu", "engine-state", "official-input", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    for name in ("base-sha256", "gpu-sha256"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--wait-engine-seconds", type=int, default=0)
    parser.add_argument("--client-version", help="Version selected from the authenticated ARM64 repository index")
    parser.add_argument("--pinned-reviewed-client", action="store_true",
                        help="Use the pinned reviewed 26.1209.41427 package and its fixed SHA-256")
    parser.add_argument("--embed-archive", action="store_true", help="Include the archive in assets/ for a self-contained APK")
    assemble(parser.parse_args())
