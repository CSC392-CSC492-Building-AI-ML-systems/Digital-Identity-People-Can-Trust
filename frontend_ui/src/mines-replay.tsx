import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { MinesGameView } from './mines-game';
import { Button } from './components/ui/button';
import { parseJsonl, replayFrame, sampleAt, sourceTile,
  type Box, type ReplayData, type ReplaySession, type ReplaySample, type ReplayAction, type ReplayOperator } from './mines-replay-model';

const clamp = (n: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, n));
const sameBox = (box: DOMRect): Box => ({ x: box.left, y: box.top, width: box.width, height: box.height });

/** Fit old schematic paths onto the real game's target positions for inspection. */
function projectCursor(data: ReplayData, elapsed: number, root: HTMLElement, size: number) {
  const sample = sampleAt(data.samples, elapsed);
  if (!sample) return null;
  const clicks = data.actions.filter((action) => action.event === 'click');
  const nextIndex = clicks.findIndex((click) => click.t_ms >= elapsed);
  const next = nextIndex < 0 ? clicks.at(-1) : clicks[nextIndex];
  const previous = nextIndex <= 0 ? undefined : clicks[nextIndex - 1];
  const game = root.querySelector('[data-mines-game]')?.getBoundingClientRect();
  if (!game) return null;

  function targetPoint(action: ReplayAction | undefined) {
    if (!action || action.x === undefined || action.y === undefined) return null;
    const tile = /^tile_(\d+)$/.exec(action.target ?? '');
    let source: Box | undefined, destination: Element | null = null;
    if (tile) {
      const index = Number(tile[1]);
      const start = data.actions.find((a) => a.event === 'round_started' && a.round === action.round);
      source = sourceTile(data.session, index, start?.grid_size ?? size);
      destination = root.querySelector(`[data-mines-tile="${Math.min(index, size - 1)}"]`);
    } else if (action.target === 'board_gap') {
      source = data.session.layout.board; destination = root.querySelector('[data-mines-board]');
    } else {
      const selector = action.target === 'bet' ? '[data-mines-action="bet-amount"]'
        : action.target === 'dismiss' ? '[data-mines-action="place-bet"]'
          : '[data-mines-action="cash-out"], [data-mines-action="place-bet"]';
      source = data.session.layout[action.target ?? 'play'];
      destination = root.querySelector(selector);
    }
    if (!source || !destination) return null;
    const actual = sameBox(destination.getBoundingClientRect());
    return { source: { x: action.x, y: action.y }, actual: {
      x: actual.x + clamp((action.x - source.x) / source.width, 0, 1) * actual.width,
      y: actual.y + clamp((action.y - source.y) / source.height, 0, 1) * actual.height,
    } };
  }
  const end = targetPoint(next);
  const beginning = targetPoint(previous);
  const source = data.session.layout.game;
  const fallback = (p: { x: number; y: number }) => ({
    x: game.left + (p.x - source.x) / source.width * game.width,
    y: game.top + (p.y - source.y) / source.height * game.height,
  });
  const start = beginning ?? { source: data.samples[0], actual: fallback(data.samples[0]) };
  let mapped = fallback(sample);
  if (end) {
    const dx = end.source.x - start.source.x, dy = end.source.y - start.source.y;
    const u = clamp(((sample.x - start.source.x) * dx + (sample.y - start.source.y) * dy) / (dx * dx + dy * dy || 1), 0, 1);
    mapped = {
      x: sample.x + (1 - u) * (start.actual.x - start.source.x) + u * (end.actual.x - end.source.x),
      y: sample.y + (1 - u) * (start.actual.y - start.source.y) + u * (end.actual.y - end.source.y),
    };
  }
  return { x: clamp(mapped.x, game.left, game.right), y: clamp(mapped.y, game.top, game.bottom),
    clicked: clicks.some((click) => elapsed >= click.t_ms && elapsed - click.t_ms < 180) };
}

async function fetchRows<T>(endpoint: string, dataset = 'dataset'): Promise<T[]> {
  const response = await fetch(`/__mines-dataset/${endpoint}?dataset=${encodeURIComponent(dataset)}`);
  if (!response.ok) throw new Error('Could not load the local dataset. Choose a dataset folder below, or check dataset_tools/output/dataset and restart Vite.');
  return parseJsonl<T>(await response.text());
}

async function readSessionFiles(files: File[], session: ReplaySession): Promise<ReplayData> {
  const sampleFile = files.find((file) => file.name === `${session.session_id}.jsonl.gz`);
  const matching = files.filter((file) => file.name === `${session.session_id}.jsonl`);
  if (!sampleFile) throw new Error('No compressed samples file found for this session.');
  const sampleText = await new Response(sampleFile.stream().pipeThrough(new DecompressionStream('gzip'))).text();
  const rows = await Promise.all(matching.map(async (file) => parseJsonl<ReplayAction & ReplayOperator>(await file.text())));
  const actions = rows.find((items) => items.some((row) => row.event === 'session_start'));
  const labels = rows.find((items) => items.some((row) => row.event === 'operator_start')) ?? [];
  if (!actions) throw new Error('No matching actions file found in the selected dataset folder.');
  const samples = parseJsonl<ReplaySample>(sampleText);
  if (!samples.length || !actions.length) throw new Error('This session has no samples or actions.');
  return { session, samples, actions, labels };
}

function RecordedStage({ data, elapsed }: { data: ReplayData; elapsed: number }) {
  const stage = useRef<HTMLDivElement>(null);
  const [frameDocument, setFrameDocument] = useState<Document | null>(null);
  const [scale, setScale] = useState(1);
  const frame = useMemo(() => replayFrame(data.actions, elapsed), [data, elapsed]);
  const sample = sampleAt(data.samples, elapsed);
  const clicked = data.actions.some((row) => row.event === 'click' && elapsed >= row.t_ms && elapsed - row.t_ms < 180);
  useLayoutEffect(() => {
    const update = () => { if (stage.current) setScale(Math.min(1, stage.current.clientWidth / data.session.viewport.width)); };
    update();
    const observer = new ResizeObserver(update);
    if (stage.current) observer.observe(stage.current);
    return () => observer.disconnect();
  }, [data.session.viewport.width]);
  return <div ref={stage} data-recorded-stage className="relative w-full overflow-hidden rounded-3xl" style={{ height: data.session.viewport.height * scale }}>
    <iframe title="Recorded Mines viewport" srcDoc="<!doctype html><html><head></head><body style='margin:0'></body></html>"
      onLoad={(event) => {
        const doc = event.currentTarget.contentDocument;
        if (!doc) return;
        for (const style of document.querySelectorAll('style, link[rel="stylesheet"]')) doc.head.appendChild(style.cloneNode(true));
        setFrameDocument(doc);
      }}
      style={{ width: data.session.viewport.width, height: data.session.viewport.height, maxWidth: 'none', border: 0,
        position: 'absolute', left: 0, top: 0, transform: `scale(${scale})`, transformOrigin: 'top left', pointerEvents: 'none' }} />
    {frameDocument && createPortal(<>
      <MinesGameView {...frame} replay replayDocument={frameDocument} preserveRecordedDialogs />
      {sample && <div data-replay-cursor aria-hidden="true" style={{ position: 'fixed', left: sample.x, top: sample.y, zIndex: 9999, pointerEvents: 'none' }}>
        <svg width="26" height="32" viewBox="0 0 26 32" className="drop-shadow-lg"><path d="M2 2v25l7-7 5 10 5-3-5-9h10Z" fill="white" stroke="#ff00aa" strokeWidth="2" /></svg>
        {clicked && <span className="absolute -left-3 -top-3 size-8 rounded-full border-2 border-[#ff00aa] bg-[#ff00aa]/20" />}
      </div>}
    </>, frameDocument.body)}
  </div>;
}

export function MinesReplayScreen() {
  const root = useRef<HTMLDivElement>(null);
  const requestId = useRef(0);
  const localFiles = useRef<File[]>([]);
  const [sessions, setSessions] = useState<ReplaySession[]>([]);
  const [datasetName, setDatasetName] = useState('dataset');
  const [datasets, setDatasets] = useState<{name: string; complete: boolean; sessions: number; planned_sessions: number}[]>([]);
  const [personaFilter, setPersonaFilter] = useState('');
  const [data, setData] = useState<ReplayData | null>(null);
  const [elapsed, setElapsed] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState(1);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [cursor, setCursor] = useState<ReturnType<typeof projectCursor>>(null);
  const frame = useMemo(() => replayFrame(data?.actions ?? [], elapsed), [data, elapsed]);
  const recorded = data?.session.source === 'ghost-cursor-browser-recording';
  const partialBoard = recorded && frame.game.round && frame.game.round.status !== 'playing' &&
    (frame.game.round.knownTiles?.size ?? 0) < frame.game.round.size;
  const operator = data?.labels.filter((row) => row.event === 'operator_start' && row.t_ms <= elapsed).at(-1);

  async function loadSession(session: ReplaySession) {
    const id = ++requestId.current;
    setLoading(true); setPlaying(false); setError('');
    try {
      const loaded = localFiles.current.length ? await readSessionFiles(localFiles.current, session)
        : await Promise.all([
        fetchRows<ReplaySample>(`samples/${session.session_id}`, datasetName),
        fetchRows<ReplayAction>(`actions/${session.session_id}`, datasetName),
        fetchRows<ReplayOperator>(`labels/${session.session_id}`, datasetName),
        ]).then(([samples, actions, labels]) => ({ session, samples, actions, labels }));
      if (id !== requestId.current) return;
      if (!loaded.samples.length || !loaded.actions.length) throw new Error('This session has no samples or actions.');
      setData(loaded); setElapsed(0);
    } catch (reason) { if (id === requestId.current) setError(reason instanceof Error ? reason.message : 'Could not load session.'); }
    finally { if (id === requestId.current) setLoading(false); }
  }

  useEffect(() => {
    void fetch('/__mines-dataset/datasets').then(async (response) => response.ok ? response.json() : [])
      .then(setDatasets).catch(() => {});
  }, []);

  useEffect(() => {
    let active = true;
    localFiles.current = []; setLoading(true); setPlaying(false);
    void fetchRows<ReplaySession>('sessions', datasetName).then((available) => {
      if (!active) return;
      setSessions(available);
      const first = available.find((session) => session.visit_index === 6) ?? available[0];
      setPersonaFilter(first?.account_persona_id ?? '');
      if (first) void loadSession(first); else { setData(null); setLoading(false); }
    }).catch((reason: Error) => { if (active) { setError(reason.message); setLoading(false); } });
    return () => { active = false; };
  }, [datasetName]);

  useEffect(() => {
    if (!playing || !data) return;
    let handle: number, last: number | null = null;
    const tick = (now: number) => {
      if (last !== null) setElapsed((value) => Math.min(data.session.duration_ms, value + (now - last!) * speed));
      last = now; handle = requestAnimationFrame(tick);
    };
    handle = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(handle);
  }, [playing, data, speed]);

  useEffect(() => { if (data && elapsed >= data.session.duration_ms) setPlaying(false); }, [data, elapsed]);

  useLayoutEffect(() => {
    const update = () => setCursor(!recorded && data && root.current ? projectCursor(data, elapsed, root.current, frame.gridSize) : null);
    update();
    window.addEventListener('resize', update); window.addEventListener('scroll', update, true);
    return () => { window.removeEventListener('resize', update); window.removeEventListener('scroll', update, true); };
  }, [data, elapsed, frame.gridSize, recorded]);

  async function loadFiles(files: FileList | null) {
    if (!files?.length) return;
    requestId.current += 1; setPlaying(false); setError(''); setLoading(true);
    try {
      const chosen = [...files];
      const metadataFile = chosen.find((file) => file.name === 'sessions.jsonl');
      if (!metadataFile) throw new Error('Choose the dataset folder containing sessions.jsonl, samples, and actions.');
      const available = parseJsonl<ReplaySession>(await metadataFile.text());
      const session = available.find((row) => row.visit_index === 6) ?? available[0];
      if (!session) throw new Error('No sessions found in this dataset.');
      const loaded = await readSessionFiles(chosen, session);
      localFiles.current = chosen;
      setSessions(available); setPersonaFilter(session.account_persona_id); setData(loaded); setElapsed(0);
    } catch (reason) { setError(reason instanceof Error ? reason.message : 'Could not read files.'); }
    finally { setLoading(false); }
  }

  const toolbar = <section aria-label="Dataset replay controls" className="mb-6 rounded-3xl border border-white/15 bg-[#3b1d92] p-5">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div><h2 className="text-xl font-semibold">Session replay</h2><p className="mt-1 text-sm text-white/70">{recorded ? 'Website recording · synthetic operator · original viewport and cursor coordinates' : 'Legacy simulation · cursor fitted to this layout'}</p></div>
      {datasets.length > 1 && <label className="text-sm">Dataset<select aria-label="Dataset" className="ml-2 rounded-lg bg-[#221057] p-2" value={datasetName} onChange={(event) => { requestId.current += 1; setDatasetName(event.target.value); }}>
        {datasets.map((d) => <option key={d.name} value={d.name}>{d.name} · {d.sessions}/{d.planned_sessions}{d.complete ? '' : ' recording'}</option>)}
      </select></label>}
      <label className="text-sm">Persona<select aria-label="Persona" className="ml-2 rounded-lg bg-[#221057] p-2" value={personaFilter} disabled={loading} onChange={(event) => {
        setPersonaFilter(event.target.value); const first = sessions.find((s) => s.account_persona_id === event.target.value); if (first) void loadSession(first);
      }}>{[...new Set(sessions.map((s) => s.account_persona_id))].map((id) => <option key={id} value={id}>{id}</option>)}</select></label>
      <label className="text-sm">Session<select aria-label="Session" className="ml-3 max-w-full rounded-lg bg-[#221057] p-2" value={data?.session.session_id ?? ''} disabled={loading} onChange={(event) => { const selected = sessions.find((s) => s.session_id === event.target.value); if (selected) void loadSession(selected); }}>
        {!data && <option value="">Choose a session</option>}
        {sessions.filter((s) => !personaFilter || s.account_persona_id === personaFilter).map((s) => <option key={s.session_id} value={s.session_id}>{s.account_persona_id}{sessions.some((other) => other.account_persona_id === s.account_persona_id && other.session_id !== s.session_id) ? ` · visit ${s.visit_index}` : ''}{s.baseline ? ' · baseline' : ''}</option>)}
      </select></label>
    </div>
    <div className="mt-4 flex flex-wrap items-center gap-4">
      <Button variant="secondary" disabled={!data || loading} onClick={() => { if (data && elapsed >= data.session.duration_ms) setElapsed(0); setPlaying((value) => !value); }}>{playing ? 'Pause' : 'Play'}</Button>
      <label className="text-sm">Speed<select aria-label="Playback speed" className="ml-2 rounded-lg bg-[#221057] p-2" value={speed} onChange={(event) => setSpeed(Number(event.target.value))}>{[.5, 1, 2, 5, 10].map((value) => <option key={value} value={value}>{value}×</option>)}</select></label>
      <span className="text-sm tabular-nums">{(elapsed / 1000).toFixed(1)} / {((data?.session.duration_ms ?? 0) / 1000).toFixed(1)} s</span>
      {data?.session.rounds && <span className="text-sm">{data.session.rounds} rounds</span>}
      {data?.session.boundary_operator_changed && <span className="rounded-full bg-white/10 px-3 py-1 text-sm">Changed since previous session</span>}
      {operator && <span className={`rounded-full px-3 py-1 text-sm ${operator.operator_changed ? 'bg-amber-300 text-slate-950' : 'bg-white/10'}`}>{operator.operator_changed ? 'Different operator' : 'Account holder'} · {operator.under_19 ? 'Under 19' : '19+'}</span>}
    </div>
    <input aria-label="Replay timeline" type="range" min={0} max={data?.session.duration_ms ?? 1} step={20} value={elapsed} disabled={!data || loading} onChange={(event) => { setPlaying(false); setElapsed(Number(event.target.value)); }} className="mt-4 w-full accent-[#ff00aa]" />
    {partialBoard && <p className="mt-2 text-sm text-white/70">This earlier recording saved only selected tiles. Unrecorded tiles stay covered.</p>}
    <details className="mt-2 text-sm text-white/70"><summary className="cursor-pointer">Open a different dataset folder</summary><p className="mt-2">Choose a generated dataset folder containing sessions.jsonl, samples, actions, and labels. Files are read locally.</p><input ref={(input) => { input?.setAttribute('webkitdirectory', ''); }} type="file" multiple className="mt-2 block w-full" onChange={(event) => { void loadFiles(event.target.files); }} /></details>
    {loading && <p role="status" className="mt-3 text-sm">Loading session…</p>}
    {error && <p role="alert" className="mt-3 text-sm text-rose-200">{error}</p>}
  </section>;

  if (recorded && data) return <main ref={root} className="min-h-svh bg-[#221057] px-4 py-8 text-white sm:px-8"><div className="mx-auto max-w-7xl">{toolbar}<RecordedStage data={data} elapsed={elapsed} /></div></main>;

  return <div ref={root}>
    <MinesGameView {...frame} replay toolbar={toolbar} />
    {cursor && <div aria-hidden="true" data-replay-cursor className="pointer-events-none fixed z-50" style={{ left: cursor.x, top: cursor.y }}>
      <svg width="26" height="32" viewBox="0 0 26 32" className="drop-shadow-lg"><path d="M2 2v25l7-7 5 10 5-3-5-9h10Z" fill="white" stroke="#ff00aa" strokeWidth="2" /></svg>
      {cursor.clicked && <span className="absolute -left-3 -top-3 size-8 rounded-full border-2 border-[#ff00aa] bg-[#ff00aa]/20" />}
    </div>}
  </div>;
}
