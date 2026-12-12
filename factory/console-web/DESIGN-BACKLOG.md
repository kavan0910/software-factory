# Console design backlog (for the final design phase)

The console went through 4 blind review rounds (ui-master score-to-ten, a fresh-eye reviewer scoring from frames).
The loop was paused on 2026-12-12 by the user: logic first, design polish at the end of all phases.

| Criterion | R1 | R2 | R3 | R4 |
|---|---|---|---|---|
| First glance | 7 | 8 | 9 | 9 |
| Soul and signature | 8 | 8 | 8 | 9 |
| Typography | 7 | 8 | 9 | 9 |
| Composition and space | 6 | 6 | 7 | 8 |
| Colour and light | 7 | 8 | 8 | 9 |
| Content and media | 6 | 8 | 8 | 9 |
| Motion | 6 | 6 | 8 | 8 |
| Interaction and states | 6 | 6 | 7 | 8 |
| Accessibility | 7 | 8 | 9 | 9 |
| Polish | 6 | 7 | 8 | 9 |

Measured at R4: axe 0 violations on all six pages; Impeccable 0 findings at 390/1280/2560; no overflow or console
errors; no horizontal scroll at 200% zoom; every text token at least 4.5:1.

## Open findings (round 4, ordered by impact)

1. **Arriving token overlaps its destination stack by about 10px.** Open the slot first: the tickets that stay shift at t=0 over 240ms, and the moving token lands at 820ms.
2. **Source "+1 more" promotion crowds the leaving token.** Delay it until the token is 86px or more away.
3. **Loading has no shape.** Use a skeleton ledger (4 cells) plus the line at its final size, with 40% rings.
4. **At 2560 the extra height is padding.** Pin the track top at 48px and grow the row gap with the card. Fill the feed with `floor(height / 57)` rows.
5. **Empty Runs has no action in place.** Put an outline "Start a ticket" button inside the empty card.
6. **The phone off-line list is neutral grey.** Style it with amber pills and the person icon, 44px tall.
7. **Benchmark chart text renders at about 15px.** Set the SVG width to match the viewBox, or use HTML labels.
8. **The benchmark plot dominates while the model is scripted.** Cut it to 200px tall and lead with the table.
9. **Links share the "factory works" teal.** Use neutral text with a 50% teal underline.
10. **Phone scroller edge.** Add a 24px right-edge mask and start scrolled to the first amber station.
11. **Phone status chips are about 28px tall.** Make them 44px, or turn them into non-focusable status text.
12. **Row hover is not proven.** Re-shoot with the pointer on a non-selected row.
13. **Clarification leads with the code.** Put the plain sentence first and the code as a trailing mono tag.
14. **Empty-line copy is unverified.** Re-shoot to show "nobody is waiting".

## Decisions kept on purpose

- **No "test" chip.** The data does not say which tickets are tests, and inventing that would be worse.
- **Benchmark y-axis stays 0–1.** A truncated axis exaggerates differences.
- **The phone line stays a sideways scroller,** with tickets that left the line listed below it, not a vertical track.
