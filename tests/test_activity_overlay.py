"""Hermetic HUD lifecycle, placement, and no-activation native flags."""
import ctypes
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import activity_overlay
from activity_overlay import ActivityOverlay, _WindowsPlatform, overlay_geometry
from activity_countdown import ActivityCountdown
from checkin_countdown import ServerClock
from test_activity_countdown import payload, hidden


class ActivityOverlayTests(unittest.TestCase):
    def setUp(self):
        self.now = 200.0
        self.clock = ServerClock()
        self.clock.sample(1000, 200, 200)
        self.model = ActivityCountdown(self.clock)
        self.root, self.window = Mock(), Mock()
        self.root.after.return_value = "tick"
        self.native = Mock()
        self.native.placement.return_value = ((0, 0, 1920, 1040), 1.0)
        self.native.configure.return_value = self.native.show.return_value = True
        for target, value in (("tk.Toplevel", Mock(return_value=self.window)), ("tk.Label", Mock(side_effect=lambda *a, **k: Mock())),
                              ("_WindowsPlatform", Mock(return_value=self.native)), ("time.monotonic", lambda: self.now)):
            guard = patch.object(activity_overlay, target, value) if "." not in target else patch("activity_overlay." + target, value)
            guard.start()
            self.addCleanup(guard.stop)
        self.hud = ActivityOverlay(self.root, self.model)
        self.addCleanup(self.hud.close)

    def test_timer_updates_without_opening_focus_or_input_controls(self):
        self.hud.receive(payload(), 200)
        self.assertTrue(self.hud.visible)
        self.assertEqual(self.hud.counter.configure.call_args.kwargs["text"], "05:55")
        self.now = 201
        self.hud.refresh()
        self.assertEqual(self.hud.counter.configure.call_args.kwargs["text"], "05:54")
        self.window.focus_set.assert_not_called()
        self.window.focus_force.assert_not_called()
        self.window.grab_set.assert_not_called()
        self.window.lift.assert_not_called()

    def test_return_stale_disconnect_and_route_clear_hide_the_hud(self):
        for operation in ("return", "stale", "disconnect", "route"):
            with self.subTest(operation=operation):
                self.now = 200
                self.hud.clear()
                self.hud.receive(payload(), 200)
                if operation == "return":
                    self.now = 201
                    self.hud.receive(hidden(), 201)
                elif operation == "stale":
                    self.now = 206
                elif operation == "disconnect":
                    self.model.disconnect()
                else:
                    self.hud.clear()
                self.hud.refresh()
                self.assertFalse(self.hud.visible)

    def test_clock_calibration_replaces_syncing_text_without_new_event(self):
        self.clock.reset()
        self.hud.receive(payload(), 200)
        self.assertEqual(self.hud.counter.configure.call_args.kwargs["text"], "--:--")
        self.assertIn("เทียบเวลา", self.hud.detail.configure.call_args.kwargs["text"])
        self.clock.sample(1001, 201, 201)
        self.now = 201
        self.hud.refresh()
        self.assertEqual(self.hud.counter.configure.call_args.kwargs["text"], "05:54")

    def test_native_style_failure_keeps_hud_hidden_and_tick_reschedules(self):
        self.native.configure.return_value = False
        self.hud.receive(payload(), 200)
        self.window.deiconify.assert_not_called()
        self.assertFalse(self.hud.visible)
        self.hud._tick()
        self.assertEqual(self.root.after.call_count, 2)

    def test_workarea_dpi_change_repositions_and_close_cancels_exact_timer(self):
        self.hud.receive(payload(), 200)
        self.native.placement.return_value = ((-1920, 0, 0, 1040), 1.5)
        self.now = 201
        self.hud.refresh()
        self.assertEqual(self.hud.geometry, (402, 156, -429, 857))
        self.native.show.assert_called_with(self.window, self.hud.geometry)
        self.hud.close()
        self.hud.close()
        self.root.after_cancel.assert_called_once_with("tick")
        self.window.destroy.assert_called_once()


class NativePlacementTests(unittest.TestCase):
    def test_geometry_fits_workarea_and_uses_monitor_coordinates(self):
        for rectangle, scale in (((0, 0, 1920, 1040), 1), ((-1920, 0, 0, 1040), 1.5),
                                 ((0, -1080, 1280, 0), 2), ((0, 0, 100, 80), 4)):
            width, height, x, y = overlay_geometry(rectangle, scale)
            self.assertGreater(width, 0)
            self.assertGreater(height, 0)
            self.assertGreaterEqual(x, rectangle[0])
            self.assertGreaterEqual(y, rectangle[1])
            self.assertLessEqual(x + width, rectangle[2])
            self.assertLessEqual(y + height, rectangle[3])

    def test_windows_style_and_show_flags_never_request_activation(self):
        api = Mock()
        api.GetWindowLongPtrW.return_value = 0x40000
        api.SetWindowLongPtrW.return_value = 0x40000
        api.GetAncestor.return_value = 42
        api.SetLayeredWindowAttributes.return_value = 1
        api.SetWindowPos.return_value = 1
        with patch.object(activity_overlay.sys, "platform", "win32"), \
                patch.object(ctypes, "WinDLL", return_value=api, create=True), \
                patch.object(ctypes, "set_last_error", create=True):
            native = _WindowsPlatform()
            window = Mock()
            self.assertTrue(native.configure(window))
            style = api.SetWindowLongPtrW.call_args.args[2]
            for bit in (0x20, 0x08000000, 0x80, 0x80000):
                self.assertTrue(style & bit)
            self.assertFalse(style & 0x40000)
            self.assertTrue(native.show(window, (268, 104, 1600, 900)))
            self.assertTrue(api.SetWindowPos.call_args.args[-1] & 0x10)


if __name__ == "__main__":
    unittest.main()
