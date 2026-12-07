# -*- coding: utf-8 -*-
"""
Codex Key Switcher — 贴在 Codex 窗口边上的钥匙切换小条。

功能:
- 在「账号订阅」与任意多个「API 档案」之间一键切换 Codex 的线路。
- 档案全部由 profiles.json 驱动: 想加几条加几条, 名字随便改, 改完小条自动重载。
- 钥匙只存本机: 粘贴后用 Windows DPAPI (CurrentUser) 加密保存, 不进 profiles.json,
  不进仓库, 日志永不记录钥匙内容。

切换模式 (profiles.json -> settings.mode):
- standalone (默认): 本工具直接改 Codex 的 config.toml。原理与鲸鱼等切换器相同:
  用一个固定的 provider id 写 [model_providers.<id>] 段 ——
  订阅档写 requires_openai_auth = true; API 档写 base_url, 并挂一个 auth 命令,
  由随附的 token-broker.ps1 在 Codex 需要时解密当前钥匙并输出。
  provider id 恒定, 所以会话/历史不需要迁移。改 config 前自动备份。
- whale: 兼容已有的鲸鱼 (api-balance-whale) 环境: 换它的 provider-token.dpapi
  后调用它的 provider-route.mjs --apply-toggle 完成切换。

命令行 (无界面, 便于脚本/自测):
  pythonw switcher.py                启动小条 (默认)
  python  switcher.py --detect       打印当前生效档案 id
  python  switcher.py --switch <id>  切换到指定档案
  python  switcher.py --save-key <id>  从 stdin 读一行钥匙并加密保存
  python  switcher.py --clear-key <id> 清除某档案的钥匙
"""
import base64
import ctypes
import hashlib
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
from ctypes import wintypes

BASE = os.path.dirname(os.path.abspath(__file__))
PROFILES_FILE = os.path.join(BASE, "profiles.json")
EXAMPLE_FILE = os.path.join(BASE, "profiles.example.json")
KEYS_DIR = os.path.join(BASE, "keys")
BACKUP_DIR = os.path.join(BASE, "backups")
STATE_FILE = os.path.join(BASE, "state.json")
LOG_FILE = os.path.join(BASE, "switcher.log")
STATUS_FILE = os.path.join(BASE, "strip-status.json")
CURRENT_TOKEN_FILE = os.path.join(BASE, "current-token.dpapi")
BROKER_PS1 = os.path.join(BASE, "token-broker.ps1")

APPSFOLDER = r"shell:AppsFolder\OpenAI.Codex_2p2nqsd0c76g0!App"
DEFAULT_PROVIDER_ID = "key_switcher"

DEFAULT_CONFIG = {
    "settings": {
        "mode": "standalone",
        "provider_id": DEFAULT_PROVIDER_ID,
        "codex_home": "",
        "restart_codex_on_switch": True,
        "whale": {"route_mjs": "", "node": ""},
    },
    "profiles": [
        {"id": "subscription", "name": "会员订阅", "type": "subscription", "model": ""},
        {"id": "project-a", "name": "项目A", "type": "api",
         "base_url": "https://your-relay.example.com", "model": ""},
        {"id": "project-b", "name": "项目B", "type": "api",
         "base_url": "https://your-relay.example.com", "model": ""},
    ],
}


# ---------------------------------------------------------------- config
def load_config():
    for path in (PROFILES_FILE, EXAMPLE_FILE):
        try:
            with open(path, encoding="utf-8") as f:
                cfg = json.load(f)
            st = dict(DEFAULT_CONFIG["settings"])
            st.update(cfg.get("settings") or {})
            profiles = cfg.get("profiles") or DEFAULT_CONFIG["profiles"]
            return {"settings": st, "profiles": profiles}
        except Exception:
            continue
    return json.loads(json.dumps(DEFAULT_CONFIG))


CFG = load_config()
SETTINGS = CFG["settings"]
PROFILES = CFG["profiles"]


def reload_config():
    global CFG, SETTINGS, PROFILES
    CFG = load_config()
    SETTINGS = CFG["settings"]
    PROFILES = CFG["profiles"]


def profile_by_id(pid):
    for p in PROFILES:
        if p.get("id") == pid:
            return p
    return None


def subscription_profile():
    for p in PROFILES:
        if p.get("type") == "subscription":
            return p
    return None


def codex_home():
    ch = (SETTINGS.get("codex_home") or "").strip()
    if ch:
        return os.path.expandvars(os.path.expanduser(ch))
    env = os.environ.get("CODEX_HOME")
    if env:
        return env
    return os.path.join(os.path.expanduser("~"), ".codex")


def config_file():
    return os.path.join(codex_home(), "config.toml")


def provider_id():
    return (SETTINGS.get("provider_id") or DEFAULT_PROVIDER_ID).strip() or DEFAULT_PROVIDER_ID


# ---------------------------------------------------------------- logging/state
def log(msg):
    try:
        line = time.strftime("%Y-%m-%d %H:%M:%S") + " " + str(msg) + "\n"
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line)
    except Exception:
        pass


def load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"profiles": {}, "switches": []}


def save_state(st):
    try:
        tmp = STATE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(st, f, ensure_ascii=False, indent=2)
        os.replace(tmp, STATE_FILE)
    except Exception:
        log("save_state failed:\n" + traceback.format_exc())


def sha256_bytes(b):
    return hashlib.sha256(b).hexdigest()


# ---------------------------------------------------------------- DPAPI
class DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _blob(data):
    buf = ctypes.create_string_buffer(data, len(data))
    return DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf


def dpapi_protect(data: bytes) -> bytes:
    blob_in, _buf = _blob(data)
    blob_out = DATA_BLOB()
    if not ctypes.windll.crypt32.CryptProtectData(
            ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out)):
        raise ctypes.WinError()
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(blob_out.pbData)


def dpapi_unprotect(data: bytes) -> bytes:
    blob_in, _buf = _blob(data)
    blob_out = DATA_BLOB()
    if not ctypes.windll.crypt32.CryptUnprotectData(
            ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out)):
        raise ctypes.WinError()
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(blob_out.pbData)


# ---------------------------------------------------------------- key storage
def key_path(profile_id_):
    return os.path.join(KEYS_DIR, profile_id_ + ".dpapi")


def profile_has_key(profile_id_):
    p = key_path(profile_id_)
    return os.path.isfile(p) and os.path.getsize(p) > 20


def profile_tail(profile_id_):
    st = load_state()
    return (st.get("profiles") or {}).get(profile_id_, {}).get("tail", "")


def save_profile_key(profile_id_, key_text):
    """Encrypt the key with DPAPI; store base64 text (token-broker format)."""
    key_text = (key_text or "").strip()
    if len(key_text) < 8:
        raise ValueError("钥匙太短")
    blob = dpapi_protect(key_text.encode("utf-8"))
    encoded = base64.b64encode(blob)
    os.makedirs(KEYS_DIR, exist_ok=True)
    tmp = key_path(profile_id_) + ".tmp"
    with open(tmp, "wb") as f:
        f.write(encoded)
    os.replace(tmp, key_path(profile_id_))
    st = load_state()
    st.setdefault("profiles", {})[profile_id_] = {
        "sha256": sha256_bytes(encoded),
        "tail": key_text[-4:],
        "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    save_state(st)
    log("key saved for profile " + profile_id_)


def clear_profile_key(profile_id_):
    p = key_path(profile_id_)
    if os.path.isfile(p):
        os.remove(p)
    st = load_state()
    st.setdefault("profiles", {}).pop(profile_id_, None)
    save_state(st)
    log("key cleared for profile " + profile_id_)


def read_key_bytes(profile_id_):
    try:
        with open(key_path(profile_id_), "rb") as f:
            return f.read()
    except Exception:
        return b""


# ---------------------------------------------------------------- TOML helpers
def _read_config_text():
    try:
        with open(config_file(), encoding="utf-8", errors="replace") as f:
            return f.read()
    except Exception:
        return ""


def _top_level_value(text, key):
    for ln in text.splitlines():
        s = ln.strip()
        if s.startswith("["):
            break
        m = re.match(r"^" + re.escape(key) + r"\s*=\s*[\"']([^\"']*)[\"']", s)
        if m:
            return m.group(1)
    return None


def _section_body(text, section):
    """Return the body text of [section] (without header), or None."""
    lines = text.splitlines()
    in_sec = False
    body = []
    for ln in lines:
        s = ln.strip()
        if s.startswith("["):
            if in_sec:
                break
            in_sec = (s == "[" + section + "]")
            continue
        if in_sec:
            body.append(ln)
    return "\n".join(body) if in_sec else None


def _remove_section(text, name):
    lines = text.replace("\r\n", "\n").split("\n")
    out = []
    removing = False
    for ln in lines:
        m = re.match(r"^\s*\[([^\]]+)\]\s*$", ln)
        if m:
            sec = m.group(1)
            removing = (sec == name or sec.startswith(name + "."))
        if not removing:
            out.append(ln)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out))


def _replace_top_level(text, key, value):
    lines = text.replace("\r\n", "\n").split("\n")
    first_section = next((i for i, l in enumerate(lines) if re.match(r"^\s*\[", l)), len(lines))
    matcher = re.compile(r"^\s*" + re.escape(key) + r"\s*=")
    rendered = '%s = "%s"' % (key, str(value).replace("\\", "\\\\").replace('"', '\\"'))
    for i in range(first_section):
        if matcher.match(lines[i]):
            lines[i] = rendered
            return "\n".join(lines)
    lines.insert(first_section, rendered)
    return "\n".join(lines)


def _toml_escape(s):
    return str(s).replace("\\", "\\\\").replace('"', '\\"')


# ---------------------------------------------------------------- standalone mode
def standalone_block(profile):
    pid = provider_id()
    if profile.get("type") == "subscription":
        return ('\n# Managed by codex-key-switcher.\n'
                '[model_providers.%s]\n'
                'name = "OpenAI"\n'
                'wire_api = "responses"\n'
                'requires_openai_auth = true\n' % pid)
    broker = _toml_escape(BROKER_PS1)
    token = _toml_escape(CURRENT_TOKEN_FILE)
    return ('\n# Managed by codex-key-switcher.\n'
            '[model_providers.%s]\n'
            'name = "OpenAI"\n'
            'base_url = "%s"\n'
            'wire_api = "responses"\n'
            '\n'
            '[model_providers.%s.auth]\n'
            'command = "powershell.exe"\n'
            'args = ["-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "%s", "%s"]\n'
            'timeout_ms = 5000\n'
            'refresh_interval_ms = 0\n'
            % (pid, _toml_escape(profile.get("base_url") or ""), pid, broker, token))


def backup_config():
    src = config_file()
    if not os.path.isfile(src):
        return None
    os.makedirs(BACKUP_DIR, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dst = os.path.join(BACKUP_DIR, "config-" + stamp + ".toml")
    shutil.copyfile(src, dst)
    return dst


def backup_current_token():
    if not os.path.isfile(CURRENT_TOKEN_FILE):
        return
    os.makedirs(BACKUP_DIR, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    shutil.copyfile(CURRENT_TOKEN_FILE, os.path.join(BACKUP_DIR, "token-" + stamp + ".dpapi"))


def standalone_apply(profile):
    """Rewrite config.toml for the given profile. Caller handles Codex restart."""
    text = _read_config_text()
    backup_config()
    pid = provider_id()
    text = _remove_section(text, "model_providers." + pid)
    text = _replace_top_level(text, "model_provider", pid)
    model = (profile.get("model") or "").strip()
    if model:
        text = _replace_top_level(text, "model", model)
    text = text.rstrip() + "\n" + standalone_block(profile)
    tmp = config_file() + ".ccswitch-tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, config_file())
    if profile.get("type") == "api":
        backup_current_token()
        tmp = CURRENT_TOKEN_FILE + ".tmp"
        with open(tmp, "wb") as f:
            f.write(read_key_bytes(profile["id"]))
        os.replace(tmp, CURRENT_TOKEN_FILE)
    log("standalone config written for profile " + profile["id"])


def standalone_detect():
    text = _read_config_text()
    if not text:
        return None
    if _top_level_value(text, "model_provider") != provider_id():
        return None
    body = _section_body(text, "model_providers." + provider_id())
    if body is None:
        return None
    if "requires_openai_auth" in body:
        sub = subscription_profile()
        return sub["id"] if sub else "subscription"
    if "base_url" in body:
        cur = b""
        try:
            with open(CURRENT_TOKEN_FILE, "rb") as f:
                cur = f.read()
        except Exception:
            pass
        if cur:
            for p in PROFILES:
                if p.get("type") == "api" and profile_has_key(p["id"]):
                    if read_key_bytes(p["id"]) == cur:
                        return p["id"]
        return "unknown-api"
    return None


# ---------------------------------------------------------------- whale mode
def whale_paths():
    ch = codex_home()
    wdir = os.path.join(ch, "whale-widget")
    return {
        "dir": wdir,
        "route_file": os.path.join(wdir, "provider-route.json"),
        "result_file": os.path.join(wdir, "provider-route-result.json"),
        "token_file": os.path.join(wdir, "provider-token.dpapi"),
        "route_mjs": (SETTINGS.get("whale") or {}).get("route_mjs") or "",
    }


def whale_mode_effective():
    text = _read_config_text()
    body = _section_body(text, "model_providers.whale_route")
    if body is not None:
        if "base_url" in body:
            return "relay"
        if "requires_openai_auth" in body:
            return "subscription"
    try:
        with open(whale_paths()["route_file"], encoding="utf-8") as f:
            return json.load(f).get("mode")
    except Exception:
        return None


def whale_detect():
    mode = whale_mode_effective()
    if mode == "subscription":
        sub = subscription_profile()
        return sub["id"] if sub else "subscription"
    if mode == "relay":
        try:
            with open(whale_paths()["token_file"], "rb") as f:
                cur = f.read()
        except Exception:
            cur = b""
        if cur:
            for p in PROFILES:
                if p.get("type") == "api" and profile_has_key(p["id"]):
                    if read_key_bytes(p["id"]) == cur:
                        return p["id"]
        return "unknown-relay"
    return None


def _resolve_node():
    cand = (SETTINGS.get("whale") or {}).get("node") or ""
    candidates = [cand] if cand else []
    candidates.append(r"C:\Program Files\nodejs\node.exe")
    for c in candidates:
        if c and os.path.isfile(c):
            return c
    import glob as _glob
    hits = sorted(_glob.glob(r"C:\Program Files\WindowsApps\OpenAI.Codex_*\app\resources\cua_node\bin\node.exe"),
                  reverse=True)
    return hits[0] if hits else "node"


def _whale_run_toggle():
    wp = whale_paths()
    node = _resolve_node()
    env = dict(os.environ)
    env["CODEX_HOME"] = codex_home()
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
    subprocess.Popen([node, wp["route_mjs"], "--apply-toggle"], env=env,
                     creationflags=flags, close_fds=True)
    log("whale apply-toggle launched via " + node)


def _whale_wait_result(expect_mode, before_mtime, timeout=150):
    result_file = whale_paths()["result_file"]
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if os.path.getmtime(result_file) > before_mtime:
                with open(result_file, encoding="utf-8") as f:
                    res = json.load(f)
                if res.get("mode") == expect_mode:
                    return bool(res.get("ok")), res.get("message", "")
        except Exception:
            pass
        time.sleep(1.0)
    return False, "timeout"


def _whale_swap_token(profile_id_):
    wp = whale_paths()
    data = read_key_bytes(profile_id_)
    if os.path.isfile(wp["token_file"]):
        os.makedirs(BACKUP_DIR, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        shutil.copyfile(wp["token_file"], os.path.join(BACKUP_DIR, "whale-token-" + stamp + ".dpapi"))
    tmp = wp["token_file"] + ".ccswitch-tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, wp["token_file"])
    log("whale token file swapped to profile " + profile_id_)


def whale_switch(profile):
    target = profile["id"]
    is_sub = profile.get("type") == "subscription"
    wp = whale_paths()
    result_file = wp["result_file"]
    if is_sub:
        if whale_mode_effective() != "subscription":
            before = os.path.getmtime(result_file) if os.path.isfile(result_file) else 0
            _whale_run_toggle()
            ok, msg = _whale_wait_result("subscription", before)
            if not ok:
                return False, "切换失败：" + msg
    else:
        if not profile_has_key(target):
            return False, "先填钥匙"
        _whale_swap_token(target)
        if whale_mode_effective() == "subscription":
            before = os.path.getmtime(result_file) if os.path.isfile(result_file) else 0
            _whale_run_toggle()
            ok, msg = _whale_wait_result("relay", before)
            if not ok:
                return False, "切换失败：" + msg
        else:
            restart_codex()
    return True, "已切换"


# ---------------------------------------------------------------- detect / switch dispatch
def detect_active():
    try:
        if SETTINGS.get("mode") == "whale":
            return whale_detect()
        return standalone_detect()
    except Exception:
        log("detect_active error:\n" + traceback.format_exc())
        return None


def stop_codex():
    script = ("$p=Get-Process ChatGPT -ErrorAction SilentlyContinue|Where-Object {$_.MainWindowHandle -ne 0}"
              "|Select-Object -First 1;if($p){$p.CloseMainWindow()|Out-Null;Wait-Process -Id $p.Id -Timeout 15"
              " -ErrorAction SilentlyContinue};Get-Process ChatGPT -ErrorAction SilentlyContinue"
              "|Stop-Process -Force -ErrorAction SilentlyContinue")
    subprocess.run(["powershell.exe", "-NoProfile", "-Command", script],
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=45)


def start_codex():
    subprocess.Popen(["explorer.exe", APPSFOLDER],
                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def restart_codex():
    stop_codex()
    time.sleep(1.0)
    start_codex()
    log("codex restarted")


def do_switch(target, restart=None):
    """Blocking switch; returns (ok, message)."""
    profile = profile_by_id(target)
    if profile is None:
        return False, "档案不存在: " + str(target)
    current = detect_active()
    if target == current:
        return True, "已是当前线路"
    if profile.get("type") == "api" and not profile_has_key(target):
        return False, "先填钥匙"
    if restart is None:
        restart = bool(SETTINGS.get("restart_codex_on_switch", True))
    try:
        if SETTINGS.get("mode") == "whale":
            ok, msg = whale_switch(profile)
            if not ok:
                return False, msg
        else:
            if restart:
                stop_codex()
            standalone_apply(profile)
            if restart:
                start_codex()
        if restart:
            deadline = time.time() + 60
            while time.time() < deadline:
                if find_codex_window() is not None:
                    break
                time.sleep(1.0)
            time.sleep(1.0)
        now = detect_active()
        st = load_state()
        st.setdefault("switches", []).append({
            "ts": time.strftime("%Y-%m-%d %H:%M:%S"), "from": current,
            "to": target, "ok": now == target})
        st["switches"] = st["switches"][-50:]
        save_state(st)
        if now == target:
            log("switch ok: %s -> %s" % (current, target))
            return True, "已切换"
        log("switch verify mismatch: want %s got %s" % (target, now))
        return False, "切换后状态不对，请看日志"
    except Exception:
        log("do_switch error:\n" + traceback.format_exc())
        return False, "切换出错，请看日志"


# ---------------------------------------------------------------- window tracking
user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
try:
    ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
except Exception:
    pass


class RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def _exe_basename(pid):
    h = kernel32.OpenProcess(0x1000, False, pid)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return buf.value.replace("/", "\\").split("\\")[-1]
        return ""
    finally:
        kernel32.CloseHandle(h)


def _window_title(hwnd):
    n = user32.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def _is_cloaked(hwnd):
    try:
        val = ctypes.c_int(0)
        hr = ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(val), 4)
        return hr == 0 and val.value != 0
    except Exception:
        return False


def find_codex_window():
    """Return (hwnd, (l,t,r,b), iconic) for the main ChatGPT window, or None."""
    candidates = []

    def cb(hwnd, _lp):
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            if user32.GetWindow(hwnd, 4) != 0:  # GW_OWNER
                return True
            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if _exe_basename(pid.value) != "ChatGPT.exe":
                return True
            r = RECT()
            if not user32.GetWindowRect(hwnd, ctypes.byref(r)):
                return True
            w, h = r.right - r.left, r.bottom - r.top
            if w < 600 or h < 450:
                return True
            if not _window_title(hwnd):
                return True
            if _is_cloaked(hwnd):
                return True
            candidates.append((hwnd, (r.left, r.top, r.right, r.bottom),
                               bool(user32.IsIconic(hwnd)), w * h))
        except Exception:
            pass
        return True

    user32.EnumWindows(EnumWindowsProc(cb), 0)
    if not candidates:
        return None
    candidates.sort(key=lambda c: c[3], reverse=True)
    hwnd, rect, iconic, _area = candidates[0]
    return hwnd, rect, iconic


def _root_of(hwnd):
    if not hwnd:
        return 0
    try:
        return user32.GetAncestor(hwnd, 2)  # GA_ROOT
    except Exception:
        return hwnd


# ---------------------------------------------------------------- UI
import tkinter as tk

STRIP_W = 198
ROW_H = 30


def strip_height(n_profiles):
    return 96 + ROW_H * max(1, n_profiles)


class Strip:
    def __init__(self):
        os.makedirs(KEYS_DIR, exist_ok=True)
        os.makedirs(BACKUP_DIR, exist_ok=True)
        self.busy = False
        self.result_q = queue.Queue()
        self.active = detect_active()
        self.visible = False
        self.last_status_write = 0
        self.tick_count = 0
        self.profiles_mtime = self._profiles_mtime()

        self.root = tk.Tk()
        self.root.title("CodexKeySwitcherStrip")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.configure(bg="#ffffff")
        self.strip_h = strip_height(len(PROFILES))
        self.root.geometry("%dx%d+0+0" % (STRIP_W, self.strip_h))

        outer = tk.Frame(self.root, bg="#ffffff", highlightthickness=1,
                         highlightbackground="#c9ccd4", highlightcolor="#c9ccd4")
        outer.pack(fill="both", expand=True)
        self.outer = outer

        title_row = tk.Frame(outer, bg="#ffffff")
        title_row.pack(fill="x", padx=12, pady=(8, 2))
        tk.Label(title_row, text="钥匙切换", font=("Microsoft YaHei UI", 11, "bold"),
                 bg="#ffffff", fg="#202124").pack(side="left")
        quit_lbl = tk.Label(title_row, text="✕", font=("Microsoft YaHei UI", 10),
                            bg="#ffffff", fg="#80868b", cursor="hand2")
        quit_lbl.pack(side="right")
        quit_lbl.bind("<Button-1>", lambda _e: self.quit())

        self.rows_frame = tk.Frame(outer, bg="#ffffff")
        self.rows_frame.pack(fill="x")
        self.rows = {}
        self._build_rows()

        tk.Frame(outer, bg="#e8eaed", height=1).pack(fill="x", padx=10, pady=(6, 4))
        foot = tk.Frame(outer, bg="#ffffff")
        foot.pack(fill="x", padx=12, pady=(0, 8))
        self.status_lbl = tk.Label(foot, text="点一条即切换", font=("Microsoft YaHei UI", 8),
                                   bg="#ffffff", fg="#80868b")
        self.status_lbl.pack(side="left")
        set_lbl = tk.Label(foot, text="设置钥匙", font=("Microsoft YaHei UI", 8, "underline"),
                           bg="#ffffff", fg="#1a73e8", cursor="hand2")
        set_lbl.pack(side="right")
        set_lbl.bind("<Button-1>", lambda _e: self.open_settings())

        self.root.update_idletasks()
        # winfo_id() is the inner content window; the real top-level is its GA_ROOT
        # ancestor. GetParent() returns a wrapper that SetWindowPos cannot move.
        self.hwnd = user32.GetAncestor(self.root.winfo_id(), 2) or self.root.winfo_id()
        self._apply_noactivate()
        self.root.withdraw()
        self.refresh_rows()
        log("strip started, active=%s profiles=%d" % (self.active, len(PROFILES)))
        self.root.after(200, self.tick)
        self.root.mainloop()

    def _profiles_mtime(self):
        try:
            return os.path.getmtime(PROFILES_FILE)
        except Exception:
            return 0

    def _build_rows(self):
        for child in self.rows_frame.winfo_children():
            child.destroy()
        self.rows = {}
        for p in PROFILES:
            pid = p.get("id")
            row = tk.Frame(self.rows_frame, bg="#ffffff")
            row.pack(fill="x", padx=6, pady=1)
            chk = tk.Label(row, text="", width=2, font=("Microsoft YaHei UI", 11, "bold"),
                           bg="#ffffff", fg="#1a73e8")
            chk.pack(side="left")
            lbl = tk.Label(row, text=p.get("name") or pid, font=("Microsoft YaHei UI", 11),
                           bg="#ffffff", fg="#202124")
            lbl.pack(side="left")
            hint = tk.Label(row, text="", font=("Microsoft YaHei UI", 8),
                            bg="#ffffff", fg="#9aa0a6")
            hint.pack(side="right", padx=(0, 6))
            for w in (row, chk, lbl, hint):
                w.bind("<Button-1>", lambda _e, pp=pid: self.on_click(pp))
                w.bind("<Enter>", lambda _e, r=row: self._hover(r, True))
                w.bind("<Leave>", lambda _e, r=row: self._hover(r, False))
            self.rows[pid] = {"row": row, "chk": chk, "lbl": lbl, "hint": hint}

    def _apply_noactivate(self):
        try:
            GWL_EXSTYLE = -20
            WS_EX_NOACTIVATE = 0x08000000
            WS_EX_TOOLWINDOW = 0x00000080
            WS_EX_APPWINDOW = 0x00040000
            style = user32.GetWindowLongW(self.hwnd, GWL_EXSTYLE)
            style = (style | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW
            user32.SetWindowLongW(self.hwnd, GWL_EXSTYLE, style)
        except Exception:
            log("apply_noactivate failed:\n" + traceback.format_exc())

    def _hover(self, row, on):
        if self.busy:
            return
        for pid, parts in self.rows.items():
            if parts["row"] is row:
                base = "#e8f0fe" if pid == self.active else "#ffffff"
                color = "#f1f3f4" if on else base
                for w in (parts["row"], parts["chk"], parts["lbl"], parts["hint"]):
                    try:
                        w.configure(bg=color)
                    except Exception:
                        pass

    def refresh_rows(self):
        for p in PROFILES:
            pid = p.get("id")
            if pid not in self.rows:
                continue
            parts = self.rows[pid]
            is_active = (pid == self.active)
            parts["chk"].configure(text="✓" if is_active else "")
            bg = "#e8f0fe" if is_active else "#ffffff"
            for w in (parts["row"], parts["chk"], parts["lbl"], parts["hint"]):
                try:
                    w.configure(bg=bg)
                except Exception:
                    pass
            if p.get("type") == "subscription":
                parts["hint"].configure(text="")
            elif is_active:
                parts["hint"].configure(text="使用中")
            elif profile_has_key(pid):
                tail = profile_tail(pid)
                parts["hint"].configure(text=("尾号 " + tail) if tail else "已保存")
            else:
                parts["hint"].configure(text="先填钥匙")

    def set_status(self, text):
        try:
            self.status_lbl.configure(text=text)
        except Exception:
            pass

    def on_click(self, pid):
        if self.busy:
            return
        if pid == self.active:
            self.set_status("已是当前线路")
            return
        profile = profile_by_id(pid)
        if profile and profile.get("type") == "api" and not profile_has_key(pid):
            self.set_status("先给这条线填钥匙")
            self.open_settings(flash=pid)
            return
        self.busy = True
        self.set_status("切换中…")
        threading.Thread(target=self._switch_worker, args=(pid,), daemon=True).start()

    def _switch_worker(self, pid):
        ok, msg = do_switch(pid)
        self.result_q.put((ok, msg))

    def quit(self):
        log("strip quit by user")
        try:
            self.root.destroy()
        finally:
            os._exit(0)

    # ---------------- settings window ----------------
    def open_settings(self, flash=None):
        win = getattr(self, "_settings_win", None)
        if win is not None:
            try:
                if win.winfo_exists():
                    win.lift()
                    win.focus_force()
                    return
            except Exception:
                pass
        self._settings_win = build_settings(self.root, on_change=self._settings_changed, flash=flash)

    def _settings_changed(self):
        self.active = detect_active()
        self.refresh_rows()

    # ---------------- main loop ----------------
    def tick(self):
        try:
            self._poll_results()
            self.tick_count += 1
            mt = self._profiles_mtime()
            if mt != self.profiles_mtime:
                self.profiles_mtime = mt
                reload_config()
                self.strip_h = strip_height(len(PROFILES))
                self._build_rows()
                self.active = detect_active()
                self.refresh_rows()
                log("profiles.json reloaded, %d profiles" % len(PROFILES))
            found = find_codex_window()
            show = False
            strip_rect = None
            codex_rect = None
            if found is not None:
                hwnd, rect, iconic = found
                codex_rect = rect
                if not iconic:
                    x = rect[2] - STRIP_W - 10
                    y = rect[1] + 84
                    if x < rect[0] + 8:
                        x = rect[0] + 8
                    strip_rect = (x, y, x + STRIP_W, y + self.strip_h)
                    show = self._occlusion_ok(hwnd, strip_rect)
                    if show:
                        user32.SetWindowPos(self.hwnd, -1, x, y, STRIP_W, self.strip_h, 0x0010)
                        user32.ShowWindow(self.hwnd, 4)  # SW_SHOWNOACTIVATE
                        _r = wintypes.RECT()
                        user32.GetWindowRect(self.hwnd, ctypes.byref(_r))
                        if abs(_r.left - x) > 4 or abs(_r.top - y) > 4:
                            self.root.geometry("%dx%d+%d+%d" % (STRIP_W, self.strip_h, x, y))
                            log("strip pos fallback via geometry: was (%d,%d) want (%d,%d)"
                                % (_r.left, _r.top, x, y))
                    else:
                        user32.ShowWindow(self.hwnd, 0)
                else:
                    user32.ShowWindow(self.hwnd, 0)
            else:
                user32.ShowWindow(self.hwnd, 0)
            if show != self.visible:
                log("strip %s (codex_rect=%s strip_rect=%s)" % ("SHOW" if show else "HIDE", codex_rect, strip_rect))
                self.visible = show
                self._write_status(codex_rect, strip_rect)
            elif time.time() - self.last_status_write > 5:
                self._write_status(codex_rect, strip_rect)
            if self.tick_count % 5 == 0:
                new_active = detect_active()
                if new_active != self.active:
                    self.active = new_active
                    self.refresh_rows()
                    log("active changed -> %s" % new_active)
        except Exception:
            log("tick error:\n" + traceback.format_exc())
        self.root.after(300, self.tick)

    def _occlusion_ok(self, codex_hwnd, strip_rect):
        try:
            fg = user32.GetForegroundWindow()
            fg_root = _root_of(fg)
            if fg_root in (codex_hwnd, self.hwnd):
                return True
            pid = wintypes.DWORD(0)
            if fg:
                user32.GetWindowThreadProcessId(fg, ctypes.byref(pid))
                if pid.value == os.getpid():
                    return True
            cx = (strip_rect[0] + strip_rect[2]) // 2
            cy = (strip_rect[1] + strip_rect[3]) // 2
            pt = wintypes.POINT(cx, cy)
            top = user32.WindowFromPoint(pt)
            top_root = _root_of(top)
            return top_root in (codex_hwnd, self.hwnd)
        except Exception:
            return True

    def _write_status(self, codex_rect, strip_rect):
        self.last_status_write = time.time()
        try:
            data = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "visible": self.visible,
                    "codex_rect": codex_rect, "strip_rect": strip_rect,
                    "active": self.active, "busy": self.busy}
            tmp = STATUS_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
            os.replace(tmp, STATUS_FILE)
        except Exception:
            pass

    def _poll_results(self):
        try:
            while True:
                ok, msg = self.result_q.get_nowait()
                self.busy = False
                self.active = detect_active()
                self.refresh_rows()
                name = None
                p = profile_by_id(self.active) if self.active else None
                if p:
                    name = p.get("name")
                self.set_status(("已切到 " + str(name or self.active)) if ok else msg)
                log("switch result ok=%s msg=%s active=%s" % (ok, msg, self.active))
        except queue.Empty:
            pass


def build_settings(parent, on_change=None, flash=None):
    win = tk.Toplevel(parent)
    win.title("Codex 钥匙设置")
    win.geometry("470x360")
    win.configure(bg="#ffffff")
    win.attributes("-topmost", True)
    win.after(300, lambda: win.attributes("-topmost", False))

    tk.Label(win, text="API 钥匙（只存这台电脑，DPAPI 加密）",
             font=("Microsoft YaHei UI", 11, "bold"), bg="#ffffff", fg="#202124").pack(
                 anchor="w", padx=14, pady=(12, 2))
    active = detect_active()
    p = profile_by_id(active) if active else None
    cur_txt = (p.get("name") if p else None) or (active or "未识别")
    tk.Label(win, text="当前线路：%s（模式：%s）" % (cur_txt, SETTINGS.get("mode", "standalone")),
             font=("Microsoft YaHei UI", 9), bg="#ffffff", fg="#5f6368").pack(anchor="w", padx=14)

    entries = {}
    status_labels = {}

    def refresh_status():
        for prof in PROFILES:
            if prof.get("type") == "subscription":
                continue
            pid = prof["id"]
            status_labels[pid].configure(
                text="已保存 ✓" if profile_has_key(pid) else "未填",
                fg="#188038" if profile_has_key(pid) else "#9aa0a6")

    for prof in PROFILES:
        if prof.get("type") == "subscription":
            continue
        pid = prof["id"]
        row = tk.Frame(win, bg="#ffffff")
        row.pack(fill="x", padx=14, pady=(10, 0))
        tk.Label(row, text=prof.get("name") or pid, width=15, anchor="w",
                 font=("Microsoft YaHei UI", 10), bg="#ffffff", fg="#202124").pack(side="left")
        ent = tk.Entry(row, show="*", width=26, font=("Consolas", 10))
        ent.pack(side="left", padx=(0, 6))
        entries[pid] = ent

        def make_save(pp=pid):
            def _save():
                val = entries[pp].get()
                try:
                    save_profile_key(pp, val)
                    entries[pp].delete(0, "end")
                    refresh_status()
                    if on_change:
                        on_change()
                except Exception as e:
                    status_labels[pp].configure(text="保存失败：" + str(e), fg="#d93025")
            return _save

        tk.Button(row, text="保存", command=make_save(), font=("Microsoft YaHei UI", 9)).pack(side="left")

        def make_clear(pp=pid):
            def _clear():
                clear_profile_key(pp)
                refresh_status()
                if on_change:
                    on_change()
            return _clear

        tk.Button(row, text="清除", command=make_clear(), font=("Microsoft YaHei UI", 9)).pack(side="left", padx=(4, 0))
        st = tk.Label(win, text="", font=("Microsoft YaHei UI", 8), bg="#ffffff")
        st.pack(anchor="w", padx=14)
        status_labels[pid] = st
    refresh_status()
    if flash and flash in entries:
        entries[flash].focus_set()

    tk.Label(win, text="保存后点小条上对应的一行即可切换；切换会重启 Codex。\n"
                       "档案的名字、地址、增删在 profiles.json 里改，小条会自动重载。\n"
                       "钥匙经 Windows DPAPI 加密保存，只有本机当前账号能解开。",
             font=("Microsoft YaHei UI", 8), bg="#ffffff", fg="#80868b",
             justify="left").pack(anchor="w", padx=14, pady=(12, 0))
    return win


# ---------------------------------------------------------------- entry
def main():
    args = sys.argv[1:]
    if "--detect" in args:
        print(detect_active())
        return
    if "--switch" in args:
        target = args[args.index("--switch") + 1]
        restart = None
        if "--no-restart" in args:
            restart = False
        ok, msg = do_switch(target, restart=restart)
        print(json.dumps({"ok": ok, "message": msg, "active": detect_active()}, ensure_ascii=False))
        return
    if "--save-key" in args:
        pid = args[args.index("--save-key") + 1]
        key = sys.stdin.readline().strip()
        save_profile_key(pid, key)
        print(json.dumps({"ok": True, "profile": pid, "tail": profile_tail(pid)}, ensure_ascii=False))
        return
    if "--clear-key" in args:
        pid = args[args.index("--clear-key") + 1]
        clear_profile_key(pid)
        print(json.dumps({"ok": True, "profile": pid}, ensure_ascii=False))
        return
    mutex = kernel32.CreateMutexW(None, False, "CodexKeySwitcherStrip")
    if kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        return
    os.chdir(BASE)
    Strip()


if __name__ == "__main__":
    main()
