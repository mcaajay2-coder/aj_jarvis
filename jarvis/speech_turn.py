"""In-memory microphone turns for Groq Whisper. No open-ended background uploads."""
import audioop
import io
import json
import os
import re
import urllib.request
import urllib.error
import wave
from collections import deque

from jarvis import providers


def pcm_turn(frames, cancelled, level):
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
            elif index >= 249:
                return b""
        else:
            out.append(frame)
            quiet = quiet + 1 if rms < max(70, noise * 1.9) else 0
            if quiet >= 21 or len(out) >= 500:
                break
    return b"".join(out)


def record(cancelled, level):
    import sounddevice as sd
    try:
        with sd.RawInputStream(samplerate=16000, channels=1, dtype="int16", blocksize=640) as mic:
            def frames():
                while True:
                    yield bytes(mic.read(640)[0])
            return pcm_turn(frames(), cancelled, level)
    finally:
        level(0)


# Names Whisper should expect. Tanglish requests mix them into Tamil.
HINT = "Jarvis, YouTube, Chrome, Teams, WhatsApp, dark mode, volume, open பண்ணு, play பண்ணு."


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def transcribe(pcm):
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
    body = (field("model", b"whisper-large-v3-turbo") + field("response_format", b"verbose_json")
            + field("temperature", b"0") + field("prompt", HINT.encode()) + field("file", buf.getvalue(), '; filename="turn.wav"\r\nContent-Type: audio/wav')
            + f"--{boundary}--\r\n".encode())
    req = urllib.request.Request("https://api.groq.com/openai/v1/audio/transcriptions", data=body,
        headers={"User-Agent": "AJ-Jarvis/1.0", "Accept": "application/json", "Authorization": "Bearer " + key, "Content-Type": "multipart/form-data; boundary=" + boundary})
    try:
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=14) as response:
            result = json.loads(response.read(300000))
    except urllib.error.HTTPError as exc:
        raise ValueError(f"Groq speech returned HTTP {exc.code}. Check your key or quota.") from None
    except (OSError, ValueError):
        raise ValueError("Groq speech is unavailable. Try again or use Windows speech.") from None
    segments = result.get("segments") or []
    if segments and all(s.get("no_speech_prob", 0) > .62 or s.get("avg_logprob", 0) < -1.1 for s in segments):
        return ""
    return result.get("text", "").strip()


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

