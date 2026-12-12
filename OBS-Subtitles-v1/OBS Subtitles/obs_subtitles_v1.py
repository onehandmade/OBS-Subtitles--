#!/usr/bin/env python3
"""
OBS Subtitles v1.0 (obs_subtitles_v1.py) - lightweight, fully local live subtitles for OBS, with a control UI,
a tray icon, an app window and global hotkeys.

Two sources, shown as separate colored lines:
  * mic  = your own voice (microphone)
  * game = what the game plays (Windows WASAPI loopback of an output device)

Recognition runs locally with faster-whisper (99 languages, auto-detect, and
optional translation to English). Everything is controlled from a web UI:

    Control UI :  http://localhost:8765/control      (opens automatically)
    OBS Browser Source URL :  http://localhost:8765/

Install (Windows): nothing to do by hand.
    Double-click "Start OBS Subtitles.ahk" (AutoHotkey v2; or the .bat). It installs Python
    if it is missing, and this script installs its own packages on the first run
    (faster-whisper, sounddevice, pyaudiowpatch, numpy, plus pywebview/pystray/pillow for
    the app window and tray icon). The speech model downloads on first use (~0.5 GB for "small").

Run:
    python obs_subtitles_v1.py                  (or double-click it after renaming to .pyw)
    python obs_subtitles_v1.py --port 9000 --no-open --reset --no-window

Easy launching: tick "Start with Windows" or press "Create desktop shortcut" in the
control UI. Launching it again while it runs just brings up the existing window.
Global hotkeys (Windows RegisterHotKey) are configurable in the UI.

Settings are saved next to this script in obs_subtitles_settings.json.
Overlay style changes apply live in OBS - no need to touch the Browser Source.
"""

import argparse
import copy
import ctypes
import json
import os
import queue
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

VERSION = "1.0"
HEADLESS = sys.stdout is None  # started with pythonw: there is no console
if sys.stdout is None or sys.stderr is None:
    # Without a console, send all messages and error tracebacks to obs_subtitles.log
    # (this also keeps libraries that write progress bars to stderr from crashing).
    try:
        _lp = os.path.join(os.path.dirname(os.path.abspath(__file__)), "obs_subtitles.log")
        if os.path.exists(_lp) and os.path.getsize(_lp) > 500000:
            os.remove(_lp)
        _log = open(_lp, "a", encoding="utf-8", buffering=1)
        _log.write("\n=== OBS Subtitles v" + VERSION + " start " + time.strftime("%Y-%m-%d %H:%M:%S") + " ===\n")
        if sys.stdout is None:
            sys.stdout = _log
        if sys.stderr is None:
            sys.stderr = _log
    except Exception:
        pass


def ensure_deps():
    """First run only: install any missing Python packages automatically."""
    import importlib
    import importlib.util
    if "--no-install" in sys.argv:
        return
    required = [("numpy", "numpy"), ("faster_whisper", "faster-whisper"),
                ("sounddevice", "sounddevice")]
    optional = []
    if os.name == "nt":
        required.append(("pyaudiowpatch", "pyaudiowpatch"))
        optional = [("webview", "pywebview"), ("pystray", "pystray"), ("PIL", "pillow")]

    def missing(items):
        return [pkg for mod, pkg in items if importlib.util.find_spec(mod) is None]

    kw = {}
    if HEADLESS:  # started with pythonw (no console): keep pip quiet and valid
        kw = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if os.name == "nt":
            kw["creationflags"] = 0x08000000  # CREATE_NO_WINDOW

    def pip(pkgs):
        return subprocess.call([sys.executable, "-m", "pip", "install",
                                "--disable-pip-version-check", *pkgs], **kw) == 0

    need = missing(required)
    if need:
        print("First run: installing " + ", ".join(need) + " (one time, a few minutes) ...", flush=True)
        if not pip(need):
            print("Some packages failed to install. Python 3.11 or 3.12 is the safest choice.")
    marker = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".optional_extras_failed")
    opt = missing(optional)
    if opt and not os.path.exists(marker):
        print("Installing optional extras (app window, tray icon) ...", flush=True)
        ok = all([pip([p]) for p in opt])  # one by one so one failure doesn't block the rest
        if not ok:
            try:
                open(marker, "w").write("skip optional extras on next start")
            except Exception:
                pass
    importlib.invalidate_caches()


ensure_deps()
if "--install-only" in sys.argv:  # used by the AutoHotkey launcher for the visible first-run setup
    print("Setup finished.", flush=True)
    sys.exit(0)

import numpy as np  # noqa: E402

SR = 16000  # Whisper sample rate
SETTINGS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                             "obs_subtitles_settings.json")

# ----------------------------------------------------------------------------
# Languages (Whisper codes) and models
# ----------------------------------------------------------------------------
LANGS = [
    ("auto", "Auto-detect"),
    ("hu", "Magyar - Hungarian"), ("en", "English"), ("de", "Deutsch - German"),
    ("fr", "Francais - French"), ("es", "Espanol - Spanish"), ("it", "Italiano - Italian"),
    ("pt", "Portugues - Portuguese"), ("nl", "Nederlands - Dutch"), ("pl", "Polski - Polish"),
    ("cs", "Cestina - Czech"), ("sk", "Slovencina - Slovak"), ("ro", "Romana - Romanian"),
    ("hr", "Hrvatski - Croatian"), ("sr", "Srpski - Serbian"), ("sl", "Slovenscina - Slovenian"),
    ("bg", "Bulgarian"), ("ru", "Russian"), ("uk", "Ukrainian"), ("el", "Greek"),
    ("tr", "Turkish"), ("sv", "Svenska - Swedish"), ("no", "Norsk - Norwegian"),
    ("da", "Dansk - Danish"), ("fi", "Suomi - Finnish"), ("et", "Estonian"),
    ("lv", "Latvian"), ("lt", "Lithuanian"), ("ja", "Japanese"), ("ko", "Korean"),
    ("zh", "Chinese"), ("yue", "Cantonese"), ("ar", "Arabic"), ("he", "Hebrew"),
    ("fa", "Persian"), ("hi", "Hindi"), ("bn", "Bengali"), ("ur", "Urdu"),
    ("id", "Indonesian"), ("ms", "Malay"), ("vi", "Vietnamese"), ("th", "Thai"),
    ("tl", "Tagalog"), ("sw", "Swahili"), ("af", "Afrikaans"), ("ca", "Catalan"),
    ("eu", "Basque"), ("gl", "Galician"), ("is", "Icelandic"), ("ga", "Irish"),
    ("cy", "Welsh"), ("sq", "Albanian"), ("mk", "Macedonian"), ("bs", "Bosnian"),
    ("be", "Belarusian"), ("ka", "Georgian"), ("hy", "Armenian"), ("az", "Azerbaijani"),
    ("kk", "Kazakh"), ("ta", "Tamil"), ("te", "Telugu"), ("mr", "Marathi"),
]
MODELS = ["tiny", "base", "small", "medium", "large-v3", "large-v3-turbo"]

DEFAULTS = {
    "ui_lang": "en",
    "beep": True, "autostart": False,
    # No Ctrl+Alt on purpose: on a Hungarian keyboard that is AltGr.
    "hotkeys": {
        "toggle_mic": "ctrl+shift+f7", "toggle_game": "ctrl+shift+f8",
        "toggle_all": "ctrl+shift+f9", "clear": "ctrl+shift+f10",
        "cycle_mic": "ctrl+shift+f11", "cycle_game": "ctrl+shift+f12",
        "panel": "ctrl+shift+f6",
    },
    "cycle": {"mic": "hu,en", "game": "en,hu"},
    "model": "small", "device": "auto", "compute": "default",
    "mic": {"enabled": True, "lang": "hu", "translate": False, "device": None, "thresh": 0.012},
    "game": {"enabled": True, "lang": "en", "translate": False, "device": "auto", "thresh": 0.010},
    "overlay": {
        "size": 40, "hold": 5, "lines": 3, "labels": False,
        "mic_label": "ME", "game_label": "GAME",
        "mic_color": "#ffffff", "game_color": "#ffe14d",
        "bg_opacity": 45, "position": "bottom", "font": "Segoe UI",
    },
}
S = copy.deepcopy(DEFAULTS)
STATUS = {"model": "not loaded", "mic": "off", "game": "off"}


def deep_merge(dst, src):
    """Merge src into dst, accepting only keys that already exist (whitelist)."""
    for k, v in src.items():
        if k not in dst:
            continue
        if isinstance(dst[k], dict) and isinstance(v, dict):
            deep_merge(dst[k], v)
        else:
            dst[k] = v


def load_settings():
    try:
        with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
            deep_merge(S, json.load(f))
    except Exception:
        pass


def save_settings():
    try:
        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(S, f, indent=2, ensure_ascii=False)
    except Exception as e:
        print("could not save settings:", e, file=sys.stderr)


# ----------------------------------------------------------------------------
# Broadcast to browser clients (Server-Sent Events)
# ----------------------------------------------------------------------------
clients = []
clients_lock = threading.Lock()


def send(obj):
    msg = json.dumps(obj, ensure_ascii=False)
    with clients_lock:
        for c in clients:
            c.put(msg)


def caption(src, text):
    send({"type": "caption", "src": src, "text": text, "t": time.strftime("%H:%M:%S")})
    print(f"[{src}] {text}", flush=True)


def set_status(**kw):
    STATUS.update(kw)
    send({"type": "status", "status": STATUS})
    tray_refresh()


def publish_settings():
    send({"type": "settings", "overlay": S["overlay"], "all": S})


# ----------------------------------------------------------------------------
# Utterance segmentation (simple energy gate; Whisper's own VAD cleans up after)
# ----------------------------------------------------------------------------
class Segmenter:
    def __init__(self, name, out_q, silence=0.7, max_len=8.0, min_len=0.5):
        self.name, self.out_q = name, out_q
        self.silence, self.max_len, self.min_len = silence, max_len, min_len
        self.peak = 0.0
        self.reset()

    def reset(self):
        self.pre = deque(maxlen=4)  # ~0.4 s pre-roll so the first syllable isn't cut
        self.buf, self.n, self.active, self.last_voice = [], 0, False, 0.0

    def feed(self, x):
        now = time.time()
        rms = float(np.sqrt(np.mean(x * x))) if len(x) else 0.0
        self.peak = max(self.peak, rms)
        if rms > S[self.name]["thresh"]:
            self.last_voice = now
            if not self.active:
                self.active = True
                self.buf = list(self.pre)
                self.n = sum(len(c) for c in self.buf)
        if self.active:
            self.buf.append(x)
            self.n += len(x)
            dur = self.n / SR
            if now - self.last_voice > self.silence or dur > self.max_len:
                if dur >= self.min_len:
                    self.out_q.put((self.name, np.concatenate(self.buf)))
                self.buf, self.n, self.active = [], 0, False
        else:
            self.pre.append(x)


def to16k(x, rate):
    if rate == SR or len(x) == 0:
        return x.astype(np.float32)
    n_out = max(1, int(len(x) * SR / rate))
    return np.interp(np.linspace(0, len(x) - 1, n_out), np.arange(len(x)), x).astype(np.float32)


# ----------------------------------------------------------------------------
# Audio capture
# ----------------------------------------------------------------------------
def list_mics():
    out = []
    try:
        import sounddevice as sd
        devs, apis = sd.query_devices(), sd.query_hostapis()
        has_wasapi = any("WASAPI" in a["name"] for a in apis)
        for i, d in enumerate(devs):
            if d["max_input_channels"] <= 0:
                continue
            api = apis[d["hostapi"]]["name"]
            if has_wasapi and "WASAPI" not in api:
                continue
            out.append({"index": i, "name": d["name"]})
    except Exception as e:
        print("mic list failed:", e, file=sys.stderr)
    return out


def list_loopbacks():
    out = []
    try:
        import pyaudiowpatch as pyaudio
        p = pyaudio.PyAudio()
        try:
            out = [d["name"] for d in p.get_loopback_device_info_generator()]
        finally:
            p.terminate()
    except Exception as e:
        print("loopback list failed:", e, file=sys.stderr)
    return out


def open_mic(seg, device):
    import sounddevice as sd
    info = sd.query_devices(device, "input")
    rate = int(info["default_samplerate"])
    ch = max(1, min(2, int(info["max_input_channels"])))

    def cb(indata, frames, t, status):
        seg.feed(to16k(indata.mean(axis=1), rate))

    stream = sd.InputStream(samplerate=rate, channels=ch, dtype="float32",
                            blocksize=int(rate * 0.1), device=device, callback=cb)
    stream.start()

    def close():
        stream.stop()
        stream.close()
    return close


def open_game(seg, wanted):
    import pyaudiowpatch as pyaudio
    p = pyaudio.PyAudio()
    try:
        dev = None
        if wanted and wanted != "auto":
            for lb in p.get_loopback_device_info_generator():
                if lb["name"] == wanted:
                    dev = lb
                    break
        if dev is None:
            wasapi = p.get_host_api_info_by_type(pyaudio.paWASAPI)
            dev = p.get_device_info_by_index(wasapi["defaultOutputDevice"])
            if not dev.get("isLoopbackDevice"):
                for lb in p.get_loopback_device_info_generator():
                    if dev["name"] in lb["name"]:
                        dev = lb
                        break
        rate, ch = int(dev["defaultSampleRate"]), int(dev["maxInputChannels"])

        def cb(in_data, frame_count, time_info, status):
            x = np.frombuffer(in_data, dtype=np.float32).reshape(-1, ch).mean(axis=1)
            seg.feed(to16k(x, rate))
            return (None, pyaudio.paContinue)

        stream = p.open(format=pyaudio.paFloat32, channels=ch, rate=rate, input=True,
                        input_device_index=dev["index"],
                        frames_per_buffer=int(rate * 0.1), stream_callback=cb)
        stream.start_stream()
    except Exception:
        p.terminate()
        raise

    def close():
        stream.stop_stream()
        stream.close()
        p.terminate()
    return close


audio_q = queue.Queue()
segs = {"mic": Segmenter("mic", audio_q), "game": Segmenter("game", audio_q, max_len=7.0)}
caps = {"mic": {"close": None, "key": None}, "game": {"close": None, "key": None}}
caps_lock = threading.Lock()


def reconcile():
    """Make running audio capture match the current settings."""
    with caps_lock:
        for src in ("mic", "game"):
            cfg, c = S[src], caps[src]
            want = (bool(cfg["enabled"]), cfg.get("device"))
            if c["close"] and c["key"] != want:
                try:
                    c["close"]()
                except Exception:
                    pass
                c["close"], c["key"] = None, None
                segs[src].reset()
                set_status(**{src: "off"})
            if cfg["enabled"] and not c["close"]:
                try:
                    opener = open_mic if src == "mic" else open_game
                    c["close"] = opener(segs[src], cfg.get("device"))
                    c["key"] = want
                    set_status(**{src: "listening"})
                except Exception as e:
                    set_status(**{src: f"error: {e}"})
                    print(f"{src} capture failed: {e}", file=sys.stderr)
            elif not cfg["enabled"] and STATUS.get(src) != "off":
                set_status(**{src: "off"})


# ----------------------------------------------------------------------------
# Whisper engine
# ----------------------------------------------------------------------------
class Engine:
    def __init__(self):
        self.model, self.key, self.failed, self.busy = None, None, None, False
        self.lock = threading.Lock()

    def ensure(self):
        key = (S["model"], S["device"], S["compute"])
        with self.lock:
            if self.busy or key == self.key or key == self.failed:
                return
            self.busy = True
        threading.Thread(target=self._load, args=(key,), daemon=True).start()

    def _load(self, key):
        set_status(model=f"loading {key[0]} ...")
        try:
            from faster_whisper import WhisperModel
            dev, comp = resolve_engine(key[1], key[2])
            self.model = WhisperModel(key[0], device=dev, compute_type=comp)
            self.key, self.failed = key, None
            set_status(model=f"ready: {key[0]} ({dev})")
        except Exception as e:
            self.failed = key
            msg = f"error: {e}"
            if self.model is not None:
                msg += f" (still using {self.key[0]})"
            set_status(model=msg)
            print("model load failed:", e, file=sys.stderr)
        finally:
            with self.lock:
                self.busy = False
        self.ensure()  # settings may have changed while loading


def setup_cuda_paths():
    """Make pip-installed NVIDIA libraries (nvidia-cublas-cu12, nvidia-cudnn-cu12) loadable."""
    if os.name != "nt":
        return
    import importlib.util
    for pkg in ("nvidia.cublas", "nvidia.cudnn"):
        try:
            spec = importlib.util.find_spec(pkg)
        except Exception:
            spec = None
        for loc in (list(spec.submodule_search_locations or []) if spec else []):
            b = os.path.join(loc, "bin")
            if os.path.isdir(b):
                try:
                    os.add_dll_directory(b)
                except Exception:
                    pass
                path = os.environ.get("PATH", "")
                if b not in path:
                    os.environ["PATH"] = b + os.pathsep + path


def cuda_usable():
    """True only if an NVIDIA GPU is present AND the CUDA libraries can actually be loaded."""
    try:
        import ctranslate2
        if ctranslate2.get_cuda_device_count() < 1:
            return False
        if os.name == "nt":
            ctypes.WinDLL("cublas64_12.dll")
            ctypes.WinDLL("cudnn64_9.dll")
        return True
    except Exception:
        return False


def resolve_engine(dev, compute):
    """Turn the 'auto' settings into a concrete (device, compute_type)."""
    if dev == "auto":
        dev = "cuda" if cuda_usable() else "cpu"
    if dev == "cpu" and compute in ("default", "float16", "int8_float16"):
        compute = "int8"
    return dev, compute


def fall_back_to_cpu(reason):
    """A GPU library failed at run time: switch to CPU automatically."""
    if engine.key and resolve_engine(engine.key[1], engine.key[2])[0] == "cpu":
        return  # already on CPU, so this is not a GPU problem
    S["device"], S["compute"] = "cpu", "int8"
    engine.model = None  # the worker drops audio until the CPU model is ready
    save_settings()
    publish_settings()
    send({"type": "notice", "text": "GPU libraries missing - switched to CPU. "
                                    "Press 'Install GPU support' in Engine settings for GPU speed."})
    set_status(model="switching to CPU ...")
    print("falling back to CPU:", reason, file=sys.stderr)
    engine.ensure()


def install_gpu_support():
    """Download the NVIDIA runtime libraries (about 1 GB) with pip, then switch to auto/GPU."""
    def run():
        send({"type": "notice", "text": "Installing GPU libraries (about 1 GB) - please wait ..."})
        kw = {"stdin": subprocess.DEVNULL, "capture_output": True, "text": True}
        if os.name == "nt":
            kw["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
        try:
            r = subprocess.run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check",
                                "nvidia-cublas-cu12", "nvidia-cudnn-cu12==9.*"], **kw)
            ok = r.returncode == 0
        except Exception as e:
            ok, r = False, None
            print("gpu install failed:", e, file=sys.stderr)
        if not ok:
            send({"type": "notice", "text": "GPU libraries could not be installed - staying on CPU."})
            return
        setup_cuda_paths()
        S["device"], S["compute"] = "auto", "default"
        save_settings()
        publish_settings()
        if cuda_usable():
            send({"type": "notice", "text": "GPU support installed - reloading the model on the GPU."})
        else:
            send({"type": "notice", "text": "Installed, but the GPU is still not usable - staying on CPU."})
        engine.ensure()
    threading.Thread(target=run, daemon=True).start()


engine = Engine()
JUNK = {"thank you.", "thanks for watching.", "thanks for watching!", "you", "bye.",
        "köszönöm.", "köszönöm a figyelmet.", "köszönöm szépen."}


def worker():
    while True:
        src, audio = audio_q.get()
        model = engine.model
        if model is None:
            continue
        if audio_q.qsize() > 4 and src == "game":  # falling behind: drop stale game audio
            continue
        cfg = S[src]
        lang = None if cfg["lang"] == "auto" else cfg["lang"]
        task = "translate" if cfg["translate"] else "transcribe"
        try:
            segments, _ = model.transcribe(
                audio, language=lang, task=task, vad_filter=True, beam_size=1,
                condition_on_previous_text=False, without_timestamps=True)
            text = " ".join(s.text.strip() for s in segments).strip()
        except Exception as e:
            print("transcribe error:", e, file=sys.stderr)
            if any(w in str(e).lower() for w in ("cublas", "cudnn", "cuda")):
                fall_back_to_cpu(str(e))
            continue
        if text and text.lower() not in JUNK:
            caption(src, text)


def level_thread():
    while True:
        time.sleep(0.2)
        with clients_lock:
            if not clients:
                continue
        lv = {}
        for k, sg in segs.items():
            lv[k] = sg.peak
            sg.peak = 0.0
        send({"type": "level", **lv})


# ----------------------------------------------------------------------------
# Actions, global hotkeys, tray icon, autostart
# ----------------------------------------------------------------------------
IS_WIN = os.name == "nt"
QUITTING = threading.Event()
UI = {"window": None, "icon": None, "server": None, "port": 8765, "base": "http://localhost:8765"}
PAUSED = {"state": None}


def beep(kind):
    """Short audio feedback so you know a hotkey worked, even in a fullscreen game."""
    if not (IS_WIN and S.get("beep")):
        return
    try:
        import winsound
        tones = {"on": (900, 1250), "off": (1250, 700), "info": (800, 800), "clear": (600,)}
        for f in tones.get(kind, (800,)):
            winsound.Beep(f, 60)
    except Exception:
        pass


def after_change():
    save_settings()
    publish_settings()
    reconcile()
    tray_refresh()


def toggle_source(src):
    S[src]["enabled"] = not S[src]["enabled"]
    PAUSED["state"] = None
    after_change()
    beep("on" if S[src]["enabled"] else "off")


def toggle_all():
    if S["mic"]["enabled"] or S["game"]["enabled"]:
        PAUSED["state"] = (S["mic"]["enabled"], S["game"]["enabled"])
        S["mic"]["enabled"] = S["game"]["enabled"] = False
        on = False
    else:
        m, g = PAUSED["state"] or (True, True)
        S["mic"]["enabled"], S["game"]["enabled"] = m, g
        PAUSED["state"] = None
        on = True
    after_change()
    beep("on" if on else "off")


def clear_captions():
    send({"type": "clear"})
    beep("clear")


def cycle_lang(src):
    langs = [x.strip() for x in S["cycle"][src].split(",") if x.strip()]
    if not langs:
        return
    cur = S[src]["lang"]
    nxt = langs[(langs.index(cur) + 1) % len(langs)] if cur in langs else langs[0]
    S[src]["lang"] = nxt
    after_change()
    send({"type": "notice", "text": f"{src} language -> {nxt}"})
    beep("info")


def open_panel():
    w = UI["window"]
    if w is not None:
        try:
            w.show()
            return
        except Exception:
            pass
    webbrowser.open(UI["base"] + "/control")


def copy_text(text):
    try:
        subprocess.run("clip", input=text.encode("utf-8"), shell=True, check=False)
        send({"type": "notice", "text": "Copied: " + text})
    except Exception:
        pass


ACTIONS = {
    "toggle_mic": lambda: toggle_source("mic"),
    "toggle_game": lambda: toggle_source("game"),
    "toggle_all": toggle_all,
    "clear": clear_captions,
    "cycle_mic": lambda: cycle_lang("mic"),
    "cycle_game": lambda: cycle_lang("game"),
    "panel": open_panel,
}


def run_action(name):
    fn = ACTIONS.get(name)
    if fn:
        try:
            fn()
        except Exception as e:
            print(f"action {name} failed: {e}", file=sys.stderr)


MODS = {"ctrl": 0x0002, "alt": 0x0001, "shift": 0x0004, "win": 0x0008}
NAMED_KEYS = {"space": 0x20, "enter": 0x0D, "tab": 0x09, "insert": 0x2D, "delete": 0x2E,
              "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22, "up": 0x26,
              "down": 0x28, "left": 0x25, "right": 0x27, "pause": 0x13, "scrolllock": 0x91}


def parse_hotkey(text):
    """'ctrl+shift+f7' -> (modifier flags | MOD_NOREPEAT, virtual-key code)"""
    parts = [p.strip().lower() for p in text.split("+") if p.strip()]
    mods, key = 0, None
    for p in parts:
        if p in MODS:
            mods |= MODS[p]
        elif key is None:
            key = p
        else:
            raise ValueError("only one non-modifier key")
    if key is None:
        raise ValueError("no key")
    if len(key) == 1 and key.isalnum():
        if mods == 0:
            raise ValueError("a plain letter needs a modifier")
        vk = ord(key.upper())
    elif key[0] == "f" and key[1:].isdigit() and 1 <= int(key[1:]) <= 24:
        vk = 0x70 + int(key[1:]) - 1
    elif key.startswith("numpad") and len(key) == 7 and key[6].isdigit():
        vk = 0x60 + int(key[6])
    elif key in NAMED_KEYS:
        vk = NAMED_KEYS[key]
    else:
        raise ValueError("unknown key " + key)
    return mods | 0x4000, vk


class HotkeyManager(threading.Thread):
    """Registers system-wide hotkeys with RegisterHotKey and runs their actions."""

    def __init__(self):
        super().__init__(daemon=True)
        self.dirty, self.done = threading.Event(), threading.Event()
        self.dirty.set()
        self.ids, self.status = {}, {}

    def sync(self, timeout=0.6):
        if not IS_WIN:
            return
        self.done.clear()
        self.dirty.set()
        self.done.wait(timeout)

    def _rebind(self):
        u = ctypes.windll.user32
        for i in list(self.ids):
            u.UnregisterHotKey(None, i)
        self.ids, self.status = {}, {}
        taken = set()
        for n, (action, combo) in enumerate(S["hotkeys"].items(), start=1):
            combo = (combo or "").strip()
            if not combo:
                self.status[action] = ""
                continue
            try:
                mods, vk = parse_hotkey(combo)
            except ValueError as e:
                self.status[action] = f"error: {e}"
                continue
            if (mods, vk) in taken:
                self.status[action] = "error: duplicate"
            elif u.RegisterHotKey(None, n, mods, vk):
                self.ids[n] = action
                taken.add((mods, vk))
                self.status[action] = "ok"
            else:
                self.status[action] = "error: in use by another program"
        send({"type": "hotkeys", "hk": self.status})

    def run(self):
        if not IS_WIN:
            return
        from ctypes import wintypes
        u = ctypes.windll.user32
        msg = wintypes.MSG()
        while not QUITTING.is_set():
            if self.dirty.is_set():
                self.dirty.clear()
                self._rebind()
                self.done.set()
            while u.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):  # PM_REMOVE
                if msg.message == 0x0312:  # WM_HOTKEY
                    action = self.ids.get(int(msg.wParam))
                    if action:
                        threading.Thread(target=run_action, args=(action,), daemon=True).start()
            time.sleep(0.02)
        for i in list(self.ids):
            u.UnregisterHotKey(None, i)


hotkeys = HotkeyManager()


def make_icon_image():
    from PIL import Image, ImageDraw
    on = S["mic"]["enabled"] or S["game"]["enabled"]
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((2, 8, 62, 56), radius=10,
                        fill=(40, 170, 90, 255) if on else (110, 115, 125, 255))
    d.rounded_rectangle((12, 34, 52, 40), radius=3, fill=(255, 255, 255, 255))
    d.rounded_rectangle((18, 44, 46, 50), radius=3, fill=(255, 255, 255, 255))
    return img


def tray_refresh():
    ic = UI["icon"]
    if ic is None:
        return
    try:
        ic.icon = make_icon_image()
        ic.title = "OBS Subtitles - mic {} / game {}".format(
            "ON" if S["mic"]["enabled"] else "off", "ON" if S["game"]["enabled"] else "off")
        ic.update_menu()
    except Exception:
        pass


def start_tray():
    try:
        import pystray
        from pystray import Menu, MenuItem as Item
        make_icon_image()
    except Exception:
        print("(optional) pip install pystray pillow  ->  tray icon")
        return
    menu = Menu(
        Item("Open control panel", lambda i, it: open_panel(), default=True),
        Item("Mic captions", lambda i, it: toggle_source("mic"), checked=lambda it: S["mic"]["enabled"]),
        Item("Game captions", lambda i, it: toggle_source("game"), checked=lambda it: S["game"]["enabled"]),
        Item("Pause / resume all", lambda i, it: toggle_all()),
        Item("Clear captions", lambda i, it: clear_captions()),
        Item("Copy OBS URL", lambda i, it: copy_text(UI["base"] + "/")),
        Menu.SEPARATOR,
        Item("Quit", lambda i, it: quit_app()),
    )
    ic = pystray.Icon("obs_subtitles", make_icon_image(), "OBS Subtitles", menu)
    UI["icon"] = ic
    ic.run_detached()
    tray_refresh()


def quit_app():
    QUITTING.set()
    ic = UI["icon"]
    if ic is not None:
        try:
            ic.stop()
        except Exception:
            pass
    w = UI["window"]
    if w is not None:
        try:
            w.destroy()
        except Exception:
            pass
    srv = UI["server"]
    if srv is not None:
        threading.Thread(target=srv.shutdown, daemon=True).start()


def launcher_vbs(args):
    pyw = sys.executable
    cand = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    if os.path.exists(cand):
        pyw = cand
    script = os.path.abspath(__file__)
    return ('Set sh = CreateObject("WScript.Shell")\r\n'
            'sh.Run """' + pyw + '"" ""' + script + '"" ' + args + '", 0, False\r\n')


def write_vbs(path, args):
    with open(path, "w", encoding="utf-16") as f:  # UTF-16 so accented user names work
        f.write(launcher_vbs(args))


def apply_autostart():
    if not IS_WIN:
        return
    folder = os.path.join(os.environ.get("APPDATA", ""), "Microsoft", "Windows",
                          "Start Menu", "Programs", "Startup")
    path = os.path.join(folder, "OBS Subtitles.vbs")
    try:
        if S["autostart"]:
            write_vbs(path, f"--no-open --port {UI['port']}")
        elif os.path.exists(path):
            os.remove(path)
    except Exception as e:
        print("autostart change failed:", e, file=sys.stderr)


def make_desktop_shortcut():
    home = os.path.expanduser("~")
    desk = os.path.join(home, "OneDrive", "Desktop")
    if not os.path.isdir(desk):
        desk = os.path.join(home, "Desktop")
    try:
        write_vbs(os.path.join(desk, "OBS Subtitles.vbs"), f"--port {UI['port']}")
        send({"type": "notice", "text": "Desktop shortcut created: OBS Subtitles.vbs"})
    except Exception as e:
        send({"type": "notice", "text": f"Could not create shortcut: {e}"})


# ----------------------------------------------------------------------------
# Web pages
# ----------------------------------------------------------------------------
OVERLAY_HTML = r"""<!doctype html>
<html><head><meta charset="utf-8"><title>OBS Subtitles</title>
<style>
  :root{--micc:#fff;--gamec:#ffe14d;--bg:rgba(0,0,0,.45)}
  html,body{margin:0;background:transparent;overflow:hidden;font-family:"Segoe UI",Arial,sans-serif}
  #wrap{position:fixed;left:0;right:0;display:flex;flex-direction:column;align-items:center;gap:6px;padding:0 40px}
  .line{max-width:92%;text-align:center;font-weight:700;line-height:1.2;padding:4px 14px;border-radius:8px;
        background:var(--bg);text-shadow:0 0 4px #000,0 0 4px #000,2px 2px 3px #000;
        animation:in .15s ease-out;transition:opacity .5s}
  .line.mic{color:var(--micc)} .line.game{color:var(--gamec)} .line.out{opacity:0}
  .tag{font-size:.55em;opacity:.8;margin-right:.6em;letter-spacing:.05em}
  @keyframes in{from{opacity:0;transform:translateY(6px)}to{opacity:1;transform:none}}
</style></head>
<body><div id="wrap"></div>
<script>
const q=new URLSearchParams(location.search);
const only=(q.get("show")||"").split(",").filter(Boolean);
let O={size:40,hold:5,lines:3,labels:false,mic_label:"ME",game_label:"GAME",mic_color:"#fff",
       game_color:"#ffe14d",bg_opacity:45,position:"bottom",font:"Segoe UI"};
const wrap=document.getElementById("wrap");
function style(){
  const r=document.documentElement.style;
  r.setProperty("--micc",O.mic_color);r.setProperty("--gamec",O.game_color);
  r.setProperty("--bg","rgba(0,0,0,"+(O.bg_opacity/100)+")");
  wrap.style.fontSize=O.size+"px";
  wrap.style.fontFamily='"'+O.font+'",Arial,sans-serif';
  if(O.position==="top"){wrap.style.top="12px";wrap.style.bottom="auto";}
  else{wrap.style.bottom="12px";wrap.style.top="auto";}
  while(wrap.children.length>O.lines)wrap.removeChild(wrap.firstChild);
}
function add(m){
  if(only.length&&!only.includes(m.src))return;
  const d=document.createElement("div");d.className="line "+m.src;
  if(O.labels){const t=document.createElement("span");t.className="tag";
    t.textContent=m.src==="mic"?O.mic_label:O.game_label;d.appendChild(t);}
  d.appendChild(document.createTextNode(m.text));
  wrap.appendChild(d);
  while(wrap.children.length>O.lines)wrap.removeChild(wrap.firstChild);
  setTimeout(()=>{d.classList.add("out");setTimeout(()=>d.remove(),600);},O.hold*1000);
}
function connect(){
  const es=new EventSource("/events");
  es.onmessage=e=>{try{const m=JSON.parse(e.data);
    if(m.type==="caption")add(m);
    else if(m.type==="settings"){O=Object.assign(O,m.overlay);style();}
    else if(m.type==="clear"){wrap.innerHTML="";}}catch(_){}};
  es.onerror=()=>{es.close();setTimeout(connect,1500);};
}
style();connect();
</script></body></html>"""

CONTROL_HTML = r"""<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>OBS Subtitles - Control</title>
<style>
  :root{--bg:#14161a;--card:#1d2026;--line:#2c313a;--fg:#e8eaed;--dim:#98a0ab;--acc:#4da3ff;--ok:#4cd07d;--bad:#ff6b6b}
  *{box-sizing:border-box}
  body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.4 "Segoe UI",Arial,sans-serif}
  header{display:flex;flex-wrap:wrap;gap:12px;align-items:center;padding:14px 20px;border-bottom:1px solid var(--line)}
  header h1{font-size:18px;margin:0;flex:1}
  main{max-width:1100px;margin:0 auto;padding:18px;display:grid;gap:16px;grid-template-columns:repeat(auto-fit,minmax(340px,1fr))}
  .card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:16px}
  .card h2{margin:0 0 12px;font-size:16px;display:flex;align-items:center;gap:8px}
  .wide{grid-column:1/-1}
  label{display:block;font-size:13px;color:var(--dim);margin:10px 0 4px}
  select,input[type=text],input[type=number]{width:100%;padding:8px;border-radius:8px;border:1px solid var(--line);
        background:#111317;color:var(--fg);font:inherit}
  input[type=range]{width:100%}
  input[type=color]{width:60px;height:34px;border:none;background:none;padding:0}
  .row{display:grid;grid-template-columns:1fr 1fr;gap:12px}
  .chk{display:flex;align-items:center;gap:8px;margin:10px 0;color:var(--fg);font-size:15px}
  .chk input{width:18px;height:18px}
  button{background:var(--acc);color:#04111f;border:none;border-radius:8px;padding:9px 14px;font:inherit;font-weight:600;cursor:pointer}
  button.sec{background:#2b3039;color:var(--fg)}
  .pill{display:inline-block;padding:2px 10px;border-radius:99px;font-size:12px;background:#2b3039;color:var(--dim)}
  .pill.ok{background:#16341f;color:var(--ok)} .pill.bad{background:#3b1d1d;color:var(--bad)}
  .meter{position:relative;height:10px;background:#111317;border-radius:6px;overflow:hidden;margin-top:8px}
  .meter .fill{position:absolute;left:0;top:0;bottom:0;width:0;background:var(--ok);transition:width .12s}
  .meter .mark{position:absolute;top:0;bottom:0;width:3px;background:var(--bad)}
  .note{font-size:12px;color:var(--dim);margin-top:6px}
  .url{display:flex;gap:8px} .url input{flex:1}
  iframe{width:100%;height:170px;border:1px solid var(--line);border-radius:8px;
         background:repeating-conic-gradient(#2a2d33 0 25%,#202329 0 50%) 0 0/24px 24px}
  #log{max-height:220px;overflow:auto;font-size:14px}
  #log div{padding:4px 0;border-bottom:1px solid var(--line)}
  #log .t{color:var(--dim);font-size:12px;margin-right:6px} #log .s{font-weight:700;margin-right:6px}
  #log .s.mic{color:#9ad1ff} #log .s.game{color:#ffe14d}
  .about p{margin:6px 0}
  .hkrow{display:grid;grid-template-columns:1.5fr 1fr auto auto auto;gap:8px;align-items:center;margin:6px 0}
  .hkrow input{font-family:Consolas,monospace}
</style></head>
<body>
<header>
  <h1 data-i="title">OBS Subtitles</h1>
  <span>Model: <span id="st_model" class="pill">-</span></span>
  <span>Mic: <span id="st_mic" class="pill">-</span></span>
  <span>Game: <span id="st_game" class="pill">-</span></span>
  <select id="uilang" data-k="ui_lang" style="width:auto">
    <option value="en">English</option><option value="hu">Magyar</option>
  </select>
</header>
<main>

  <section class="card" id="card_mic">
    <h2><span data-i="mic_title"></span></h2>
    <div class="chk"><input type="checkbox" data-k="mic.enabled" id="mic_en"><span data-i="enabled"></span></div>
    <label data-i="language"></label><select class="langsel" data-k="mic.lang"></select>
    <div class="chk"><input type="checkbox" data-k="mic.translate"><span data-i="translate"></span></div>
    <label data-i="device"></label><select id="micdev" data-k="mic.device"></select>
    <label data-i="threshold"></label>
    <input type="range" min="0" max="100" data-k="mic.thresh" data-log="1" id="th_mic">
    <div class="meter"><div class="fill" id="lv_mic"></div><div class="mark" id="mk_mic"></div></div>
  </section>

  <section class="card" id="card_game">
    <h2><span data-i="game_title"></span></h2>
    <div class="chk"><input type="checkbox" data-k="game.enabled"><span data-i="enabled"></span></div>
    <label data-i="language"></label><select class="langsel" data-k="game.lang"></select>
    <div class="chk"><input type="checkbox" data-k="game.translate"><span data-i="translate"></span></div>
    <label data-i="device"></label><select id="gamedev" data-k="game.device"></select>
    <label data-i="threshold"></label>
    <input type="range" min="0" max="100" data-k="game.thresh" data-log="1" id="th_game">
    <div class="meter"><div class="fill" id="lv_game"></div><div class="mark" id="mk_game"></div></div>
  </section>

  <section class="card">
    <h2 data-i="engine"></h2>
    <label data-i="model"></label>
    <select id="e_model" class="manual"></select>
    <div class="row">
      <div><label data-i="proc"></label>
        <select id="e_device" class="manual"><option value="auto">Auto</option><option value="cpu">CPU</option><option value="cuda">GPU (CUDA)</option></select></div>
      <div><label data-i="compute"></label>
        <select id="e_compute" class="manual"><option value="default">Default</option><option value="int8">int8</option>
        <option value="float16">float16</option><option value="int8_float16">int8_float16</option></select></div>
    </div>
    <p><button id="apply" data-i="apply"></button>
       <button class="sec" id="gpu" data-i="gpu"></button></p>
    <div class="note" data-i="note_translate"></div>
    <div class="note" data-i="note_model"></div>
  </section>

  <section class="card">
    <h2 data-i="overlay"></h2>
    <div class="row">
      <div><label data-i="size"></label><input type="number" min="12" max="200" data-k="overlay.size"></div>
      <div><label data-i="hold"></label><input type="number" min="1" max="60" step="0.5" data-k="overlay.hold"></div>
      <div><label data-i="lines"></label><input type="number" min="1" max="8" data-k="overlay.lines"></div>
      <div><label data-i="position"></label><select data-k="overlay.position">
        <option value="bottom" data-i="bottom"></option><option value="top" data-i="top"></option></select></div>
      <div><label data-i="mic_color"></label><input type="color" data-k="overlay.mic_color"></div>
      <div><label data-i="game_color"></label><input type="color" data-k="overlay.game_color"></div>
    </div>
    <label data-i="bg"></label><input type="range" min="0" max="100" data-k="overlay.bg_opacity">
    <label data-i="font"></label><input type="text" data-k="overlay.font">
    <div class="chk"><input type="checkbox" data-k="overlay.labels"><span data-i="labels"></span></div>
    <div class="row">
      <div><label data-i="mic_label"></label><input type="text" data-k="overlay.mic_label"></div>
      <div><label data-i="game_label"></label><input type="text" data-k="overlay.game_label"></div>
    </div>
  </section>

  <section class="card wide">
    <h2 data-i="hotkeys"></h2>
    <div id="hkbox"></div>
    <div class="note" data-i="hk_note"></div>
    <div class="row">
      <div><label data-i="cycle_mic"></label><input type="text" data-k="cycle.mic"></div>
      <div><label data-i="cycle_game"></label><input type="text" data-k="cycle.game"></div>
    </div>
    <div class="chk"><input type="checkbox" data-k="beep"><span data-i="beep"></span></div>
    <div class="chk"><input type="checkbox" data-k="autostart"><span data-i="autostart"></span></div>
    <p><button class="sec" id="mkshortcut" data-i="shortcut"></button></p>
  </section>

  <section class="card wide">
    <h2 data-i="obs_url"></h2>
    <div class="url"><input type="text" id="obsurl" readonly><button id="copy" data-i="copy"></button></div>
    <div class="note" data-i="obs_help"></div>
    <label data-i="preview"></label>
    <iframe src="/"></iframe>
    <p>
      <button class="sec" id="t_mic" data-i="test_mic"></button>
      <button class="sec" id="t_game" data-i="test_game"></button>
    </p>
  </section>

  <section class="card wide">
    <h2 data-i="log"></h2>
    <div id="log"></div>
  </section>

  <section class="card wide about">
    <h2 data-i="about"></h2>
    <p data-i="about_1"></p>
    <p data-i="about_2"></p>
    <p data-i="about_3"></p>
    <p data-i="about_4"></p>
  </section>
</main>

<script>
const T={
 en:{title:"OBS Subtitles",mic_title:"Microphone (me)",game_title:"Game audio",enabled:"Enabled",
  language:"Language",translate:"Translate to English",device:"Device",threshold:"Loudness gate (red line = trigger level)",
  engine:"Recognition engine",model:"Model",proc:"Processor",compute:"Precision",apply:"Apply & reload model",
  note_translate:"Translation is done by Whisper itself and can only target English.",
  note_model:"Tip: for Hungarian and other less common languages, use medium or large for much better accuracy.",
  overlay:"Overlay style (applies live in OBS)",size:"Text size",hold:"Seconds on screen",lines:"Max lines",
  position:"Position",bottom:"Bottom",top:"Top",mic_color:"Mic color",game_color:"Game color",bg:"Background opacity",
  font:"Font",labels:"Show source labels",mic_label:"Mic label",game_label:"Game label",
  obs_url:"OBS Browser Source URL",copy:"Copy",obs_help:"OBS: Sources > + > Browser, paste this URL, width 1920, height 300. Add ?show=mic or ?show=game to show only one source.",
  preview:"Live preview",test_mic:"Send test line (mic)",test_game:"Send test line (game)",log:"Recent captions",
  about:"About",
  about_1:"Made by Dani - a mozgássérült (mobility-impaired) developer who builds game-accessibility tools where game companies don't.",
  about_2:"Runs fully on your computer: no cloud, no account, nothing leaves your machine.",
  about_3:"Created by Dani with the help of AI (Claude, by Anthropic). Speech recognition: faster-whisper, running OpenAI Whisper models.",
  about_4:"Please note: captions are produced automatically by speech recognition and can contain mistakes (names, accents, background noise, especially in Hungarian). Do not rely on them for anything important or safety-critical.",
  hotkeys:"Global hotkeys",hk_toggle_mic:"Mic captions on/off",hk_toggle_game:"Game captions on/off",
  hk_toggle_all:"Pause / resume everything",hk_clear:"Clear captions from the screen",
  hk_cycle_mic:"Switch mic language",hk_cycle_game:"Switch game language",hk_panel:"Open this panel",
  record:"Record",clearbtn:"Clear",press:"Press keys...",
  hk_note:"Click Record, then press the combination (Esc cancels). Avoid Ctrl+Alt: on a Hungarian keyboard that is AltGr and would block typing some characters.",
  cycle_mic:"Mic languages to switch between (codes, comma-separated)",cycle_game:"Game languages to switch between",
  beep:"Beep when a hotkey is used (so you know it worked)",autostart:"Start with Windows (tray icon only)",
  shortcut:"Create desktop shortcut",gpu:"Install GPU support (NVIDIA, about 1 GB)"},
 hu:{title:"OBS feliratok",mic_title:"Mikrofon (én)",game_title:"Játék hangja",enabled:"Bekapcsolva",
  language:"Nyelv",translate:"Fordítás angolra",device:"Eszköz",threshold:"Hangerő-küszöb (piros vonal = indítási szint)",
  engine:"Felismerő motor",model:"Modell",proc:"Processzor",compute:"Pontosság",apply:"Alkalmaz és modell újratöltése",
  note_translate:"A fordítást maga a Whisper végzi, és csak angolra tud fordítani.",
  note_model:"Tipp: magyarhoz és más ritkább nyelvekhez a medium vagy large modell sokkal pontosabb.",
  overlay:"Felirat stílusa (élőben érvényesül az OBS-ben)",size:"Betűméret",hold:"Megjelenítés (másodperc)",lines:"Max. sorok",
  position:"Pozíció",bottom:"Lent",top:"Fent",mic_color:"Mikrofon színe",game_color:"Játék színe",bg:"Háttér átlátszatlansága",
  font:"Betűtípus",labels:"Forráscímkék mutatása",mic_label:"Mikrofon címke",game_label:"Játék címke",
  obs_url:"OBS Browser Source URL",copy:"Másolás",obs_help:"OBS: Források > + > Böngésző, illeszd be az URL-t, szélesség 1920, magasság 300. Csak egy forráshoz: ?show=mic vagy ?show=game.",
  preview:"Élő előnézet",test_mic:"Tesztfelirat (mikrofon)",test_game:"Tesztfelirat (játék)",log:"Legutóbbi feliratok",
  about:"Névjegy",
  about_1:"Készítette: Dani - mozgássérült fejlesztő, aki ott épít játék-akadálymentesítő eszközöket, ahol a játékcégek nem.",
  about_2:"Teljesen a te gépeden fut: nincs felhő, nincs fiók, semmi sem hagyja el a gépedet.",
  about_3:"Készítette Dani, mesterséges intelligencia (Claude, Anthropic) segítségével. Beszédfelismerés: faster-whisper, OpenAI Whisper modellekkel.",
  about_4:"Fontos: a feliratokat automatikus beszédfelismerés készíti, ezért hibákat tartalmazhatnak (nevek, ékezetek, háttérzaj, főleg magyarnál). Fontos vagy biztonságkritikus dolgokra ne hagyatkozz rájuk.",
  hotkeys:"Globális gyorsbillentyűk",hk_toggle_mic:"Mikrofon feliratok ki/be",hk_toggle_game:"Játék feliratok ki/be",
  hk_toggle_all:"Minden szüneteltetése / folytatása",hk_clear:"Feliratok törlése a képernyőről",
  hk_cycle_mic:"Mikrofon nyelvének váltása",hk_cycle_game:"Játék nyelvének váltása",hk_panel:"Ez a panel megnyitása",
  record:"Rögzít",clearbtn:"Töröl",press:"Nyomd le...",
  hk_note:"Kattints a Rögzítre, majd nyomd le a kombinációt (Esc megszakítja). Kerüld a Ctrl+Alt-ot: magyar billentyűzeten ez az AltGr, és egyes karakterek beírását letiltaná.",
  cycle_mic:"Mikrofon nyelvei váltáshoz (kódok, vesszővel)",cycle_game:"Játék nyelvei váltáshoz",
  beep:"Hangjelzés gyorsbillentyű használatakor (hogy tudd, működött)",autostart:"Indítás a Windows-szal (csak tálcaikon)",
  shortcut:"Asztali parancsikon létrehozása",gpu:"GPU-támogatás telepítése (NVIDIA, kb. 1 GB)"}
};
const $=s=>document.querySelector(s),$$=s=>[...document.querySelectorAll(s)];
let ST=null;
const get=(o,p)=>p.split(".").reduce((a,k)=>a==null?a:a[k],o);
const nest=(p,v)=>{const ks=p.split("."),o={};let c=o;ks.forEach((k,i)=>{if(i===ks.length-1)c[k]=v;else c=c[k]={};});return o;};
const pct2rms=p=>Math.pow(10,p/100*2-3), rms2pct=r=>Math.max(0,Math.min(100,(Math.log10(Math.max(r,1e-5))+3)/2*100));
function read(el){
  if(el.type==="checkbox")return el.checked;
  if(el.dataset.log)return pct2rms(+el.value);
  if(el.type==="number"||el.type==="range")return +el.value;
  if(el.dataset.k==="mic.device")return el.value===""?null:+el.value;
  return el.value;
}
function write(el,v){
  if(el.type==="checkbox")el.checked=!!v;
  else if(el.dataset.log)el.value=rms2pct(v);
  else el.value=(v===null||v===undefined)?"":v;
}
async function post(obj){
  const r=await fetch("/api/settings",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(obj)});
  ST=await r.json();return ST;
}
function applyI18n(){
  const L=T[ST.settings.ui_lang]||T.en;
  $$("[data-i]").forEach(e=>{if(L[e.dataset.i]!==undefined)e.textContent=L[e.dataset.i];});
  document.title=L.title+" - Control";
}
function fillSelects(){
  $$(".langsel").forEach(s=>{s.innerHTML="";ST.languages.forEach(([c,n])=>s.add(new Option(n+" ["+c+"]",c)));});
  const md=$("#micdev");md.innerHTML="";md.add(new Option("Default",""));
  ST.mics.forEach(m=>md.add(new Option(m.name,m.index)));
  const gd=$("#gamedev");gd.innerHTML="";gd.add(new Option("Default output (auto)","auto"));
  ST.loopbacks.forEach(n=>gd.add(new Option(n,n)));
  const em=$("#e_model");em.innerHTML="";ST.models.forEach(m=>em.add(new Option(m,m)));
}
function fillValues(){
  $$("[data-k]").forEach(el=>write(el,get(ST.settings,el.dataset.k)));
  $("#e_model").value=ST.settings.model;$("#e_device").value=ST.settings.device;$("#e_compute").value=ST.settings.compute;
  ["mic","game"].forEach(updMark);
}
function updMark(src){$("#mk_"+src).style.left=rms2pct(pct2rms(+$("#th_"+src).value))+"%";}
let timer=null,pending={};
function queuePost(el){
  const p=el.dataset.k,v=read(el);
  Object.assign(pending,{[p]:v});
  clearTimeout(timer);
  timer=setTimeout(async()=>{
    let obj={};for(const [k,val] of Object.entries(pending)){const n=nest(k,val);
      (function m(a,b){for(const k in b){if(typeof b[k]==="object"&&b[k]!==null&&a[k])m(a[k],b[k]);else a[k]=b[k];}})(obj,n);}
    pending={};await post(obj);
    if(p==="ui_lang")applyI18n();
  },180);
}
function setPill(id,txt){
  const e=$("#"+id);e.textContent=txt;e.className="pill"+(txt.startsWith("error")?" bad":(/ready|listening/.test(txt)?" ok":""));
}
function status(s){setPill("st_model",s.model);setPill("st_mic",s.mic);setPill("st_game",s.game);}
function lvPct(r){return rms2pct(r);}
function log(m){
  const d=document.createElement("div");
  d.innerHTML='<span class="t"></span><span class="s '+m.src+'"></span><span class="x"></span>';
  d.children[0].textContent=m.t;d.children[1].textContent=m.src==="mic"?"ME":(m.src==="game"?"GAME":"*");d.children[2].textContent=m.text;
  const L=$("#log");L.prepend(d);while(L.children.length>40)L.removeChild(L.lastChild);
}
const act=name=>fetch("/api/action",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({name})});
const HK=[["toggle_mic","hk_toggle_mic"],["toggle_game","hk_toggle_game"],["toggle_all","hk_toggle_all"],
  ["clear","hk_clear"],["cycle_mic","hk_cycle_mic"],["cycle_game","hk_cycle_game"],["panel","hk_panel"]];
function buildHotkeys(){
  const box=$("#hkbox");box.innerHTML="";
  HK.forEach(([a,i])=>{
    const r=document.createElement("div");r.className="hkrow";
    r.innerHTML='<span data-i="'+i+'"></span><input type="text" readonly id="hk_'+a+'">'+
      '<button class="sec" data-rec="'+a+'" data-i="record"></button>'+
      '<button class="sec" data-clr="'+a+'" data-i="clearbtn"></button><span class="pill" id="hs_'+a+'"></span>';
    box.appendChild(r);
  });
  box.querySelectorAll("[data-rec]").forEach(b=>b.onclick=()=>record(b));
  box.querySelectorAll("[data-clr]").forEach(b=>b.onclick=async()=>{await post({hotkeys:{[b.dataset.clr]:""}});showHotkeys();});
}
function showHotkeys(){
  HK.forEach(([a])=>{
    $("#hk_"+a).value=ST.settings.hotkeys[a]||"";
    const s=(ST.hotkey_status||{})[a]||"",e=$("#hs_"+a);
    e.textContent=s==="ok"?"OK":s;e.className="pill"+(s==="ok"?" ok":(s?" bad":""));
  });
}
function codeName(c){
  let m;
  if(m=c.match(/^Key([A-Z])$/))return m[1].toLowerCase();
  if(m=c.match(/^Digit(\d)$/))return m[1];
  if(m=c.match(/^F(\d{1,2})$/))return "f"+m[1];
  if(m=c.match(/^Numpad(\d)$/))return "numpad"+m[1];
  const t={Space:"space",Enter:"enter",Tab:"tab",Insert:"insert",Delete:"delete",Home:"home",End:"end",
    PageUp:"pageup",PageDown:"pagedown",ArrowUp:"up",ArrowDown:"down",ArrowLeft:"left",ArrowRight:"right",
    Pause:"pause",ScrollLock:"scrolllock"};
  return t[c]||null;
}
function record(b){
  const a=b.dataset.rec,L=T[ST.settings.ui_lang]||T.en,old=b.textContent;
  b.textContent=L.press;
  const mods=["ControlLeft","ControlRight","ShiftLeft","ShiftRight","AltLeft","AltRight","MetaLeft","MetaRight"];
  const h=async ev=>{
    ev.preventDefault();ev.stopPropagation();
    if(mods.includes(ev.code))return;
    window.removeEventListener("keydown",h,true);b.textContent=old;
    if(ev.code==="Escape")return;
    const k=codeName(ev.code);if(!k)return;
    const m=[];if(ev.ctrlKey)m.push("ctrl");if(ev.altKey)m.push("alt");
    if(ev.shiftKey)m.push("shift");if(ev.metaKey)m.push("win");
    await post({hotkeys:{[a]:m.concat(k).join("+")}});showHotkeys();
  };
  window.addEventListener("keydown",h,true);
}
async function init(){
  ST=await (await fetch("/api/state")).json();
  fillSelects();buildHotkeys();fillValues();showHotkeys();applyI18n();status(ST.status);
  $("#mkshortcut").onclick=()=>act("desktop_shortcut");
  $("#gpu").onclick=()=>act("install_gpu");
  $("#obsurl").value=location.origin+"/";
  $$("[data-k]").forEach(el=>{
    const h=()=>{queuePost(el);if(el.dataset.log)updMark(el.dataset.k.split(".")[0]);};
    el.addEventListener(el.tagName==="SELECT"||el.type==="checkbox"?"change":"input",h);
  });
  $("#apply").onclick=async()=>{await post({model:$("#e_model").value,device:$("#e_device").value,compute:$("#e_compute").value});};
  $("#copy").onclick=()=>{try{navigator.clipboard.writeText($("#obsurl").value);}catch(_){}act("copy_url");};
  $("#t_mic").onclick=()=>fetch("/say?src=mic&text="+encodeURIComponent("Test subtitle - mic"));
  $("#t_game").onclick=()=>fetch("/say?src=game&text="+encodeURIComponent("Test subtitle - game"));
  const es=new EventSource("/events");
  es.onmessage=e=>{const m=JSON.parse(e.data);
    if(m.type==="caption")log(m);
    else if(m.type==="status")status(m.status);
    else if(m.type==="hotkeys"){ST.hotkey_status=m.hk;showHotkeys();}
    else if(m.type==="notice")log({t:new Date().toLocaleTimeString(),src:"sys",text:m.text});
    else if(m.type==="settings"&&m.all){
      ST.settings=m.all;const f=document.activeElement;
      $$("[data-k]").forEach(el=>{if(el!==f)write(el,get(ST.settings,el.dataset.k));});
      ["mic","game"].forEach(updMark);showHotkeys();applyI18n();}
    else if(m.type==="level"){$("#lv_mic").style.width=lvPct(m.mic)+"%";$("#lv_game").style.width=lvPct(m.game)+"%";}};
}
init();
</script></body></html>"""


# ----------------------------------------------------------------------------
# HTTP server
# ----------------------------------------------------------------------------
def full_state():
    DEVICES_READY.wait(8)  # the device scan runs in the background after start-up
    return {"settings": S, "status": STATUS, "languages": LANGS, "models": MODELS,
            "mics": MIC_LIST, "loopbacks": LOOPBACK_LIST, "hotkey_status": hotkeys.status}


MIC_LIST, LOOPBACK_LIST = [], []
DEVICES_READY = threading.Event()


class AppServer(ThreadingHTTPServer):
    """On Windows, SO_REUSEADDR lets two programs share a port, so the 'already running'
    check never fired. Bind exclusively instead."""
    allow_reuse_address = False
    daemon_threads = True

    def server_bind(self):
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, ctype, body):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj):
        self._send(200, "application/json; charset=utf-8", json.dumps(obj, ensure_ascii=False).encode("utf-8"))

    def _origin_ok(self):
        o = self.headers.get("Origin")
        return (not o) or o.startswith("http://localhost") or o.startswith("http://127.0.0.1")

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/":
            self._send(200, "text/html; charset=utf-8", OVERLAY_HTML.encode("utf-8"))
        elif u.path == "/control":
            self._send(200, "text/html; charset=utf-8", CONTROL_HTML.encode("utf-8"))
        elif u.path == "/api/state":
            self._json(full_state())
        elif u.path == "/open":
            threading.Thread(target=open_panel, daemon=True).start()
            self._send(200, "text/plain", b"ok")
        elif u.path == "/say":
            p = parse_qs(u.query)
            src = p.get("src", ["mic"])[0]
            if src in ("mic", "game"):
                caption(src, p.get("text", ["test"])[0])
            self._send(200, "text/plain", b"ok")
        elif u.path == "/events":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            q = queue.Queue()
            q.put(json.dumps({"type": "settings", "overlay": S["overlay"]}))
            q.put(json.dumps({"type": "status", "status": STATUS}))
            q.put(json.dumps({"type": "hotkeys", "hk": hotkeys.status}))
            with clients_lock:
                clients.append(q)
            try:
                while True:
                    try:
                        m = q.get(timeout=15)
                        self.wfile.write(f"data: {m}\n\n".encode("utf-8"))
                    except queue.Empty:
                        self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                with clients_lock:
                    if q in clients:
                        clients.remove(q)
        else:
            self._send(404, "text/plain", b"not found")

    def do_POST(self):
        path = urlparse(self.path).path
        if path not in ("/api/settings", "/api/action") or not self._origin_ok():
            self._send(403, "text/plain", b"forbidden")
            return
        try:
            n = int(self.headers.get("Content-Length", "0"))
            data = json.loads(self.rfile.read(n) or b"{}")
            if path == "/api/action":
                name = data.get("name")
                if name == "desktop_shortcut":
                    make_desktop_shortcut()
                elif name == "copy_url":
                    copy_text(UI["base"] + "/")
                elif name == "open_panel":
                    open_panel()
                elif name == "install_gpu":
                    install_gpu_support()
                self._json(full_state())
                return
            deep_merge(S, data)
        except Exception as e:
            self._send(400, "text/plain", str(e).encode())
            return
        save_settings()
        publish_settings()
        reconcile()
        engine.ensure()
        apply_autostart()
        if "hotkeys" in data:
            hotkeys.sync()
        tray_refresh()
        self._json(full_state())


# ----------------------------------------------------------------------------
def main():
    global MIC_LIST, LOOPBACK_LIST
    ap = argparse.ArgumentParser(description="Local live subtitles for OBS (control UI, tray, hotkeys)")
    ap.add_argument("--version", action="version", version="OBS Subtitles v" + VERSION)
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-open", action="store_true", help="start hidden in the tray (no window)")
    ap.add_argument("--no-window", action="store_true", help="use the browser instead of the app window")
    ap.add_argument("--reset", action="store_true", help="ignore saved settings")
    ap.add_argument("--no-install", action="store_true", help="don't auto-install missing packages")
    ap.add_argument("--install-only", action="store_true", help="install packages, then exit")
    ap.add_argument("--ready-file", default="", help="(used by the launcher) file to create once the app is up")
    a = ap.parse_args()

    base = f"http://localhost:{a.port}"
    UI["port"], UI["base"] = a.port, base

    # Single instance: if it is already running, just bring up its panel.
    def signal_ready():
        if a.ready_file:
            try:
                with open(a.ready_file, "w") as f:
                    f.write("ok")
            except Exception:
                pass

    # Single instance: if it is already running, just bring up its panel.
    try:
        srv = AppServer(("127.0.0.1", a.port), Handler)
    except OSError:
        print("Already running - opening the existing control panel.")
        try:
            urllib.request.urlopen(base + "/open", timeout=3).read()
        except Exception:
            webbrowser.open(base + "/control")
        signal_ready()
        return
    UI["server"] = srv

    if not a.reset:
        load_settings()
    threading.Thread(target=srv.serve_forever, daemon=True).start()  # answer requests right away

    def scan_devices():
        global MIC_LIST, LOOPBACK_LIST
        MIC_LIST, LOOPBACK_LIST = list_mics(), list_loopbacks()
        DEVICES_READY.set()

    threading.Thread(target=scan_devices, daemon=True).start()
    apply_autostart()

    threading.Thread(target=worker, daemon=True).start()
    threading.Thread(target=level_thread, daemon=True).start()
    hotkeys.start()
    setup_cuda_paths()
    engine.ensure()
    reconcile()
    start_tray()
    signal_ready()

    print(f"\nControl UI:               {base}/control")
    print(f"OBS Browser Source URL:   {base}/")
    print("Quit from the tray icon (or Ctrl+C in this console).\n")

    show = not a.no_open

    def wait_loop():
        try:
            while not QUITTING.wait(0.5):
                pass
        except KeyboardInterrupt:
            pass

    used_window = False
    if not a.no_window:
        try:
            import webview
            w = webview.create_window("OBS Subtitles v" + VERSION, base + "/control",
                                      width=1120, height=860, hidden=not show)
            UI["window"] = w

            def on_closing():
                # With a tray icon the X button just hides the window; without one it quits.
                if QUITTING.is_set() or UI["icon"] is None:
                    return True
                w.hide()
                return False

            w.events.closing += on_closing
            used_window = True
            webview.start()  # blocks until the window is destroyed
        except Exception as e:
            print("(optional) pip install pywebview  ->  app window instead of browser tab:", e)
            UI["window"] = None
            used_window = False
            if show:
                webbrowser.open(base + "/control")
    elif show:
        webbrowser.open(base + "/control")

    if not used_window or not QUITTING.is_set():
        if UI["window"] is None:
            wait_loop()
    quit_app()
    for src in ("mic", "game"):
        try:
            if caps[src]["close"]:
                caps[src]["close"]()
        except Exception:
            pass


if __name__ == "__main__":
    main()
