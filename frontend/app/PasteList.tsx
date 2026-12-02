"use client";

import { useState } from "react";
import { Dialog } from "./Dialog";
import { importSetupList, type SetupListKind, type SetupListResult } from "../lib/api";

const COPY: Record<SetupListKind, { title: string; hint: string; placeholder: string }> = {
  projects: { title: "Paste your projects", hint: "One project per line: number, name, and location if you have it. Copy the columns straight from Excel.",
    placeholder: "25-101\tRoute 9 Widening\tFictional County\n25-114\tNorthpark Distribution Center" },
  suppliers: { title: "Paste your suppliers", hint: "One company per line, spelled the way your tickets spell it. A contact can follow in a second column.",
    placeholder: "Granite Ridge Aggregates\nBlue Valley Quarry" },
  materials: { title: "Paste your materials", hint: "One material per line, named the way your tickets name it.", placeholder: "No. 57 Stone\nConcrete Sand" },
  haulers: { title: "Paste your haulers", hint: "One trucking company per line. A contact can follow in a second column.", placeholder: "Mapleton Trucking\nCrossroads Hauling" },
};
const ACTION_TEXT = { add: "Will be added", exists: "Already on file", repeated: "Repeat of an earlier line" } as const;

/**
 * Set up many at once from a spreadsheet: paste, see exactly what would be added, then add it.
 * Nothing is saved until the second step, and nothing already on file is renamed or removed.
 */
export function PasteList({ kind, onClose, onAdded }: { kind: SetupListKind; onClose: () => void; onAdded: (count: number) => void }) {
  const copy = COPY[kind];
  const [text, setText] = useState("");
  const [preview, setPreview] = useState<SetupListResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  async function run(apply: boolean) {
    setBusy(true); setError(null);
    try {
      const result = await importSetupList(kind, text, apply);
      if (apply) onAdded(result.adds); else setPreview(result);
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }
  return <Dialog label={copy.title} onClose={onClose} onSubmit={(event) => { event.preventDefault(); void run(Boolean(preview)); }}>
    <div className="w-[min(640px,calc(100vw-32px))] space-y-3 p-5">
      <h2 className="text-[16px] font-semibold text-[#041d2f]">{copy.title}</h2>
      <p className="text-[13px] text-[#4b5a69]">{copy.hint}</p>
      {error && <div role="alert" className="tf-alert tf-alert-bad">{error}</div>}
      {!preview ? <textarea aria-label={copy.title} className="tf-field w-full font-mono text-[12.5px]" rows={8} placeholder={copy.placeholder}
        value={text} onChange={(e) => setText(e.target.value)} />
        : <div className="max-h-72 overflow-auto rounded border border-[#e3e7ec]" data-testid="paste-preview">
          <table className="tf-table" aria-label="What would be added">
            <thead><tr><th>Line</th>{kind === "projects" && <th>Number</th>}<th>Name</th><th>Result</th></tr></thead>
            <tbody>{preview.rows.map((row) => <tr key={row.line}>
              <td className="tf-num">{row.line}</td>{kind === "projects" && <td>{row.code}</td>}<td>{row.name}</td>
              <td className={row.action === "add" ? "font-semibold text-[#216c43]" : "text-[#5f6c7b]"}>{ACTION_TEXT[row.action]}{row.action === "exists" && row.existing ? `: ${row.existing}` : ""}</td>
            </tr>)}</tbody>
          </table>
        </div>}
      <div className="flex flex-wrap items-center justify-end gap-2 pt-1">
        {preview && <button type="button" className="tf-secondary-button mr-auto" onClick={() => setPreview(null)}>Edit the list</button>}
        <button type="button" className="tf-secondary-button" onClick={onClose}>Cancel</button>
        {!preview ? <button type="submit" className="tf-primary-button" disabled={busy || !text.trim()}>{busy ? "Checking…" : "Preview"}</button>
          : <button type="submit" className="tf-primary-button" disabled={busy || preview.adds === 0}>
            {busy ? "Adding…" : preview.adds === 0 ? "Nothing new to add" : `Add ${preview.adds} ${preview.adds === 1 ? kind.replace(/s$/, "") : kind}`}</button>}
      </div>
    </div>
  </Dialog>;
}
