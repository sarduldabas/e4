// What the draft is made from: the progress screen while the research runs, and the material behind the slides (sources, pictures and charts, research plan).
import { useCallback, useEffect, useRef, useState } from 'react';
import { AlertTriangle, BarChart3, Check, CircleDashed, Clock, Cpu, RefreshCw, ExternalLink, FileText, Globe, ImageIcon, Loader2, Search, UserRound, X } from 'lucide-react';
import { t } from '../i18n.js';
import { api } from './client.js';
import { Empty, nf, Spin, useAction } from './kit.jsx';
import { ActionBar } from '../components/ui.jsx';
import { clock, fmtDur, useNow, useRunTitle, utc } from '../components/RunMeta.jsx';

// one list for the whole run: research, analysis and the first draft of the slides (same screen as the demo's, with the real progress)
const STEPS = [['reading', 'Reading your material', 'Reader'], ['planning', 'Planning the research', 'Research planner'], ['searching', 'Searching the web and sources', 'Web researcher'],
  ['gaps', 'Closing the gaps', 'Research planner'], ['assets', 'Looking at pictures and charts', 'Asset analyst'], ['analysing', 'Analysing the sections', 'Analyst'],
  ['red-team', 'Cross-checking the whole draft', 'Cross-checker'], ['storyline', 'Planning the storyline', 'Storyline architect'], ['writing slides', 'Writing the slides', 'Slide writer'],
  ['building file', 'Building the PowerPoint file', 'Builder']];
// how much of the whole run each step is (in %); a guess from typical runs, so the percentage moves evenly instead of in equal steps
const WEIGHT = { reading: 20, planning: 4, searching: 14, gaps: 8, assets: 10, analysing: 22, 'red-team': 6, storyline: 4, 'writing slides': 8, 'building file': 4 };
const ALIAS = { extracting: 'reading', screening: 'searching', collected: 'assets', analysed: 'red-team', done: 'building file' };

const SUB = { sources: '{d} of {n} sources', passages: '{d} of {n} text passages' };
const keyOf = (k) => ALIAS[k] || k;
const tok = (n) => (n >= 10000 ? `${Math.round(n / 1000)}k` : n >= 1000 ? `${(n / 1000).toFixed(1)}k` : String(n));
/** the models that did the work (one chip each, with the tokens they used); calls on the simple rules are one chip without tokens */
function Chips({ by, className = '' }) {
  const rows = Object.entries(by || {}).sort(([a], [b]) => (a === 'rules') - (b === 'rules'));
  if (!rows.length) return null;
  return (
    <span className={`mchips ${className}`}>
      {rows.map(([m, v]) => (
        <span key={m} className={`mchip${m === 'rules' ? ' rules' : ''}`} title={t('{n} calls', { n: v.calls })}>
          <Cpu size={11} />{m === 'rules' ? t('Rules (no model)') : m}{m !== 'rules' && v.prompt_tokens + v.completion_tokens > 0 ? <em>{tok(v.prompt_tokens + v.completion_tokens)} {t('tokens')}</em> : <em>{v.calls}×</em>}
        </span>
      ))}
    </span>
  );
}

export function Running({ rid, c, onRetry, busy, onBack, offline }) {
  const j = c.job; const p = j?.progress || {}; const act = j?.activity || {};
  const failed = j?.status === 'failed'; const finished = j?.status === 'done';
  const idxNow = Math.max(0, STEPS.findIndex(([k]) => k === keyOf(p.step)));
  const top = useRef(0); if (!failed) top.current = Math.max(top.current, idxNow); // the list and the bar never go backwards when a step is visited again
  const idx = failed ? idxNow : top.current;
  // how far inside the current step: a count of its own (sources, text passages), or the section counter of the analysis and the slide writing
  const frac = p.sub?.total ? p.sub.done / p.sub.total : ['analysing', 'writing slides'].includes(keyOf(p.step)) && p.total ? Math.min(1, p.done / p.total) : 0;
  const before = STEPS.slice(0, idx).reduce((a, [k]) => a + WEIGHT[k], 0);
  const total = STEPS.reduce((a, [k]) => a + WEIGHT[k], 0);
  const pct = finished ? 100 : Math.min(99, Math.round(((before + WEIGHT[STEPS[idx][0]] * frac) / total) * 100));
  const skew = useRef(0); if (j?.now) skew.current = Date.now() - utc(j.now);
  const now = useNow(1000, !failed && !finished) - skew.current;
  const t0 = utc(j?.started_at || j?.created_at) || now; const end = utc(j?.finished_at) || now;
  const elapsed = (end - t0) / 1000;
  const last = Math.max(utc(act.last_call_at) || 0, utc(p.updated_at) || 0, t0);
  const quiet = (now - last) / 1000; // seconds since an agent finished a call or the run wrote progress
  const log = (p.log || []).slice(-8); const logAt = (p.log_at || []).slice(-8);
  // time spent per step: each entry of p.steps lasts until the next one
  const spent = {}; const marks = p.steps || [];
  marks.forEach(([k, at], i) => { const to = marks[i + 1] ? utc(marks[i + 1][1]) : end; spent[keyOf(k)] = (spent[keyOf(k)] || 0) + Math.max(0, (to - utc(at)) / 1000); });
  const stepTitle = t(STEPS[idx][1]);
  const modelsOf = {}; // models per listed step (the run's own step names are folded into the list's, like the times)
  Object.entries(act.by_step || {}).forEach(([k, by]) => Object.entries(by).forEach(([m, v]) => {
    const row = ((modelsOf[keyOf(k)] ||= {})[m] ||= { calls: 0, prompt_tokens: 0, completion_tokens: 0 });
    row.calls += v.calls; row.prompt_tokens += v.prompt_tokens; row.completion_tokens += v.completion_tokens;
  }));
  const left = !failed && !finished && pct >= 12 && elapsed >= 45 ? Math.max(30, Math.round((elapsed * (100 - pct)) / pct / 30) * 30) : null; // a rough guess from the pace so far, in half minutes
  useRunTitle(failed ? t('Stopped') : `${pct} % · ${stepTitle}`, finished);
  const calls = act.calls || 0;
  let hint = null;
  if (offline) hint = ['warn', t('Cannot reach the server. Trying again; the work continues there.')];
  else if (j?.status === 'queued') hint = ['', t('Waiting to start …')];
  else if (!failed && quiet > 240) hint = ['warn', t('Nothing new for {t}. The server keeps working, but it may be waiting for the model. You can leave this page; if nothing changes for several more minutes, try again.', { t: fmtDur(quiet) })];
  else if (!failed && quiet > 90) hint = ['', t('Still working. A step with many or large documents can take a few minutes.')];
  return (
    <div className="stage stage-run">
      <header className="stage-head center">
        <p className="eyebrow">{t('Step 2 · Draft')}</p>
        <h1 className="display lg">{failed ? t('The draft could not be finished') : <>{t('Reading everything,')} <em>{t('so you do not have to.')}</em></>}</h1>
        <p className="lede">{failed ? j.error : t('The agents work through your material. You can leave this page: the work continues on the server and the draft opens here when it is ready.')}</p>
      </header>

      <div className="run-hero">
        <div className={`run-ring${failed ? ' failed' : finished ? ' done' : ''}`} role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100} aria-label={t('Overall progress')}>
          <svg viewBox="0 0 100 100" aria-hidden="true"><circle className="rr-track" cx="50" cy="50" r="44" /><circle className="rr-fill" cx="50" cy="50" r="44" strokeDasharray={2 * Math.PI * 44} strokeDashoffset={2 * Math.PI * 44 * (1 - pct / 100)} /></svg>
          <span className="rr-num">{failed ? '!' : pct}<small>{failed ? '' : ' %'}</small></span>
        </div>
        <div className="run-hero-text">
          <span className="rh-step">{t('Step {n} of {m}', { n: idx + 1, m: STEPS.length })}</span>
          <strong className="rh-title">{stepTitle}</strong>
          <span className="rh-sub">{p.sub?.total ? t(SUB[p.sub.kind] || '{d} of {n}', { d: p.sub.done, n: p.sub.total }) : failed ? '' : t('{p} % done, {r} % to go', { p: pct, r: 100 - pct })}</span>
          <Chips by={act.by_model} className="hero" />
          <span className="rh-time"><Clock size={14} /> {failed ? t('Stopped after {t}', { t: fmtDur(elapsed) }) : t('Running for {t}', { t: fmtDur(elapsed) })}{left ? <> · {t('about {t} left', { t: left < 90 ? t('1 min') : t('{n} min', { n: Math.round(left / 60) }) })}</> : null}</span>
        </div>
      </div>
      <div className="run-bar" aria-hidden="true"><i style={{ width: `${pct}%` }} /></div>
      <div className="run-strip" aria-live="off">
        {!failed && <span className={`rs-live${quiet > 90 ? ' slow' : ''}`}><i />{calls ? (quiet > 90 ? t('Last agent call {t} ago', { t: fmtDur(quiet) }) : t('Agents active · last call {t} ago', { t: fmtDur(quiet) })) : t('Agents starting')}</span>}
      </div>
      {hint && <p className={`run-hint ${hint[0]}`} role="status">{hint[0] === 'warn' ? <AlertTriangle size={15} /> : <Loader2 size={15} className="spin" />} {hint[1]}</p>}

      <div className="run-grid">
        <ol className="run-steps">
          {STEPS.map(([k, title, agent], i) => {
            const st = failed && i === idx ? 'todo' : i < idx ? 'done' : i === idx ? 'active' : 'todo';
            const secs = spent[k];
            return (
              <li key={k} className={st}>
                <span className="rs-ico">{st === 'done' ? <Check size={14} strokeWidth={2.6} /> : st === 'active' ? <Loader2 size={14} className="spin" /> : failed && i === idx ? <AlertTriangle size={14} /> : <CircleDashed size={14} />}</span>
                <span className="rs-main"><strong>{t(title)}</strong><span className="mono">{t(agent)}</span>{st !== 'todo' && <Chips by={modelsOf[k]} />}</span>
                {st === 'active' && p.sub?.total ? <span className="rs-pct">{Math.round((p.sub.done / p.sub.total) * 100)} %</span> : null}
                {secs > 0 && st !== 'todo' && <span className="rs-time mono">{secs < 1 ? '' : fmtDur(secs)}</span>}
              </li>
            );
          })}
        </ol>
        <div className="run-feed card pad">
          <h2>{t('Findings so far')}</h2>
          <div className="run-stats">
            <span><b>{nf(c.counts.sources)}</b>{t('sources read')}</span>
            <span><b>{nf(Math.max(c.counts.claims, c.counts.evidence))}</b>{t('findings')}</span>
            {c.counts.slides > 0 ? <span><b>{nf(c.counts.slides)}</b>{t('slides')}</span> : <span><b>{nf(calls)}</b>{t('agent calls')}</span>}
          </div>
          {log.length === 0 && <p className="muted">{t('Starting…')}</p>}
          <ul>{log.map((l, i) => <li key={i} className={i === log.length - 1 && !failed && !finished ? 'new' : ''}><Check size={16} /><span>{l}</span><span className="rs-at mono">{logAt[i] ? clock((utc(logAt[i]) - t0) / 1000) : ''}</span></li>)}</ul>
        </div>
      </div>

      <ActionBar>
        <div className="ab-text"><strong>{failed ? t('The analysis stopped') : t('Analysing {n} files and the web', { n: c.counts.files })}</strong>
          <span>{failed ? t('Nothing was lost. You can try again.') : t('This usually takes a few minutes. You can close this page; the draft will be here when you come back.')}</span></div>
        {failed && <button className="btn primary" disabled={!!busy} onClick={onRetry}>{busy ? <Spin /> : <RefreshCw size={15} />} {t('Try again')}</button>}
      </ActionBar>
    </div>
  );
}

// ------------------------------------------------------------------------------------------ sources
export function Sources({ rid }) {
  const [rows, setRows] = useState(null);
  useEffect(() => { api.sources(rid).then(setRows).catch(() => setRows([])); }, [rid]);
  if (!rows) return <p className="muted"><Spin /></p>;
  if (!rows.length) return <Empty icon={<FileText size={22} />} title={t('No sources yet')} />;
  const by = { parsed: [], other: [] }; rows.forEach((r) => by[r.status === 'parsed' ? 'parsed' : 'other'].push(r));
  const Row = ({ s }) => (
    <li className={s.status}>
      {s.kind === 'web' ? <Globe size={16} /> : s.kind === 'user' ? <UserRound size={16} /> : <FileText size={16} />}
      <div className="grow">
        <strong>{s.title || '—'}</strong>{s.ref && <a className="lv-ext" href={s.ref} target="_blank" rel="noreferrer noopener" title={s.ref}><ExternalLink size={12} /></a>}
        <div className="muted small">{[s.kind, s.chunks ? t('{n} passages', { n: s.chunks }) : null, s.relevance != null ? t('relevance {p} %', { p: Math.round(s.relevance * 100) }) : null].filter(Boolean).join(' · ')}</div>
        {s.reason && <div className="muted small">{s.reason}</div>}
        {s.error && <div className="lv-err small">{s.error}</div>}
        {s.info?.warnings?.length > 0 && <ul className="lv-warn">{s.info.warnings.slice(0, 4).map((w, i) => <li key={i}>{w}</li>)}</ul>}
      </div>
      <span className={`pill ${s.status === 'parsed' ? (s.info?.status === 'partial' || s.info?.status === 'poor' ? 'warn' : 'good') : s.duplicate_of ? '' : 'warn'}`}>
        {s.status === 'parsed' ? (s.info?.status === 'partial' ? t('read in part') : s.info?.status === 'poor' ? t('hardly readable') : t('read')) : s.duplicate_of ? t('duplicate') : s.status}</span>
    </li>
  );
  return (
    <div className="lv-sources">
      <ul className="lv-slist">{by.parsed.map((s) => <Row key={s.id} s={s} />)}</ul>
      {by.other.length > 0 && <><h3>{t('Not used')}</h3><ul className="lv-slist dim">{by.other.map((s) => <Row key={s.id} s={s} />)}</ul></>}
    </div>
  );
}

// ------------------------------------------------------------------------------------------ research plan
const KIND_LABEL = { web: 'Web', files: 'Files', sharepoint: 'SharePoint', mail: 'Mail', teams: 'Teams', sap: 'SAP', jira: 'Jira', confluence: 'Confluence' };

/** What the research planner decided for this topic, round by round, and what each round found. */
export function ResearchPlan({ rid, live }) {
  const [plan, setPlan] = useState(null);
  useEffect(() => {
    let alive = true;
    const load = () => api.researchPlan(rid).then((p) => alive && setPlan(p)).catch(() => {});
    load();
    if (!live) return () => { alive = false; };
    const id = setInterval(load, 3000);
    return () => { alive = false; clearInterval(id); };
  }, [rid, live]);
  if (!plan) return <p className="muted"><Spin /></p>;
  if (!plan.rounds.length) return live ? <p className="muted small"><Spin size={13} /> {t('The research planner is looking at your material…')}</p> : <Empty icon={<Search size={22} />} title={t('No research plan yet')} />;
  return (
    <div className="lv-plan-view">
      {plan.web_notes.length > 0 && <div className="lv-banner warn"><AlertTriangle size={20} /><div><strong>{t('The web search did not deliver')}</strong><span>{/language model/i.test(plan.web_notes[plan.web_notes.length - 1] || '') ? t('Web research needs the language model. Configure the Foundry deployment in agents/.env and start the agents again.') : plan.web_notes[plan.web_notes.length - 1]}</span></div></div>}
      {plan.rounds.map((r, i) => (
        <section key={i} className="lv-round">
          <h3>{r.mode === 'initial' ? t('Round {n}: plan for this topic', { n: r.round }) : t('Round {n}: close the gaps', { n: r.round })}</h3>
          {r.strategy && <p className="lv-strategy">{r.strategy}</p>}
          {r.needs?.length > 0 && (
            <ul className="lv-needs-list">{r.needs.slice(0, 10).map((n, j) => (
              <li key={j} className={n.covered ? 'covered' : ''}>{n.covered ? <Check size={13} /> : <Search size={13} />}<span>{n.question}</span>{n.where?.length > 0 && <span className="muted small">{n.where.map((w) => t(KIND_LABEL[w] || w)).join(', ')}</span>}</li>
            ))}</ul>
          )}
          {r.queries?.length > 0 && (
            <div className="lv-queries">{r.queries.map((q) => <span key={q.id} className="lv-q" data-kind={q.kind} title={q.why}>{q.kind === 'web' ? <Globe size={11} /> : <FileText size={11} />}<b>{t(KIND_LABEL[q.kind] || q.kind)}</b> {q.query}</span>)}</div>
          )}
          {r.result && (
            <p className="muted small">{[r.result.evidence_own != null ? t('{n} findings from your material', { n: r.result.evidence_own }) : null, r.result.web_briefings ? t('{n} web briefings', { n: r.result.web_briefings }) : null,
              r.result.web_pages ? t('{n} pages read in full', { n: r.result.web_pages }) : null, r.result.connector_hits ? t('{n} documents from connected systems', { n: r.result.connector_hits }) : null,
              r.result.evidence_new != null ? t('{n} new findings', { n: r.result.evidence_new }) : null, r.result.enough ? t('Nothing more to search for.') : null].filter(Boolean).join(' · ')}</p>
          )}
        </section>
      ))}
    </div>
  );
}

// ------------------------------------------------------------------------------------------ image library
const ROLE_LABEL = { chart: 'Chart', diagram: 'Diagram', photo: 'Photo', screenshot: 'Screenshot', table_image: 'Table', scan: 'Scan', logo: 'Logo', decorative: 'Decoration', other: 'Picture' };

function AssetCard({ a, rid, sections, reload, toast, onChanged, onShow }) {
  const [busy, run] = useAction(toast);
  const [note, setNote] = useState(null);
  const send = (body) => run('p', async () => {
    const r = await api.patchAsset(rid, a.id, body);
    setNote(r.placed?.[0] ? { slide: r.placed[0].slide_id, text: t('Placed on a slide: {s}', { s: r.placed[0].title }), why: r.placed[0].reason }
      : r.removed?.length ? { text: t('Taken off the slides.') } : r.notes?.length ? { warn: true, text: r.notes[0] } : null);
    await reload();
    await onChanged?.();
  });
  const skipped = a.user_choice === 'skip';
  const used = a.chosen && !skipped;
  const onSlide = a.used_on?.length > 0;
  const treatment = a.treatment === 'redraw' && a.has_data ? t('redrawn as native chart') : a.treatment === 'discard' ? t('not usable') : '';
  const sel = a.section_key || '';
  return (
    <li className={`lv-asset${used ? ' on' : ''}${skipped ? ' skip' : ''}`}>
      <div className="lv-asset-pic">
        {a.has_image ? <img src={api.assetUrl(rid, a.id)} alt={a.caption || ''} loading="lazy" />
          : a.chart ? <div className="lv-asset-chart"><BarChart3 size={22} /><table><tbody>{a.chart.labels.slice(0, 5).map((l, i) => <tr key={i}><td>{l}</td><td>{a.chart.series.map((s) => s.values[i]).filter((v) => v != null).map((v) => nf(v)).join(' / ')}</td></tr>)}</tbody></table></div>
            : a.table ? <div className="lv-asset-chart"><table><tbody>{a.table.slice(0, 4).map((r, i) => <tr key={i}>{r.slice(0, 3).map((c, j) => <td key={j}>{c}</td>)}</tr>)}</tbody></table></div> : <ImageIcon size={24} />}
      </div>
      <div className="lv-asset-body">
        <div className="lv-asset-top"><span className="pill">{t(ROLE_LABEL[a.role] || (a.kind === 'table' ? 'Table' : 'Picture'))}</span>
          {a.origin === 'crop' && <span className="pill info">{t('cut out')}</span>}
          {a.origin === 'web' && <span className="pill warn" title={a.rights || ''}>{t('web · check rights')}</span>}
          {treatment && <span className="pill info">{treatment}</span>}
          {onSlide ? <span className="pill good">{t('on slide {n}', { n: a.used_on.join(', ') })}</span> : used && a.kind === 'image' ? <span className="pill warn">{t('proposed, not on a slide yet')}</span> : null}</div>
        <strong className="lv-asset-cap">{a.caption || a.description || '—'}</strong>
        {a.description && a.description !== a.caption && <p className="muted small">{a.description}</p>}
        <div className="muted small">{[a.source, a.locator].filter(Boolean).join(' · ')}</div>
        {note && <div className={`lv-asset-note${note.warn ? ' warn' : ''}`}>{note.text}{note.slide && onShow && <button className="textlink small" onClick={() => onShow(note.slide)}>{t('Show slide')}</button>}{note.why && <span className="muted small">{note.why}</span>}</div>}
        <div className="lv-asset-act">
          <select className="lv-in" value={sel} disabled={!!busy || a.kind === 'table'} onChange={(e) => (used ? send({ section_key: e.target.value, user_choice: 'use' }) : e.target.value && send({ section_key: e.target.value, user_choice: 'use' }))} aria-label={t('Section')}>
            <option value="">{used ? t('No section') : t('Use in section …')}</option>{sections.map((s) => <option key={s.key} value={s.key}>{s.title}</option>)}</select>
          {skipped ? <button className="btn sm" disabled={!!busy} onClick={() => send({ user_choice: null })}>{t('Undo')}</button>
            : <>{!(used && a.user_choice === 'use' && onSlide) && <button className={`btn sm${used ? '' : ' primary'}`} disabled={!!busy} onClick={() => send({ user_choice: 'use', ...(sel ? { section_key: sel } : {}) })}>{busy ? <Spin size={13} /> : <Check size={13} />} {used ? t('Place on slide') : t('Use')}</button>}
              {(used || onSlide) ? <button className="btn quiet sm" disabled={!!busy} onClick={() => send({ user_choice: 'skip' })}><X size={13} /> {t('Remove')}</button>
                : <button className="btn quiet sm" disabled={!!busy} onClick={() => send({ user_choice: 'skip' })}>{t('Skip')}</button>}</>}
        </div>
        {busy && <span className="muted small"><Spin size={12} /> {t('Choosing the slide, layout and crop …')}</span>}
      </div>
    </li>
  );
}

export function ImageLibrary({ rid, sections, toast, onChanged, onShow }) {
  const [rows, setRows] = useState(null);
  const [tab, setTab] = useState(null);
  const load = useCallback(() => api.assets(rid).then(setRows).catch(() => setRows([])), [rid]);
  useEffect(() => { load(); }, [load]);
  if (!rows) return <p className="muted"><Spin /></p>;
  if (!rows.length) return <Empty icon={<ImageIcon size={22} />} title={t('No pictures, charts or tables found')}>{t('Pictures are cut out of PDFs, Word and PowerPoint files, e-mails and web pages; charts are read and redrawn.')}</Empty>;
  const isUsed = (a) => a.chosen && a.user_choice !== 'skip';
  const groups = {
    used: rows.filter(isUsed),
    not: rows.filter((a) => !isUsed(a) && (a.treatment !== 'discard' || a.user_choice === 'skip')),
    bad: rows.filter((a) => !isUsed(a) && a.treatment === 'discard' && a.user_choice !== 'skip'),
  };
  const cur = tab || (groups.used.length ? 'used' : 'not');
  const total = rows.length - groups.bad.length;
  return (
    <div className="lv-library">
      <div className="lv-lib-head"><p className="muted">{t('{a} of {b} pictures, charts and tables are used in the report. Choose “Use” and a section: the system picks the slide, the layout and the crop, and moves the text so that everything fits. “Remove” takes a picture off the slides again.', { a: groups.used.length, b: total })}</p></div>
      <div className="lv-seg sm" role="tablist" style={{ marginBottom: 14 }}>
        {[['used', 'Used'], ['not', 'Not used'], ['bad', 'Not usable']].map(([k, l]) => <button key={k} role="tab" aria-selected={cur === k} className={cur === k ? 'on' : ''} onClick={() => setTab(k)}>{t(l)}<b>{groups[k].length}</b></button>)}
      </div>
      {groups[cur].length === 0 ? <p className="muted small">{cur === 'used' ? t('Nothing is used yet. Open “Not used” and choose what belongs in the report.') : t('Nothing here.')}</p>
        : <ul className="lv-assets">{groups[cur].map((a) => <AssetCard key={a.id} a={a} rid={rid} sections={sections} reload={load} toast={toast} onChanged={onChanged} onShow={onShow} />)}</ul>}
    </div>
  );
}
