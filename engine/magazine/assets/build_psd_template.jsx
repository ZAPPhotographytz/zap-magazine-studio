// ZAP Wedding Magazine · optional layered PSD builder (ExtendScript)
// Photoshop > File > Scripts > Browse... > this file. Builds one PSD per page next to this script.
// Photos are placed as embedded Smart Objects from their original paths, contain-fitted (never cropped) and locked.
#target photoshop
var SPEC = /*__SPEC__*/;
var GROUP_NAMES = ["", "01 — Background", "02 — Photographs", "03 — Identity", "04 — Headlines",
  "05 — Text", "06 — Story", "07 — Story", "08 — Story", "09 — Credits", "10 — Page Number",
  "11 — Decorative Elements", "12 — Layout Guides"];
var FONTS = {}, LTR_FAILED = false, LOG = [], BOTTOMS = {};
function cID(s) { return charIDToTypeID(s); }
function sID(s) { return stringIDToTypeID(s); }
function px(v) { return new UnitValue(v, "px"); }
function num(u) { return (typeof u === "number") ? u : u.as("px"); }
function log(s) { LOG.push(s); }
function resolveFonts() {
  var have = {}; for (var i = 0; i < app.fonts.length; i++) have[app.fonts[i].postScriptName] = true;
  for (var k in SPEC.fonts) { var l = SPEC.fonts[k], c = l[l.length - 1];
    for (var j = 0; j < l.length; j++) if (have[l[j]]) { c = l[j]; break; } FONTS[k] = c; log(k + ": " + c); }
}
function solidFill(doc, hex, name) {
  var d = new ActionDescriptor(); var r = new ActionReference();
  r.putClass(sID("contentLayer")); d.putReference(cID("null"), r);
  var d2 = new ActionDescriptor(); d2.putString(cID("Nm  "), name);
  var d3 = new ActionDescriptor(); var c = new ActionDescriptor();
  c.putDouble(cID("Rd  "), parseInt(hex.substr(0, 2), 16));
  c.putDouble(cID("Grn "), parseInt(hex.substr(2, 2), 16));
  c.putDouble(cID("Bl  "), parseInt(hex.substr(4, 2), 16));
  d3.putObject(cID("Clr "), cID("RGBC"), c);
  d2.putObject(cID("Type"), sID("solidColorLayer"), d3);
  d.putObject(cID("Usng"), sID("contentLayer"), d2);
  executeAction(cID("Mk  "), d, DialogModes.NO);
  return doc.activeLayer;
}

function rectFill(doc, group, hex, name, r, el) {
  if (r && el && el.after && BOTTOMS[el.after] !== undefined) { r = [r[0], BOTTOMS[el.after] + el.dy, r[2], r[3]]; }
  if (r) { doc.selection.select([[r[0], r[1]], [r[0] + r[2], r[1]], [r[0] + r[2], r[1] + r[3]], [r[0], r[1] + r[3]]]); }
  else { doc.selection.deselect(); }
  var l = solidFill(doc, hex, name);
  doc.selection.deselect();
  l.move(group, ElementPlacement.INSIDE);
  return l;
}

function placeEmbedded(file) {
  var d = new ActionDescriptor();
  d.putPath(cID("null"), file);
  d.putEnumerated(cID("FTcs"), cID("QCSt"), cID("Qcsa"));
  var o = new ActionDescriptor();
  o.putUnitDouble(cID("Hrzn"), cID("#Pxl"), 0); o.putUnitDouble(cID("Vrtc"), cID("#Pxl"), 0);
  d.putObject(cID("Ofst"), cID("Ofst"), o);
  executeAction(cID("Plc "), d, DialogModes.NO);
  return app.activeDocument.activeLayer;
}

function layerWH(l) { var b = l.bounds; return [num(b[2]) - num(b[0]), num(b[3]) - num(b[1]), num(b[0]), num(b[1])]; }

// contain-fit with ONE uniform scale factor (never crops, never distorts)
function fitContain(l, box, align) {
  var s = layerWH(l);
  var k = Math.min(box[2] / s[0], box[3] / s[1]) * 100;
  l.resize(k, k, AnchorPosition.TOPLEFT);
  s = layerWH(l);
  var ha = align ? align.charAt(0) : "c", va = align ? align.charAt(1) : "c";
  var tx = ha == "l" ? box[0] : (ha == "r" ? box[0] + box[2] - s[0] : box[0] + (box[2] - s[0]) / 2);
  var ty = va == "t" ? box[1] : (va == "b" ? box[1] + box[3] - s[1] : box[1] + (box[3] - s[1]) / 2);
  l.translate(px(tx - s[2]), px(ty - s[3]));
}

// Sets paragraph direction to left-to-right and the Latin (single/every-line) composer on the active
// text layer. Fixes right-aligned text and moved punctuation when Photoshop's Middle Eastern
// (World-Ready) text engine is active.
function forceLTR() {
  try {
    var ref = new ActionReference(); ref.putEnumerated(cID("Lyr "), cID("Ordn"), cID("Trgt"));
    var tk = executeActionGet(ref).getObjectValue(sID("textKey"));
    var list = tk.getList(sID("paragraphStyleRange")), out = new ActionList();
    for (var i = 0; i < list.count; i++) {
      var range = list.getObjectValue(i);
      var ps = range.getObjectValue(sID("paragraphStyle"));
      ps.putEnumerated(sID("directionType"), sID("directionType"), sID("dirLeftToRight"));
      try { ps.putEnumerated(sID("textComposerEngine"), sID("textComposerEngine"), sID("textLatinCJKComposer")); } catch (e1) {}
      range.putObject(sID("paragraphStyle"), sID("paragraphStyle"), ps);
      out.putObject(sID("paragraphStyleRange"), range);
    }
    tk.putList(sID("paragraphStyleRange"), out);
    var d = new ActionDescriptor(); var r2 = new ActionReference();
    r2.putEnumerated(cID("TxLr"), cID("Ordn"), cID("Trgt"));
    d.putReference(cID("null"), r2); d.putObject(cID("T   "), cID("TxLr"), tk);
    executeAction(cID("setd"), d, DialogModes.NO);
  } catch (e) {
    if (!LTR_FAILED) { LTR_FAILED = true; log("WARNING: could not force left-to-right text: " + e); }
  }
}



function addText(doc, group, el) {
  var l = group.artLayers.add(); l.kind = LayerKind.TEXT; l.name = el.name;
  var t = l.textItem; t.kind = TextType.PARAGRAPHTEXT; t.contents = el.s; t.font = FONTS[el.f];
  t.size = px(el.sz); t.useAutoLeading = false; t.leading = px(el.ld); t.tracking = el.tr;
  var c = new SolidColor(); c.rgb.hexValue = el.c; t.color = c;
  t.justification = el.j == "c" ? Justification.CENTER : (el.j == "r" ? Justification.RIGHT : Justification.LEFT);
  t.width = px(el.r[2]); t.height = px(el.r[3]); t.position = [px(el.r[0]), px(el.r[1])];
  app.activeDocument.activeLayer = l; forceLTR();
}
function buildPage(pg, outDir) {
  var name = SPEC.name + "_P" + (pg.num < 10 ? "0" : "") + pg.num;
  var doc = app.documents.add(px(SPEC.w), px(SPEC.h), 72, name, NewDocumentMode.RGB, DocumentFill.TRANSPARENT, 1, BitsPerChannelType.EIGHT, "sRGB IEC61966-2.1");
  var base = doc.artLayers[0], G = [null];
  for (var g = 1; g <= 12; g++) { var set = doc.layerSets.add(); set.name = GROUP_NAMES[g]; set.move(doc, ElementPlacement.PLACEATBEGINNING); G.push(set); }
  for (var i = 0; i < pg.els.length; i++) {
    var el = pg.els[i];
    if (el.t == "fill" || el.t == "rule") rectFill(doc, G[el.g], el.c, el.name, el.r);
    else if (el.t == "text") addText(doc, G[el.g], el);
    else if (el.t == "photo") {
      rectFill(doc, G[12], "C5B39D", "Photo Frame " + el.i + " [align:" + el.align + "] [rect:" + el.r.join(",") + "]", el.r);
      var f = new File(el.path); if (!f.exists) throw new Error("Missing photograph: " + el.path);
      var GG = G[el.g || 2]; doc.activeLayer = GG; var l = placeEmbedded(f); l.move(GG, ElementPlacement.INSIDE);
      l.name = (el.g && el.g != 2 ? "" : "Photograph " + el.i + " — ") + el.id; fitContain(l, el.r, el.align); l.allLocked = true;
    }
  }
  G[12].visible = false; base.remove();
  var o = new PhotoshopSaveOptions(); o.layers = true; o.embedColorProfile = true;
  doc.saveAs(new File(outDir + "/" + name + ".psd"), o, false, Extension.LOWERCASE);
  doc.close(SaveOptions.DONOTSAVECHANGES);
}
(function () {
  var ru = app.preferences.rulerUnits, tu = app.preferences.typeUnits, dd = app.displayDialogs;
  app.preferences.rulerUnits = Units.PIXELS; app.preferences.typeUnits = TypeUnits.PIXELS; app.displayDialogs = DialogModes.NO;
  try {
    resolveFonts();
    var out = File($.fileName).parent.fsName;
    for (var i = 0; i < SPEC.pages.length; i++) buildPage(SPEC.pages[i], out);
    alert("Done: " + SPEC.pages.length + " PSDs saved next to this script.\nFonts: " + LOG.join(", "));
  } catch (e) { alert("Stopped: " + e + (e.line ? " (line " + e.line + ")" : "")); }
  finally { app.preferences.rulerUnits = ru; app.preferences.typeUnits = tu; app.displayDialogs = dd; }
})();
