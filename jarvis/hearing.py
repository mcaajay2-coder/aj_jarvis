"""What speech recognition wrote, put right: English words in Tamil letters, and names that it wrote by their sound.

Nothing here leaves the PC. ``tidy`` gives back the sentence with the words the person meant, such as "Claude open பண்ணு"
for "கிளாட் ஓப்பன் பண்ணு" or for "Glat open பண்ணு".
"""

import difflib
import re
import unicodedata

# An example of how people here mix the languages. Whisper follows its spelling, so an English word comes in English letters.
# Without it the speech model turned "கிளாட் ஓப்பன் பண்ணு" into an unrelated Tamil sentence.
EXAMPLE = ("Jarvis, Claude open பண்ணு. ChatGPT-ல ஒரு prompt போடு. YouTube-ல song play பண்ணு. Chrome, WhatsApp, VS Code, GitHub. "
           "Brightness குறை, volume கூட்டு, Bluetooth off பண்ணு.")

# English words as they are written in Tamil letters. Each name or word stands for all the forms after it.
LOANS = {
    "Claude": "கிளாட் க்ளாட் கிளாடு க்ளாடு கிலாட் கிளாடே க்ளாடே", "ChatGPT": "சாட்ஜிபிடி சாட்ஜிபிட்டி சேட்ஜிபிடி", "Gemini": "ஜெமினி ஜெமினை",
    "Copilot": "கோபைலட் கோபைலட்ட கோபிலட்", "Chrome": "க்ரோம் குரோம் கிரோம்", "YouTube": "யூடியூப் யூட்யூப் யூடுப்", "Google": "கூகுள் கூகிள்",
    "WhatsApp": "வாட்ஸ்அப் வாட்சப் வாட்சாப் வாட்ஸப் வாட்ஸாப்", "GitHub": "கிட்ஹப் கிட்ஹாப்", "Gmail": "ஜிமெயில் ஜீமெயில்", "Teams": "டீம்ஸ்",
    "Telegram": "டெலிகிராம்", "Instagram": "இன்ஸ்டாகிராம் இன்ஸ்டா", "Facebook": "ஃபேஸ்புக் பேஸ்புக்", "Spotify": "ஸ்பாட்டிஃபை ஸ்பாட்டிபை",
    "Notepad": "நோட்பேட் நோட்பேடு", "Calculator": "கால்குலேட்டர் கேல்குலேட்டர்", "Excel": "எக்செல் எக்ஸெல்", "PowerPoint": "பவர்பாயிண்ட்",
    "Outlook": "அவுட்லுக்", "Docker": "டாக்கர்", "Windows": "விண்டோஸ்", "Visual": "விஷுவல்", "Studio": "ஸ்டுடியோ", "Code": "கோட்",
    "Settings": "செட்டிங்ஸ்", "open": "ஓப்பன் ஓபன் ஒப்பன் ஒபன்", "close": "க்ளோஸ் குளோஸ் கிளோஸ்", "play": "ப்ளே பிளே", "search": "சர்ச் செர்ச்",
    "create": "கிரியேட் க்ரியேட்", "send": "செண்ட் சென்ட்", "message": "மெசேஜ்", "prompt": "ப்ராம்ப்ட் பிராம்ப்ட் ப்ராம்ட் பிராம்ட்", "wallpaper": "வால்பேப்பர்",
    "image": "இமேஜ்", "video": "வீடியோ", "song": "சாங் சாங்க சாங்கை சாங்கு", "browser": "ப்ரவுசர் பிரவுசர்", "tab": "டேப்", "file": "ஃபைல்", "folder": "ஃபோல்டர்",
    "download": "டவுன்லோட்", "install": "இன்ஸ்டால்", "update": "அப்டேட்", "desktop": "டெஸ்க்டாப்", "laptop": "லேப்டாப்", "screen": "ஸ்கிரீன்",
    "screenshot": "ஸ்கிரீன்ஷாட்", "brightness": "பிரைட்னஸ் ப்ரைட்னஸ் பிரைட்னெஸ் ப்ரைட்னெஸ்", "volume": "வால்யூம் வால்யும் வாலியூம்",
    "Bluetooth": "ப்ளூடூத் புளூடூத்", "WiFi": "வைஃபை வைபை", "dark": "டார்க்", "light": "லைட்", "mode": "மோட் மோடு", "off": "ஆஃப்", "on": "ஆன்",
    "weather": "வெதர்", "news": "நியூஸ்", "plan": "பிளான் ப்ளான்", "email": "ஈமெயில் இமெயில்", "code": "கோடிங்", "website": "வெப்சைட்", "web": "வெப்",
    "next": "நெக்ஸ்ட்", "birthday": "பர்த்டே", "project": "ப்ராஜெக்ட்", "performance": "பெர்ஃபார்மன்ஸ் பர்ஃபார்மன்ஸ்", "battery": "பேட்டரி பாட்டரி",
}
# An ending on such a word, and how it is written after an English word.
_ENDINGS = {"": "", "்": "", "ு": "", "ை": "-ஐ", "ஐ": "-ஐ", "்ஐ": "-ஐ", "்ல": "-ல", "ுல": "-ல", "ல": "-ல", "ில": "-ல", "ில்": "-ல", "்லே": "-ல",
            "ுக்கு": "-க்கு", "க்கு": "-க்கு", "்கு": "-க்கு", "்கிட்ட": "கிட்ட", "ோட": "-ஓட", "்ஸ்": "s"}
_TAMIL_WORD = re.compile(r"[\u0b80-\u0bff]+")
_LOANS = sorted(((unicodedata.normalize("NFC", form).removesuffix("்"), word) for word, forms in LOANS.items() for form in forms.split()),
                key=lambda pair: -len(pair[0]))

# Names whose sound the spelling does not tell, and the words that speech recognition writes for them.
SPOKEN = {"claude": "cloud claud clod clawed klaud glaud glad glat glatt clad clot claw clawd claude's", "chatgpt": "chat gpt,chat gbt,chat jpt,chat gpd,chart gpt,cart gpt,jackpt,chad gpt,சாட் ஜிபிடி,சார்ட் ஜிபிடி,சாட் ஜி பி டி",
          "vs code": "we ask code,vs court,vs quote,bs code,விஎஸ் கோட்,வி எஸ் கோட்", "github": "get hub,git up,get up,git hub", "gemini": "jaimini,gem and i,jemini",
          "chrome": "crom,krom,crome,grow,groom", "whatsapp": "what's up,whats up,watsapp,watts app,what's app,whats app", "notepad": "note pad,not pad,node pad",
          "teams": "teens,themes app,deems", "excel": "axel,excell,xl,x l", "copilot": "co pilot,co-pilot,go pilot", "perplexity": "perplexcity"}
_SPOKEN = {}
for _name, _forms in SPOKEN.items():
    for _form in _forms.split(",") if "," in _forms else _forms.split():
        _SPOKEN[_form.strip()] = _name
WRITTEN = {"claude": "Claude", "chatgpt": "ChatGPT", "vs code": "VS Code", "github": "GitHub", "gemini": "Gemini", "chrome": "Chrome", "whatsapp": "WhatsApp",
           "notepad": "Notepad", "teams": "Teams", "excel": "Excel", "copilot": "Copilot", "perplexity": "Perplexity"}

_LETTERS = {"a": "a", "b": "bi", "c": "si", "d": "di", "e": "i", "f": "ef", "g": "ji", "h": "ech", "i": "ai", "j": "je", "k": "ke", "l": "el", "m": "em", "n": "en",
            "o": "o", "p": "pi", "q": "kyu", "r": "ar", "s": "es", "t": "ti", "u": "yu", "v": "vi", "w": "dablyu", "x": "eks", "y": "vai", "z": "zed",
            "0": "ziro", "1": "van", "2": "tu", "3": "tri", "4": "por", "5": "paiv", "6": "siks", "7": "seven", "8": "et", "9": "nain"}
_CONSONANTS = dict(zip("கஙசஞடணதநனபமயரறலளழவஜஷஸஹஶ", "KNSNTNTNNPM RRLLLVSSS S"))
_ENGLISH = ((r"^chr", "kr"), (r"^kn", "n"), (r"^wr", "r"), (r"^gh", "k"), (r"tion\b", "san"), (r"tch|ch|sh|dge|j|z", "s"), (r"ph|f|b", "p"), (r"th|d", "t"),
            (r"ck|q", "k"), (r"x", "ks"), (r"c(?=[eiy])", "s"), (r"c|g(?!h)", "k"), (r"gh|h", ""), (r"(?<=[aeiou])w(?![aeiou])", ""), (r"w", "v"), (r"y", "i"))


def shape(words):
    """How words sound, roughly: one sign for letters that Tamil writes alike (k and g, t and d, p, b and f), "a" for any vowel.

    The first vowel after the first consonant is left out, since Tamil letters put one into Cl, Cr or Gl."""
    out = []
    for word in re.findall(r"[a-z]+|\d|[\u0b80-\u0bff]+", unicodedata.normalize("NFC", words.casefold().replace("'", ""))):
        if _TAMIL_WORD.fullmatch(word):
            sound = ""
            word = re.sub("வு(?=[\u0b95-\u0bb9])", "", word)  # as in க்ளவுட்
            for at, sign in enumerate(word):
                if sign in _CONSONANTS:
                    after = word[at + 1:at + 2]
                    sound += _CONSONANTS[sign].strip() + ("" if after == "்" else "a")
                elif "அ" <= sign <= "ஔ":
                    sound += "a"
        else:
            if len(word) == 1 or len(word) <= 4 and not re.search("[aeiouy]", word):
                word = " ".join(_LETTERS[letter] for letter in word)
            for form, sign in _ENGLISH:
                word = re.sub(form, sign, word)
            sound = re.sub(r"[aeiou]+", "a", re.sub(r"e$", "", word).upper().translate(str.maketrans("AEIOU", "aeiou"))).replace(" ", "")
        out.append(sound)
    sound = re.sub(r"([A-Z])\1+", r"\1", re.sub("a+", "a", "".join(out)).strip("a") if out else "")
    return sound[:1] + sound[1:].removeprefix("a")


def closest(said, names):
    """The one of ``names`` that sounds like ``said``, else None. Short names have to fit in every sound."""
    heard = shape(said)
    plain = heard.replace("a", "")
    if len(plain) < 3:
        return None
    best = []
    for name in names:
        bare = re.sub(r"\s*\(.*?\)|^(?:microsoft|google) ", "", name.casefold())
        sound = shape(bare)
        other = sound.replace("a", "")
        if sound == heard or len(plain) >= 5 and other == plain:
            fit = 1.0
        elif min(len(plain), len(other)) >= 6 and difflib.SequenceMatcher(None, plain, other, False).ratio() >= 0.87:
            fit = 0.5
        else:
            continue
        best.append((-fit, -difflib.SequenceMatcher(None, said.casefold(), bare, False).ratio(), len(name), name))
    return min(best)[3] if best else None


def sounds_like(said, names, least=0.72):
    """The one of these names that is nearest in sound, else None. It is for a question back, never for an action by itself."""
    heard = shape(said).replace("a", "")
    if len(heard) < 2:
        return None
    best = []
    for name in names:
        plain = re.sub(r"\s*\(.*?\)", "", name)
        sound = shape(plain).replace("a", "")
        fit = difflib.SequenceMatcher(None, heard, sound, False).ratio()
        if fit >= least:
            best.append((-round(fit, 2), -difflib.SequenceMatcher(None, said.casefold(), plain.casefold(), False).ratio(), len(name), name))
    return min(best)[3] if best else None


def _word(match):
    word = match[0]
    for stem, meant in _LOANS:
        if word.startswith(stem) and (ending := _ENDINGS.get(word[len(stem):])) is not None:
            return meant + ending
    return word


# Where a sentence has the name of an app: before "open பண்ணு" and its kind, or after "open", "ask" and "close".
_BEFORE = re.compile(r"(?P<name>(?:[\w\u0b80-\u0bff'’.-]+ ){0,3}?[\w\u0b80-\u0bff'’.-]+?)(?P<rest>(?:-?ஐ|-?ல)? (?:app |ஆப் )?(?:open|close|launch) (?:பண்|pann|செய்|ஆக)|-?(?:கிட்ட|kitta)\b)", re.I)
_AFTER = re.compile(r"\b(?P<verb>open|launch|start|close|ask|tell|switch to) (?:the |my )?(?P<name>[\w\u0b80-\u0bff'’.-]+(?: [\w\u0b80-\u0bff'’.-]+){0,3}?)(?=$|[.,?!]| (?:app|and|to|for|then|about)\b)", re.I)


def _name(said, apps):
    key = said.casefold().strip(" .")
    if key in WRITTEN or key in apps:
        return None  # right as it is
    if key in _SPOKEN:
        return WRITTEN[_SPOKEN[key]]
    found = closest(key, [*WRITTEN, *apps])
    return WRITTEN.get(found) or apps.get(found) if found else None


def tidy(text, apps=None, known=frozenset()):
    """The sentence with the words that were meant. ``apps`` maps lower-case app names to their spelling; ``known`` words stay."""
    apps = apps or {}
    text = _TAMIL_WORD.sub(_word, unicodedata.normalize("NFC", text))
    text = re.sub(r"(?<=\w)-(?=open\b)", " ", text, flags=re.I)  # Chrome-Open
    text = re.sub(r"\b(?:chat|cart|chart|சாட்|சார்ட்) ?(?:gpt|ஜிபிடி|ஜிபிட்டி|ஜி பி டி)(?=\b|[^\w])", "ChatGPT", text, flags=re.I)

    def before(match):
        words = match["name"].split()
        # The longest name that ends right before the verb: "Visual Studio கோட்டு open பண்ணு".
        for start in range(len(words)):
            said = " ".join(words[start:])
            if said.casefold() in known:
                break
            if name := _name(said, apps):
                return " ".join([*words[:start], name]) + match["rest"]
        return match[0]

    def after(match):
        said = match["name"]
        name = None if said.casefold() in known else _name(said, apps)
        return match[0][:match.start("name") - match.start()] + name if name else match[0]
    return _AFTER.sub(after, _BEFORE.sub(before, text))
