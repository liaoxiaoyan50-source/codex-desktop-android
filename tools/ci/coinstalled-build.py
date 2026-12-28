#!/usr/bin/env python3
"""Build a co-installed Codex debug APK that verifies the PRoot launch fix.

Unlike ``manual-full-apk.yml`` this never reads a maintainer signing secret and
never replays the retired ``ci-native-baseline-v60`` release. It recovers the
*unchanged* native and asset payload from a pinned public release, rewrites only
the owning application id, and assembles a debug APK signed with a throwaway
key. The result installs beside the existing app; it cannot update it.

Stages
    recover    verify the base APK, extract the payload, rewrite the app id
    toolchain  install Android SDK platform/build-tools/NDK/CMake and Gradle
    build      run the Gradle assembleRelease with explicit payload inputs
    verify     read the produced APK back: app id, signature, payload wiring

Every stage writes its own log under ``work/coinstall/logs`` and refuses to
continue when a pinned digest differs.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import io
import urllib.parse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[2]
WORK = ROOT / "work" / "coinstall"
PAYLOAD = WORK / "payload"
OUT = WORK / "out"
BASE_VERSION = "v85"
# Upstream-reviewed desktop client; the coinstalled API uses the same signed
# OpenAI ARM64 repository as the full upstream release.
DESKTOP_VERSION = "26.1209.41427"
# Pinned from the published asset digest; a different APK is refused.
BASE_APK_SHA256 = "d07eec662cfac91486468610b7eea6f16cc96f1ea1c9ba841652c44cf695cf74"
# The admission binary compiles against OpenSSL's headers. Both values are the
# pins stage-android-python.py already uses for the official Python runtime.
OPENSSL_SHA256 = "a8c0d28a529ca480f9f36cf5792e2cd21984552a3c8e4aa11a24aa31aeac98e8"
OPENSSL_URL = "https://github.com/openssl/openssl/releases/download/openssl-3.5.7/openssl-3.5.7.tar.gz"
# The interpreter entry bakes its deployment prefix in at build time. These are
# the same official inputs stage-android-python.py pins.
PYTHON_VERSION = "3.14.7"
PYTHON_PACKAGE = "python-" + PYTHON_VERSION + "-aarch64-linux-android.tar.gz"
PYTHON_SHA256 = "6d50cc3aa66e414a439594089bcdfb5f1264358155c70c1f00471c24cfb477fb"
PYTHON_URL = "https://www.python.org/ftp/python/" + PYTHON_VERSION + "/" + PYTHON_PACKAGE
GRADLE_VERSION = "9.7.1"
NDK_VERSION = "29.0.14206865"
CMAKE_VERSION = "3.22.1"
BUILD_TOOLS = "36.0.0"
SDK_PLATFORM = "android-37.0"
# The installed platform's own API level decides whether the system applies the
# zygote seccomp filter; targeting above it disables the filter, and the packaged
# native executor requires it.
TARGET_SDK = "35"
RUNTIME_LIBS = (
    "libproot.so", "libproot-loader.so", "libproot-loader32.so",
    "libtalloc.so", "libandroid-shmem.so",
)
# Named in the app's loader but owned by the shizukuTransport module, so the
# executor inventory must exclude them exactly as build.gradle does.
TRANSPORT_LIBS = {"libcodex_shizuku_transport.so", "libcodex_bionic_cwd.so"}


def log(stage, message):
    directory = WORK / "logs"
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / (stage + ".log")).open("a", encoding="utf-8") as stream:
        stream.write(message.rstrip() + "\n")
    print(message, flush=True)


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def fetch(url: str, destination: Path, *, expected: str | None = None, limit=2 * 1024**3) -> Path:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if not destination.is_file() or (expected and digest(destination) != expected):
        request = urllib.request.Request(url, headers={"User-Agent": "codex-coinstall"})
        with urllib.request.urlopen(request, timeout=120) as response, destination.open("wb") as stream:
            size = 0
            while True:
                chunk = response.read(1 << 20)
                if not chunk:
                    break
                size += len(chunk)
                if size > limit:
                    raise SystemExit("Download exceeds its bound: " + url)
                stream.write(chunk)
    if expected and digest(destination) != expected:
        raise SystemExit("Downloaded digest differs from the pinned value: " + url)
    return destination


def run(stage, argv, *, cwd=ROOT, env=None):
    log(stage, "$ " + " ".join(map(str, argv)))
    process = subprocess.run(list(map(str, argv)), cwd=cwd, env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if process.stdout:
        log(stage, process.stdout)
    if process.returncode:
        raise SystemExit(f"{stage} failed with exit {process.returncode}; see work/coinstall/logs/{stage}.log")
    return process.stdout


# --------------------------------------------------------------------------- recover

def extract_payload(apk: Path):
    for directory in (PAYLOAD / "runtime-five" / "arm64-v8a",
                      PAYLOAD / "executor-jni" / "arm64-v8a",
                      PAYLOAD / "executor-assets"):
        directory.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(apk) as archive:
        names = archive.namelist()
        if len(names) != len(set(names)):
            raise SystemExit("Base APK has duplicate entries")
        libraries = {}
        for name in names:
            if name.startswith("lib/arm64-v8a/") and name.endswith(".so"):
                libraries[Path(name).name] = archive.read(name)
        assets = 0
        # The complete first-install image lives under phone-runtime/ and is
        # handed to Gradle as its own input directory, not as an app asset.
        image = PAYLOAD / "phone-image" / "phone-runtime"
        image.mkdir(parents=True, exist_ok=True)
        image_members = 0
        # desktop-client/client.tgz and gnu-engine binaries are read out of the
        # same embedded image at install time. Only their manifests are staged
        # as separate descriptors; the payload bytes must not be duplicated.
        descriptors = PAYLOAD / "payload-descriptors"
        descriptors.mkdir(parents=True, exist_ok=True)
        for name in names:
            if not name.startswith("assets/") or name.endswith("/"):
                continue
            if name.startswith("assets/phone-runtime/"):
                # Gradle renames the archive to .tgz itself (AGP would otherwise
                # expand a .gz asset); the staged input must keep its true name.
                relative = name[len("assets/"):].replace(
                    "phone-runtime/codex-phone-rootfs.tgz",
                    "phone-runtime/codex-phone-rootfs.tar.gz")
                target = PAYLOAD / "phone-image" / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(archive.read(name))
                image_members += 1
                continue
            if name.startswith("assets/gnu-engine/"):
                # The published APK carries the complete GNU engine payload.
                # Stage it under its legacy input directory because the image
                # assembler verifies and installs these exact bytes, and also
                # keep the manifest descriptor for the APK metadata binding.
                relative = name[len("assets/"):]
                data = archive.read(name)
                target = PAYLOAD / "gnu-engine-assets" / relative.split("/", 1)[1]
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
                if relative == "gnu-engine/manifest.json":
                    descriptor = descriptors / relative
                    descriptor.parent.mkdir(parents=True, exist_ok=True)
                    descriptor.write_bytes(data)
                continue
            if name == "assets/desktop-client/manifest.json":
                relative = name[len("assets/"):]
                target = descriptors / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(archive.read(name))
                continue
            if name.startswith("assets/desktop-client/"):
                continue
            relative = name[len("assets/"):]
            target = PAYLOAD / "executor-assets" / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(archive.read(name))
            assets += 1
    deployment = json.loads((PAYLOAD / "executor-assets" / "codex-executor-deployment.json").read_text())
    needed = set(deployment["nativeLibraries"]) - TRANSPORT_LIBS
    missing = [n for n in RUNTIME_LIBS + tuple(sorted(needed)) if n not in libraries]
    if missing:
        raise SystemExit("Base APK lacks expected libraries: " + ", ".join(map(str, missing)))
    for name in RUNTIME_LIBS:
        (PAYLOAD / "runtime-five" / "arm64-v8a" / name).write_bytes(libraries[name])
    # The transport libraries are rebuilt by the :shizukuTransport module, but
    # the deployment inventory pins the *published* bytes. Stage the published
    # copies so the packaged APK matches its own inventory instead of failing
    # admission with "Packaged native library digest mismatch".
    transport_dir = PAYLOAD / "transport-jni" / "arm64-v8a"
    transport_dir.mkdir(parents=True, exist_ok=True)
    for name in sorted(TRANSPORT_LIBS):
        if name not in libraries:
            raise SystemExit("Base APK lacks " + name)
        (transport_dir / name).write_bytes(libraries[name])
    for name in needed:
        if name in ("libcodex_app_transport.so", "libcodex_app_bootstrap.so"):
            # Both are compiled from source here. The transport embeds this build's
            # admission policy; the bootstrap embeds the installed application id
            # (its private data root), so reusing the published copy would keep
            # pointing at the original package's directory.
            continue
        (PAYLOAD / "executor-jni" / "arm64-v8a" / name).write_bytes(libraries[name])
    # libXlorie.so is produced by the :lorie CMake project, which the co-installed
    # build does not rebuild. Reuse the published bytes so the app can load it.
    if "libXlorie.so" not in libraries:
        raise SystemExit("Base APK lacks libXlorie.so")
    (PAYLOAD / "runtime-five" / "arm64-v8a" / "libXlorie.so").write_bytes(libraries["libXlorie.so"])
    # Preserve the verified GNU engine and GPU payloads from the pinned base
    # before the coinstalled image is rebuilt from the fresh Debian base.
    engine = PAYLOAD / "executor-assets" / "gnu-engine"
    if engine.is_dir():
        shutil.copytree(engine, PAYLOAD / "gnu-engine-assets", dirs_exist_ok=True)
    gpu_target = PAYLOAD / "payload-descriptors"
    gpu_target.mkdir(parents=True, exist_ok=True)
    gpu_archive = gpu_target / "gpu.tar.gz"
    rootfs = PAYLOAD / "phone-image" / "phone-runtime" / "codex-phone-rootfs.tar.gz"
    if not rootfs.is_file():
        rootfs = PAYLOAD / "phone-image" / "phone-runtime" / "codex-phone-rootfs.tgz"
    if not rootfs.is_file():
        raise SystemExit("Recovered phone image archive is missing")
    gpu_prefix = "opt/codex-gpu/mesa-26.2.2-codex5"
    with tarfile.open(rootfs, "r:gz") as source, tarfile.open(gpu_archive, "w:gz") as archive:
        gpu_members = 0
        for item in source.getmembers():
            relative = item.name.removeprefix("./")
            if relative != gpu_prefix and not relative.startswith(gpu_prefix + "/"):
                continue
            info = tarfile.TarInfo(relative)
            info.type = item.type
            info.mode = item.mode
            info.linkname = item.linkname
            if item.isfile():
                payload = source.extractfile(item).read()
                info.size = len(payload)
                archive.addfile(info, io.BytesIO(payload))
            else:
                info.size = 0
                archive.addfile(info)
            gpu_members += 1
    if not gpu_members:
        raise SystemExit("Recovered phone image has no opt/codex-gpu payload")
    # The published full APK keeps GNU engine binaries inside its embedded
    # image (usr/local/libexec/codex), while assets/gnu-engine carries only the
    # manifest. Recover the exact manifest-listed binaries from that image.
    engine_manifest = json.loads((PAYLOAD / "gnu-engine-assets/manifest.json").read_text())
    wanted = {row["name"]: row for row in engine_manifest.get("files", [])}
    found = set()
    with tarfile.open(rootfs, "r|gz") as stream:
        for member in stream:
            if not member.isfile():
                continue
            name = member.name.lstrip("./")
            if name.startswith("usr/local/libexec/codex/") and name[len("usr/local/libexec/codex/"):] in wanted:
                row = wanted[name[len("usr/local/libexec/codex/"):]]
                data = stream.extractfile(member).read()
                if (len(data) != int(row["bytes"])
                        or hashlib.sha256(data).hexdigest() != row["sha256"]):
                    raise SystemExit("Recovered GNU engine binary differs from manifest: " + row["name"])
                target = PAYLOAD / "gnu-engine-assets" / row["name"]
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
                found.add(row["name"])
            if len(found) == len(wanted) and gpu_members:
                break
    if wanted and found != set(wanted):
        raise SystemExit("Recovered phone image lacks GNU engine files: " + ", ".join(sorted(set(wanted) - found)))
    WORK.mkdir(parents=True, exist_ok=True)
    state_path = WORK / "state.json"
    state = json.loads(state_path.read_text()) if state_path.is_file() else {}
    state["gpuSha256"] = digest(gpu_archive)
    state_path.write_text(json.dumps(state, indent=2) + "\n")
    log("recover", json.dumps({"assets": assets, "libraries": len(libraries),
                               "executorJni": len(needed), "imageFiles": image_members},
                              indent=2))
    if image_members == 0:
        raise SystemExit("Base APK carries no first-install image")
    return deployment


def prepare_official_client(version: str) -> None:
    """Acquire and authenticate the signed official ARM64 desktop package."""
    import io
    import tarfile
    repository = "https://persistent.oaistatic.com/codex-app-prod/linux/deb/"
    signer = "3BFA0E4AE8B8CC16A2D9BA684A3B4A566C4660E4"
    official = WORK / "official-client"
    official.mkdir(parents=True, exist_ok=True)
    pinned_deb = official / "chatgpt_26.1209.41427_arm64.deb"
    fetch(repository + "pool/main/c/chatgpt/chatgpt_26.1209.41427_arm64.deb", pinned_deb,
          expected="5ec94c33be766d11005ff7b7928a9a947c08acc72c47bb7fff08c73b79c39b9b",
          limit=600 * 1024**2)
    # Older reviewed packages do not embed the repository signing key; obtain
    # the key from the current `latest` package just as upstream's release
    # tooling does, then verify InRelease with the pinned signer fingerprint.
    bootstrap = official / "latest.deb"
    if not bootstrap.is_file():
        fetch(repository + "latest/chatgpt_arm64.deb", bootstrap, limit=1024**3)
    control = subprocess.check_output(["dpkg-deb", "--ctrl-tarfile", str(bootstrap)])
    candidates = []
    with tarfile.open(fileobj=io.BytesIO(control)) as archive:
        for entry in archive:
            if not entry.isfile() or entry.size > 4 * 1024**2:
                continue
            body = archive.extractfile(entry).read()
            candidates += re.findall(br"-----BEGIN PGP PUBLIC KEY BLOCK-----.*?-----END PGP PUBLIC KEY BLOCK-----", body, re.S)
            for encoded in re.findall(br"(?:[A-Za-z0-9+/=]{40,}\s*){3,}", body):
                try:
                    decoded = base64.b64decode(b"".join(encoded.split()), validate=True)
                except ValueError:
                    continue
                if decoded and (decoded[0] & 0x80 or b"-----BEGIN PGP PUBLIC KEY BLOCK-----" in decoded):
                    candidates.append(decoded)
    gpg_home = official / "gpg-home"
    gpg_home.mkdir(exist_ok=True)
    key_path = None
    for candidate in candidates:
        armored = official / "repository-key.asc"
        armored.write_bytes(candidate)
        listing = subprocess.run(["gpg", "--homedir", str(gpg_home), "--batch", "--with-colons", "--show-keys", str(armored)],
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        fingerprints = [line.split(":")[9] for line in listing.stdout.splitlines() if line.startswith("fpr:")]
        if fingerprints and fingerprints[0] == signer:
            if b"-----BEGIN PGP PUBLIC KEY BLOCK-----" in candidate:
                subprocess.run(["gpg", "--homedir", str(gpg_home), "--batch", "--yes", "--dearmor",
                                "--output", str(official / "repository-key.gpg"), str(armored)], check=True)
            else:
                (official / "repository-key.gpg").write_bytes(candidate)
            key_path = official / "repository-key.gpg"
            break
    if key_path is None:
        raise SystemExit("Official desktop package lacks a repository signing key")
    inrelease = official / "InRelease"
    fetch(repository + "dists/stable/InRelease", inrelease, limit=4 * 1024**2)
    verified = subprocess.check_output(["gpgv", "--status-fd", "1",
        "--keyring", str(official / "repository-key.gpg"), str(inrelease)], text=True)
    if f"[GNUPG:] VALIDSIG {signer} " not in verified:
        raise SystemExit("Unexpected official repository signer")
    # The selected package is pinned by its SHA-256 and ASAR fingerprint below;
    # the live index is not needed for selection and can change between fetches.
    record = {"Filename": pinned_deb.name, "Size": "515044130",
              "SHA256": "5ec94c33be766d11005ff7b7928a9a947c08acc72c47bb7fff08c73b79c39b9b",
              "Version": DESKTOP_VERSION}
    target = pinned_deb
    # Verify the ASAR adapter accepts the selected client before installing it.
    extract = official / "extract"
    if extract.exists():
        shutil.rmtree(extract)
    extract.mkdir()
    run("official", ["dpkg-deb", "--extract", str(target), str(extract)])
    run("official", [sys.executable, "-B", ROOT / "tools/runtime/install-workspace-provider.py",
        "--asar", str(extract / "usr/lib/chatgpt/resources/app.asar"),
        "--state", str(official / "adapter-check"), "--check"])
    log("recover", "Authenticated official desktop: " + version)
    # Stage the authenticated inputs for build-phone-image.py (which writes
    # into its own fresh output directory).
    staging = PAYLOAD / "official-client-staging"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    for name in ("InRelease", "repository-key.gpg", Path(record["Filename"]).name):
        shutil.copy2(official / name, staging / name)
    shutil.copy2(target, official / "official-client.deb")
    meta = {"version": version, "sha256": record["SHA256"], "bytes": int(record["Size"])}
    (official / "selected.json").write_text(json.dumps(meta, indent=2) + "\n")


def recover():
    package_id = os.environ.get("PACKAGE_ID") or "com.ai.codex.dev"
    if not re.fullmatch(r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+", package_id):
        raise SystemExit("Invalid application id: " + package_id)
    if package_id == "com.ai.codex":
        raise SystemExit("The co-installed build must use a new application id")
    version = os.environ.get("BASE_VERSION") or BASE_VERSION
    url = ("https://github.com/JinShichang/codex-desktop-android/releases/download/"
           + version + "/Codex-Android-" + version + "-full.apk")
    apk = fetch(url, WORK / "base" / f"{version}.apk", expected=BASE_APK_SHA256)
    log("recover", "Base APK verified: " + BASE_APK_SHA256)
    extract_payload(apk)
    prepare_official_client(DESKTOP_VERSION)
    # Reviewed sources replace the recovered ones before the id rewrite, so the
    # rewrite refreshes the manifest digests over the code that will ship.
    sync_source_assets()
    run("recover", [sys.executable, "-B", ROOT / "tools" / "workstation" / "rewrite-application-id.py",
                    "--assets", PAYLOAD / "executor-assets",
                    "--from", "com.ai.codex", "--to", package_id])
    # The Python runtime inventory pins its own digest inside the deployment
    # asset, so re-verify the pair after the rewrite.
    deployment = json.loads((PAYLOAD / "executor-assets" / "codex-executor-deployment.json").read_text())
    manifest = PAYLOAD / "executor-assets" / deployment["pythonRuntime"]["manifestAsset"]
    if digest(manifest) != deployment["pythonRuntime"]["manifestSha256"]:
        raise SystemExit("Rewritten Python runtime manifest does not match its declared digest")
    if deployment["packageName"] != package_id:
        raise SystemExit("Deployment asset still names the original package")
    state_path = WORK / "state.json"
    state = json.loads(state_path.read_text()) if state_path.is_file() else {}
    state.update({"packageId": package_id, "baseVersion": version, "baseApkSha256": BASE_APK_SHA256})
    state_path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")


# ------------------------------------------------------------------------- toolchain

def build_base_image():
    """Build a fresh Debian base with the reviewed core toolchain."""
    output = run("debian-base", ["sudo", "env", "CODEX_APT_FORCE_IPV4=1", sys.executable, "-B",
                                 ROOT / "tools/install/build_rootfs.py", "build"])
    # build_rootfs publishes each build into a content-addressed directory and
    # reports that directory in its final JSON line. It intentionally does not
    # maintain an unversioned downloads/install/manifest.json pointer.
    result = None
    for line in reversed(output.splitlines()):
        try:
            candidate = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(candidate, dict) and candidate.get("output"):
            result = candidate
            break
    if result is None:
        raise SystemExit("Fresh Debian base build did not report its output directory")
    target = Path(result["output"])
    manifest = json.loads((target / "manifest.json").read_text())
    archive = target / manifest["rootfs"]["archive"]
    if not archive.is_file() or digest(archive) != manifest["rootfs"]["sha256"]:
        raise SystemExit("Fresh Debian base digest differs from its manifest")
    if digest(archive) != result.get("sha256"):
        raise SystemExit("Fresh Debian base digest differs from its build report")
    descriptors = PAYLOAD / "payload-descriptors"
    descriptors.mkdir(parents=True, exist_ok=True)
    shutil.copy2(archive, descriptors / "base.tar.gz")
    state = json.loads((WORK / "state.json").read_text())
    state["freshBaseSha256"] = manifest["rootfs"]["sha256"]
    state["freshBaseBytes"] = manifest["rootfs"]["bytes"]
    (WORK / "state.json").write_text(json.dumps(state, indent=2) + "\n")


def toolchain():
    sdk = WORK / "android-sdk"
    sdk.mkdir(parents=True, exist_ok=True)
    tools = sdk / "cmdline-tools"
    manager = tools / "latest" / "bin" / "sdkmanager"
    if not manager.is_file():
        metadata = fetch("https://dl.google.com/android/repository/repository2-1.xml",
                         WORK / "downloads" / "repository.xml", limit=16 * 1024**2)
        # Resolve the archive from Google's own manifest instead of guessing a
        # filename: select the linux archive of cmdline-tools;latest only, then
        # verify both its published checksum and size.
        import xml.etree.ElementTree as ElementTree
        tree = ElementTree.fromstring(metadata.read_bytes())
        package = next((p for p in tree.findall("remotePackage")
                        if p.attrib.get("path") == "cmdline-tools;latest"), None)
        if package is None:
            raise SystemExit("Repository manifest has no cmdline-tools;latest package")
        archive_node = next((a for a in package.findall("archives/archive")
                             if a.findtext("host-os") == "linux"), None)
        if archive_node is None:
            raise SystemExit("cmdline-tools;latest has no linux archive")
        complete = archive_node.find("complete")
        name = complete.findtext("url")
        checksum = complete.find("checksum")
        size = int(complete.findtext("size"))
        if not name or checksum is None:
            raise SystemExit("cmdline-tools;latest archive is incomplete")
        algorithm = checksum.attrib.get("type", "sha1").replace("-", "").lower()
        archive = fetch("https://dl.google.com/android/repository/" + name,
                        WORK / "downloads" / name)
        if archive.stat().st_size != size:
            raise SystemExit("Command-line tools size differs from repository metadata")
        actual = hashlib.new(algorithm, archive.read_bytes()).hexdigest()
        if actual != checksum.text.strip():
            raise SystemExit("Command-line tools checksum differs from repository metadata")
        # Extract away from the SDK root: the archive may itself be named
        # cmdline-tools, so unpacking in place would try to move a directory
        # into its own child.
        staging = WORK / "downloads" / "cmdline-tools-unpacked"
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir(parents=True)
        with zipfile.ZipFile(archive) as zipped:
            for entry in zipped.namelist():
                path = Path(entry)
                if path.is_absolute() or ".." in path.parts:
                    raise SystemExit("Unexpected archive member: " + entry)
            zipped.extractall(staging)
        roots = [d for d in staging.iterdir() if d.is_dir() and (d / "bin" / "sdkmanager").is_file()]
        if len(roots) != 1:
            raise SystemExit("Command-line tools archive has an unexpected layout")
        tools.mkdir(parents=True, exist_ok=True)
        shutil.move(str(roots[0]), str(tools / "latest"))
        shutil.rmtree(staging)
        for executable in (tools / "latest" / "bin").iterdir():
            executable.chmod(0o755)
        manager = tools / "latest" / "bin" / "sdkmanager"
    environment = dict(os.environ, ANDROID_HOME=str(sdk), ANDROID_SDK_ROOT=str(sdk),
                       JAVA_HOME=os.environ["JAVA_HOME"])
    for executable in (tools / "latest" / "bin").iterdir():
        executable.chmod(0o755)
    accept = subprocess.run([str(manager), f"--sdk_root={sdk}", "--licenses"],
                            input="y\n" * 200, text=True, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, env=environment)
    log("toolchain", accept.stdout or "licenses accepted")
    run("toolchain", [manager, f"--sdk_root={sdk}",
                      f"platforms;{SDK_PLATFORM}", f"build-tools;{BUILD_TOOLS}",
                      f"ndk;{NDK_VERSION}", f"cmake;{CMAKE_VERSION}"], env=environment)

    gradle = WORK / "gradle" / f"gradle-{GRADLE_VERSION}"
    if not (gradle / "bin" / "gradle").is_file():
        base = f"https://services.gradle.org/distributions/gradle-{GRADLE_VERSION}-bin.zip"
        checksum = fetch(base + ".sha256", WORK / "downloads" / "gradle.sha256", limit=1024)
        expected = checksum.read_text().strip().split()[0]
        archive = fetch(base, WORK / "downloads" / f"gradle-{GRADLE_VERSION}-bin.zip",
                        expected=expected)
        with zipfile.ZipFile(archive) as zipped:
            zipped.extractall(WORK / "gradle")
        (gradle / "bin" / "gradle").chmod(0o755)
    (WORK / "env.json").write_text(json.dumps({
        "sdk": str(sdk), "gradle": str(gradle / "bin" / "gradle"),
    }, indent=2) + "\n", encoding="utf-8")
    log("toolchain", "Android SDK, NDK, CMake and Gradle are ready")


# --------------------------------------------------------------------------- build

def record_transport_digest_from_apk(apk: Path) -> bool:
    """Make the deployment inventory describe what the APK actually ships.

    libcodex_app_transport.so is compiled from source, and a Gradle library's
    debug and release variants do not produce identical bytes, so a digest read
    from ``:shizukuTransport:assembleDebug`` never matched the library that the
    application's ``assembleRelease`` packaged. Admission then rejected every
    launch with "Packaged native library digest mismatch" -- which is exactly what
    the first device run after the dumpable fix reported.

    Reading the library back out of the produced APK removes the guesswork: the
    inventory is written from the packaged bytes themselves. Returns True when the
    inventory had to change, so the caller repackages once; the native output is
    already up to date by then, so the library bytes stay identical.
    """
    name = "libcodex_app_transport.so"
    with zipfile.ZipFile(apk) as archive:
        member = "lib/arm64-v8a/" + name
        if member not in archive.namelist():
            raise SystemExit("Produced APK lacks " + member)
        actual = hashlib.sha256(archive.read(member)).hexdigest()
    deployment_path = PAYLOAD / "executor-assets" / "codex-executor-deployment.json"
    deployment = json.loads(deployment_path.read_text(encoding="utf-8"))
    if deployment["nativeLibraries"].get(name) == actual:
        log("build", "packaged " + name + " digest matches the inventory")
        return False
    deployment["nativeLibraries"][name] = actual
    deployment_path.write_text(json.dumps(deployment, indent=2, sort_keys=True) + "\n",
                               encoding="utf-8")
    log("build", "recorded packaged digest for " + name + ": " + actual)
    # The qualification record pins the deployment digest, so refresh the chain.
    package_id = json.loads((WORK / "state.json").read_text())["packageId"]
    run("build", [sys.executable, "-B", ROOT / "tools" / "workstation"
                  / "rewrite-application-id.py", "--assets", PAYLOAD / "executor-assets",
                  "--from", "com.ai.codex", "--to", package_id])
    return True


# Executor Python modules this build modifies. They ship inside the APK assets, so
# a payload recovered from the published APK carries the published copies; the
# local sources must replace them or the fix never reaches the device.
# (payload-relative asset path, reviewed source path). The entry modules live in
# the transport module's assets; shared executor modules live under tools/executor.
# Guest root files this build rewrites at install time. The rootfs image is
# prebuilt, so a reviewed change to one of these would otherwise never reach the
# device.
SOURCE_SYNCED_GUEST = (
    ("usr/local/lib/codex/codex_phone_profile.py",
     ROOT / "tools" / "runtime" / "codex_phone_profile.py"),
)
SOURCE_SYNCED_ASSETS = (
    ("codex-executor/codex_app_bootstrap.py",
     ROOT / "tools" / "executor" / "shizuku-service" / "transport" / "src" / "main"
     / "assets" / "codex-executor" / "codex_app_bootstrap.py"),
    ("codex-executor/codex_native_bootstrap.py",
     ROOT / "tools" / "executor" / "shizuku-service" / "transport" / "src" / "main"
     / "assets" / "codex-executor" / "codex_native_bootstrap.py"),
    ("codex-executor/tools/executor/native_session_recovery.py",
     ROOT / "tools" / "executor" / "native_session_recovery.py"),
)


def sync_source_assets() -> None:
    """Replace recovered executor modules with this checkout's reviewed sources.

    recover() extracts the published APK verbatim, so editing a module here would
    otherwise have no effect: the packaged asset would still be the upstream copy.
    """
    synced = []
    for relative, source in SOURCE_SYNCED_ASSETS:
        if not source.is_file():
            raise SystemExit("Missing reviewed executor source: " + str(source))
        target = PAYLOAD / "executor-assets" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.is_file() or target.read_bytes() != source.read_bytes():
            shutil.copy2(source, target)
            synced.append(relative)
    # codex_phone_profile.py also ships inside the executor assets so the guest
    # copy and the packaged copy stay identical.
    for relative, source in SOURCE_SYNCED_GUEST:
        target = PAYLOAD / "executor-assets" / "codex-tools" / Path(relative).name
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.is_file() or target.read_bytes() != source.read_bytes():
            shutil.copy2(source, target)
            synced.append("codex-tools/" + Path(relative).name)
    if synced:
        log("recover", "synced reviewed executor sources: " + ", ".join(synced))


def python_prefix() -> Path:
    """Provide the official CPython Android prefix for rebuilding the CLI.

    libcodex_python_cli.so bakes its deployment prefix in at build time:
    PYTHONHOME is ignored under -I, so CODEX_PYTHON_HOME is the only source. The
    published library names /data/user/0/com.ai.codex, which a co-installed build
    cannot reach, and the packaged assets carry only lib/ (no include/ and no
    libpython3.14.so). So the CLI is rebuilt against the official release archive,
    whose SHA-256 is already pinned by stage-android-python.py.
    """
    prefix = WORK / "python-prefix"
    stamp = prefix / ".complete"
    if stamp.is_file():
        return prefix
    archive = fetch(PYTHON_URL, WORK / "downloads" / PYTHON_PACKAGE, expected=PYTHON_SHA256)
    if prefix.exists():
        shutil.rmtree(prefix)
    prefix.mkdir(parents=True)
    with tarfile.open(archive) as tar:
        for member in tar.getmembers():
            # Members are "./prefix/<path>"; keep only the prefix subtree.
            name = member.name[2:] if member.name.startswith("./") else member.name
            if not name.startswith("prefix/"):
                continue
            member.name = name[len("prefix/"):]
            if not member.name:
                continue
            tar.extract(member, prefix, filter="data")
    for required in (prefix / "include" / "python3.14" / "Python.h",
                     prefix / "lib" / "libpython3.14.so"):
        if not required.is_file():
            raise SystemExit("Official CPython prefix lacks " + str(required.name))
    stamp.write_text("ok\n", encoding="utf-8")
    log("bootstrap", "prepared official CPython prefix")
    return prefix


def build_python_cli(package_id: str) -> None:
    """Rebuild the interpreter entry so its baked-in prefix matches this build."""
    env_json = json.loads((WORK / "env.json").read_text())
    sdk = Path(env_json["sdk"])
    runtime_home = "/data/user/0/" + package_id + "/files/native-runtime-v1/python"
    environment = dict(os.environ, ANDROID_NDK_HOME=str(sdk / "ndk" / NDK_VERSION))
    # Third argument: the verified official archive. Without it the script looks in
    # downloads/native-python/inputs, which this CI does not populate.
    archive = fetch(PYTHON_URL, WORK / "downloads" / PYTHON_PACKAGE, expected=PYTHON_SHA256)
    run("bootstrap", ["bash", str(ROOT / "tools" / "executor" / "bionic-runtime"
                      / "build-python-cli.sh"), str(python_prefix()), runtime_home,
                      str(archive)],
        env=environment)
    # build-python-cli.sh writes into a mktemp tree under repo/work and prints it.
    produced = sorted(ROOT.glob("work/codex-bionic-python-*/libcodex_python_cli.so"),
                      key=lambda p: p.stat().st_mtime)
    if not produced:
        raise SystemExit("Python CLI rebuild produced no library")
    target = PAYLOAD / "executor-jni" / "arm64-v8a" / "libcodex_python_cli.so"
    shutil.copy2(produced[-1], target)
    record_name = "libcodex_python_cli.so"
    deployment_path = PAYLOAD / "executor-assets" / "codex-executor-deployment.json"
    deployment = json.loads(deployment_path.read_text(encoding="utf-8"))
    actual = digest(target)
    if deployment["nativeLibraries"].get(record_name) != actual:
        deployment["nativeLibraries"][record_name] = actual
        if deployment.get("pythonLibrary") == record_name:
            deployment["pythonSha256"] = actual
        deployment_path.write_text(json.dumps(deployment, indent=2, sort_keys=True) + "\n",
                                   encoding="utf-8")
        # PythonRuntime re-checks every runtimeAliases[].sha256 against this same
        # nativeLibraries entry, so the alias inventory must follow the rebuild or
        # admission fails with "Python ELF alias digest differs".
        runtime_path = PAYLOAD / "executor-assets" / deployment["pythonRuntime"]["manifestAsset"]
        runtime = json.loads(runtime_path.read_text(encoding="utf-8"))
        touched = 0
        for alias in runtime.get("runtimeAliases", []):
            if alias.get("nativeLibrary") == record_name and alias.get("sha256") != actual:
                alias["sha256"] = actual
                touched += 1
        # native_files[] is what the C admission hashes to produce its
        # "native-inventory" stage; it must describe the rebuilt bytes too.
        for native in runtime.get("nativeFiles", []):
            if native.get("name") == record_name:
                size = target.stat().st_size
                if native.get("sha256") != actual or native.get("bytes") != size:
                    native["sha256"] = actual
                    native["bytes"] = size
                    touched += 1
        if touched:
            runtime_path.write_text(json.dumps(runtime, indent=2, sort_keys=True) + "\n",
                                    encoding="utf-8")
            deployment["pythonRuntime"]["manifestSha256"] = digest(runtime_path)
            deployment_path.write_text(json.dumps(deployment, indent=2, sort_keys=True) + "\n",
                                       encoding="utf-8")
            log("build", "refreshed " + str(touched) + " runtime alias digests")
        run("build", [sys.executable, "-B", ROOT / "tools" / "workstation"
                      / "rewrite-application-id.py", "--assets", PAYLOAD / "executor-assets",
                      "--from", "com.ai.codex", "--to", package_id])
    log("build", "rebuilt " + record_name + " for " + runtime_home)


def openssl_prefix() -> Path:
    """Provide the OpenSSL headers native-bootstrap.c compiles against.

    build-bootstrap-windows.py expects an official OpenSSL prefix (-I<prefix>/include);
    upstream produces it on a Windows workstation, so it never existed in this Linux
    CI. Taking it from the published APK is impossible: assets/bionic-python ships
    lib/ but no include/. So the headers come from OpenSSL's own pinned release,
    which stage-android-python.py already pins by SHA-256.

    Only headers are needed: the admission binary links the already-packaged
    libcrypto_python.so and uses nothing beyond EVP_* SHA-256. Generated headers
    (opensslv.h, safestack.h, configuration.h, ...) are produced with the same
    Perl rules the OpenSSL Makefile uses, so no compiler or make is required.
    """
    prefix = WORK / "openssl-prefix"
    stamp = prefix / ".complete"
    if stamp.is_file():
        return prefix
    source = WORK / "openssl-source"
    if not (source / "Configure").is_file():
        archive = fetch(OPENSSL_URL, WORK / "downloads" / "openssl.tar.gz", expected=OPENSSL_SHA256)
        if source.exists():
            shutil.rmtree(source)
        source.mkdir(parents=True)
        with tarfile.open(archive) as tar:
            # The release tarball is rooted at openssl-<version>/; strip it so
            # Configure sees its own source tree.
            for member in tar.getmembers():
                parts = member.name.split("/", 1)
                if len(parts) != 2 or not parts[1]:
                    continue
                member.name = parts[1]
                tar.extract(member, source, filter="data")
    # Configure writes configuration.h and configdata.pm; a generic target is
    # enough because only declarations are consumed, never compiled OpenSSL code.
    subprocess.run(["perl", "./Configure", "linux-aarch64", "no-tests", "no-apps", "no-docs"],
                   cwd=source, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, check=True)
    # Every *.h.in is rendered by the same dofile generator the Makefile calls.
    rendered = 0
    for template in sorted((source / "include" / "openssl").glob("*.h.in")):
        result = subprocess.run(["perl", "-I.", "-Mconfigdata", "util/dofile.pl", "-oMakefile",
                                 str(template.relative_to(source))],
                                cwd=source, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        if result.returncode == 0 and result.stdout:
            template.with_suffix("").write_text(result.stdout, encoding="utf-8")
            rendered += 1
    if not (source / "include" / "openssl" / "opensslv.h").is_file():
        raise SystemExit("OpenSSL header generation produced no opensslv.h")
    if prefix.exists():
        shutil.rmtree(prefix)
    shutil.copytree(source / "include", prefix / "include")
    stamp.write_text(str(rendered) + "\n", encoding="utf-8")
    log("bootstrap", "prepared OpenSSL headers (" + str(rendered) + " generated)")
    return prefix


def build_bootstrap(package_id: str) -> None:
    """Compile the application bootstrap with this build's own package id.

    The published libcodex_app_bootstrap.so hard-codes the original package's
    private data root, so a co-installed build fails its check with
    NativeAdmissionError "arguments" (errno 22) before Python ever starts.
    Rebuilding it with -DCODEX_PACKAGE_ID makes the admission accept the actual
    data directory.
    """
    runtime = json.loads((PAYLOAD / "executor-assets" / "codex-python-runtime.json").read_text())
    inventory = WORK / "bootstrap-inventory"
    inventory.mkdir(parents=True, exist_ok=True)
    lines = ["/* Authenticated production inputs; the admission binary is hashed separately. */",
             "static const struct runtime_file runtime_files[] = {"]
    lines += ["    {%s, %d, %s}," % (json.dumps(item["path"]), item["bytes"], json.dumps(item["sha256"]))
              for item in runtime["dataFiles"]]
    lines += ["};", "static const struct runtime_alias runtime_aliases[] = {"]
    lines += ["    {%s, %s}," % (json.dumps(item["path"]), json.dumps(item["nativeLibrary"]))
              for item in runtime["runtimeAliases"]]
    lines += ["};", "static const struct runtime_file native_files[] = {"]
    lines += ["    {%s, %d, %s}," % (json.dumps(item["name"]), item["bytes"], json.dumps(item["sha256"]))
              for item in runtime["nativeFiles"]]
    lines += ["};", ""]
    (inventory / "runtime-inventory.h").write_text("\n".join(lines), encoding="ascii")

    env_json = json.loads((WORK / "env.json").read_text())
    sdk = Path(env_json["sdk"])
    ndk = sdk / "ndk" / NDK_VERSION
    libraries = PAYLOAD / "executor-jni" / "arm64-v8a"
    output = WORK / "bootstrap-build"
    if output.exists():
        shutil.rmtree(output)
    run("bootstrap", [sys.executable, "-B", ROOT / "tools" / "executor" / "runas-runtime"
                      / "build-bootstrap-windows.py", "--ndk", str(ndk),
                      "--prefix", str(openssl_prefix()), "--inventory", str(inventory / "runtime-inventory.h"),
                      "--libraries", str(libraries), "--output", str(output),
                      "--launch-origin", "android-app", "--package-id", package_id])
    # The produced library replaces the published one in the payload, so the
    # deployment inventory must describe the rebuilt bytes: app/build.gradle
    # re-hashes every packaged library at configuration time and fails with
    # "Executor JNI hash differs" otherwise.
    name = "libcodex_app_bootstrap.so"
    produced = output / name
    shutil.copy2(produced, PAYLOAD / "executor-jni" / "arm64-v8a" / name)
    deployment_path = PAYLOAD / "executor-assets" / "codex-executor-deployment.json"
    deployment = json.loads(deployment_path.read_text(encoding="utf-8"))
    actual = digest(produced)
    if deployment["nativeLibraries"].get(name) != actual:
        deployment["nativeLibraries"][name] = actual
        deployment_path.write_text(json.dumps(deployment, indent=2, sort_keys=True) + "\n",
                                   encoding="utf-8")
        log("build", "recorded rebuilt digest for " + name + ": " + actual)
        # The qualification record pins the deployment digest, so refresh the chain.
        run("build", [sys.executable, "-B", ROOT / "tools" / "workstation"
                      / "rewrite-application-id.py", "--assets", PAYLOAD / "executor-assets",
                      "--from", "com.ai.codex", "--to", package_id])
    log("build", "rebuilt " + name + " for " + package_id)


def build():
    state = json.loads((WORK / "state.json").read_text())
    env_json = json.loads((WORK / "env.json").read_text())
    sdk, gradle = env_json["sdk"], env_json["gradle"]
    state_payload = {
        "runtimeJni": str(PAYLOAD / "runtime-five"),
        "executorJni": str(PAYLOAD / "executor-jni"),
        "executorAssets": str(PAYLOAD / "executor-assets"),
    }
    environment = dict(os.environ,
                       ANDROID_HOME=sdk, ANDROID_SDK_ROOT=sdk,
                       GRADLE_USER_HOME=str(WORK / "gradle-home"),
                       JAVA_HOME=os.environ["JAVA_HOME"])
    # Optional, verified upstream Termux resources are carried in the APK for
    # later opt-in; they are not wired into the default chroot launch path.
    termux = WORK / "termux-assets"
    if termux.is_dir():
        destination = PAYLOAD / "executor-assets" / "termux-runtime"
        destination.mkdir(parents=True, exist_ok=True)
        shutil.copytree(termux, destination, dirs_exist_ok=True)
    # Both installed entry points bake this build's package into themselves, so
    # they are rebuilt before packaging rather than reused from the published APK.
    build_python_cli(state["packageId"])
    build_bootstrap(state["packageId"])
    # Rebuild the phone image from the fresh Debian base and the authenticated
    # upstream-reviewed desktop client, while retaining v85's GNU engine.
    fresh_base = PAYLOAD / "payload-descriptors" / "base.tar.gz"
    # build-phone-image.py expects the build-package layout (codex and
    # codex-code-mode-host with path-keyed manifest entries), whereas the APK
    # descriptor uses staged names (codex-native). Provide the former as a
    # dedicated verified view without changing the APK descriptor.
    descriptor_engine = PAYLOAD / "gnu-engine-assets"
    descriptor_manifest = json.loads((descriptor_engine / "manifest.json").read_text())
    engine_pkg = PAYLOAD / "gnu-engine-package"
    engine_pkg.mkdir(parents=True, exist_ok=True)
    pkg_files = []
    for row in descriptor_manifest["files"]:
        staged_name = row["name"]
        source_bin = descriptor_engine / staged_name
        target_name = "codex" if staged_name == "codex-native" else staged_name
        target_bin = engine_pkg / target_name
        if target_bin.exists():
            target_bin.unlink()
        os.link(source_bin, target_bin)
        pkg_files.append({"path": target_name, "bytes": row["bytes"], "sha256": row["sha256"]})
    engine_pkg_manifest = {**{k: v for k, v in descriptor_manifest.items() if k != "files"},
                           "files": pkg_files}
    (engine_pkg / "manifest.json").write_text(
        json.dumps(engine_pkg_manifest, indent=2, sort_keys=True) + "\n")
    state_build = WORK / "engine-state-pinned.json"
    state_build.write_text(json.dumps({
        "buildCompleted": True, "packageCompleted": True,
        "build": str(engine_pkg),
        "package": str(engine_pkg / "manifest.json"),
        "packageSha256": digest(engine_pkg / "manifest.json"),
        "buildExitCode": 0,
    }, indent=2))
    image_out = PAYLOAD / "phone-image-new"
    if image_out.exists():
        shutil.rmtree(image_out)
    image_out.parent.mkdir(parents=True, exist_ok=True)
    run("image", ["sudo", sys.executable, "-B", ROOT / "tools/install/build-phone-image.py",
        "--base", fresh_base, "--base-sha256", state["freshBaseSha256"],
        "--gpu", PAYLOAD / "payload-descriptors" / "gpu.tar.gz",
        "--gpu-sha256", state.get("gpuSha256", ""),
        "--engine-state", state_build,
        "--official-input", PAYLOAD / "official-client-staging",
        "--pinned-reviewed-client",
        "--output", image_out, "--embed-archive"])
    run("image-chown", ["sudo", "chown", "-R", f"{os.getuid()}:{os.getgid()}", image_out])
    # build-phone-image.py writes under <output>/assets/phone-runtime; Gradle's
    # codexPhoneImageAssets contract reads <supplied>/phone-runtime directly.
    staged_runtime = image_out / "assets" / "phone-runtime"
    if not staged_runtime.is_dir():
        raise SystemExit("Rebuilt image did not produce assets/phone-runtime")
    shutil.move(str(staged_runtime), str(image_out / "phone-runtime"))
    # Release disposable build rootfs trees before Gradle packs the ~1.4 GB APK.
    run("image-tmp-cleanup", ["sudo", "find", "/var/tmp", "-mindepth", "1", "-maxdepth", "1",
        "(", "-name", "codex-rootfs-*", "-o", "-name", "codex-phone-image-*", ")",
        "-exec", "rm", "-rf", "--", "{}", "+"])
    old_image = PAYLOAD / "phone-image"
    if old_image.exists():
        shutil.rmtree(old_image)
    shutil.move(image_out, old_image)
    # Bind the rebuilt image's desktop and GNU payloads to the APK metadata:
    # compute a deterministic uncompressed tar of usr/lib/chatgpt from the
    # assembled rootfs image and write desktop-runtime.json + release descriptors.
    runtime_dir = old_image / "phone-runtime"
    release_path = runtime_dir / "release.json"
    release = json.loads(release_path.read_text())
    archive = runtime_dir / "codex-phone-rootfs.tar.gz"
    subprocess.run(["sudo", "python3", "-B", str(ROOT / "tools/ci/image-payload-bind.py"),
                    str(archive), str(runtime_dir / "inventory.json"), str(release_path),
                    str(PAYLOAD / "gnu-engine-assets" / "manifest.json"),
                    str(PAYLOAD / "payload-descriptors")], check=True)
    run("image-chown2", ["sudo", "chown", "-R", f"{os.getuid()}:{os.getgid()}", old_image])
    command = [
        gradle, "-p", str(ROOT / "android"), "assembleRelease", "--no-daemon", "--stacktrace",
        "-PcodexVersionCode=9001",
        "-PcodexVersionName=0.2.0-dev-coinstall",
        f"-PcodexApplicationId={state['packageId']}",
        # Target the platform the test device actually runs (Android 15 / API 35).
        # A higher value starts the process without the zygote seccomp filter.
        f"-PcodexTargetSdk={TARGET_SDK}",
        f"-PcodexRuntimeJni={state_payload['runtimeJni']}",
        f"-PcodexExecutorJni={state_payload['executorJni']}",
        # The transport libraries come from the published APK: the module rebuilds
        # them, and the deployment inventory pins the published bytes.
        f"-PcodexTransportJni={PAYLOAD / 'transport-jni'}",
        f"-PcodexExecutorAssets={state_payload['executorAssets']}",
        "-PcodexRequireExecutor=true",
        "-PcodexAllowDebugReleaseSigning=true",
        # Ship the complete image and recover the desktop/GNU payloads from it
        # at install time. The build remains a single self-contained artifact.
        f"-PcodexPhoneImageAssets={PAYLOAD / 'phone-image'}",
        "-PcodexEmbedPhoneImage=true",
        "-PcodexPayloadsFromPhoneImage=true",
        f"-PcodexDesktopClientAssets={PAYLOAD / 'payload-descriptors'}",
        f"-PcodexGnuEngineAssets={PAYLOAD / 'payload-descriptors'}",
        # Deliberately do NOT override codexDebugJni: the :lorie and :app
        # debug source sets must keep their default jniLibs locations, otherwise
        # Gradle skips the CMake output and libXlorie.so is never packaged.
        f"-PcodexDebugAssets={PAYLOAD / 'debug-assets-empty'}",
    ]
    # Gradle records these as inputs; a missing directory fails the task graph,
    # so keep an explicit (empty) staging tree for the debug-only sources this
    # build does not carry.
    (PAYLOAD / "debug-assets-empty").mkdir(parents=True, exist_ok=True)
    # libcodex_app_transport.so is compiled from source because it carries this
    # build's admission policy, but its packaged bytes are only known after the
    # APK exists. So: package once, read the library back out of that APK, write
    # the real digest into the inventory, then package again with the corrected
    # asset. The second assemble reuses the already-built native output, so the
    # library bytes are unchanged and the recorded digest stays true.
    run("build", command, env=environment)
    output_directory = ROOT / "android" / "app" / "build" / "outputs" / "apk" / "release"
    produced = sorted(output_directory.glob("*.apk"))
    if not produced:
        raise SystemExit("Gradle produced no release APK")
    if record_transport_digest_from_apk(produced[-1]):
        run("build", command, env=environment)
        produced = sorted(output_directory.glob("*.apk"))
        if not produced:
            raise SystemExit("Gradle produced no release APK after digest correction")
        if record_transport_digest_from_apk(produced[-1]):
            raise SystemExit("Packaged transport digest still disagrees with the inventory")

    OUT.mkdir(parents=True, exist_ok=True)
    for path in produced:
        shutil.copy2(path, OUT / path.name)
    log("build", json.dumps([p.name for p in produced], indent=2))


# -------------------------------------------------------------------------- verify

def verify():
    state = json.loads((WORK / "state.json").read_text())
    env_json = json.loads((WORK / "env.json").read_text())
    sdk = Path(env_json["sdk"])
    apksigner = sdk / "build-tools" / BUILD_TOOLS / "lib" / "apksigner.jar"
    java = Path(os.environ["JAVA_HOME"]) / "bin" / "java"
    apks = sorted(OUT.glob("*.apk"))
    if len(apks) != 1:
        raise SystemExit(f"Expected exactly one APK, found {len(apks)}")
    apk = apks[0]
    report = {"apk": apk.name, "bytes": apk.stat().st_size, "sha256": digest(apk)}
    signature = subprocess.run([str(java), "-jar", str(apksigner), "verify",
                                "--print-certs", str(apk)],
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if signature.returncode:
        raise SystemExit("APK signature verification failed:\n" + signature.stdout)
    report["signature"] = signature.stdout.strip().splitlines()[:4]

    with zipfile.ZipFile(apk) as archive:
        names = set(archive.namelist())
        deployment = json.loads(archive.read("assets/codex-executor-deployment.json"))
        # The packaged library must match the inventory the app itself checks at
        # admission time; otherwise the APK installs and then refuses every
        # launch with "Packaged native library digest mismatch".
        for member in sorted(n for n in names if n.startswith("lib/arm64-v8a/libcodex_")):
            library = member.rsplit("/", 1)[1]
            expected = deployment["nativeLibraries"].get(library)
            if expected is None:
                continue
            actual = hashlib.sha256(archive.read(member)).hexdigest()
            if actual != expected:
                raise SystemExit("Packaged " + library + " does not match the deployment inventory: "
                                 + actual + " != " + expected)
        report["nativeInventoryMatches"] = True
        if deployment["packageName"] != state["packageId"]:
            raise SystemExit("Deployment asset names the wrong package")
        if state["packageId"] not in deployment["pythonRuntime"]["path"]:
            raise SystemExit("pythonRuntime path still names the original package")
        missing = [n for n in RUNTIME_LIBS if f"lib/arm64-v8a/{n}" not in names]
        if missing:
            raise SystemExit("APK lacks PRoot runtime libraries: " + ", ".join(missing))
        # The PRoot fix must be observable in the packaged dex: the helper class
        # and the PROOT_NO_SECCOMP literal both have to be present.
        blobs = b"".join(archive.read(n) for n in names if n.endswith(".dex"))
        for marker in (b"PROOT_NO_SECCOMP", b"disableSeccompAcceleration"):
            if marker not in blobs:
                raise SystemExit("Packaged dex lacks the PRoot launch fix marker: " + marker.decode())
        report["prootFixMarkers"] = ["PROOT_NO_SECCOMP", "disableSeccompAcceleration"]
        # The dumpable restore must survive packaging too: if the Application
        # subclass or the visibility helper were dropped from the dex, siblings
        # are hidden again and every native launch ends as
        # qualified_native_deployment_unavailable. The transport library carries
        # the prctl(PR_SET_DUMPABLE) call itself.
        for marker in (b"SiblingProcessVisibility", b"CodexApplication"):
            if marker not in blobs:
                raise SystemExit("Packaged dex lacks the sibling-visibility fix marker: "
                                 + marker.decode())
        transport_member = "lib/arm64-v8a/libcodex_app_transport.so"
        if transport_member not in names or b"makeSiblingVisible" not in archive.read(transport_member):
            raise SystemExit("Packaged transport library lacks the sibling-visibility restore")
        report["visibilityFixMarkers"] = ["SiblingProcessVisibility", "CodexApplication",
                                         "makeSiblingVisible"]
        report["dexCount"] = sum(1 for n in names if n.endswith(".dex"))
        # A full build must carry the one embedded image that supplies the
        # first-install environment and both matching update payloads.
        embedded = "assets/phone-runtime/codex-phone-rootfs.tgz"
        if embedded not in names:
            raise SystemExit("APK does not embed the complete environment archive")
        entry = archive.getinfo(embedded)
        if entry.compress_type != zipfile.ZIP_STORED:
            raise SystemExit("Embedded environment archive was recompressed")
        release = json.loads(archive.read("assets/phone-runtime/release.json"))
        desktop = json.loads(archive.read("assets/desktop-client/manifest.json"))
        engine = json.loads(archive.read("assets/gnu-engine/manifest.json"))
        archive_sha256 = hashlib.sha256()
        with archive.open(embedded) as stream:
            while True:
                chunk = stream.read(1 << 20)
                if not chunk:
                    break
                archive_sha256.update(chunk)
        spec = release.get("spec", {})
        if (release.get("format") != "codex.phone-image.v1"
                or release.get("archive") != "codex-phone-rootfs.tar.gz"
                or release.get("accountIncluded") is not False
                or release.get("keyringIncluded") is not False
                or release.get("clientPayload") != desktop
                or release.get("enginePayload") != engine
                or entry.file_size != spec.get("compressedBytes")
                or archive_sha256.hexdigest() != spec.get("sha256")):
            raise SystemExit("Embedded environment differs from its signed descriptor")
        if "assets/desktop-client/client.tgz" in names:
            raise SystemExit("Desktop payload is duplicated outside the embedded image")
        for row in engine.get("files", []):
            if "assets/gnu-engine/" + row.get("name", "") in names:
                raise SystemExit("GNU payload is duplicated outside the embedded image")
        report["completeEnvironment"] = True
        report["environmentArchive"] = {
            "asset": "assets/phone-runtime/codex-phone-rootfs.tgz",
            "bytes": entry.file_size,
            "sha256": archive_sha256.hexdigest(),
        }
        report["desktopPayload"] = {
            "schema": desktop.get("schema"),
            "version": desktop.get("version"),
            "target": desktop.get("target"),
        }
        report["gnuEnginePayload"] = {
            "schema": engine.get("schema"),
            "version": engine.get("version"),
            "sourceBase": engine.get("sourceBase"),
        }
        report["optionalTermuxResources"] = {
            "present": any(n.startswith("assets/executor-assets/termux-runtime/") for n in names),
            "activeByDefault": False,
        }
        report["desktopVersion"] = desktop.get("version", DESKTOP_VERSION)
        report["gnuEngineVersion"] = engine.get("version", "0.172.0")

    # The merged manifest is the authority for the installed package id.
    aapt2 = sdk / "build-tools" / BUILD_TOOLS / "aapt2"
    badging = subprocess.run([str(aapt2), "dump", "badging", str(apk)],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if badging.returncode:
        raise SystemExit("aapt2 could not read the APK:\n" + badging.stdout)
    found = re.search(r"package: name='([^']+)'", badging.stdout)
    if not found or found.group(1) != state["packageId"]:
        raise SystemExit("Merged manifest package id is " + (found.group(1) if found else "absent"))
    report["packageName"] = found.group(1)
    report["installableBeside"] = "com.ai.codex"
    report["note"] = ("Debug test build signed with a throwaway key; it installs "
                      "beside com.ai.codex and cannot update it.")
    (OUT / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    log("verify", json.dumps(report, indent=2))


STAGES = {"recover": recover, "toolchain": toolchain, "base": build_base_image, "build": build, "verify": verify}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=sorted(STAGES))
    args = parser.parse_args()
    STAGES[args.stage]()


if __name__ == "__main__":
    main()
