"""Cross-platform and OS/system-touching tests for steam-mass-launch-ops-setter."""

import importlib.util
from importlib.machinery import SourceFileLoader
import os
from os import path as op
import platform
import sys
import tempfile
import unittest
from unittest import mock

import vdf


REPO_ROOT = op.abspath(op.join(op.dirname(__file__), ".."))
APP_PATH = op.join(REPO_ROOT, "steam_mass_launch_ops_setter.py")
DARWIN_STEAM_DIR = "~/Library/Application Support/Steam"
LINUX_STEAM_DIR = "~/.steam/steam"
WINDOWS_STEAM_DIR = r"C:\Program Files (x86)\Steam"
TEST_USER_ID = "12345"
TEST_USER_NAME = "TestUser"


class FakeVar:
    """Minimal stand-in for tkinter variables used by launch-option writes."""

    def __init__(self, value=None):
        self._value = value

    def get(self):
        return self._value

    def set(self, value):
        self._value = value


class FakeProcess:
    """Mock psutil process that records terminate/wait without touching the OS."""

    def __init__(self, name):
        self._name = name
        self.terminated = False
        self.waited = False

    def name(self):
        return self._name

    def terminate(self):
        self.terminated = True

    def wait(self):
        self.waited = True
        return 0


class DummyWindow:
    """Stand-in for MainWindow during Steam process detection tests."""

    def __init__(self):
        self.found_steam = False
        self.destroyed = False

    def destroy(self):
        self.destroyed = True


def load_app_module(module_name):
    """Load the application module from the repository source file."""

    loader = SourceFileLoader(module_name, APP_PATH)
    spec = importlib.util.spec_from_loader(module_name, loader)
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    loader.exec_module(module)
    return module


def expected_default_steam_dir(system_name):
    """Return the expanded default Steam directory for a platform name."""

    mapping = {
        "Linux": LINUX_STEAM_DIR,
        "Windows": WINDOWS_STEAM_DIR,
        "Darwin": DARWIN_STEAM_DIR,
        }
    return op.expanduser(mapping[system_name])


def write_stub_localconfig(steam_dir, user_id, user_name, apps):
    """Write a stub Steam userdata tree under steam_dir and return the VDF path."""

    config_dir = op.join(steam_dir, "userdata", user_id, "config")
    os.makedirs(config_dir, exist_ok=True)
    config_path = op.join(config_dir, "localconfig.vdf")
    payload = {
        "UserLocalConfigStore": {
            "friends": {
                user_id: {
                    "name": user_name,
                    },
                },
            "Software": {
                "Valve": {
                    "Steam": {
                        "apps": apps,
                        },
                    },
                },
            },
        }
    with open(config_path, "w", encoding="utf-8") as handle:
        vdf.dump(payload, handle, pretty=True)
    return config_path


def make_config_window(app_module):
    """Build a MainWindow instance without starting Tk or the real GUI."""

    window = app_module.MainWindow.__new__(app_module.MainWindow)
    window.user_datas = {}
    window.user_local_ids = {}
    window.user_choice = FakeVar("")
    window.statistics = FakeVar("No user selected")
    window.overwrite = FakeVar(False)
    window.launch_options = FakeVar("")
    return window


def gui_smoke_supported():
    """Return True when a Tk smoke test can run safely on this host."""

    if platform.system() == "Linux" and not os.environ.get("DISPLAY"):
        return False
    try:
        import tkinter as tk
        root = tk.Tk()
        root.withdraw()
        root.update_idletasks()
        root.destroy()
    except Exception:
        return False
    return True


def stop_mainloop(window):
    """Replace Tk.mainloop so GUI construction can finish without blocking."""

    window.update_idletasks()


class SteamPathResolutionTests(unittest.TestCase):
    """Default Steam directory resolution and STEAM_DIR overrides."""

    def test_default_steam_dir_matches_current_platform(self):
        env = os.environ.copy()
        env.pop("STEAM_DIR", None)
        with mock.patch.dict(os.environ, env, clear=True):
            module = load_app_module("steam_ops_default_platform")

        expected = expected_default_steam_dir(platform.system())
        self.assertEqual(module.DEFAULT_STEAM_DIR, expected)
        self.assertEqual(module.STEAM_DIR, expected)
        self.assertEqual(module.USERDATA_DIR, op.join(expected, "userdata"))
        self.assertFalse(module.DEFAULT_STEAM_DIR.startswith("~"))

    def test_darwin_default_steam_dir_is_expanded(self):
        env = os.environ.copy()
        env.pop("STEAM_DIR", None)
        with mock.patch.dict(os.environ, env, clear=True):
            with mock.patch("platform.system", return_value="Darwin"):
                module = load_app_module("steam_ops_darwin_default")

        expected = op.expanduser(DARWIN_STEAM_DIR)
        self.assertEqual(module.DEFAULT_STEAM_DIR, expected)
        self.assertEqual(
            module.DEFAULT_STEAM_DIR,
            op.join(op.expanduser("~"), "Library", "Application Support", "Steam"),
            )
        self.assertTrue(op.isabs(module.DEFAULT_STEAM_DIR))
        self.assertNotIn("~", module.DEFAULT_STEAM_DIR)

        if platform.system() == "Darwin":
            live = load_app_module("steam_ops_darwin_live")
            self.assertEqual(live.DEFAULT_STEAM_DIR, expected)

    def test_steam_dir_environment_override(self):
        override = op.join(tempfile.gettempdir(), "steam-mass-launch-ops-override")
        with mock.patch.dict(os.environ, {"STEAM_DIR": override}):
            module = load_app_module("steam_ops_steam_dir_override")

        self.assertEqual(module.STEAM_DIR, override)
        self.assertEqual(module.USERDATA_DIR, op.join(override, "userdata"))
        self.assertNotEqual(module.STEAM_DIR, module.DEFAULT_STEAM_DIR)


class SteamConfigFileTests(unittest.TestCase):
    """Read and modify a stub localconfig.vdf in a temporary directory."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.steam_dir = self.temp_dir.name
        self.apps = {
            "440": {},
            "570": {"LaunchOptions": "-old-option"},
            }
        self.config_path = write_stub_localconfig(
            self.steam_dir,
            TEST_USER_ID,
            TEST_USER_NAME,
            self.apps,
            )
        self.real_home = op.expanduser("~")
        self.real_userdata = op.join(
            expected_default_steam_dir(platform.system()),
            "userdata",
            )
        self.module = load_app_module("steam_ops_config_" + op.basename(self.steam_dir))
        self.module.STEAM_DIR = self.steam_dir
        self.module.USERDATA_DIR = op.join(self.steam_dir, "userdata")
        self.window = make_config_window(self.module)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_config_path_stays_inside_temp_steam_dir(self):
        path = self.window.get_config_file_path(TEST_USER_ID)
        self.assertEqual(path, self.config_path)
        self.assertTrue(path.startswith(self.steam_dir))
        self.assertFalse(path.startswith(self.real_userdata))

    def test_load_user_config_reads_stub_vdf(self):
        self.window.load_user_config(TEST_USER_ID)
        self.assertEqual(self.window.user_local_ids[TEST_USER_NAME], TEST_USER_ID)
        loaded_apps = self.window.user_datas[TEST_USER_ID][
            "UserLocalConfigStore"]["Software"]["Valve"]["Steam"]["apps"]
        self.assertIn("440", loaded_apps)
        self.assertEqual(loaded_apps["570"]["LaunchOptions"], "-old-option")

    def test_set_launch_options_writes_stub_vdf_without_touching_home(self):
        home_marker = op.join(self.real_home, ".steam-mass-launch-ops-ci-marker")
        self.assertFalse(op.exists(home_marker))

        self.window.load_user_config(TEST_USER_ID)
        self.window.user_choice.set(TEST_USER_NAME)
        self.window.launch_options.set("-new-option")
        self.window.overwrite.set(True)

        with mock.patch.object(self.module.mb, "showinfo") as showinfo:
            with mock.patch.object(self.module.mb, "showerror") as showerror:
                self.window.set_launch_options()

        showerror.assert_not_called()
        showinfo.assert_called_once()

        with open(self.config_path, encoding="utf-8") as handle:
            written = vdf.load(handle)
        written_apps = written["UserLocalConfigStore"]["Software"]["Valve"]["Steam"]["apps"]
        self.assertEqual(written_apps["440"]["LaunchOptions"], "-new-option")
        self.assertEqual(written_apps["570"]["LaunchOptions"], "-new-option")
        self.assertTrue(self.config_path.startswith(self.steam_dir))
        self.assertFalse(op.exists(home_marker))
        if op.exists(self.real_userdata):
            self.assertFalse(self.config_path.startswith(self.real_userdata))


class SteamProcessDetectionTests(unittest.TestCase):
    """psutil Steam detection and shutdown using mocked processes only."""

    def setUp(self):
        self.module = load_app_module("steam_ops_process_detection")
        self.window = DummyWindow()

    def run_exit_check(self, processes, consent=True):
        with mock.patch.object(self.module.psutil, "process_iter", return_value=processes):
            with mock.patch.object(self.module.mb, "askyesno", return_value=consent) as askyesno:
                with mock.patch.object(self.module.mb, "showerror") as showerror:
                    self.module.MainWindow.consensual_steam_exit(self.window)
        return askyesno, showerror

    def test_no_steam_process_leaves_found_steam_false(self):
        other = FakeProcess("Finder")
        askyesno, showerror = self.run_exit_check([other])
        self.assertFalse(self.window.found_steam)
        self.assertFalse(other.terminated)
        askyesno.assert_not_called()
        showerror.assert_not_called()

    def test_linux_steam_process_is_detected_and_terminated_with_consent(self):
        steam = FakeProcess("steam")
        askyesno, showerror = self.run_exit_check([FakeProcess("bash"), steam], consent=True)
        self.assertTrue(self.window.found_steam)
        self.assertTrue(steam.terminated)
        self.assertTrue(steam.waited)
        askyesno.assert_called_once()
        showerror.assert_not_called()

    def test_windows_steam_exe_process_is_detected(self):
        steam = FakeProcess("Steam.exe")
        self.run_exit_check([steam], consent=True)
        self.assertTrue(self.window.found_steam)
        self.assertTrue(steam.terminated)
        self.assertTrue(steam.waited)

    def test_macos_steam_osx_process_is_detected_and_terminated_with_consent(self):
        steam = FakeProcess("steam_osx")
        askyesno, showerror = self.run_exit_check([FakeProcess("loginwindow"), steam], consent=True)
        self.assertTrue(self.window.found_steam)
        self.assertTrue(steam.terminated)
        self.assertTrue(steam.waited)
        askyesno.assert_called_once()
        showerror.assert_not_called()

    def test_macos_steam_osx_name_match_is_case_insensitive(self):
        steam = FakeProcess("Steam_OSX")
        self.run_exit_check([steam], consent=True)
        self.assertTrue(self.window.found_steam)
        self.assertTrue(steam.terminated)

    def test_declining_steam_shutdown_exits_without_terminating(self):
        steam = FakeProcess("steam_osx")
        with mock.patch.object(self.module.psutil, "process_iter", return_value=[steam]):
            with mock.patch.object(self.module.mb, "askyesno", return_value=False):
                with mock.patch.object(self.module.mb, "showerror") as showerror:
                    with self.assertRaises(SystemExit) as raised:
                        self.module.MainWindow.consensual_steam_exit(self.window)

        self.assertEqual(raised.exception.code, 1)
        self.assertTrue(self.window.found_steam)
        self.assertTrue(self.window.destroyed)
        self.assertFalse(steam.terminated)
        self.assertFalse(steam.waited)
        showerror.assert_called_once()


@unittest.skipUnless(
    gui_smoke_supported(),
    "Tk GUI smoke test skipped on headless Linux without DISPLAY",
    )
class GuiSmokeTests(unittest.TestCase):
    """Construct the Tk main window against a stub Steam tree."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.steam_dir = self.temp_dir.name
        write_stub_localconfig(
            self.steam_dir,
            TEST_USER_ID,
            TEST_USER_NAME,
            {"440": {}},
            )
        self.module = load_app_module("steam_ops_gui_smoke")
        self.module.STEAM_DIR = self.steam_dir
        self.module.USERDATA_DIR = op.join(self.steam_dir, "userdata")

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_main_window_builds_with_stub_userdata(self):
        with mock.patch.object(self.module.psutil, "process_iter", return_value=[]):
            with mock.patch.object(self.module.MainWindow, "mainloop", stop_mainloop):
                window = self.module.MainWindow()

        try:
            self.assertEqual(window.title(), "Steam Launch Options Setter")
            self.assertEqual(window.user_choice.get(), TEST_USER_NAME)
            self.assertIn("games", window.statistics.get())
            self.assertFalse(window.found_steam)
        finally:
            window.destroy()


if __name__ == "__main__":
    unittest.main()
