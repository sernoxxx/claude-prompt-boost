#!/usr/bin/env python3
"""UserPromptSubmit hook: sharpens the user's request. Nothing else.

The hook only ever shapes how the request is read. It says nothing about tone,
format, length, verbosity or how to work - answers come out exactly as they
would have without it.

What happens when you hit enter with `/boost <prompt>` (or `/boost-mini
<prompt>`, which forces the grammar-only mode for that one prompt):

    your prompt  ->  rewritten by a second model  ->  the original is blocked,
    and the rewrite lands in your input box in the same session

Nothing is sent until you press enter yourself, so you always see and can edit
the request the model will actually get.

With `auto` on, every plain prompt is rewritten the same way and the rewrite is
passed to the model alongside your original - no /boost needed, nothing blocked.
With `translate` set (e.g. "en"), rewrites come out in that language, and
prompts too short to rewrite still get a translation passed along.

Settings live in ~/.claude/boost.json and are only ever changed by the `/boost`
picker - one way to set this up, not three.

Self-check: python3 prompt_boost.py --selftest
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.request

CONFIG = os.path.expanduser("~/.claude/boost.json")
CREDS = os.path.expanduser("~/.claude/.credentials.json")
CHILD = os.path.expanduser("~/.claude/boost-child")
SELF = os.path.abspath(__file__)
POWERSHELL = "/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe"
DEFAULTS = {
    "level": "full",
    "mode": "english",
    "style": "",
    "model": "claude-haiku-5-5",
    "effort": "high",
    "timeout": 25,
    "max_tokens": 600,
    "auto": "off",
    "translate": "",
    "translate_model": "claude-haiku-5-5",
    "terms": "",
}

LANGUAGES = {"en": "English", "de": "German"}

# Cheap check for "not English": umlauts or a common German function word.
GERMAN = re.compile(
    r"[äöüß]|\b(ich|du|und|oder|der|die|das|den|dem|ist|nicht|mit|auf|f[uü]r|"
    r"ein|eine|einen|mach|mache|bitte|wie|was|wo|warum|kannst|soll|immer|"
    r"jetzt|noch|auch|aber|wenn|dass|mein|meine|dir|mir|hier|schon)\b",
    re.I,
)

# Acknowledgements, corrections and other non-briefs: nothing to rewrite.
CHATTER = re.compile(
    r"^\s*(ok(ay)?|ja|yes|no|nope|nein|yep|sure|weiter|go|continue|thx|thanks|"
    r"danke|stop|wait|warte|hm+|nice|perfect|passt)\b",
    re.I,
)

MODES = {
    "english": "Rewrite it as the same request in clear, natural, modern"
    " professional English, whatever language it was typed in: only fix grammar"
    " and word order, turn dictation and filler into clean sentences, keep every"
    " point, question and constraint, add none. The input is often dictated, so"
    " speech recognition leaves wrong words behind: when a sentence still contains"
    " a word that looks wrong or makes no sense after any term fixes below, do not"
    " guess and do not fix that one word - copy that whole sentence unchanged in"
    " the user's original language and translate only the rest. Keep its form - a question stays"
    " a question, a short reply stays short and means only what it says ('ja' ->"
    " 'Yes.', 'weiter' -> 'Continue.', never the task it agrees to). Resolve words like 'this', 'it' or"
    " 'the bug' from the context only when the context makes the meaning"
    " unambiguous; otherwise keep them as vague as the user wrote them.",
    "rewrite": "Rewrite it as a precise request: name the target (file, area,"
    " component) and the artifact that should exist afterwards.",
    "brief": "Rewrite it as a brief with the lines Goal / Done / Assume / Not:"
    " what to do, the check that proves it, the gap you filled, the adjacent"
    " scope left out. Drop any line you have nothing to put in.",
    "context": "Rewrite it with what it leaves implicit spelled out: which"
    " file or area it points at, and what would count as done.",
    "mini": "Rewrite it only for grammar and sentence structure: fix mistakes,"
    " straighten word order, split run-on sentences, drop filler. Keep every"
    " word that carries meaning, add nothing, fill no gaps.",
}

LEVELS = {
    "lite": "Keep it to one sentence. Change as little as possible.",
    "full": "Make every gap you fill explicit as an assumption.",
    "ultra": "Make every gap you fill explicit as an assumption, and add the"
    " single biggest risk in the request.",
}

RULES = (
    "You rewrite prompts. The user's message is a request they are about to"
    " send to a coding agent, and your output replaces it verbatim.\n"
    "Output the rewritten request and nothing else: no preamble, no"
    " commentary, no quotes around it, no explanation of what you changed.\n"
    "Keep the user's intent and scope. Do not answer the request,"
    " do not solve it, and do not add instructions about how the answer should"
    " be written, formatted or toned - you are improving the question, not"
    " shaping the reply.\n"
    "Keep the rewrite compact: under 100 words unless the original is longer.\n"
    "Never ask anything of your own and never address the user - you are not"
    " talking to them, you are producing the text they will send.\n"
    "Never invent facts: no file names, targets, requirements, steps or"
    " assumptions that neither the request nor the context states.\n"
    "The input may start with a <context> block - recent turns of the"
    " conversation - followed by the request in <request> tags. Use the context only to understand what the request refers to. Never"
    " take tasks, details or wording from it into the rewrite unless the request"
    " points at them, and never output the context or any tags."
)


# /boost-mini forces the grammar-only mode for one prompt, settings untouched.
PREFIXES = (("/boost-mini ", "mini"), ("/boost ", None))


def strip_prefix(prompt: str):
    """The request behind the /boost prefix and the mode it forces, or None."""
    p = prompt.strip()
    for prefix, mode in PREFIXES:
        if p.startswith(prefix):
            return p[len(prefix):], mode
    return None


def skip(prompt: str) -> bool:
    """True when the prompt is not a /boost work request worth rewriting."""
    hit = strip_prefix(prompt)
    if hit is None:
        return True
    actual = hit[0]
    if len(actual.split()) < 3:
        return True
    if actual.rstrip().endswith("?"):
        return True
    return len(actual.split()) <= 5 and bool(CHATTER.match(actual))


def config() -> dict:
    """Settings from ~/.claude/boost.json, falling back to DEFAULTS."""
    cfg = dict(DEFAULTS)
    try:
        with open(CONFIG) as f:
            loaded = json.load(f)
        if isinstance(loaded, dict):
            cfg.update(loaded)
    except Exception:                # missing or broken file: run on defaults
        pass
    if cfg["mode"] not in MODES:
        cfg["mode"] = DEFAULTS["mode"]
    if cfg["level"] not in LEVELS and cfg["level"] != "off":
        cfg["level"] = DEFAULTS["level"]
    if cfg["translate"] not in LANGUAGES:
        cfg["translate"] = ""
    if cfg["model"] == "self":       # dropped: leaves nothing to hand back
        cfg["model"] = DEFAULTS["model"]
    return cfg


def save(**fields) -> dict:
    cfg = config()
    cfg.update(fields)
    with open(CONFIG, "w") as f:
        json.dump(cfg, f, indent=2)
    return cfg


def child_env() -> dict:
    """A config dir of its own for the rewriter: your login, none of your hooks.

    Pointing CLAUDE_CONFIG_DIR at an empty dir keeps the session hooks from
    firing in the child (they would block on a permission prompt and take 40s).
    The credentials symlink is what keeps this on your subscription instead of
    wanting an API key.
    """
    os.makedirs(CHILD, mode=0o700, exist_ok=True)
    link = os.path.join(CHILD, ".credentials.json")
    if not os.path.islink(link):     # the CLI rewrites it as a stale copy
        if os.path.lexists(link):
            os.remove(link)
        os.symlink(CREDS, link)
    settings = os.path.join(CHILD, "settings.json")
    if not os.path.exists(settings):
        with open(settings, "w") as f:
            f.write("{}")
    return {**os.environ, "CLAUDE_CONFIG_DIR": CHILD, "BOOST_CHILD": "1"}


def cli_rewrite(prompt: str, cfg: dict, system=None, model=None):
    """Rewrite through the Claude CLI - your subscription, no API key."""
    try:
        out = subprocess.run(
            ["claude", "-p", "--model", model or cfg["model"],
             "--effort", cfg["effort"], "--tools", "",   # no tools: one turn, not a search
             "--system-prompt", system or system_prompt(cfg),
             "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}'],
            input=prompt,
            capture_output=True, text=True, timeout=cfg["timeout"],
            env=child_env(), cwd=CHILD,
        )
        text = out.stdout.strip()
        if out.returncode or text.startswith(("Failed to authenticate", "API Error")):
            return None              # an error message is not a rewrite
        return text or None
    except Exception:
        return None


# --- a little context, not the whole conversation --------------------------
# The rewriter sees the last few user prompts and the end of the last reply,
# capped at a few hundred tokens - enough to know what "this" or "the bug" means.
CONTEXT_PROMPTS = 3
PROMPT_CHARS = 300
REPLY_CHARS = 1500
TAIL_BYTES = 1_000_000               # only the end of the transcript is read


def recent_context(path, prompt: str, cwd="") -> str:
    """A capped digest of the latest turns from the transcript, or ""."""
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - TAIL_BYTES))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except Exception:
        return ""
    prompts, reply, before = [], [], []
    for line in lines:
        try:
            row = json.loads(line)
        except Exception:
            continue                 # the cut first line, or a broken one
        content = (row.get("message") or {}).get("content")
        if row.get("type") == "user" and not row.get("isMeta") and isinstance(content, str):
            text = content.strip()
            if text and not text.startswith("<"):
                prompts.append(text)
                reply, before = [], reply
        elif row.get("type") == "assistant" and isinstance(content, list):
            reply += [b["text"] for b in content if b.get("type") == "text" and b.get("text")]
    if prompts and prompts[-1] == prompt.strip():   # the current prompt is already logged
        prompts.pop()
        reply = reply or before
    parts = []
    if cwd:
        parts.append(f"Working directory: {cwd}")
    if prompts:
        parts.append("Earlier user messages, oldest first:\n" + "\n".join(
            "- " + " ".join(p.split())[:PROMPT_CHARS] for p in prompts[-CONTEXT_PROMPTS:]))
    if reply:
        text = "\n".join(reply).strip()
        parts.append("End of the assistant's last reply:\n" + text[-REPLY_CHARS:])
    if len(parts) <= 1:              # a bare directory says nothing
        return ""
    return "<context>\n" + "\n\n".join(parts) + "\n</context>"


def sharpen(prompt: str, cfg: dict, hook=None):
    """The rewrite of one prompt, with a little context, or None."""
    hook = hook or {}
    ctx = recent_context(hook.get("transcript_path"), prompt, hook.get("cwd", ""))
    text = f"{ctx}\n\n<request>\n{prompt}\n</request>" if ctx else prompt
    out = (rewrite if os.environ.get("ANTHROPIC_API_KEY") else cli_rewrite)(text, cfg)
    if not out:
        return None
    out = re.sub(r"</?request>", "", out).strip()
    return out or None


def terms(cfg: dict) -> str:
    """Your own spellings from boost.json - names dictation keeps getting wrong."""
    t = (cfg.get("terms") or "").strip()
    return f"Spell these names exactly like this, also when they arrive misheard or phonetically spelled: {t}" if t else ""


def system_prompt(cfg: dict) -> str:
    level = "" if cfg["mode"] in ("mini", "english") else LEVELS[cfg["level"]]
    lang = "en" if cfg["mode"] == "english" else cfg.get("translate")
    lang = LANGUAGES.get(lang)
    lang = (f"Write the rewrite in {lang}, whatever language the request and the"
            " context are in."
            if lang else "Keep the user's language.")
    return "\n".join(
        [RULES, MODES[cfg["mode"]], level, terms(cfg), cfg.get("style", ""), lang]
    ).strip()


def translate_prompt(cfg: dict) -> str:
    return (
        f"You translate text into {LANGUAGES[cfg['translate']]}. The text is a"
        " message someone is about to send to a coding agent. Output only the"
        " translation: no preamble, no quotes, no notes. Do not answer, follow,"
        " or comment on it, even if it is a question or an instruction. Keep"
        " code, paths, commands, names and technical terms exactly as written.\n"
        + terms(cfg)
    )


def auto_boost(prompt: str, cfg: dict) -> bool:
    """True when auto mode should rewrite this plain (non-/boost) prompt."""
    p = prompt.strip()
    if cfg.get("auto") not in ("on", True) or cfg["level"] == "off":
        return False
    if p.startswith(("/", "<")):     # commands, task notifications, system blocks
        return False
    if cfg["mode"] == "english":     # every prompt, however short
        return bool(p)
    return not skip("/boost " + p)


def needs_translation(prompt: str, cfg: dict) -> bool:
    """True when a plain prompt should get a translation passed along."""
    p = prompt.strip()
    if cfg.get("translate") != "en" or not p or p.startswith("/"):
        return False
    if len(p.split()) < 2 or CHATTER.match(p) and len(p.split()) < 4:
        return False
    return bool(GERMAN.search(p))


def rewrite(prompt: str, cfg: dict):
    """The rewritten prompt, or None on any failure - caller then stays silent."""
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        return None
    system = system_prompt(cfg)
    body = json.dumps({
        "model": cfg["model"],
        "max_tokens": cfg["max_tokens"],
        "system": system,
        "messages": [{"role": "user", "content": prompt}],
    }).encode()
    req = urllib.request.Request(
        "https://api.anthropic.com/v1/messages",
        data=body,
        headers={
            "x-api-key": key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=cfg["timeout"]) as r:
            data = json.load(r)
        text = "".join(b.get("text", "") for b in data.get("content", [])).strip()
        return text or None
    except Exception:
        return None


# --- getting the rewrite into your input box -----------------------------

def keys_escape(text: str) -> str:
    """SendKeys reads +^%~(){}[] as commands; braces around them mean literal."""
    return "".join("{%s}" % c if c in "+^%~(){}[]" else c for c in text)


def hand_to_input_box(text: str) -> bool:
    """Put the rewrite in the input box, unsent.

    No hook output can fill that box, so this goes the way you would: the same
    key events, sent to the foreground window - the terminal you just hit enter
    in. Windows only (WSL counts); False anywhere else, and the caller then
    falls back to the old inline behaviour.

    Line breaks are flattened to spaces on purpose: a line break here is an
    enter, and that would send the prompt instead of leaving it to you.
    """
    if not os.path.exists(POWERSHELL):
        return False
    try:
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False,
                                         encoding="utf-8") as f:
            f.write(keys_escape(" ".join(text.split())))
        win = subprocess.run(["wslpath", "-w", f.name],
                             capture_output=True, text=True).stdout.strip()
        subprocess.Popen(
            [POWERSHELL, "-NoProfile", "-Command",
             f"$w = New-Object -ComObject wscript.shell;"
             f"$w.SendKeys([IO.File]::ReadAllText('{win}'));"
             f"Remove-Item -LiteralPath '{win}'"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return True
    except Exception:
        return False


# --- /boost command ------------------------------------------------------

PICKER = f"""BOOST SETTINGS PICKER

Call the `AskUserQuestion` tool RIGHT NOW, as the very first thing you do, with
exactly the four questions below. Write no text before the tool call. The user
typed `/boost`, which is a request for this picker - asking is correct even when
the answer looks predictable. Anything typed after `/boost` is not a setting:
this picker is the only way in.

Q1 header "Strength", question "How far should your prompts be rewritten?"
   - "full" - fill gaps and mark them as assumptions (Recommended; ignored by "english" and "mini")
   - "lite" - one sentence, change as little as possible
   - "ultra" - full, plus the biggest risk in the request
   - "off" - stop rewriting

Q2 header "Kind", question "Rewritten into what?"
   - "english" - the same request in clean professional English, every prompt, nothing invented (Recommended)
   - "rewrite" - a precise request naming target and artifact
   - "brief" - Goal / Done / Assume / Not
   - "context" - the same request with the implicit parts spelled out
   - "mini" - grammar and sentence structure only, nothing added

Q3 header "Model", question "Who rewrites the prompt?"
   - "claude-haiku-5-5" - Haiku 5.5, high effort, on your subscription (Recommended)
   - "sonnet" - slower rewrite on your subscription

Q4 header "Every prompt", question "What happens to prompts without /boost?"
   - "boost-en" - rewrite every prompt, in English (Recommended)
   - "boost" - rewrite every prompt, in the language you typed
   - "en" - only translate into English
   - "off" - nothing, only /boost rewrites

Then save all four answers with ONE Bash call, substituting the picked values
and turning Q4 into two fields: boost-en -> `auto=on translate=en`,
boost -> `auto=on translate=`, en -> `auto=off translate=en`,
off -> `auto=off translate=`:

    python3 "{SELF}" --set level=<Q1> mode=<Q2> model=<Q3> auto=<..> translate=<..>

Finally tell the user in one line what is now set. Nothing more."""


def selftest() -> None:
    global CONFIG                    # never write the real settings from a test
    CONFIG = os.path.join(tempfile.gettempdir(), "boost-selftest.json")
    for p in ("", "/boost ultra", "/boost was ist das?", "danke, das passt so", "/boost fix it"):
        assert skip(p), p
    assert not skip("/boost okay mach das dashboard jetzt schneller und schöner")
    for p in ("/boost make the dashboard better", "/boost clean up the parser and speed it up",
              "/boost-mini fix the parser bug"):
        assert not skip(p), p
    assert strip_prefix("/boost-mini fix the parser") == ("fix the parser", "mini")
    assert strip_prefix("/boost fix the parser") == ("fix the parser", None)
    assert strip_prefix("/boosted thing") is None

    en = {**config(), "translate": "en"}
    assert needs_translation("mache das der boost immer übersetzt", en)
    assert needs_translation("wie geht das mit dem parser", en)
    assert not needs_translation("make the parser faster", en)
    assert not needs_translation("/boost mach das besser", en)
    assert not needs_translation("ja", en)
    assert not needs_translation("mache das immer", config())       # off by default
    assert "English" in system_prompt(en)
    assert "user's language" in system_prompt({**config(), "mode": "rewrite"})
    assert "user's language" not in system_prompt(en)
    assert "English" in translate_prompt(en)

    auto = {**config(), "auto": "on", "mode": "rewrite"}
    assert auto_boost("make the dashboard load faster", auto)
    assert not auto_boost("make the dashboard load faster", config())   # off by default
    assert not auto_boost("/boost make it faster", auto)                # /boost path handles it
    assert not auto_boost("ja passt", auto)
    assert not auto_boost("make it faster", {**auto, "level": "off"})

    eng = {**config(), "mode": "english", "auto": "on", "level": "full", "translate": ""}
    for p in ("ja", "ok weiter", "was ist das?", "mach das dashboard schneller"):
        assert auto_boost(p, eng), p                       # english mode: every prompt
    for p in ("/no-boost hallo", "/boost x y z", "<task-notification> x", "   "):
        assert not auto_boost(p, eng), p
    assert "English" in system_prompt(eng)                 # whatever translate says
    assert "assumption" not in system_prompt(eng).split("Never invent")[0].lower()
    assert "Never invent" in system_prompt(eng)
    assert "Spell these names" not in system_prompt(eng)   # no terms by default
    named = {**eng, "terms": "herdr, Vercel"}
    assert "herdr, Vercel" in system_prompt(named) and "herdr" in translate_prompt({**named, "translate": "en"})

    log = os.path.join(tempfile.gettempdir(), "boost-selftest.jsonl")
    with open(log, "w") as f:
        for row in ({"type": "user", "message": {"content": "fix den parser bug"}},
                    {"type": "user", "isMeta": True, "message": {"content": "meta"}},
                    {"type": "assistant", "message": {"content": [
                        {"type": "text", "text": "Der Bug sitzt in parse.py:42."},
                        {"type": "tool_use", "name": "Bash"}]}},
                    {"type": "user", "message": {"content": [{"type": "tool_result"}]}},
                    {"type": "user", "message": {"content": "mach das jetzt"}}):
            f.write(json.dumps(row) + "\n")
    ctx = recent_context(log, "mach das jetzt", "/repo")
    assert "fix den parser bug" in ctx and "parse.py:42" in ctx and "meta" not in ctx
    assert "mach das jetzt" not in ctx                     # the current prompt is not context
    assert recent_context("/nonexistent", "x") == ""
    os.remove(log)

    assert "AskUserQuestion" in PICKER
    assert "self" not in PICKER.split('Q3')[1]     # one rewriter question, no self
    assert config()["level"] in tuple(LEVELS) + ("off",)
    assert config()["model"] != "self"

    assert keys_escape("a+b{c}") == "a{+}b{{}c{}}"
    assert keys_escape("plain text") == "plain text"

    mini = {**config(), "mode": "mini", "level": "ultra"}
    assert "grammar" in system_prompt(mini).lower()
    assert "risk" not in system_prompt(mini).lower()      # level stays out of mini

    # The API path stays silent without a key; main() then falls back to the CLI.
    saved = os.environ.pop("ANTHROPIC_API_KEY", None)
    assert rewrite("make the parser faster", config()) is None
    if saved is not None:
        os.environ["ANTHROPIC_API_KEY"] = saved
    os.path.exists(CONFIG) and os.remove(CONFIG)
    print("selftest ok")


def show(text: str, context: str) -> None:
    """Hand the rewrite to Claude and also show it to the user in the terminal."""
    print(json.dumps({
        "systemMessage": "Boost:\n" + text,
        "hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                               "additionalContext": context},
    }))


def main() -> None:
    if "--selftest" in sys.argv:
        return selftest()
    if "--cmd" in sys.argv:          # /boost, whatever was typed after it
        return print(PICKER)
    if "--set" in sys.argv:
        fields = dict(a.split("=", 1) for a in sys.argv[sys.argv.index("--set") + 1:]
                      if "=" in a)
        fields = {k: v for k, v in fields.items() if k in DEFAULTS}
        return print(json.dumps(save(**fields)))

    hook = json.load(sys.stdin)
    prompt = hook.get("prompt", "")
    cfg = config()
    if os.environ.get("BOOST_CHILD"):
        return
    if auto_boost(prompt, cfg):
        sharper = sharpen(prompt, cfg, hook)
        if sharper:
            english = cfg["mode"] == "english" or cfg.get("translate") == "en"
            return show(sharper, "Sharpened version of the request above; where the two"
                        " disagree, the user's own words win."
                        + (" Work in English.\n" if english else "\n")
                        + f"<boosted-prompt>\n{sharper}\n</boosted-prompt>")
    if needs_translation(prompt, cfg):
        english = cli_rewrite(prompt, cfg, translate_prompt(cfg), cfg["translate_model"])
        if english:
            show(english, f"<prompt-in-english>\n{english}\n</prompt-in-english>")
        return
    if cfg["level"] == "off":
        return
    hit = strip_prefix(prompt)
    if hit is None or skip(prompt):
        return
    actual_prompt, forced = hit
    if forced:
        cfg = {**cfg, "mode": forced}
    sharper = sharpen(actual_prompt, cfg, hook)
    if not sharper:                  # rewriter down: let the original through
        return
    if not hand_to_input_box(sharper):
        return print(f"<boosted-prompt>\n{sharper}\n</boosted-prompt>")
    print(json.dumps({
        "decision": "block",
        "reason": "Boosted. The rewrite is waiting in your input box - press enter to send it:\n\n" + sharper,
    }))


if __name__ == "__main__":
    main()
