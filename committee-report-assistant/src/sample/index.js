// Ready-made sample files of the demo report. They are embedded into the single index.html at build time,
// so the demo link works without any other file next to it. Regenerate with e2e/make_sample_deck.py.
import deEn_pptx from './Committee_report_sample_en.pptx?inline';
import en_pdf from './Committee_report_sample_en.pdf?inline';
import de_pptx from './Committee_report_sample_de.pptx?inline';
import de_pdf from './Committee_report_sample_de.pdf?inline';

export const SAMPLE_FILES = { en: { pptx: deEn_pptx, pdf: en_pdf }, de: { pptx: de_pptx, pdf: de_pdf } };
