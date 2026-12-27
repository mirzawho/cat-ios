import copy
import io
import json
import plistlib
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

from cli import builder, config, github, manifest, patches, strings, verification, workspace
from cli.manifest import Error


class Tooling(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.data = manifest.load(233)
        self.product = {"app": {}, "server": {}, "localization": {}}

    def test_discovery_and_reference(self):
        self.assertIn(230, [d["layer"] for d in manifest.discover()])
        with self.assertRaises(Error):
            manifest.select(manifest.load(230))

    def test_invalid_manifest(self):
        for field, value in (("id", "identity"), ("script", "../test.py"),
                             ("requires", ["rtl"]), ("default", "true")):
            updated = copy.deepcopy(self.data)
            updated["steps"][0][field] = value
            with patch("cli.manifest.read_json", return_value=updated), self.assertRaises(Error):
                manifest.load(233)

    def test_duplicate_json(self):
        path = self.root / "duplicate.json"
        path.write_text('{"a":1,"a":2}')
        with self.assertRaisesRegex(Error, "duplicate"):
            manifest.read_json(path)

    def test_order_and_selection(self):
        self.assertEqual([s["id"] for s in manifest.select(self.data, "identity,server")],
                         ["server", "identity"])
        for selection in ("identity", "server", "server,identity,rtl", "server,identity,bad",
                          "identity,server,server"):
            with self.assertRaises(Error):
                manifest.select(self.data, selection)
        with self.assertRaisesRegex(Error, "runtime-verified"):
            manifest.select(self.data, mode="release")

    def test_plan_is_read_only(self):
        result = subprocess.run([sys.executable, "-m", "cli", "plan", "--layer", "233",
                                 "--env-file", str(config.EXAMPLE)], capture_output=True, check=True,
                                env=config.child_env())
        self.assertIn("CAT_SERVER_HOST", json.loads(result.stdout)["missing"])
        self.assertEqual(list(self.root.iterdir()), [])

    def test_missing_inputs_and_invalid_config(self):
        steps = manifest.select(self.data)
        with self.assertRaisesRegex(Error, "CAT_APP_LOGO_FILE"), config.inputs(steps, environ={}):
            pass
        for name, value in (("CAT_APP_BUNDLE_ID", "ph.telegra.Telegraph"),
                            ("CAT_APP_URL_SCHEME", "tg"), ("CAT_SERVER_PORT", "true"),
                            ("CAT_SERVER_HOST", "example.com"), ("CAT_APP_LOGO_FILE", "../logo.png"),
                            ("CAT_SERVER_RSA_SHA256", "abc"), ("CAT_APP_TEAM_ID", '"test"')):
            with self.assertRaisesRegex(Error, name), config.inputs(steps, environ={name: value}):
                pass

    def test_redaction(self):
        self.product["app"].update(api_id=1, api_hash="redacted", team_id="hidden")
        self.assertEqual(config.public(self.product), {"localization": {}})

    def test_key_validation_rejects_wrong_input(self):
        with self.assertRaisesRegex(Error, "public PEM"):
            config.validate_key(Mock(open=lambda mode: io.BytesIO(b"not a public key")), "0" * 64)

    def test_unexpected_anchor_and_no_op(self):
        path = self.root / "a"
        path.write_text("one one")
        edits = patches.Edits(self.root)
        for before in ("one", "two"):
            with self.assertRaises(Error):
                edits.replace("a", before, "new")
        edits.write("a", path.read_bytes())
        with self.assertRaisesRegex(Error, "no change"):
            edits.commit()
        self.assertEqual(path.read_text(), "one one")

    def test_failure_stops_plan(self):
        report = self.root / "report.json"
        with self.assertRaisesRegex(Error, "server"):
            patches.apply(self.root, self.data, self.data["steps"], self.product, {}, report)
        results = json.loads(report.read_text())
        self.assertEqual([(r["id"], r["status"]) for r in results], [("server", "failed")])

    def test_lock_and_unique_workspaces(self):
        with patch.object(workspace, "ROOT", self.root), patch.object(workspace, "WORK", self.root / ".work"):
            with workspace.locked():
                self.assertNotEqual(workspace.new_workspace(self.data), workspace.new_workspace(self.data))
                with self.assertRaisesRegex(Error, "Another"):
                    with workspace.locked():
                        self.fail("Lock bypassed")

    def test_local_git_checkout_isolation(self):
        ref = self.root / "Telegram-iOS"
        ref.mkdir()
        def git(*args):
            return workspace.command(["git", *args], ref)
        git("init", "--object-format=sha1", "-b", "main")
        git("remote", "add", "origin", manifest.REPOSITORY)
        (ref / "versions.json").write_text(json.dumps(self.data["versions"]))
        for file in self.data["blobs"]:
            path = ref / file
            path.parent.mkdir(parents=True, exist_ok=True)
            if file == manifest.SERIALIZATION:
                path.write_text("public func currentLayer() -> UInt { return 233 }")
            elif file != "versions.json":
                path.write_text("fixture")
            self.data["blobs"][file] = git("hash-object", "--no-filters", file)
        git("add", ".")
        git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-m", "fixture")
        git("tag", self.data["upstream"]["tag"])
        self.data["upstream"]["commit"] = git("rev-parse", "HEAD")
        workspace.command(["git", "init", "--object-format=sha1", "-b", "main"], self.root)
        (self.root / ".gitmodules").write_text(
            f'[submodule "Telegram-iOS"]\n\tpath = Telegram-iOS\n\turl = {manifest.REPOSITORY}\n')
        workspace.git(self.root, "update-index", "--add", "--cacheinfo",
                      f"160000,{self.data['upstream']['commit']},Telegram-iOS")
        workspace.git(self.root, "submodule", "absorbgitdirs")
        self.assertTrue((ref / ".git").is_file())
        (ref / "versions.json").write_text("owner edit")
        with patch.object(workspace, "ROOT", self.root), patch.object(workspace, "load", return_value=self.data):
            for name in ("first", "second"):
                dest = self.root / name
                workspace.checkout(self.data, dest)
                self.assertEqual(manifest.read_json(dest / "versions.json"), self.data["versions"])
                (dest / "versions.json").write_text("patched")
            self.assertEqual((ref / "versions.json").read_text(), "owner edit")
            with self.assertRaises(Error):
                workspace.checkout(self.data, dest)
            self.data["layer"] = 234
            with self.assertRaisesRegex(Error, "currentLayer"):
                workspace.checkout(self.data, self.root / "wrong")
            self.assertEqual(git("rev-parse", "HEAD"), self.data["upstream"]["commit"])
            self.data["upstream"]["commit"] = "0" * 40
            with self.assertRaisesRegex(Error, "gitlink"):
                workspace.canonical_submodule()

    def test_translation_format_and_deltas(self):
        path = self.root / "text.strings"
        for text in ('"a"="one"; "a"="two";', '"x"="bad"', '"x"="bad\\q";'):
            path.write_text(text)
            with self.assertRaises(Error):
                strings.parse(path)
        path.write_text('/*comment*/ "a"="%2$d %1$@"; // trailing comment')
        report = strings.compare({"a": "%@ %d", "b_1": "%d", "b_any": "%d"},
                                 strings.parse(path), {"old": "x", "a": "old"})
        self.assertFalse(report["placeholders"])
        self.assertIn("Tour.StartButton", report["onboarding"])
        self.assertEqual(report["plural_forms"], ["b_1", "b_any"])
        self.assertEqual(report["removed_since_previous"], ["old"])
        self.assertEqual(report["changed_since_previous"], ["a"])
        self.assertIsNone(strings.arguments("%1$@ %d"))
        self.assertNotEqual(strings.arguments("%2$@ %1$d"), strings.arguments("%@ %d"))

    def test_make_flags(self):
        args = builder.build_command("bazel", self.root / "config.json", "signing", "development", 7, "export")
        self.assertIn(str(self.root / "bazel"), args)
        self.assertIn("debug_arm64", args)
        self.assertIn("--outputBuildArtifactsPath", args)
        self.assertFalse(any("override" in value.lower() for value in args))

    def test_artifact_verification(self):
        app = {"name": "Cat", "bundle_id": "example.test", "url_scheme": "cat-test", "team_id": "TESTTEAM00"}
        info = {"layer": 233, "run_id": "run", "upstream": self.data["upstream"],
                "source_prepared": True, "patches_applied": True, "compiled": True, "ipa_generated": True,
                "versions": self.data["versions"], "configuration": {},
                "patches": [s["id"] for s in self.data["steps"]], "status": "verified",
                "signature_verified": True, "build_number": 7, "mode": "development"}
        plist = {"CFBundleIdentifier": app["bundle_id"], "CFBundleDisplayName": "Cat",
                 "CFBundleName": "Cat", "CFBundleShortVersionString": "13.2", "CFBundleVersion": "7",
                 "CFBundleURLTypes": [{"CFBundleURLSchemes": ["cat-test"]}],
                 "CFBundleIcons": {"CFBundlePrimaryIcon": {"CFBundleIconName": "Telegram"}}}
        ipa = self.root / "Cat.ipa"
        with zipfile.ZipFile(ipa, "w") as archive:
            archive.writestr("Payload/Test.app/Info.plist", plistlib.dumps(plist))
            archive.writestr("Payload/Test.app/Assets.car", b"")
            archive.writestr("Payload/Test.app/fa.lproj/Localizable.strings", b"test")
            for ext in verification.EXTENSIONS:
                archive.writestr(f"Payload/Test.app/PlugIns/{ext}.appex/Info.plist",
                                 plistlib.dumps({"CFBundleIdentifier": "example.test." + ext}))
        (self.root / "build.log").write_text("test")
        (self.root / "patch-report.json").write_text(json.dumps([
            {"id": name, "status": "applied", "files": {"file": "hash"}} for name in info["patches"]]))
        verification.checksums(self.root, info)
        with patch("cli.verification.signature") as signature:
            verification.verify(self.root, self.data, "run", app)
            signature.assert_called_once()
            with self.assertRaisesRegex(Error, "identity"):
                verification.verify(self.root, self.data, "run", {**app, "bundle_id": "other.example"})
            with self.assertRaisesRegex(Error, "metadata"):
                verification.verify(self.root, self.data, "other", app)
            ipa.write_bytes(b"corrupted")
            with self.assertRaisesRegex(Error, "Checksum"):
                verification.verify(self.root, self.data, "run", app)

    def test_github_dispatch_tracks_exact_run(self):
        with patch("cli.config.identity"), patch("cli.github.repo", return_value="example/project"), \
                patch("cli.workspace.git", side_effect=["abc", ""]), \
                patch("cli.github.gh", side_effect=['{"private":true,"default_branch":"main"}',
                                                   "abc", '{"workflow_run_id":123}', ""]) as gh, \
                patch("cli.github.download") as download:
            github.dispatch(self.data, manifest.select(self.data), 7, "development", "hosted")
            self.assertEqual(gh.call_args.args[:3], ("run", "watch", "123"))
            self.assertEqual(download.call_args.args[2:4], ("123", "abc"))


if __name__ == "__main__":
    unittest.main()
