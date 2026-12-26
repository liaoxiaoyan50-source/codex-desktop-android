"""Bind a rebuilt embedded image's desktop and GNU payload descriptors together.

DesktopClientInstaller and EmbeddedRuntimePayloadInstaller extract subsets from
the embedded image using release['spec'] and compare release['clientPayload'] and
release['enginePayload'] against the APK-staged manifests. This script writes the
matching desktop/gnu-engine manifest files into the payload descriptor directory.
"""
import json
from pathlib import Path
import sys
import tarfile

ROOT = Path(__file__).resolve().parents[2]


def main():
    archive, inventory_path, release_path, engine_manifest_path, descriptor_dir = map(Path, sys.argv[1:])
    release = json.loads(release_path.read_text(encoding="utf-8"))
    engine_manifest = json.loads(engine_manifest_path.read_text(encoding="utf-8"))
    prefix = "usr/lib/chatgpt"
    payload_bytes = 0
    members = 0
    version = release["client"]["version"]
    with tarfile.open(archive, "r:gz") as stream:
        for member in stream:
            name = member.name.removeprefix("./").rstrip("/")
            if name == prefix or name.startswith(prefix + "/"):
                members += 1
                if member.isfile():
                    payload_bytes += member.size
    spec = release["spec"]
    client_payload = {
        "schema": "codex.desktop.payload.v1",
        "version": version,
        "architecture": "arm64",
        "sha256": spec["sha256"],
        "compressedBytes": spec["compressedBytes"],
        "payloadBytes": payload_bytes,
        "maxTarBytes": spec["maxTarBytes"],
        "members": spec["members"],
        "upstreamSha256": release["client"]["sha256"],
    }
    release["clientPayload"] = client_payload
    release["enginePayload"] = engine_manifest
    release_path.write_text(json.dumps(release, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (descriptor_dir / "desktop-client").mkdir(parents=True, exist_ok=True)
    (descriptor_dir / "desktop-client" / "manifest.json").write_text(
        json.dumps(client_payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (descriptor_dir / "gnu-engine").mkdir(parents=True, exist_ok=True)
    (descriptor_dir / "gnu-engine" / "manifest.json").write_bytes(engine_manifest_path.read_bytes())
    print(json.dumps({"desktop": version, "members": members, "payloadBytes": payload_bytes}))


if __name__ == "__main__":
    main()
