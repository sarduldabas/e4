// The report structure of the brief stage. It is proposed from the template and / or a previous report (read by the template analyst),
// or from the brief alone. The author reviews it here: drag sections into another order, add a section anywhere, leave one out, rename it,
// give a comment per section, and write general wishes. Everything is optional; nothing changes without the author.
import { Fragment, useRef, useState } from 'react';
import { Check, ChevronDown, ChevronUp, FileText, GripVertical, Loader2, Lock, MessageSquare, Plus, Sparkles, X } from 'lucide-react';
import { t } from '../i18n.js';

const MODE_TEXT = {
  template: 'Taken from your template. Reorder, rename or leave out sections. The analysis follows this structure.',
  previous: 'Taken from your previous report. Reorder, rename or leave out sections. The analysis follows this structure.',
  both: 'Built from your template and your previous report. Reorder, rename or leave out sections. The analysis follows this structure.',
  topic: 'Suggested from your brief and the committee. Reorder, rename or leave out sections, or add your own. The analysis follows this structure.',
};
const FRAME_TEXT = {
  template: 'Your template is final: every slide of it stays in the report, in this order, with its own wording, colours and fonts. The sections below are its slides that get content. You can add your own sections and comments.',
  previous: 'Your previous report is the template: its slides, order and look are taken over. The sections below are its slides that get new content; headings follow the new messages. You can add your own sections and comments.',
};
const ROLE = { template: 'Template', prior_report: 'Previous report' };
const FILL = { empty: 'empty', 'partly filled': 'partly filled', filled: 'filled' };

function Reading({ info }) {
  const [more, setMore] = useState(true);
  const refs = info?.references || [];
  const dropped = info?.dropped || [];
  const points = info?.open_points || [];
  if (!info || (!refs.length && !info.reading && !points.length)) return null;
  return (
    <div className="st-read">
      <button type="button" className="st-read-h" onClick={() => setMore((v) => !v)} aria-expanded={more}>
        <Sparkles size={14} /> <strong>{refs.length ? t('How I read your files') : t('How I built this')}</strong>
        <span className="grow" />{more ? <ChevronUp size={15} /> : <ChevronDown size={15} />}
      </button>
      {more && (
        <div className="st-read-b">
          {refs.length > 0 && (
            <p className="st-refs">
              {refs.map((r) => (
                <span key={`${r.role}-${r.name}`} className="pill info"><FileText size={12} /> {t(ROLE[r.role] || r.role)}: {r.name}
                  {r.units ? ` · ${t('{n} parts', { n: r.units })}` : ''}{FILL[r.fill] ? ` · ${t(FILL[r.fill])}` : ''}</span>
              ))}
            </p>
          )}
          {info.reading && <p className="st-reading">{info.reading}</p>}
          {dropped.length > 0 && (
            <div><p className="st-sub">{t('Not turned into sections')}</p>
              <ul className="st-list">{dropped.map((d, i) => <li key={i}><strong>{d.title}</strong>{d.reason ? <span className="muted"> · {d.reason}</span> : null}</li>)}</ul></div>
          )}
          {points.length > 0 && (
            <div><p className="st-sub">{t('Please check')}</p>
              <ul className="st-list">{points.map((p, i) => <li key={i}>{p}</li>)}</ul></div>
          )}
          {refs.some((r) => r.warnings?.length) && (
            <p className="muted small">{refs.flatMap((r) => r.warnings || []).slice(0, 2).join(' · ')}</p>
          )}
        </div>
      )}
    </div>
  );
}

const ROLE_PILL = { cover: 'Cover', closing: 'Closing', agenda: 'Agenda', static: 'Fixed', hidden: 'Hidden', summary: 'Summary', decision: 'Decision', sources: 'Sources', content: 'Section' };

function Overview({ info }) {
  const [more, setMore] = useState(false);
  const fr = info?.frames || [];
  if (!fr.length) return null;
  return (
    <div className="st-read">
      <button type="button" className="st-read-h" onClick={() => setMore((v) => !v)} aria-expanded={more}>
        <Lock size={14} /> <strong>{t('Your template: {n} slides, all kept', { n: fr.length })}</strong>
        <span className="grow" />{more ? <ChevronUp size={15} /> : <ChevronDown size={15} />}
      </button>
      {more && (
        <ol className="st-frames">
          {fr.map((f) => (
            <li key={f.n}><span className="o-num">{String(f.n).padStart(2, '0')}</span> <strong>{f.title || t('(no heading)')}</strong>
              <span className="pill">{t(ROLE_PILL[f.role] || f.role)}</span>
              <span className="muted small"> {f.action}{f.places?.length ? ` · ${f.places.map((p) => p.label || p.kind).join(', ')}` : ''}</span></li>
          ))}
        </ol>
      )}
    </div>
  );
}

function Suggestions({ open, info, secs, editSecs, toggleSystem }) {
  const items = info?.suggestions || [];
  if (!items.length) return null;
  const extras = info?.extras || {};
  return (
    <div className="st-sugg">
      <p className="st-sub">{t('Suggestions that are not in your template')}</p>
      <p className="muted small tight">{t('These are my options, not part of your template. Nothing is added unless you add it.')}</p>
      <ul className="st-list">
        {items.map((x, i) => {
          const on = x.system ? !!extras[x.system] : secs.some((o) => o.title === x.title);
          return (
            <li key={`${x.system || x.title}-${i}`} className="st-sugg-row">
              <div className="grow"><strong>{x.title}</strong>{x.purpose ? <span className="muted"> · {x.purpose}</span> : null}
                {x.rationale ? <p className="muted small tight">{x.rationale}</p> : null}</div>
              {on ? <span className="pill good"><Check size={12} /> {t('Added')}</span>
                : <button type="button" className="btn sm" disabled={!open} onClick={() => (x.system ? toggleSystem(x.system, true) : editSecs((s) => { s.push({ title: x.title, purpose: x.purpose || '', required_inputs: x.required_inputs || [], layout: x.layout || null, suggested_slides: x.suggested_slides || 1, included: true, origin: 'user', note: '', guidance: x.guidance || '', basis: t('Suggested, added by you'), rationale: x.rationale || '' }); return s; }))}><Plus size={14} /> {t('Add')}</button>}
              {on && x.system && <button type="button" className="btn quiet sm" disabled={!open} onClick={() => toggleSystem(x.system, false)}>{t('Remove')}</button>}
            </li>
          );
        })}
      </ul>
    </div>
  );
}

export default function StructureCard({ open, secs, editSecs, busy, propose, info, wishes, setWishes, saveWishes, wishesChanged, toggleSystem }) {
  const [rename, setRename] = useState(null);
  const [notes, setNotes] = useState({});           // which rows show their comment field
  const [adding, setAdding] = useState(null);       // index to insert at, or null
  const [addText, setAddText] = useState('');
  const [from, setFrom] = useState(null);
  const [over, setOver] = useState(null);           // insertion index while dragging
  const rowRefs = useRef({});

  const included = secs.filter((o) => o.included).length;
  const mode = info?.mode || 'topic';
  const frames = info?.structure === 'frames';
  const move = (i, d) => editSecs((s) => { const j = i + d; if (j >= 0 && j < s.length) [s[i], s[j]] = [s[j], s[i]]; return s; });
  const drop = (to) => {
    if (from !== null && to !== null) editSecs((s) => { const [x] = s.splice(from, 1); s.splice(to > from ? to - 1 : to, 0, x); return s; });
    setFrom(null); setOver(null);
  };
  const commitAdd = () => {
    const title = addText.trim();
    if (title) editSecs((s) => { s.splice(adding, 0, { title, purpose: '', required_inputs: [], suggested_slides: 1, included: true, origin: 'user', note: '', guidance: '', basis: t('Added by you'), rationale: '' }); return s; });
    setAdding(null); setAddText('');
  };
  const addRow = (at) => (
    <li className="st-add" key="adding">
      <Plus size={14} />
      <input autoFocus value={addText} onChange={(e) => setAddText(e.target.value)} placeholder={t('Name of the new section')} aria-label={t('Name of the new section')}
        onKeyDown={(e) => { if (e.key === 'Enter') commitAdd(); if (e.key === 'Escape') { setAdding(null); setAddText(''); } }} />
      <button type="button" className="btn sm" onClick={commitAdd} disabled={!addText.trim()}>{t('Add')}</button>
      <button type="button" className="iconbtn sm" onClick={() => { setAdding(null); setAddText(''); }} aria-label={t('Cancel')}><X size={15} /></button>
    </li>
  );

  return (
    <section className="card pad st-card">
      <div className="card-head"><h2>{t('Report structure')}</h2>
        <span className="muted small">{secs.length ? t('{n} sections', { n: included }) : ''}{open && secs.length > 0 && <> · <button className="textlink" disabled={!!busy} onClick={() => propose()}>{busy === 'prop' ? t('Working…') : t('Propose again')}</button></>}</span></div>
      <p className="muted small tight">{t(frames ? FRAME_TEXT[info.frame_source] || FRAME_TEXT.template : MODE_TEXT[mode] || MODE_TEXT.topic)}</p>
      {frames && mode === 'both' && <p className="muted small tight">{t('Your previous report is only a reference for depth and content; the template decides the structure.')}</p>}
      {busy === 'prop' && secs.length > 0 && <p className="muted small"><Loader2 size={13} className="spin" /> {t('Reading your files and updating the structure…')}</p>}

      <Overview info={info} />
      <Reading info={info} />

      {secs.length === 0 ? (
        <p className="muted small">{busy === 'prop' ? <><Loader2 size={14} className="spin" /> {t('Working…')}</> : t('The structure appears here as soon as the topic is clear. It comes from your template or previous report, or from the topic and the committee.')}</p>
      ) : (
        <ol className="st-list-o" onDragOver={(e) => { if (from !== null) e.preventDefault(); }} onDrop={(e) => { e.preventDefault(); drop(over); }}>
          {secs.map((o, i) => {
            const k = o.key || `new-${i}`;
            const hasNote = !!(o.note || '').trim();
            const shown = notes[k];
            return (
              <Fragment key={k}>
                {adding === i && addRow(i)}
                <li ref={(el) => { rowRefs.current[k] = el; }} className={`st-row${o.included ? '' : ' off'}${from === i ? ' dragging' : ''}${over === i && from !== null ? ' drop-before' : ''}${over === i + 1 && i === secs.length - 1 && from !== null ? ' drop-after' : ''}`}
                  onDragOver={(e) => { if (from === null) return; e.preventDefault(); const r = e.currentTarget.getBoundingClientRect(); setOver(e.clientY < r.top + r.height / 2 ? i : i + 1); }}>
                  <div className="st-main">
                    <span className="st-grip" draggable={open && !o.locked} style={o.locked ? { visibility: 'hidden' } : undefined} title={t('Drag to move')} aria-label={t('Drag to move')}
                      onDragStart={(e) => { setFrom(i); e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', String(i)); const li = rowRefs.current[k]; if (li) e.dataTransfer.setDragImage(li, 12, 12); }}
                      onDragEnd={() => { setFrom(null); setOver(null); }}><GripVertical size={16} /></span>
                    <span className="o-num">{String(i + 1).padStart(2, '0')}</span>
                    {o.locked ? <span className="st-lock" title={t('A slide of your template: it stays as it is')}><Lock size={14} /></span> : <input type="checkbox" checked={o.included} disabled={!open} onChange={(e) => editSecs((x) => { x[i].included = e.target.checked; return x; })} aria-label={t('Include {title}', { title: o.title })} />}
                    {rename === i && !o.locked ? (
                      <input className="o-edit" autoFocus value={o.title} onChange={(e) => editSecs((x) => { x[i].title = e.target.value; return x; })} onBlur={() => setRename(null)} onKeyDown={(e) => e.key === 'Enter' && setRename(null)} aria-label={t('Section title')} />
                    ) : (
                      <button type="button" className="o-title" disabled={!open || o.locked} onClick={() => setRename(i)} title={o.locked ? t('The heading is the template\'s') : t('Click to rename')}>{o.title}</button>
                    )}
                    <span className="st-tools">
                      <button type="button" className={`iconbtn sm${hasNote ? ' has' : ''}`} onClick={() => setNotes((n) => ({ ...n, [k]: !n[k] }))} aria-expanded={!!shown}
                        aria-label={t('Comment on {title}', { title: o.title })} title={hasNote ? t('Your comment') : t('Add a comment')}><MessageSquare size={15} /></button>
                      <button type="button" className="iconbtn sm" disabled={!open} onClick={() => { setAdding(i + 1); setAddText(''); }} aria-label={t('Add a section below')} title={t('Add a section below')}><Plus size={15} /></button>
                      <button type="button" className="iconbtn sm" disabled={!open || i === 0 || o.locked} onClick={() => move(i, -1)} aria-label={t('Move up')}><ChevronUp size={15} /></button>
                      <button type="button" className="iconbtn sm" disabled={!open || i === secs.length - 1 || o.locked} onClick={() => move(i, 1)} aria-label={t('Move down')}><ChevronDown size={15} /></button>
                    </span>
                  </div>
                  {(o.basis || o.rationale) && (
                    <p className="st-why">{o.basis && <span className="st-basis">{o.basis}</span>}{o.rationale && <span className="muted"> {o.rationale}</span>}</p>
                  )}
                  {hasNote && !shown && <p className="st-note-view"><MessageSquare size={12} /> {o.note}</p>}
                  {shown && (
                    <div className="st-note">
                      {o.guidance && <p className="muted small"><strong>{t('Expected here')}:</strong> {o.guidance}</p>}
                      <textarea rows={2} disabled={!open} value={o.note || ''} placeholder={t('Your comment for this section, e.g. “only the key message, one slide”, “include the supplier audit”')}
                        onChange={(e) => editSecs((x) => { x[i].note = e.target.value; return x; })} aria-label={t('Comment on {title}', { title: o.title })} />
                    </div>
                  )}
                </li>
              </Fragment>
            );
          })}
          {adding === secs.length && addRow(secs.length)}
        </ol>
      )}

      <Suggestions open={open} info={info} secs={secs} editSecs={editSecs} toggleSystem={toggleSystem} />

      {open && secs.length > 0 && adding !== secs.length && (
        <button type="button" className="btn quiet sm st-addbtn" onClick={() => { setAdding(secs.length); setAddText(''); }}><Plus size={15} /> {t('Add section')}</button>
      )}

      {open && (
        <div className="st-wishes">
          <label htmlFor="st-wishes"><strong>{t('Anything else about the structure?')}</strong> <span className="muted small">{t('Optional')}</span></label>
          <textarea id="st-wishes" rows={2} value={wishes} onChange={(e) => setWishes(e.target.value)} onBlur={saveWishes}
            placeholder={t('e.g. “Risks before costs”, “keep it to six sections”, “the committee wants a section on supplier audits”')} />
          {wishesChanged && <button type="button" className="btn sm" disabled={!!busy} onClick={() => propose()}>{busy === 'prop' ? <Loader2 size={14} className="spin" /> : <Sparkles size={14} />} {t('Update the structure')}</button>}
        </div>
      )}
    </section>
  );
}
