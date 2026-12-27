"""Check public Git blobs and in-memory edits without credentials or a build."""

import hashlib
import runpy
import sys
import tempfile
import urllib.request
from pathlib import Path
from unittest.mock import Mock, patch

from cli import config, manifest, patches, strings, workspace


def check_blobs(source, data):
    for file, digest in data["blobs"].items():
        payload = (source / file).read_bytes()
        blob = b"blob " + str(len(payload)).encode() + b"\0" + payload
        manifest.require(hashlib.sha1(blob).hexdigest() == digest, f"{file}: unexpected upstream blob")
    workspace.verify_layer(source, data["layer"])
    manifest.require(manifest.read_json(source / "versions.json") == data["versions"], "Version drift")


def check_edits(source, data):
    env = {"CAT_SERVER_HOST": "192.0.2.1", "CAT_SERVER_PORT": "30001",
           "CAT_SERVER_DC_ID": "2", "CAT_APP_URL_SCHEME": "cat-test"}
    with config.inputs(manifest.select(data), config.EXAMPLE, strict=False, environ=env) as (product, _, _):
        pass
    catalog = source / strings.ENGLISH
    english = strings.parse(catalog, upstream=True)
    manifest.require(strings.ONBOARDING <= english.keys(), "Onboarding keys changed")
    edits = patches.Edits(source)
    # Only test edit anchors. No product credentials, synthesized resources or source writes.
    with patch("cli.config.validate_key", return_value="TEST"), patch("cli.strings.validate"), \
            patch("cli.strings.parse", return_value={"Tour.Title1": "Cat"}), \
            patch("subprocess.run", return_value=Mock(returncode=0, stdout="format: png\npixelWidth: 1024\npixelHeight: 1024\nhasAlpha: no")):
        for step in manifest.select(data):
            script = manifest.LAYERS / str(data["layer"]) / step["script"]
            runpy.run_path(str(script))["apply"](edits, product,
                                                 {"strings_file": catalog, "logo_file": Mock(read_bytes=lambda: b""),
                                                  "rsa_public_key_file": None})
    build = edits.read("Telegram/BUILD")
    manifest.require("cat-test" in build and "alternate_icons = []" in build and
                     "Telegram-iOS/fa.lproj/Localizable.strings" in build, "Resource edits incomplete")
    manifest.require("return 233" in edits.read(manifest.SERIALIZATION), "Unexpected layer declaration")
    print(f"Layer {data['layer']}: {len(data['blobs'])} pins and {len(data['steps'])} in-memory steps checked")
    return edits


def main():
    if len(sys.argv) == 2:
        source = Path(sys.argv[1]).resolve()
        data = manifest.load(233)
        check_blobs(source, data)
        check_edits(source, data)
        return
    for data in manifest.discover():
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder)
            for file in [*data["blobs"], "versions.json"]:
                path = manifest.safe_path(source, file)
                path.parent.mkdir(parents=True, exist_ok=True)
                url = f"https://raw.githubusercontent.com/TelegramMessenger/Telegram-iOS/{data['upstream']['commit']}/{file}"
                with urllib.request.urlopen(url, timeout=20) as result:
                    path.write_bytes(result.read(4_000_000))
            check_blobs(source, data)
            if data["steps"]:
                check_edits(source, data)


if __name__ == "__main__":
    main()
