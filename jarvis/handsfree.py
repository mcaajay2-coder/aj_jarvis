"""Hey Jarvis, and Hey Moose for the floating assistant. All that waits for a phrase runs on this PC: small models score the sound, and Windows speech gives a second opinion."""
import audioop
import base64
import os
import queue
import subprocess
import sys
import threading
import time
import winreg
from collections import deque
from contextlib import closing
from pathlib import Path

from jarvis import speech_turn

RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE = "AJ Jarvis Voice"
MODELS = Path(__file__).resolve().parent / "wake"
BLOCK = 1280  # samples in 80 ms
# The model alone missed one in six with Indian voices, and Windows alone took every second ordinary sentence for the phrase.
# A high score is enough. With a low one, Windows has to hear the phrase too.
SURE, MAYBE = 0.5, 0.02
LIKELY = 0.7  # for Hey Moose, where Windows speech has to agree too
SETTLE = 0.15  # seconds until Jarvis's own voice has left the speaker
# Windows speech: says "Yes?", checks an unsure phrase and takes dictation. One request per line on stdin, one answer per line.
HELPER = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
$r=[System.Speech.Recognition.SpeechRecognitionEngine]::new()
$judge=[System.Speech.Recognition.SpeechRecognitionEngine]::new()
$s=[System.Speech.Synthesis.SpeechSynthesizer]::new()
try {
  $r.LoadGrammar([System.Speech.Recognition.DictationGrammar]::new())
  $words=@{
    wake='Hey Jarvis','Hello Jarvis','Hi Jarvis','AJ Jarvis','Hey AJ Jarvis'
    moose='Hey Moose','Hello Moose','Hi Moose'
    other='Hey Travis','Hello Travis','Hey Charles','Hello Charles','Hey George','Hello George','Hello Janice','Hello Jasmine','Hey Jeremy',
      'Hey James','Hey Alexa','Hey Siri','Okay Google','Hey just','Hey guys','Hello service','the service','jar of','the jar','open the jar','the office','nervous','harvest','journey',
      'Hello','Hey','Hi','Yes','No','Okay','Amma','Appa','Anna','Hey moon','Hey mouse','Hey who','Hey you','Hey man','Hey mom','Hey dude','Hey boss','Hey Bruce','Hey Lucy','Hey Maya','Hey Muthu',
      'the news','the moon','the mouse','the movies','moves','move','music','play music','may lose','lose','use','use this','whose','who is','shoes','juice','news','Thank you','Good morning','Her dog','Come here'
  }
  foreach ($name in $words.Keys) {
    $g=[System.Speech.Recognition.Grammar]::new([System.Speech.Recognition.GrammarBuilder]::new([System.Speech.Recognition.Choices]::new([string[]]$words[$name])))
    $g.Name=$name
    $judge.LoadGrammar($g)
  }
  $judge.UpdateRecognizerSetting('CFGConfidenceRejectionThreshold',20)
  $format=[System.Speech.AudioFormat.SpeechAudioFormatInfo]::new(16000,[System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen,[System.Speech.AudioFormat.AudioChannel]::Mono)
  [Console]::WriteLine('UP')
  while ($line=[Console]::In.ReadLine()) {
    if ($line -eq 'SAY') {
      $s.Speak('Yes?')
      [Console]::WriteLine('SAID')
    } elseif ($line -eq 'HEAR') {
      $r.SetInputToDefaultAudioDevice()
      # A cough or a fan ends one Recognize call with low confidence. Keep listening for the full time.
      $until=[DateTime]::UtcNow.AddSeconds(10)
      $said=$null
      $unclear=$false
      while (!$said -and [DateTime]::UtcNow -lt $until) {
        $heard=$r.Recognize([TimeSpan]::FromSeconds([Math]::Max(1,($until-[DateTime]::UtcNow).TotalSeconds)))
        if ($heard -and $heard.Confidence -ge 0.45) { $said=$heard.Text } elseif ($heard) { $unclear=$true }
      }
      $r.SetInputToNull()
      if ($said) { [Console]::WriteLine('TEXT '+$said) }
      elseif ($unclear) { [Console]::WriteLine('UNCLEAR') }
      else { [Console]::WriteLine('MISSED') }
    } else {
      $sound=[IO.MemoryStream]::new([Convert]::FromBase64String($line))
      $best=@{wake=0;moose=0;other=0}
      try {
        $judge.SetInputToAudioStream($sound,$format)
        while ($heard=$judge.Recognize()) { if ($heard.Confidence -gt $best[$heard.Grammar.Name]) { $best[$heard.Grammar.Name]=$heard.Confidence } }
      } catch { } finally { $judge.SetInputToNull(); $sound.Dispose() }
      [Console]::WriteLine($(if ($best.wake -ge 0.5 -and $best.wake -ge $best.moose -and $best.wake -gt $best.other) {'WAKE'} elseif ($best.moose -ge 0.7 -and $best.moose -gt $best.other) {'MOOSE'} else {'OTHER'}))
    }
  }
} finally { $r.Dispose(); $judge.Dispose(); $s.Dispose() }
"""


class Model:
    """The openWakeWord "hey jarvis" model. Each block of 80 ms gives a score from 0 to 1."""

    def __init__(self):
        import numpy
        import onnxruntime
        options = onnxruntime.SessionOptions()
        options.inter_op_num_threads = options.intra_op_num_threads = 1
        def load(name):
            return onnxruntime.InferenceSession(str(MODELS / f"{name}.onnx"), options, providers=["CPUExecutionProvider"])
        self._np = numpy
        self._mel, self._embed, self._wake = load("melspectrogram"), load("embedding_model"), load("hey_jarvis_v0.1")
        self._input = self._wake.get_inputs()[0].name
        self.reset()

    def reset(self):
        np = self._np
        self._tail, self._seen = np.zeros(480, np.float32), 0
        self._frames, self._features = np.ones((76, 32), np.float32), np.zeros((16, 96), np.float32)

    def score(self, block):
        np = self._np
        sound = np.frombuffer(block, np.int16).astype(np.float32)
        bands = self._mel.run(None, {"input": np.concatenate([self._tail, sound])[None]})[0].reshape(-1, 32) / 10 + 2
        self._tail = sound[-480:]
        self._frames = np.concatenate([self._frames, bands[-8:]])[-76:].astype(np.float32)
        feature = self._embed.run(None, {"input_1": self._frames[None, ..., None]})[0].reshape(1, 96)
        self._features = np.concatenate([self._features[1:], feature])
        self._seen += 1
        # The first blocks hold the made-up start values.
        return float(self._wake.run(None, {self._input: self._features[None]})[0].squeeze()) if self._seen > 6 else 0.0


def moose(model):
    """A function that says, 0 to 1, how much the last second sounded like "Hey Moose". One layer on the features of the Hey Jarvis model,
    trained with computer voices. Voices left out of the training were heard 166 times out of 180, with 32 of 840 other short calls let through."""
    import numpy as np
    with np.load(Path(__file__).resolve().parent / "moose.npz") as saved:
        mean, spread, weights, start = (saved[name] for name in ("mean", "spread", "weights", "start"))
    return lambda: float(1 / (1 + np.exp(-((model._features[-10:].ravel() - mean) / spread @ weights + start))))


class ShortCall:
    """Hears "Hey Moose": a short call with silence around it, that the small model and Windows speech both take for the name."""

    def __init__(self, voice, likely, judge):
        self._voice, self._likely, self._judge, self._best = voice, likely, judge, 0.0
        self._sound, self._spoken, self._quiet = deque(maxlen=31), 0, 0

    def __call__(self, block):
        self._sound.append(block)
        if self._voice(block) >= 0.5:
            self._spoken, self._quiet = self._spoken + 1, 0
            return False
        self._quiet += 1
        if not self._spoken:
            return False
        self._best = max(self._best, self._likely()) if self._quiet > 2 else 0.0
        if self._quiet < 5:
            return False
        spoken, self._spoken = self._spoken, 0
        return 3 <= spoken <= 18 and self._best >= LIKELY and self._judge(b"".join(list(self._sound)[-(spoken + 13):])) == "MOOSE"


def wait_wake(blocks, model, agrees, near=lambda score: None, call=None):
    """True when the phrase is in the blocks of sound, "MOOSE" when ``call`` hears the other one, False when they end.

    ``agrees`` is the second opinion on the last two seconds."""
    sound, best, left = deque(maxlen=28), 0.0, 0
    model.reset()
    for block in blocks:
        sound.append(block)
        score = model.score(block)
        if score >= SURE:
            return True
        if call and call(block):
            return "MOOSE"
        if left:
            best, left = max(best, score), left - 1
            if left == 4 and agrees(b"".join(sound)):  # the phrase has ended
                return True
            if not left and best >= 0.1:
                near(best)
        elif score >= MAYBE:
            best, left = score, 10
    return False


class Listener:
    """Waits for the phrase in a thread of its own. Events come one per line, and a reply line moves a conversation on."""

    def __init__(self, cloud, moose=False):
        self.since = None  # when the person may have begun to speak
        self._moose = moose
        self.stdout = self.stdin = self
        self._cloud, self._over = cloud, threading.Event()
        self._events, self._replies = queue.Queue(), queue.Queue()
        self._helper = _helper()
        threading.Thread(target=self._run, name="hey-jarvis", daemon=True).start()

    def readline(self):
        return self._events.get()

    def write(self, line):
        self._replies.put(line.decode().strip())

    def flush(self):
        pass

    def poll(self):
        return 0 if self._over.is_set() else None

    def terminate(self):
        self._over.set()
        self._replies.put("")
        self._helper.terminate()
        self._tell("")

    def _tell(self, event):
        self._events.put(event.encode() + b"\n" if event else b"")

    def _help(self, line):
        self._helper.stdin.write(line.encode() + b"\n")
        self._helper.stdin.flush()
        answer = self._helper.stdout.readline().decode("utf8", "replace").strip()
        if not answer:
            raise RuntimeError("Windows speech stopped.")
        return answer

    def _blocks(self):
        with closing(speech_turn.microphone(BLOCK)) as sound:
            for block in sound:
                if self._over.is_set():
                    return
                yield block

    def _judge(self, sound):
        # A quiet voice from across the room, brought to the level of a near one.
        peak = audioop.max(sound, 2) or 1
        return self._help(base64.b64encode(audioop.mul(sound, 2, min(8.0, max(1.0, 12000 / peak)))).decode())

    def _agrees(self, sound):
        return self._judge(sound) == "WAKE"

    def _goes_on(self, blocks):
        """Whether the person goes straight on after the phrase, as in "Hey Jarvis, open YouTube". Then "Yes?" would cut them off."""
        voice = speech_turn.Voice()
        return all([voice(block) >= 0.5 for _, block in zip(range(4), blocks)][1:])

    def _run(self):
        try:
            model = Model()
            if self._helper.stdout.readline().strip() != b"UP":
                raise RuntimeError("Windows speech did not start.")
            with speech_turn.microphone_open():
                self._talk(model)
        except Exception:  # whatever it is, the page says that the microphone stopped and starts a new listener
            pass
        finally:
            self._over.set()
            self._helper.terminate()
            self._tell("")

    def _talk(self, model):
        while not self._over.is_set():
            self._tell("READY")
            call = ShortCall(speech_turn.Voice(), moose(model), self._judge) if self._moose else None
            with closing(self._blocks()) as blocks:
                if not (woken := wait_wake(blocks, model, self._agrees, lambda score: self._tell(f"NEAR {round(100 * score)}"), call)):
                    break
                self.since = time.monotonic()
                self._tell("FLOAT" if woken == "MOOSE" else "WAKE")
                goes_on = self._cloud and woken is True and self._goes_on(blocks)
            if not goes_on:
                self._help("SAY")
                self.since = time.monotonic() + SETTLE
            while True:
                self._tell("RECORD" if self._cloud else "LISTEN")
                if not self._cloud:
                    self._tell(self._help("HEAR"))
                if self._replies.get() != "AGAIN":
                    break
                self.since = time.monotonic() + SETTLE


def microphone():
    """The id of the Windows default microphone, or "" when there is none. The caller has started COM."""
    from pycaw.pycaw import AudioUtilities
    try:
        return AudioUtilities.GetMicrophone().GetId()
    except (OSError, AttributeError):  # comtypes.COMError is an OSError
        return ""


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


def check():
    """0 when the packaged app has all that Hey Jarvis needs. It opens no microphone and no window."""
    listener = Listener.__new__(Listener)
    try:
        model = Model()
        speech_turn.has_voice(bytes(32000))
        for _ in range(20):
            score = model.score(bytes(2 * BLOCK))
        if moose(model)() >= LIKELY:
            return 2
        import sounddevice
        sounddevice.query_hostapis()
        listener._helper = _helper()
        ready = listener._helper.stdout.readline().strip() == b"UP" and listener._help(base64.b64encode(bytes(32000)).decode()) == "OTHER"
        listener._helper.terminate()
        return 0 if ready and score < MAYBE else 2
    except Exception:
        return 1


def _helper():
    exe = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    return subprocess.Popen([str(exe), "-NoProfile", "-NonInteractive", "-Command", HELPER], creationflags=subprocess.CREATE_NO_WINDOW,
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)


def start(cloud=False, moose=False):
    if not (MODELS / "hey_jarvis_v0.1.onnx").is_file():
        raise ValueError("The Hey Jarvis model is missing. Run scripts\\setup-jarvis.ps1 and build the app again.")
    return Listener(cloud, moose)
