"use client";

import { useEffect, useRef, useState } from "react";
import { useProject } from "../project-context";
import { Batch, Project, uploadBatch } from "../../lib/api";

/** New uploads. Every selected file must pass or none are processed. */
export function UploadPanel({ projects, reading, onUploaded, onError }: {
  projects: Project[];
  /** Whether automatic reading is set up for this workspace; null while unknown. */
  reading?: boolean | null;
  onUploaded: (batch: Batch) => void | Promise<void>;
  onError: (message: string | null) => void;
}) {
  const [layout, setLayout] = useState<"auto" | "single" | "grid_2x2">("auto");
  // Read automatically when it's set up; entry by hand stays a deliberate choice.
  const [intakeMode, setIntakeMode] = useState<"extract" | "manual">(reading ? "extract" : "manual");
  const chosenMode = useRef(false);
  useEffect(() => { if (!chosenMode.current) setIntakeMode(reading ? "extract" : "manual"); }, [reading]);
  const choose = (mode: "extract" | "manual") => { chosenMode.current = true; setIntakeMode(mode); };
  const [files, setFiles] = useState<File[]>([]);
  // Starts on the project chosen in the top bar, when it's still taking uploads.
  const chosen = useProject();
  const [projectId, setProjectId] = useState(chosen.project?.status === "active" ? chosen.projectId : "");
  const pickedProject = useRef(false);
  useEffect(() => {
    if (!pickedProject.current && chosen.project?.status === "active") setProjectId(chosen.projectId);
  }, [chosen.project, chosen.projectId]);
  const [expected, setExpected] = useState("");
  const [busy, setBusy] = useState(false);
  const [dragOver, setDragOver] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const camera = useRef<HTMLInputElement>(null);
  const [handheld, setHandheld] = useState(false);
  useEffect(() => { setHandheld(window.matchMedia("(max-width: 1023px)").matches); }, []);

  const addFiles = (list: FileList | null) => {
    if (!list) return;
    // FileList is live. Snapshot it BEFORE clearing the file input; React
    // may run a state updater after the input's FileList has become empty.
    const selected = Array.from(list);
    if (selected.length) setFiles((previous) => [...previous, ...selected]);
  };

  async function submit() {
    onError(null);
    setBusy(true);
    try {
      const batch = await uploadBatch(files, layout, projectId ? Number(projectId) : undefined, intakeMode,
        expected.trim() ? Number(expected) : undefined);
      setFiles([]);
      setExpected("");
      await onUploaded(batch);
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return <section className="tf-panel">
    <div className="tf-panel-heading">
      <div>
        <h2 className="tf-panel-title">Upload delivery tickets</h2>
        <p className="tf-panel-description tf-hide-narrow">Scans or phone photos: PDF, JPG, or PNG · All selected files must be valid; none are processed if any is rejected</p>
      </div>
      <span className="tf-hide-narrow flex flex-wrap gap-x-4"><a className="tf-link" href="/upload/import">Import a spreadsheet</a><a className="tf-link" href="/projects">Manage projects</a></span>
    </div>
    <div className="grid gap-5 p-5 lg:grid-cols-[minmax(0,1fr)_320px]">
      <div>
        {/* Phones and tablets: the camera first, one ticket per photo; each photo joins the list.
            There's nothing to drag a file from, so the drop area is for desktops only. */}
        {handheld && <div className="grid grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)] gap-2" data-testid="handheld-capture">
          <button type="button" className="tf-primary-button min-h-12 w-full gap-2 text-[15px]" onClick={() => camera.current?.click()}>
            <svg aria-hidden="true" viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round"><path d="M4 8h3l2-3h6l2 3h3v11H4z" /><circle cx="12" cy="13" r="3.5" /></svg>
            Take photo</button>
          <button type="button" className="tf-secondary-button min-h-12 w-full text-[15px]" onClick={() => input.current?.click()}>Choose files</button>
          <input ref={camera} type="file" accept="image/jpeg,image/png" capture="environment" multiple className="hidden" data-testid="camera-input"
            aria-label="Take a photo of a ticket" onChange={(e) => { addFiles(e.target.files); e.target.value = ""; }} />
        </div>}
        <div
          role="button"
          tabIndex={0}
          aria-label="Select scanned ticket files"
          onClick={() => input.current?.click()}
          onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); input.current?.click(); } }}
          onDragOver={(e) => { e.preventDefault(); setDragOver(true); }}
          onDragLeave={() => setDragOver(false)}
          onDrop={(e) => { e.preventDefault(); setDragOver(false); addFiles(e.dataTransfer.files); }}
          className={`${handheld ? "hidden" : "flex"} min-h-44 cursor-pointer flex-col items-center justify-center rounded border-2 border-dashed p-6 text-center outline-none focus-visible:ring-2 focus-visible:ring-[#cf6837] ${dragOver ? "border-[#e66b2d] bg-[#fff7f0]" : "border-[#cfd6de] bg-[#f7f8f9] hover:border-[#8f9cab] hover:bg-[#f1f3f5]"}`}
        >
          <span className="mb-2 flex h-10 w-10 items-center justify-center rounded border border-[#dce1e6] bg-white text-xl text-[#657182]" aria-hidden="true">↑</span>
          <span className="text-sm font-semibold text-[#263442]">Drop scanned tickets here, or browse files</span>
          <span className="mt-1 text-xs text-[#657182]">One or more tickets per page, placed any way</span>
          <input ref={input} type="file" multiple accept=".pdf,.jpg,.jpeg,.png" className="hidden"
            onClick={(e) => e.stopPropagation()}
            onChange={(e) => { addFiles(e.target.files); e.target.value = ""; }} />
        </div>
        {files.length > 0 && <div className="mt-3 space-y-2">
          <div className="flex items-center justify-between text-xs text-[#657182]">
            <span>{files.length} {files.length === 1 ? "file" : "files"} ready to upload</span>
            <button type="button" className="tf-link" onClick={() => setFiles([])}>Clear all</button>
          </div>
          <ul className="max-h-32 space-y-1 overflow-auto text-xs text-[#354454]">
            {files.map((file, i) => <li key={i} className="flex items-center justify-between gap-3 rounded bg-[#f7f8f9] px-3 py-2">
              <span className="min-w-0 truncate">{file.name}</span>
              <button type="button" className="font-semibold text-[#657182] hover:text-red-700" aria-label={"Remove " + file.name}
                onClick={() => setFiles((previous) => previous.filter((_, index) => index !== i))}>Remove</button>
            </li>)}
          </ul>
        </div>}
      </div>
      <div className="flex flex-col justify-between gap-4">
        <div className="space-y-3">
          <label className="tf-field-label">Project
            <select className="tf-field w-full" value={projectId} onChange={(e) => { pickedProject.current = true; setProjectId(e.target.value); }}>
              <option value="">Select a project...</option>
              {projects.map((p) => <option key={p.id} value={p.id}>{p.code} · {p.name}</option>)}
            </select>
          </label>
          {projects.length === 0 && <p className="text-xs text-amber-800">No projects yet. <a className="underline" href="/projects">Create one first</a>.</p>}
          <Options handheld={handheld} summary={`${intakeMode === "manual" ? "Entered by hand" : "Read automatically"} · ${LAYOUT_NAME[layout]}${expected ? ` · ${expected} on paper` : ""}`}>
          <fieldset className="rounded border border-[#dce1e6] p-3">
            <legend className="px-1 text-xs font-bold text-[#425060]">How should these tickets be entered?</legend>
            <div className="mt-1 grid gap-2">
              <label className={`flex items-start gap-2 text-xs text-[#334355] ${reading === false ? "cursor-not-allowed opacity-70" : "cursor-pointer"}`}>
                <input type="radio" name="intake-mode" value="extract" checked={intakeMode === "extract"} disabled={reading === false} onChange={() => choose("extract")} />
                <span><strong>Read automatically</strong>{reading && <span className="font-normal text-[#216c43]"> · recommended</span>}
                  <span className="mt-0.5 block text-[#5f6c7b]">{reading === false ? "Not set up for this workspace yet."
                    : "Each ticket is read and filled in beside its scan. A person checks it before it counts."}</span></span>
              </label>
              <label className="flex cursor-pointer items-start gap-2 text-xs text-[#334355]">
                <input type="radio" name="intake-mode" value="manual" checked={intakeMode === "manual"} onChange={() => choose("manual")} />
                <span><strong>Enter by hand</strong><span className="mt-0.5 block text-[#5f6c7b]">Blank fields beside each scan, for paper that&apos;s hard to read.</span></span>
              </label>
            </div>
          </fieldset>
          <label className="tf-field-label">Document layout
            <select className="tf-field w-full" value={layout} onChange={(e) => setLayout(e.target.value as "auto" | "single" | "grid_2x2")}>
              <option value="auto">Find the tickets on each page (recommended)</option>
              <option value="grid_2x2">Four tickets per page (2×2)</option>
              <option value="single">One ticket per page</option>
            </select>
            {layout === "grid_2x2" && files.some((f) => /\.(jpe?g|png)$/i.test(f.name)) &&
              <span role="note" data-testid="photo-layout-note" className="mt-1 block text-xs font-normal text-[#8a5a12]">
                Photos: four tickets in one photo are often cut at the edges unless it&apos;s taken square-on. One ticket per photo, with &ldquo;One ticket per page&rdquo;, is never cut.
              </span>}
          </label>
          <label className="tf-field-label">Paper tickets in this upload (optional)
            <input className="tf-field w-full" inputMode="numeric" pattern="[0-9]*" value={expected} onChange={(e) => setExpected(e.target.value)} />
            <span className="font-normal text-[#657182]">Count the paper. Quarvera checks it against the tickets it finds.</span>
          </label>
          </Options>
        </div>
        <button type="button" disabled={!files.length || !projectId || busy} onClick={submit} className="tf-primary-button w-full">
          {busy ? "Uploading…" : intakeMode === "manual" ? "Upload for entry by hand" : "Upload and read automatically"}
        </button>
      </div>
    </div>
  </section>;
}

const LAYOUT_NAME = { auto: "tickets found on each page", grid_2x2: "four per page", single: "one per page" } as const;

/** The upload's settings: open on a desk, folded away on a phone, where the defaults are right. */
function Options({ handheld, summary, children }: { handheld: boolean; summary: string; children: React.ReactNode }) {
  if (!handheld) return <>{children}</>;
  return <details className="rounded border border-[#dce1e6]" data-testid="upload-options">
    <summary className="cursor-pointer px-3 py-2.5 text-[13px] font-semibold text-[#334355]">Upload options <span className="block text-[12px] font-normal text-[#5f6c7b]">{summary}</span></summary>
    <div className="space-y-3 border-t border-[#e8ebee] p-3">{children}</div>
  </details>;
}
