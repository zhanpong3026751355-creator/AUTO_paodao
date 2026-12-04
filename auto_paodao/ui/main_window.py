# -*- coding: utf-8 -*-

import ctypes
import importlib.util
import os
import queue
import subprocess
import sys
import threading
import time
from datetime import datetime

try:
    import customtkinter as ctk
except ImportError as exc:
    install_command = (
        "py -3.11 -m pip install customtkinter "
        "-i https://pypi.org/simple "
        "--trusted-host pypi.org --trusted-host files.pythonhosted.org"
    )
    raise SystemExit(
        "缺少 customtkinter UI 依赖，请先安装:\n"
        f"{install_command}\n"
        f"原始错误: {exc}"
    )

try:
    from PIL import Image
except ImportError as exc:
    install_command = (
        "py -3.11 -m pip install pillow "
        "-i https://pypi.org/simple "
        "--trusted-host pypi.org --trusted-host files.pythonhosted.org"
    )
    raise SystemExit(
        "缺少图片预览依赖 Pillow，请先安装:\n"
        f"{install_command}\n"
        f"原始错误: {exc}"
    )


from auto_paodao import paths

PROJECT_DIR = paths.PROJECT_ROOT
PNG_DIR = paths.TEMPLATES_DIR
RUNTIME_DIR = paths.RUNTIME_DIR
SIFT_UI_PREVIEW_PATH = os.path.join(RUNTIME_DIR, "sift_template_preview.png")
OCR_TOP_RIGHT_PREVIEW_PATH = os.path.join(RUNTIME_DIR, "ocr_top_right_preview.png")
SIFT_UI_PREVIEW_POLL_MS = 250
SIFT_UI_PREVIEW_MAX_AUTO_AGE_SEC = 6.0
OCR_TOP_RIGHT_PREVIEW_MAX_AUTO_AGE_SEC = 30.0
ACCOUNTS_FILE = paths.ACCOUNTS_FILE

SCRIPT_COMMANDS = {
    "完整循环": "auto_paodao.flows.auto_flow",
    "单次选图": "auto_paodao.flows.auto_pick",
    "单次自动战斗": "auto_paodao.flows.auto_run",
    "自动撤离": "auto_paodao.flows.auto_exit",
    "部门任务": "auto_paodao.flows.department",
    "物品出售": "auto_paodao.flows.item_sale",
    "Steam登录": "auto_paodao.flows.steam_login",
    "被控客户端": "auto_paodao.flows.remote_client",
}

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

UI_THEMES = {
    "light": {
        "page_bg": "#EEF3FA",
        "card_bg": "#FFFFFF",
        "subtle_bg": "#F6F8FC",
        "header_bg": "#EEF5FF",
        "border": "#DDE4EE",
        "border_strong": "#B8C3D1",
        "text": "#1F2937",
        "text_secondary": "#475569",
        "text_muted": "#64748B",
        "primary": "#2563EB",
        "primary_hover": "#3B82F6",
        "primary_pressed": "#1D4ED8",
        "success": "#16A34A",
        "success_bg": "#DCFCE7",
        "warning": "#D97706",
        "warning_bg": "#FEF3C7",
        "danger": "#DC2626",
        "danger_bg": "#FFF1F2",
        "terminal_bg": "#07111F",
        "terminal_panel": "#0B1020",
        "terminal_border": "#1E293B",
        "terminal_text": "#D6E3F0",
        "on_accent": "#FFFFFF",
    },
    "dark": {
        "page_bg": "#121212",
        "card_bg": "#1E1E1E",
        "subtle_bg": "#181818",
        "header_bg": "#1A1A1A",
        "border": "#2D2D2D",
        "border_strong": "#3A3A3A",
        "text": "#E0E0E0",
        "text_secondary": "#BDBDBD",
        "text_muted": "#757575",
        "primary": "#4080FF",
        "primary_hover": "#6AA1FF",
        "primary_pressed": "#165DFF",
        "success": "#00C853",
        "success_bg": "#16351F",
        "warning": "#FF9800",
        "warning_bg": "#3A2B13",
        "danger": "#FF5252",
        "danger_bg": "#3A2323",
        "terminal_bg": "#07111F",
        "terminal_panel": "#0B1020",
        "terminal_border": "#1E293B",
        "terminal_text": "#D6E3F0",
        "on_accent": "#FFFFFF",
    },
}

DEFAULT_UI_FONT = "Microsoft YaHei UI"
RADIUS_WINDOW = 18
RADIUS_CARD = 8
RADIUS_PANEL = 8
RADIUS_CONTROL = 8
ACRYLIC_WINDOW_ALPHA = 0.97


def now_text():
    return datetime.now().strftime("%H:%M:%S")


def read_text_file(path):
    if not os.path.exists(path):
        return ""
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def write_text_file(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def is_windows_11():
    try:
        return sys.getwindowsversion().build >= 22000
    except Exception:
        return False


def set_rounded_window_corners(hwnd):
    if os.name != "nt":
        return

    corner_preference = ctypes.c_int(2)
    try:
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            ctypes.c_void_p(hwnd),
            ctypes.c_uint(33),
            ctypes.byref(corner_preference),
            ctypes.sizeof(corner_preference),
        )
    except Exception:
        pass


def enable_window_acrylic(root, dark_mode=False):
    if os.name != "nt":
        return False

    try:
        root.update_idletasks()
        hwnd = ctypes.c_void_p(root.winfo_id())
        dwmapi = ctypes.windll.dwmapi

        corner_preference = ctypes.c_int(2)
        dwmapi.DwmSetWindowAttribute(
            hwnd,
            33,
            ctypes.byref(corner_preference),
            ctypes.sizeof(corner_preference),
        )

        immersive_dark = ctypes.c_int(1 if dark_mode else 0)
        for attr in (20, 19):
            dwmapi.DwmSetWindowAttribute(
                hwnd,
                attr,
                ctypes.byref(immersive_dark),
                ctypes.sizeof(immersive_dark),
            )

        if is_windows_11():
            backdrop_type = ctypes.c_int(3)
            dwmapi.DwmSetWindowAttribute(
                hwnd,
                38,
                ctypes.byref(backdrop_type),
                ctypes.sizeof(backdrop_type),
            )
        return True
    except Exception:
        return False


def color(name):
    return (UI_THEMES["light"][name], UI_THEMES["dark"][name])


def theme_value(mode, name):
    return UI_THEMES[mode][name]


def ui_font(size, weight="normal"):
    return ctk.CTkFont(family=DEFAULT_UI_FONT, size=size, weight=weight) # type: ignore


class PreviewPane(ctk.CTkFrame):
    def __init__(self, master):
        super().__init__(
            master,
            fg_color=color("terminal_panel"),
            border_width=1,
            border_color=color("terminal_border"),
            corner_radius=RADIUS_CARD,
        )
        self._path = ""
        self._photo = None
        self._ctk_image = None
        self._resize_after_id = None

        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)
        self.label = ctk.CTkLabel(
            self,
            text="匹配结果预览",
            font=ui_font(14),
            text_color="#94A3B8",
            image=None,
        )
        self.label.grid(row=0, column=0, sticky="nsew", padx=10, pady=10)
        self.bind("<Configure>", self._schedule_refresh)

    def set_image(self, path):
        self._path = path
        return self._refresh()

    def _schedule_refresh(self, _event=None):
        if not self._path:
            return
        if self._resize_after_id:
            self.after_cancel(self._resize_after_id)
        self._resize_after_id = self.after(120, self._refresh)

    def _refresh(self):
        if not self._path:
            return False

        max_width = max(120, self.winfo_width() - 28)
        max_height = max(120, self.winfo_height() - 28)

        try:
            with Image.open(self._path) as source:
                image = source.convert("RGBA")
            resampling = getattr(getattr(Image, "Resampling", Image), "LANCZOS")
            image.thumbnail((max_width, max_height), resampling)
            self._ctk_image = ctk.CTkImage(
                light_image=image,
                dark_image=image,
                size=image.size,
            )
            self._photo = None
            self.label.configure(image=self._ctk_image, text="")
            return True
        except Exception:
            self._photo = None
            self._ctk_image = None
            self.label.configure(image=None, text=f"无法加载图片:\n{self._path}")
            return False


class App:
    def __init__(self):
        self.appearance_mode = "light"
        ctk.set_appearance_mode("light")
        ctk.set_default_color_theme("blue")

        self.root = ctk.CTk()
        self.root.title("自动化控制台")
        self.root.geometry("1360x820")
        self.root.minsize(1120, 700)
        self.root.configure(fg_color=color("page_bg"))

        self.processes = {}
        self.output_queue = queue.Queue()
        self.last_action_at = {}
        self.last_cuda_paths = ()
        self.current_preview_path = ""
        self.live_preview_mtime = 0.0
        self.ocr_preview_mtime = 0.0
        self.live_preview_seen = False
        self.preview_status_state = ("等待加载", "loading")
        self.running = True

        self._build_ui()
        self._load_default_preview()
        self._load_accounts()
        self.log("控制面板已启动")

        self.root.protocol("WM_DELETE_WINDOW", self.on_closing)
        self.root.after(50, self._apply_window_effects)
        self.root.after(100, self._drain_output_queue_loop)
        self.root.after(SIFT_UI_PREVIEW_POLL_MS, self._refresh_live_preview_loop)

    def _build_ui(self):
        self.root_frame = ctk.CTkFrame(
            self.root,
            fg_color=color("page_bg"),
            corner_radius=RADIUS_WINDOW,
        )
        self.root_frame.pack(fill="both", expand=True, padx=12, pady=12)
        self.root_frame.grid_rowconfigure(1, weight=1)
        self.root_frame.grid_columnconfigure(0, weight=1)

        self._build_dashboard_header()

        body = ctk.CTkFrame(self.root_frame, fg_color="transparent")
        body.grid(row=1, column=0, sticky="nsew", padx=0, pady=(10, 0))
        body.grid_rowconfigure(0, weight=1)
        body.grid_columnconfigure(0, weight=0)
        body.grid_columnconfigure(1, weight=1)
        body.grid_columnconfigure(2, weight=0)

        self.left_column = ctk.CTkScrollableFrame(
            body,
            width=330,
            fg_color="transparent",
            scrollbar_button_color=color("border_strong"),
            scrollbar_button_hover_color=color("primary_hover"),
        )
        self.left_column.grid(row=0, column=0, sticky="nsew", padx=(0, 10))

        self.center_column = ctk.CTkFrame(
            body,
            fg_color=color("card_bg"),
            border_width=1,
            border_color=color("border"),
            corner_radius=RADIUS_CARD,
        )
        self.center_column.grid(row=0, column=1, sticky="nsew", padx=0)

        self.right_column = ctk.CTkScrollableFrame(
            body,
            width=360,
            fg_color="transparent",
            scrollbar_button_color=color("border_strong"),
            scrollbar_button_hover_color=color("primary_hover"),
        )
        self.right_column.grid(row=0, column=2, sticky="nsew", padx=(10, 0))

        self._build_function_panel(self.left_column)
        self._build_main_panel(self.center_column)
        self._build_account_panel(self.right_column)
        self._build_other_panel(self.right_column)

    def _build_dashboard_header(self):
        header = ctk.CTkFrame(
            self.root_frame,
            height=76,
            fg_color=color("card_bg"),
            border_width=1,
            border_color=color("border"),
            corner_radius=RADIUS_CARD,
        )
        header.grid(row=0, column=0, sticky="ew")
        header.grid_propagate(False)
        header.grid_columnconfigure(0, weight=1)

        title_box = ctk.CTkFrame(header, fg_color="transparent")
        title_box.grid(row=0, column=0, sticky="nsew", padx=18, pady=10)

        ctk.CTkLabel(
            title_box,
            text="自动化控制台",
            font=ui_font(28, "bold"),
            text_color=color("text"),
            anchor="w",
        ).pack(fill="x")

        self.theme_button = self._button(
            header,
            "深色模式",
            self.toggle_appearance_mode,
            role="secondary",
            width=92,
        )
        self.theme_button.grid(row=0, column=2, padx=(0, 18), pady=18)
        self._refresh_process_status()

    def _section(self, master, title):
        frame = ctk.CTkFrame(
            master,
            fg_color=color("card_bg"),
            border_width=1,
            border_color=color("border"),
            corner_radius=RADIUS_CARD,
        )
        frame.pack(fill="x", padx=0, pady=(0, 10))

        ctk.CTkLabel(
            frame,
            text=title,
            height=30,
            font=ui_font(15, "bold"),
            text_color=color("text"),
            anchor="w",
        ).pack(fill="x", padx=14, pady=(10, 4))

        body = ctk.CTkFrame(frame, fg_color="transparent")
        body.pack(fill="x", padx=14, pady=(0, 14))
        return body

    def _button(self, master, text, command, role="secondary", width=0, height=34):
        theme = UI_THEMES
        if role == "primary":
            kwargs = {
                "fg_color": color("primary"),
                "hover_color": color("primary_hover"),
                "text_color": color("on_accent"),
                "border_width": 0,
            }
        elif role == "danger":
            kwargs = {
                "fg_color": (theme["light"]["card_bg"], theme["dark"]["card_bg"]),
                "hover_color": color("danger_bg"),
                "text_color": color("danger"),
                "border_width": 1,
                "border_color": color("danger"),
            }
        elif role == "warning":
            kwargs = {
                "fg_color": color("warning"),
                "hover_color": color("warning"),
                "text_color": color("on_accent"),
                "border_width": 0,
            }
        elif role == "success":
            kwargs = {
                "fg_color": color("success"),
                "hover_color": color("success"),
                "text_color": color("on_accent"),
                "border_width": 0,
            }
        else:
            kwargs = {
                "fg_color": color("card_bg"),
                "hover_color": color("subtle_bg"),
                "text_color": color("text"),
                "border_width": 1,
                "border_color": color("border_strong"),
            }

        return ctk.CTkButton(
            master,
            text=text,
            command=command,
            width=width,
            height=height,
            corner_radius=RADIUS_CONTROL,
            font=ui_font(12, "bold" if role == "primary" else "normal"),
            **kwargs,
        )

    def _build_function_panel(self, parent):
        flow = self._section(parent, "功能任务")
        flow.grid_columnconfigure((0, 1), weight=1, uniform="flow")

        buttons = [
            ("完整循环", 0, 0, "primary"),
            ("单次选图", 0, 1, "secondary"),
            ("单次自动战斗", 1, 0, "secondary"),
            ("自动撤离", 1, 1, "secondary"),
            ("部门任务", 2, 0, "secondary"),
            ("物品出售", 2, 1, "secondary"),
        ]
        for name, row, column, role in buttons:
            self._button(
                flow,
                name,
                lambda n=name: self._run_debounced(
                    f"script:{n}",
                    lambda: self.start_named_script(n),
                    800,
                ),
                role=role,
            ).grid(row=row, column=column, sticky="ew", padx=4, pady=4)

        params = self._section(parent, "运行参数")
        params.grid_columnconfigure(1, weight=1)
        params.grid_columnconfigure(2, weight=0)

        ctk.CTkLabel(
            params,
            text="进程关键词",
            font=ui_font(12),
            text_color=color("text_secondary"),
            anchor="w",
        ).grid(row=0, column=0, sticky="w", padx=(0, 8), pady=5)
        self.process_keyword = self._entry(params, "deltaforceclient-win64-shipping")
        self.process_keyword.grid(row=0, column=1, columnspan=2, sticky="ew", pady=5)

        self.run_once_var = ctk.CTkCheckBox(
            params,
            text="完整循环只跑一轮",
            font=ui_font(12),
            text_color=color("text_secondary"),
            fg_color=color("primary"),
            hover_color=color("primary_hover"),
            border_color=color("border_strong"),
        )
        self.run_once_var.grid(row=1, column=0, columnspan=3, sticky="w", pady=7)

        self.threshold_var = self._entry(params, "0.75", width=70)
        self.threshold_slider = ctk.CTkSlider(
            params,
            from_=10,
            to=99,
            number_of_steps=89,
            command=self._sync_main_threshold_from_slider,
            progress_color=color("primary"),
            button_color=color("primary"),
            button_hover_color=color("primary_hover"),
        )
        self.threshold_slider.set(75)
        self._slider_row(params, "匹配阈值", self.threshold_slider, self.threshold_var, 2)
        self.threshold_var.bind("<FocusOut>", lambda _event: self._sync_main_threshold_from_entry())
        self.threshold_var.bind("<Return>", lambda _event: self._sync_main_threshold_from_entry())

        self.confirm_frames_var = self._entry(params, "3", width=70)
        self.confirm_frames_slider = ctk.CTkSlider(
            params,
            from_=1,
            to=10,
            number_of_steps=9,
            command=self._sync_confirm_frames_from_slider,
            progress_color=color("primary"),
            button_color=color("primary"),
            button_hover_color=color("primary_hover"),
        )
        self.confirm_frames_slider.set(3)
        self._slider_row(params, "确认帧数", self.confirm_frames_slider, self.confirm_frames_var, 3)
        self.confirm_frames_var.bind("<FocusOut>", lambda _event: self._sync_confirm_frames_from_entry())
        self.confirm_frames_var.bind("<Return>", lambda _event: self._sync_confirm_frames_from_entry())

        self.min_matches_var = self._entry(params, "5", width=70)
        self._labeled_entry(params, "最小匹配点", self.min_matches_var, 4)

        control = self._section(parent, "进程控制")
        control.grid_columnconfigure((0, 1), weight=1, uniform="control")
        self._button(control, "停止当前", self.stop_current_process, role="danger").grid(
            row=0,
            column=0,
            sticky="ew",
            padx=4,
            pady=4,
        )
        self._button(control, "停止全部", self.stop_all_processes, role="danger").grid(
            row=0,
            column=1,
            sticky="ew",
            padx=4,
            pady=4,
        )
        self._button(
            control,
            "启动被控",
            lambda: self._run_debounced(
                "script:被控客户端",
                lambda: self.start_named_script("被控客户端"),
                800,
            ),
            role="primary",
        ).grid(row=1, column=0, columnspan=2, sticky="ew", padx=4, pady=4)

    def _build_main_panel(self, parent):
        parent.grid_rowconfigure(1, weight=1)
        parent.grid_columnconfigure(0, weight=1)

        header = ctk.CTkFrame(parent, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=18, pady=(16, 10))
        header.grid_columnconfigure(0, weight=1)

        title_box = ctk.CTkFrame(header, fg_color="transparent")
        title_box.grid(row=0, column=0, sticky="ew")
        ctk.CTkLabel(
            title_box,
            text="匹配结果",
            font=ui_font(22, "bold"),
            text_color=color("text"),
            anchor="w",
        ).pack(fill="x")

        meta = ctk.CTkFrame(title_box, fg_color="transparent")
        meta.pack(fill="x", pady=(2, 0))
        self.preview_path_label = ctk.CTkLabel(
            meta,
            text="等待加载预览图",
            font=ui_font(12),
            text_color=color("text_muted"),
            anchor="w",
        )
        self.preview_path_label.pack(side="left")
        self.preview_status_label = ctk.CTkLabel(
            meta,
            text="状态: 等待加载",
            height=24,
            font=ui_font(12, "bold"),
            corner_radius=RADIUS_CONTROL,
        )
        self.preview_status_label.pack(side="left", padx=(10, 0))

        self._button(header, "重载预览图", self._load_default_preview, role="secondary", width=100).grid(
            row=0,
            column=1,
            sticky="e",
        )

        self.preview = PreviewPane(parent)
        self.preview.grid(row=1, column=0, sticky="nsew", padx=18, pady=(0, 12))

        log_header = ctk.CTkFrame(parent, fg_color="transparent")
        log_header.grid(row=2, column=0, sticky="ew", padx=18, pady=(0, 6))
        ctk.CTkLabel(
            log_header,
            text="运行日志",
            font=ui_font(15, "bold"),
            text_color=color("text"),
            anchor="w",
        ).pack(side="left")

        self.log_box = ctk.CTkTextbox(
            parent,
            height=156,
            fg_color=color("terminal_bg"),
            border_width=1,
            border_color=color("terminal_border"),
            corner_radius=RADIUS_CARD,
            text_color=color("terminal_text"),
            font=ctk.CTkFont(family="Cascadia Mono", size=10),
            wrap="none",
        )
        self.log_box.grid(row=3, column=0, sticky="ew", padx=18, pady=(0, 18))
        self.log_box.configure(state="disabled")
        self._set_preview_status("等待加载", "loading")

    def _build_account_panel(self, parent):
        account = self._section(parent, "Steam账号")
        account.grid_columnconfigure(0, weight=1)

        top = ctk.CTkFrame(account, fg_color="transparent")
        top.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        top.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            top,
            text="accounts.txt",
            font=ui_font(12),
            text_color=color("text_muted"),
            anchor="w",
        ).grid(row=0, column=0, sticky="w")
        self._button(top, "打开", lambda: self.open_path(ACCOUNTS_FILE), role="secondary", width=58, height=30).grid(
            row=0,
            column=1,
            sticky="e",
        )

        self.account_status_panel = ctk.CTkFrame(
            account,
            height=220,
            fg_color=color("subtle_bg"),
            border_width=1,
            border_color=color("border"),
            corner_radius=RADIUS_PANEL,
        )
        self.account_status_panel.grid(row=1, column=0, sticky="ew")
        self.account_status_panel.grid_propagate(False)
        self.account_status_panel.grid_rowconfigure(2, weight=1)
        self.account_status_panel.grid_columnconfigure(0, weight=1)

        self.account_status_title = ctk.CTkLabel(
            self.account_status_panel,
            text="账号内容",
            font=ui_font(13, "bold"),
            text_color=color("text"),
            anchor="w",
        )
        self.account_status_title.grid(row=0, column=0, sticky="ew", padx=12, pady=(12, 4))

        self.account_status_label = ctk.CTkLabel(
            self.account_status_panel,
            text="点击读取账号刷新内容",
            font=ui_font(12),
            text_color=color("text_secondary"),
            anchor="w",
            justify="left",
            wraplength=300,
        )
        self.account_status_label.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 12))

        self.accounts_view = ctk.CTkTextbox(
            self.account_status_panel,
            height=128,
            fg_color=color("card_bg"),
            border_width=1,
            border_color=color("border"),
            corner_radius=RADIUS_PANEL,
            text_color=color("text"),
            font=ctk.CTkFont(family="Cascadia Mono", size=10),
            wrap="none",
        )
        self.accounts_view.grid(row=2, column=0, sticky="nsew", padx=12, pady=(0, 12))
        self.accounts_view.configure(state="disabled")

        buttons = ctk.CTkFrame(account, fg_color="transparent")
        buttons.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        buttons.grid_columnconfigure((0, 1), weight=1, uniform="account")
        self._button(buttons, "读取账号", self._load_accounts, role="secondary").grid(
            row=0,
            column=0,
            sticky="ew",
            padx=(0, 4),
        )
        self._button(buttons, "刷新账号", self._load_accounts, role="secondary").grid(
            row=0,
            column=1,
            sticky="ew",
            padx=(4, 0),
        )
        self._button(buttons, "哈夫币读取", self.check_ocr, role="secondary").grid(
            row=1,
            column=0,
            sticky="ew",
            padx=(0, 4),
            pady=(8, 0),
        )
        self._button(buttons, "启动Steam登录", self.start_steam_login, role="primary").grid(
            row=1,
            column=1,
            sticky="ew",
            padx=(4, 0),
            pady=(8, 0),
        )

    def _build_other_panel(self, parent):
        capture = self._section(parent, "捕获与显示")
        capture.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            capture,
            text="窗口句柄",
            font=ui_font(12),
            text_color=color("text_secondary"),
            anchor="w",
        ).grid(row=0, column=0, sticky="w", padx=(0, 8), pady=5)
        self.hwnd_var = self._entry(capture, "0")
        self.hwnd_var.grid(row=0, column=1, sticky="ew", pady=5)

        ctk.CTkLabel(
            capture,
            text="OCR距右",
            font=ui_font(12),
            text_color=color("text_secondary"),
            anchor="w",
        ).grid(row=1, column=0, sticky="w", padx=(0, 8), pady=5)
        ocr_offset_row = ctk.CTkFrame(capture, fg_color="transparent")
        ocr_offset_row.grid(row=1, column=1, sticky="ew", pady=5)
        ocr_offset_row.grid_columnconfigure((0, 2), weight=1, uniform="ocr_offset")
        self.ocr_right_offset_var = self._entry(ocr_offset_row, "0", width=72)
        self.ocr_right_offset_var.grid(row=0, column=0, sticky="ew")
        ctk.CTkLabel(
            ocr_offset_row,
            text="距上",
            font=ui_font(12),
            text_color=color("text_secondary"),
            width=38,
        ).grid(row=0, column=1, padx=8)
        self.ocr_top_offset_var = self._entry(ocr_offset_row, "0", width=72)
        self.ocr_top_offset_var.grid(row=0, column=2, sticky="ew")

        self.draw_map_var = self._check_box(capture, "绘制地图", checked=True)
        self.draw_map_var.grid(row=2, column=0, columnspan=2, sticky="w", pady=4)
        self.gpu_var = self._check_box(capture, "GPU加速", checked=True)
        self.gpu_var.grid(row=3, column=0, columnspan=2, sticky="w", pady=4)
        self._button(capture, "重载预览图", self._load_default_preview, role="secondary").grid(
            row=4,
            column=0,
            columnspan=2,
            sticky="ew",
            pady=(8, 0),
        )

        device = self._section(parent, "设备测试")
        device.grid_columnconfigure(1, weight=1)
        self.cuda_bin = self._entry(device, r"\CUDA\xx.x\bin")
        self.cuda_lib = self._entry(device, r"\CUDA\xx.x\libnvvp")

        self._labeled_entry(device, "bin", self.cuda_bin, 0)
        self._labeled_entry(device, "libnvvp", self.cuda_lib, 1)
        self._button(
            device,
            "应用 CUDA 路径",
            lambda: self._run_debounced("apply_cuda_path", self.apply_cuda_path, 2000),
            role="secondary",
        ).grid(row=2, column=1, sticky="ew", pady=5)

        ctk.CTkLabel(
            device,
            text="测试图片",
            font=ui_font(12),
            text_color=color("text_secondary"),
            anchor="w",
        ).grid(row=3, column=0, sticky="w", padx=(0, 8), pady=5)
        image_row = ctk.CTkFrame(device, fg_color="transparent")
        image_row.grid(row=3, column=1, sticky="ew", pady=5)
        image_row.grid_columnconfigure(0, weight=1)
        self.test_image = self._entry(image_row, r"C:\path\test.png")
        self.test_image.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        self._button(image_row, "浏览", self.browse_test_image, role="secondary", width=62).grid(
            row=0,
            column=1,
        )

        self._button(device, "onnx检查", self.check_onnx, role="secondary").grid(
            row=4,
            column=1,
            sticky="ew",
            pady=(5, 0),
        )

    def _entry(self, master, value="", width=0):
        entry = ctk.CTkEntry(
            master,
            width=width,
            height=34,
            corner_radius=RADIUS_CONTROL,
            fg_color=color("subtle_bg"),
            border_color=color("border_strong"),
            text_color=color("text"),
            font=ui_font(12),
        )
        entry.insert(0, value)
        entry.xview_moveto(0)
        return entry

    def _check_box(self, master, text, checked=False):
        checkbox = ctk.CTkCheckBox(
            master,
            text=text,
            font=ui_font(12),
            text_color=color("text_secondary"),
            fg_color=color("primary"),
            hover_color=color("primary_hover"),
            border_color=color("border_strong"),
        )
        if checked:
            checkbox.select()
        return checkbox

    def _labeled_entry(self, master, label, entry, row):
        ctk.CTkLabel(
            master,
            text=label,
            font=ui_font(12),
            text_color=color("text_secondary"),
            anchor="w",
        ).grid(row=row, column=0, sticky="w", padx=(0, 8), pady=5)
        entry.grid(row=row, column=1, sticky="ew", pady=5)

    def _slider_row(self, master, label, slider, entry, row):
        ctk.CTkLabel(
            master,
            text=label,
            font=ui_font(12),
            text_color=color("text_secondary"),
            anchor="w",
        ).grid(row=row, column=0, sticky="w", padx=(0, 8), pady=5)
        slider.grid(row=row, column=1, sticky="ew", padx=(0, 8), pady=5)
        entry.grid(row=row, column=2, sticky="e", pady=5)

    def _apply_window_effects(self):
        acrylic_enabled = enable_window_acrylic(self.root, dark_mode=self.appearance_mode == "dark")
        if not acrylic_enabled:
            try:
                self.root.attributes("-alpha", ACRYLIC_WINDOW_ALPHA)
            except Exception:
                pass

    def _show_message(self, title, content, level="info"):
        palette = {
            "info": "primary",
            "warning": "warning",
            "error": "danger",
        }
        accent_key = palette.get(level, "primary")

        dialog = ctk.CTkToplevel(self.root)
        dialog.title(title)
        dialog.geometry("420x170")
        dialog.resizable(False, False)
        dialog.configure(fg_color=color("page_bg"))
        dialog.transient(self.root)

        frame = ctk.CTkFrame(
            dialog,
            fg_color=color("card_bg"),
            border_width=1,
            border_color=color("border"),
            corner_radius=RADIUS_CARD,
        )
        frame.pack(fill="both", expand=True, padx=12, pady=12)
        frame.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            frame,
            text=title,
            font=ui_font(16, "bold"),
            text_color=color(accent_key),
            anchor="w",
        ).grid(row=0, column=0, sticky="ew", padx=14, pady=(12, 4))
        ctk.CTkLabel(
            frame,
            text=str(content),
            font=ui_font(12),
            text_color=color("text_secondary"),
            justify="left",
            wraplength=360,
            anchor="w",
        ).grid(row=1, column=0, sticky="ew", padx=14, pady=(0, 12))

        self._button(dialog, "确定", dialog.destroy, role="primary", width=86).place(
            relx=1,
            rely=1,
            x=-24,
            y=-24,
            anchor="se",
        )
        try:
            dialog.grab_set()
        except Exception:
            pass
        dialog.after(10, lambda: (dialog.lift(), dialog.focus_force()))

    def toggle_appearance_mode(self):
        self.appearance_mode = "dark" if self.appearance_mode == "light" else "light"
        ctk.set_appearance_mode(self.appearance_mode)
        self.theme_button.configure(text="浅色模式" if self.appearance_mode == "dark" else "深色模式")
        self._refresh_process_status()
        text, level = self.preview_status_state
        self._set_preview_status(text, level)
        self.root.after(50, self._apply_window_effects)

    def _refresh_process_status(self):
        if not hasattr(self, "running_status_label"):
            return
        running = sum(1 for proc in self.processes.values() if proc.poll() is None)
        level = "success" if running else "text_muted"
        self.running_status_label.configure(
            text=f"运行脚本: {running}",
            text_color=theme_value(self.appearance_mode, level),
            fg_color=color("header_bg"),
        )

    def _script_module(self, name):
        return SCRIPT_COMMANDS[name]

    def _module_available(self, module_name):
        try:
            return importlib.util.find_spec(module_name) is not None
        except (ImportError, ValueError):
            return False

    def _entry_text(self, entry):
        return entry.get().strip()

    def _set_entry_text(self, entry, text):
        entry.delete(0, "end")
        entry.insert(0, text)

    def _threshold_value(self):
        try:
            return float(self._entry_text(self.threshold_var))
        except Exception:
            return 0.75

    def _confirm_frames_value(self):
        try:
            return max(1, int(float(self._entry_text(self.confirm_frames_var))))
        except Exception:
            return 3

    def _build_script_args(self, name):
        if name == "完整循环":
            args = [
                "--process-keyword",
                self._entry_text(self.process_keyword) or "deltaforceclient-win64-shipping",
                "--extract-threshold",
                f"{self._threshold_value():.2f}",
                "--failed-threshold",
                "0.40",
                "--confirm-frames",
                str(self._confirm_frames_value()),
            ]
            if self.run_once_var.get():
                args.append("--no-loop")
            return args

        if name in {"自动撤离", "部门任务"}:
            return [
                "--process-keyword",
                self._entry_text(self.process_keyword) or "deltaforceclient-win64-shipping",
            ]

        return []

    def _run_debounced(self, key, callback, cooldown_ms=1000):
        now = time.monotonic()
        last = self.last_action_at.get(key, 0.0)
        if now - last < float(cooldown_ms) / 1000.0:
            return
        self.last_action_at[key] = now
        callback()

    def start_named_script(self, name):
        module = self._script_module(name)
        if not self._module_available(module):
            self.log(f"{name} 模块不存在: {module}")
            self._show_message("脚本不存在", module, "warning")
            return

        process = self.processes.get(name)
        if process is not None and process.poll() is None:
            self.log(f"{name} 已在运行")
            return

        args = self._build_script_args(name)
        self._start_process(name, args, module)

    def start_steam_login(self):
        module = self._script_module("Steam登录")
        if not self._module_available(module):
            self.log(f"Steam登录模块不存在: {module}")
            self._show_message("脚本不存在", module, "warning")
            return
        process = self._start_process("Steam登录", [], module)
        if process is not None:
            self.root.after(1200, lambda: self._write_process_stdin("Steam登录", "1\n"))

    def _start_process(self, name, script_args=None, module_name=None):
        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        if module_name:
            command = [sys.executable, "-m", module_name] + list(script_args or [])
        else:
            command = [sys.executable] + list(script_args or [])

        try:
            process = subprocess.Popen(
                command,
                cwd=PROJECT_DIR,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                env=env,
                creationflags=CREATE_NO_WINDOW,
            )
        except Exception as exc:
            self.log(f"{name} 启动失败: {exc}")
            self._show_message("启动失败", str(exc), "error")
            return None

        self.processes[name] = process
        self.log(f"{name} 已启动")
        self.log(f"执行: {' '.join(command)}")
        self._refresh_process_status()
        thread = threading.Thread(target=self._reader_thread, args=(name, process), daemon=True)
        thread.start()
        return process

    def _reader_thread(self, name, process):
        try:
            if process.stdout is not None:
                for line in process.stdout:
                    line = line.rstrip("\r\n")
                    if line.strip():
                        self.output_queue.put(("line", name, line))
            return_code = process.wait()
            self.output_queue.put(("done", name, return_code))
        except Exception as exc:
            self.output_queue.put(("line", name, f"读取输出异常: {exc}"))

    def _drain_output_queue_loop(self):
        self._drain_output_queue()
        if self.running:
            self.root.after(100, self._drain_output_queue_loop)

    def _drain_output_queue(self):
        while True:
            try:
                kind, name, payload = self.output_queue.get_nowait()
            except queue.Empty:
                break
            if kind == "line":
                self.log(f"[{name}] {payload}")
            elif kind == "done":
                self.log(f"{name} 已结束: code={payload}")
                self._refresh_process_status()

    def _refresh_live_preview_loop(self):
        self._refresh_live_sift_preview()
        self._refresh_ocr_preview()
        if self.running:
            self.root.after(SIFT_UI_PREVIEW_POLL_MS, self._refresh_live_preview_loop)

    def _refresh_ocr_preview(self):
        try:
            if not os.path.exists(OCR_TOP_RIGHT_PREVIEW_PATH):
                return
            if os.path.getsize(OCR_TOP_RIGHT_PREVIEW_PATH) <= 0:
                return
            mtime = os.path.getmtime(OCR_TOP_RIGHT_PREVIEW_PATH)
        except OSError:
            return

        if mtime <= self.ocr_preview_mtime:
            return

        if (
            self.current_preview_path != OCR_TOP_RIGHT_PREVIEW_PATH
            and time.time() - mtime > OCR_TOP_RIGHT_PREVIEW_MAX_AUTO_AGE_SEC
        ):
            return

        if self.preview.set_image(OCR_TOP_RIGHT_PREVIEW_PATH):
            self.ocr_preview_mtime = mtime
            self.current_preview_path = OCR_TOP_RIGHT_PREVIEW_PATH
            self._set_preview_path_text(OCR_TOP_RIGHT_PREVIEW_PATH, "右上角OCR预览")
            self._set_preview_status("OCR预览", "success")

    def _recent_live_preview_path(self):
        try:
            if not os.path.exists(SIFT_UI_PREVIEW_PATH):
                return None
            if os.path.getsize(SIFT_UI_PREVIEW_PATH) <= 0:
                return None
            age = time.time() - os.path.getmtime(SIFT_UI_PREVIEW_PATH)
            if age > SIFT_UI_PREVIEW_MAX_AUTO_AGE_SEC:
                return None
            return SIFT_UI_PREVIEW_PATH
        except OSError:
            return None

    def _refresh_live_sift_preview(self):
        try:
            if not os.path.exists(SIFT_UI_PREVIEW_PATH):
                return
            if os.path.getsize(SIFT_UI_PREVIEW_PATH) <= 0:
                return
            mtime = os.path.getmtime(SIFT_UI_PREVIEW_PATH)
        except OSError:
            return

        if mtime <= self.live_preview_mtime:
            return

        if (
            self.current_preview_path != SIFT_UI_PREVIEW_PATH
            and time.time() - mtime > SIFT_UI_PREVIEW_MAX_AUTO_AGE_SEC
        ):
            return

        if self.preview.set_image(SIFT_UI_PREVIEW_PATH):
            self.live_preview_mtime = mtime
            self.current_preview_path = SIFT_UI_PREVIEW_PATH
            self._set_preview_path_text(SIFT_UI_PREVIEW_PATH, "SIFT实时匹配")
            self._set_preview_status("SIFT实时", "success")
            if not self.live_preview_seen:
                self.live_preview_seen = True
                self.log(f"SIFT实时预览已接入: {SIFT_UI_PREVIEW_PATH}")

    def _write_process_stdin(self, name, text):
        process = self.processes.get(name)
        if process is None or process.poll() is not None or process.stdin is None:
            return
        try:
            process.stdin.write(text)
            process.stdin.flush()
            self.log(f"[{name}] 已写入输入: {text.strip()}")
        except Exception as exc:
            self.log(f"[{name}] 写入输入失败: {exc}")

    def stop_current_process(self):
        running = [(name, proc) for name, proc in self.processes.items() if proc.poll() is None]
        if not running:
            self.log("没有正在运行的进程")
            return
        name, process = running[-1]
        self._terminate_process(name, process)

    def stop_all_processes(self):
        running = [(name, proc) for name, proc in self.processes.items() if proc.poll() is None]
        stopped = False
        if running:
            for name, process in running:
                self._terminate_process(name, process)
                stopped = True

        stopped_untracked = self._terminate_untracked_automation_processes()
        if not stopped and not stopped_untracked:
            self.log("没有正在运行的进程")

    def _terminate_process(self, name, process):
        self.log(f"正在停止 {name}")
        try:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=CREATE_NO_WINDOW,
                    check=False,
                )
            else:
                process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2)
            self.log(f"{name} 已停止")
        except Exception as exc:
            self.log(f"{name} 停止失败: {exc}")
        finally:
            self._refresh_process_status()

    def _terminate_untracked_automation_processes(self):
        if os.name != "nt":
            return False

        stopped = False
        current_pid = os.getpid()
        module_names = set(SCRIPT_COMMANDS.values())
        module_names.discard("auto_paodao.flows.steam_login")
        scripts_literal = "@(" + ",".join(
            f"'{name.replace(chr(39), chr(39) * 2)}'" for name in module_names
        ) + ")"
        command = f"""
$scripts = {scripts_literal}
Get-CimInstance Win32_Process |
    Where-Object {{
        $matched = $false
        if ($_.ProcessId -ne {current_pid} -and $_.CommandLine) {{
            $cmd = $_.CommandLine.ToLower()
            foreach ($script in $scripts) {{
                if ($script -and $cmd.Contains($script.ToLower())) {{
                    $matched = $true
                    break
                }}
            }}
        }}
        $matched
    }} |
    Select-Object -ExpandProperty ProcessId
"""
        try:
            result = subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command],
                cwd=PROJECT_DIR,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=CREATE_NO_WINDOW,
                check=False,
            )
            pids = []
            for line in result.stdout.splitlines():
                line = line.strip()
                if line.isdigit():
                    pid = int(line)
                    if pid != current_pid and pid not in pids:
                        pids.append(pid)

            for pid in pids:
                subprocess.run(
                    ["taskkill", "/PID", str(pid), "/T", "/F"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=CREATE_NO_WINDOW,
                    check=False,
                )
                self.log(f"已停止未记录的自动化进程: PID={pid}")
                stopped = True
        except Exception as exc:
            self.log(f"扫描未记录进程失败: {exc}")

        return stopped

    def _load_accounts(self):
        try:
            if os.path.exists(ACCOUNTS_FILE):
                text = read_text_file(ACCOUNTS_FILE)
                line_count = sum(1 for line in text.splitlines() if line.strip())
                size = os.path.getsize(ACCOUNTS_FILE)
                summary = f"文件存在 | 非空行: {line_count} | 大小: {size} bytes"
            else:
                text = ""
                summary = "未找到 accounts.txt，点击打开会自动创建空文件"
            self.accounts_view.configure(state="normal")
            self.accounts_view.delete("1.0", "end")
            self.accounts_view.insert("1.0", text if text else "无账号内容")
            self.accounts_view.configure(state="disabled")
            self.account_status_label.configure(text=summary)
            self.log(f"已读取账号文件: {ACCOUNTS_FILE}")
        except Exception as exc:
            self.log(f"读取账号失败: {exc}")
            if hasattr(self, "account_status_label"):
                self.account_status_label.configure(text=f"读取失败: {exc}")
            if hasattr(self, "accounts_view"):
                self.accounts_view.configure(state="normal")
                self.accounts_view.delete("1.0", "end")
                self.accounts_view.insert("1.0", f"读取失败: {exc}")
                self.accounts_view.configure(state="disabled")

    def _save_accounts(self, show_message=True):
        self.log("账号区为只读显示，未写入账号文件")
        if show_message:
            self._show_message("账号只读", "账号内容已显示为只读；如需修改请打开 accounts.txt。", "info")

    def _load_default_preview(self):
        self._set_preview_status("正在加载", "loading")
        candidates = [
            self._recent_live_preview_path(),
            os.path.join(PNG_DIR, "sift_main.png"),
            os.path.join(PNG_DIR, "sift_main_route.png"),
            os.path.join(PNG_DIR, "full_map.png"),
            os.path.join(PNG_DIR, "minimap_button.png"),
        ]
        for path in candidates:
            if path and os.path.exists(path) and self.preview.set_image(path):
                self.current_preview_path = path
                if path == SIFT_UI_PREVIEW_PATH:
                    self.live_preview_mtime = os.path.getmtime(path)
                    self._set_preview_path_text(path, "SIFT实时匹配")
                    self._set_preview_status("SIFT实时", "success")
                else:
                    self._set_preview_path_text(path)
                    self._set_preview_status("已加载", "success")
                self.log(f"预览图已加载: {path}")
                return
        self.preview_path_label.configure(text="未找到可加载的预览图片")
        self._set_preview_status("未找到", "warn")
        self.log("未找到可加载的预览图片")

    def browse_test_image(self):
        path = ctk.filedialog.askopenfilename(
            title="选择测试图片",
            initialdir=PNG_DIR,
            filetypes=[
                ("Images", "*.png *.jpg *.jpeg *.bmp *.gif *.ppm *.pgm"),
                ("All Files", "*.*"),
            ],
        )
        if not path:
            return
        self._set_entry_text(self.test_image, path)
        loaded = self.preview.set_image(path)
        self.current_preview_path = path
        self._set_preview_path_text(path)
        self._set_preview_status("已加载" if loaded else "加载失败", "success" if loaded else "error")
        self.log(f"测试图片已选择: {path}")

    def _set_preview_path_text(self, path, display_name=None):
        self.preview_path_label.configure(text=display_name or os.path.basename(path) or path)

    def _set_preview_status(self, text, level="success"):
        self.preview_status_state = (text, level)
        palette = {
            "success": ("success", "success_bg"),
            "loading": ("primary", "header_bg"),
            "warn": ("warning", "warning_bg"),
            "error": ("danger", "danger_bg"),
        }
        fg_key, bg_key = palette.get(level, palette["success"])
        self.preview_status_label.configure(
            text=f"状态: {text}",
            text_color=theme_value(self.appearance_mode, fg_key),
            fg_color=color(bg_key),
        )

    def apply_cuda_path(self):
        paths = tuple(
            p.strip()
            for p in (self._entry_text(self.cuda_bin), self._entry_text(self.cuda_lib))
            if p.strip()
        )
        if paths == self.last_cuda_paths:
            return

        current_parts = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p]
        merged_parts = list(paths)
        for part in current_parts:
            if part not in merged_parts:
                merged_parts.append(part)
        os.environ["PATH"] = os.pathsep.join(merged_parts)
        self.last_cuda_paths = paths
        self.log("CUDA 路径已应用到当前 UI 进程环境")

    def check_ocr(self):
        module = "auto_paodao.vision.ocr"
        if self._module_available(module):
            hwnd = self._entry_text(self.hwnd_var) or "0"
            right_offset = self._entry_text(self.ocr_right_offset_var) or "0"
            top_offset = self._entry_text(self.ocr_top_offset_var) or "0"
            self._start_process(
                "哈夫币读取",
                [
                    "--window-top-right",
                    "--hwnd",
                    hwnd,
                    "--region-width",
                    "350",
                    "--region-height",
                    "100",
                    "--region-right-offset",
                    right_offset,
                    "--region-top-offset",
                    top_offset,
                    "--lang",
                    "en",
                    "--scale",
                    "3.0",
                    "--method",
                    "adaptive",
                    "--invert",
                    "--filter-icons",
                ],
                module,
            )
        else:
            self.log("未找到 auto_paodao.vision.ocr")

    def check_onnx(self):
        module = "auto_paodao.vision.infer"
        if self._module_available(module):
            self._start_process("onnx检查", ["--help"], module)
        else:
            self.log("未找到 auto_paodao.vision.infer")

    def open_path(self, path):
        try:
            if not os.path.exists(path):
                write_text_file(path, "")
            os.startfile(path)
        except Exception as exc:
            self.log(f"打开失败: {exc}")

    def _apply_threshold_value(self, value):
        try:
            value = max(0.10, min(0.99, float(value)))
        except Exception:
            value = 0.75
        slider_value = int(round(value * 100))
        text = f"{value:.2f}"
        self._set_entry_text(self.threshold_var, text)
        self.threshold_slider.set(slider_value)

    def _sync_main_threshold_from_slider(self, value):
        self._apply_threshold_value(float(value) / 100.0)

    def _sync_main_threshold_from_entry(self):
        self._apply_threshold_value(self._entry_text(self.threshold_var))

    def _sync_confirm_frames_from_slider(self, value):
        self._apply_confirm_frames_value(value)

    def _sync_confirm_frames_from_entry(self):
        self._apply_confirm_frames_value(self._entry_text(self.confirm_frames_var))

    def _apply_confirm_frames_value(self, value):
        try:
            value = max(1, min(10, int(float(value))))
        except Exception:
            value = 3
        self._set_entry_text(self.confirm_frames_var, str(value))
        self.confirm_frames_slider.set(value)

    def log(self, text):
        if not hasattr(self, "log_box"):
            return
        level = self._log_level(text)
        line = f"[{now_text()}] {level:<7} {text}\n"
        self.log_box.configure(state="normal")
        self.log_box.insert("end", line)
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def _log_level(self, text):
        lower_text = str(text).lower()
        if any(token in str(text) for token in ("失败", "异常", "错误")) or "error" in lower_text:
            return "ERROR"
        if any(token in str(text) for token in ("警告", "不存在", "未找到", "没有")) or "warn" in lower_text:
            return "WARN"
        if any(token in str(text) for token in ("已启动", "已停止", "已读取", "已保存", "已加载", "完成")):
            return "SUCCESS"
        return "INFO"

    def on_closing(self):
        self.running = False
        self.stop_all_processes()
        self.root.destroy()

    def run(self):
        self.root.mainloop()


def main():
    app = App()
    app.run()


if __name__ == "__main__":
    main()
