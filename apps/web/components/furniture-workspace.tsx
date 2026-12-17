"use client";

import dynamic from "next/dynamic";
import Link from "next/link";
import customerBookcase from "../../../examples/furniture/bookcase-4340x2540x280.json";
import cabinetExample from "../../../examples/furniture/bookcase-walnut-base-700.json";
import walnutExample from "../../../examples/furniture/walnut-shelving-4340x2540x280.json";
import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { CustombuildApiClient, type CurrentPrincipal, type ProjectRead } from "@/lib/api-client";
import {
  FURNITURE_FAMILY_LABELS, furnitureViewerParts, newFurnitureWorkspace,
  type FurnitureCatalog, type FurnitureExportReady, type FurnitureFamily, type FurnitureHistory, type FurniturePreview,
  type FurnitureProfileComparison, type FurnitureWorkspace,
} from "@/lib/furniture-workspace";
import type { PublicRuntimeConfig } from "@/lib/runtime-config";
import { exactMillimetreTextToMicrometres, micrometresToMillimetreText } from "@/lib/workshop-production-context";
import styles from "./furniture-workspace.module.css";
import { DESIGN_CONSTRAINTS } from "@/lib/design-constraints";
import { inspectionDrillMarkers, type DrillMarker, type PartInspection, visibleAssembly, type InspectionView } from "@/lib/part-inspection";
import { AssemblyPartReview } from "./assembly-part-review";
import { FurnitureFamilyControls } from "./furniture-family-controls";
import { FurnitureProduction } from "./furniture-production";
import { FurnitureStockRequirements, InstallationEditor, ShelvingLayoutEditor } from "./furniture-dimensions";
import { FurnitureRuleValues } from "./furniture-rule-values";
import { FurnitureShelfSuggestionPanel } from "./furniture-shelf-suggestion";
import { FurnitureModulePlanningPanel } from "./furniture-module-planning";
import { FurnitureStockEditor, FurnitureStockPlan } from "./furniture-stock-planning";
import { WorkshopDrawingsDownload } from "./workshop-drawings-download";
import { BookcaseWorkshopOrder } from "./bookcase-workshop-order";

const Viewer = dynamic(() => import("./furniture-viewer"), {
  ssr: false, loading: () => <p>Öppnar 3D-vyn…</p>,
});
const errorText = (error: unknown) => error instanceof Error ? error.message : "Åtgärden misslyckades.";
const fingerprint = (workspace: FurnitureWorkspace) => JSON.stringify(workspace);

export function FurnitureWorkspacePage({ runtimeConfig, initialFamily, initialProject }: { runtimeConfig: PublicRuntimeConfig; initialFamily?: FurnitureFamily; initialProject?: string }) {
  const api = useMemo(() => new CustombuildApiClient(runtimeConfig.apiUrl, undefined,
    runtimeConfig.developmentToken), [runtimeConfig.apiUrl, runtimeConfig.developmentToken]);
  const [principal, setPrincipal] = useState<CurrentPrincipal>();
  const [error, setError] = useState<string>();
  useEffect(() => {
    let active = true;
    void api.getCurrentPrincipal().then(value => { if (active) setPrincipal(value); })
      .catch(reason => { if (active) setError(errorText(reason)); });
    return () => { active = false; };
  }, [api]);
  return <main className={styles.page}>
    <header className={styles.header}>
      <Link href="/" className={styles.brand}>Custombuild</Link>
      <span>Formge din möbel</span>
      <Link href="/assembly">Måttsatt montering</Link>
      <Link href="/">Till startsidan</Link>
    </header>
    {principal ? <FurnitureStudio key={`${principal.organization_id}:${principal.user_id}`}
      api={api} principal={principal} initialFamily={initialFamily} initialProject={initialProject} /> : <section className={styles.intro}>
      <h1>Matbord, stolar, byråer och hyllsystem</h1>
      <p>Forma möbeln, jämför material och välj tillverkning när du är redo.</p>
      {error ? <><p role="alert">{error}</p><Link href="/">Logga in från startsidan</Link></>
        : <p role="status">Öppnar din arbetsyta…</p>}
    </section>}
  </main>;
}

const defaultProjectNames: Record<FurnitureFamily, string> = {
  dining_table: "Mitt matbord", chair: "Min matstol", chest_of_drawers: "Min byrå",
  table: "Mitt bord", shelving: "Mitt hyllsystem",
};

const tabletopLoad = { field: "top_load_n", label: "Last på skivan (kg)" } as const;
const loadInputs = {
  table: tabletopLoad,
  dining_table: tabletopLoad,
  chair: { field: "seat_load_n", label: "Önskad last på sitsen (kg)" },
  chest_of_drawers: { field: "drawer_load_n", label: "Last per låda (kg)" },
  shelving: { field: "shelf_load_n", label: "Last per hel hyllrad (kg)" },
  shelvingPerMetre: { field: "shelf_load_per_metre_n", label: "Last per meter hyllrad (kg/m)" },
} as const;

export function FurnitureStudio({ api, principal, initialFamily = "table", initialProject }: { api: CustombuildApiClient; principal: CurrentPrincipal; initialFamily?: FurnitureFamily; initialProject?: string }) {
  const [workspace, setWorkspace] = useState(() => newFurnitureWorkspace(initialFamily));
  const [baseline, setBaseline] = useState(() => fingerprint(newFurnitureWorkspace(initialFamily)));
  const [catalog, setCatalog] = useState<FurnitureCatalog>();
  const [projects, setProjects] = useState<ProjectRead[]>([]);
  const [projectId, setProjectId] = useState<string>();
  const [revision, setRevision] = useState(0);
  const [name, setName] = useState(defaultProjectNames[initialFamily]);
  const [preview, setPreview] = useState<FurniturePreview>();
  const [error, setError] = useState<string>();
  const [notice, setNotice] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [inputErrors, setInputErrors] = useState<Record<string, { message: string; raw?: string }>>({});
  const [inputEpoch, setInputEpoch] = useState(0);
  const [profileDirty, setProfileDirty] = useState(false);
  const [productionOpen, setProductionOpen] = useState(false);
  const [selectedPart, setSelectedPart] = useState<string>();
  const [inspectionView, setInspectionView] = useState<InspectionView>();
  const partKey = `${preview?.design.design_hash}:${selectedPart}`;
  const [boreOverlay,setBoreOverlay] = useState<{key:string; markers:DrillMarker[]}>();
  const showInspectedBores = useCallback((sheet:PartInspection) => {
    setBoreOverlay({key:partKey, markers:inspectionDrillMarkers(sheet)});
  }, [partKey]);
  const mode = inspectionView?.key === partKey ? inspectionView.mode : "whole";
  const selectPart = (id?: string) => { setSelectedPart(id); setInspectionView(undefined); };
  const hash = preview?.design.design_hash;
  const loadPart = useCallback((signal: AbortSignal) => {
    if (!selectedPart || !hash) throw new Error("Välj en del i den aktuella modellen.");
    return api.inspectFurniturePart(workspace, selectedPart, hash, signal);
  }, [api, selectedPart, hash, workspace]);
  const [drawersOpen, setDrawersOpen] = useState(false);
  const [exploded, setExploded] = useState(false);
  const [history, setHistory] = useState<FurnitureHistory>({ items: [], next_offset: null });
  const [pendingNavigation, setPendingNavigation] = useState<(() => void) | null>(null);
  const [exportJob, setExportJob] = useState<{ id: string; project: string; revision: number; hash: string; workshop: boolean }>();
  const [download, setDownload] = useState<
    { kind: "review"; url: string; name: string; revision: number }
    | { kind: "workshop"; artifact: FurnitureExportReady }
  >();
  const [exportMessage, setExportMessage] = useState<string>();
  const mutationEpoch = useRef(0);
  const invalidInput = Object.keys(inputErrors).length > 0;
  const dirty = fingerprint(workspace) !== baseline || invalidInput || profileDirty;
  const profileDirtyChanged = useCallback((value: boolean) => setProfileDirty(value), []);
  const mayEdit = ["owner", "admin", "designer"].includes(principal.role);
  const intent = workspace.design.intent;
  const solidWood = workspace.design.material.material_id === "solid-walnut";
  const carcassStock = preview?.workshop_handoff?.stock_requirements.find(group =>
    group.material_id === workspace.design.material.material_id &&
    group.measured_thickness_um === workspace.design.material.measured_thickness_um);
  const rearOpenings = preview?.workshop_handoff?.rear_openings;
  const longestBlanks = carcassStock?.parts.filter(part =>
    part.along_grain_um && part.along_grain_um === carcassStock.minimum_along_grain_um);
  const exceedsExportLimit = (preview?.design.parts.length ?? 0) > 128;
  const loadInput = intent.family === "shelving" && intent.shelf_load_basis === "per_metre"
    ? loadInputs.shelvingPerMetre : loadInputs[intent.family];
  const loadN = intent[loadInput.field];
  const update = (next: FurnitureWorkspace) => {
    mutationEpoch.current += 1;
    setWorkspace(next); setPreview(undefined); setError(undefined); setNotice(undefined);
    setProfileDirty(false);
    setExportJob(undefined); setDownload(undefined); setExportMessage(undefined);
  };
  const inputError = (message: string, field: string, raw?: string) => {
    mutationEpoch.current += 1; setExportJob(undefined); setDownload(undefined); setExportMessage(undefined);
    setPreview(undefined); setInputErrors(previous => ({ ...previous, [field]: { message, raw } }));
  };
  const clearInputError = (field: string) => {
    setInputErrors(previous => Object.fromEntries(Object.entries(previous)
      .filter(([key]) => key !== field && !key.startsWith(`${field}.`))));
  };
  const resetInputDrafts = () => {
    setInputErrors({}); setInputEpoch(value => value+1);
  };
  const updateInput = (next: FurnitureWorkspace, field: string) => {
    clearInputError(field); update(next);
  };

  useEffect(() => {
    let active = true;
    void Promise.all([api.furnitureCatalog(), api.listProjects()]).then(([c, p]) => {
      if (active) { setCatalog(c); setProjects(p.filter(item => item.furniture_type in FURNITURE_FAMILY_LABELS)); }
    }).catch(reason => { if (active) setError(errorText(reason)); });
    return () => { active = false; };
  }, [api]);

  useEffect(() => {
    let active = true;
    const epoch = mutationEpoch.current;
    const timer = setTimeout(() => {
      void api.previewFurniture(workspace).then(result => {
        if (active && epoch === mutationEpoch.current) { setPreview(result); setError(undefined); }
      }).catch(reason => {
        if (active && epoch === mutationEpoch.current) { setPreview(undefined); setError(errorText(reason)); }
      });
    }, 180);
    return () => { active = false; clearTimeout(timer); };
  }, [api, workspace]);

  useEffect(() => {
    if (!dirty) return;
    const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = ""; };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  useEffect(() => {
    if (download?.kind !== "review") return;
    return () => URL.revokeObjectURL(download.url);
  }, [download]);

  useEffect(() => {
    if (!exportJob) return;
    let active = true;
    const abort = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const result = await api.furnitureExportResult(exportJob.project, exportJob.id, abort.signal);
        if (!active) return;
        if (result.state === "succeeded") {
          if (exportJob.workshop) {
            if (result.revision !== exportJob.revision || result.design_hash !== exportJob.hash
                || result.file_name !== `custombuild-workshop-drawings-${exportJob.revision}.zip`) {
              throw new Error("Verkstadsritningarna stämmer inte med den beställda revisionen.");
            }
            setDownload({kind: "workshop", artifact: result});
            setExportMessage("Verkstadsritningarna är klara att hämta.");
            return;
          }
          const blob = await api.downloadFurnitureExport(
            exportJob.project, exportJob.id, exportJob.revision, exportJob.hash, result, abort.signal,
          );
          if (!active) return;
          setDownload({kind: "review", url: URL.createObjectURL(blob),
            name: result.file_name, revision: exportJob.revision});
          setExportMessage("Granskningspaketet är klart.");
        } else if (result.state === "failed" || result.state === "cancelled") {
          setExportMessage(result.message ?? "Exporten kunde inte slutföras.");
        } else {
          setExportMessage("Skapar och kontrollerar CAD-modeller, delritningar och kaplista…");
          timer = setTimeout(() => { void poll(); }, 2_000);
        }
      } catch (reason) { if (active) setExportMessage(errorText(reason)); }
    };
    void poll();
    return () => { active = false; abort.abort(); clearTimeout(timer); };
  }, [api, exportJob]);

  const navigate = (action: () => void) => {
    if (dirty) setPendingNavigation(() => action); else action();
  };
  const chooseFamily = (family: FurnitureFamily) => navigate(() => {
    const next = newFurnitureWorkspace(family);
    resetInputDrafts();
    update(next); setBaseline(fingerprint(next)); setProjectId(undefined); setRevision(0);
    setHistory({ items: [], next_offset: null }); setName(defaultProjectNames[family]);
    setDrawersOpen(false); setSelectedPart(undefined);
  });
  const changeDimension = (key: string, value: number) => {
    if (!Number.isSafeInteger(value)) return;
    clearInputError(`carcass.${key}`);
    const nextIntent = { ...intent, [key]: value };
    if (intent.top_shape === "round" && (key === "width_um" || key === "depth_um")) {
      nextIntent.width_um = value;
      nextIntent.depth_um = value;
    }
    if (key === "drawer_count") {
      const rows = Math.floor(value / (intent.drawer_columns ?? 1));
      nextIntent.row_front_heights_um = (intent.row_front_heights_um ?? []).slice(0, Math.max(0, rows - 1));
    }
    update({ ...workspace, design: { ...workspace.design, intent: nextIntent } });
  };
  const usesBookcaseCarcass = intent.family === "shelving" || intent.family === "chest_of_drawers";
  const envelopeRange = (key: string) => {
    if (usesBookcaseCarcass) {
      if (key === "width_um") return DESIGN_CONSTRAINTS.widthMm;
      if (key === "height_um") return DESIGN_CONSTRAINTS.heightMm;
      if (key === "depth_um") return DESIGN_CONSTRAINTS.depthMm;
    }
    return undefined;
  };
  const changeMillimetres = (key: string, raw: string) => {
    const range = envelopeRange(key);
    try {
      const value = exactMillimetreTextToMicrometres(raw, { maximumUm: 6_000_000 });
      if (range && (value < range.minimum * 1000 || value > range.maximum * 1000)) {
        throw new Error(`Ange ett mått mellan ${range.minimum} och ${range.maximum} mm.`);
      }
      changeDimension(key, value);
    }
    catch (reason) { inputError(errorText(reason), `carcass.${key}`, raw); }
  };
  const openProject = (id: string) => navigate(() => {
    setBusy(true); const epoch = ++mutationEpoch.current;
    void Promise.all([api.loadFurnitureDraft(id), api.furnitureHistory(id)]).then(([draft, history]) => {
      if (epoch !== mutationEpoch.current) return;
      if (!draft.workspace) throw new Error("Projektet saknar ett möbelutkast.");
      resetInputDrafts(); update(draft.workspace); setBaseline(fingerprint(draft.workspace)); setProjectId(id);
      setRevision(draft.revision); setPreview(draft.preview ?? undefined); setHistory(history);
      setName(projects.find(p => p.id === id)?.name ?? "Min möbel");
      setDrawersOpen(false); setSelectedPart(undefined);
    }).catch(reason => setError(errorText(reason))).finally(() => setBusy(false));
  });
  const openedInitialProject = useRef<string | undefined>(undefined);
  useEffect(() => {
    if (!initialProject || openedInitialProject.current === initialProject || !projects.some(p => p.id===initialProject)) return;
    openedInitialProject.current = initialProject;
    openProject(initialProject);
  });
  const save = async () => {
    if (invalidInput || profileDirty) return;
    setBusy(true); setError(undefined);
    try {
      const created = projectId ? undefined : await api.createFurnitureProject(name.trim(), workspace);
      const id = created?.project.id ?? projectId!;
      const saved = created ? created.draft : await api.saveFurnitureDraft(id, revision, workspace);
      if (created) { setProjectId(id); setProjects(items => [...items, created.project]); }
      if (!saved.workspace) throw new Error("Servern returnerade inget sparat utkast.");
      update(saved.workspace); setBaseline(fingerprint(saved.workspace)); setRevision(saved.revision);
      setPreview(saved.preview ?? undefined); setNotice(`Revision ${saved.revision} är sparad.`);
      setHistory(await api.furnitureHistory(id));
    } catch (reason) { setError(errorText(reason)); }
    finally { setBusy(false); }
  };
  const exportDrawings = async (workshop = false) => {
    if (!projectId || !preview || dirty || exceedsExportLimit || mode === "without") return;
    setBusy(true); setExportJob(undefined); setDownload(undefined); setExportMessage(undefined);
    const epoch = ++mutationEpoch.current;
    try {
      const result = workshop
        ? await api.requestFurnitureExport(projectId, revision, preview.design.design_hash, "workshop_drawings")
        : await api.requestFurnitureExport(projectId, revision, preview.design.design_hash);
      if (epoch !== mutationEpoch.current) return;
      setExportJob({ id: result.job_id, project: projectId, revision, hash: preview.design.design_hash, workshop });
    } catch (reason) { if (epoch === mutationEpoch.current) setExportMessage(errorText(reason)); }
    finally { setBusy(false); }
  };
  const importWorkspace = async (file?: File, example = walnutExample as unknown as FurnitureWorkspace) => {
    setBusy(true); const epoch = ++mutationEpoch.current;
    try {
      if (file && file.size > 256 * 1024) throw new Error("Arbetsfilen får vara högst 256 kB.");
      const document = (file ? JSON.parse(await file.text()) : example) as FurnitureWorkspace;
      const proposed = { ...document, design: { ...document.design, design_id: "furniture", revision: 1 } };
      const checked = await api.previewFurniture(proposed);
      if (epoch !== mutationEpoch.current) return;
      resetInputDrafts(); update(checked.workspace); setBaseline(""); setProjectId(undefined); setRevision(0);
      setPreview(checked); setHistory({ items: [], next_offset: null });
      setName(file ? file.name.replace(/\.json$/i, "").slice(0, 180) : example.design.design_id === cabinetExample.design.design_id
        ? "Valnötsbokhylla med sex luckor" : example.design.design_id === customerBookcase.design.design_id ? "Öppen kundbokhylla i valnöt" : "Hyllstomme i valnöt");
      setSelectedPart(undefined); setDrawersOpen(false);
      setNotice("Arbetsfilen har kontrollerats. Spara som ett nytt projekt för att skapa underlag.");
    } catch (reason) { setError(errorText(reason)); }
    finally { setBusy(false); }
  };
  const exportWorkspace = () => {
    if (profileDirty || invalidInput) return;
    const url = URL.createObjectURL(new Blob([JSON.stringify(workspace, null, 2)+"\n"], { type: "application/json" }));
    const link = document.createElement("a"); link.href = url;
    link.download = `custombuild-${intent.family}-revision-${revision || 1}.json`; link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1_000);
  };
  const viewerParts = useMemo(() => preview ? furnitureViewerParts(preview, drawersOpen) : [], [preview, drawersOpen]);

  if (productionOpen && preview && projectId && !dirty) {
    return <FurnitureProduction api={api} principal={principal} workspace={workspace}
      designHash={preview.design.design_hash} projectName={name} onClose={() => setProductionOpen(false)} />;
  }

  return <>
    <section className={styles.titleRow}>
      <div><p className={styles.eyebrow}>Din design · {revision ? `senast sparad revision ${revision}` : "nytt utkast"}</p>
        <h1>{FURNITURE_FAMILY_LABELS[intent.family]}</h1><p>Ändra formen. Välj material och tillverkning separat.</p></div>
      <div className={styles.projectActions}>
        <label>Läs arbetsfil (JSON)<input type="file" accept=".json,application/json" disabled={busy || !mayEdit}
          onChange={e => { const file = e.target.files?.[0]; e.target.value = "";
            if (file) navigate(() => { void importWorkspace(file); }); }} /></label>
        {intent.family === "shelving" ? <button disabled={busy || !mayEdit}
          onClick={() => navigate(() => { void importWorkspace(undefined, customerBookcase as FurnitureWorkspace); })}>
          Öppna kundbokhylla 4340 × 2540 × 280 · öppna hyllor
        </button> : null}
        {intent.family === "shelving" && <button disabled={busy || !mayEdit}
          onClick={() => navigate(() => { void importWorkspace(undefined, cabinetExample as FurnitureWorkspace); })}>
          Öppna valnötsbokhylla med sex gångjärnsluckor · J95 och GN 970
        </button>}
        <button disabled={busy || !mayEdit} onClick={() => navigate(() => { void importWorkspace(); })}>
          Öppna valnötsexempel
        </button>
        <button disabled={busy || invalidInput || profileDirty || mode === "without"} onClick={exportWorkspace}>Spara arbetsfil</button>
        <label>Öppna projekt<select aria-label="Öppna möbelprojekt" value={projectId ?? ""}
          disabled={busy} onChange={e => { if (e.target.value) openProject(e.target.value); }}>
          <option value="">Ny design</option>{projects.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}
        </select></label>
        <label>Projektnamn<input value={name} maxLength={180} disabled={Boolean(projectId) || busy || !mayEdit}
          onChange={e => setName(e.target.value)} /></label>
        <button className={styles.primary} disabled={!mayEdit || busy || invalidInput || profileDirty || !name.trim() || mode === "without"}
          onClick={() => { void save(); }}>{busy ? "Arbetar…" : "Spara revision"}</button>
      </div>
    </section>
    {pendingNavigation ? <section role="alertdialog" aria-label="Osparad design" className={styles.notice}>
      <p>{profileDirty
        ? "Du har ett profilförslag som inte är tillämpat. Gå tillbaka, använd profilbytet och spara revisionen för att behålla det."
        : "Du har osparade ändringar. Spara revisionen för att behålla dem."}</p>
      <button onClick={() => setPendingNavigation(null)}>Tillbaka</button>
      <button onClick={() => { pendingNavigation(); setPendingNavigation(null); }}>Fortsätt utan att spara</button>
    </section> : null}
    {error ? <p role="alert" className={styles.error}>{error}</p> : null}
    {Object.entries(inputErrors).map(([field, { message }]) => <p key={field} role="alert" className={styles.error}>{message}</p>)}
    {notice ? <p role="status" className={styles.notice}>{notice}</p> : null}
    {profileDirty ? <p role="status" className={styles.notice}>
      Kontrollera och använd profilbytet, eller återställ profilförslaget, innan du ändrar formen, sparar eller skapar underlag.
    </p> : null}
    <div className={styles.layout}>
      <aside className={styles.controls}>
        <h2>Form och funktion</h2>
        <label>Möbeltyp<select aria-label="Möbeltyp" value={intent.family} disabled={busy || !mayEdit}
          onChange={e => chooseFamily(e.target.value as FurnitureFamily)}>
          {Object.entries(FURNITURE_FAMILY_LABELS).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
        </select></label>
        <fieldset disabled={busy || !mayEdit || profileDirty}><legend>Stommått i millimeter</legend>
          {(intent.family === "dining_table" && intent.top_shape === "round"
            ? [["width_um", "Diameter"], ["height_um", "Höjd"]] as const
            : [["width_um", "Bredd"], ["height_um", "Höjd"], ["depth_um", "Djup"]] as const
          ).map(([key, label]) =>
            <label key={key}>{label}<input aria-label={`${label} (mm)`} type="number" step="0.001"
              min={envelopeRange(key)?.minimum ?? 0.001} max={envelopeRange(key)?.maximum ?? 6000}
              value={inputErrors[`carcass.${key}`]?.raw ?? intent[key] / 1_000} onChange={e => changeMillimetres(key, e.target.value)} /></label>)}
          <FurnitureFamilyControls intent={intent} onError={inputError} update={(patch, field) => updateInput(
            { ...workspace, design: { ...workspace.design, intent: { ...intent, ...patch } } },
            field ? `family.${field}` : "family",
          )} />
          {intent.family === "table" ? <>
            <label>Gavelns indrag (mm)<input type="number" step="1" min="0" value={inputErrors["carcass.end_inset_um"]?.raw ?? (intent.end_inset_um ?? 0)/1_000}
              onChange={e => changeMillimetres("end_inset_um", e.target.value)} /></label>
            <label>Sargens höjd (mm)<input type="number" step="1" min="40" max="300" value={inputErrors["carcass.stretcher_height_um"]?.raw ?? (intent.stretcher_height_um ?? 0)/1_000}
              onChange={e => changeMillimetres("stretcher_height_um", e.target.value)} /></label>
          </> : intent.family === "chest_of_drawers" ? <>
            <label>Antal lådor<input type="number" min="1" max="8" value={intent.drawer_count}
              onChange={e => changeDimension("drawer_count", Number(e.target.value))} /></label>
            <label>Frontspel (mm)<input type="number" min="1" max="10" step="0.1" value={inputErrors["carcass.front_gap_um"]?.raw ?? (intent.front_gap_um ?? 0)/1_000}
              onChange={e => changeMillimetres("front_gap_um", e.target.value)} /></label>
          </> : intent.family==="shelving" ? <>
            <label>Hyllrader<input type="number" min="0" max="40" value={intent.shelf_count}
              onChange={e => changeDimension("shelf_count", Number(e.target.value))} /></label>
            <label>Avdelare<input type="number" min="0" max="16" value={intent.divider_count}
              onChange={e => changeDimension("divider_count", Number(e.target.value))} /></label>
          </> : null}
          <ShelvingLayoutEditor key={`layout-${projectId}-${revision}-${inputEpoch}`} workspace={workspace} onChange={updateInput} onError={inputError} />
          <InstallationEditor preview={preview} workspace={workspace} onChange={updateInput} onError={inputError} />
          {intent.family === "shelving" ? <label>Hur anges hyllasten?<select value={intent.shelf_load_basis ?? "per_row"}
            onChange={e => updateInput({ ...workspace, design: { ...workspace.design, intent: {
              ...intent, shelf_load_basis: e.target.value as "per_row" | "per_metre",
              shelf_load_per_metre_n: intent.shelf_load_per_metre_n ?? Math.ceil((intent.shelf_load_n ?? 0)*1_000_000/intent.width_um),
            } } }, "shelf-load")}>
            <option value="per_row">Total last per hel hyllrad</option>
            <option value="per_metre">Last per meter hyllrad</option>
          </select></label> : null}
          <label>{loadInput.label}
            <input type="number" min="0" max="500" step="0.1"
              value={inputErrors["shelf-load"]?.raw ?? (loadN == null ? "" : (loadN / 9.80665).toFixed(1))}
              onChange={e => {
                if (!e.target.value.trim()) {
                  inputError("Ange önskad last. Skriv 0 för noll nyttolast.", "shelf-load", "");
                  return;
                }
                const newtons = Math.round(e.target.valueAsNumber * 9.80665);
                if (Number.isSafeInteger(newtons)) updateInput({ ...workspace, design: {
                  ...workspace.design, intent: { ...intent, [loadInput.field]: newtons },
                } }, "shelf-load");
              }} /></label>
          {intent.family === "shelving" ? <p>Ange jämnt fördelad nyttig last. Radens last fördelas mellan facken efter deras bredd. Hyllornas egenvikt räknas till separat.
            {preview?.workshop_handoff?.shelf_load ? ` Beräknad last per hel rad: ${(preview.workshop_handoff.shelf_load.total_row_load_n/9.80665).toFixed(1)} kg.` : ""}
            {intent.base_doors ? " Last på mellanbottnens ovansida och på underskåpens bottnar kräver egna lastfall." : ""}
            {loadInput.field === "shelf_load_per_metre_n" ? " Lasten räknas om när stommens bredd ändras." : " Angiven vikt gäller hela raden, inte varje fack."}</p> : null}
        </fieldset>
      </aside>
      <section className={styles.model} aria-label="Möbelns förhandsvisning">
        <div className={styles.viewerToolbar}><strong>{preview ? `${preview.design.parts.length} delar` : "Beräknar…"}</strong>
          <button aria-pressed={exploded} onClick={() => setExploded(v => !v)}>Sprängvy</button>
          {intent.family === "chest_of_drawers" ? <button aria-pressed={drawersOpen}
            onClick={() => setDrawersOpen(v => !v)}>{drawersOpen ? "Stäng lådorna" : "Öppna lådorna"}</button> : null}
        </div>
        <div className={styles.canvas}>
          {preview ? <Viewer drillMarkers={boreOverlay?.key===partKey && mode!=="without" ? boreOverlay.markers : undefined} parts={visibleAssembly(viewerParts, selectedPart, mode)} designSize={{ widthMm: intent.width_um/1_000,
            heightMm: intent.height_um/1_000, depthMm: intent.depth_um/1_000 }}
            viewMode="perspective" exploded={exploded} transparent={false} isolateSelection={false}
            selectedPartId={selectedPart} onSelectPart={id => {
              const fitting = viewerParts.find(part => part.part_id === id)?.fitting_part_ids;
              selectPart(fitting?.[0] ?? id);
            }} presentation="studio" />
            : <p role="status">{error ? "Kontrollera måtten för att visa möbeln." : "Räknar om delarna…"}</p>}
        </div>
        {preview && <label>Granska en del <select aria-label="Granska en del" value={selectedPart ?? ""}
          onChange={e => selectPart(e.target.value || undefined)}>
          <option value="">Välj i modellen eller listan</option>
          {preview.design.parts.map(p => <option key={p.part_id} value={p.part_id}>{p.semantic_key}</option>)}
        </select></label>}
        {preview && selectedPart && preview.design.parts.some(p => p.part_id === selectedPart) &&
          <AssemblyPartReview key={partKey} onInspection={showInspectedBores} load={loadPart} mode={mode}
            changeMode={next => setInspectionView({ key: partKey, mode: next })}
            selectMate={selectPart} />}
        <p className={styles.caption}>3D-vyn visar delarnas placering. Bearbetningsdetaljer finns i delritningarna.</p>
      </section>
      <aside className={styles.profiles}>
        <h2>Material, beslag och verkstad</h2>
        <p>Du kan spara designen innan du väljer verkstad.</p>
        {catalog ? <ProfileEditor key={`${fingerprint(workspace)}-${inputEpoch}`}
          api={api} workspace={workspace} catalog={catalog} disabled={busy || !mayEdit}
          onApply={update} onDirtyChange={profileDirtyChanged} /> : <p>Läser profiler…</p>}
      </aside>
    </div>
    <section className={styles.review}>
      <div><h2>Kontroll och underlag</h2>
        <p>{intent.family === "shelving"
          ? "Spara din revision och skapa granskningspaketet för verkstaden utan maskinval. Det innehåller CAD, bearbetningsmått och monteringssteg."
          : "Designunderlag för granskning. Skärande CAM kräver verifierade beslag, konstruktion och maskin."}</p>
        {preview ? <p>{(preview.design.total_weight_g/1_000).toFixed(1)} kg beräknad bruttovikt · {dirty ? "Osparade ändringar" : revision ? "Sparad revision" : "Nytt utkast"}</p> : null}
      </div>
      {intent.family === "shelving" ? <div>
        <button className={styles.primary} disabled={mode === "without" || busy || dirty || solidWood || !projectId || !preview || !workspace.manufacturing
          || preview.workshop_handoff?.dimensions.state === "requires_resolution"}
          onClick={() => setProductionOpen(true)}>Förbered tillverkning</button>
        <p>{solidWood ? "Massiv valnöt kan exporteras som granskningspaket. Fuktrörelse och förband behöver granskas före tillverkning." : profileDirty ? "Använd eller återställ profilförslaget först." : dirty || !revision ? "Spara möbeln först." : !workspace.manufacturing
          ? "Välj och spara en planeringsprofil för att börja bereda. Verklig verkstad kan väljas senare."
          : preview?.workshop_handoff?.dimensions.state === "requires_resolution"
            ? "Kundmått och listkonstruktion behöver lösas innan tillverkningsberedningen öppnas."
            : "Öppna råmaterial, nesting, foggranskning och maskinens CAM-flöde för den sparade möbeln."}</p>
      </div> : null}
      {exceedsExportLimit ? <p role="status">Granskningspaketet stöder högst 128 delar. Dela upp designen före export.</p> : null}
      <button className={styles.primary} disabled={mode === "without" || !mayEdit || busy || dirty || !projectId || !preview || exceedsExportLimit}
        onClick={() => { void exportDrawings(); }}>Skapa granskningspaket</button>
      {intent.family === "shelving" && !!rearOpenings?.length && <div>
        <h3>Ryggens täckning</h3>
        {(["upper", "base"] as const).map(zone => {
          const bays = rearOpenings.filter(opening => opening.zone === zone);
          if (!bays.length) return null;
          const labels = {covered: "helt täckta", partial: "delvis täckta", open: "öppna bakåt"};
          const summary = (Object.keys(labels) as (keyof typeof labels)[]).map(state => {
            const count = bays.filter(bay => bay.state === state).length;
            return count ? `${count} ${labels[state]}` : null;
          }).filter(Boolean).join(", ");
          return <p key={zone}>{zone === "upper" ? "Hyllfacken" : "Underskåpen"} · {summary}</p>;
        })}
      </div>}
      {solidWood && intent.family === "shelving" && !!longestBlanks?.length && carcassStock && <p>
        För de längsta delarna behövs {longestBlanks.length} obrutna ämnen på {micrometresToMillimetreText(carcassStock.minimum_along_grain_um)} mm längs fibern. Verkstadens kapmån per kant tillkommer.
        Kontrollera tillgången i vald batch.
      </p>}
      {intent.family === "shelving" && (intent.trial_angle || intent.base_doors)
        && !dirty && projectId && preview && revision > 0 && mode !== "without" ?
        <BookcaseWorkshopOrder key={`${projectId}:${revision}:${preview.design.design_hash}`} api={api}
          project={projectId} revision={revision} hash={preview.design.design_hash}
          disabled={!mayEdit || busy || exceedsExportLimit} onOrder={() => { void exportDrawings(true); }} /> : null}
      {exportMessage ? <p role="status">{exportMessage}</p> : null}
      {preview?.workshop_handoff?.dimensions.standing_assembly ? <div>
        <h3>Stående montering på plats</h3>
        <p>Trädelarna behöver {preview.workshop_handoff.dimensions.standing_assembly.minimum_height_from_base_um / 1_000} mm över stommens botten och {preview.workshop_handoff.dimensions.standing_assembly.minimum_front_space_um / 1_000} mm framför stommen. Arbetsutrymme tillkommer.</p>
        {preview.workshop_handoff.dimensions.standing_assembly.envelope_top_margin_um != null ?
          <p>Beräknad höjdmarginal inom kundmåttet: {preview.workshop_handoff.dimensions.standing_assembly.envelope_top_margin_um / 1000} mm.</p> : null}
        {preview.workshop_handoff.dimensions.standing_assembly.walls.length > 0 && (
          <table aria-label="Reserverade och uppmätta väggavstånd">
            <thead><tr><th>Vägg</th><th>Reserverat</th><th>Uppmätt</th><th>Krävs</th></tr></thead>
            <tbody>{preview.workshop_handoff.dimensions.standing_assembly.walls.map(wall => (
              <tr key={wall.wall}>
                <th scope="row">{{left:"Vänster",right:"Höger",rear:"Bakre"}[wall.wall]}</th>
                <td>{wall.reserved_um == null ? "Ej angivet" : micrometresToMillimetreText(wall.reserved_um)+" mm"}</td>
                <td>{wall.measured_distance_um == null ? "Ej uppmätt" : micrometresToMillimetreText(wall.measured_distance_um)+" mm"}</td>
                <td>{wall.required_reservation_um == null ? "Ej beräknat" : micrometresToMillimetreText(wall.required_reservation_um)+" mm"}</td>
              </tr>
            ))}</tbody>
          </table>
        )}
        {preview.workshop_handoff.dimensions.standing_assembly.issues.map(issue =>
          <p key={issue.code}>{issue.message}</p>)}
      </div> : null}
      {download?.kind === "review" && !dirty && preview && mode !== "without" ?
        <a href={download.url} download={download.name}>Hämta STEP, GLB, DXF, delritningar och kaplista · revision {download.revision}</a> : null}
      {download?.kind === "workshop" && exportJob && !dirty && preview && mode !== "without" ?
        <WorkshopDrawingsDownload key={exportJob.id} api={api} project={exportJob.project}
          revision={exportJob.revision} hash={exportJob.hash} artifact={download.artifact} /> : null}
      {intent.family === "shelving" && preview ? <FurnitureShelfSuggestionPanel
        key={`${fingerprint(workspace)}-${inputEpoch}`} api={api} workspace={workspace}
        designHash={preview.design.design_hash} disabled={busy || invalidInput || profileDirty || !mayEdit}
        onApply={next => { update(next); setNotice("Fackindelningen är ändrad. Granska möbeln och spara en ny revision."); }} /> : null}
      {intent.family === "shelving" && preview ? <FurnitureModulePlanningPanel
        key={`modules-${fingerprint(workspace)}-${inputEpoch}`} api={api} workspace={workspace}
        designHash={preview.design.design_hash} disabled={busy || invalidInput || profileDirty || !mayEdit}
      /> : null}
      <div className={styles.rules}>{preview?.rules.evaluations.map(rule => <details key={rule.rule_id}>
        <summary><span className={rule.status === "PASS" ? styles.pass : rule.status === "BLOCK" ? styles.blocked : styles.requiresReview}>
          {rule.status === "PASS" ? "Kontrollerat" : rule.status === "BLOCK" ? "Blockerar tillverkning" : "Behöver granskas"}</span>{rule.title}</summary>
        <FurnitureRuleValues rule={rule} />
        <p>{rule.detail}</p>
      </details>)}</div>
      {preview?.manufacturing.issues.map((issue, index) => <p className={styles.error} key={`${issue.code}-${index}`}>{issue.message}</p>)}
      {preview ? <><FurnitureStockPlan manufacturing={preview.manufacturing} />
        <FurnitureStockRequirements preview={preview} /></> : null}
    </section>
    {history.items.length ? <section className={styles.history}>
      <h2>Sparade revisioner</h2><p>Öppna en tidigare design och spara fortsatta ändringar som en ny revision.</p>
      {history.items.map(item => <button key={item.id} disabled={busy || !mayEdit} onClick={() => navigate(() => {
        resetInputDrafts(); update(item.workspace); setNotice(`Revision ${item.revision} öppnad. Nästa sparning skapar en ny revision.`);
      })}>Revision {item.revision} · {new Date(item.created_at).toLocaleString("sv-SE")}</button>)}
      {history.next_offset !== null && projectId ? <button onClick={() => {
        void api.furnitureHistory(projectId, history.next_offset ?? 0).then(next => setHistory(previous => ({
          items: [...previous.items, ...next.items], next_offset: next.next_offset,
        }))).catch(reason => setError(errorText(reason)));
      }}>Visa äldre revisioner</button> : null}
    </section> : null}
  </>;
}

function ProfileEditor({ api, workspace, catalog, disabled, onApply, onDirtyChange }: {
  api: CustombuildApiClient; workspace: FurnitureWorkspace; catalog: FurnitureCatalog;
  disabled: boolean; onApply: (next: FurnitureWorkspace) => void; onDirtyChange: (dirty: boolean) => void;
}) {
  const [proposed, setProposed] = useState(workspace);
  const [comparison, setComparison] = useState<FurnitureProfileComparison>();
  const [error, setError] = useState<string>();
  const [inputErrors, setInputErrors] = useState<Record<string, string>>({});
  const [inputDrafts, setInputDrafts] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const epoch = useRef(0);
  const invalidInput = Object.keys(inputErrors).length > 0;
  const changed = fingerprint(workspace) !== fingerprint(proposed);
  const dirty = changed || invalidInput;
  useEffect(() => { onDirtyChange(dirty); }, [dirty, onDirtyChange]);
  const change = (next: FurnitureWorkspace, field?: string) => {
    epoch.current += 1; setProposed(next); setComparison(undefined); setError(undefined); setBusy(false);
    if (field) {
      const keepOtherFields = (previous: Record<string, string>) => Object.fromEntries(Object.entries(previous)
        .filter(([key]) => key !== field && !key.startsWith(`${field}.`)));
      setInputErrors(keepOtherFields); setInputDrafts(keepOtherFields);
    }
  };
  const inputError = (field: string, reason: unknown, raw: string) => {
    epoch.current += 1; setBusy(false); setComparison(undefined);
    setInputErrors(previous => ({ ...previous, [field]: errorText(reason) }));
    setInputDrafts(previous => ({ ...previous, [field]: raw }));
  };
  const withMillimetres = (field: string, raw: string, apply: (value: number) => FurnitureWorkspace) => {
    try { change(apply(exactMillimetreTextToMicrometres(raw, { minimumUm: 1, maximumUm: 6_000_000 })), field); }
    catch (reason) { inputError(field, reason, raw); }
  };
  const check = async (event: FormEvent) => {
    event.preventDefault();
    if (invalidInput || !changed || disabled || busy) return;
    const currentEpoch = ++epoch.current;
    setBusy(true); setError(undefined);
    try {
      const result = await api.compareFurnitureProfiles(workspace, proposed);
      if (epoch.current === currentEpoch) setComparison(result);
    } catch (reason) { if (epoch.current === currentEpoch) setError(errorText(reason)); }
    finally { if (epoch.current === currentEpoch) setBusy(false); }
  };
  return <form onSubmit={event => { void check(event); }}>
    <fieldset disabled={disabled}><legend>Jämför ett profilbyte</legend>
      {(["material", ...(["shelving","chest_of_drawers"].includes(workspace.design.intent.family) ? ["back_material"] : [])] as ("material" | "back_material")[]).map(key => <div key={key}>
        <label>{key === "material" ? "Skivmaterial" : "Rygg och lådbotten"}<select value={proposed.design[key].material_id}
          onChange={e => {
            const material = catalog.materials.find(item => item.material_id === e.target.value);
            if (!material) return;
            change({ ...proposed, design: { ...proposed.design, [key]: { ...proposed.design[key],
              material_id: material.material_id, version: material.version,
              measured_thickness_um: material.nominal_thickness_um, batch_id: null } } }, key);
          }}>{catalog.materials.filter(m => m.nominal_thickness_um === (key === "material" ? 18_000 : 6_000))
            .map(m => <option key={m.material_id} value={m.material_id}>{m.name}</option>)}</select></label>
        {proposed.design[key].material_id === "solid-walnut" ? <p>
          Profilen avser amerikansk svartvalnöt, 17–19 mm. Ange ämnets råformat och fiberriktning.
          Rygg och lådbotten har egna materialval.
        </p> : null}
        <label>{key === "material" ? "Uppmätt skivtjocklek (mm)" : "Uppmätt rygg-/bottentjocklek (mm)"}
          <input type="number" min="1" step="0.001" value={inputDrafts[`${key}.thickness`] ?? proposed.design[key].measured_thickness_um/1_000}
            onChange={e => withMillimetres(`${key}.thickness`, e.target.value, value => ({ ...proposed, design: { ...proposed.design, [key]: { ...proposed.design[key],
              measured_thickness_um: value } } }))} /></label>
        <label>Batch-ID <span>{proposed.design.intent.family === "shelving" ? "(krävs för verkstadsritningar)" : "(valfritt)"}</span><input maxLength={80} value={proposed.design[key].batch_id ?? ""}
          onChange={e => change({ ...proposed, design: { ...proposed.design, [key]: { ...proposed.design[key],
            batch_id: e.target.value || null } } })} /></label>
      </div>)}
      {workspace.design.hardware ? <label>Beslagslayout<select value={proposed.design.hardware?.catalog_id}
        onChange={e => {
          const hardware = catalog.hardware.find(h => h.catalog_id === e.target.value);
          if (hardware) change({ ...proposed, design: { ...proposed.design,
            hardware: { catalog_id: hardware.catalog_id, version: hardware.version } } });
        }}>{catalog.hardware.filter(h => h.family === workspace.design.intent.family)
          .map(h => <option key={h.catalog_id} value={h.catalog_id}>{h.name}</option>)}</select></label> : null}
      <label>Tillverkningsprofil<select value={proposed.manufacturing?.machine_profile_id ?? ""}
        onChange={e => {
          const machine = catalog.machines.find(m => m.profile_id === e.target.value);
          change({ ...proposed, manufacturing: machine ? { ...(proposed.manufacturing ?? {
            stock_width_um: 1_220_000, stock_height_um: 2_440_000, stock_grain_axis: null }),
            machine_profile_id: machine.profile_id, machine_profile_version: machine.version } : null },
          machine && proposed.manufacturing ? undefined : "manufacturing");
        }}><option value="">Välj verkstad senare</option>{catalog.machines.map(m =>
          <option key={m.profile_id} value={m.profile_id}>{m.name} · referensprofil</option>)}</select></label>
      <FurnitureStockEditor workspace={proposed} inputDrafts={inputDrafts}
        onChange={(manufacturing, field) => change({ ...proposed, manufacturing }, field)}
        onInputError={inputError} />
      <button type="submit" disabled={busy || invalidInput || !changed}>
        {busy ? "Kontrollerar…" : "Kontrollera profilbyte"}</button>
    </fieldset>
    {dirty ? <button type="button" disabled={disabled} onClick={() => {
      change(workspace); setInputErrors({}); setInputDrafts({});
    }}>Återställ profilförslag</button> : null}
    {Object.entries(inputErrors).map(([field, message]) => <p key={field} role="alert" className={styles.error}>{message}</p>)}
    {error ? <p role="alert" className={styles.error}>{error}</p> : null}
    {comparison ? <div className={styles.proposal} aria-live="polite">
      <strong>{comparison.can_apply ? "Konsekvenser av profilbytet" : "Profilen fungerar inte med designen"}</strong>
      <p>{comparison.message}</p>
      {comparison.can_apply ? <><p>{comparison.changed_part_ids?.length ?? 0} delar räknas om. Yttermåtten behålls.</p>
        <p>{comparison.invalidated_reviews.includes("construction") ? "Konstruktion och tillverkning behöver granskas på nytt."
          : comparison.invalidated_reviews.length ? "Tillverkningen behöver beredas och granskas på nytt." : "Inga tillverkningsberoenden ändras."}</p>
        {comparison.proposed?.manufacturing.issues.map((issue, i) => <p key={i}>{issue.message}</p>)}
        {comparison.proposed ? <FurnitureStockPlan manufacturing={comparison.proposed.manufacturing} /> : null}
        <button type="button" className={styles.primary} disabled={disabled}
          onClick={() => {
            if (comparison.proposed) {
              change(comparison.proposed.workspace); setInputErrors({}); setInputDrafts({});
              onApply(comparison.proposed.workspace);
            }
          }}>Använd profilbytet i designen</button>
      </> : null}
    </div> : null}
  </form>;
}
