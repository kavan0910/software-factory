import { useRef, useState } from "react";
import { Dialog } from "./ui";

export type Ask = { title: string; body: React.ReactNode; confirm: string; danger?: boolean; run: () => Promise<unknown> };

/** Every change to people goes through this: nothing happens until the admin says yes. */
export function ConfirmDialog({ ask, onClose }: { ask: Ask | null; onClose: () => void }) {
  const [working, setWorking] = useState(false);
  const last = useRef<Ask | null>(null);
  if (ask) last.current = ask;
  const shown = ask ?? last.current; // the words stay while the dialog leaves
  if (!shown) return null;
  return (
    <Dialog open={!!ask} onClose={onClose} busy={working} title={shown.title} lede={shown.body}>
      <div className="row end">
        <button type="button" className="btn ghost" data-autofocus disabled={working} onClick={onClose}>Cancel</button>
        <button type="button" className={`btn ${shown.danger ? "danger" : "primary"}`} disabled={working}
          onClick={async () => {
            setWorking(true);
            try { await shown.run(); } finally { setWorking(false); onClose(); }
          }}>{working ? "Working…" : shown.confirm}</button>
      </div>
    </Dialog>
  );
}
