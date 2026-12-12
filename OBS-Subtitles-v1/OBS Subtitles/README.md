# OBS Subtitles - v1.0

Live subtitles for OBS that run **entirely on your own computer** - no cloud, no account.
It listens to two sources and shows them as separate colored lines:

- **Mic** - your own voice (white)
- **Game** - the sound the game plays (yellow)

Speech recognition is [faster-whisper](https://github.com/SYSTRAN/faster-whisper), so it
understands about 60 languages (Hungarian and English included), can auto-detect the language,
and can translate to English.

Made by **Dani** - a *mozgássérült* (mobility-impaired) developer who builds
game-accessibility tools where game companies don't.
Created by Dani with the help of AI (Claude, by Anthropic).

> **Please note:** captions are produced automatically by speech recognition and **can contain
> mistakes** (names, accents, background noise - Hungarian especially). Do not rely on them for
> anything important or safety-critical.

---

## Quick start

1. Unzip the folder anywhere (keep the files together).
2. Double-click **`Start OBS Subtitles.ahk`** (needs [AutoHotkey v2](https://www.autohotkey.com/)).
   No AutoHotkey? Use **`optional\Start OBS Subtitles.bat`** instead - it does the same.
3. The first start installs Python (if missing) and the needed packages, then downloads the speech
   model (about 0.5 GB for the default `small` model). This happens **once** and needs internet.
4. The control panel opens. A tray icon appears near the clock (green = captions on).

### Add it to OBS (once)

1. In OBS: **Sources > + > Browser**.
2. URL: `http://localhost:8765/` (the panel's **Copy** button, or the tray menu's **Copy OBS URL**, copies it).
3. Width **1920**, height **300**. Put the source at the bottom of your scene.

Text size, colors, position, fade time and more are changed in the panel and apply **live** in OBS.
Use `http://localhost:8765/?show=mic` or `?show=game` to show only one source.

---

## The control panel

| Card | What it does |
|---|---|
| **Microphone / Game audio** | On/off, language, "translate to English", which device to listen to, and a loudness gate with a live level meter (the red line is the trigger level - raise it if music or noise creates false captions, lower it if quiet speech is missed). |
| **Recognition engine** | Model size, processor and precision. Press *Apply & reload model* after changing. *Install GPU support* downloads the NVIDIA libraries (about 1 GB) for much faster recognition. |
| **Overlay style** | Text size, seconds on screen, max lines, top/bottom, colors, background, font, optional ME/GAME labels. |
| **Global hotkeys** | See below. Click *Record*, then press the combination (Esc cancels). |
| **OBS Browser Source URL** | Copy the URL, live preview, test lines. |

The panel is available in **English and Hungarian** (top-right switch).

### Hotkeys (work even while a game has focus)

| Action | Default |
|---|---|
| Mic captions on/off | Ctrl+Shift+F7 |
| Game captions on/off | Ctrl+Shift+F8 |
| Pause / resume everything | Ctrl+Shift+F9 |
| Clear captions from the screen | Ctrl+Shift+F10 |
| Switch mic language | Ctrl+Shift+F11 |
| Switch game language | Ctrl+Shift+F12 |
| Open the panel | Ctrl+Shift+F6 |

A short beep confirms each hotkey (rising = on, falling = off); it can be switched off.
The language-switch hotkeys cycle through the languages you list in the panel (default `hu,en` for the mic, `en,hu` for the game).
Avoid **Ctrl+Alt** combinations: on a Hungarian keyboard that is AltGr and would block typing some characters.

### Everyday use

- Closing the window only hides it - the app keeps running in the **tray**. *Quit* is in the tray menu.
- **Start with Windows** (tick it in the panel) starts it silently in the tray at login.
- **Create desktop shortcut** puts a launcher on your desktop.
- Starting it again while it is running just brings up the existing window.

---

## Tips

- **Hungarian accuracy:** `small` is only so-so. Use `medium` or `large-v3-turbo` (slower, much better). With an NVIDIA GPU, install GPU support first.
- **Delay:** captions appear about a second after you finish a phrase, because it waits for a short pause before recognizing.
- **Translation** only goes *to English* (a Whisper limitation).
- Game capture takes whatever your Windows default output plays; pick another output in the Game card if needed.

---

## Troubleshooting

**"The app did not start" message from the launcher**
It shows the last lines of `obs_subtitles.log` (next to the script). Choose *Yes* to open the whole log, or *No* to run it in a console window and see the errors live. Please send me those lines if you need help.

**`Library cublas64_12.dll is not found or cannot be loaded`**
Your NVIDIA GPU was selected but its CUDA libraries are missing. The app now switches to the CPU on its own. For GPU speed press **Install GPU support** in the Engine card.

**No captions appear**
- Check the status pills at the top: Model must say *ready*, Mic/Game must say *listening*.
- Watch the level meter while you speak. If it never crosses the red line, lower the loudness gate.
- Use **Send test line** to confirm OBS shows the overlay at all.

**Game captions are empty / full of nonsense**
Music and effects can confuse the recognizer. Raise the game loudness gate, or set the game language explicitly instead of auto-detect.

**A hotkey shows "in use by another program"**
Pick another combination in the panel. If a hotkey does nothing in a game running as administrator, try running this app as administrator too.

**Port 8765 is already used**
Start with another port, for example `Start OBS Subtitles.ahk --port 9000`, and use that port in the OBS URL.

**Python packages fail to install**
Python 3.11 or 3.12 is the safest choice. Very new Python versions sometimes lack ready-made packages.

---

## Files

| File | Purpose |
|---|---|
| `obs_subtitles_v1.py` | The whole app (server, recognition, overlay, panel, tray, hotkeys). |
| `Start OBS Subtitles.ahk` | Launcher (AutoHotkey v2). Installs what is missing, starts the app hidden. |
| `optional\Start OBS Subtitles.bat` | The same launcher without AutoHotkey (only needed if you don't use AutoHotkey). |
| `obs_subtitles_settings.json` | Your settings (created automatically). |
| `obs_subtitles.log` | Messages and errors when running without a console (created automatically). |

To uninstall: untick *Start with Windows* in the panel, quit from the tray, delete the folder.
(The pip packages stay installed; remove them with `pip uninstall` if you want.)

---

## Credits

- Created by Dani with the help of AI (Claude, by Anthropic).
- Speech recognition: [faster-whisper](https://github.com/SYSTRAN/faster-whisper), running OpenAI Whisper models (downloaded on first use).
- Your audio is processed on your computer and is not sent anywhere by this app.

---

## Magyar gyorsútmutató

1. Csomagold ki a mappát, a fájlok maradjanak együtt.
2. Indítsd a **`Start OBS Subtitles.ahk`** fájlt (AutoHotkey v2 kell), vagy AutoHotkey nélkül az **`optional\Start OBS Subtitles.bat`** fájlt.
3. Az első indításkor települ a Python (ha hiányzik), a csomagok, és letöltődik a beszédfelismerő modell (kb. 0,5 GB). Ez csak egyszer történik.
4. OBS-ben: **Források > + > Böngésző**, URL: `http://localhost:8765/`, szélesség 1920, magasság 300.
5. A beállítások (nyelv, méret, színek, gyorsbillentyűk) a vezérlőpanelen vannak, és élőben érvényesülnek. A panel magyarul is működik (jobb felső sarok).
6. Gyorsbillentyűk alapból: **Ctrl+Shift+F7** mikrofon, **F8** játék, **F9** minden szünet, **F10** feliratok törlése, **F11/F12** nyelvváltás, **F6** panel megnyitása.
7. Ha a program nem indul, az indító megmutatja az `obs_subtitles.log` utolsó sorait.

**Fontos:** a feliratokat automatikus beszédfelismerés készíti, ezért hibákat tartalmazhatnak (nevek, ékezetek, háttérzaj, főleg magyarnál). Fontos vagy biztonságkritikus dolgokra ne hagyatkozz rájuk.

Készítette Dani, mesterséges intelligencia (Claude, Anthropic) segítségével.
