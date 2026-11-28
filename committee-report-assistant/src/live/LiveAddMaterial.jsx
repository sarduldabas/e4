// Adding material after the first draft: drop files, links or a note; the new material is read (only that), the page shows which sections it affects,
// and only the sections the author ticks are written again. The whole step can be undone.
import { useCallback, useEffect, useRef, useState } from 'react';
import { AlertTriangle, Check, FileText, Link2, Plus, StickyNote, Trash2, Undo2, Upload } from 'lucide-react';
import { t } from '../i18n.js';
import { api } from './client.js';
import { Spin, bytes, useAction } from './kit.jsx';

const LEVEL = { high: ['Big change', 'warn'], medium: ['Some change', 'info'], low: ['Small change', ''] };

function Impact({ u, rid, toast, onStarted, onDismissed }) {
  const keys = Object.keys(u.sections);
  const [sel, setSel] = useState(() => Object.fromEntries(keys.map((k) => [k, ['high', 'medium'].includes(u.sections[k].level)])));
  const [busy, run] = useAction(toast);
  const chosen = keys.filter((k) => sel[k]);
  const order = [...keys].sort((a, b) => ['high', 'medium', 'low', 'none'].indexOf(u.sections[a].level) - ['high', 'medium', 'low', 'none'].indexOf(u.sections[b].level));
  return (
    <section className="lv-impact">
      <h3>{t('What the new material changes')}</h3>
      <p className="muted">{t('{f} read: {n} new findings{p}. Nothing in your draft has changed yet. Choose the sections to update; all other sections stay exactly as they are.', {
        f: [...u.files, ...u.links].join(', ') || '—', n: u.evidence_new, p: u.pictures_new ? t(', {n} new pictures proposed', { n: u.pictures_new }) : '' })}</p>
      {u.failed?.length > 0 && <div className="lv-banner warn"><AlertTriangle size={18} /><div><strong>{t('Could not be read')}</strong><span>{u.failed.map((f) => `${f.title}: ${f.error}`).join('; ')}</span></div></div>}
      {keys.length === 0 && <p className="muted">{t('The new material does not match any section of the report. It is in the library and can be used when you add a section.')}</p>}
      <ul className="lv-impact-list">
        {order.map((k) => { const s = u.sections[k]; const [lab, tone] = LEVEL[s.level] || LEVEL.low; return (
          <li key={k} className={sel[k] ? 'on' : ''}>
            <label><input type="checkbox" checked={!!sel[k]} onChange={(e) => setSel({ ...sel, [k]: e.target.checked })} />
              <span className="grow"><strong>{s.title}</strong>
                <span className="muted small"> {[t('{n} new findings', { n: s.new }), s.numbers ? t('{n} with figures', { n: s.numbers }) : null, s.pictures ? t('{n} pictures', { n: s.pictures }) : null].filter(Boolean).join(' · ')}</span></span>
              <span className={`pill ${tone}`}>{t(lab)}</span></label>
            {s.conflicts?.length > 0 && <ul className="lv-impact-sub warn">{s.conflicts.map((c, i) => <li key={i}><AlertTriangle size={12} /> {t('{e}: {o} before, {n} now', { e: c.entity, o: c.old, n: c.new })}{c.unit ? ` ${c.unit}` : ''}</li>)}</ul>}
            {s.may_answer?.length > 0 && <ul className="lv-impact-sub">{s.may_answer.map((q, i) => <li key={i}><Check size={12} /> {t('May answer: {q}', { q })}</li>)}</ul>}
            {s.examples?.length > 0 && <ul className="lv-impact-sub muted">{s.examples.map((x, i) => <li key={i}>{x}</li>)}</ul>}
            {sel[k] && s.edited_slides > 0 && <p className="lv-impact-edit small"><AlertTriangle size={12} /> {t('You edited {n} slide(s) here. They are written again, keeping your wording where possible. You can undo the whole step.', { n: s.edited_slides })}</p>}
          </li>); })}
      </ul>
      <div className="lv-impact-act">
        <button className="btn primary" disabled={!!busy || !chosen.length} onClick={() => run('apply', async () => { await api.materialApply(rid, u.id, chosen); await onStarted(); })}>
          {busy === 'apply' ? <Spin size={14} /> : <Check size={14} />} {t('Update {n} section(s)', { n: chosen.length })}</button>
        <button className="btn quiet" disabled={!!busy} onClick={() => run('dismiss', async () => { await api.materialDismiss(rid, u.id); await onDismissed(); })}>{t('Not now')}</button>
        <span className="muted small">{t('Reading the material cost little; updating costs about the same per section as the first draft.')}</span>
      </div>
    </section>
  );
}

export function AddMaterial({ rid, job, undo, toast, onStarted, onUndo }) {
  const [data, setData] = useState(null);
  const [links, setLinks] = useState([]);
  const [link, setLink] = useState('');
  const [note, setNote] = useState('');
  const [over, setOver] = useState(false);
  const [busy, run] = useAction(toast);
  const input = useRef(null);
  const load = useCallback(() => api.material(rid).then(setData).catch(() => setData({ pending: [], updates: [] })), [rid]);
  useEffect(() => { load(); }, [load, job?.id, job?.status]);
  const working = job?.kind === 'material' && ['queued', 'running'].includes(job.status);
  const upload = (files) => run('up', async () => { for (const f of files) { await api.upload(rid, f); } await load(); });
  const addNote = () => { const text = note.trim(); if (!text) return; setNote(''); upload([new File([text], `${t('Note')} ${new Date().toLocaleString('de-DE').replace(/[/:,]/g, '.').replace(/\s+/g, ' ')}.txt`, { type: 'text/plain' })]); };
  const addLink = () => { const u = link.trim(); if (/^https?:\/\//i.test(u) && !links.includes(u)) setLinks([...links, u]); setLink(''); };
  if (!data) return <p className="muted"><Spin /></p>;
  const pending = data.updates.find((u) => u.status === 'pending');
  const last = data.updates[0];
  const have = data.pending.length + links.length;
  return (
    <div className="lv-add">
      <p className="muted">{t('Forgot a file, or got new information? Add it here. Only the new material is read; your draft stays as it is until you choose which sections to update.')}</p>
      <div className={`lv-drop${over ? ' over' : ''}`} onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)}
        onDrop={(e) => { e.preventDefault(); setOver(false); upload([...e.dataTransfer.files]); }} onClick={() => input.current?.click()} role="button" tabIndex={0} onKeyDown={(e) => e.key === 'Enter' && input.current?.click()}>
        <Upload size={22} /><strong>{t('Drop files here or click to choose')}</strong>
        <span className="muted small">{t('PDF, Word, PowerPoint, Excel, e-mails, images, text · pictures in them become available for the slides')}</span>
        <input ref={input} type="file" multiple hidden onChange={(e) => { upload([...e.target.files]); e.target.value = ''; }} />
      </div>
      <div className="lv-add-row"><Link2 size={15} /><input className="lv-in" value={link} placeholder={t('Add a web link (https://…)')} onChange={(e) => setLink(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && addLink()} />
        <button className="btn sm" onClick={addLink} disabled={!link.trim()}><Plus size={13} /> {t('Add')}</button></div>
      <div className="lv-add-row top"><StickyNote size={15} /><textarea className="lv-in" rows={2} value={note} placeholder={t('Or type a note: new figures, a decision, a correction …')} onChange={(e) => setNote(e.target.value)} />
        <button className="btn sm" onClick={addNote} disabled={!note.trim() || !!busy}><Plus size={13} /> {t('Add')}</button></div>
      {busy === 'up' && <p className="muted small"><Spin size={13} /> {t('Uploading …')}</p>}

      {(have > 0) && !pending && !working && (
        <section className="lv-queue">
          <h3>{t('Waiting to be read')}</h3>
          <ul>{data.pending.map((f) => <li key={f.id}><FileText size={14} /><span className="grow">{f.name}</span><span className="muted small">{bytes(f.size)}</span>
            <button className="iconbtn" aria-label={t('Remove')} onClick={() => run('del', async () => { await api.deleteFile(rid, f.id); await load(); })}><Trash2 size={14} /></button></li>)}
            {links.map((u) => <li key={u}><Link2 size={14} /><span className="grow">{u}</span><button className="iconbtn" aria-label={t('Remove')} onClick={() => setLinks(links.filter((x) => x !== u))}><Trash2 size={14} /></button></li>)}</ul>
          <button className="btn primary" disabled={!!busy} onClick={() => run('read', async () => { await api.materialRead(rid, links); setLinks([]); await onStarted(); })}>{busy === 'read' ? <Spin size={14} /> : null} {t('Read the new material')}</button>
        </section>
      )}
      {working && <div className="lv-banner"><Spin /><div><strong>{job.progress?.log?.slice(-1)[0] || t('Working…')}</strong><span>{t('Only the new material is read; the rest of the draft is not touched until you choose.')}</span></div></div>}
      {job?.kind === 'material' && job.status === 'failed' && !working && <div className="lv-banner warn"><AlertTriangle size={18} /><div><strong>{t('This did not work')}</strong><span>{job.error}</span></div></div>}
      {pending && !working && <Impact key={pending.id} u={pending} rid={rid} toast={toast} onStarted={async () => { await onStarted(); await load(); }} onDismissed={load} />}
      {last?.status === 'applied' && !working && (
        <section className="lv-done"><Check size={16} /><span className="grow">{t('Updated: {s}. The other sections are unchanged.', { s: last.applied.map((k) => last.sections[k]?.title || k).join(', ') })}</span>
          {undo && <button className="btn sm" onClick={onUndo}><Undo2 size={13} /> {t('Undo')}</button>}</section>
      )}
    </div>
  );
}
