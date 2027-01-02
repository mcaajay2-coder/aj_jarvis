"""In-memory microphone turns for Groq Whisper. No open-ended background uploads."""
import audioop
import io
import json
import os
import queue
import re
import threading
import time
import urllib.request
import urllib.error
import wave
from collections import deque
from concurrent.futures import Future
from contextlib import contextmanager

from jarvis import hearing, providers


PAUSE = 25  # frames of 40 ms: a second of silence ends a turn
SHORT_PAUSE = 15  # after a question that takes yes or no


STAY, FAR, LEAD = 0.2, 0.25, 18  # the turn goes on above this certainty and this part of the usual loudness; frames kept before it


def pcm_turn(frames, voice, cancelled, level, patience=250, early=None, pause=PAUSE):
    """One turn from frames of 40 ms. ``voice`` says how sure it is, 0 to 1, that a person speaks in a frame. Loudness alone took music or a
    fan for speech and cut a quiet voice. ``early`` gets the sound halfway into a pause."""
    lead = deque(maxlen=LEAD)
    streak, quiet, out, loud = 0, 0, [], deque(maxlen=75)
    for index, frame in enumerate(frames):
        if cancelled():
            return b""
        rms, sure = audioop.rms(frame, 2), voice(frame)
        level(min(1.0, rms / 3200))
        if not out:
            lead.append(frame)
            streak = streak + 1 if sure >= 0.5 else 0
            if streak:
                loud.append(rms)
            if streak >= 3:
                out.extend(lead)
            elif index >= patience - 1:
                return b""
        else:
            out.append(frame)
            # Someone far behind the person, or a television, does not keep the turn open.
            speaks = sure >= STAY and rms >= FAR * sorted(loud)[len(loud) // 2]
            if speaks and sure >= 0.5:
                loud.append(rms)
            quiet = 0 if speaks else quiet + 1
            if early and quiet == pause // 2:
                early(b"".join(out))
            if quiet >= pause or len(out) >= 500:
                break
    return b"".join(out)


class _Stream:
    """The Windows default microphone, open once for all who listen. The last seconds are kept, so a turn can begin in the past."""

    def __init__(self, sd):
        self.lock, self.listeners, self.users, self.last = threading.Lock(), [], 0, deque(maxlen=200)  # 4 seconds
        self._stream = sd.RawInputStream(samplerate=16000, channels=1, dtype="int16", blocksize=320, callback=self._take)
        self._stream.start()

    def _take(self, data, *_):
        piece = time.monotonic(), bytes(data)
        with self.lock:
            self.last.append(piece)
            for sound in self.listeners:
                sound.put(piece[1])

    def close(self):
        self._stream.close()


_now, _now_lock = [None], threading.Lock()  # the open _Stream


def _enter():
    import sounddevice as sd
    with _now_lock:
        if _now[0] is None:
            # PortAudio keeps the list of devices from its start, without a headset that came later.
            sd._terminate()
            sd._initialize()
            _now[0] = _Stream(sd)
        _now[0].users += 1
        return _now[0]


def _leave(stream, broken=False):
    with _now_lock:
        stream.users -= 1
        if (broken or not stream.users) and _now[0] is stream:
            _now[0] = None
            stream.close()


@contextmanager
def microphone_open():
    """Keeps the microphone open between two listeners. Opening it took 0.2 to 1.9 seconds here, and the first words were lost in that time."""
    stream = _enter()
    try:
        yield
    finally:
        _leave(stream)


class microphone:
    """Blocks of sound from the microphone, without end. ``since`` is the moment to begin at, at most 4 seconds ago. Raises OSError when it stops giving any."""

    def __init__(self, block, since=None):
        self._size, self._left, self._sound, self._broken = block * 2, b"", queue.Queue(), False
        self._stream = _enter()
        with self._stream.lock:
            for at, data in self._stream.last if since else ():
                if at >= since:
                    self._sound.put(data)
            self._stream.listeners.append(self._sound)

    def __iter__(self):
        return self

    def __next__(self):
        while len(self._left) < self._size:
            try:
                self._left += self._sound.get(timeout=3)
            except queue.Empty:
                self._broken = True
                raise OSError("The microphone stopped.") from None
        block, self._left = self._left[:self._size], self._left[self._size:]
        return block

    def close(self):
        stream, self._stream = self._stream, None
        if stream:
            with stream.lock:
                stream.listeners.remove(self._sound)
            _leave(stream, self._broken)


_detector, _detector_lock = [], threading.Lock()


class Voice:
    """How sure the Silero model is that a person speaks, for one sound that comes in pieces. It runs on this PC."""

    def __init__(self):
        import numpy
        with _detector_lock:
            if not _detector:
                import onnxruntime
                from jarvis.handsfree import MODELS as FOLDER
                options = onnxruntime.SessionOptions()
                options.intra_op_num_threads = options.inter_op_num_threads = 1
                _detector.append(onnxruntime.InferenceSession(str(FOLDER / "silero_vad.onnx"), options, providers=["CPUExecutionProvider"]))
        self._np, self._rate, self._left, self._sure = numpy, numpy.array(16000, numpy.int64), b"", 0.0
        self._one = self._two = numpy.zeros((2, 1, 64), numpy.float32)

    def each(self, sound):
        """The scores of the 32 ms pieces that this sound completes."""
        np, self._left = self._np, self._left + sound
        while len(self._left) >= 1024:
            piece = np.frombuffer(self._left[:1024], np.int16).astype(np.float32)[None] / 32768
            self._left = self._left[1024:]
            sure, self._one, self._two = _detector[0].run(None, {"input": piece, "sr": self._rate, "h": self._one, "c": self._two})
            self._sure = float(sure[0, 0])
            yield self._sure

    def __call__(self, sound):
        return max(self.each(sound), default=self._sure)


def has_voice(pcm):
    """Whether a person speaks in the recording. Whisper writes "Thank you for watching" and the like for a fan or a knock."""
    heard = 0
    for sure in Voice().each(pcm):
        heard += sure > 0.5
        if heard >= 3:
            return True
    return False


def even(pcm):
    """The recording without hum below the voice, and with a quiet voice brought to the level of a near one."""
    import numpy as np
    sound = np.frombuffer(pcm[:len(pcm) // 2 * 2], np.int16).astype(np.float32)
    if len(sound) < 1600:
        return pcm
    bands = np.fft.rfft(sound)
    bands[:int(80 * len(sound) / 16000)] = 0
    sound = np.fft.irfft(bands, len(sound))
    # The loudest hundredth of the sound, so that one knock does not decide.
    sound *= min(12.0, max(1.0, 12000 / max(1.0, float(np.quantile(np.abs(sound), 0.99)))))
    return np.clip(sound, -32768, 32767).astype(np.int16).tobytes()


def record(cancelled, level, patience=250, early=None, pause=PAUSE, since=None):
    """The next spoken turn. A noise does not end the wait for it."""
    frames, voice, until = microphone(640, since), Voice(), time.monotonic() + patience * 0.04
    try:
        while (left := round((until - time.monotonic()) / 0.04)) > 0:
            pcm = pcm_turn(frames, voice, cancelled, level, left, early, pause)
            if not pcm or has_voice(pcm):
                return pcm
        return b""
    finally:
        frames.close()
        level(0)


class Ahead:
    """Has a turn written down while the pause at its end still runs. If the person goes on, the result is dropped."""

    def __init__(self, hear):
        self._hear, self._last, self._asked = hear, None, 0

    def __call__(self, pcm):
        self._last = None
        if self._asked >= 2:  # a slow speaker should not use up the free requests
            return
        words = Future()
        self._last = (len(pcm), words)

        def work():
            try:
                if has_voice(pcm):
                    self._asked += 1
                    words.set_result(self._hear(pcm))
                else:
                    words.set_result(None)
            except BaseException as error:  # raised again where the words are wanted
                words.set_exception(error)
        threading.Thread(target=work, name="hear-ahead", daemon=True).start()

    def words(self, pcm):
        # Only silence may follow what was written down. 1,280 bytes are one frame.
        if self._last and 0 <= len(pcm) - self._last[0] <= (PAUSE - PAUSE // 2 + 1) * 1280:
            found = self._last[1].result(timeout=40)
            if found is not None:
                return found
        return self._hear(pcm)


# The full model first: on five Tamil samples it got 12% of the letters wrong, and the fast one 19%. Each has its own free quota.
# A bare list of names came back as if the person had said it. hearing.EXAMPLE is a few whole sentences instead, and _echo drops them.
MODELS = ("whisper-large-v3", "whisper-large-v3-turbo")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def transcribe(pcm):
    """What was said. Speech that Whisper takes for a neighbouring language is heard again as Tamil."""
    text, language = _whisper(pcm)
    text = _echo(text)
    if text and language and language.casefold() not in {"tamil", "ta", "english", "en"}:
        text = _echo(_whisper(pcm, "ta")[0]) or text
    return text


# What Whisper learned from the end of videos and writes when it hears no clear words.
_VIDEO_END = re.compile(r"amara\.org|thanks? (?:you )?(?:so much |very much )?for (?:watching|listening)|^(?:please )?(?:like,? (?:share,? )?and )?subscribe(?: to (?:my|our|the) channel| now)?[.!]*$|^subtitles? by|"
                        r"பார்த்ததற்கு நன்றி|பார்த்தமைக்கு நன்றி|சப்ஸ்கிரைப் செய்யுங்கள்", re.I)


def _echo(text):
    """The text without what Whisper adds: endings of videos, the example sentences, a sentence twice, or the command once more in English."""
    parts = [part for part in re.split(r"(?<=[.?!])\s+", text.strip()) if part and not (len(part) <= 90 and _VIDEO_END.search(part))]
    parts = [part for at, part in enumerate(parts) if part.casefold().rstrip(" .?!") not in {before.casefold().rstrip(" .?!") for before in parts[:at]}]
    text = " ".join(parts)
    examples = re.split(r"(?<=[.?!])\s+", hearing.EXAMPLE)
    if len(parts) > 1 and all(part in examples for part in parts):
        return ""
    if len(parts) == 2 and re.search("[\u0b80-\u0bff]", parts[0]) and re.match(r"open \S", parts[1], re.I) and re.search(r"\bopen\b|ஓப்பன்|ஓபன்", parts[0], re.I):
        return parts[0]
    return text


_rest = {}  # model: when Groq takes requests for it again


def _whisper(pcm, language=""):
    # A used-up model is left alone for the time Groq named, so a turn does not wait for its refusal.
    ready = [model for model in MODELS if _rest.get(model, 0) <= time.monotonic()]
    for model in ready or MODELS:
        try:
            return _request(pcm, model, language)
        except providers.Unavailable as error:
            last = error  # busy or used up: the other model
    raise ValueError(str(last)) from None


def _request(pcm, model, language):
    key = providers.get_key("groq", providers.endpoint("groq"))
    if not key:
        raise ValueError("Add your Groq key in AI providers or choose Windows speech.")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as out:
        out.setparams((1, 2, 16000, 0, "NONE", ""))
        out.writeframes(pcm)
    boundary = os.urandom(20).hex()
    def field(name, data, extra=""):
        return (f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"{extra}\r\n\r\n'.encode()
                + data + b"\r\n")
    body = (field("model", model.encode()) + field("response_format", b"verbose_json")
            + field("temperature", b"0") + field("prompt", hearing.EXAMPLE.encode()) + (field("language", language.encode()) if language else b"") + field("file", buf.getvalue(), '; filename="turn.wav"\r\nContent-Type: audio/wav')
            + f"--{boundary}--\r\n".encode())
    req = urllib.request.Request("https://api.groq.com/openai/v1/audio/transcriptions", data=body,
        headers={"User-Agent": "AJ-Jarvis/1.0", "Accept": "application/json", "Authorization": "Bearer " + key, "Content-Type": "multipart/form-data; boundary=" + boundary})
    try:
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=14) as response:
            result = json.loads(response.read(300000))
    except urllib.error.HTTPError as exc:
        failure = providers.Unavailable if exc.code in {404, 408, 429, 500, 502, 503, 504} else ValueError
        if exc.code == 429:
            wait = (exc.headers or {}).get("retry-after") or ""
            wait = min(3600, int(wait)) if wait.isdigit() else 5
            _rest[model] = time.monotonic() + wait
            raise failure(f"Groq's free limit for speech is used up. It takes the next turn in about {max(1, round(wait / 60))} min. You can type until then.") from None
        raise failure(f"Groq speech returned HTTP {exc.code}. Check your key.") from None
    except (OSError, ValueError):
        raise providers.Unavailable("Groq speech is unavailable. Try again or use Windows speech.") from None
    segments = result.get("segments") or []
    if segments and all(s.get("no_speech_prob", 0) > .62 or s.get("avg_logprob", 0) < -1.1 for s in segments):
        return "", ""
    text = result.get("text", "").strip()
    return (text if any(c.isalnum() for c in text) else ""), str(result.get("language") or "")  # Whisper writes "..." for a breath or a click.


# A sentence does not end with these, so the person is still thinking about the rest.
UNFINISHED = re.compile(r"(?:^|\s)(?:a|an|the|and|or|but|to|of|in|on|at|for|from|with|my|your|is|are|how|what|which|because|if|then|மற்றும்|அப்புறம்|ஒரு)"
                        r"(?:\.\.\.|…|,)?$", re.I)


def finish(words, cancelled, level, hear=None):
    """The words with what follows, when the first pause came in the middle of a sentence."""
    for _ in range(2):
        if not UNFINISHED.search(words) or cancelled():
            break
        pcm = record(cancelled, level, 75)  # three seconds to go on
        if not pcm or cancelled():
            break
        words = (words.rstrip(" .…,") + " " + (hear or transcribe)(pcm)).strip()
    return words


def command(text):
    words = re.sub(r"^(?:hey |ஏ )?(?:jarvis|ஜார்விஸ்)[ ,]+", "", text.strip(), flags=re.I).rstrip(" .?!")
    words = re.sub(r"[, ]+please$", "", words, flags=re.I)
    match = re.fullmatch(r"(.+?)(?:ஐ|ய்| அ| ஐ)?\s*(?:ஓ(?:ப்)?பன்|open)\s*(?:பண்ணு(?:ங்க|ங்கள்)?|செய்|pannu(?:nga)?)|(.+?)\s+திற(?:க்கவும்)?", words, re.I)
    if match:
        words = "open " + (match[1] or match[2]).strip()
    names = {"க்ரோம்": "chrome", "குரோம்": "chrome", "கால்குலேட்டர்": "calculator",
             "யூடியூப்": "YouTube", "நோட்பேட்": "notepad", "ஜிமெயில்": "gmail",
             "கூகுள்": "google", "செட்டிங்ஸ்": "settings", "கேல்குலேட்டர்": "calculator"}
    if words.lower().startswith("open "):
        words = "open " + names.get(words[5:], words[5:])
    return {"நேரம் என்ன": "what time is it", "இப்ப மணி என்ன": "what time is it",
            "மணி என்ன": "what time is it", "பேட்டரி எவ்வளவு": "battery level"}.get(words, words)

