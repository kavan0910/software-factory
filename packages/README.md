# Packages

The parts of the factory that can be installed without the factory.

| Package | What it is | Needs |
| --- | --- | --- |
| [`records`](records/) | The six records the parts exchange, as versioned formats | pydantic, pyyaml |
| [`base`](base/) | What every part shares: masking, secrets, git safety, SQLite, embeddings | nothing (`semantic`: fastembed) |

A package may import `swf_base` and `swf_records`, and never the factory or another part. A test checks it.

## The six records

| Record | What it says | Who writes it in the factory |
| --- | --- | --- |
| `component` | A piece of the system: purpose, owner, what it needs, where it runs | The system map, or the repo itself |
| `decision` | A design choice; a temporary one says what should replace it and when to look again | A person, or an agent as a proposal |
| `plan` | What was asked for, how it will be built, who approved it | The PM and the Lead |
| `change` | A branch: what it touches, and the evidence that it works | Verify and the pull request |
| `finding` | A flaw, its proof, whether the proof still works. Always private | The Security Lab |
| `release` | A version put live, how it did, whether it was rolled back | The release lane |

```bash
swf-records schema change          # the format, as JSON Schema (also in records/schemas/)
swf-records check my-change.json   # is this a valid record?
factory records decision --project default   # what a factory knows, as records
```

A ticket's plan, change and releases are also written to `runs/<ticket>/records/` as they come about. Findings never are.

A repo can describe itself with a component record: put it in `.factory/system.yaml`. So a tool that sets up
infrastructure can tell the factory where something runs.

**Versions.** `"schema": "factory.change/1"`. Within a version, fields are only added, and a reader keeps the ones it does
not know. Anything that would break a reader is version 2, which a version 1 reader refuses.
