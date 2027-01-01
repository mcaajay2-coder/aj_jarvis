"""One fast model call that turns a request into an answer and a short list of known Windows skills."""

import json

from jarvis import providers
from jarvis.skills import SKILLS

# The second model has its own free quota, so it also takes over when the first is busy or used up.
MODELS = ("openai/gpt-oss-120b", "openai/gpt-oss-20b")
MOST_STEPS = 6
SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["reply", "spoken", "steps"],
    "properties": {
        "reply": {"type": "string"},
        "spoken": {"type": "string"},
        "steps": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["do", "target", "value"],
            "properties": {"do": {"type": "string", "enum": list(SKILLS)}, "target": {"type": "string"}, "value": {"type": "string"}},
        }},
    },
}
SYSTEM = (
    "You are Jarvis, Ajay's voice and chat agent on Windows 11. You talk like a sharp, friendly colleague and you act on the PC "
    "with the skills below. Requests come in English, Tamil or Tanglish, often from speech recognition, so read past misheard words.\n"
    "Return JSON: reply, spoken, steps.\n"
    "- Request to do something: list the steps in order, using the fewest that finish the job. reply says in one short sentence what "
    "you are about to do, never that it is done.\n"
    "- Question or discussion: steps is empty and reply is the answer, in the user's language. Discuss, suggest, ask back when useful.\n"
    "- If a needed detail is missing, such as who gets a message, ask for it and leave steps empty.\n"
    "- spoken is reply in plain English for a text-to-speech voice, at most two sentences.\n"
    "- Never use a step the user did not ask for. Never invent a name, message or address.\n"
    "- Songs and videos: play_youtube opens the browser itself, so do not add open_app or open_site before it. Keep song titles in "
    "the user's words. Dark or light mode: theme, not settings.\n"
    "- Tabs: close_tabs or switch_tab. 'Close the tab' is current, 'close the tabs' is all, 'close the song' is its title or youtube.\n"
    "- You cannot delete files, buy things, enter passwords, or shut down the PC. Say so.\n"
    "Skills:\n" + "\n".join(f"{name}({about})" for name, about in SKILLS.items())
)


def parse(answer):
    """The checked plan in a model's answer, or None when it is not one."""
    try:
        plan = json.loads(answer[answer.index("{"):answer.rindex("}") + 1])
        reply, spoken, steps = plan["reply"], plan.get("spoken") or "", plan["steps"]
        if not isinstance(reply, str) or not isinstance(spoken, str) or not isinstance(steps, list) or len(steps) > MOST_STEPS:
            return None
        checked = []
        for step in steps:
            do, target, value = step["do"], step.get("target") or "", step.get("value") or ""
            if do not in SKILLS or not isinstance(target, str) or not isinstance(value, str) or len(target) > 800 or len(value) > 8000:
                return None
            checked.append({"do": do, "target": target, "value": value})
    except (AttributeError, KeyError, TypeError, ValueError):
        return None
    if not reply.strip() and not checked:
        return None
    return {"reply": reply.strip(), "spoken": spoken.strip() or reply.strip(), "steps": checked}


def _ask(model, url, key, messages, strict):
    body = {"model": model, "messages": messages, "temperature": 0.2, "max_completion_tokens": 1500, "reasoning_effort": "low",
            "response_format": {"type": "json_schema", "json_schema": {"name": "plan", "strict": True, "schema": SCHEMA}}
            if strict else {"type": "json_object"}}
    result = providers.request("groq", url, key, "/chat/completions", body, timeout=9)
    try:
        return parse(result["choices"][0]["message"]["content"] or "")
    except (KeyError, IndexError, TypeError):
        return None


def plan(text, turns, model, url, key):
    """The (plan, model) for this request. (None, "") when no model gave a usable one; raises when Groq refuses the key."""
    messages = [{"role": "system", "content": SYSTEM}, *turns, {"role": "user", "content": text}]
    for name in dict.fromkeys((model, *MODELS)):
        for strict in (True, False):
            try:
                if found := _ask(name, url, key, messages, strict):
                    return found, name
                break
            except providers.Unavailable:
                break  # busy, over quota or slow: the next model
            except ValueError as error:
                if "HTTP 400" not in str(error):
                    raise
                # The model's text did not fit the schema, or it takes none: once more with plain JSON.
    return None, ""
