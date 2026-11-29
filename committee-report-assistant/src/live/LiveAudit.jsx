// The agent log (live mode only): which agent did what, on which model, how many tokens, how long, and what the decisions were.
import { useCallback, useEffect, useMemo, useState } from 'react';
import { Activity, AlertTriangle, Bot, ChevronRight, Clock, Cpu, Download, RefreshCw, ScrollText, Zap } from 'lucide-react';
import { t } from '../i18n.js';
import { api } from './client.js';
import { errText, nf, Spin } from './kit.jsx';

const AGENT_DE = {
  'brief': 'Briefing', 'template-analyst': 'Vorlagen-Analyst', 'interviewer': 'Interviewer', 'document-reader': 'Dokument-Leser', 'source-planner': 'Quellenplaner', 'source-screener': 'Quellenprüfer',
  'evidence-extractor': 'Belegsammler', 'asset-curator': 'Bild- und Tabellenauswahl', 'web-search': 'Websuche', 'section-analyst': 'Abschnittsanalyst', 'verifier': 'Prüfer', 'red-team': 'Gegenprüfer', 'storyline-architect': 'Storyline',
  'analysis-planner': 'Analyseplaner', 'asset-analyst': 'Bildanalyst', 'edit-planner': 'Änderungsplaner', 'picture-placer': 'Bildplatzierer',
  'slide-writer': 'Folienautor', 'slide-editor': 'Folieneditor', 'feedback-interpreter': 'Rückmeldungs-Interpret', 'web-researcher': 'Web-Recherche',
};
const name = (id) => (t('Language') === 'Sprache' ? AGENT_DE[id] || id : id);
const ms = (v) => (v >= 60000 ? `${Math.floor(v / 60000)} min ${Math.round((v % 60000) / 1000)} s` : v >= 1000 ? `${(v / 1000).toFixed(1)} s` : `${v} ms`);
const KIND = { outline: 'Outline', research: 'Research and draft', collect: 'Research', analyse: 'Analysis', generate: 'Slides', ask: 'Ask AI', feedback: 'Feedback', material: 'New material', other: 'Other calls' };
const fellBack = (r) => r.mode !== 'llm' && r.status === 'ok' && /^model (not used|temporarily skipped)/.test(r.note || '');
const modelName = (m) => m || t('Rules (no model)');
const csv = (rows) => rows.map((r) => r.map((v) => `"${String(v ?? '').replace(/"/g, '""')}"`).join(';')).join('\n');
const time = (iso) => new Date(iso).toLocaleTimeString(t('Language') === 'Sprache' ? 'de-DE' : 'en-GB', { hour: '2-digit', minute: '2-digit', second: '2-digit' });

const TIER_NOTE = { small: 'Screening, brief', standard: 'Evidence, research, feedback', strong: 'Analysis, storyline, slides, checks', vision: 'Reads scans and pictures' };

/** Which deployment each tier and agent goes to (from agents/.env), and a button that calls every one of them once. */
function Routing() {
  const [st, setSt] = useState(null);
  const [chk, setChk] = useState(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => { api.status().then(setSt).catch(() => setSt(null)); }, []);
  const r = st?.llm?.routing;
  if (!r) return null;
  const test = async () => { setBusy(true); try { setChk(await api.checkModels()); } catch (e) { setChk({ ok: false, error: errText(e), deployments: [] }); } finally { setBusy(false); } };
  const res = (d) => chk?.deployments?.find((x) => x.deployment === d);
  const cell = (d) => { const x = res(d); return x ? (x.ok ? <span className="ok">✓ {x.latency_ms} ms</span> : <span className="bad" title={x.error}>✗ {(x.error || '').slice(0, 60)}</span>) : null; };
  const rows = [['default', null, r.default], ...Object.entries(r.tiers).map(([k, d]) => [k, TIER_NOTE[k], d])];
  return (
    <div className="card pad lv-routing">
      <div className="card-head"><h2>{t('Which model does what')}</h2>
        <button className="btn sm" disabled={busy} onClick={test}>{busy ? <Spin /> : <Cpu size={14} />} {t('Test the models')}</button></div>
      <p className="muted small">{t('Set in agents/.env: one deployment for everything, one per tier, or one per agent. The most specific setting wins.')}</p>
      <table className="lv-table">
        <thead><tr><th>{t('Tier')}</th><th>{t('Used for')}</th><th>{t('Deployment')}</th><th>{t('Test')}</th></tr></thead>
        <tbody>
          {rows.map(([k, note, d]) => <tr key={k}><td><strong>{k === 'default' ? t('Default') : k}</strong></td><td className="muted small">{note ? t(note) : t('Everything without its own setting')}</td><td className="mono">{d || '–'}</td><td>{d ? cell(d) : null}</td></tr>)}
          {Object.entries(r.agents || {}).map(([a, d]) => <tr key={a}><td><strong>{name(a)}</strong></td><td className="muted small">{t('Own setting for this agent')}</td><td className="mono">{d}</td><td>{cell(d)}</td></tr>)}
        </tbody>
      </table>
      {chk?.error && <p className="lv-err small">{chk.error}</p>}
    </div>
  );
}

function Tile({ icon, label, value, sub }) {
  return <div className="lv-tile">{icon}<b>{value}</b><span>{label}</span>{sub && <small>{sub}</small>}</div>;
}

export default function LiveAudit({ rid, c, toast }) {
  const [sum, setSum] = useState(null);
  const [runs, setRuns] = useState(null);
  const [events, setEvents] = useState([]);
  const [filter, setFilter] = useState('');
  const [model, setModel] = useState(undefined); // undefined: all models; null: the rules rows
  const [onlyBad, setOnlyBad] = useState(false);
  const [openRun, setOpenRun] = useState(null);
  const [io, setIo] = useState({});
  const load = useCallback(async () => {
    try { const [s, r, e] = await Promise.all([api.runSummary(rid), api.runs(rid), api.events(rid)]); setSum(s); setRuns(r); setEvents(e); } catch (er) { toast(errText(er), 'warn'); }
  }, [rid, toast]);
  useEffect(() => { load(); }, [load]);
  useEffect(() => { if (!['COLLECTING', 'ANALYSING', 'GENERATING'].includes(c.state)) return undefined; const id = setInterval(load, 4000); return () => clearInterval(id); }, [c.state, load]);
  const showIo = async (id) => {
    setOpenRun(openRun === id ? null : id);
    if (!io[id] && openRun !== id) { try { const all = await api.runs(rid, true); setIo(Object.fromEntries(all.map((r) => [r.id, { input: r.input, output: r.output }]))); } catch (e) { toast(errText(e), 'warn'); } }
  };
  const shown = useMemo(() => (runs || []).filter((r) => (!filter || r.agent === filter) && (model === undefined || (r.mode === 'llm' && r.model ? r.model : null) === model) && (!onlyBad || r.status !== 'ok' || fellBack(r))), [runs, filter, model, onlyBad]);
  const download = () => {
    const head = ['time', 'agent', 'mode', 'model', 'status', 'tokens_in', 'tokens_out', 'ms', 'note'];
    const body = (runs || []).map((r) => [r.at, r.agent, r.mode, r.model, r.status, r.usage?.prompt_tokens, r.usage?.completion_tokens, r.duration_ms, r.error || r.note]);
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([`\ufeff${csv([head, ...body])}`], { type: 'text/csv;charset=utf-8' }));
    a.download = `agent-log-${rid}.csv`; a.click(); URL.revokeObjectURL(a.href);
  };
  if (!sum || !runs) return <div className="lv-stage"><p className="muted"><Spin /> {t('Loading…')}</p></div>;
  const tot = sum.total; const tokens = tot.prompt_tokens + tot.completion_tokens;
  const maxMs = Math.max(1, ...sum.agents.map((a) => a.duration_ms));
  return (
    <div className="lv-stage wide">
      <div className="stage-head compact">
        <div><p className="eyebrow">{t('Agent log')}</p><h1 className="display md">{t('Who did what')}</h1></div>
        <div className="row gap"><button className="btn sm" onClick={download} disabled={!runs.length}><Download size={14} /> {t('Download as CSV')}</button>
          <button className="btn sm" onClick={load}><RefreshCw size={14} /> {t('Refresh')}</button></div>
      </div>
      <div className="lv-tiles">
        <Tile icon={<Bot size={18} />} label={t('agent calls')} value={nf(tot.calls)} sub={t('{a} on a model · {b} on rules', { a: tot.llm, b: tot.rules })} />
        <Tile icon={<Zap size={18} />} label={t('tokens')} value={nf(tokens)} sub={t('{a} in · {b} out', { a: nf(tot.prompt_tokens), b: nf(tot.completion_tokens) })} />
        <Tile icon={<Clock size={18} />} label={t('agent time')} value={ms(tot.duration_ms)} sub={t('parallel calls overlap')} />
        <Tile icon={<Activity size={18} />} label={t('errors')} value={nf(tot.errors)} sub={tot.errors ? t('see the table') : t('none')} />
      </div>
      {tot.rules > 0 && tot.llm === 0 && <div className="lv-banner warn"><Cpu size={20} /><div><strong>{t('No call used a language model')}</strong><span>{t('All agents ran on their fixed rules. Configure the Foundry deployment in agents/.env to get the real analysis.')}</span></div></div>}
      {tot.fallbacks > 0 && <div className="lv-banner warn"><AlertTriangle size={20} /><div><strong>{t('{n} call(s) fell back to the rules after the model failed', { n: tot.fallbacks })}</strong>
        <span>{t('The answer was still produced, but with the simple fixed rules. Check the reason in the call list.')} <button className="linkbtn" onClick={() => { setOnlyBad(true); setModel(undefined); }}>{t('Show these calls')}</button></span></div></div>}
      <Routing />
      <div className="card pad">
        <div className="card-head"><h2>{t('By model')}</h2><span className="muted small">{t('Tokens are counted under the deployment that answered. Click a row to filter the calls below.')}</span></div>
        {sum.models.length === 0 ? <p className="muted">{t('No agent has run yet.')}</p> : (
          <table className="lv-table">
            <thead><tr><th>{t('Model')}</th><th className="r">{t('Calls')}</th><th className="r">{t('Tokens in')}</th><th className="r">{t('Tokens out')}</th><th>{t('Share of tokens')}</th><th className="r">{t('Average time')}</th><th className="r">{t('Slowest')}</th><th className="r">{t('Errors')}</th><th>{t('Used by')}</th></tr></thead>
            <tbody>{sum.models.map((m) => (
              <tr key={m.model || 'rules'} className={model === m.model ? 'on' : ''} onClick={() => setModel(model === m.model ? undefined : m.model)}>
                <td><strong>{modelName(m.model)}</strong>{!m.model && m.fallbacks > 0 && <div className="muted small">{t('{n} of them after a model failure', { n: m.fallbacks })}</div>}</td>
                <td className="r">{nf(m.calls)}</td><td className="r">{m.model ? nf(m.prompt_tokens) : '–'}</td><td className="r">{m.model ? nf(m.completion_tokens) : '–'}</td>
                <td>{m.model ? <><div className="lv-meter"><i style={{ width: `${Math.round(m.share * 100)}%` }} /></div><span className="muted small">{Math.round(m.share * 100)} %</span></> : <span className="muted small">–</span>}</td>
                <td className="r">{ms(m.avg_ms)}</td><td className="r">{ms(m.max_ms || 0)}</td><td className={`r${m.errors ? ' bad' : ''}`}>{m.errors}</td>
                <td className="muted small">{m.agents.map(name).join(', ')}</td>
              </tr>))}
              {sum.models.filter((m) => m.model).length > 1 && <tr className="total"><td><strong>{t('All models')}</strong></td><td className="r">{nf(sum.models.filter((m) => m.model).reduce((a, m) => a + m.calls, 0))}</td><td className="r">{nf(tot.prompt_tokens)}</td><td className="r">{nf(tot.completion_tokens)}</td><td colSpan={5} /></tr>}
            </tbody>
          </table>
        )}
      </div>
      {sum.steps?.length > 0 && (
        <div className="card pad">
          <div className="card-head"><h2>{t('By step')}</h2><span className="muted small">{t('What each step of the work used, in the order it ran.')}</span></div>
          <table className="lv-table">
            <thead><tr><th>{t('Step')}</th><th>{t('Started')}</th><th className="r">{t('Calls')}</th><th className="r">{t('Tokens in')}</th><th className="r">{t('Tokens out')}</th><th className="r">{t('Time')}</th><th>{t('Model')}</th></tr></thead>
            <tbody>{sum.steps.map((st, i) => (
              <tr key={st.job_id || `o${i}`}><td><strong>{t(KIND[st.kind] || st.kind)}</strong></td><td className="mono small">{time(st.first)}</td><td className="r">{nf(st.calls)}</td><td className="r">{nf(st.prompt_tokens)}</td><td className="r">{nf(st.completion_tokens)}</td>
                <td className="r">{ms(Math.max(0, new Date(st.last) - new Date(st.first)))}</td><td className="muted small">{st.models.join(', ') || t('Rules (no model)')}</td></tr>))}</tbody>
          </table>
        </div>
      )}
      <div className="card pad">
        <div className="card-head"><h2>{t('By agent')}</h2></div>
        {sum.agents.length === 0 ? <p className="muted">{t('No agent has run yet.')}</p> : (
          <table className="lv-table">
            <thead><tr><th>{t('Agent')}</th><th className="r">{t('Calls')}</th><th className="r">{t('Model')}</th><th className="r">{t('Rules')}</th><th className="r">{t('Errors')}</th><th className="r">{t('Tokens in')}</th><th className="r">{t('Tokens out')}</th><th>{t('Time')}</th></tr></thead>
            <tbody>{sum.agents.map((a) => (
              <tr key={a.agent} className={filter === a.agent ? 'on' : ''} onClick={() => setFilter(filter === a.agent ? '' : a.agent)}>
                <td><strong>{name(a.agent)}</strong><div className="muted small">{Object.entries(a.model_calls || {}).map(([m, n]) => `${m} ×${n}`).join(', ')}</div></td>
                <td className="r">{a.calls}</td><td className="r">{a.llm}</td><td className="r">{a.rules}</td><td className={`r${a.errors ? ' bad' : ''}`}>{a.errors}</td>
                <td className="r">{nf(a.prompt_tokens)}</td><td className="r">{nf(a.completion_tokens)}</td>
                <td><div className="lv-meter"><i style={{ width: `${(a.duration_ms / maxMs) * 100}%` }} /></div><span className="muted small">{ms(a.duration_ms)}</span></td>
              </tr>))}</tbody>
          </table>
        )}
      </div>
      <div className="card pad">
        <div className="card-head"><h2>{t('Every call')} {filter && <button className="pill info" onClick={() => setFilter('')}>{name(filter)} ×</button>}
          {model !== undefined && <button className="pill info" onClick={() => setModel(undefined)}>{modelName(model)} ×</button>}</h2>
          <span className="row gap"><label className="muted small lv-check"><input type="checkbox" checked={onlyBad} onChange={(e) => setOnlyBad(e.target.checked)} /> {t('Only problems')}</label>
            <span className="muted small">{t('{n} calls', { n: shown.length })}</span></span></div>
        <ul className="lv-runs">
          {shown.map((r) => (
            <li key={r.id} className={r.status !== 'ok' ? 'bad' : ''}>
              <button onClick={() => showIo(r.id)} aria-expanded={openRun === r.id}>
                <ChevronRight size={14} className={openRun === r.id ? 'rot' : ''} />
                <span className="mono small">{time(r.at)}</span><strong>{name(r.agent)}</strong>
                <span className={`pill ${r.mode === 'llm' ? 'info' : ''}`}>{r.mode === 'llm' ? (r.model || t('model')) : t('rules')}</span>
                {r.status !== 'ok' && <span className="pill warn">{r.status}</span>}{fellBack(r) && <span className="pill warn">{t('fallback')}</span>}
                <span className="grow" />
                <span className="muted small">{r.usage?.prompt_tokens != null ? `${nf(r.usage.prompt_tokens)} → ${nf(r.usage.completion_tokens)} ${t('tokens')}` : ''}</span>
                <span className="muted small lv-w">{ms(r.duration_ms || 0)}</span>
              </button>
              {(r.note || r.error) && <p className="muted small lv-rnote">{r.error || r.note}</p>}
              {openRun === r.id && <div className="lv-io">{io[r.id] ? <><h4>{t('Input')}</h4><pre>{JSON.stringify(io[r.id].input, null, 1)}</pre><h4>{t('Output')}</h4><pre>{JSON.stringify(io[r.id].output, null, 1)}</pre></> : <Spin />}</div>}
            </li>
          ))}
        </ul>
      </div>
      <div className="card pad">
        <div className="card-head"><h2><ScrollText size={17} /> {t('Decisions and state changes')}</h2></div>
        <ul className="lv-events">{events.slice(-60).reverse().map((e, i) => <li key={i}><span className="mono small">{time(e.at)}</span><strong>{e.kind.replace(/_/g, ' ')}</strong><span className="muted small">{Object.entries(e.payload || {}).map(([k, v]) => `${k}: ${typeof v === 'object' ? JSON.stringify(v) : v}`).join(' · ')}</span></li>)}</ul>
      </div>
    </div>
  );
}
