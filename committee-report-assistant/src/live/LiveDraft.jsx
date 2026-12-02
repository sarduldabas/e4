// Live stage 2: the draft. Research, analysis and slides come together here: the slides are shown as they will be exported, every text can be edited
// on the slide itself or changed by asking AI (one slide, one section or the whole deck), and everything is saved as you go. There is no approval step:
// the saved draft is the final version, and downloading it is recorded.
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { AlertTriangle, ArrowLeft, Check, ChevronLeft, ChevronRight, Download, Eye, FileText, Globe, Info, Layers, Loader2, Lock, Plus, Send, Sparkles, Trash2, Undo2, UserRound, X } from 'lucide-react';
import { t } from '../i18n.js';
import { api, saveBlob } from './client.js';
import { Empty, errText, Spin, useAction } from './kit.jsx';
import { ActionBar, SourceIcon } from '../components/ui.jsx';
import AskAI, { useThread } from '../components/AskAI.jsx';
import { ImageLibrary, ResearchPlan, Running, Sources } from './LiveMaterial.jsx';
import { AddMaterial } from './LiveAddMaterial.jsx';
import SlideCanvas from './SlideCanvas.jsx';

// ------------------------------------------------------------------------------------------ the exact view (the finished file as pictures) and the check of the file against the template
function ExactView({ rid, deck, idx, toast }) {
  const [pv, setPv] = useState(null);
  const [busy, setBusy] = useState(true);
  const [page, setPage] = useState(idx + 1);
  const stamp = useRef(0);
  useEffect(() => {
    const me = ++stamp.current;
    setBusy(true);
    const timer = setTimeout(async () => {
      try { const r = await api.deckPreview(rid); if (me === stamp.current) { setPv(r); setBusy(false); } } catch (e) { if (me === stamp.current) { setPv({ available: false }); setBusy(false); toast(errText(e), 'warn'); } }
    }, 600);
    return () => clearTimeout(timer);
  }, [rid, deck]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (pv?.pages === deck.slides.length) setPage(idx + 1); }, [idx, pv?.pages, deck.slides.length]);
  if (pv && !pv.available) return (
    <div className="canvas-hint warnbox"><p><AlertTriangle size={13} /> <b>{t('This server cannot draw the slides, so nothing could be looked at.')}</b> {t('The preview below shows the content only; it can differ from the PowerPoint file.')}</p>
      {(pv.fix || []).map((f, i) => <p key={i} className="small"><code>{f}</code></p>)}
      <p className="small muted">{t('After installing, restart the backend and open the draft again.')}</p></div>
  );
  const n = pv?.pages || 0;
  const p = Math.min(Math.max(page, 1), Math.max(n, 1));
  return (
    <div className="exact">
      <div className="exact-bar">
        <button className="iconbtn" disabled={p <= 1} onClick={() => setPage(p - 1)} aria-label={t('Previous slide')}><ChevronLeft size={16} /></button>
        <span className="small muted">{t('Page {n} of {total} of the file', { n: p, total: n || '…' })}</span>
        <button className="iconbtn" disabled={p >= n} onClick={() => setPage(p + 1)} aria-label={t('Next slide')}><ChevronRight size={16} /></button>
        {busy && <span className="small muted"><Spin size={12} /> {t('Drawing the file…')}</span>}
      </div>
      {pv?.digest && n > 0 && <img className={`exact-img${busy ? ' dim' : ''}`} src={api.previewUrl(rid, pv.digest, p)} alt={t('Page {n} of {total} of the file', { n: p, total: n })} />}
      <p className="canvas-hint"><Info size={13} /> {t('Close view of the finished file, drawn on the server. PowerPoint itself may differ slightly in fonts and spacing.')}</p>
    </div>
  );
}

function TemplateCheck({ check, onJump }) {
  if (!check) return null;
  const issues = check.issues || [];
  const fixed = (check.repaired || []).length;
  const looked = !!check.looked;
  return (
    <section className="card pad">
      <div className="card-head"><h2>{t('Check against your template')}</h2><span className={`pill ${issues.length ? 'warn' : looked ? 'good' : ''}`}>{issues.length ? t('{n} to look at', { n: issues.length }) : looked ? t('All clear') : t('Rules only')}</span></div>
      {looked ? <p className="muted small">{t('Every slide was looked at by the vision model next to its template slide{fixed}.', { fixed: fixed ? ` · ${t('{n} problems were fixed automatically', { n: fixed })}` : '' })}</p>
        : <div className="small">
          <p><AlertTriangle size={13} /> <b>{check.look?.why_not === 'renderer' ? t('The vision check did not run: this server cannot draw slides as pictures.') : check.look?.why_not === 'model' ? t('The vision check did not run: no vision model answered.') : t('The vision check did not run.')}</b> {t('Only the file rules were checked. Please look at every slide before you share it.')}</p>
          {(check.look?.fix || []).map((f, i) => <p key={i}><code>{f}</code></p>)}
          {check.look?.why_not?.startsWith('error') && <p className="muted">{check.look.why_not}</p>}
        </div>}
      {issues.length === 0 ? <p className="muted small">{t('The file keeps every slide of your template and nothing outside the places was changed.')}</p>
        : <ul className="plain">{issues.slice(0, 8).map((x, i) => <li key={i} className="small">{x.slide ? <button className="textlink" onClick={() => onJump?.(x.slide)}>{t('Slide {n}', { n: x.slide })}</button> : null} {x.message}</li>)}</ul>}
    </section>
  );
}

const isSystem = (s) => s.section_key.startsWith('_');

// ------------------------------------------------------------------------------------------ what needs a look (the demo's "checks" card)
function Checks({ items, rid, toast, reload, load, onJump }) {
  const [busy, run] = useAction(toast);
  const done = (fn) => async () => { await fn(); await Promise.all([load(true), reload()]); };
  const include = (it) => run(it.id, done(async () => {
    const r = await api.includeClaim(rid, it.id);
    if (r.mode === 'slide') toast(r.changed ? t('Taken in: the slide was updated.') : (r.needs?.[0] || t('The finding is approved, but the slide could not be changed without a language model.')), r.changed ? undefined : 'warn');
    else toast(t('Writing the section again…'));
  }));
  const leave = (it) => run(it.id, done(() => api.patchClaim(rid, it.id, { status: 'rejected' })));
  const dismiss = (it) => run(it.id, done(() => api.resolveFlag(rid, it.id, 'dismissed', null)));
  return (
    <ul className="checks">
      {items.length === 0 && <li className="ok"><Check size={15} /><span>{t('Every statement on the slides is backed by a source.')}</span></li>}
      {items.map((it) => (
        <li key={`${it.kind}-${it.id}`} className="warn">
          <AlertTriangle size={15} />
          <span>
            {it.kind === 'claim' ? <>{t('Left out, not backed by the sources')}: {it.text}{it.issues?.length > 0 && ` (${it.issues.join('; ')})`}</> : <>{it.section ? `${it.section}: ` : ''}{it.text}</>}
            {' '}{it.slide_id && <button className="textlink" onClick={() => onJump(it.slide_id)}>{t('Show slide')}</button>}
            {it.kind === 'claim' ? (
              <> <button className="textlink" disabled={!!busy} onClick={() => include(it)}>{busy === it.id ? t('Working…') : t('Take into the slides')}</button> <button className="textlink" disabled={!!busy} onClick={() => leave(it)}>{t('Leave out')}</button></>
            ) : <> <button className="textlink" disabled={!!busy} onClick={() => dismiss(it)}>{t('Got it')}</button></>}
          </span>
        </li>
      ))}
    </ul>
  );
}

// ------------------------------------------------------------------------------------------ why a slide says what it says
function Why({ slide }) {
  const [open, setOpen] = useState(null);
  if (!slide.claims.length) return <p className="muted small">{slide.locked ? t('This slide is generated from the others.') : t('No source is linked to this slide.')}</p>;
  return (
    <ul className="lv-why">
      {slide.claims.map((cl) => (
        <li key={cl.id}>
          <button className="lv-why-h" onClick={() => setOpen(open === cl.id ? null : cl.id)}><ChevronRight size={13} className={open === cl.id ? 'rot' : ''} /><span>{cl.text}</span></button>
          {open === cl.id && (
            <ul className="lv-why-ev">
              {cl.evidence.map((e) => (
                <li key={e.id}><span className="lv-ev-src">{e.origin === 'user' ? <UserRound size={12} /> : e.origin === 'web' ? <Globe size={12} /> : <FileText size={12} />} {e.source || '—'}{e.locator ? ` · ${e.locator}` : ''}</span>
                  <blockquote>{e.quote || e.statement}</blockquote></li>
              ))}
              {cl.calculations.map((k) => <li key={k.id}><span className="lv-ev-src">{k.label}</span><code>{k.formula} = {k.value}{k.unit ? ` ${k.unit}` : ''}</code></li>)}
            </ul>
          )}
        </li>
      ))}
    </ul>
  );
}

// ------------------------------------------------------------------------------------------ the material behind the draft
function Material({ rid, sections, toast, onClose, start, job, undo, onChanged, onShow, onStarted, onUndo }) {
  const [tab, setTab] = useState(start || 'sources');
  return (
    <div className="lv-drawer" role="dialog" aria-label={t('Material')}>
      <div className="lv-drawer-in">
        <header><h2>{t('The material behind the slides')}</h2><button className="iconbtn" onClick={onClose} aria-label={t('Close')}><X size={18} /></button></header>
        <div className="lv-seg" role="tablist">
          {[['add', 'Add material'], ['sources', 'Sources'], ['images', 'Pictures and charts'], ['plan', 'Research plan']].map(([k, l]) => <button key={k} role="tab" aria-selected={tab === k} className={tab === k ? 'on' : ''} onClick={() => setTab(k)}>{t(l)}</button>)}
        </div>
        <div className="lv-drawer-body">
          {tab === 'add' ? <AddMaterial rid={rid} job={job} undo={undo} toast={toast} onStarted={onStarted} onUndo={onUndo} />
            : tab === 'sources' ? <Sources rid={rid} /> : tab === 'images' ? <ImageLibrary rid={rid} sections={sections} toast={toast} onChanged={onChanged} onShow={(id) => { onShow(id); onClose(); }} /> : <ResearchPlan rid={rid} />}
        </div>
      </div>
    </div>
  );
}

// ------------------------------------------------------------------------------------------ the draft itself
function Editor({ rid, c, reload, layouts, lang, toast }) {
  const [deck, setDeck] = useState(null);
  const [sel, setSel] = useState(null);
  const [drawer, setDrawer] = useState(false);
  const [scope, setScope] = useState('slide');
  const [result, setResult] = useState({});
  const [dismissed, setDismissed] = useState(null);
  const [why, setWhy] = useState(false);
  const [busy, run] = useAction(toast);
  const [exact, setExact] = useState(true); // the finished file as pictures is what the author sees first; the editable drawing is one click away
  const [thread, addMsg, updateMsg] = useThread();
  const drag = useRef(null);
  const pendingAsk = useRef(null);
  const job = c.job;
  const working = !!job && ['queued', 'running'].includes(job.status);
  const editable = c.state === 'DECK_REVIEW' && !working;

  const load = useCallback(async (keep) => {
    try { const d = await api.deck(rid); setDeck(d); setSel((s) => (keep && d.slides.some((x) => x.id === s) ? s : d.slides[0]?.id || null)); return d; } catch (e) { toast(errText(e), 'warn'); return null; }
  }, [rid, toast]);
  useEffect(() => { if (c.state === 'DECK_REVIEW') load(true); }, [c.state, job?.id, job?.status]); // eslint-disable-line react-hooks/exhaustive-deps

  const theme = useMemo(() => ({ ...layouts?.theme, ...(deck?.theme || {}), colors: { ...layouts?.theme?.colors, ...(deck?.theme?.colors || {}) }, fonts: { ...layouts?.theme?.fonts, ...(deck?.theme?.fonts || {}) }, palette: deck?.theme?.palette || layouts?.theme?.palette }), [layouts, deck]);
  const idx = deck ? deck.slides.findIndex((s) => s.id === sel) : -1;
  const slide = idx >= 0 ? deck.slides[idx] : null;
  const sections = useMemo(() => (deck ? [...new Map(deck.slides.filter((s) => !isSystem(s)).map((s) => [s.section_key, { key: s.section_key, title: s.section }])).values()] : []), [deck]);
  const patchLocal = (id, fn) => setDeck((d) => ({ ...d, slides: d.slides.map((s) => (s.id === id ? fn(s) : s)) }));
  useEffect(() => { if (scope === 'section' && slide && isSystem(slide)) setScope('slide'); }, [scope, slide]);

  const manualNote = (r) => ((r.manual || []).length ? [t('Reordering: drag the slides in the list on the left.')] : []);
  // One click takes back everything one request changed (slides, looks, order, sections written again).
  const undoAiFor = (msgId) => () => run('undoai', async () => {
    await api.undoAsk(rid);
    updateMsg(msgId, { undo: null, undone: true });
    await Promise.all([load(true), reload()]);
  });
  const answerOf = (r, msgId) => {
    const notes = [...(r.needs || []), ...(r.warnings || []), ...(r.notes || []), ...manualNote(r)];
    const reply = r.summary || (r.changed ? t('Done.') : (r.needs || [])[0] || t('Nothing was changed.'));
    return { pending: false, tone: r.changed ? 'ok' : 'warn', reply, notes: notes.filter((n) => n !== reply), undo: r.changed ? undoAiFor(msgId) : null };
  };
  // A request that runs as a job answers in the conversation when the job has finished.
  useEffect(() => {
    const p = pendingAsk.current;
    if (!p || !job || job.id !== p.jobId || ['queued', 'running'].includes(job.status)) return;
    pendingAsk.current = null;
    if (job.status === 'done') {
      updateMsg(p.msgId, answerOf(job.progress?.result || { changed: true }, p.msgId));
    } else {
      updateMsg(p.msgId, { pending: false, tone: 'warn', reply: t('This did not work: {e}', { e: job.error || '' }), undo: null });
    }
    load(true);
  }, [job?.id, job?.status]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!deck || !layouts) return <div className="lv-stage"><p className="muted"><Spin /> {t('Loading…')}</p></div>;

  const edit = (spec) => {
    patchLocal(slide.id, (s) => ({ ...s, spec, title: spec.title }));
    run('edit', async () => {
      const r = await api.patchSlide(rid, slide.id, spec);
      patchLocal(slide.id, (s) => ({ ...s, spec: r.spec, title: r.spec.title, can_undo: true, user_edited: true }));
      setResult((x) => ({ ...x, [slide.id]: { ...(x[slide.id] || {}), warnings: r.warnings } }));
    }).then(() => load(true));
  };
  const ask = (q) => {
    const sl = slide;
    const id = addMsg({ text: q, tag: scopeLabel[scope], pending: true });
    return run('ask', async () => {
      try {
        const r = await api.ask(rid, { text: q, scope, slide_id: sl?.id || null, section_key: sl && !isSystem(sl) ? sl.section_key : null });
        if (r.mode === 'done' || r.mode === 'slide') {
          updateMsg(id, answerOf(r, id));
          await load(true);
        } else if (r.mode === 'job') {
          pendingAsk.current = { jobId: r.job_id, msgId: id };
          updateMsg(id, { pending: false, reply: t('Working on: {s}', { s: (r.sections || []).join(', ') }), notes: (r.notes || []) });
          await reload();
        } else {
          updateMsg(id, { pending: false, tone: 'warn', reply: r.error || r.clarification || t('Nothing was changed. Say which slide or section you mean.'), notes: [...(r.notes || []), ...manualNote(r)] });
        }
      } catch (e) {
        updateMsg(id, { pending: false, tone: 'warn', reply: errText(e) });
      }
    });
  };
  const undoAi = () => run('undoai', async () => { await api.undoAsk(rid); await Promise.all([load(true), reload()]); toast(t('Undone.')); });
  const add = (layout = 'bullets') => run('add', async () => { const r = await api.addSlide(rid, slide?.id || null, layout); await load(); setSel(r.id); });
  const del = () => window.confirm(t('Delete this slide?')) && run('del', async () => { await api.deleteSlide(rid, slide.id); await load(); });
  const drop = (to) => { const id = drag.current; drag.current = null; if (id && id !== deck.slides[to]?.id) run('mv', async () => { await api.moveSlide(rid, id, to); await load(true); }); };
  const download = () => run('dl', async () => { const { name, blob } = await api.downloadDeck(rid); saveBlob(blob, name); toast(t('PowerPoint file saved: {n} slides.', { n: deck.export.slides })); });
  const jump = (id) => setSel(id);

  const res = slide ? result[slide.id] : null;
  const attn = deck.attention || [];
  const saving = busy === 'edit';
  const scopeLabel = { slide: t('This slide'), section: t('This section'), deck: t('Whole deck') };
  const failed = job?.status === 'failed' && dismissed !== job.id ? job : null;
  const sources = slide ? [...new Map(slide.claims.flatMap((cl) => cl.evidence).filter((e) => e.source).map((e) => [e.source, e])).values()] : [];
  const kindOf = (e) => (e.origin === 'web' ? 'web' : /\.pptx?\b/i.test(e.source) ? 'pptx' : /\.xlsx?\b/i.test(e.source) ? 'xlsx' : 'pdf');

  return (
    <div className="stage stage-report">
      <header className="stage-head compact">
        <div>
          <p className="eyebrow">{t('Step 2 · Draft')}</p>
          <h1 className="display md">{t('Your draft is ready.')} <em>{t('Adjust it, then download.')}</em></h1>
        </div>
        <span className="muted small">{saving ? <><Spin size={12} /> {t('Saving…')}</> : <><Check size={13} /> {t('Saved automatically')}</>}</span>
      </header>

      {working && <div className="banner" role="status"><Loader2 size={18} className="spin" /><div><strong>{job.progress?.log?.slice(-1)[0] || t('Working…')}</strong><span>{t('The slides can be edited again when this is done.')}</span></div></div>}
      {failed && <div className="banner"><AlertTriangle size={18} /><div><strong>{t('The last change could not be made')}</strong><span>{failed.error} {t('Your draft is as it was.')}</span></div><button className="btn sm" onClick={() => setDismissed(failed.id)}>{t('OK')}</button></div>}

      <div className="rep-grid">
        <aside className="rail" aria-label={t('Slides')}>
          {deck.slides.map((s, i) => (
            <button key={s.id} className={`thumb${i === idx ? ' on' : ''}`} draggable={editable && !isSystem(s)} onDragStart={() => { drag.current = s.id; }} onDragOver={(e) => e.preventDefault()} onDrop={() => drop(i)}
              onClick={() => setSel(s.id)} aria-label={t('Slide {n}', { n: i + 1 })} title={s.shares_with_next ? t('In the file these two share one page') : undefined}>
              <span className="t-n">{i + 1}</span>
              <span className="t-frame"><SlideCanvas spec={s.spec} tview={s.tview} layouts={layouts} theme={theme} page={i + 1} lang={lang} rid={rid} /></span>
              {s.attention > 0 && <span className="t-stale" title={t('open flags')} />}
            </button>
          ))}
          {editable && <button className="thumb add" onClick={() => add()} disabled={!!busy} aria-label={t('Add slide')}><span className="t-frame add-frame"><Plus size={18} /> {t('Add slide')}</span></button>}
        </aside>

        <main className="canvas-col">
          <div className="canvas-bar">
            <span className="tpl"><FileText size={14} /> {deck.design?.basis === 'previous' ? t('Look of previous report: {name}', { name: deck.design.name }) : deck.design?.basis === 'template' ? deck.design.name : t('Own design')}</span>
            <button className="btn quiet sm" onClick={() => setDrawer('sources')}><Layers size={14} /> {t('Material')}</button>
            <button className="btn quiet sm" onClick={() => setDrawer('add')}><Plus size={14} /> {t('Add material')}</button>
            <span className="grow" />
            {deck.template_mode && <button className={`btn quiet sm${exact ? ' on' : ''}`} aria-pressed={exact} onClick={() => setExact(!exact)}><Eye size={14} /> {exact ? t('Edit view') : t('Exact view')}</button>}
            <button className="iconbtn" disabled={idx <= 0} onClick={() => setSel(deck.slides[idx - 1].id)} aria-label={t('Previous slide')}><ChevronLeft size={18} /></button>
            <span className="small muted">{t('Slide {n} of {total}', { n: idx + 1, total: deck.slides.length })}</span>
            <button className="iconbtn" disabled={idx >= deck.slides.length - 1} onClick={() => setSel(deck.slides[idx + 1].id)} aria-label={t('Next slide')}><ChevronRight size={18} /></button>
          </div>
          <div className="canvas">
            {exact && deck.template_mode ? <ExactView rid={rid} deck={deck} idx={idx} toast={toast} /> : (
              <div className={`lv-slide${editable && !slide.locked ? ' editable' : ''}`}>
                <SlideCanvas key={slide.id} spec={slide.spec} tview={slide.tview} layouts={layouts} theme={theme} page={idx + 1} lang={lang} rid={rid} onChange={editable && !slide.locked ? edit : undefined} />
              </div>
            )}
          </div>
          {deck.template_mode && !exact && <p className="canvas-hint"><Lock size={13} /> {t('The preview shows the content only. The PowerPoint file you download keeps every slide of your template exactly: wording, colours, fonts and order.')}</p>}
          <p className="canvas-hint"><Info size={13} /> {slide.locked ? t('This slide is generated from the others and cannot be edited.') : editable ? t('Click any text on the slide to edit it.') : t('The draft is being updated; editing is back in a moment.')}</p>
          {res?.warnings?.map((n, i) => <p key={i} className="canvas-hint"><AlertTriangle size={13} /> {n}</p>)}
          {sources.length > 0 && (
            <div className="slide-src">
              <span className="muted small">{t('Sources on this slide')}</span>
              {sources.map((e) => <span key={e.source} className="src-pill" title={e.quote || e.statement}><SourceIcon kind={kindOf(e)} size={13} /> {e.source}</span>)}
              <button className="textlink small" onClick={() => setWhy(!why)}>{why ? t('Hide evidence') : t('Show evidence')}</button>
            </div>
          )}
          {why && <section className="card pad"><h2>{t('Why does this slide say that?')}</h2><Why key={slide.id} slide={slide} /></section>}
        </main>

        <aside className="panel">
          <AskAI
            scopes={['slide', 'section', 'deck'].map((k) => ({ key: k, label: scopeLabel[k], disabled: k === 'section' && isSystem(slide) }))}
            scope={scope} onScope={setScope}
            target={scope === 'slide' ? t('Slide {n}', { n: idx + 1 }) : scope === 'section' ? t('Section “{s}”', { s: slide.section }) : t('All {n} slides', { n: deck.slides.length })}
            thread={thread} busy={busy === 'ask'} toast={toast} onSend={ask}
            disabled={!editable || (scope === 'slide' && slide.locked)}
            disabledNote={!editable ? t('The draft is being updated; Ask AI is back in a moment.') : scope === 'slide' && slide.locked ? t('This slide is generated from the others; ask on the section or the whole deck instead.') : null}
            restore={deck.ai_undo ? { label: deck.ai_undo.label, onUndo: undoAi } : null}
            placeholder={scope === 'slide' ? t('e.g. “Elaborate this a little more”, “Turn the table into a bar chart”, “Make the headline green”') : scope === 'section' ? t('e.g. “Add a chart to every slide that has figures”, “Go into more detail on the risks”') : t('e.g. “All headlines green”, “Remove the footer from all slides”, “Shorter overall, for senior management”')}
          />

          <section className="card pad">
            <div className="card-head"><h2>{t('Checks')}</h2><span className={`pill ${attn.length ? 'warn' : 'good'}`}>{attn.length ? t('{n} to look at', { n: attn.length }) : t('All clear')}</span></div>
            <Checks items={attn} rid={rid} toast={toast} reload={reload} load={load} onJump={jump} />
          </section>
          {deck.template_mode && deck.template_choice && (
            <section className="card pad">
              <div className="card-head"><h2>{t('Box ticked on the template slides')}</h2></div>
              <div className="row small" style={{ gap: 8, alignItems: 'center' }}>
                {['information', 'decision'].map((v) => (
                  <button key={v} className={`chip ${deck.template_choice.value === v ? 'on' : ''}`} onClick={async () => { try { await api.setDeckChoice(rid, v); await load(true); } catch (e) { toast(errText(e), 'warn'); } }}>{v === 'information' ? t('Information') : t('Decision')}</button>
                ))}
                {deck.template_choice.chosen && <button className="textlink" onClick={async () => { try { await api.setDeckChoice(rid, null); await load(true); } catch (e) { toast(errText(e), 'warn'); } }}>{t('Decide automatically')}</button>}
              </div>
              <p className="muted small">{deck.template_choice.chosen ? t('You chose this box.') : t('Chosen from your brief: Decision when a decision is requested or the deck has a decision slide, otherwise Information.')}</p>
            </section>
          )}
          {deck.template_mode && <TemplateCheck check={deck.template_check} onJump={(n) => { const sl = deck.slides[n - 1]; if (sl) setSel(sl.id); }} />}

          <section className="card pad">
            <h2>{t('Speaker notes')} <span className="muted small">· {t('slide {n}', { n: idx + 1 })}</span></h2>
            <textarea key={slide.id + (slide.spec.notes || '').length} className="notes" rows={4} defaultValue={slide.spec.notes || ''} disabled={!editable || slide.locked}
              placeholder={t('What you want to say on this slide')} aria-label={t('Speaker notes')}
              onBlur={(e) => { if (e.target.value !== (slide.spec.notes || '')) edit({ ...slide.spec, notes: e.target.value }); }} />
            {editable && !slide.locked && !['_title', '_summary', '_decision'].includes(slide.section_key) && <button className="btn quiet sm" disabled={!!busy} onClick={del}><Trash2 size={14} /> {t('Delete slide')}</button>}
          </section>
        </aside>
      </div>

      <ActionBar>
        <div className="ab-text">
          <strong>{attn.length ? t(attn.length > 1 ? '{n} points need attention' : '{n} point needs attention', { n: attn.length }) : t('Ready to download')}</strong>
          <span>{deck.export.shared > 0 ? t('The file has {n} slides: short sections that follow each other share a page. You can adjust that in PowerPoint.', { n: deck.export.slides }) : t('Nothing here stops you from downloading the draft.')}</span>
        </div>
        <button className="btn quiet" onClick={() => go('brief')}><ArrowLeft size={16} /> {t('Brief')}</button>
        <button className="btn primary lg" disabled={!!busy || working} onClick={download}>{busy === 'dl' ? <Spin /> : <Download size={17} />} {t('Download PowerPoint')}</button>
      </ActionBar>

      {drawer && <Material rid={rid} sections={sections} toast={toast} onClose={() => setDrawer(false)} start={drawer === true ? 'sources' : drawer} job={job} undo={deck.ai_undo} onChanged={() => load(true)} onShow={jump}
        onStarted={async () => { await reload(); }} onUndo={undoAi} />}
    </div>
  );
}

// ------------------------------------------------------------------------------------------ the screen
export default function LiveDraft({ rid, c, reload, layouts, lang, toast, go, offline }) {
  const [busy, run] = useAction(toast);
  const working = ['COLLECTING', 'ANALYSING', 'FINDINGS_REVIEW', 'GENERATING'].includes(c.state) || (c.job?.status === 'failed' && ['research', 'generate'].includes(c.job.kind) && !c.deck);
  if (['SETUP', 'OUTLINE_REVIEW'].includes(c.state) && !(c.job?.status === 'failed' && c.job.kind === 'research')) {
    return <div className="lv-stage"><Empty icon={<Sparkles size={24} />} title={t('The draft is made after the brief')}>{t('Approve the outline in the brief to start. Research, analysis and the slides then run in one go.')}
      <button className="btn primary" onClick={() => go('brief')}>{t('To the brief')}</button></Empty></div>;
  }
  if (!c.deck && working) {
    const retry = () => run('retry', async () => { await (c.state === 'FINDINGS_REVIEW' ? api.buildDeck(rid) : api.rerun(rid, null)); await reload(); });
    const cancel = () => run('cancel', async () => { await api.cancelJob(rid); await reload(); toast(t('Stopped. Nothing already made was lost.')); });
    return <Running rid={rid} c={c} busy={busy} onRetry={retry} onCancel={cancel} offline={offline} />;
  }
  if (!c.deck && c.state !== 'DECK_REVIEW') return <div className="lv-stage"><p className="muted"><Spin /> {t('Loading…')}</p></div>;
  return <Editor rid={rid} c={c} reload={reload} layouts={layouts} lang={lang} toast={toast} />;
}
