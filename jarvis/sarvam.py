"""Sarvam AI for speech: what was said, in Tamil, English and mixed speech, and replies read aloud. Used only with the person's own key."""

import base64
import io
import json
import os
import re
import urllib.error
import urllib.request
import wave

from jarvis import providers

URL = "https://api.sarvam.ai"
# Names that recognition should expect. This list is fixed: the apps on the PC are not sent.
TERMS = ("Jarvis", "Claude", "ChatGPT", "Gemini", "Copilot", "Perplexity", "YouTube", "Chrome", "Edge", "Google", "Gmail", "WhatsApp", "Telegram",
         "Instagram", "Facebook", "Spotify", "Teams", "Outlook", "Excel", "Word", "PowerPoint", "Notepad", "Calculator", "Paint", "VS Code",
         "Visual Studio Code", "GitHub Desktop", "Docker Desktop", "T3 Code", "pgAdmin", "Ollama", "OpenCode", "VLC", "Task Manager", "Settings",
         "screenshot", "wallpaper", "prompt", "dark mode", "light mode", "brightness", "volume", "Bluetooth", "Wi-Fi", "browser", "tab", "RAM", "laptop",
         "desktop", "folder")
# The script of a text, its language code, and the voice that reads it.
_FLASH, _V3 = "bulbul:v4-flash", "bulbul:v3"
SCRIPTS = (("\u0b80-\u0bff", "ta-IN", _FLASH, "vijay_ta_narration"), ("\u0900-\u097f", "hi-IN", _V3, "shubh"), ("\u0c00-\u0c7f", "te-IN", _V3, "shubh"),
           ("\u0c80-\u0cff", "kn-IN", _V3, "shubh"), ("\u0d00-\u0d7f", "ml-IN", _V3, "shubh"), ("\u0980-\u09ff", "bn-IN", _V3, "shubh"),
           ("\u0a80-\u0aff", "gu-IN", _V3, "shubh"), ("\u0a00-\u0a7f", "pa-IN", _V3, "shubh"), ("\u0b00-\u0b7f", "od-IN", _V3, "shubh"))
ENGLISH = ("en-IN", _FLASH, "shubh_en_narration")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def key():
    return providers.get_key("sarvam", URL)


def save(value):
    value = value.strip()
    if not value:
        raise ValueError("Paste your Sarvam API key first.")
    if value.startswith(("gsk_", "sk-or-", "nvapi-")):
        raise ValueError("This key belongs to a different provider.")
    providers.save_key("sarvam", URL, value)


def forget():
    providers.forget_key("sarvam", URL)


def _send(route, body, kind, longest):
    request = urllib.request.Request(URL + route, data=body, headers={
        "User-Agent": "AJ-Jarvis/1.0", "Accept": "application/json", "Content-Type": kind, "api-subscription-key": key()})
    try:
        with urllib.request.build_opener(NoRedirect()).open(request, timeout=14) as response:
            return json.loads(response.read(longest))
    except urllib.error.HTTPError as error:
        if error.code in {401, 403}:
            raise ValueError("Sarvam did not accept the key. Check it in Voice.") from None
        if error.code == 402:
            raise providers.Unavailable("Your Sarvam credits are used up. Add credits in the Sarvam dashboard.") from None
        if error.code == 429 or error.code >= 500:
            raise providers.Unavailable("Sarvam is busy. Try again in a moment.") from None
        raise providers.Unavailable(f"Sarvam returned HTTP {error.code}.") from None
    except (OSError, ValueError):
        raise providers.Unavailable("Sarvam could not be reached. Check the internet connection.") from None


def transcribe(pcm):
    """What was said in up to 30 seconds of 16 kHz sound: English words in English letters, the others in their own script."""
    sound = io.BytesIO()
    with wave.open(sound, "wb") as out:
        out.setparams((1, 2, 16000, 0, "NONE", ""))
        out.writeframes(pcm)
    edge = os.urandom(20).hex()
    body = b"".join(f'--{edge}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode() for name, value in (
        ("model", "saaras:v4"), ("mode", "codemix"), ("language_code", "unknown"), ("keyterms", json.dumps(TERMS))))
    body += (f'--{edge}\r\nContent-Disposition: form-data; name="file"; filename="turn.wav"\r\nContent-Type: audio/wav\r\n\r\n'.encode()
             + sound.getvalue() + f"\r\n--{edge}--\r\n".encode())
    text = _send("/speech-to-text", body, "multipart/form-data; boundary=" + edge, 300000).get("transcript")
    text = text.strip() if isinstance(text, str) else ""
    return text if any(c.isalnum() for c in text) else ""


def voice_for(text):
    """(language code, model, speaker) for the script that most letters of the text are in."""
    counts = [(len(re.findall(f"[{letters}]", text)), rest) for letters, *rest in SCRIPTS]
    most, found = max(counts, key=lambda row: row[0])
    # Names in English letters are common in an Indian sentence, so a third of the letters is enough.
    return tuple(found) if most and most * 2 >= len(re.findall("[A-Za-z]", text)) else ENGLISH


def speech(text):
    """The text read aloud, as (samples, samples per second). 16-bit, one channel."""
    language, model, speaker = voice_for(text)
    body = json.dumps({"text": text, "language_code": language, "model": model, "speaker": speaker, "speech_sample_rate": 22050, "output_audio_codec": "wav"})
    answer = _send("/text-to-speech", body.encode(), "application/json", 30_000_000)
    try:
        with wave.open(io.BytesIO(base64.b64decode(answer["audios"][0]))) as sound:
            if (sound.getnchannels(), sound.getsampwidth()) != (1, 2):
                raise ValueError
            return sound.readframes(sound.getnframes()), sound.getframerate()
    except (KeyError, IndexError, TypeError, ValueError, EOFError, wave.Error):
        raise providers.Unavailable("Sarvam sent no usable sound.") from None


def play(samples, rate, stopped):
    """Play the sound on the default speaker until its end or until ``stopped`` says so."""
    import sounddevice as sd
    block = rate // 10 * 2
    with sd.RawOutputStream(samplerate=rate, channels=1, dtype="int16") as out:
        for at in range(0, len(samples), block):
            if stopped():
                out.abort()
                return
            out.write(samples[at:at + block])
