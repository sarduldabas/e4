// The versions of the draft: the current one (editable) and the earlier ones (their PowerPoint file, as it was when the version was closed).
import { useEffect, useState } from 'react';
import { Download, FilePlus2, Plus } from 'lucide-react';
import { t } from '../i18n.js';
import { Drawer } from '../components/ui.jsx';
import { api, saveBlob } from './client.js';
import { errText, Spin, useAction } from './kit.jsx';

export default function LiveVersions({ rid, c, reload, toast, onClose }) {
  const [info, setInfo] = useState(null);
  const [ask, setAsk] = useState(false);
  const [busy, run] = useAction(toast);
  useEffect(() => { api.versions(rid).then(setInfo).catch((e) => toast(errText(e), 'warn')); }, [rid, c.version]); // eslint-disable-line react-hooks/exhaustive-deps
  const start = () => run('start', async () => {
    const r = await api.startVersion(rid);
    setInfo(r); setAsk(false); await reload();
    toast(t('Version {v} started. The earlier version is kept as a file.', { v: `v${r.current}` }));
  });
  const download = (v) => run(`dl${v.no}`, async () => { const { name, blob } = await api.downloadVersion(rid, v.no); saveBlob(blob, name); });
  const cur = info?.versions?.find((v) => v.current);
  const earlier = (info?.versions || []).filter((v) => !v.current);
  return (
    <Drawer title={t('Versions')} onClose={onClose} width={480}>
      {!info ? <p className="muted"><Spin /> {t('Loading…')}</p> : <>
        <section className="ver-card current">
          <div className="ver-top"><span className="ver-badge">{cur?.label || c.version}</span><strong>{t('Current draft')}</strong><span className="pill warn">{t('Draft')}</span></div>
          <p className="muted small">{t('{n} slides', { n: c.counts?.slides ?? cur?.slides ?? 0 })} · {t('Changes are saved automatically')}</p>
        </section>
        {earlier.map((v) => (
          <section key={v.no} className="ver-card">
            <div className="ver-top"><span className="ver-badge">{v.label}</span><strong>{t('Earlier version')}</strong></div>
            <p className="muted small">{t('{n} slides', { n: v.slides })}{v.created ? ` · ${v.created}` : ''}</p>
            <button className="btn sm" disabled={!!busy || !v.file} onClick={() => download(v)}>{busy === `dl${v.no}` ? <Spin size={13} /> : <Download size={14} />} {t('Download PowerPoint')}</button>
          </section>
        ))}
        <section className="ver-card dashed">
          <div className="ver-top"><FilePlus2 size={18} /><strong>{t('Start a new version')}</strong></div>
          <p className="muted small">{t('Keeps the deck as it is now as {v}, with its PowerPoint file to download, and carries on with a copy as the next version. Use it before you change the draft after a meeting.', { v: cur?.label || c.version })}</p>
          {!ask
            ? <button className="btn sm" disabled={!info.can_start || !!busy} onClick={() => setAsk(true)}><Plus size={14} /> {t('Start new version')}</button>
            : <div className="row gap">
                <button className="btn primary sm" disabled={!!busy} onClick={start}>{busy === 'start' ? <Spin size={13} /> : null} {t('Yes, start it')}</button>
                <button className="btn quiet sm" disabled={!!busy} onClick={() => setAsk(false)}>{t('Not now')}</button>
              </div>}
          {!info.can_start && <p className="muted small">{t('A new version can be started once the draft is ready and nothing is running.')}</p>}
        </section>
      </>}
    </Drawer>
  );
}
