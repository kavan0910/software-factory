"""Hook: a change that adds or edits a database migration needs a TPM note (rollout order, backfill, rollback).

Fires on the move into verify when a changed file matches the hook's `paths`. Exit 1 blocks the move; the ticket
waits at implement until someone adds a note with `/tpm-note <rollout, backfill and rollback>` on the ticket.
"""

import json
import os
import sys

MIN_CHARS = 20

ctx = json.load(open(os.environ["FACTORY_HOOK_CONTEXT"]))
note = (ctx.get("tpm_note") or "").strip()
migrations = [f for f in ctx.get("changed_files", []) if "migration" in f or "alembic/versions" in f]
if len(note) >= MIN_CHARS:
    print(f"TPM note present ({len(note)} chars) for {len(migrations)} migration file(s)")
    sys.exit(0)
print(
    f"{', '.join(migrations) or 'a migration'} changes the database with no TPM note. "
    "Add one with /tpm-note <rollout order, backfill and rollback>, then the move is retried."
)
sys.exit(1)
