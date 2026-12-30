/* Michael Yoto Maker — multi-sheet document helpers
 *
 * A document is an ordered list of ordinary project pages. Sheet Studio keeps
 * editing one active project page, so the existing layer/undo/render code does
 * not need to know about the other pages. These helpers stay DOM-free so the
 * page lifecycle can be unit tested directly.
 */
(function (YM) {
  'use strict';

  const Sheets = (YM.Sheets = {});
  Sheets.MAX_SHEETS = 30;

  Sheets.countDesigns = (project) =>
    project && Array.isArray(project.cards) ? project.cards.filter((card) => YM.hasContent(card)).length : 0;

  Sheets.documentHasDesigns = (sheets) =>
    Array.isArray(sheets) && sheets.some((project) => Sheets.countDesigns(project) > 0);

  /**
   * Make a blank page with the same printable setup as the page in front of
   * the user. Only settings are copied: no artwork, atlas metadata or layers.
   */
  Sheets.newBlank = (docName, template) => {
    if (!template || !template.page || !template.card) throw new Error('A sheet template is required');
    const now = new Date().toISOString();
    const project = YM.newProject({ name: docName || template.name || 'Untitled sheet' });
    project.id = YM.uid('sheet');
    project.name = docName || template.name || 'Untitled sheet';
    project.page = YM.clone(template.page);
    project.card = YM.clone(template.card);
    project.layout = YM.clone(template.layout || { auto: true, cols: 3, rows: 3 });
    project.cards = [];
    project.createdAt = now;
    project.updatedAt = now;
    YM.applyLayout(project);
    return project;
  };

  /** The v2 autosave and .mym payload: every page travels together. */
  Sheets.makePayload = (sheets, activeIndex, docId) => {
    if (!Array.isArray(sheets) || !sheets.length) throw new Error('A document needs at least one sheet');
    const active = Math.max(0, Math.min(sheets.length - 1, Math.round(Number(activeIndex) || 0)));
    return {
      app: 'michael-yoto-maker',
      version: 2,
      savedAt: new Date().toISOString(),
      name: sheets[active].name || sheets[0].name || 'Untitled sheet',
      docId: docId || YM.uid('doc'),
      activeSheet: active,
      sheets,
    };
  };

  /** Sort/validate the indexes of sheets ticked for export. */
  Sheets.exportSelection = (selected, total) => {
    const picked = selected != null && typeof selected[Symbol.iterator] === 'function' ? Array.from(selected) : [];
    return Array.from(new Set(picked))
      .filter((i) => Number.isInteger(i) && i >= 0 && i < total)
      .sort((a, b) => a - b);
  };

  /** Default export selection: designed pages, or the active page if all are blank. */
  Sheets.defaultExportSelection = (sheets, activeIndex) => {
    const designed = (sheets || []).map((p, i) => (Sheets.countDesigns(p) > 0 ? i : -1)).filter((i) => i >= 0);
    if (designed.length) return designed;
    const total = (sheets || []).length;
    return total ? [Math.max(0, Math.min(total - 1, activeIndex || 0))] : [];
  };
})(window.YM);
