from __future__ import annotations

import ctypes
import threading
from ctypes import wintypes

import mss
import numpy as np
import win32gui


class ScreenCapture:
    """Thread-safe screen capture wrapper for Windows + mss.

    Supports three modes:
    1) monitor-center fixed square capture
    2) game-window-center fixed square capture
    3) whole game-window client-area capture that follows resolution changes

    The mss instance must be created and used from the same thread.
    """

    def __init__(
        self,
        size: int | None = 320,
        monitor_idx: int = 1,
        hwnd: int | None = None,
        use_window_center: bool = False,
        use_window_full: bool = False,
    ):
        self.size = None if size is None else int(size)
        self.monitor_idx = int(monitor_idx)
        self.hwnd = int(hwnd) if hwnd is not None else None
        self.use_window_center = bool(use_window_center)
        self.use_window_full = bool(use_window_full)
        self._tls = threading.local()
        self._last_region = None
        self._warned_window_fallback = False

        with mss.mss() as sct:
            if self.monitor_idx < 1 or self.monitor_idx >= len(sct.monitors):
                self.monitor_idx = 1
                print("[Capture] Invalid monitor index, fallback to primary monitor (index=1).")

        self.scale_factor = self._get_monitor_dpi_scale(self.monitor_idx)
        print(f"[Capture] Monitor {self.monitor_idx} DPI scale: {self.scale_factor:.3f}")
        if self.use_window_full:
            mode = 'window-full'
        elif self.use_window_center:
            mode = 'window-center'
        else:
            mode = 'monitor-center'
        print(f"[Capture] Mode: {mode}, size={self.size}")

    def set_window_handle(self, hwnd: int | None):
        self.hwnd = int(hwnd) if hwnd is not None else None

    def _get_monitor_dpi_scale(self, monitor_idx: int) -> float:
        try:
            shcore = ctypes.WinDLL("shcore", use_last_error=True)
            try:
                shcore.SetProcessDpiAwareness(2)
            except Exception:
                pass

            monitor_handle = self._get_monitor_handle(monitor_idx)
            if not monitor_handle:
                return 1.0

            dpi_x = wintypes.UINT()
            dpi_y = wintypes.UINT()
            shcore.GetDpiForMonitor(
                monitor_handle,
                0,
                ctypes.byref(dpi_x),
                ctypes.byref(dpi_y),
            )
            return dpi_x.value / 96.0
        except Exception as e:
            print(f"[Capture] DPI query failed: {e}, fallback scale=1.0")
            return 1.0

    def _get_monitor_handle(self, monitor_idx: int):
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        MONITORENUMPROC = ctypes.WINFUNCTYPE(
            wintypes.BOOL,
            wintypes.HMONITOR,
            wintypes.HDC,
            wintypes.LPRECT,
            wintypes.LPARAM,
        )

        monitors = []

        def callback(monitor, dc, rect, lparam):
            monitors.append(monitor)
            return True

        user32.EnumDisplayMonitors(None, None, MONITORENUMPROC(callback), 0)
        return monitors[monitor_idx - 1] if 0 <= monitor_idx - 1 < len(monitors) else None

    def _get_sct(self):
        sct = getattr(self._tls, 'sct', None)
        if sct is None:
            self._tls.sct = mss.mss()
            sct = self._tls.sct
        return sct

    def _monitor_region(self) -> dict[str, int]:
        if self.size is None or self.size <= 0:
            raise RuntimeError('monitor-center capture requires a positive size')
        with mss.mss() as sct:
            if self.monitor_idx < 1 or self.monitor_idx >= len(sct.monitors):
                self.monitor_idx = 1
            m = sct.monitors[self.monitor_idx]
            cx = int(m['left'] + (m['width'] // 2))
            cy = int(m['top'] + (m['height'] // 2))
        half = self.size // 2
        return {
            'left': int(cx - half),
            'top': int(cy - half),
            'width': int(self.size),
            'height': int(self.size),
        }

    def _window_client_metrics(self):
        if self.hwnd is None:
            return None
        try:
            hwnd = int(self.hwnd)
        except Exception:
            return None
        if not win32gui.IsWindow(hwnd) or win32gui.IsIconic(hwnd):
            return None

        client_rect = win32gui.GetClientRect(hwnd)
        client_w = int(client_rect[2] - client_rect[0])
        client_h = int(client_rect[3] - client_rect[1])
        if client_w <= 0 or client_h <= 0:
            return None
        client_left, client_top = win32gui.ClientToScreen(hwnd, (0, 0))
        return hwnd, int(client_left), int(client_top), int(client_w), int(client_h)

    def _window_region_center(self) -> dict[str, int] | None:
        if self.size is None or self.size <= 0:
            raise RuntimeError('window-center capture requires a positive size')
        metrics = self._window_client_metrics()
        if metrics is None:
            return None
        _, client_left, client_top, client_w, client_h = metrics
        if client_w < self.size or client_h < self.size:
            raise RuntimeError(
                f'Game client too small for center capture: client={client_w}x{client_h}, required={self.size}x{self.size}'
            )

        center_x = int(client_left + (client_w // 2))
        center_y = int(client_top + (client_h // 2))
        half = self.size // 2

        left = int(center_x - half)
        top = int(center_y - half)
        left = max(int(client_left), min(left, int(client_left + client_w - self.size)))
        top = max(int(client_top), min(top, int(client_top + client_h - self.size)))

        return {
            'left': left,
            'top': top,
            'width': int(self.size),
            'height': int(self.size),
        }

    def _window_region_full(self) -> dict[str, int] | None:
        metrics = self._window_client_metrics()
        if metrics is None:
            return None
        _, client_left, client_top, client_w, client_h = metrics
        return {
            'left': int(client_left),
            'top': int(client_top),
            'width': int(client_w),
            'height': int(client_h),
        }

    def _resolve_region(self) -> dict[str, int]:
        region = None
        if self.use_window_full:
            region = self._window_region_full()
            if region is None and not self._warned_window_fallback:
                print('[Capture] Window handle unavailable, fallback to monitor-center capture.')
                self._warned_window_fallback = True
        elif self.use_window_center:
            region = self._window_region_center()
            if region is None and not self._warned_window_fallback:
                print('[Capture] Window handle unavailable, fallback to monitor-center capture.')
                self._warned_window_fallback = True

        if region is None:
            region = self._monitor_region()

        if region != self._last_region:
            print(
                f"[Capture] Region: top={region['top']}, left={region['left']}, "
                f"size={region['width']}x{region['height']}"
            )
            self._last_region = dict(region)
        return region

    def grab(self) -> np.ndarray:
        sct = self._get_sct()
        region = self._resolve_region()
        img = sct.grab(region)
        bgra = np.frombuffer(img.raw, dtype=np.uint8).reshape((img.height, img.width, 4))
        return np.ascontiguousarray(bgra[:, :, :3])

    def close(self):
        sct = getattr(self._tls, 'sct', None)
        if sct is not None:
            try:
                sct.close()
            except Exception:
                pass
            self._tls.sct = None


if __name__ == '__main__':
    capture = ScreenCapture(size=320, monitor_idx=1)
    frame = capture.grab()
    print(f'[Capture] Frame shape: {frame.shape}')
