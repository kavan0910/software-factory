import { useEffect, useId, useMemo, useRef, useState } from "react";
import type { TicketRow } from "./api";
import type { Go } from "./App";
import { usePages } from "./header";
import { Icon, type IconName } from "./ui";

type Item = { id: string; group: string; label: string; hint?: string; icon: IconName; run: () => void };

/** Cmd/Ctrl+K: any page or ticket by name. The first match is selected, so typing and Enter is enough. */
export function Palette({ open, onClose, rows, go, start }: { open: boolean; onClose: () => void; rows: TicketRow[]; go: Go; start?: () => void }) {
  const ref = useRef<HTMLDialogElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const [q, setQ] = useState("");
  const [at, setAt] = useState(0);
  const pages = usePages();
  const id = useId();
  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (open && !d.open) { setQ(""); setAt(0); d.showModal(); d.querySelector("input")?.focus(); }
    if (!open && d.open) d.close();
  }, [open]);

  const items = useMemo<Item[]>(() => {
    if (!open) return [];
    const words = q.trim().toLowerCase().split(/\s+/).filter(Boolean);
    const hit = (s: string) => words.every((w) => s.toLowerCase().includes(w));
    const tickets = rows.filter((r) => hit(`${r.key} ${r.title}`)).slice(0, words.length ? 8 : 4)
      .map((r): Item => ({ id: r.key, group: words.length ? "Tickets" : "Latest tickets", label: r.title, hint: r.key, icon: r.human && !r.terminal ? "person" : "doc", run: () => go("runs", r.key) }));
    const nav = pages.filter((p) => hit(p.name)).map((p): Item => ({ id: p.id, group: "Pages", label: p.name, icon: p.icon, run: () => go(p.id) }));
    const act: Item[] = start && hit("Start a ticket") ? [{ id: "start", group: "Do", label: "Start a ticket", icon: "plus", run: start }] : [];
    return words.length ? [...tickets, ...nav, ...act] : [...act, ...nav, ...tickets];
  }, [open, q, rows, pages, go, start]);
  const sel = Math.min(at, Math.max(0, items.length - 1));
  useEffect(() => { list.current?.querySelector('[aria-selected="true"]')?.scrollIntoView({ block: "nearest" }); }, [sel, q]);

  const pick = (it?: Item) => { if (!it) return; onClose(); it.run(); };
  const groups = [...new Set(items.map((i) => i.group))];
  return (
    <dialog ref={ref} className="palette" aria-label="Search" onClose={onClose} onMouseDown={(e) => { if (e.target === ref.current) onClose(); }}>
      <div className="pal-in">
        <Icon name="search" size={20} />
        <input type="text" role="combobox" aria-expanded="true" aria-controls={`${id}-l`} aria-activedescendant={items[sel] ? `${id}-${items[sel].id}` : undefined}
          aria-label="Search pages and tickets" placeholder="Search pages and tickets" autoComplete="off" spellCheck={false} value={q}
          onChange={(e) => { setQ(e.target.value); setAt(0); }}
          onKeyDown={(e) => {
            if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); const n = items.length; if (n) setAt((sel + (e.key === "ArrowDown" ? 1 : n - 1)) % n); }
            if (e.key === "Enter") { e.preventDefault(); pick(items[sel]); }
          }} />
      </div>
      <div className="pal-list" id={`${id}-l`} role="listbox" aria-label="Results" ref={list} tabIndex={-1}>
        {groups.map((g) => (
          <div key={g} role="group" aria-label={g}>
            <p aria-hidden="true">{g}</p>
            {items.map((it, i) => it.group === g && (
              <div key={it.id} id={`${id}-${it.id}`} role="option" aria-selected={i === sel} onPointerMove={() => i !== sel && setAt(i)} onClick={() => pick(it)}>
                <Icon name={it.icon} size={18} /><span className="cut">{it.label}</span>{it.hint && <span className="key">{it.hint}</span>}
              </div>
            ))}
          </div>
        ))}
        {items.length === 0 && open && <p className="pal-none" role="option" aria-selected="false">Nothing is called “{q}”. Try a ticket key such as FACT-7.</p>}
      </div>
    </dialog>
  );
}
