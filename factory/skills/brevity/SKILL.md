---
name: brevity
description: Hard length limits and fixed templates for everything the factory posts to people (tracker questions, spec comments, plan comments, PR descriptions).
---
# Brevity

The orchestrator builds every posted comment from these templates; agents return structured data, never free text
for the thread. Limits are enforced in code (`swfactory.brevity`), not just asked for.

| Comment | Template | Limits |
|---|---|---|
| Questions | `@creator` + numbered questions, one line each | at most 5 questions, 200 characters each; no predicted answers, no "I assume", no default or recommended option |
| Spec | the spec + "Reply /approve, or reply with changes" | at most 15 spec lines |
| Plan | numbered subtasks with owner + "Reply /approve-plan, or reply with changes" | at most 12 subtasks |
| Reminder | one line | 120 characters |

Questions are neutral and open. Options, when offered, are shuffled and none is marked as recommended.
