import copy
import hashlib
import io
import os
import plistlib
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from cli import __main__, builder, manifest, toolchain, workspace
from cli.manifest import Error


class Toolchain(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.data = manifest.load(233)
        self.version = self.data["versions"]["xcode"]
        self.work = self.root / ".work"
        self.work.mkdir()
        self.start(patch.object(workspace, "ROOT", self.root))
        self.start(patch.object(workspace, "WORK", self.work))
        self.start(patch.dict(os.environ, {"HOME": str(self.root), "PATH": os.environ["PATH"],
                                         "CAT_APP_API_HASH": "private", "XCODES_PASSWORD": "private",
                                         "GH_TOKEN": "private"}, clear=True))

    def start(self, mock):
        self.addCleanup(mock.stop)
        return mock.start()

    def xcode(self, name, version):
        app = self.root / "Applications" / name
        developer = app / "Contents/Developer"
        developer.mkdir(parents=True)
        (app / "Contents/Info.plist").write_bytes(plistlib.dumps(
            {"CFBundleIdentifier": "com.apple.dt.Xcode", "CFBundleShortVersionString": version}))
        return developer

    def select(self, path=None, allow=False, *, sdk=True, first_launch=True):
        actual, issues = {"experimental": False}, []

        def command(args, *, env):
            selected = Path(env.get("DEVELOPER_DIR", self.active))
            self.assertNotIn("XCODES_PASSWORD", env)
            self.assertNotIn("CAT_APP_API_HASH", env)
            if args == ["xcode-select", "-p"]:
                return str(selected)
            if args == ["xcodebuild", "-version"]:
                return "Xcode " + toolchain.xcode_version(selected)
            if args == ["xcodebuild", "-showsdks"]:
                return "-sdk iphoneos27.1" if sdk else "-sdk iphonesimulator27.1"
            if args == ["xcodebuild", "-checkFirstLaunchStatus"]:
                if not first_launch:
                    raise Error("first launch pending")
                return ""
            self.fail(args)

        with patch("cli.toolchain.installations", return_value=sorted(
                (self.root / "Applications").glob("*.app/Contents/Developer"))), \
                patch("cli.workspace.command", side_effect=command):
            toolchain.select_xcode(self.version, actual, issues, path, allow)
        return actual, issues

    def test_exact_version_wins_over_misleading_name(self):
        self.active = self.xcode("Xcode27.1.app", "27.3")
        exact = self.xcode("Renamed.app", self.version)
        actual, issues = self.select()
        self.assertFalse(issues)
        self.assertEqual(actual["developer_dir"], str(exact))
        self.assertEqual(actual["selection"], "automatic")
        self.assertEqual(len(actual["installed_xcode"]), 2)
        self.assertFalse(actual["experimental"])
        self.version = "28.0"
        self.assertTrue(self.select()[1])

    def test_explicit_selection_and_experimental_override(self):
        self.active = self.xcode("Active.app", self.version)
        other = self.xcode("Other.app", "27.3")
        os.environ["DEVELOPER_DIR"] = str(other)
        actual, issues = self.select()
        self.assertEqual(actual["xcode"], "27.3")
        self.assertTrue(issues)
        actual, issues = self.select(allow=True)
        self.assertFalse(issues)
        self.assertTrue(actual["experimental"])
        actual, issues = self.select(self.active.parent.parent, allow=True)
        self.assertFalse(issues)
        self.assertFalse(actual["experimental"])
        self.assertEqual(actual["selection"], "--xcode-path")
        self.assertTrue(self.select(self.root / "missing.app", allow=True)[1])

    def test_sdk_and_first_launch_remain_required(self):
        self.active = self.xcode("Xcode.app", self.version)
        self.assertIn("SDK", self.select(sdk=False, allow=True)[1][0])
        self.assertIn("first launch", self.select(first_launch=False, allow=True)[1][0])

    def test_experimental_choice_with_only_command_line_tools_active(self):
        self.active = self.root / "CommandLineTools"
        app = self.xcode("Other.app", "27.3").parent.parent
        actual, issues = self.select()
        self.assertTrue(issues)
        with patch("builtins.input", side_effect=["4", "1"]), redirect_stdout(io.StringIO()):
            path, allow = toolchain.choose_xcode(self.version, actual, None)
        self.assertEqual(path, app)
        self.assertTrue(allow)
        self.assertTrue(self.select(path, allow)[0]["experimental"])

    def test_unsigned_build_rejected_in_generic_ci_before_dispatch(self):
        args = __main__.parser().parse_args(["build", "--layer", "233", "--mode", "unsigned",
                                             "--runner", "local", "--build-number", "1"])
        with patch.dict(os.environ, {"CI": "true"}), patch("cli.builder.build") as build, \
                self.assertRaisesRegex(Error, "outside CI"):
            __main__.run(args)
        build.assert_not_called()

    def test_override_rejected_for_release_ci_and_remote(self):
        for mode, runner in (("release", "local"), ("development", "github")):
            with self.assertRaisesRegex(Error, "Experimental"):
                toolchain.check_override(True, mode, runner)
        for name in ("CI", "GITHUB_ACTIONS"):
            with patch.dict(os.environ, {name: "true"}), self.assertRaisesRegex(Error, "Experimental"):
                toolchain.check_override(True, "unsigned")
        with self.assertRaises(Error):
            builder.build_command("bazel", self.work / "settings.json", "profiles", "release", 1, "out",
                                  experimental=True)

    def test_bazel_staging_and_reuse(self):
        payload = b"synthetic binary"
        data = copy.deepcopy(self.data)
        data["versions"]["bazel"] = "9.3.1:" + hashlib.sha256(payload).hexdigest()
        path = toolchain.bazel_path(data)

        def command(args, *, env):
            self.assertNotIn("GH_TOKEN", env)
            self.assertNotIn("CAT_APP_API_HASH", env)
            if args[0] == "curl":
                self.assertEqual(args[-1], "https://github.com/bazelbuild/bazel/releases/download/9.3.1/" + path.name)
                Path(args[args.index("--output") + 1]).write_bytes(payload)
                return ""
            self.assertEqual(args[1:], ["--version"])
            self.assertTrue(os.access(args[0], os.X_OK))
            return "bazel 9.3.1"

        with patch("cli.workspace.command", side_effect=command) as call:
            toolchain.install_bazel(data)
            inode = path.stat().st_ino
            toolchain.install_bazel(data)
            self.assertEqual(path.stat().st_ino, inode)
            self.assertEqual([x.args[0][0] for x in call.call_args_list].count("curl"), 1)
        path.write_bytes(b"invalid")
        with patch("cli.workspace.command") as call, self.assertRaisesRegex(Error, "SHA-256"):
            toolchain.install_bazel(data)
        call.assert_not_called()
        self.assertEqual(path.read_bytes(), b"invalid")

    def test_interrupted_download_and_bad_hash_are_never_executed(self):
        for failure in (KeyboardInterrupt, Error, None):
            def download(args, *, env):
                self.assertEqual(args[0], "curl")
                Path(args[args.index("--output") + 1]).write_bytes(b"incomplete")
                if failure:
                    raise failure()
            with patch("cli.workspace.command", side_effect=download) as call, \
                    self.assertRaises(failure or Error):
                toolchain.install_bazel(self.data)
            call.assert_called_once()
            self.assertFalse(list(self.work.iterdir()))

    def test_archive_and_download_use_unprivileged_native_tool(self):
        archive = self.root / "owner.xip"
        archive.write_bytes(b"fixture")
        for supplied in (archive, None):
            def native(args):
                self.assertIn("--no-superuser", args)
                self.assertNotIn("--select", args)
                self.assertIn("apple", args)
                if supplied:
                    copy_path = Path(args[args.index("--path") + 1])
                    self.assertNotEqual(copy_path, archive)
                    copy_path.unlink()
                stage = Path(args[args.index("--directory") + 1])
                (stage / "Xcode.app/Contents/Developer").mkdir(parents=True)
                (stage / "Xcode.app/Contents/Info.plist").write_bytes(plistlib.dumps(
                    {"CFBundleIdentifier": "com.apple.dt.Xcode", "CFBundleShortVersionString": self.version}))

            with patch("cli.toolchain.shutil.which", return_value="/fixture/xcodes"), \
                    patch("cli.workspace.command", return_value="--no-superuser"), \
                    patch("cli.toolchain.native", side_effect=native):
                app = toolchain.install_xcode(self.version, supplied)
                self.assertEqual(toolchain.xcode_version(toolchain.developer_dir(app)), self.version)
                with self.assertRaisesRegex(Error, "occupied"):
                    toolchain.install_xcode(self.version, supplied)
                app.rename(self.root / ("archived.app" if supplied else "downloaded.app"))
            self.assertEqual(archive.read_bytes(), b"fixture")

    def test_native_failure_does_not_capture_authentication(self):
        with patch("sys.stdin.isatty", return_value=True), patch("sys.stdout.isatty", return_value=True), \
                patch("cli.toolchain.subprocess.run", return_value=subprocess.CompletedProcess([], 1)) as run, \
                self.assertRaisesRegex(Error, "authentication"):
            toolchain.native(["xcodes", "install", self.version])
        self.assertEqual(set(run.call_args.kwargs), {"env", "cwd"})
        self.assertNotIn("private", run.call_args.kwargs["env"].values())
        with patch("cli.toolchain.shutil.which", return_value=None), \
                self.assertRaisesRegex(Error, "Homebrew unavailable"):
            toolchain.choose_xcode(self.version, {"xcodes": False}, self.root / "archive.aea")
        with patch("cli.toolchain.shutil.which", return_value="/fixture/brew"), \
                patch("cli.toolchain.confirm", return_value=False), patch("cli.toolchain.native") as native, \
                self.assertRaisesRegex(Error, "Skipped"):
            toolchain.choose_xcode(self.version, {"xcodes": False}, self.root / "archive.aea")
        native.assert_not_called()
        with patch("sys.stdin.isatty", return_value=True), patch("sys.stdout.isatty", return_value=True), \
                patch("cli.toolchain.subprocess.run", side_effect=PermissionError), \
                self.assertRaisesRegex(Error, "permissions"):
            toolchain.native(["xcodes", "install", self.version])

    def test_dry_run_and_noninteractive_setup(self):
        actual = {"architecture": "arm64", "macos": self.data["versions"]["macos"], "python": "3.12",
                  "free_gib": 20, "brew": False, "xcodes": False, "bazel_checksum_verified": False,
                  "bazel_status": "missing", "xcode_status": "missing"}
        with patch("cli.workspace.toolchain", return_value=(self.work / "bazel", actual, ["Missing Xcode"])), \
                patch("cli.workspace.source_state", return_value=("missing", 0)), \
                patch("cli.workspace.locked") as lock, patch("cli.workspace.setup_source") as source, \
                patch("cli.toolchain.install_bazel") as bazel, patch("cli.toolchain.native") as native, \
                patch("builtins.input", side_effect=AssertionError("Unexpected prompt")), \
                patch("cli.config.inputs", side_effect=AssertionError("Unexpected product inputs")), \
                redirect_stdout(io.StringIO()) as output:
            for flag in ("--dry-run", "--non-interactive"):
                args = __main__.parser().parse_args(["setup", "--layer", "233", flag])
                if flag == "--dry-run":
                    __main__.run(args)
                else:
                    with self.assertRaisesRegex(Error, "approval"):
                        __main__.run(args)
            self.assertIn(self.version, output.getvalue())
            self.assertNotIn("private", output.getvalue())
            lock.assert_not_called()
            source.assert_not_called()
            bazel.assert_not_called()
            native.assert_not_called()
            self.assertFalse(list(self.work.iterdir()))

    def test_ready_setup_reuses_everything(self):
        actual = {"architecture": "arm64", "macos": self.data["versions"]["macos"], "python": "3.12",
                  "free_gib": 20, "brew": False, "xcodes": False, "bazel_checksum_verified": True,
                  "bazel_status": "ready", "xcode_status": "ready"}
        with patch("cli.workspace.toolchain", return_value=(self.work / "bazel", actual, [])), \
                patch("cli.workspace.source_state", return_value=("ready", 12)), \
                patch("cli.workspace.locked") as lock, patch("cli.toolchain.native") as native, \
                patch("builtins.input", side_effect=AssertionError("Unexpected prompt")), \
                redirect_stdout(io.StringIO()):
            args = __main__.parser().parse_args(["setup", "--layer", "233", "--non-interactive"])
            __main__.run(args)
            __main__.run(args)
            lock.assert_not_called()
            native.assert_not_called()

    def test_ci_downloads_only_authorized_public_dependencies(self):
        actual = {"architecture": "arm64", "macos": self.data["versions"]["macos"], "python": "3.12",
                  "free_gib": 20, "brew": True, "xcodes": True, "bazel_checksum_verified": False,
                  "bazel_status": "missing", "xcode_status": "incompatible"}
        args = __main__.parser().parse_args(["setup", "--layer", "233", "--non-interactive", "--allow-downloads"])
        with patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}), \
                patch("cli.workspace.toolchain", return_value=(self.work / "bazel", actual, ["Missing Xcode"])), \
                patch("cli.workspace.source_state", return_value=("missing", 0)), \
                patch("cli.workspace.setup_source") as source, patch("cli.toolchain.install_bazel") as bazel, \
                patch("cli.toolchain.native") as native, patch("builtins.input", side_effect=AssertionError), \
                redirect_stdout(io.StringIO()), self.assertRaisesRegex(Error, "Missing Xcode"):
            __main__.run(args)
        source.assert_called_once_with(self.data)
        bazel.assert_called_once_with(self.data)
        native.assert_not_called()

    def test_setup_reuses_initialized_git_objects(self):
        with patch("cli.workspace.source_state", return_value=("ready", 12)), \
                patch("cli.workspace.git") as git:
            workspace.setup_source(self.data)
            git.assert_not_called()
        with patch("cli.workspace.source_state", side_effect=[("missing", 0), ("ready", 12), ("ready", 12)]), \
                patch("cli.workspace.canonical_submodule", return_value=self.root / "Telegram-iOS"), \
                patch("cli.workspace.git") as git:
            workspace.setup_source(self.data)
            git.assert_called_once_with(self.root, "submodule", "update", "--init", "--checkout", "--", "Telegram-iOS")

    def test_interactive_setup_skips_product_configuration(self):
        with patch("builtins.input", side_effect=["233", "setup"]), redirect_stdout(io.StringIO()):
            self.assertEqual(__main__.interactive(), ["setup", "--layer", "233"])
