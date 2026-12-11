---
name: agent-ready
description: Make a repo or service agent-friendly with a token-efficient, book-style index (topics → exact file:line), coding patterns and learned checkpoints, stored in TOON under .factory/index/. Use the FIRST time you work in a repo that has no .factory/index/ (run setup), whenever .factory/index/ exists and you need to find where some logic lives (look it up there before grepping or reading files), after a change set (refresh), or when the user says "agent-ready", "index this repo", "make this repo agent friendly" or "/agent-ready".
---

# agent-ready

This skill builds a book-style index for a repo so that later sessions jump straight to the right `file:line` instead of exploring the code again. It produces four files in `<repo>/.factory/index/`, all in TOON (see `references/toon.md`):

| File | Written by | Holds |
|---|---|---|
| `manifest.toon` | script | every indexed file with its hash, line count and language; used for incremental refresh |
| `symbols.toon` | script | every class, function and type with its line range. **Grep it; never load the whole file.** |
| `INDEX.toon` | **you** | topics: id, summary, entry `file:L-L`, key symbols, files. This is the "index at the back of the book". |
| `patterns.toon` | **you** | the repo's conventions, each with a confidence and exemplar `file:line` references |
| `checkpoints.toon` | script, run by you | learned "question → exact location" pairs |

The script is `scripts/agent_ready.py`, written for Python 3.9+ with only the standard library. Set `S=~/.claude/skills/agent-ready/scripts/agent_ready.py` and run it with `python3 $S <cmd> <repo>`.

## Mode 1: Lookup (whenever `.factory/index/` exists)

Use this before grep, glob or reading files whenever you need to find where something lives:

1. `python3 $S lookup <repo> <a few keywords>`. This searches topics, checkpoints, patterns and symbols, then prints ranked `file:L-L` hits in about 20 lines.
2. Read only the line range you got back (Read with offset and limit).
3. On a miss, use `graphify query "<question>"` if graphify is installed, then targeted grep.
4. **Checkpoint rule:** if finding something took more than about 3 tool calls, or more than about 5k tokens, save it so the next session gets it in one call:
   `python3 $S checkpoint <repo> --q "where is X handled?" --where path/file.ts:40-72`
   Phrase `q` the way a future session would ask it. Don't save trivial lookups that `lookup` already finds.

A checkpoint marked `stale` means its file changed since it was saved. Verify the location, then re-save it with `checkpoint` (the same question replaces the old entry).

## Mode 2: Setup (first time in a repo, or when the user asks)

1. **Scan.** Run `python3 $S scan <repo>`. This writes the manifest and symbols.
2. **Structure.** If `graphify` is installed, run `graphify <repo>` and read its report (communities and god nodes) to seed the topics. If it isn't installed, work from `symbols.toon` (grep it), the directory tree, the README and the entry points (routes, `main`, `app/`, `pages/`, `cmd/`, the scripts in `package.json`). Do not read every file. Sample about 2–3 representative files per area.
3. **Write `INDEX.toon`.** Aim for 8–40 topics that each map to a real feature or concern (auth, billing, a job, a page, a data model, a build/deploy area), not one topic per folder:
   ```
   # INDEX · <repo name> · <one-line what the repo is>
   topics[N]{id,summary,entry,symbols,files}:
     auth,Session login + refresh,src/auth/session.ts:12-88,login|refresh|requireUser,src/auth/session.ts;src/lib/jwt.ts
   ```
   - `id` is short kebab-case. `summary` is at most 8 words. `entry` is the single best place to start reading, as `file:start-end`.
   - Separate items in `symbols` with `|` and items in `files` with `;`. These are not TOON delimiters, so they need no quoting.
   - Take line ranges from `symbols.toon`. Don't guess them.
   - Below the table you can add an `areas[N]{dir,purpose}:` table for top-level folders and a `commands[N]{name,cmd}:` table for build, test, run and lint.
4. **Write `patterns.toon`.** Record conventions the code actually follows, the ones a new contributor would get wrong:
   ```
   patterns[N]{id,rule,confidence,examples,exceptions}:
     api-errors,Route handlers return {error} with status; never throw,0.9,app/api/items/route.ts:20-34;app/api/looks/route.ts:15-29,none
   ```
   - Cover layering, error handling, data access, config and env vars, naming, state management, styling, test layout and preferred libraries.
   - `confidence` is your estimate of the share of the relevant places that follow the rule. Mark anything below 0.7 as `inconsistent` in `exceptions` rather than treating it as a rule.
   - Every pattern needs at least 2 real examples, and fewer than 15 patterns is normal.
5. **Validate.** Run `python3 $S validate <repo>`. It must print `ok`. Fix any bad references it lists.
6. **Pointer.** Add these lines to the repo's `AGENTS.md` or `CLAUDE.md`, creating `AGENTS.md` if neither exists. Don't duplicate content that is already in the index:
   ```
   ## Navigation
   This repo is indexed in `.factory/index/` (TOON). Before searching, run
   `python3 ~/.claude/skills/agent-ready/scripts/agent_ready.py lookup . <keywords>`.
   Follow `.factory/index/patterns.toon` unless breaking a pattern has a clear, stated payoff.
   ```
7. **Report.** Run `python3 $S stats <repo>`, then tell the user the topic and pattern counts and the size of the index in tokens. Recommend committing `.factory/index/`.

## Mode 3: Refresh (after edits, merges, or at the start of a session when the index is old)

1. Run `python3 $S refresh <repo>`. It re-hashes the files, re-extracts symbols only for changed files, marks affected checkpoints stale and lists the topics whose files changed.
2. Update only the topics it lists in `INDEX.toon`, and their patterns if they're affected. Then run `validate`.
3. To check whether a refresh is needed without making one, run `python3 $S changed <repo>`.

## Rules

- **Never** index secrets. The script already skips `.env*`, lockfiles, binaries and files over 512KB. Don't copy env values or keys into summaries.
- Keep the index short. `INDEX.toon` plus `patterns.toon` should stay under about 3k tokens combined, because they are meant to be read in full. `symbols.toon` and `checkpoints.toon` are only ever read through `lookup` or grep.
- Never invent line numbers. Every `file:L-L` comes from `symbols.toon` or from a file you actually read, and `validate` enforces this.
- Symbol ranges come from indentation, which is about 99% exact on formatted code. A function containing a multi-line template literal whose lines start at column 0 (common in prompt builders) can get an end line that is too early. If a range looks cut off, read a few lines further and correct it in INDEX.toon.
- Symbol extraction covers TS/JS, Python, Go, Rust, Ruby, Java, Kotlin and C#. Other files still appear in the manifest and can be indexed by hand.
- Patterns describe what the repo **does**, not what you think it should do. Mention suggested improvements to the user separately.
