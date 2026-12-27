import base64
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock, patch

from cli import __main__, builder, ci_signing, config, diagnostics, manifest, workspace
from cli.manifest import Error


def archive(entries):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as output:
        for name, value in entries.items():
            output.writestr(name, value)
    return stream.getvalue()


class Configuration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # A disposable key generated in memory. Only the public half is used as a fixture.
        private = subprocess.check_output(
            ["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048"],
            stderr=subprocess.DEVNULL, env=config.child_env())
        cls.pem = subprocess.check_output(["openssl", "pkey", "-pubout"], input=private,
                                          env=config.child_env())
        der = subprocess.check_output(["openssl", "pkey", "-pubin", "-outform", "DER"],
                                      input=cls.pem, env=config.child_env())
        cls.env = {
            "CAT_SERVER_HOST": "192.0.2.44", "CAT_SERVER_PORT": "30001", "CAT_SERVER_DC_ID": "2",
            "CAT_SERVER_RSA_SHA256": hashlib.sha256(der).hexdigest(),
            "CAT_APP_BUNDLE_ID": "example.private.client", "CAT_APP_TEAM_ID": "TESTTEAM00",
            "CAT_APP_API_ID": "123456", "CAT_APP_API_HASH": "a1" * 16, "CAT_APP_URL_SCHEME": "test-client",
        }
        cls.encoded = base64.b64encode(cls.pem).decode()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.env_file = self.root / ".env"
        self.env_file.touch(mode=0o600)
        self.data = manifest.load(233)
        self.steps = manifest.select(self.data, "server,identity")
        self.key = self.root / "config/server_rsa_public_key.pem"
        self.key.parent.mkdir()
        self.key.write_bytes(self.pem)

    def test_local_and_environment_only(self):
        workspace.command(["git", "init", "-q"], self.root)
        (self.root / ".gitignore").write_text(".env\n")
        self.env_file.write_text("\n".join(f"{k}={v}" for k, v in self.env.items()))
        with patch.object(config, "ROOT", self.root):
            with config.inputs(self.steps, environ={}, asset_root=self.root) as (local, files, missing):
                self.assertFalse(missing)
                self.assertEqual(files["rsa_public_key_file"], self.key)
                self.assertEqual(local["server"]["port"], 30001)
                self.assertEqual(local["app"]["api_id"], 123456)
            self.env_file.write_text("bad dotenv")
            with config.inputs(self.steps, environ={**self.env, "GITHUB_ACTIONS": "true"},
                               asset_root=self.root) as (ci, _, _):
                self.assertEqual(ci, local)

    def test_precedence_and_empty_override(self):
        self.env_file.write_text("CAT_SERVER_PORT=12\nCAT_SERVER_HOST=192.0.2.9\n")
        with config.inputs(self.steps, self.env_file, environ=self.env, asset_root=self.root) as (data, _, _):
            self.assertEqual(data["server"]["host"], self.env["CAT_SERVER_HOST"])
            self.assertEqual(data["server"]["port"], 30001)
        with self.assertRaisesRegex(Error, "CAT_SERVER_PORT"), config.inputs(
                self.steps, self.env_file, environ={**self.env, "CAT_SERVER_PORT": ""}, asset_root=self.root):
            pass

    def test_dotenv_is_data(self):
        self.env_file.write_text('  # comment\nCAT_APP_NAME="A # B = C" # comment\n'
                                 "CAT_APP_API_HASH='$(touch marker) $CAT_APP_NAME # = '\n"
                                 r'CAT_SERVER_HOST="first\"second\\third"' + "\n")
        values = config.dotenv(self.env_file)
        self.assertEqual(values["CAT_APP_NAME"], "A # B = C")
        self.assertEqual(values["CAT_APP_API_HASH"], "$(touch marker) $CAT_APP_NAME # = ")
        self.assertEqual(values["CAT_SERVER_HOST"], 'first"second\\third')
        for line in ("bad", "CAT_OTHER=secret", "CAT_APP_NAME='secret", "CAT_APP_NAME=x\nCAT_APP_NAME=secret",
                     'CAT_APP_NAME="secret" unexpected', "CAT_SERVER_HOST=secret\0"):
            self.env_file.write_text(line)
            with self.assertRaises(Error) as err:
                config.dotenv(self.env_file)
            self.assertNotIn("secret", str(err.exception))

    def test_dotenv_permissions_and_git_visibility(self):
        self.env_file.write_text("CAT_APP_NAME=PrivateFixture\n")
        with patch.object(config, "ROOT", self.root):
            for mode in (0o640, 0o604, 0o666):
                self.env_file.chmod(mode)
                with self.assertRaisesRegex(Error, "chmod 600") as err, config.inputs(self.steps, environ={}):
                    pass
                self.assertNotIn("PrivateFixture", str(err.exception))
                self.assertEqual(self.env_file.stat().st_mode & 0o777, mode)
            self.env_file.chmod(0o600)
            workspace.command(["git", "init", "-q"], self.root)
            (self.root / ".gitignore").write_text(".env\nconfig/\n")
            custom = self.root / "private-input"
            custom.write_bytes(self.env_file.read_bytes())
            custom.chmod(0o600)
            with self.assertRaisesRegex(Error, "untracked and ignored"), config.inputs(self.steps, custom):
                pass
            ignored = self.key.parent / "settings"
            custom.rename(ignored)
            self.assertEqual(config.dotenv(ignored)["CAT_APP_NAME"], "PrivateFixture")
            workspace.command(["git", "add", "-f", "--", "config/settings"], self.root)
            with self.assertRaisesRegex(Error, "untracked and ignored"), config.inputs(self.steps, ignored):
                pass
            alias = self.root / "alias.env"
            alias.symlink_to(self.env_file)
            with self.assertRaises(Error):
                config.dotenv(alias)

    def test_example_cannot_act_as_a_private_file(self):
        self.env_file.write_text("CAT_APP_NAME=PrivateFixture\n")
        with patch.object(config, "EXAMPLE", self.env_file), self.assertRaisesRegex(Error, "incomplete"), \
                config.inputs(self.steps, self.env_file):
            pass

    def test_optional_fields_and_invalid_values(self):
        # Use the tracked template instead of the developer's private .env.
        env = {**self.env, "CAT_LOCALIZATION_STRINGS_FILE": "../bad", "CAT_APP_LOGO_FILE": "bad"}
        with config.inputs(self.steps, config.EXAMPLE, environ=env, asset_root=self.root) as (_, files, _):
            self.assertEqual(set(files), {"rsa_public_key_file"})
        for key in ("CAT_LOCALIZATION_STRINGS_FILE", "CAT_APP_LOGO_FILE"):
            with self.assertRaisesRegex(Error, key), config.inputs(
                    manifest.select(self.data, "server,identity,name,logo,localization"),
                    config.EXAMPLE, environ={**self.env, key: "../bad"}, asset_root=self.root):
                pass
        for key, bad in (("CAT_APP_API_ID", "-1"), ("CAT_SERVER_DC_ID", "0"), ("CAT_SERVER_PORT", "65536"),
                         ("CAT_APP_API_HASH", "invalid"), ("CAT_APP_TEAM_ID", "bad"), ("CAT_SERVER_HOST", "::1")):
            with self.assertRaisesRegex(Error, key), config.inputs(
                    self.steps, config.EXAMPLE, environ={**self.env, key: bad}, asset_root=self.root):
                pass

    def test_key_sources_and_cleanup(self):
        env = {**self.env, config.KEY_FILE: "", config.KEY_B64: self.encoded}
        with config.inputs(self.steps, config.EXAMPLE, environ=env) as (_, files, _):
            path = files["rsa_public_key_file"]
            self.assertEqual(path.read_bytes(), self.pem)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(path.parent.stat().st_mode & 0o777, 0o700)
        self.assertFalse(path.exists())
        with self.assertRaisesRegex(RuntimeError, "failed"), config.inputs(
                self.steps, config.EXAMPLE, environ=env) as (_, files, _):
            path = files["rsa_public_key_file"]
            raise RuntimeError("failed")
        self.assertFalse(path.exists())
        for bad in ({config.KEY_FILE: "config/test.pem"}, {config.KEY_B64: "invalid!"},
                    {"CAT_SERVER_RSA_SHA256": "0" * 64},
                    {config.KEY_B64: base64.b64encode(b"-----BEGIN " + b"PRIVATE KEY-----\n").decode()}):
            with self.assertRaisesRegex(Error, config.KEY_B64), config.inputs(
                    self.steps, config.EXAMPLE, environ={**env, **bad}):
                pass
        self.assertEqual(self.key.read_bytes(), self.pem)
        with self.assertRaisesRegex(Error, "SHA-256 mismatch"), config.inputs(
                self.steps, config.EXAMPLE, environ={**self.env, "CAT_SERVER_RSA_SHA256": "0" * 64},
                asset_root=self.root):
            pass

    def test_keychain_password_is_not_a_process_argument(self):
        password = "fixture # $ ' \""
        with patch.dict(os.environ, {"CAT_P12_PASSWORD": password}), \
                patch("cli.ci_signing.subprocess.run", return_value=Mock(returncode=0, stdout=b"", stderr=b"")) as run:
            ci_signing.security("import", "fixture.p12", "-P", password)
            self.assertEqual(run.call_args.args[0], ["/usr/bin/security", "-i"])
            self.assertNotIn("CAT_P12_PASSWORD", run.call_args.kwargs["env"])
            run.return_value.stderr = b"import: returned 1"
            with self.assertRaisesRegex(Error, "Keychain operation failed"):
                ci_signing.security("import", "fixture.p12", "-P", password)

    def test_unsigned_inputs_skip_team_only(self):
        steps = manifest.device_plan(self.data, mode="unsigned")
        env = {**self.env, "CAT_APP_TEAM_ID": ""}
        (self.key.parent / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        with config.inputs(steps, config.EXAMPLE, environ=env, asset_root=self.root,
                           mode="unsigned") as (product, assets, missing):
            self.assertFalse(missing)
            self.assertNotIn("team_id", product["app"])
            self.assertNotIn("strings_file", assets)
            path = self.root / "settings.json"
            config.write_build_config(product, path, "unsigned")
            self.assertEqual(json.loads(path.read_text())["team_id"], "")
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        for mode in ("development", "release"):
            with self.assertRaisesRegex(Error, "CAT_APP_TEAM_ID"), config.inputs(
                    steps, config.EXAMPLE, environ=env, asset_root=self.root, mode=mode):
                pass
        with self.assertRaisesRegex(Error, "SHA-256 mismatch"), config.inputs(
                steps, config.EXAMPLE, environ={**env, "CAT_SERVER_RSA_SHA256": "0" * 64},
                asset_root=self.root, mode="unsigned"):
            pass

    def test_unsigned_is_rejected_by_protected_ci(self):
        with patch.dict(os.environ, {"GITHUB_ACTIONS": "true", "CAT_LAYER": "233",
                                     "CAT_MODE": "unsigned"}, clear=True), \
                patch("cli.ci_signing.security") as security, self.assertRaisesRegex(Error, "signed builds"):
            ci_signing.main()
        security.assert_not_called()

    def test_unsigned_doctor_checks_toolchain_without_signing(self):
        args = __main__.parser().parse_args(["doctor", "--layer", "233", "--mode", "unsigned",
                                            "--env-file", str(config.EXAMPLE)])
        with patch("cli.workspace.toolchain", return_value=(workspace.WORK / "bazel", {"macos": "27"}, ["Missing Xcode"])), \
                patch("cli.workspace.source_state", return_value=("ready", 12)), \
                patch("cli.verification.signing_identities") as identities, \
                patch("cli.__main__.show") as show, self.assertRaisesRegex(Error, "prerequisites"):
            __main__.run(args)
        identities.assert_not_called()
        self.assertEqual(show.call_args_list[0].args[0]["toolchain_issues"], ["Missing Xcode"])
        self.assertEqual(show.call_args_list[0].args[0]["signing_issues"], [])
        self.assertNotIn("CAT_APP_TEAM_ID", show.call_args_list[1].args[0]["missing"])

    def test_unsigned_make_failure_cleans_up_without_signing(self):
        steps = manifest.device_plan(self.data, mode="unsigned")
        work = self.root / ".work"
        work.mkdir()
        (self.key.parent / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        inputs = config.inputs(steps, config.EXAMPLE, environ={**self.env, "CAT_APP_TEAM_ID": ""},
                               asset_root=self.root, mode="unsigned")

        def fail(args, source, folder, product, info, *, developer_dir):
            self.assertEqual(developer_dir, "/fixture/Developer")
            self.assertIn("--overrideXcodeVersion", args)
            self.assertIn("--xcodeManagedCodesigning", args)
            self.assertNotIn("--codesigningInformationPath", args)
            settings = Path(args[args.index("--configurationPath") + 1])
            self.assertEqual(json.loads(settings.read_text())["team_id"], "")
            info.update(stage="analysis", exit_code=7)
            return 7

        with patch.object(builder, "ROOT", self.root), patch.object(workspace, "WORK", work), \
                patch.dict(os.environ, {"GITHUB_ACTIONS": "false", "CI": "false"}), \
                patch("cli.workspace.git", side_effect=["", "a" * 40]), \
                patch("cli.workspace.toolchain", return_value=("bazel", {"developer_dir": "/fixture/Developer",
                      "xcode": "27.3", "experimental": True}, [])), \
                patch("cli.workspace.checkout", side_effect=lambda data, source: source.mkdir()), \
                patch("cli.workspace.verify_layer"), patch("cli.patches.apply") as apply, \
                patch("cli.verification.check_profiles") as profiles, patch("cli.verification.signature") as sign, \
                patch("cli.diagnostics.run", side_effect=fail), self.assertRaisesRegex(Error, "Make.py failed"):
            builder.build(self.data, steps, inputs, "unsigned", 1, None, "run", allow=True)
        self.assertEqual(apply.call_args.kwargs["mode"], "unsigned")
        profiles.assert_not_called()
        sign.assert_not_called()
        self.assertEqual(list(work.iterdir()), [])
        info = json.loads((self.root / "build/233/run/build-info.json").read_text())
        self.assertEqual((info["stage"], info["exit_code"]), ("analysis", 7))
        self.assertFalse(info["signature_verified"])
        self.assertFalse(info["package_verified"])
        self.assertEqual(info["toolchain"]["expected_xcode"], self.data["versions"]["xcode"])
        self.assertTrue(info["toolchain"]["experimental"])
        self.assertNotIn("/fixture/Developer", json.dumps(info))
        self.assertNotIn(self.env["CAT_APP_API_HASH"], json.dumps(info))

    def test_security_argument_serialization_and_limits(self):
        line = ci_signing.security_line(["import", "a b", "a'b", 'a"b', "a\\b", "", " $!#;\t"])
        self.assertEqual(line, b'"import" "a b" "a\'b" "a\\"b" "a\\\\b" "" " $!#;\t"\n')
        for args in (["import", "bad\r"], ["import", "bad\n"], ["import", "bad\0"], ["x"] * 33,
                     ["import", "é" * 2048]):
            with self.assertRaises(Error):
                ci_signing.security_line(args)

    def test_cli_redaction(self):
        env = {**config.child_env(), **self.env, config.KEY_B64: self.encoded, "GITHUB_ACTIONS": "true"}
        for command in (["validate"], ["plan", "--layer", "233"], ["doctor", "--layer", "233"]):
            result = subprocess.run([sys.executable, "-m", "cli", *command], capture_output=True,
                                    text=True, env=env)
            self.assertEqual(result.returncode, int(command[0] == "doctor"))
            for value in (self.env["CAT_SERVER_HOST"], self.env["CAT_APP_API_HASH"], self.encoded,
                          self.env["CAT_APP_BUNDLE_ID"], self.env["CAT_APP_TEAM_ID"],
                          self.env["CAT_SERVER_RSA_SHA256"]):
                self.assertNotIn(value, result.stdout + result.stderr)

    def test_preflight_failure_has_evidence(self):
        steps = manifest.device_plan(self.data)
        with patch.object(builder, "ROOT", self.root), self.assertRaisesRegex(Error, "CAT_SERVER_HOST"):
            builder.build(self.data, steps, config.inputs(steps, config.EXAMPLE, environ={}),
                          "development", 1, None, "missing")
        folder = self.root / "build/233/missing"
        info = json.loads((folder / "build-info.json").read_text())
        self.assertEqual((info["status"], info["stage"], info["exit_code"]), ("failed", "configuration", 1))
        self.assertFalse(info["compiled"])
        self.assertFalse((folder / "Cat.ipa").exists())

    def test_private_build_cleanup_on_make_failure(self):
        work = self.root / ".work"
        work.mkdir()
        (self.root / "profiles").mkdir()
        (self.key.parent / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        steps = manifest.device_plan(self.data)

        def make(args, **kwargs):
            self.assertEqual(kwargs["env"]["DEVELOPER_DIR"], "/fixture/Developer")
            self.assertNotIn("--overrideXcodeVersion", args)
            path = Path(args[args.index("--configurationPath") + 1])
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(json.loads(path.read_text())["api_hash"], self.env["CAT_APP_API_HASH"])
            self.assertNotIn("CAT_APP_API_HASH", kwargs["env"])
            self.assertNotIn(self.env["CAT_APP_API_HASH"], args)
            generated = kwargs["cwd"] / "build-input/configuration-repository/variables.bzl"
            generated.parent.mkdir(parents=True)
            generated.write_text(self.env["CAT_APP_API_HASH"])
            (path.parent / "bazel").mkdir()
            output = (f"{kwargs['cwd']}/App.swift:12:3: error: cannot find type 'Widget' in scope\n"
                      "submodules/TelegramCore/Sources/Network/Network.swift:421:7: error: cannot find foo\n"
                      f"error: {self.env['CAT_APP_API_HASH'].upper()} {self.env['CAT_APP_URL_SCHEME'].upper()}\n"
                      f"error: {self.env['CAT_APP_BUNDLE_ID'].upper()}\n"
                      "error: failure [/Users/private/other/path]\n"
                      f"error: {self.env['CAT_APP_API_HASH']} {self.env['CAT_SERVER_HOST']}\n"
                      f"error: {self.root}/private/signing\n"
                      f"error: {self.env['CAT_APP_BUNDLE_ID']} {self.env['CAT_APP_TEAM_ID']}\n"
                      "error: password=private-value\n").encode() + self.pem
            process = Mock(returncode=17, stdout=io.BytesIO(output))
            return nullcontext(process)

        with config.inputs(steps, config.EXAMPLE, environ=self.env, asset_root=self.root) as (product, assets, _):
            with patch.object(builder, "ROOT", self.root), patch.object(workspace, "WORK", work), \
                    patch("cli.workspace.git", side_effect=["", "head"]), \
                    patch("cli.workspace.checkout", side_effect=lambda data, source: source.mkdir()), \
                    patch("cli.workspace.toolchain", return_value=("bazel", {"developer_dir": "/fixture/Developer",
                          "experimental": False}, [])), \
                    patch("cli.workspace.verify_layer"), patch("cli.verification.check_profiles"), \
                    patch("cli.patches.apply", return_value=[]), patch("cli.diagnostics.subprocess.Popen", side_effect=make), \
                    patch("cli.workspace.command", side_effect=Error("shutdown failed")), \
                    patch.dict(os.environ, {**self.env, "GITHUB_ACTIONS": "false"}), \
                    self.assertRaisesRegex(Error, "Make.py failed"):
                builder.build(self.data, steps, nullcontext((product, assets, [])), "development", 1, self.root, "run")
        self.assertEqual(list(work.iterdir()), [])
        folder = self.root / "build/233/run"
        info = json.loads((folder / "build-info.json").read_text())
        self.assertEqual((info["stage"], info["exit_code"]), ("swift", 17))
        self.assertTrue(info["shutdown_failed"])
        self.assertFalse(info["compiled"])
        log = folder / "diagnostics.log"
        self.assertEqual(log.stat().st_mode & 0o777, 0o600)
        self.assertIn("App.swift:12:3: error: cannot find type", log.read_text())
        self.assertIn("Network/Network.swift:421:7: error: cannot find foo", log.read_text())
        self.assertNotIn("/Users/private", log.read_text())
        self.assertNotIn("cannot find type", (folder / "build.log").read_text())
        for file in folder.iterdir():
            self.assertNotIn(str(self.root), file.read_text())
            self.assertNotIn("private-value", file.read_text())
            self.assertNotIn("PUBLIC KEY", file.read_text())
            for value in self.env.values():
                if len(value) >= 8:
                    self.assertNotIn(value.lower(), file.read_text().lower())

    def test_ci_diagnostics_never_export_compiler_text(self):
        info = {}
        with patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}):
            code = diagnostics.run([sys.executable, "-c",
                                    "import sys; print('Test.m:7: error: synthetic', file=sys.stderr); sys.exit(4)"],
                                   self.root, self.root, {}, info)
        self.assertEqual((code, info["stage"]), (4, "objective-c"))
        self.assertFalse((self.root / "diagnostics.log").exists())

    def test_ci_rejects_incomplete_plan_before_secrets(self):
        env = {"GITHUB_ACTIONS": "true", "CAT_LAYER": "233", "CAT_MODE": "development",
               "CAT_PATCHES": "server,identity"}
        with patch.dict(os.environ, env, clear=True), self.assertRaisesRegex(Error, "device patches"):
            ci_signing.main()

    def test_ci_missing_protected_inputs_records_preflight_failure(self):
        env = {"GITHUB_ACTIONS": "true", "CAT_LAYER": "233", "CAT_MODE": "development",
               "GITHUB_RUN_ID": "456", "CAT_NUMBER": "1"}
        with patch.dict(os.environ, env, clear=True), patch.object(builder, "ROOT", self.root), \
                patch("cli.workspace.locked", side_effect=lambda **kwargs: nullcontext()), \
                self.assertRaisesRegex(Error, "Missing protected inputs"):
            ci_signing.main()
        info = json.loads((self.root / "build/233/456/build-info.json").read_text())
        self.assertEqual((info["stage"], info["status"]), ("configuration", "failed"))
        self.assertFalse(info["source_prepared"])

    def test_ci_staging_and_cleanup(self):
        product = archive({"logo.png": b"\x89PNG\r\n\x1a\n"})
        env = {**self.env, config.KEY_B64: self.encoded, "GITHUB_ACTIONS": "true",
               "CAT_LAYER": "233", "CAT_MODE": "development", "CAT_NUMBER": "1", "GITHUB_RUN_ID": "123",
               "CAT_ASSETS_REPO": "example/assets", "CAT_ASSETS_ID": "1", "CAT_ASSETS_SHA256": "test",
               "CAT_ASSETS_TOKEN": "test", "CAT_P12_B64": "test", "CAT_P12_PASSWORD": "test",
               "CAT_PROFILES_B64": base64.b64encode(archive({})).decode(), "RUNNER_TEMP": str(self.root)}
        self.env_file.write_text("invalid dotenv")
        def fail(data, steps, config_data, assets, *args):
            self.assertEqual(assets["rsa_public_key_file"].read_bytes(), self.pem)
            self.assertEqual(config_data["server"]["dc_id"], 2)
            self.assertEqual(steps, manifest.device_plan(data))
            self.assertNotIn("strings_file", assets)
            self.assertFalse((args[0] / "config.json").exists())
            self.assertFalse((args[0] / ".env").exists())
            self.staged = list(assets.values())
            raise RuntimeError("stop before signing")
        with patch.dict(os.environ, env, clear=True), patch.object(config, "ROOT", self.root), \
                patch.object(builder, "ROOT", self.root), \
                patch("cli.workspace.locked", side_effect=lambda **kwargs: nullcontext()), \
                patch("cli.ci_signing.product_assets", return_value=product), \
                patch("cli.ci_signing.sign_and_build", side_effect=fail), self.assertRaisesRegex(RuntimeError, "stop"):
            ci_signing.main()
        self.assertTrue(all(not path.exists() for path in self.staged))

    def test_ignore_contract(self):
        for name in (".env", ".env.production", "private.env", "config/config.json", "key.pem",
                     "signing.p12", "certificate.cer", "device.mobileprovision", "build-input/configuration.json",
                     "build/233/run/build.log", ".work/private/config.json"):
            self.assertEqual(subprocess.run(["git", "check-ignore", "--no-index", "-q", name]).returncode, 0)
        self.assertEqual(subprocess.run(["git", "check-ignore", "--no-index", "-q", ".env.example"]).returncode, 1)


if __name__ == "__main__":
    unittest.main()
