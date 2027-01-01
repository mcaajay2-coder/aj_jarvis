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

from jarvis import hearing, providers


def pcm_turn(frames, cancelled, level, patience=250):
    # 40 ms frames. Keep 320 ms before speech and stop on a natural pause.
    lead = deque(maxlen=8)
    recent, noise, streak, quiet, out = deque(maxlen=50), 0, 0, 0, []
    for index, frame in enumerate(frames):
        if cancelled():
            return b""
        rms = audioop.rms(frame, 2)
        level(min(1.0, rms / 3200))
        if not out:
            lead.append(frame)
            # The room's level is the quiet fifth of the last two seconds. The first frames alone can hold the
            # end of Jarvis's own "Yes?", which made the threshold too high for a normal voice.
            recent.append(rms)
            noise = min(240, sorted(recent)[len(recent) // 5])
            streak = streak + 1 if rms >= max(95, noise * 2.2) else 0
            if streak >= 3:
                out.extend(lead)
            elif index >= patience - 1:
                return b""
        else:
            out.append(frame)
            quiet = quiet + 1 if rms < max(70, noise * 1.9) else 0
            if quiet >= 25 or len(out) >= 500:
                break
    return b"".join(out)


_open, _open_lock = [0], threading.Lock()


def microphone(block):
    """Blocks of sound from the Windows default microphone, without end. Raises OSError when it stops giving any."""
    import sounddevice as sd
    sound = queue.Queue()
    with _open_lock:
        if not _open[0]:
            # PortAudio keeps the list of devices from its start, without a headset that came later.
            sd._terminate()
            sd._initialize()
        _open[0] += 1
    try:
        with sd.RawInputStream(samplerate=16000, channels=1, dtype="int16", blocksize=block, callback=lambda data, *_: sound.put(bytes(data))):
            while True:
                try:
                    yield sound.get(timeout=3)
                except queue.Empty:
                    raise OSError("The microphone stopped.") from None
    finally:
        with _open_lock:
            _open[0] -= 1


def record(cancelled, level, patience=250):
    frames = microphone(640)
    try:
        return pcm_turn(frames, cancelled, level, patience)
    finally:
        frames.close()
        level(0)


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


def _echo(text):
    """The text without what Whisper adds to a short clip: the example sentences, or the command once more in English."""
    parts = [part for part in re.split(r"(?<=[.?!])\s+", text.strip()) if part]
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


def finish(words, cancelled, level):
    """The words with what follows, when the first pause came in the middle of a sentence."""
    for _ in range(2):
        if not UNFINISHED.search(words) or cancelled():
            break
        pcm = record(cancelled, level, 75)  # three seconds to go on
        if not pcm or cancelled():
            break
        words = (words.rstrip(" .…,") + " " + transcribe(pcm)).strip()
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

