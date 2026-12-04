import asyncio
import base64
import ctypes
from ctypes import wintypes
import json
import os
import runpy
import socket
import subprocess
import sys
import time
import uuid


# 主控公网IP/局域网IP
SERVER_IP = ""
SERVER_PORT = 9988
STEAM_LOGIN_FILE = "steam_login.py"
STEAM_LOGIN_ARG = "--steam-login"
CREATE_NEW_CONSOLE = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
HAF_COIN_REPORT_INTERVAL = 2.0


def get_app_base_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


HAF_COIN_RESULT_FILE_NAME = "ocr_best_score_result.json"
HAF_COIN_RESULT_FILE = os.path.join(
    get_app_base_dir(),
    "__runtime__",
    HAF_COIN_RESULT_FILE_NAME,
)
# 静默后台运行可按需开启
# ctypes.windll.user32.ShowWindow(ctypes.windll.kernel32.GetConsoleWindow(), 0)


def get_machine_name():
    return os.environ.get("COMPUTERNAME") or socket.gethostname() or "UNKNOWN"


def get_system_uptime_seconds():
    try:
        get_tick_count64 = ctypes.windll.kernel32.GetTickCount64
        get_tick_count64.restype = ctypes.c_ulonglong
        return int(get_tick_count64() // 1000)
    except Exception:
        return int(time.monotonic())


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    def __init__(self, guid_string):
        guid = uuid.UUID(guid_string)
        data4 = (ctypes.c_ubyte * 8).from_buffer_copy(guid.bytes[8:])
        super().__init__(guid.time_low, guid.time_mid, guid.time_hi_version, data4)


def get_windows_known_desktop():
    folder_id_desktop = GUID("B4BFCC3A-DB2C-424C-B029-7FE99A87C641")
    path_ptr = ctypes.c_void_p()
    result = ctypes.windll.shell32.SHGetKnownFolderPath(
        ctypes.byref(folder_id_desktop),
        0,
        None,
        ctypes.byref(path_ptr),
    )
    if result != 0 or not path_ptr.value:
        return ""

    try:
        return ctypes.wstring_at(path_ptr.value)
    finally:
        ctypes.windll.ole32.CoTaskMemFree(path_ptr)


def get_desktop_dir():
    desktop = ""
    try:
        desktop = get_windows_known_desktop()
    except Exception:
        desktop = ""

    if not desktop:
        desktop = os.path.join(os.path.expanduser("~"), "Desktop")
    if not desktop or not os.path.isdir(desktop):
        desktop = os.path.join(os.environ.get("USERPROFILE", os.getcwd()), "Desktop")

    os.makedirs(desktop, exist_ok=True)
    return desktop


def get_desktop_accounts_path():
    return get_desktop_file_path("accounts.txt")


def get_desktop_file_path(file_name):
    safe_name = os.path.basename(str(file_name or "")).strip()
    if not safe_name:
        raise ValueError("文件名为空")
    return os.path.join(get_desktop_dir(), safe_name)


def save_account_to_desktop(account_text: str) -> str:
    account_text = account_text.strip()
    if not account_text:
        return "账号内容为空"

    accounts_path = get_desktop_accounts_path()
    with open(accounts_path, "w", encoding="utf-8") as f:
        f.write(account_text + "\n")
    return f"账号已保存到: {accounts_path}"


def find_steam_login_path():
    if getattr(sys, "frozen", False):
        return os.path.abspath(sys.executable)

    script_dir = os.path.dirname(os.path.abspath(__file__))
    candidates = [
        os.path.join(script_dir, STEAM_LOGIN_FILE),
        os.path.join(get_desktop_dir(), STEAM_LOGIN_FILE),
        os.path.join(os.getcwd(), STEAM_LOGIN_FILE),
    ]

    for path in candidates:
        if os.path.exists(path):
            return os.path.abspath(path)
    return ""


def sync_account_for_steam_login(account_text: str, steam_login_path: str):
    steam_dir = (
        os.path.dirname(os.path.abspath(sys.executable))
        if getattr(sys, "frozen", False)
        else os.path.dirname(os.path.abspath(steam_login_path))
    )
    accounts_path = os.path.join(steam_dir, "accounts.txt")
    with open(accounts_path, "w", encoding="utf-8") as f:
        f.write(account_text.strip() + "\n")
    return accounts_path


def start_steam_login(account_text: str) -> str:
    steam_login_path = find_steam_login_path()
    if not steam_login_path:
        return f"未找到 {STEAM_LOGIN_FILE}，账号已保存但未启动"

    accounts_path = sync_account_for_steam_login(account_text, steam_login_path)
    steam_dir = os.path.dirname(steam_login_path)

    try:
        command = (
            [sys.executable, STEAM_LOGIN_ARG]
            if getattr(sys, "frozen", False)
            else [sys.executable, steam_login_path]
        )
        process = subprocess.Popen(
            command,
            cwd=steam_dir,
            stdin=subprocess.PIPE,
            text=True,
            creationflags=CREATE_NEW_CONSOLE,
        )
        if process.stdin:
            process.stdin.write("1\n")
            process.stdin.flush()
            process.stdin.close()
        return f"已启动 steam_login.py，账号文件: {accounts_path}"
    except Exception as exc:
        return f"启动 steam_login.py 失败: {exc}"


def save_file_to_desktop(payload_text: str) -> str:
    payload = json.loads(payload_text)
    file_name = os.path.basename(str(payload.get("name") or "")).strip()
    encoded_data = payload.get("data")
    if not file_name:
        return "文件名为空"
    if encoded_data is None:
        return "文件内容为空"

    file_path = get_desktop_file_path(file_name)
    file_data = b""
    if encoded_data:
        file_data = base64.b64decode(encoded_data.encode("ascii"), validate=True)
    with open(file_path, "wb") as f:
        f.write(file_data)
    return f"文件已保存到: {file_path}"


def begin_file_transfer(payload_text: str):
    payload = json.loads(payload_text)
    file_name = os.path.basename(str(payload.get("name") or "")).strip()
    if not file_name:
        raise ValueError("文件名为空")

    file_path = get_desktop_file_path(file_name)
    file_obj = open(file_path, "wb")
    return {
        "name": file_name,
        "path": file_path,
        "file": file_obj,
        "bytes": 0,
    }


def write_file_transfer_chunk(file_transfer, encoded_chunk: str):
    if file_transfer is None:
        raise RuntimeError("没有正在接收的文件")
    if not encoded_chunk:
        return

    data = base64.b64decode(encoded_chunk.encode("ascii"), validate=True)
    file_transfer["file"].write(data)
    file_transfer["bytes"] += len(data)


def finish_file_transfer(file_transfer):
    if file_transfer is None:
        raise RuntimeError("没有正在接收的文件")

    file_transfer["file"].close()
    return f"文件已保存到桌面: {file_transfer['path']} ({file_transfer['bytes']} bytes)"


def read_current_account_name():
    accounts_path = get_desktop_accounts_path()
    if not os.path.exists(accounts_path):
        return ""

    with open(accounts_path, "r", encoding="utf-8") as f:
        for raw in f:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            for delimiter in ("----", "|", ",", " "):
                if delimiter in line:
                    parts = [part.strip() for part in line.split(delimiter) if part.strip()]
                    if parts:
                        return parts[0]
            return line
    return ""


def _runtime_result_path(base_dir: str) -> str:
    return os.path.join(base_dir, "__runtime__", HAF_COIN_RESULT_FILE_NAME)


def _iter_haf_coin_result_paths():
    """
    兼容源码运行、打包运行、从桌面启动、工作目录变化等情况。
    避免 OCR 已经写出 json，但被控端读错 __runtime__ 导致主控一直显示“未识别”。
    """
    candidates = []

    def add(path):
        path = os.path.abspath(str(path or ""))
        if path and path not in candidates:
            candidates.append(path)

    add(HAF_COIN_RESULT_FILE)
    add(_runtime_result_path(get_app_base_dir()))
    add(_runtime_result_path(os.path.dirname(os.path.abspath(__file__))))
    add(_runtime_result_path(os.getcwd()))

    try:
        if getattr(sys, "_MEIPASS", None):
            add(_runtime_result_path(getattr(sys, "_MEIPASS")))
    except Exception:
        pass

    try:
        steam_login_path = find_steam_login_path()
        if steam_login_path:
            add(_runtime_result_path(os.path.dirname(os.path.abspath(steam_login_path))))
    except Exception:
        pass

    try:
        add(_runtime_result_path(get_desktop_dir()))
    except Exception:
        pass

    return candidates


def _extract_haf_coin_text(payload):
    for key in (
        "text",
        "best_score_result",
        "best_result",
        "result",
        "normalized",
        "normalized_text",
        "value",
        "code",
    ):
        value = payload.get(key)
        if isinstance(value, dict):
            value = value.get("text") or value.get("value") or value.get("result")
        if value is None:
            continue

        text = str(value).strip()
        if text:
            return text

    lines = payload.get("lines") or payload.get("results") or []
    if isinstance(lines, list):
        parts = []
        for item in lines:
            if isinstance(item, dict):
                value = item.get("text") or item.get("value")
            else:
                value = item

            value = str(value or "").strip()
            if value:
                parts.append(value)

        if parts:
            return ",".join(parts)

    return ""


def read_haf_coin_result():
    existing_paths = [
        path for path in _iter_haf_coin_result_paths()
        if os.path.exists(path)
    ]
    if not existing_paths:
        return None

    result_path = max(existing_paths, key=lambda p: os.path.getmtime(p))

    try:
        with open(result_path, "r", encoding="utf-8") as f:
            payload = json.load(f)
    except Exception:
        return None

    if not isinstance(payload, dict):
        return None

    text = _extract_haf_coin_text(payload)
    score = payload.get("score")
    updated_at = payload.get("updated_at")

    if updated_at is None:
        try:
            updated_at = os.path.getmtime(result_path)
        except Exception:
            updated_at = time.time()

    return {
        "text": text,
        "score": score,
        "updated_at": updated_at,
        "path": result_path,
    }


async def run_cmd(cmd: str) -> str:
    try:
        result = subprocess.check_output(
            cmd,
            shell=True,
            stdin=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=15,
        )
        return result
    except Exception as e:
        return f"执行异常: {str(e)}"


async def send_line(writer, write_lock, text):
    async with write_lock:
        writer.write((text.rstrip("\n") + "\n").encode("utf-8"))
        await writer.drain()


async def report_haf_coin_loop(writer, write_lock):
    last_key = None

    while True:
        result = read_haf_coin_result()
        if result is not None:
            text = str(result.get("text") or "").strip()
            key = (
                text,
                result.get("score"),
                result.get("updated_at"),
                result.get("path"),
            )

            # 只在识别到有效文本时上报，避免空 haf_coin 把主控表格刷回“未识别”
            if text and key != last_key:
                await send_line(writer, write_lock, f"haf_coin {text}")
                last_key = key

        await asyncio.sleep(HAF_COIN_REPORT_INTERVAL)


async def client_loop():
    while True:
        haf_coin_task = None
        try:
            reader, writer = await asyncio.open_connection(SERVER_IP, SERVER_PORT)
            write_lock = asyncio.Lock()
            machine_name = get_machine_name()
            writer.write(f"hello {machine_name}\n".encode("utf-8"))
            writer.write(f"device_name {machine_name}\n".encode("utf-8"))
            current_account = read_current_account_name()
            if current_account:
                writer.write(f"current_account {current_account}\n".encode("utf-8"))
            await writer.drain()
            haf_coin_task = asyncio.create_task(report_haf_coin_loop(writer, write_lock))

            pending = ""
            file_transfer = None
            while True:
                data = await reader.read(1024)
                if not data:
                    break

                pending += data.decode("utf-8", errors="ignore")
                if "\n" not in pending:
                    continue

                parts = pending.split("\n")
                pending = parts.pop()
                msg_list = [part.strip() for part in parts if part.strip()]

                if not msg_list:
                    continue

                results = []
                for msg in msg_list:
                    if msg.startswith("send "):
                        text = msg.replace("send ", "", 1)
                        ctypes.windll.user32.MessageBoxW(0, text, "系统提示", 0)
                        res = "弹窗发送成功"

                    elif msg.startswith("account "):
                        account_text = msg.replace("account ", "", 1)
                        account_res = save_account_to_desktop(account_text)
                        steam_res = start_steam_login(account_text)
                        res = f"{account_res}\n{steam_res}"

                    elif msg.startswith("file_begin "):
                        payload_text = msg.replace("file_begin ", "", 1)
                        try:
                            if file_transfer is not None:
                                file_transfer["file"].close()
                            file_transfer = begin_file_transfer(payload_text)
                            res = f"开始接收文件: {file_transfer['name']}"
                        except Exception as exc:
                            file_transfer = None
                            res = f"文件接收失败: {exc}"

                    elif msg.startswith("file_chunk "):
                        encoded_chunk = msg.replace("file_chunk ", "", 1)
                        try:
                            write_file_transfer_chunk(file_transfer, encoded_chunk)
                            res = ""
                        except Exception as exc:
                            res = f"文件分块写入失败: {exc}"

                    elif msg == "file_end":
                        try:
                            res = finish_file_transfer(file_transfer)
                        except Exception as exc:
                            res = f"文件保存失败: {exc}"
                        finally:
                            file_transfer = None

                    elif msg.startswith("file "):
                        payload_text = msg.replace("file ", "", 1)
                        try:
                            res = save_file_to_desktop(payload_text)
                        except Exception as exc:
                            res = f"文件保存失败: {exc}"

                    elif msg.startswith("cmd "):
                        cmd_text = msg.replace("cmd ", "", 1)
                        res = await run_cmd(cmd_text)

                    elif msg == "get_uptime":
                        res = f"uptime {get_system_uptime_seconds()}"

                    elif msg.startswith("kill "):
                        p_name = msg.replace("kill ", "", 1)
                        res = await run_cmd(f"taskkill /f /im {p_name}")

                    elif msg == "shutdown":
                        os.system("shutdown /s /t 0")
                        res = "正在关机"

                    elif msg == "reboot":
                        os.system("shutdown /r /t 0")
                        res = "正在重启"

                    else:
                        res = f"未知指令: {msg}"
                    if res:
                        results.append(res)

                if results:
                    await send_line(writer, write_lock, "\n".join(results))

        except Exception:
            pass
        finally:
            if haf_coin_task is not None:
                haf_coin_task.cancel()
                try:
                    await haf_coin_task
                except asyncio.CancelledError:
                    pass
                except Exception:
                    pass

        await asyncio.sleep(3)


if __name__ == "__main__":
    # PyInstaller bundled sub-entry dispatch.
    # Each sub-module receives a clean sys.argv so argparse will not see
    # the dispatch flag itself, for example --auto-flow.
    arg = sys.argv[1] if len(sys.argv) > 1 else ""
    dispatch = {
        STEAM_LOGIN_ARG: "steam_login",
        "--auto-flow": "auto_flow",
        "--auto-pick": "auto_pick",
        "--auto-run": "auto_run",
        "--auto-exit": "auto_exit",
        "--bumen": "bumen",
    }
    if arg in dispatch:
        module_name = dispatch[arg]
        sys.argv = [module_name + ".py"] + sys.argv[2:]
        runpy.run_module(module_name, run_name="__main__")
    else:
        asyncio.run(client_loop())
