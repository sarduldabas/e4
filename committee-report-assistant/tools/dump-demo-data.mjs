// Prints the content of the demo report (both languages) as JSON, so that the sample PowerPoint/PDF can be built from the same text.
//   node tools/dump-demo-data.mjs > /tmp/demo-data.json      (used by e2e/make_sample_deck.py)
import { setLang, t } from '../src/i18n.js';
import * as D from '../src/data.js';

const out = {};
for (const lang of ['en', 'de']) {
  setLang(lang);
  const committee = lang === 'de' ? 'Technischer Entwicklungsausschuss' : 'Technical Development Committee';
  const slides = D.buildSlides(D.SECTIONS, { qc: 'range', title: lang === 'de' ? 'Dual-Sourcing-Strategie für Hochvolt-Batteriezellen' : 'Dual-sourcing strategy for high-voltage battery cells', committee, date: '2026-12-03', version: 'v2' })
    .map((s) => ({ id: s.id, layout: s.layout, title: D.slideText(s.title, 'range'), bullets: s.bullets.map((b) => D.slideText(b, 'range')), decision: s.decision ? D.slideText(s.decision, 'range') : null, notes: D.slideNotes(s) }));
  out[lang] = {
    committee, date: '03.12.2026', dept: t(D.USER.dept), qc: D.qcText('range'), slides,
    options: D.OPTIONS.map((o) => ({ ...o, name: t(o.name), sub: t(o.sub), qual: t(o.qual).replace('%QC%', D.qcText('range')), first: t(o.first) })),
    price: D.PRICE_SERIES, capacity: D.CAPACITY,
    risks: D.RISKS.map((r) => ({ ...r, name: t(r.name), mitigation: t(r.mitigation) })),
    milestones: D.MILESTONES.map((m) => ({ ...m, label: t(m.label), text: t(m.text) })),
    labels: { option: t('Option'), cost: t('Cell cost'), premium: t('Premium'), qual: t('Qualification'), first: t('First volume'), risk: t('Risk score') },
  };
}
console.log(JSON.stringify(out));
