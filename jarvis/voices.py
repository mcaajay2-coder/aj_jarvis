"""The voices installed in Windows. The modern ones, Tamil among them, are in a list of their own that SAPI does not read by itself."""

import re

LISTS = (r"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech_OneCore\Voices", r"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech\Voices")
TAMIL = {"449", "849"}  # India and Sri Lanka
_SCRIPT = re.compile(r"[\u0b80-\u0bff]")


def has_tamil(text):
    return bool(_SCRIPT.search(text or ""))


def tamil():
    """The token of an installed Tamil voice, or None. The caller has started COM."""
    import pythoncom
    from win32com.client import Dispatch
    for place in LISTS:
        try:
            category = Dispatch("SAPI.SpObjectTokenCategory")
            category.SetId(place, False)
            tokens = category.EnumerateTokens()
            for index in range(tokens.Count):
                token = tokens.Item(index)
                if set(token.GetAttribute("Language").casefold().split(";")) & TAMIL:
                    return token
        except (pythoncom.com_error, AttributeError):
            continue
    return None
