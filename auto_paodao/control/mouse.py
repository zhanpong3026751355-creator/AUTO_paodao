import asyncio
import ctypes as ct
from ctypes import wintypes
from enum import IntEnum, IntFlag
import random


# =========================================================
# Win32 API
# =========================================================

kernel32 = ct.WinDLL("kernel32", use_last_error=True)

CreateFileW = kernel32.CreateFileW
CreateFileW.argtypes = [
    ct.c_wchar_p,       # lpFileName
    wintypes.DWORD,     # dwDesiredAccess
    wintypes.DWORD,     # dwShareMode
    wintypes.LPVOID,    # lpSecurityAttributes
    wintypes.DWORD,     # dwCreationDisposition
    wintypes.DWORD,     # dwFlagsAndAttributes
    wintypes.HANDLE,    # hTemplateFile
]
CreateFileW.restype = wintypes.HANDLE

DeviceIoControl = kernel32.DeviceIoControl
DeviceIoControl.argtypes = [
    wintypes.HANDLE,                # hDevice
    wintypes.DWORD,                 # dwIoControlCode
    wintypes.LPVOID,                # lpInBuffer
    wintypes.DWORD,                 # nInBufferSize
    wintypes.LPVOID,                # lpOutBuffer
    wintypes.DWORD,                 # nOutBufferSize
    ct.POINTER(wintypes.DWORD),     # lpBytesReturned
    wintypes.LPVOID,                # lpOverlapped
]
DeviceIoControl.restype = wintypes.BOOL

CloseHandle = kernel32.CloseHandle
CloseHandle.argtypes = [wintypes.HANDLE]
CloseHandle.restype = wintypes.BOOL

QueryDosDeviceW = kernel32.QueryDosDeviceW
QueryDosDeviceW.argtypes = [ct.c_wchar_p, ct.c_wchar_p, wintypes.DWORD]
QueryDosDeviceW.restype = wintypes.DWORD


# =========================================================
# 常量
# =========================================================

GENERIC_WRITE = 0x40000000
FILE_SHARE_READ = 0x00000001
FILE_SHARE_WRITE = 0x00000002
OPEN_EXISTING = 3
SECURITY_ANONYMOUS = 0
INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value


# =========================================================
# 通用枚举
# =========================================================

class BotMouseButton(IntEnum):
    LEFT = 1
    RIGHT = 2
    MIDDLE = 3


class MouseButton(IntFlag):
    NONE = 0
    L_BUTTON = 1 << 0
    R_BUTTON = 1 << 1
    M_BUTTON = 1 << 2
    X_BUTTON1 = 1 << 3
    X_BUTTON2 = 1 << 4
    UNKNOWN_MASK = 0b1110_0000


class KeyboardModifierFlags(IntFlag):
    NONE = 0
    LCTRL = 1 << 0
    LSHIFT = 1 << 1
    LALT = 1 << 2
    LGUI = 1 << 3
    RCTRL = 1 << 4
    RSHIFT = 1 << 5
    RALT = 1 << 6
    RGUI = 1 << 7


# =========================================================
# 键盘映射
# =========================================================

class KeyboardMap:
    @staticmethod
    def keyboard_key_to_usage(key: str) -> int:
        key = key.lower()

        if len(key) == 1 and "a" <= key <= "z":
            return 0x04 + (ord(key) - ord("a"))

        if len(key) == 1 and "1" <= key <= "9":
            return 0x1E + (ord(key) - ord("1"))

        if key == "0":
            return 0x27

        common = {
            "enter": 0x28,
            "esc": 0x29,
            "escape": 0x29,
            "backspace": 0x2A,
            "tab": 0x2B,
            "space": 0x2C,
            "-": 0x2D,
            "=": 0x2E,
            "[": 0x2F,
            "]": 0x30,
            "\\": 0x31,
            ";": 0x33,
            "'": 0x34,
            "`": 0x35,
            ",": 0x36,
            ".": 0x37,
            "/": 0x38,
            "caps_lock": 0x39,
            "f1": 0x3A,
            "f2": 0x3B,
            "f3": 0x3C,
            "f4": 0x3D,
            "f5": 0x3E,
            "f6": 0x3F,
            "f7": 0x40,
            "f8": 0x41,
            "f9": 0x42,
            "f10": 0x43,
            "f11": 0x44,
            "f12": 0x45,
            "insert": 0x49,
            "home": 0x4A,
            "page_up": 0x4B,
            "delete": 0x4C,
            "end": 0x4D,
            "page_down": 0x4E,
            "right": 0x4F,
            "left": 0x50,
            "down": 0x51,
            "up": 0x52,
        }

        if key in common:
            return common[key]

        raise ValueError(f"不支持的按键: {key}")


# =========================================================
# 报告结构
# 与原 C# 保持一致
# =========================================================

class MouseReport(ct.Structure):
    _pack_ = 1
    _fields_ = [
        ("button", ct.c_ubyte),     # offset 0
        ("x", ct.c_byte),           # offset 1
        ("y", ct.c_byte),           # offset 2
        ("wheel", ct.c_ubyte),      # offset 3
        ("unknown_t", ct.c_ubyte),  # offset 4
    ]


class KeyboardReport(ct.Structure):
    _pack_ = 1
    _fields_ = [
        ("modifiers", ct.c_ubyte),      # offset 0
        ("reserved", ct.c_ubyte),       # offset 1
        ("keys", ct.c_ubyte * 6),       # offset 2~7
    ]

    KEYS_LENGTH = 6


# =========================================================
# 工具函数
# =========================================================

def winerr_text(err_code: int) -> str:
    try:
        return ct.FormatError(err_code).strip()
    except Exception:
        return f"WinError {err_code}"


def query_dos_devices() -> list[str]:
    size = 65536
    while True:
        buf = ct.create_unicode_buffer(size)
        ret = QueryDosDeviceW(None, buf, size)
        if ret:
            raw = buf[:ret]
            return [x for x in raw.split("\x00") if x]

        err = ct.get_last_error()
        if err != 122:  # ERROR_INSUFFICIENT_BUFFER
            raise ct.WinError(err)
        size *= 2


def try_open_device(path: str):
    handle = CreateFileW(
        path,
        GENERIC_WRITE,
        FILE_SHARE_READ | FILE_SHARE_WRITE,
        None,
        OPEN_EXISTING,
        SECURITY_ANONYMOUS,
        None,
    )

    if handle and handle != INVALID_HANDLE_VALUE:
        return handle, 0
    return None, ct.get_last_error()


def probe_mouse_ioctl(handle, ioctl_code: int) -> tuple[bool, int]:
    """
    发送全 0 鼠标报告，验证当前设备是否支持目标鼠标 IOCTL
    """
    report = MouseReport()
    report.button = 0
    report.x = 0
    report.y = 0
    report.wheel = 0
    report.unknown_t = 0

    returned = wintypes.DWORD(0)
    ok = DeviceIoControl(
        handle,
        ioctl_code,
        ct.byref(report),
        ct.sizeof(report),
        None,
        0,
        ct.byref(returned),
        None,
    )

    if ok:
        return True, 0
    return False, ct.get_last_error()


def build_candidate_device_paths(
    preferred_names: list[str] | None = None,
    keywords: list[str] | None = None,
) -> list[str]:
    if preferred_names is None:
        preferred_names = [
            r"\\.\MyInputDevice",
            r"\\.\CustomInputDevice",
            r"\\.\VirtualMouse",
            r"\\.\VirtualKeyboard",
            r"\\.\HIDMouse",
            r"\\.\HIDKeyboard",
            r"\\.\BusEnum",
        ]

    if keywords is None:
        keywords = [
            "input",
            "mouse",
            "keyboard",
            "kbd",
            "hid",
            "virtual",
            "busenum",
        ]

    candidates = []
    seen = set()

    for path in preferred_names:
        if path not in seen:
            seen.add(path)
            candidates.append(path)

    try:
        all_names = query_dos_devices()
    except Exception:
        all_names = []

    for dev_name in all_names:
        low = dev_name.lower()
        if any(k in low for k in keywords):
            path = rf"\\.\{dev_name}"
            if path not in seen:
                seen.add(path)
                candidates.append(path)

    return candidates


def print_candidate_devices(
    ioctl_mouse: int,
    preferred_names: list[str] | None = None,
    keywords: list[str] | None = None,
):
    candidates = build_candidate_device_paths(
        preferred_names=preferred_names,
        keywords=keywords,
    )

    print("=== 候选设备路径 ===")
    for p in candidates:
        print(" ", p)

    print("\n=== 打开 + 鼠标 IOCTL Probe ===")
    for p in candidates:
        handle, err = try_open_device(p)
        if not handle:
            print(f"[OPEN_FAIL] {p} -> {err} ({winerr_text(err)})")
            continue

        ok, probe_err = probe_mouse_ioctl(handle, ioctl_mouse)
        if ok:
            print(f"[MATCH] {p} -> 支持鼠标 IOCTL")
        else:
            print(f"[PROBE_FAIL] {p} -> {probe_err} ({winerr_text(probe_err)})")

        CloseHandle(handle)


# =========================================================
# 主设备类
# =========================================================

class CustomIoctlInputDevice:
    # 仍然保留原 C# 里的两个 IOCTL
    IOCTL_BUSENUM_PLAY_MOUSEMOVE = 0x2A2010
    IOCTL_BUSENUM_PLAY_KEYBOARD = 0x2A200C

    def __init__(
        self,
        device_name: str | None = None,
        preferred_names: list[str] | None = None,
        keywords: list[str] | None = None,
        verbose: bool = True,
    ):
        self._device_handle = None
        self._closed = False
        self._button_state = MouseButton.NONE
        self._keyboard = KeyboardReport()
        self.device_name = None
        self.verbose = verbose

        tried: list[tuple[str, str, int]] = []

        if device_name:
            handle, err = try_open_device(device_name)
            if not handle:
                tried.append((device_name, "open", err))
            else:
                ok, probe_err = probe_mouse_ioctl(handle, self.IOCTL_BUSENUM_PLAY_MOUSEMOVE)
                if ok:
                    self._device_handle = handle
                    self.device_name = device_name
                    if self.verbose:
                        print(f"[OK] 已打开并通过 IOCTL 验证: {device_name}")
                    return
                tried.append((device_name, "probe_mouse", probe_err))
                CloseHandle(handle)

        candidates = build_candidate_device_paths(
            preferred_names=preferred_names,
            keywords=keywords,
        )

        for path in candidates:
            if device_name and path == device_name:
                continue

            handle, err = try_open_device(path)
            if not handle:
                tried.append((path, "open", err))
                continue

            ok, probe_err = probe_mouse_ioctl(handle, self.IOCTL_BUSENUM_PLAY_MOUSEMOVE)
            if ok:
                self._device_handle = handle
                self.device_name = path
                if self.verbose:
                    print(f"[OK] 已自动打开并通过 IOCTL 验证: {path}")
                return

            tried.append((path, "probe_mouse", probe_err))
            CloseHandle(handle)

        lines = ["打开设备失败。以下是尝试结果："]
        if tried:
            for path, stage, err in tried[:80]:
                lines.append(f"  [{stage}] {path} -> {err} ({winerr_text(err)})")
        else:
            lines.append("  没有生成任何候选设备路径。")

        lines.append("")
        lines.append("当前版本已经不是“能打开就选”，而是“能打开 + 能响应鼠标 IOCTL probe 才选”。")
        lines.append("如果仍然全部失败，基本说明本机没有对应这套 IOCTL 协议的设备。")

        raise RuntimeError("\n".join(lines))

    # -----------------------------------------------------
    # 工具函数
    # -----------------------------------------------------

    @staticmethod
    def _wrap_int8(value: int) -> int:
        value = int(value)
        return ((value + 128) % 256) - 128

    @staticmethod
    def _mouse_button_to_flag(button: BotMouseButton) -> MouseButton:
        if button == BotMouseButton.LEFT:
            return MouseButton.L_BUTTON
        if button == BotMouseButton.RIGHT:
            return MouseButton.R_BUTTON
        if button == BotMouseButton.MIDDLE:
            return MouseButton.M_BUTTON
        raise ValueError(f"未知鼠标键: {button}")

    @staticmethod
    def _is_modifier_key(key: str) -> bool:
        key = key.lower()
        return key in {
            "left_ctrl", "right_ctrl",
            "left_shift", "right_shift",
            "left_alt", "right_alt",
            "left_win", "right_win",
        }

    def _set_modifier_state(self, key: str, pressed: bool) -> None:
        key = key.lower()

        flag_map = {
            "left_ctrl": KeyboardModifierFlags.LCTRL,
            "right_ctrl": KeyboardModifierFlags.RCTRL,
            "left_shift": KeyboardModifierFlags.LSHIFT,
            "right_shift": KeyboardModifierFlags.RSHIFT,
            "left_alt": KeyboardModifierFlags.LALT,
            "right_alt": KeyboardModifierFlags.RALT,
            "left_win": KeyboardModifierFlags.LGUI,
            "right_win": KeyboardModifierFlags.RGUI,
        }

        flag = flag_map.get(key, KeyboardModifierFlags.NONE)
        if flag == KeyboardModifierFlags.NONE:
            return

        modifiers = KeyboardModifierFlags(self._keyboard.modifiers)
        if pressed:
            modifiers |= flag
        else:
            modifiers &= ~flag

        self._keyboard.modifiers = int(modifiers)

    # -----------------------------------------------------
    # IOCTL 发送
    # -----------------------------------------------------

    def _send_mouse_ioctl(self, report: MouseReport) -> bool:
        returned = wintypes.DWORD(0)
        ok = DeviceIoControl(
            self._device_handle,
            self.IOCTL_BUSENUM_PLAY_MOUSEMOVE,
            ct.byref(report),
            ct.sizeof(report),
            None,
            0,
            ct.byref(returned),
            None,
        )
        return bool(ok)

    def _send_keyboard_ioctl(self, report: KeyboardReport) -> bool:
        returned = wintypes.DWORD(0)
        ok = DeviceIoControl(
            self._device_handle,
            self.IOCTL_BUSENUM_PLAY_KEYBOARD,
            ct.byref(report),
            ct.sizeof(report),
            None,
            0,
            ct.byref(returned),
            None,
        )
        return bool(ok)

    # -----------------------------------------------------
    # 鼠标同步接口
    # -----------------------------------------------------

    def move(self, dx: int, dy: int) -> None:
        report = MouseReport()
        report.button = int(self._button_state)
        report.x = self._wrap_int8(dx)
        report.y = self._wrap_int8(dy)
        report.wheel = 0
        report.unknown_t = 0

        if not self._send_mouse_ioctl(report):
            err = ct.get_last_error()
            raise OSError(f"发送鼠标移动失败: {err} ({winerr_text(err)})")

    def mouse_down(self, button: BotMouseButton) -> None:
        self._button_state |= self._mouse_button_to_flag(button)

        report = MouseReport()
        report.button = int(self._button_state)
        report.x = 0
        report.y = 0
        report.wheel = 0
        report.unknown_t = 0

        if not self._send_mouse_ioctl(report):
            err = ct.get_last_error()
            raise OSError(f"发送鼠标按下失败: {err} ({winerr_text(err)})")

    def mouse_up(self, button: BotMouseButton) -> None:
        self._button_state &= ~self._mouse_button_to_flag(button)

        report = MouseReport()
        report.button = int(self._button_state)
        report.x = 0
        report.y = 0
        report.wheel = 0
        report.unknown_t = 0

        if not self._send_mouse_ioctl(report):
            err = ct.get_last_error()
            raise OSError(f"发送鼠标抬起失败: {err} ({winerr_text(err)})")

    def scroll(self, value: int) -> None:
        report = MouseReport()
        report.button = int(self._button_state)
        report.x = 0
        report.y = 0
        report.wheel = 1 if value > 0 else 0xFF
        report.unknown_t = 0

        if not self._send_mouse_ioctl(report):
            err = ct.get_last_error()
            raise OSError(f"发送滚轮失败: {err} ({winerr_text(err)})")

    # -----------------------------------------------------
    # 鼠标异步接口
    # -----------------------------------------------------

    async def move_async(self, dx: int, dy: int) -> None:
        self.move(dx, dy)

    async def mouse_down_async(self, button: BotMouseButton) -> None:
        self.mouse_down(button)

    async def mouse_up_async(self, button: BotMouseButton) -> None:
        self.mouse_up(button)

    async def mouse_click_async(self, button: BotMouseButton) -> None:
        try:
            self.mouse_down(button)
            await asyncio.sleep(random.randint(35, 49) / 1000.0)
        finally:
            self.mouse_up(button)

    async def mouse_dblclick_async(self, button: BotMouseButton) -> None:
        for _ in range(2):
            await self.mouse_click_async(button)

    async def scroll_async(self, value: int) -> None:
        self.scroll(value)

    # -----------------------------------------------------
    # 键盘同步接口
    # -----------------------------------------------------

    def key_down(self, key: str) -> None:
        key = key.lower()

        if self._is_modifier_key(key):
            self._set_modifier_state(key, True)
        else:
            usage = KeyboardMap.keyboard_key_to_usage(key)
            inserted = False
            for i in range(KeyboardReport.KEYS_LENGTH):
                if self._keyboard.keys[i] == 0:
                    self._keyboard.keys[i] = usage
                    inserted = True
                    break
            if not inserted:
                raise RuntimeError("键盘报告已满，最多同时按下 6 个普通键")

        if not self._send_keyboard_ioctl(self._keyboard):
            err = ct.get_last_error()
            raise OSError(f"发送键盘按下失败: {err} ({winerr_text(err)})")

    def key_up(self, key: str) -> None:
        key = key.lower()

        if self._is_modifier_key(key):
            self._set_modifier_state(key, False)
        else:
            usage = KeyboardMap.keyboard_key_to_usage(key)
            for i in range(KeyboardReport.KEYS_LENGTH):
                if self._keyboard.keys[i] == usage:
                    self._keyboard.keys[i] = 0
                    break

        if not self._send_keyboard_ioctl(self._keyboard):
            err = ct.get_last_error()
            raise OSError(f"发送键盘抬起失败: {err} ({winerr_text(err)})")

    # -----------------------------------------------------
    # 键盘异步接口
    # -----------------------------------------------------

    async def key_down_async(self, key: str) -> None:
        self.key_down(key)

    async def key_up_async(self, key: str) -> None:
        self.key_up(key)

    async def key_click_async(self, key: str) -> None:
        try:
            self.key_down(key)
            await asyncio.sleep(random.randint(35, 49) / 1000.0)
        finally:
            self.key_up(key)

    # -----------------------------------------------------
    # 资源释放
    # -----------------------------------------------------

    def close(self) -> None:
        if not self._closed and self._device_handle and self._device_handle != INVALID_HANDLE_VALUE:
            CloseHandle(self._device_handle)
            self._closed = True
            if self.verbose and self.device_name:
                print(f"[OK] 已关闭设备: {self.device_name}")

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass


# =========================================================
# 示例 main
# =========================================================

async def main():
    keywords = [
        "input",
        "mouse",
        "keyboard",
        "kbd",
        "hid",
        "virtual",
        "busenum",
    ]

    preferred_names = [
        r"\\.\MyInputDevice",
        r"\\.\CustomInputDevice",
        r"\\.\VirtualMouse",
        r"\\.\VirtualKeyboard",
        r"\\.\HIDMouse",
        r"\\.\HIDKeyboard",
        r"\\.\BusEnum",
    ]

    print_candidate_devices(
        ioctl_mouse=CustomIoctlInputDevice.IOCTL_BUSENUM_PLAY_MOUSEMOVE,
        preferred_names=preferred_names,
        keywords=keywords,
    )

    print("\n=== 开始自动打开 ===")
    with CustomIoctlInputDevice(
        device_name=None,
        preferred_names=preferred_names,
        keywords=keywords,
        verbose=True,
    ) as dev:
        print("最终打开成功:", dev.device_name)

        await dev.move_async(10, 0)
        await asyncio.sleep(0.1)
        await dev.move_async(-10, 0)

        # 如需测试再取消注释
        # await dev.mouse_click_async(BotMouseButton.LEFT)
        # await dev.key_click_async("a")
        # await dev.key_click_async("space")


if __name__ == "__main__":
    asyncio.run(main())