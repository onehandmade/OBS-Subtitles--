#Requires AutoHotkey v2.0
#SingleInstance Force

; ============================================================================
; OBS Subtitles launcher (AutoHotkey v2)
;
; Put this file next to obs_subtitles_v1.py and double-click it.
;   1. Finds Python (offers to install Python 3.12 with winget if missing)
;   2. First run only: installs the needed packages in a visible window
;   3. Starts the app hidden (tray icon + app window) and waits until it is up
; Launching it again while the app runs just brings up the existing window.
; Extra arguments are passed on, for example:  --port 9000   or   --no-open
; You can also compile this with Ahk2Exe to get a normal .exe launcher.
; ============================================================================

SCRIPT_NAME := "obs_subtitles_v1.py"
TITLE := "OBS Subtitles"

target := A_ScriptDir "\" SCRIPT_NAME
if !FileExist(target) {
    MsgBox("Cannot find " SCRIPT_NAME " next to this launcher.`n`nFolder: " A_ScriptDir, TITLE, "Iconx")
    ExitApp
}

; Pass our own arguments through to the Python script and notice a custom port.
port := 8765
extra := ""
for i, arg in A_Args {
    extra .= ' "' arg '"'
    if (arg = "--port" && i < A_Args.Length) {
        try port := Integer(A_Args[i + 1])
    }
}

; ---- 1. Python -------------------------------------------------------------
py := FindPython()
if (py = "")
    py := InstallPython()
if (py = "") {
    MsgBox("Python 3 is required but was not found.`n`nInstall Python 3.12 from https://www.python.org/downloads/`n(tick `"Add python.exe to PATH`") and start this launcher again.", TITLE, "Iconx")
    ExitApp
}

; ---- 2. Packages (visible window only when something is missing) ------------
if !DepsOk(py) {
    RunWait('"' py '" "' target '" --install-only', A_ScriptDir)
    if !DepsOk(py) {
        MsgBox("Some packages could not be installed.`n`nPython 3.11 or 3.12 is the safest choice. The window that just closed showed the details.", TITLE, "Iconx")
        ExitApp
    }
}

; ---- 3. Start the app hidden (pythonw), then wait until it answers ----------
SplitPath(py, , &pyDir)
pyw := FileExist(pyDir "\pythonw.exe") ? pyDir "\pythonw.exe" : py

; The app creates this file as soon as it is up (also when it just hands over to a
; copy that is already running), which is more reliable than probing the network.
ready := A_Temp "\obs_subtitles_ready_" port ".flag"
try FileDelete(ready)

Run('"' pyw '" "' target '" --ready-file "' ready '"' extra, A_ScriptDir, "Hide", &pid)
TrayTip("Starting... the first start can take a minute while the speech model loads.", TITLE)

started := false
Loop 120 {
    if (FileExist(ready) || IsUp(port)) {
        started := true
        break
    }
    if !ProcessExist(pid) {
        ; The process ended. It may just have handed over to a running copy - check once more.
        Sleep(800)
        started := (FileExist(ready) || IsUp(port)) ? true : false
        break
    }
    Sleep(500)
}

if !started {
    logFile := A_ScriptDir "\obs_subtitles.log"
    tail := LogTail(logFile, 12)
    msg := "The app did not start.`n`n"
    msg .= (tail != "") ? "Last lines of obs_subtitles.log:`n`n" tail "`n`n" : "No error was written to the log.`n`n"
    msg .= "Yes = open the log file`nNo = run it in a console window to see the errors`nCancel = close"
    answer := MsgBox(msg, TITLE, "YesNoCancel Iconx")
    if (answer = "Yes") {
        if FileExist(logFile)
            Run('notepad.exe "' logFile '"')
    } else if (answer = "No") {
        cmdline := '"' py '" "' target '"' extra
        Run(A_ComSpec ' /k "' cmdline '"', A_ScriptDir)
    }
}
ExitApp


; ============================================================================
; Helpers
; ============================================================================

; Returns the full path of a working python.exe, or "" if none is found.
FindPython() {
    tmp := A_Temp "\obs_subtitles_python.txt"
    for cmd in ["py -3", "python"] {
        try FileDelete(tmp)
        code := RunWait(A_ComSpec ' /c ' cmd ' -c "import sys;print(sys.executable)" > "' tmp '" 2>nul', , "Hide")
        if (code = 0 && FileExist(tmp)) {
            ; Python writes to a redirected file in the Windows ANSI code page (CP0);
            ; also try UTF-8 so user names with accents (e.g. Hungarian) still work.
            for enc in ["CP0", "UTF-8"] {
                exe := Trim(FileRead(tmp, enc), " `t`r`n")
                if (exe != "" && FileExist(exe))
                    return exe
            }
        }
    }
    ; Fallback: the default per-user install location (e.g. right after winget)
    best := ""
    Loop Files, EnvGet("LOCALAPPDATA") "\Programs\Python\Python3*\python.exe"
        best := A_LoopFilePath
    return best
}

; Offers to install Python 3.12 with winget (built into Windows 10/11).
InstallPython() {
    answer := MsgBox("Python was not found.`n`nInstall Python 3.12 now? (uses winget, one time only)", TITLE, "YesNo Iconi")
    if (answer != "Yes")
        return ""
    RunWait(A_ComSpec ' /c winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements & pause')
    return FindPython()
}

; True if all required packages can already be imported.
DepsOk(py) {
    code := RunWait('"' py '" -c "import numpy, faster_whisper, sounddevice, pyaudiowpatch"', , "Hide")
    return code = 0
}

; True if the app's web server answers on the given port. Uses 127.0.0.1 (the app listens
; on IPv4 only) and bypasses any system proxy so "localhost" quirks cannot fool the check.
IsUp(port) {
    try {
        req := ComObject("WinHttp.WinHttpRequest.5.1")
        req.SetProxy(1)
        req.SetTimeouts(2000, 2000, 2000, 4000)
        req.Open("GET", "http://127.0.0.1:" port "/api/state", false)
        req.Send()
        return req.Status = 200
    } catch {
        return false
    }
}

; Returns the last n lines of a text file ("" if it cannot be read).
LogTail(file, n) {
    if !FileExist(file)
        return ""
    try {
        lines := StrSplit(Trim(FileRead(file, "UTF-8"), "`r`n"), "`n", "`r")
    } catch {
        return ""
    }
    first := Max(1, lines.Length - n + 1)
    out := ""
    Loop lines.Length - first + 1
        out .= lines[first + A_Index - 1] "`n"
    return Trim(out, "`n")
}
