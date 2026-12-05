"""Quiet replacement launches and rollback, with no network or installed EXEs."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

import updater


class QuietStartupDetectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.exe = str(Path(self.temp.name) / "employee.exe")
        Path(self.exe).write_bytes(b"new")
        self.backup = self.exe + ".old-123-1000"
        Path(self.backup).write_bytes(b"old")

    def detect(self, chain, now=1002):
        with patch.object(updater, "current_exe", return_value=self.exe), \
                patch.object(updater.time, "time", return_value=now), \
                patch.object(updater, "_windows_parent_chain", return_value=chain):
            return updater.is_silent_update_launch([])

    def test_first_upgrade_with_live_old_process(self):
        self.assertTrue(self.detect([(555, self.exe, True), (123, self.backup, True)]))

    def test_first_upgrade_after_old_process_exit(self):
        self.assertTrue(self.detect([(555, self.exe, True), (123, None, False)]))

    def test_same_image_direct_parent_is_valid(self):
        self.assertTrue(self.detect([(123, self.exe, True)]))

    def test_normal_manual_launch_is_not_hidden_by_old_file(self):
        self.assertFalse(self.detect([(999, "explorer.exe", True)]))

    def test_wrong_or_reused_parent_pid_does_not_hide_launch(self):
        self.assertFalse(self.detect([(555, self.exe, True), (123, "another.exe", True)]))
        self.assertFalse(self.detect([(555, self.exe, True), (123, None, True)]))

    def test_unrelated_process_in_lineage_rejects_candidate(self):
        self.assertFalse(self.detect([(555, "launcher.exe", True), (123, self.exe, True)]))

    def test_stale_or_future_backup_does_not_hide_launch(self):
        chain = [(123, self.exe, True)]
        self.assertFalse(self.detect(chain, now=1601))
        self.assertFalse(self.detect(chain, now=994))

    def test_only_exact_own_exe_backup_name_matches(self):
        Path(self.backup).rename(self.backup + ".extra")
        self.assertFalse(self.detect([(123, self.exe, True)]))

    def test_explicit_flags_override_backup_and_work_in_source_mode(self):
        with patch.object(updater, "current_exe", return_value=None), \
                patch.object(updater, "_legacy_update_restart") as legacy:
            self.assertFalse(updater.is_silent_update_launch([]))
            self.assertTrue(updater.is_silent_update_launch(["--silent-update"]))
            self.assertFalse(updater.is_silent_update_launch(["--interactive-update"]))
            self.assertFalse(updater.is_silent_update_launch(["--silent-update", "--interactive-update"]))
            legacy.assert_not_called()

    @unittest.skipUnless(os.name == "nt", "Native Windows process ancestry")
    def test_native_parent_pid_and_image_match_without_installation(self):
        # Only the backup filesystem evidence is simulated. Native Toolhelp and
        # QueryFullProcessImageName must recognize this real Python parent.
        code = "\n".join([
            "import os,sys,time; from unittest.mock import patch; import updater",
            "sys.frozen=True",
            "name=os.path.basename(sys.executable)+'.old-'+str(os.getppid())+'-'+str(int(time.time()))",
            "with patch.object(updater.os,'listdir',return_value=[name]), patch.object(updater.os.path,'isfile',return_value=True):",
            "    assert updater.is_silent_update_launch([]), updater._windows_parent_chain()",
            "    assert not updater.is_silent_update_launch(['--interactive-update'])",
            "print('native-parent-proof-ok')",
        ])
        result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                                cwd=Path(updater.__file__).parent, timeout=15,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "native-parent-proof-ok")

    @unittest.skipUnless(os.name == "nt", "Native Windows exited-parent ancestry")
    def test_native_bootloader_chain_after_updater_parent_exits(self):
        # Three harmless Python processes model updater -> bootloader -> app.
        # The updater exits before detection; the live bootloader's recorded
        # parent PID must still prove the replacement. No install files change.
        helper = Path(self.temp.name) / "native_chain.py"
        proof = helper.with_suffix(".proof")
        helper.write_text("\n".join([
            "import os,sys,time,subprocess; from unittest.mock import patch",
            "sys.path.insert(0, os.getcwd()); import updater",
            "role=sys.argv[1]",
            "if role == 'old':",
            "    subprocess.Popen([sys.executable,__file__,'boot',str(os.getpid())], creationflags=subprocess.CREATE_NO_WINDOW)",
            "elif role == 'boot':",
            "    raise SystemExit(subprocess.call([sys.executable,__file__,'app',sys.argv[2]], creationflags=subprocess.CREATE_NO_WINDOW))",
            "else:",
            "    old=int(sys.argv[2]); sys.frozen=True",
            "    for attempt in range(50):",
            "        chain=updater._windows_parent_chain()",
            "        if any(pid==old and not running for pid,path,running in chain): break",
            "        time.sleep(0.1)",
            "    assert len(chain)>=2 and chain[0][2] and chain[1]==(old,None,False), chain",
            "    name=os.path.basename(sys.executable)+'.old-'+str(old)+'-'+str(int(time.time()))",
            "    with patch.object(updater.os,'listdir',return_value=[name]), patch.object(updater.os.path,'isfile',return_value=True):",
            "        assert updater.is_silent_update_launch([]), chain",
            "        assert not updater.is_silent_update_launch(['--interactive-update'])",
            "    from pathlib import Path",
            "    Path(__file__).with_suffix('.proof').write_text('native-exited-updater-proof-ok',encoding='utf-8')",
        ]), encoding="utf-8")
        result = subprocess.run([sys.executable, str(helper), "old"], capture_output=True, text=True,
                                cwd=Path(updater.__file__).parent, timeout=15,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        deadline = time.monotonic() + 10
        while not proof.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue(proof.exists(), "Detached app must prove exited-parent detection")
        self.assertEqual(proof.read_text("utf-8"), "native-exited-updater-proof-ok")


class QuietRestartTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.exe = str(Path(self.temp.name) / "employee.exe")
        self.new = self.exe + ".new-321"
        Path(self.exe).write_bytes(b"old-release")
        Path(self.new).write_bytes(b"new-release")
        self.before, self.failed = Mock(), Mock()
        self.patches = [
            patch.object(updater, "current_exe", return_value=self.exe),
            patch.object(updater.time, "time", return_value=1000),
            patch.object(updater.time, "sleep"),
            patch.object(updater.os, "getpid", return_value=321),
            patch.object(updater, "before_restart", [self.before]),
            patch.object(updater, "restart_failed", [self.failed]),
            patch.object(updater.os, "_exit", side_effect=SystemExit),
        ]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)

    def test_automatic_restart_is_quiet_and_preserves_room_arguments(self):
        args = ["--tray", "--restore-admin-room", "Room A", "--interactive-update"]
        with patch.object(updater, "restart_args", return_value=args), \
                patch.object(updater.subprocess, "Popen") as start, \
                patch.dict(updater.os.environ, {"_PYI_APPLICATION_HOME_DIR": "old", "_MEIPASS2": "old"}):
            start.return_value.poll.return_value = None
            with self.assertRaises(SystemExit):
                updater.apply_and_restart(self.new, silent=True)
        command = start.call_args.args[0]
        self.assertEqual(command, [self.exe, "--tray", "--restore-admin-room", "Room A", "--silent-update"])
        env = start.call_args.kwargs["env"]
        self.assertEqual(env["PYINSTALLER_RESET_ENVIRONMENT"], "1")
        self.assertFalse(any(key.startswith("_PYI_") or key == "_MEIPASS2" for key in env))
        self.before.assert_called_once()
        self.failed.assert_not_called()
        self.assertEqual(Path(self.exe).read_bytes(), b"new-release")

    def test_manual_restart_is_interactive_even_after_quiet_startup(self):
        with patch.object(updater, "restart_args", return_value=["--silent-update"]), \
                patch.object(updater.subprocess, "Popen") as start:
            start.return_value.poll.return_value = None
            with self.assertRaises(SystemExit):
                updater.apply_and_restart(self.new)
        self.assertEqual(start.call_args.args[0], [self.exe, "--interactive-update"])

    def test_spawn_failure_rolls_back_and_restores_runtime_hooks(self):
        with patch.object(updater, "restart_args", None), \
                patch.object(updater.subprocess, "Popen", side_effect=OSError("blocked")):
            with self.assertRaises(OSError):
                updater.apply_and_restart(self.new, silent=True)
        self.assertEqual(Path(self.exe).read_bytes(), b"old-release")
        self.assertEqual(Path(self.new).read_bytes(), b"new-release")
        self.failed.assert_called_once()

    def test_immediate_child_failure_rolls_back(self):
        with patch.object(updater, "restart_args", None), \
                patch.object(updater.subprocess, "Popen") as start:
            start.return_value.poll.return_value = 1
            with self.assertRaises(updater.UpdateError):
                updater.apply_and_restart(self.new, silent=True)
        self.assertEqual(Path(self.exe).read_bytes(), b"old-release")
        self.failed.assert_called_once()


class UpdateFlowTests(unittest.TestCase):
    def setUp(self):
        self.root = Mock()
        self.root.after.side_effect = lambda delay, callback, *args: callback(*args)
        self.status = Mock()
        self.asset = {"url": "https://example.invalid/employee.exe", "size": 3, "sha256": ""}
        major, minor, patch_version = updater.parse_version(updater.APP_VERSION)
        next_version = (major, minor, patch_version + 1)
        self.info = {"version": next_version, "tag": "v" + ".".join(map(str, next_version)), "notes": "New release",
                     "assets": {"golden-bell-employee.exe": self.asset}}
        self.apply = Mock()
        self.download = Mock()
        def inline_thread(*, target, daemon):
            return Mock(start=target)
        patches = [patch.object(updater, "current_exe", return_value="app.exe"),
                   patch.object(updater, "check_latest", return_value=self.info),
                   patch.object(updater, "_preflight"),
                   patch.object(updater, "download", self.download),
                   patch.object(updater, "apply_and_restart", self.apply),
                   patch.object(updater.threading, "Thread", side_effect=inline_thread)]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)

    def test_automatic_and_server_forced_flows_restart_quietly(self):
        for action in (updater.auto_update, updater.force_update):
            with self.subTest(flow=action.__name__):
                self.apply.reset_mock()
                action(self.root, "golden-bell-employee.exe", self.status)
                self.apply.assert_called_once_with("app.exe.new-" + str(os.getpid()), silent=True)

    def test_manual_confirmed_flow_preserves_interactive_restart(self):
        ask, error, info = Mock(return_value=True), Mock(), Mock()
        updater.start_update_flow(self.root, "golden-bell-employee.exe", self.status, ask, error, info)
        self.apply.assert_called_once_with("app.exe.new-" + str(os.getpid()))
        ask.assert_called_once()
        error.assert_not_called()

    def test_manual_declined_flow_does_not_download_or_restart(self):
        updater.start_update_flow(self.root, "golden-bell-employee.exe", self.status,
                                  Mock(return_value=False), Mock(), Mock())
        self.apply.assert_not_called()
        self.download.assert_not_called()


if __name__ == "__main__":
    unittest.main()
