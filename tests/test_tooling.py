import copy
import hashlib
import io
import json
import plistlib
import struct
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from cli import builder, config, github, manifest, patches, strings, verification, workspace
from cli.manifest import Error
from tests import upstream_check


class Tooling(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.data = manifest.load(233)
        self.product = {"app": {}, "server": {}, "localization": {}}

    def test_discovery(self):
        self.assertEqual([d["layer"] for d in manifest.discover()], [233])
        self.assertEqual(self.data["status"], "unverified")
        self.assertEqual(self.data["upstream"]["commit"], "24638bc69bd083981b178dd1e7f921eebbf7fc46")

    def test_invalid_manifest(self):
        for field, value in (("id", "identity"), ("script", "../test.py"),
                             ("requires", ["rtl"]), ("default", "true")):
            updated = copy.deepcopy(self.data)
            updated["steps"][0][field] = value
            with patch("cli.manifest.read_json", return_value=updated), self.assertRaises(Error):
                manifest.load(233)

    def test_layer_233_rejects_unapproved_main_datacenters_before_patching(self):
        steps = manifest.select(self.data, "server,identity")
        for dc in (-1, 0, 6, 9999):
            with self.subTest(dc=dc), self.assertRaisesRegex(Error, "CAT_SERVER_DC_ID"):
                patches.apply(self.root, self.data, steps, {"server": {
                    "dc_id": dc, "host": "192.0.2.1", "port": 30001,
                }}, {}, self.root / "report.json", mode="unsigned")
            self.assertEqual([item["status"] for item in json.loads(
                (self.root / "report.json").read_text())], ["failed"])
            self.assertEqual(list(self.root.iterdir()), [self.root / "report.json"])

    def test_duplicate_json(self):
        path = self.root / "duplicate.json"
        path.write_text('{"a":1,"a":2}')
        with self.assertRaisesRegex(Error, "duplicate"):
            manifest.read_json(path)

    def test_upstream_fetch_retries_only_transient_503(self):
        url = "https://example.invalid/blob"
        busy = urllib.error.HTTPError(url, 503, "busy", {}, None)
        missing = urllib.error.HTTPError(url, 404, "missing", {}, None)
        with patch("tests.upstream_check.time.sleep"), \
                patch("tests.upstream_check.urllib.request.urlopen", side_effect=[busy, io.BytesIO(b"blob")]):
            self.assertEqual(upstream_check.fetch_blob(url), b"blob")
        for error, count in ((busy, 3), (missing, 1)):
            with patch("tests.upstream_check.time.sleep"), \
                    patch("tests.upstream_check.urllib.request.urlopen", side_effect=error) as fetch, \
                    self.assertRaises(urllib.error.HTTPError):
                upstream_check.fetch_blob(url)
            self.assertEqual(fetch.call_count, count)

    def test_order_and_selection(self):
        self.assertEqual([s["id"] for s in manifest.select(self.data, "identity,server")],
                         ["server", "identity"])
        for selection in ("identity", "server", "server,identity,rtl", "server,identity,bad",
                          "identity,server,server"):
            with self.assertRaises(Error):
                manifest.select(self.data, selection)
        minimal = ["server", "identity", "name", "logo"]
        self.assertEqual([s["id"] for s in manifest.device_plan(self.data)], minimal)
        self.assertEqual([s["id"] for s in manifest.device_plan(self.data, "logo,name,identity,server")], minimal)
        for suffix in ("localization", "localization,rtl"):
            self.assertEqual([s["id"] for s in manifest.device_plan(self.data, ",".join(minimal) + "," + suffix)],
                             minimal + suffix.split(","))
        for selection in ("server,identity", "server,identity,name", "server,identity,logo",
                          "server,identity,name,logo,rtl", "server,identity,name,logo,name",
                          "server,identity,name,logo,bad", list(reversed(minimal)), [None]):
            with self.assertRaises(Error):
                manifest.device_plan(self.data, selection)
        with self.assertRaisesRegex(Error, "runtime-verified"):
            manifest.device_plan(self.data, ",".join(minimal + ["localization", "rtl"]), "release")

    def test_incomplete_device_plan_fails_before_dispatch_or_preflight(self):
        steps = manifest.select(self.data, "server,identity")
        with self.assertRaisesRegex(Error, "device patches"):
            builder.build(self.data, steps, None, "development", 1, None)
        with self.assertRaisesRegex(Error, "device patches"):
            github.dispatch(self.data, steps, 1, "development", "hosted")
        result = subprocess.run([sys.executable, "-m", "cli", "build", "--layer", "233", "--runner", "local",
                                 "--patches", "server,identity", "--build-number", "1"], capture_output=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn(b"device patches", result.stderr)

    def test_plan_is_read_only(self):
        result = subprocess.run([sys.executable, "-m", "cli", "plan", "--layer", "233",
                                 "--env-file", str(config.EXAMPLE)], capture_output=True, check=True,
                                env=config.child_env())
        plan = json.loads(result.stdout)
        self.assertIn("CAT_SERVER_HOST", plan["missing"])
        self.assertNotIn("CAT_LOCALIZATION_STRINGS_FILE", plan["missing"])
        self.assertEqual(plan["patches"], ["server", "identity", "name", "logo"])
        self.assertEqual(list(self.root.iterdir()), [])

    def test_missing_inputs_and_invalid_config(self):
        steps = manifest.select(self.data)
        with self.assertRaisesRegex(Error, "CAT_APP_LOGO_FILE"), config.inputs(
                steps, config.EXAMPLE, environ={}, asset_root=self.root):
            pass
        for name, value in (("CAT_APP_BUNDLE_ID", "ph.telegra.Telegraph"),
                            ("CAT_APP_URL_SCHEME", "tg"), ("CAT_SERVER_PORT", "true"),
                            ("CAT_SERVER_HOST", "example.com"), ("CAT_APP_LOGO_FILE", "../logo.png"),
                            ("CAT_SERVER_RSA_SHA256", "abc"), ("CAT_APP_TEAM_ID", '"test"')):
            with self.assertRaisesRegex(Error, name), config.inputs(
                    steps, config.EXAMPLE, environ={name: value}, asset_root=self.root):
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
            with self.assertRaisesRegex(Error, "local changes"):
                workspace.setup_source(self.data)
            self.assertEqual((ref / "versions.json").read_text(), "owner edit")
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

    def test_reuse_only_matching_dependency_with_separate_objects(self):
        ref = self.root / "reference"
        source = self.root / "source"
        path = "deps/test"
        local = ref / path
        local.mkdir(parents=True)
        source.mkdir()
        url = "https://example.invalid/test.git"
        workspace.git(local, "init", "-q")
        workspace.git(local, "remote", "add", "origin", url)
        (local / "file").write_text("upstream")
        workspace.git(local, "add", "file")
        workspace.git(local, "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-m", "fixture")
        sha = workspace.git(local, "rev-parse", "HEAD")
        (local / "file").write_text("owner change")
        workspace.git(source, "init", "-q")
        (source / ".gitmodules").write_text(f'[submodule "test"]\npath = {path}\nurl = {url}\n')
        workspace.git(source, "add", ".gitmodules")
        workspace.git(source, "update-index", "--add", "--cacheinfo", f"160000,{sha},{path}")
        workspace.git(source, "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-m", "fixture")
        workspace.git(local, "remote", "set-url", "origin", "https://example.invalid/other.git")
        workspace.reuse_submodules(source, ref)
        self.assertFalse((source / path).exists())
        workspace.git(local, "remote", "set-url", "origin", url)
        workspace.reuse_submodules(source, ref)
        workspace.git(source, "submodule", "update", "--init", "--recursive")
        self.assertEqual((source / path / "file").read_text(), "upstream")
        self.assertEqual((local / "file").read_text(), "owner change")
        self.assertEqual(workspace.git(source / path, "rev-parse", "HEAD"), sha)
        self.assertEqual(workspace.git(source / path, "remote", "get-url", "origin"), url)
        self.assertFalse((source / path / ".git/objects/info/alternates").exists())

    def test_make_flags(self):
        args = builder.build_command("bazel", self.root / "config.json", "signing", "development", 7, "export")
        self.assertIn(str(self.root / "bazel"), args)
        self.assertIn("debug_arm64", args)
        self.assertIn("--outputBuildArtifactsPath", args)
        self.assertFalse(any("override" in value.lower() for value in args))
        self.assertFalse(set(args) & {"--cacheDir", "--cacheHost", "--disableExtensions"})
        unsigned = builder.build_command("bazel", self.root / "config.json", None, "unsigned", 7, "export")
        self.assertIn("debug_arm64", unsigned)
        self.assertIn("--xcodeManagedCodesigning", unsigned)
        self.assertNotIn("--codesigningInformationPath", unsigned)
        self.assertNotIn("--disableProvisioningProfiles", unsigned)
        self.assertNotIn("--disableExtensions", unsigned)
        with self.assertRaises(Error):
            builder.build_command("bazel", self.root / "config.json", "signing", "unsigned", 7, "export")

    def test_unsigned_plan_is_local_only(self):
        steps = manifest.device_plan(self.data, mode="unsigned")
        self.assertEqual([s["id"] for s in steps], ["server", "identity", "name", "logo"])
        with patch("cli.github.repo") as repo, self.assertRaisesRegex(Error, "local only"):
            github.dispatch(self.data, steps, 1, "unsigned", "hosted")
        repo.assert_not_called()
        with self.assertRaises(Error):
            manifest.device_plan(self.data, "server,identity,name", mode="unsigned")
        result = subprocess.run([sys.executable, "-m", "cli", "plan", "--layer", "233", "--mode",
                                 "unsigned", "--env-file", str(config.EXAMPLE)], capture_output=True,
                                check=True, env=config.child_env())
        plan = json.loads(result.stdout)
        self.assertEqual(plan["mode"], "unsigned")
        self.assertNotIn("CAT_APP_TEAM_ID", plan["missing"])
        self.assertNotIn("CAT_LOCALIZATION_STRINGS_FILE", plan["missing"])
        self.assertIn("CAT_APP_API_HASH", plan["missing"])

    def test_development_profiles_cover_every_target(self):
        app = {"bundle_id": "example.test", "team_id": "TESTTEAM00"}
        profiles = self.root / "profiles"
        profiles.mkdir()
        fingerprint = hashlib.sha1(b"fixture").hexdigest().upper()
        fixtures = {}
        for name in ("", *verification.EXTENSIONS):
            suffix = "." + name if name else ""
            file = profiles / f"test{suffix}.mobileprovision"
            file.touch()
            entitlements = {"application-identifier": "TESTTEAM00.example.test" + suffix,
                            "com.apple.developer.team-identifier": app["team_id"],
                            "com.apple.security.application-groups": ["group.example.test"],
                            "get-task-allow": True}
            if not name:
                entitlements["aps-environment"] = "development"
            fixtures[file] = {"ExpirationDate": datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(days=1),
                              "ProvisionedDevices": ["fixture"], "DeveloperCertificates": [b"fixture"],
                              "Entitlements": entitlements}
        with patch("cli.verification.signing_identities", return_value={fingerprint}), \
                patch("cli.verification.profile", side_effect=fixtures.get):
            verification.check_profiles(self.root, app, "development")
            fixtures[file]["ProvisionedDevices"] = ["other"]
            with self.assertRaisesRegex(Error, "common registered device"):
                verification.check_profiles(self.root, app, "development")
            fixtures[file]["ProvisionedDevices"] = ["fixture"]
            fixtures[file]["DeveloperCertificates"] = [b"other"]
            with self.assertRaisesRegex(Error, "common signing identity"):
                verification.check_profiles(self.root, app, "development")
            file.unlink()
            with self.assertRaisesRegex(Error, "Missing provisioning"):
                verification.check_profiles(self.root, app, "development")

    def test_executable_rejects_simulator_or_wrong_cpu(self):
        for platform, cpu in (("iPhoneSimulator", 0x0100000c), ("iPhoneOS", 0x01000007)):
            plist = {"CFBundleExecutable": "Test", "CFBundleSupportedPlatforms": [platform]}
            archive = io.BytesIO()
            with zipfile.ZipFile(archive, "w") as out:
                out.writestr("Test", struct.pack("<IIII", 0xfeedfacf, cpu, 0, 2))
            with zipfile.ZipFile(archive) as package, self.assertRaises(Error):
                verification.check_executable(package, "", plist)

    def package_fixture(self, unsigned=False):
        app = {"name": "Cat", "bundle_id": "example.test", "url_scheme": "cat-test", "team_id": "TESTTEAM00"}
        info = {"layer": 233, "run_id": "run", "upstream": self.data["upstream"],
                "infrastructure_commit": "a" * 40, "stage": "complete", "exit_code": 0,
                "source_prepared": True, "patches_applied": True, "compiled": True, "ipa_generated": True,
                "versions": self.data["versions"], "configuration": {},
                "input_hashes": {"manifest": config.digest(manifest.LAYERS / "233/cli.json")},
                "patches": [s["id"] for s in manifest.device_plan(self.data)], "status": "verified",
                "signature_verified": True, "build_number": 7, "mode": "development"}
        plist = {"CFBundleIdentifier": app["bundle_id"], "CFBundleDisplayName": "Cat",
                 "CFBundleName": "Cat", "CFBundleShortVersionString": "13.2", "CFBundleVersion": "7",
                 "CFBundleURLTypes": [{"CFBundleURLSchemes": ["cat-test"]}],
                 "CFBundleIcons": {"CFBundlePrimaryIcon": {"CFBundleIconName": "Telegram"}}}
        ipa = self.root / "Cat.ipa"
        executable = struct.pack("<IIII", 0xfeedfacf, 0x0100000c, 0, 2)
        device = {"CFBundleExecutable": "Test", "CFBundleSupportedPlatforms": ["iPhoneOS"]}
        plist.update(device)
        with zipfile.ZipFile(ipa, "w") as archive:
            archive.writestr("Payload/Test.app/Info.plist", plistlib.dumps(plist))
            archive.writestr("Payload/Test.app/Test", executable)
            archive.writestr("Payload/Test.app/Assets.car", b"fixture")
            for ext in (() if unsigned else verification.EXTENSIONS):
                root = f"Payload/Test.app/PlugIns/{ext}.appex/"
                archive.writestr(root + "Info.plist", plistlib.dumps({**device, "CFBundleIdentifier": "example.test." + ext}))
                archive.writestr(root + "Test", executable)
        (self.root / "build.log").write_text("test")
        (self.root / "patch-report.json").write_text(json.dumps([
            {"id": s["id"], "status": "applied", "files": {"file": "a" * 64},
             "script_sha256": config.digest(manifest.LAYERS / "233" / s["script"])}
            for s in manifest.device_plan(self.data)]))
        if unsigned:
            app.pop("team_id")
            info.update(mode="unsigned", status="package-verified", package_verified=True,
                        signature_verified=False, installation_verified=False,
                        connectivity_verified=False, smoke_tests_verified=False)
        return app, info, ipa

    def test_artifact_verification(self):
        app, info, ipa = self.package_fixture()
        verification.checksums(self.root, info)
        with patch("cli.verification.signature") as signature:
            verification.verify(self.root, self.data, "run", app)
            signature.assert_called_once()
            with self.assertRaisesRegex(Error, "Persian"):
                verification.inspect_ipa(ipa, {**info, "patches": info["patches"] + ["localization"]}, app)
            for changes in ({"patches": None}, {"patches": info["patches"][:2]},
                            {"patches": info["patches"] + ["rtl"]}, {"patches": info["patches"] + ["logo"]},
                            {"patches": info["patches"][::-1]}, {"mode": "release"}, {"build_number": True},
                            {"signature_verified": "true"}, {"input_hashes": {}}):
                verification.checksums(self.root, {**info, **changes})
                with self.assertRaises(Error):
                    verification.verify(self.root, self.data, "run", app)
            report = self.root / "patch-report.json"
            original = report.read_text()
            for invalid in ("invalid", {"file": "hash"}):
                entries = json.loads(original)
                entries[0]["files"] = invalid
                report.write_text(json.dumps(entries))
                verification.checksums(self.root, info)
                with self.assertRaisesRegex(Error, "patch report"):
                    verification.verify(self.root, self.data, "run", app)
            report.write_text(original)
            verification.checksums(self.root, info)
            with self.assertRaisesRegex(Error, "identity"):
                verification.verify(self.root, self.data, "run", {**app, "bundle_id": "other.example"})
            with self.assertRaisesRegex(Error, "metadata"):
                verification.verify(self.root, self.data, "other", app)
            ipa.write_bytes(b"corrupted")
            with self.assertRaisesRegex(Error, "Checksum"):
                verification.verify(self.root, self.data, "run", app)

    def test_unsigned_package_requires_explicit_verification(self):
        app, info, ipa = self.package_fixture(unsigned=True)
        verification.checksums(self.root, info)
        with patch("cli.verification.signature") as signature:
            verification.verify(self.root, self.data, "run", app, expected_mode="unsigned")
            with self.assertRaisesRegex(Error, "signed build"):
                verification.verify(self.root, self.data, "run", app)
            for changes in ({"signature_verified": True}, {"status": "verified"}, {"mode": "development"},
                            {"installation_verified": True}, {"package_verified": False}):
                verification.checksums(self.root, {**info, **changes})
                with self.assertRaises(Error):
                    verification.verify(self.root, self.data, "run", app, expected_mode="unsigned")
            signature.assert_not_called()
        original = ipa.read_bytes()
        for name in ("PlugIns/Test.appex/Info.plist", "embedded.mobileprovision", "_CodeSignature/CodeResources"):
            ipa.write_bytes(original)
            with zipfile.ZipFile(ipa, "a") as archive:
                archive.writestr("Payload/Test.app/" + name, b"fixture")
            verification.checksums(self.root, info)
            with self.assertRaisesRegex(Error, "Unsigned package"):
                verification.verify(self.root, self.data, "run", app, expected_mode="unsigned")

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
