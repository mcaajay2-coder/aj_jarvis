"""Google Gemini writes down speech, through the OpenRouter key that the person saved. Used only when they choose it in Voice."""

import base64
import io
import json
import urllib.error
import urllib.request
import wave

from jarvis import providers, sarvam

URL = "https://openrouter.ai/api/v1/audio/transcriptions"
MODEL = "google/gemini-3.5-transcribe"


def key():
    return providers.get_key("openrouter", providers.endpoint("openrouter"))


def transcribe(pcm):
    """What was said in 16 kHz sound. The list of names that it should expect is fixed: the apps on the PC are not sent."""
    sound = io.BytesIO()
    with wave.open(sound, "wb") as out:
        out.setparams((1, 2, 16000, 0, "NONE", ""))
        out.writeframes(pcm)
    body = json.dumps({"model": MODEL, "input_audio": {"data": base64.b64encode(sound.getvalue()).decode(), "format": "wav"}, "keyterms": list(sarvam.TERMS)})
    request = urllib.request.Request(URL, data=body.encode(), headers={
        "User-Agent": "AJ-Jarvis/1.0", "Accept": "application/json", "Content-Type": "application/json", "Authorization": "Bearer " + key()})
    try:
        with urllib.request.build_opener(sarvam.NoRedirect()).open(request, timeout=14) as response:
            text = json.loads(response.read(300000)).get("text")
    except urllib.error.HTTPError as error:
        raise providers.Unavailable({
            401: "OpenRouter did not accept the key. Check it in AI providers.",
            402: "Your OpenRouter credits are used up. Add credits on openrouter.ai.",
            429: "OpenRouter is busy. Try again in a moment."}.get(error.code, f"OpenRouter returned HTTP {error.code} for speech.")) from None
    except (OSError, ValueError, AttributeError):
        raise providers.Unavailable("OpenRouter could not be reached for speech. Check the internet connection.") from None
    text = text.strip() if isinstance(text, str) else ""
    return text if any(c.isalnum() for c in text) else ""
