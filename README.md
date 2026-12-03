# claude-prompt-boost

Most bad agent output starts with a bad brief. You type *"clean up the parser"*,
the model picks one of five readings, and you find out which one after it has
rewritten a file you liked.

`claude-prompt-boost` sharpens the request before you send it. That is the whole
feature. It shapes how your request is read and nothing else — it says nothing
about tone, format, length, verbosity or how to work. Your model answers exactly
as it always would, just to a better question.

```
> make the dashboard better
                                    ↓ rewritten, session cleared

> Improve the dashboard in ops/dashboard: tighten spacing and typography in the
  existing views without changing their data sources or layout structure.
  Assumption: "better" means visual polish, not new features.▌
```

The rewrite is **not sent**. It is put back in your input box, in a cleared
session, and waits there — read it, edit it, press enter. The prompt the model
gets is the one you saw.

## Runs on your subscription — no API key

The rewrite is a real model call, but it goes through the `claude` CLI you
already have, on the login you already have. No key, no separate billing. It
adds about 2–3 seconds before your prompt comes back sharpened.

The rewriter runs in a config dir of its own (`~/.claude/boost-child`), so your
session hooks do not fire inside it — with them loaded a child session blocks on
a permission prompt and takes 40 seconds instead of a few.

Set `model` to an Anthropic model id and it goes through the API instead, if you
have `ANTHROPIC_API_KEY` set: faster, billed per token. If the rewrite fails or
times out, your original prompt goes through untouched. Nothing breaks either
way.

**Haiku 5.5 at high effort is the default rewriter.** It runs with no tools and
no MCP servers, so a rewrite is one model turn — about 2–3 seconds — and it
rewrites instead of answering or asking back. Pick `sonnet` in the picker if you
want the bigger model.

### It sees a little context

The rewriter gets the last three of your prompts and the end of the last reply
(capped at a few hundred tokens), so "fix that", "this" or "the bug" can be
resolved — but only when the context makes the meaning unambiguous. Nothing from
the context is copied into the rewrite unless your request points at it, and it
never invents files, steps or requirements.

## Install

```
/plugin marketplace add sernoxxx/claude-prompt-boost
/plugin install claude-prompt-boost
```

That gives you the `/boost`, `/boost-mini` and `/no-boost` commands and the
`/boost <prompt>` shortcut.

## Use

```
/boost                 the picker: strength, kind, rewriter, translation
/boost <prompt>        rewrite this prompt and drop it in your input box
/boost-mini <prompt>   same, but grammar and sentence structure only
/no-boost <message>    send this one message as typed, no rewrite or translation
```

The picker is the only way to change settings. There is no `/boost ultra`, no
keyword in front of your prompt, no setting to find in Claude's own config —
one command, three arrow-key questions, saved and applied to every prompt from then on. Turn it off
in the same picker (`Strength → off`).

## Settings

The picker writes `~/.claude/boost.json`, read fresh on every prompt:

```json
{
  "level": "full",
  "mode": "english",
  "style": "",
  "model": "claude-haiku-5-5",
  "effort": "high",
  "auto": "off",
  "translate": "",
  "terms": ""
}
```

| Key | Values | What it does |
|---|---|---|
| `level` | `off` `lite` `full` `ultra` | How far to push it. `lite` changes as little as possible; `full` marks filled gaps as assumptions; `ultra` adds the biggest risk in the request. |
| `mode` | `english` `rewrite` `brief` `context` `mini` | What the rewrite turns into — see below. |
| `style` | free text | Extra steering for the rewriter, e.g. `"prefer the smallest change that works"`. |
| `model` | `claude-haiku-5-5` `sonnet` `opus`, or an API model id | Who rewrites. Through the CLI it runs on your subscription. |
| `effort` | `low` `medium` `high` | Reasoning effort of the rewriter (default `high`). |
| `auto` | `off` `on` | With `on`, every plain prompt is rewritten (same `level`, `mode`, `model`) and the rewrite is passed to the model next to your original, marked as the sharpened version. Adds about 2–3 s per prompt. Short replies, questions and slash commands are skipped — except in `english` mode, which rewrites every prompt, however short. Prefix a message with `/no-boost` to send it untouched. |
| `translate` | `""` `en` | With `en`, every prompt that is not already English also reaches the model in English — no `/boost` needed, nothing blocked. `/boost` rewrites come out in English too. |
| `translate_model` | `claude-haiku-5-5` `sonnet` … | Who translates. |
| `terms` | free text | Names the rewriter and translator must spell exactly, e.g. `"herdr, Vercel, Claude Code ('Cloud Code' -> Claude Code)"`. Handy when you dictate. |
| `timeout` | seconds (default 25) | Past this, your original prompt goes through. Keep the hook timeout in `settings.json` above it. |

`/boost` covers `level`, `mode`, `model`, `auto` and `translate`; `style`, `effort`, `terms`,
`timeout` and `translate_model` are edited in the file.

### Translate every prompt

Set `translate` to `en` and each plain prompt that looks German gets translated
before the model sees it. A hook cannot replace what you typed, so the model
gets your original plus the translation in a `<prompt-in-english>` block. Slash
commands, one-word replies and prompts that are already English are left alone.
If the translation fails, the prompt goes through untouched.

### The five kinds

| Mode | Your request becomes |
|---|---|
| `english` | The same request in clean, professional English, whatever language you typed it in — grammar and dictation fixed, nothing added. A sentence with a word that still looks misheard is kept in your original language instead of guessed. `level` is ignored |
| `rewrite` | A precise request naming the target and the artifact that should exist afterwards |
| `brief` | `Goal:` / `Done:` / `Assume:` / `Not:` — what to do, the check that proves it, the gap it filled, the scope fence |
| `context` | The same request with the implicit parts spelled out |
| `mini` | The same request, only with grammar and sentence structure cleaned up — nothing added, no gaps filled (`level` is ignored). `/boost-mini <prompt>` forces this for one prompt without changing the saved mode |

## What it does not do

It never says anything about how the answer should come out — not terse, not
"skip the preamble", not "print this first". Every word it emits is about
reading the request. That is the whole difference from a prompt that tells your
model how to behave.

## The hook

The plugin installs a `UserPromptSubmit` hook that only fires when you explicitly
type `/boost <prompt>` or `/boost-mini <prompt>` — or, with `translate` on, on every
non-English prompt. Otherwise it skips everything else —
slash commands, one-liners, questions, acknowledgements, and plain prompts.

For `/boost <prompt>` it rewrites the text, keeps your current session intact,
and hands the rewrite to your input box the only way a terminal accepts text
from outside: as the same key events you would have typed, sent to the window in
front. That part is Windows/WSL only — anywhere else the rewrite is passed to
the model inline instead, the way it worked before.

```
python3 hooks/prompt_boost.py --selftest
```

## License

MIT
