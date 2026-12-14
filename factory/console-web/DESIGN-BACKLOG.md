# Console design backlog

## Where the design stands (2026-12-14)

The console was redesigned from scratch in the spirit of factory.com's product page and the product's own site:
warm neutrals, Geist for words, Geist Mono for labels and figures, 1px hairlines, soft corners, and one signal colour.

- **Ink** is the factory at work. **Orange** means a person must act, and nothing else.
- **The line** is the one rich moment: the blueprint drawn on a dark stage panel, with a light that travels the
  line while the runner ticks. The mission and reject siding has its own band. Tickets glide only when their own
  station changes, never on a resize.
- **Day** is the default theme. **Night** is a warm black. Both are chosen in the header and remembered.
- Every page leads with a sentence about the work ("3 tickets wait on a person"). The person's next move is the
  one dark button on the screen.

Scored blind from rendered frames by a fresh reviewer each round (ui-master score-to-ten):

| Round | First glance | Soul | Type | Composition | Colour | Content | Motion | States | A11y | Polish |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 8 | 8 | 6 | 5 | 8 | 6 | 6 | 5 | 8 | 5 |
| 2 | 9 | 8 | 8 | 5 | 8 | 6 | 8 | 8 | 9 | 7 |
| 3 | 9 | 9 | 7 | 6 | 8 | 7 | 7 | 8 | 9 | 6 |
| 4 | 9 | 9 | 7 | 5 | 9 | 9 | 9 | 8 | 8 | 7 |
| 5 | 9 | 9 | 8 | 7 | 9 | 8 | 9 | 8 | 9 | 7 |
| 6 | 9 | 9 | 8 | 7 | 9 | 9 | 9 | 8 | 9 | 7 |

Round 6's own findings were fixed after it was scored. They have not been re-scored.

Measured at the end:
- axe reports 0 violations on 17 pages and tabs × 2 themes × 2 widths.
- No overflow or empty band from 360 to 2560 (`shoot.py` and a per-card spill probe).
- Every text pair is at least 4.5:1 in both themes (computed), and control borders are at least 3.4:1.
- Every write control was pressed end to end against a demo copy.

## Open (ideas for a next pass)

1. **Phone map.** A vertical station spine on phones would carry the signature better than the sideways strip. The
   strip is kept for now (see below).
2. **Interruptible moves.** Show a token re-targeted mid-glide when two moves land within a second.
3. **Lesson rows.** Keep the status chip inline at the end of a wrapped lesson sentence.
4. **Report numbers.** report.md mixes number formats ("1541", "$0.0074"). That comes from the report writer, not
   the console.
5. **Backend.** The console shares one SQLite connection across FastAPI's worker threads (`check_same_thread=False`).
   Parallel requests now and then raise `sqlite3.InterfaceError`. Give each request its own connection, or put a
   lock around it.

## Decisions kept on purpose

- **No "test" chip.** The data does not say which tickets are tests.
- **Benchmark y-axis stays 0–1.** While the model is scripted, the plot waits behind a disclosure and the table leads.
- **The phone line stays a sideways scroller,** with tickets that left the line listed under it.
- **Paused and held are orange.** Resuming or releasing the line is a person's move.
- **The empty Runs card keeps its own "Start a ticket".** The action sits where the empty state is.
