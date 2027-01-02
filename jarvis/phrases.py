"""Requests that need no model: short English, Tamil and Tanglish commands, understood word by word.

Every word of a request has to be known here. One word more, and the request goes to the planner, so a longer or unclear
sentence is never cut down to a command. A model call costs a second and one of a hundred free calls a day.
"""

import re
import unicodedata

# Each kind of word with the forms it takes. A Tamil form also fits with an ending on it: வால்யூம் fits வால்யூமை.
WORDS = {
    "brightness": "brightness bright பிரைட்ன ப்ரைட்ன பிரைட்னெ ப்ரைட்னெ பிரகாச வெளிச்ச velicham velichatha",
    "volume": "volume sound audio வால்யூ வால்யு வாலியூ சவுண்ட சவுன்ட சத்த ஒலிய ஒலி satham sathatha",
    "up": "increase raise up higher more louder brighter adhigam athigam adhigama athigama adhigapaduthu kootu yethu ethu jaasthi jasthi அதிக கூட்ட ஏத்த ஏற்ற ஜாஸ்தி உயர்த்த",
    "down": "decrease reduce lower down less dim dimmer quieter kurai korai kura kammi kammiya குறை குற கொற கொறை கம்மி இறக்க",
    "most": "full max maximum highest muzhusa muzhu முழு ஃபுல் புல் மேக்சிமம்",
    "least": "min minimum lowest zero மினிமம்",
    "off": "off disable ஆஃப் ஆப் ஆஃப்",
    "on": "on enable ஆன்",
    "half": "half paadhi பாதி",
    "mute": "mute silent silence மியூட் ம்யூட் mutepannu",
    "unmute": "unmute அன்மியூட்",
    "dark": "dark night black டார்க் இருட்ட",
    "light": "light white day லைட் லைட்ட",
    "mode": "mode theme மோட் மோடு மோட தீம்",
    "pause": "pause பாஸ்",
    "resume": "resume continue ரெஸ்யூம்",
    "next": "next skip நெக்ஸ்ட் அடுத்த adutha",
    "previous": "previous back last முந்தின முந்தைய",
    "song": "song track music video paattu pattu பாட்ட பாடல பாட்டு வீடியோ சாங்",
    "stop": "stop niruthu நிறுத்த ஸ்டாப்",
    "battery": "battery charge பேட்டரி பாட்டரி சார்ஜ்",
    "memory": "ram memory ரேம் மெமரி",
    "disk": "disk storage drive space டிஸ்க் ஸ்டோரேஜ் ஸ்பேஸ்",
    "cpu": "cpu processor சிபியு",
    "performance": "performance health speed slow பெர்ஃபார்மன்ஸ் பர்ஃபார்மன்ஸ் வேக ஸ்லோ",
    "analyze": "analyze analyse analyzer diagnose scan",
    "uptime": "uptime",
    "time": "time clock டைம் மணி நேர neram",
    "date": "date day தேதி தேதிய கிழமை",
    "wifi": "wifi wi-fi வைஃபை வைபை வைஃபைய",
    "bluetooth": "bluetooth ப்ளூடூத் புளூடூத் ப்ளூடூத்த",
    "lock": "lock லாக்",
    "screenshot": "screenshot snip ஸ்கிரீன்ஷாட்",
    "screen": "screen display ஸ்கிரீன் திரை",
    "desktop": "desktop டெஸ்க்டாப்",
    "minimize": "minimize minimise மினிமைஸ்",
    "maximize": "maximize maximise மேக்சிமைஸ்",
    "close": "close குளோஸ் க்ளோஸ் மூட moodu",
    "tab": "tab டேப் டேப்",
    "tabs": "tabs டேப்ஸ் டேப்களை",
    "all": "all every எல்லா ellam ella",
    "window": "window விண்டோ",
    "news": "news headlines செய்தி seithi நியூஸ்",
    "jarvis_self": "yourself",
}
# Words that carry no meaning of their own in a short command.
FILLER = set("""a an the my our this your to at in of for it its is are was me please kindly now just current currently latest today todays today's
    take what what's whats how much many check show tell say give get set make turn put switch change do does did can could would you will i want need see and
    percent percentage % level levels status usage use used using left remaining system systems pc computer laptop windows device
    run being top little bit edu எடு சிஸ்டத்தை சிஸ்டத்த கம்ப்யூட்டரை லேப்டாப்பை
    pannu pannunga pannu pa da sollu sollunga podu podunga vai vainga la ah ku oda enna evlo evvalavu eppadi irukku iruku kaattu paaru konjam
    பண்ணு பண்ணுங்க பண்ணுங்கள் பண்ணவும் செய் செய்யவும் செய்ங்க சொல்லு சொல்லுங்க சொல்லுங்கள் போடு போடுங்க வை வைங்க வைக்கவும் மாத்து மாத்துங்க மாற்று மாற்றவும் ஆக்கு ஆக்குங்க
    கொஞ்சம் என்ன எவ்வளவு எவ்ளோ எப்படி இருக்கு இருக்கிறது இருக்குது இன்றைய இன்னைக்கு இன்று இப்போ இப்ப இப்போது காட்டு காமி என் என்னோட நம்ம இந்த லேப்டாப் கம்ப்யூட்டர் சிஸ்டம் பிசி
    அளவு சதவீதம் ஒரு தயவுசெய்து ப்ளீஸ் மெயின் முக்கிய""".split())
_TAMIL = re.compile(r"[\u0b80-\u0bff]")
_EXACT, _STEMS = {}, []
for _kind, _forms in WORDS.items():
    for _form in unicodedata.normalize("NFC", _forms).split():
        if _TAMIL.search(_form):
            # The last sign changes with an ending, as in மோட் and மோடை, so a stem is kept without its pulli.
            _STEMS.append((_form.removesuffix("்"), _kind))
        else:
            _EXACT.setdefault(_form, _kind)
_STEMS.sort(key=lambda stem: -len(stem[0]))
_FILLER = {unicodedata.normalize("NFC", word) for word in FILLER}
_LONGEST_ENDING = 7
_LATIN_ENDING = re.compile(r"(?<=[a-z])-?(?:ஐ|ய|ல|க்கு|ah|ai|la)$")  # brightness-ஐ
# One word that names both the thing and the change.
SHORT = ((r"\b(?:p|b|f)r?ightness\b", "brightness"), (r"\bscreen shot\b", "screenshot"), (r"\bbrighten\b|\bbrighter\b", "brightness up"), (r"\blouder\b", "volume up"), (r"\bquieter\b", "volume down"),
         (r"\bdim(?:mer)?\b(?! the brightness)", "brightness down"), (r"\ball the way up\b", "full"), (r"\ball the way down\b", "min"),
         (r"\b(?:on|in) (?:my|our|this|the) (?:system|pc|computer|laptop)\b", ""), (r"\bfree (?=(?:disk|storage|space))", ""), (r"^go (?:back )?to\b", ""),
         (r"\bplay (?=(?:the )?(?:next|previous|last)\b)", ""))
# "வால்யூம் கம்மியா இருக்கு" complains that it is low. Taken for a command, it would do the opposite.
_STATES = re.compile(r"\b(?:is|are|was|irukk?u|iruk+uthu)\b|இருக்கு|இருக்கிறது", re.I)


def _kind_of(word):
    if word in _EXACT:
        return _EXACT[word]
    for stem, kind in _STEMS:
        if word.startswith(stem) and len(word) - len(stem) <= _LONGEST_ENDING:
            return kind
    return None


def _read(text):
    """(kinds, numbers, sign) of the request, or None when it has a word that is not known."""
    text = unicodedata.normalize("NFC", text.casefold()).replace("wi-fi", "wifi").replace("wi fi", "wifi")
    for form, meant in SHORT:
        text = re.sub(form, meant, text)
    words = re.findall(r"[^\s,.?!;:\"“”()]+", re.sub(r"(\d)\s*%", r"\1 ", text))
    kinds, numbers, by = [], [], False
    for word in words:
        if number := re.fullmatch(r"(\d{1,3})(?:க்கு|ku|-க்கு)?", word):
            numbers.append(int(number[1]))
        elif word == "by":
            by = True
        elif word in _FILLER:
            continue
        elif kind := _kind_of(_LATIN_ENDING.sub("", word)):
            kinds.append(kind)
        else:
            return None
    return kinds, numbers, by


def _step(do, target="", value=""):
    return {"do": do, "target": target, "value": value}


def _level(kind, kinds, numbers, by):
    rest = set(kinds) - {kind, "screen"}
    if kind == "volume" and rest == {"mute"} or rest == {"off"} and kind == "volume":
        return "mute"
    if kind == "volume" and rest in ({"unmute"}, {"on"}):
        return "unmute"
    if numbers:
        if len(numbers) != 1 or rest - {"up", "down"} or (by and len(rest) != 1):
            return None
        return ("+" if rest == {"up"} else "-") + str(numbers[0]) if by else str(numbers[0])
    # "Reduce the brightness to off", "volume full-a vai"
    for names, level in (({"least", "off"}, "0"), ({"most"}, "100"), ({"half"}, "50"), ({"up"}, "up"), ({"down"}, "down")):
        if rest & names:
            return level if not rest - names - {"up", "down"} or rest <= {"down", "off", "least"} else None
    return "" if not rest else None


READINGS = {"battery": "battery", "memory": "memory", "disk": "disk space", "cpu": "performance", "performance": "performance",
            "uptime": "uptime", "time": "time", "date": "time"}


def _one(text):
    if (song := _SONG.fullmatch(text)) and len(song["title"]) <= 80 and not _NO_TITLE.search(song["title"]) and not (_read(song["title"]) and not song["song"]):
        return _step("play_youtube", song["title"] + (" song" if song["song"] else ""))
    read = _read(text)
    if not read:
        return None
    kinds, numbers, by = read
    have = set(kinds)
    # "Is the WiFi on" asks. Only readings answer a question.
    if re.match(r"(?:is|are|was|were|why|does|did|has)\b", text, re.I) and not have <= set(READINGS):
        return None
    if not have:
        return None
    for kind in ("brightness", "volume"):
        if kind in have:
            level = _level(kind, kinds, numbers, by)
            if level and _STATES.search(text):
                return None
            return None if level is None else _step(kind, level)
    if have == {"mute"} or have == {"unmute"}:
        return _step("volume", kinds[0])
    if numbers:
        return None
    if "mode" in have and have - {"on", "screen"} in ({"dark", "mode"}, {"light", "mode"}):
        return _step("theme", "dark" if "dark" in have else "light")
    if have in ({"dark", "mode", "off"}, {"light", "mode", "off"}):
        return _step("theme", "light" if "dark" in have else "dark")
    for radio in ("wifi", "bluetooth"):
        if radio in have and have - {radio} in ({"on"}, {"off"}):
            return _step("radio", f"{radio} {'on' if 'on' in have else 'off'}")
    if have == {"pause"} or have in ({"pause", "song"}, {"stop", "song"}, {"resume", "song"}, {"resume"}):
        return _step("media", "play_pause")
    if have in ({"next", "song"}, {"previous", "song"}):
        return _step("media", "next" if "next" in have else "previous")
    if have in ({"lock"}, {"lock", "screen"}):
        return _step("lock_screen")
    if have == {"screenshot"}:
        return _step("screenshot")
    if have in ({"desktop"}, {"minimize", "all"}, {"minimize", "all", "window"}) and ("minimize" in have or re.search(r"\bshow\b|காட்டு|kaattu", text, re.I)):
        return _step("window", "show_desktop")
    if have in ({"minimize"}, {"minimize", "window"}, {"maximize"}, {"maximize", "window"}):
        return _step("window", "minimize" if "minimize" in have else "maximize")
    if have in ({"close", "tab"}, {"close", "tabs"}, {"close", "tabs", "all"}, {"close", "tab", "all"}):
        return _step("close_tabs", "current" if have == {"close", "tab"} else "all")
    if have == {"news"}:
        return _step("look_up", "latest news")
    if have - {"analyze"} <= set(READINGS) and have:
        asked = [READINGS[kind] for kind in dict.fromkeys(kinds) if kind in READINGS]
        if "performance" in asked or "analyze" in have:
            return _step("system_info", "performance")
        return _step("system_info", asked[0]) if len(set(asked)) == 1 else None
    return None


_INSTALLED = re.compile(
    r"(?:is|are) (?:that |the |there )?(?P<a>.+?)(?: app| software| application| program)? (?:installed|available)(?: or not)?(?: (?:in|on) (?:my|our|this|the|your) (?:system|pc|computer|laptop))?"
    r"|(?:do (?:i|we) have|check if|check whether) (?P<b>.+?)(?: is)? installed(?: (?:in|on) (?:my|our|this|the) (?:system|pc|computer|laptop))?"
    r"|(?P<c>.+?) (?:install|இன்ஸ்டால்) (?:aagi|aagi ?iruk+a|agiruka|pannirukka|ஆகி ?இருக்கா|ஆயிருக்கா|ஆகியிருக்கா|பண்ணியிருக்கா|பண்ணிருக்கா)", re.I)
_SLOW = re.compile(
    r"why (?:is|are) (?:my|our|this|the) (?:system|pc|computer|laptop) (?:so |very |running )*slow(?: today| now)?"
    r"|(?:my|our|this|the) (?:system|pc|computer|laptop) is (?:so |very |too |really |running )*slow(?: today| now)?"
    r"|(?:what(?:'s| is)|which (?:app|program)s? (?:is|are)) (?:slowing down|making) (?:my|our|this|the) (?:system|pc|computer|laptop)(?: (?:so )?slow| down)?"
    r"|which (?:app|program)s? (?:is|are) using (?:the )?most (?:memory|ram|cpu|processor)"
    r"|(?:(?:en|என்) )?(?:system|pc|computer|laptop|சிஸ்டம்|கம்ப்யூட்டர்|லேப்டாப்) (?:en|yen|ஏன்) (?:(?:ivlo|ivvalavu|இவ்வளவு|இவ்ளோ) )?(?:slow|slow ah|slowa|hang|ஸ்லோவா|ஸ்லோ|மெதுவா|ஹேங்) "
    r"(?:irukk?u|aaguthu|aagudhu|இருக்கு|ஆகுது|ஆகுறது)", re.I)
# "YouTube-ல பேசாமலே song play பண்ணு", also with "YouTube open பண்ணி" in front. A model takes such a title for a word of the sentence and asks which song.
_SONG = re.compile(
    r"(?:youtube|யூடியூப்)(?:[- ]?(?:ல|ல்|இல்|ஐ|la|le|il))?(?: (?:open|ஓப்பன்|ஓபன்) (?:பண்ணி(?:ட்டு)?|panni(?:ttu)?|செய்து))?,? (?P<title>.+?)(?:-?ஐ)?(?P<song> (?:song|paattu|pattu|பாட்டு|பாட்டை|பாடல்|சாங்க?)(?:-ஐ)?(?: ah)?)? "
    r"(?:(?:play|ப்ளே|பிளே) (?:pannu|pannunga|செய்|பண்ணு|பண்ணுங்க)|podu|podunga|போடு|போடுங்க|போடச் சொன்ன\S*|போட சொன்ன\S*|play)", re.I)
_NO_TITLE = re.compile(r"(?:^|\s)(?:a|an|the|some|any|one|next|previous|good|new|nalla|oru|adutha|ஒரு|நல்ல|அடுத்த|ஏதாவது|ஒன்னு|வேற|புது)(?:\s|$)", re.I)
_JARVIS = re.compile(
    r"(?:how are you (?:performing|doing today)|(?:show |check |tell me )?(?:your|jarvis(?:'s)?) (?:performance|status|speed|report)|"
    r"jarvis (?:performance|report|status) ?(?:sollu|kaattu|காட்டு|சொல்லு)?|how is jarvis performing)", re.I)
# What a question to the web cannot hold: a word that points back into the chat, or a request to act.
_POINTS_BACK = re.compile(r"\b(?:it|its|that|those|these|they|them|he|she|his|her|him|there|this|same|above|open|play|close|send|launch|start|search|google|youtube|write|create|explain|install)\b", re.I)
_PUBLIC = re.compile(
    r"\b(?:news|headlines|weather|forecast|temperature|(?:gold|silver|petrol|diesel|share|stock) (?:rate|price)|cricket score|live score|"
    r"who (?:is|won)|when (?:is|does|do|will)|release date|schedule)\b", re.I)


def understand(text, timely=None):
    """The steps of a request that is plain enough, else None. ``timely`` says whether a question is one for the web."""
    text = " ".join(text.split()).strip(" .?!।")
    text = re.sub(r"^(?:(?:hey|ok|okay|hello|ஹே|ஏ) )?(?:aj )?(?:jarvis|ஜார்விஸ்)[ ,.!]+", "", text, flags=re.I)
    if not text or len(text) > 200:
        return None
    if _SLOW.fullmatch(text):
        return [_step("system_info", "performance")]
    if _JARVIS.fullmatch(text):
        return [_step("system_info", "jarvis")]
    if found := _INSTALLED.fullmatch(text):
        name = next(part for part in found.groups() if part).strip(" ,")
        if len(name) <= 60 and not re.fullmatch(r"(?:that|it|this|everything|anything|what|which).*", name, re.I):
            return [_step("installed", name)]
    if step := _one(text):
        return [step]
    # "Dark mode podu and volume 30": each part has to be plain by itself.
    parts = [part for part in re.split(r"\s*(?:,|\band then\b|\band\b|\bthen\b|அப்புறம்|மற்றும்|(?<=\s)(?:போட்டுட்டு|பண்ணிட்டு|பண்ணிவிட்டு|வச்சுட்டு|ஆக்கிட்டு|pottutu|pottuttu|pannittu|pannitu|vachuttu)(?=\s))\s*", text, flags=re.I) if part]
    if 2 <= len(parts) <= 4 and all(steps := [_one(part) for part in parts]):
        return steps
    if (timely and len(text.split()) >= 2 and not _TAMIL.search(text) and _PUBLIC.search(text) and timely(text)
            and not _POINTS_BACK.search(text)):
        return [_step("look_up", text)]
    return None
