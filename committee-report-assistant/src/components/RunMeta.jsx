// Small helpers for the progress screens (Demo and Live): how long a run has been going, a ticking clock, and the browser tab title.
import { useEffect, useRef, useState } from 'react';
import { t } from '../i18n.js';

/** 45 s · 2 min 15 s */
export const fmtDur = (sec) => {
  const v = Math.max(0, Math.round(sec));
  return v < 60 ? t('{s} s', { s: v }) : t('{m} min {s} s', { m: Math.floor(v / 60), s: v % 60 });
};
/** 2:15 (for lines of a log) */
export const clock = (sec) => { const v = Math.max(0, Math.round(sec)); return `${Math.floor(v / 60)}:${String(v % 60).padStart(2, '0')}`; };
/** The server writes UTC times without a zone. */
export const utc = (iso) => (iso ? new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`).getTime() : null);

/** Re-renders every `ms` while `on`; returns Date.now(). */
export function useNow(ms = 1000, on = true) {
  const [n, setN] = useState(Date.now());
  useEffect(() => {
    if (!on) return undefined;
    const id = setInterval(() => setN(Date.now()), ms);
    return () => clearInterval(id);
  }, [ms, on]);
  return n;
}

/** Puts the progress into the tab title, so a person working in another tab sees it; says "ready" when the run ends while the tab is in the background. */
export function useRunTitle(label, finished) {
  const base = useRef(typeof document !== 'undefined' ? document.title : '');
  useEffect(() => {
    document.title = `${label} · ${base.current}`;
  }, [label]);
  useEffect(() => () => {
    const original = base.current;
    if (finished && document.hidden) {
      document.title = `✓ ${t('Draft ready')} · ${original}`;
      const back = () => { if (!document.hidden) { document.title = original; document.removeEventListener('visibilitychange', back); } };
      document.addEventListener('visibilitychange', back);
    } else document.title = original;
  }, [finished]);
}
