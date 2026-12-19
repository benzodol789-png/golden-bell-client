"""Hermetic local HUD continuity, native click-through and transparency tests."""
import ctypes
import unittest
from unittest.mock import Mock, patch

import activity_overlay
from activity_overlay import ActivityOverlay, _WindowsPlatform, countdown_text, overlay_geometry


class Model:
    def __init__(self):
        self.active = True
        self.connected = True
        self.deadline = 555.0
        self.real_deadline = 560.0

    def view(self, now):
        return {"active": self.active, "activity": "ปวดน้อย", "remaining": self.deadline - now,
                "real_remaining": self.real_deadline - now, "connected": self.connected}

    def clear(self):
        self.active = False


class ActivityOverlayTests(unittest.TestCase):
    def setUp(self):
        self.now = 200.0
        self.model = Model()
        self.root, self.background, self.window = Mock(), Mock(), Mock()
        self.root.after.return_value = "tick"
        self.native = Mock()
        self.native.placement.return_value = ((0, 0, 1920, 1040), 1.0)
        self.native.configure.return_value = self.native.show.return_value = True
        for target, value in (("tk.Toplevel", Mock(side_effect=(self.background, self.window))),
                              ("tk.Canvas", Mock(side_effect=lambda *a, **k: Mock())),
                              ("_WindowsPlatform", Mock(return_value=self.native)),
                              ("sys.platform", "win32"), ("time.monotonic", lambda: self.now)):
            guard = patch("activity_overlay." + target, value)
            guard.start()
            self.addCleanup(guard.stop)
        self.hud = ActivityOverlay(self.root, self.model)
        self.addCleanup(self.hud.close)

    def test_timer_runs_without_input_or_focus_and_separate_alpha(self):
        self.hud.refresh()
        self.assertTrue(self.hud.visible)
        self.assertEqual(self.hud.display_text, "05:55")
        self.now += 1
        self.hud.refresh()
        self.assertEqual(self.hud.display_text, "05:54")
        for window in (self.background, self.window):
            window.focus_set.assert_not_called()
            window.focus_force.assert_not_called()
            window.grab_set.assert_not_called()
            window.lift.assert_not_called()
        self.native.configure.assert_any_call(self.background, alpha=0.20)
        self.native.configure.assert_any_call(self.window, alpha=1.0, color_key=activity_overlay.TRANSPARENT)

    def test_idle_ticks_do_not_keep_hiding_windows(self):
        self.model.active = False
        for window in (self.background, self.window):
            window.withdraw.reset_mock()
        for _ in range(10):
            self.hud.refresh()
        for window in (self.background, self.window):
            window.withdraw.assert_not_called()
        self.model.active = True
        self.hud.refresh()
        self.model.active = False
        self.hud.refresh()
        self.hud.refresh()
        for window in (self.background, self.window):
            window.withdraw.assert_called_once()

    def test_redraws_only_changed_content_and_repaints_after_resize(self):
        with patch('activity_overlay.draw_caption') as caption, \
                patch('activity_overlay.draw_segments') as segments:
            self.hud.refresh()
            self.assertEqual(caption.call_count, 2)
            segments.assert_called_once()
            caption.reset_mock()
            segments.reset_mock()
            self.now += 1
            self.hud.refresh()
            caption.assert_not_called()
            segments.assert_called_once()
            segments.reset_mock()
            self.model.connected = False
            self.hud.refresh()
            self.assertEqual(caption.call_args.args[0], self.hud.detail)
            caption.assert_called_once()
            segments.assert_not_called()
            caption.reset_mock()
            self.now += 1
            self.native.placement.return_value = ((0, 0, 1920, 1040), 1.5)
            self.hud.refresh()
            self.assertEqual(caption.call_count, 2)
            segments.assert_called_once()

    def test_missing_malformed_or_failed_poll_keeps_latched_timer(self):
        self.hud.refresh()
        for index, value in enumerate((None, {}, {"active": True, "remaining": float("nan")},
                                       {"active": True, "remaining": None}), 1):
            self.now = 200 + index
            with patch.object(self.model, "view", return_value=value):
                self.hud.refresh()
            self.assertTrue(self.hud.visible)
            self.assertEqual(self.hud.display_text, f"05:{55-index:02d}")
            self.assertIn("รอเชื่อมต่อ", self.hud.detail.create_text.call_args.kwargs["text"])
        self.now = 205
        with patch.object(self.model, "view", side_effect=RuntimeError("offline")):
            self.hud.refresh()
        self.assertTrue(self.hud.visible)
        self.assertEqual(self.hud.display_text, "05:50")

    def test_disconnected_state_keeps_running_and_explicit_return_hides(self):
        self.hud.refresh()
        self.now = 201
        self.model.connected = False
        self.hud.refresh()
        self.assertEqual(self.hud.display_text, "05:54")
        self.assertTrue(self.hud.visible)
        self.model.active = False
        self.hud.refresh()
        self.assertFalse(self.hud.visible)
        self.assertIsNone(self.hud.last_view)
        with patch.object(self.model, "view", return_value=None):
            self.hud.refresh()
        self.assertFalse(self.hud.visible)

    def test_red_at_ninety_and_negative_clock_keeps_running(self):
        for remaining, text, color in ((90.1, "01:31", activity_overlay.NORMAL_COLOR),
                                       (90, "01:30", activity_overlay.WARNING_COLOR),
                                       (0, "00:00", activity_overlay.WARNING_COLOR),
                                       (-1, "-00:01", activity_overlay.WARNING_COLOR),
                                       (-61, "-01:01", activity_overlay.WARNING_COLOR)):
            self.now = self.model.deadline - remaining
            self.hud.refresh()
            self.assertTrue(self.hud.visible)
            self.assertEqual(self.hud.display_text, text)
            self.assertEqual(self.hud.counter.create_polygon.call_args.kwargs["fill"], color)
        self.now = self.model.deadline + 1
        self.hud.refresh()
        self.assertEqual(self.hud.detail.create_text.call_args.kwargs["text"], "ครบเวลาบนนาฬิกา")

    def test_unknown_remaining_and_outlined_captions(self):
        with patch.object(self.model, "view", return_value={"active": True, "remaining": None}):
            self.hud.refresh()
        self.assertEqual(self.hud.display_text, "--:--")
        for canvas in (self.hud.heading, self.hud.detail):
            calls = canvas.create_text.call_args_list
            self.assertGreater(len(calls), 1)
            self.assertTrue(all(c.kwargs["fill"] == "#0D1522" for c in calls[:-1]))

    def test_transient_monitor_or_move_failure_does_not_hide_visible_clock(self):
        self.hud.refresh()
        self.native.placement.return_value = None
        self.native.show.return_value = False
        self.now += 1
        self.hud.refresh()
        self.assertTrue(self.hud.visible)
        self.assertEqual(self.hud.display_text, "05:54")
        self.assertEqual(self.window.withdraw.call_count, 1)  # Constructor only.

    def test_unsafe_native_initialization_does_not_show_blocking_fallback(self):
        self.native.configure.return_value = False
        self.hud.refresh()
        self.assertFalse(self.hud.visible)
        self.window.deiconify.assert_not_called()
        self.hud._tick()
        self.assertEqual(self.root.after.call_count, 2)

    def test_partial_initial_show_failure_hides_both_layers(self):
        self.native.show.side_effect = (True, False)
        self.hud.refresh()
        self.assertFalse(self.hud.visible)
        self.assertEqual(self.background.withdraw.call_count, 2)
        self.assertEqual(self.window.withdraw.call_count, 2)

    def test_workarea_dpi_repositions_and_close_cancels_once(self):
        self.hud.refresh()
        self.native.placement.return_value = ((-1920, 0, 0, 1040), 1.5)
        self.now += 1
        self.hud.refresh()
        self.assertEqual(self.hud.geometry, (429, 192, -456, 821))
        self.hud.close()
        self.hud.close()
        self.root.after_cancel.assert_called_once_with("tick")
        self.window.destroy.assert_called_once()
        self.background.destroy.assert_called_once()


class NativePlacementTests(unittest.TestCase):
    def test_geometry_stays_in_workarea(self):
        for rectangle, scale in (((0, 0, 1920, 1040), 1), ((-1920, 0, 0, 1040), 1.5),
                                 ((0, -1080, 1280, 0), 2), ((0, 0, 100, 80), 4)):
            width, height, x, y = overlay_geometry(rectangle, scale)
            self.assertGreater(width, 0)
            self.assertGreater(height, 0)
            self.assertGreaterEqual(x, rectangle[0])
            self.assertGreaterEqual(y, rectangle[1])
            self.assertLessEqual(x + width, rectangle[2])
            self.assertLessEqual(y + height, rectangle[3])

    def test_native_styles_preserve_noactivate_clickthrough_and_alpha(self):
        api = Mock()
        api.GetWindowLongPtrW.return_value = api.SetWindowLongPtrW.return_value = 0x40000
        api.GetAncestor.return_value = 42
        api.SetLayeredWindowAttributes.return_value = api.SetWindowPos.return_value = 1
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
            api.SetLayeredWindowAttributes.assert_called_with(42, 0, 51, 2)
            self.assertTrue(native.configure(window, alpha=1.0, color_key=activity_overlay.TRANSPARENT))
            api.SetLayeredWindowAttributes.assert_called_with(42, 0x030201, 255, 3)
            self.assertTrue(native.show(window, (268, 104, 1600, 900)))
            self.assertTrue(api.SetWindowPos.call_args.args[-1] & 0x10)

    def test_segments_and_negative_long_clock_fit_canvas(self):
        canvas = Mock()
        for text in ("05:55", "-1439:55", "--:--"):
            canvas.reset_mock()
            activity_overlay.draw_segments(canvas, text, activity_overlay.NORMAL_COLOR, 286, 64)
            self.assertTrue(canvas.create_polygon.called)
            for call in canvas.create_polygon.call_args_list:
                self.assertTrue(all(0 <= value <= (286 if index % 2 == 0 else 64)
                                    for index, value in enumerate(call.args)))
        self.assertEqual(countdown_text(None), "--:--")
        self.assertEqual(countdown_text(-0.001), "-00:01")


if __name__ == "__main__":
    unittest.main()
