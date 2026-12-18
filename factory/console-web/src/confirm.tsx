import { useEffect, useRef, useState } from "react";

export type Ask = { title: string; body: React.ReactNode; confirm: string; danger?: boolean; run: () => Promise<unknown> };

/** Every change to people goes through this: nothing happens until the admin says yes. */
export function ConfirmDialog({ ask, onClose }: { ask: Ask | null; onClose: () => void }) {
  const ref = useRef<HTMLDialogElement>(null);
  const [working, setWorking] = useState(false);
  const last = useRef<Ask | null>(null);
  if (ask) last.current = ask;
  const shown = ask ?? last.current;
  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (ask && !d.open) d.showModal();
    if (!ask && d.open) d.close();
  }, [ask]);
  if (!shown) return null;
  return (
    <dialog ref={ref} className="confirm" aria-labelledby="confirm-title" aria-describedby="confirm-body"
      onCancel={(e) => { if (working) e.preventDefault(); else onClose(); }}
      onClick={(e) => { if (e.target === ref.current && !working) onClose(); }}>
      <div className="dhead">
        <h2 id="confirm-title">{shown.title}</h2>
        <p id="confirm-body">{shown.body}</p>
      </div>
      <div className="dbody">
        <div className="row" style={{ justifyContent: "flex-end" }}>
          <button type="button" className="btn ghost" autoFocus disabled={working} onClick={onClose}>Cancel</button>
          <button type="button" className={`btn primary${shown.danger ? " danger" : ""}`} disabled={working}
            onClick={async () => {
              setWorking(true);
              try { await shown.run(); } finally { setWorking(false); onClose(); }
            }}>{working ? "Working…" : shown.confirm}</button>
        </div>
      </div>
    </dialog>
  );
}
