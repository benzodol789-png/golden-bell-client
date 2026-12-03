"""Hermetic HUD lifecycle, placement, and no-activation native flags."""
import ctypes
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
        self.root, self.background, self.window = Mock(), Mock(), Mock()
        self.root.after.return_value = "tick"
        self.native = Mock()
        self.native.placement.return_value = ((0, 0, 1920, 1040), 1.0)
        self.native.configure.return_value = self.native.show.return_value = True
        for target, value in (("tk.Toplevel", Mock(side_effect=(self.background, self.window))),
                              ("tk.Canvas", Mock(side_effect=lambda *a, **k: Mock())),
                              ("_WindowsPlatform", Mock(return_value=self.native)), ("time.monotonic", lambda: self.now)):
            guard = patch.object(activity_overlay, target, value) if "." not in target else patch("activity_overlay." + target, value)
            guard.start()
            self.addCleanup(guard.stop)
        self.hud = ActivityOverlay(self.root, self.model)
        self.addCleanup(self.hud.close)

    def test_timer_updates_without_opening_focus_or_input_controls(self):
        self.hud.receive(payload(), 200)
        self.assertTrue(self.hud.visible)
        self.assertEqual(self.hud.display_text, "05:55")
        self.assertTrue(self.hud.counter.create_polygon.called)
        self.assertEqual(self.hud.counter.create_polygon.call_args.kwargs["fill"], activity_overlay.NORMAL_COLOR)
        self.now = 201
        self.hud.refresh()
        self.assertEqual(self.hud.display_text, "05:54")
        for window in (self.background, self.window):
            window.focus_set.assert_not_called()
            window.focus_force.assert_not_called()
            window.grab_set.assert_not_called()
            window.lift.assert_not_called()
        self.native.configure.assert_any_call(self.background, alpha=activity_overlay.ALPHA)
        self.native.configure.assert_any_call(self.window, alpha=1.0, color_key=activity_overlay.TRANSPARENT)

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
                self.window.withdraw.assert_called()
                self.background.withdraw.assert_called()

    def test_clock_calibration_replaces_syncing_text_without_new_event(self):
        self.clock.reset()
        self.hud.receive(payload(), 200)
        self.assertEqual(self.hud.display_text, "--:--")
        self.assertIn("เทียบเวลา", self.hud.detail.create_text.call_args.kwargs["text"])
        self.clock.sample(1001, 201, 201)
        self.now = 201
        self.hud.refresh()
        self.assertEqual(self.hud.display_text, "05:54")

    def test_both_captions_have_dark_outline_under_their_opaque_light_text(self):
        self.hud.receive(payload(), 200)
        for canvas, expected in ((self.hud.heading, "ปวดน้อย"), (self.hud.detail, "เหลือเวลา")):
            calls = canvas.create_text.call_args_list
            self.assertGreater(len(calls), 1)
            foreground = calls[-1]
            self.assertEqual(foreground.kwargs["text"], expected)
            self.assertNotEqual(foreground.kwargs["fill"], activity_overlay.TRANSPARENT)
            self.assertTrue(all(call.kwargs["text"] == expected and
                                call.kwargs["fill"] not in (foreground.kwargs["fill"], activity_overlay.TRANSPARENT)
                                for call in calls[:-1]))

    def test_amber_starts_at_visual_ninety_but_red_waits_for_real_overdue(self):
        for elapsed, text, color in ((264.999, "01:31", activity_overlay.NORMAL_COLOR),
                                     (265, "01:30", activity_overlay.WARNING_COLOR),
                                     (355, "00:00", activity_overlay.WARNING_COLOR),
                                     (360, "00:00", activity_overlay.WARNING_COLOR),
                                     (360.001, "00:00", activity_overlay.OVERDUE_COLOR)):
            with self.subTest(elapsed=elapsed):
                self.now = 200 + elapsed
                self.clock.sample(1000 + elapsed, self.now, self.now)
                self.hud.receive(payload(elapsed), self.now)
                self.assertEqual(self.hud.display_text, text)
                self.assertEqual(self.hud.counter.create_polygon.call_args.kwargs["fill"], color)

    def test_native_style_failure_keeps_hud_hidden_and_tick_reschedules(self):
        self.native.configure.return_value = False
        self.hud.receive(payload(), 200)
        self.window.deiconify.assert_not_called()
        self.assertFalse(self.hud.visible)
        self.hud._tick()
        self.assertEqual(self.root.after.call_count, 2)

    def test_partial_native_show_failure_hides_both_layers(self):
        self.native.show.side_effect = (True, False)
        self.hud.receive(payload(), 200)
        self.assertFalse(self.hud.visible)
        self.background.deiconify.assert_called_once()
        self.window.deiconify.assert_called_once()
        for window in (self.background, self.window):
            self.assertEqual(window.withdraw.call_count, 2)

    def test_foreground_style_failure_never_shows_background_alone(self):
        self.native.configure.side_effect = (True, False)
        self.hud.receive(payload(), 200)
        self.assertFalse(self.hud.visible)
        self.native.show.assert_not_called()
        self.window.deiconify.assert_not_called()
        self.background.deiconify.assert_not_called()

    def test_unsupported_color_key_stays_hidden_without_breaking_the_client(self):
        for platform, fails in (("linux", False), ("win32", True)):
            with self.subTest(platform=platform):
                background, foreground = Mock(), Mock()
                activity_overlay.tk.Toplevel.side_effect = (background, foreground)
                def attributes(name, *values):
                    if fails and name == "-transparentcolor":
                        raise activity_overlay.tk.TclError("unsupported color key")
                foreground.attributes.side_effect = attributes
                with patch.object(activity_overlay.sys, "platform", platform):
                    hud = ActivityOverlay(self.root, self.model)
                try:
                    hud.receive(payload(), 200)
                    self.assertFalse(hud.visible)
                    foreground.deiconify.assert_not_called()
                    background.deiconify.assert_not_called()
                    if platform != "win32":
                        self.assertFalse(any(call.args[0] == "-transparentcolor"
                                             for call in foreground.attributes.call_args_list))
                finally:
                    hud.close()

    def test_workarea_dpi_change_repositions_and_close_cancels_exact_timer(self):
        self.hud.receive(payload(), 200)
        self.native.placement.return_value = ((-1920, 0, 0, 1040), 1.5)
        self.now = 201
        self.hud.refresh()
        self.assertEqual(self.hud.geometry, (429, 192, -456, 821))
        for window in (self.background, self.window):
            self.native.show.assert_any_call(window, self.hud.geometry)
        self.hud.close()
        self.hud.close()
        self.root.after_cancel.assert_called_once_with("tick")
        self.window.destroy.assert_called_once()
        self.background.destroy.assert_called_once()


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
            api.SetLayeredWindowAttributes.assert_called_with(42, 0, round(activity_overlay.ALPHA * 255), 2)
            self.assertTrue(native.configure(window, alpha=1.0, color_key=activity_overlay.TRANSPARENT))
            api.SetLayeredWindowAttributes.assert_called_with(42, 0x030201, 255, 3)
            self.assertTrue(native.show(window, (268, 104, 1600, 900)))
            self.assertTrue(api.SetWindowPos.call_args.args[-1] & 0x10)

    def test_segment_geometry_fits_long_quotas_and_only_draws_lit_segments(self):
        canvas = Mock()
        for text in ("05:55", "1439:55", "--:--"):
            with self.subTest(text=text):
                canvas.reset_mock()
                activity_overlay.draw_segments(canvas, text, activity_overlay.NORMAL_COLOR, 286, 64)
                self.assertTrue(canvas.create_polygon.called)
                for call in canvas.create_polygon.call_args_list:
                    self.assertTrue(all(0 <= value <= (286 if index % 2 == 0 else 64)
                                        for index, value in enumerate(call.args)))
                    self.assertEqual(call.kwargs["fill"], activity_overlay.NORMAL_COLOR)
                    self.assertNotEqual(call.kwargs["outline"], call.kwargs["fill"])


if __name__ == "__main__":
    unittest.main()
