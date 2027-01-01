"""Windows speech engine. Audio remains on the PC. Pause capture during playback."""
import os
import subprocess
import sys
import winreg
from pathlib import Path

RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE = "AJ Jarvis Voice"
ENGINE = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
$r=[System.Speech.Recognition.SpeechRecognitionEngine]::new()
$s=[System.Speech.Synthesis.SpeechSynthesizer]::new()
try {
  $names=[System.Speech.Recognition.Choices]::new([string[]]@('Hey Jarvis','AJ Jarvis','Hey AJ Jarvis','Hello Jarvis'))
  $wake=[System.Speech.Recognition.Grammar]::new([System.Speech.Recognition.GrammarBuilder]::new($names))
  $dict=[System.Speech.Recognition.DictationGrammar]::new()
  $r.LoadGrammar($wake)
  $r.LoadGrammar($dict)
  $dict.Enabled=$false
  $r.SetInputToDefaultAudioDevice()
  $cloud=__CLOUD__
  while ($true) {
    [Console]::WriteLine('READY')
    do {
      $heard=$r.Recognize([TimeSpan]::FromSeconds(12))
    } until ($heard -and $heard.Confidence -ge 0.72)
    $r.SetInputToNull()
    [Console]::WriteLine('WAKE')
    $s.Speak('Yes?')
    $dict.Enabled=$true
    $wake.Enabled=$false
    do {
      if ($cloud) {
        [Console]::WriteLine('RECORD')
      } else {
        $r.SetInputToDefaultAudioDevice()
        [Console]::WriteLine('LISTEN')
        # A cough or a fan ends one Recognize call with low confidence. Keep listening for the full time.
        $until=[DateTime]::UtcNow.AddSeconds(10)
        $said=$null
        $unclear=$false
        while (!$said -and [DateTime]::UtcNow -lt $until) {
          $words=$r.Recognize([TimeSpan]::FromSeconds([Math]::Max(1,($until-[DateTime]::UtcNow).TotalSeconds)))
          if ($words -and $words.Confidence -ge 0.45) { $said=$words.Text } elseif ($words) { $unclear=$true }
        }
        $r.SetInputToNull()
        if ($said) { [Console]::WriteLine('TEXT '+$said) }
        elseif ($unclear) { [Console]::WriteLine('UNCLEAR') }
        else { [Console]::WriteLine('MISSED') }
      }
      $next=[Console]::ReadLine()
      if (!$next) {return}
    } while ($next -eq 'AGAIN')
    $wake.Enabled=$true
    $dict.Enabled=$false
    $r.SetInputToDefaultAudioDevice()
  }
} finally { $r.Dispose(); $s.Dispose() }
"""


def startup(enabled):
    if not getattr(sys, "frozen", False):
        raise ValueError("Use the packaged AJ JARVIS app to set Windows startup.")
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN) as key:
        if enabled:
            winreg.SetValueEx(key, VALUE, 0, winreg.REG_SZ, f'"{sys.executable}" --background')
        else:
            try:
                winreg.DeleteValue(key, VALUE)
            except FileNotFoundError:
                pass


def start(cloud=False):
    exe = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    return subprocess.Popen([str(exe), "-NoProfile", "-NonInteractive", "-Command", ENGINE.replace("__CLOUD__", "$true" if cloud else "$false")],
                            creationflags=subprocess.CREATE_NO_WINDOW, stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
