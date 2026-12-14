// Build the Word version of the storage tier report from report/docx_content.json.
// Usage: NODE_PATH=<dir with docx module> node build_report_docx.js
const fs = require("fs");
const path = require("path");
const {
  Document, Packer, Paragraph, TextRun, Table, TableRow, TableCell, ImageRun, WidthType,
  AlignmentType, HeadingLevel, ShadingType, BorderStyle, LevelFormat, Footer, PageNumber,
} = require("docx");

const OUT = path.join(__dirname, "report");
const C = JSON.parse(fs.readFileSync(path.join(OUT, "docx_content.json"), "utf8"));
const FONT = "Arial";
const W = 9360; // 6.5 in text width
const border = { style: BorderStyle.SINGLE, size: 4, color: "DDDDDD" };
const borders = { top: border, bottom: border, left: border, right: border };

function cell(text, width, opts = {}) {
  return new TableCell({
    width: { size: width, type: WidthType.DXA },
    borders,
    shading: opts.head ? { fill: "1F2A44", type: ShadingType.CLEAR, color: "auto" }
      : opts.band ? { fill: "F4F5F7", type: ShadingType.CLEAR, color: "auto" } : undefined,
    margins: { top: 60, bottom: 60, left: 100, right: 100 },
    children: [new Paragraph({
      alignment: opts.right ? AlignmentType.RIGHT : AlignmentType.LEFT,
      children: [new TextRun({ text, font: FONT, size: opts.size || 18, bold: !!(opts.head || opts.bold),
        color: opts.head ? "FFFFFF" : "191919" })],
    })],
  });
}

function table(spec, widths, numericFrom, size) {
  const rows = [new TableRow({ tableHeader: true, children: spec.cols.map((c, i) =>
    cell(c, widths[i], { head: true, right: i >= numericFrom, size })) })];
  spec.rows.forEach((r, ri) => rows.push(new TableRow({ cantSplit: true, children: r.map((c, i) =>
    cell(c, widths[i], { right: i >= numericFrom, bold: i === 0, band: ri % 2 === 1, size })) })));
  return new Table({ width: { size: widths.reduce((a, b) => a + b, 0), type: WidthType.DXA }, columnWidths: widths, rows });
}

const p = (text, o = {}) => new Paragraph({ spacing: { after: 120 }, keepNext: !!o.keepNext, ...o.para,
  children: [new TextRun({ text, font: FONT, size: o.size || 22, color: o.color || "191919", italics: o.italics })] });
const h1 = (t) => new Paragraph({ heading: HeadingLevel.HEADING_1, children: [new TextRun(t)] });
const h2 = (t) => new Paragraph({ heading: HeadingLevel.HEADING_2, children: [new TextRun(t)] });
const bullet = (t) => new Paragraph({ numbering: { reference: "bullets", level: 0 }, spacing: { after: 80 },
  children: [new TextRun({ text: t, font: FONT, size: 22 })] });

const body = [];
body.push(new Paragraph({ heading: HeadingLevel.TITLE, children: [new TextRun("DGX Spark Storage Tier Performance")] }));
body.push(p("Platinum, Gold and Silver tiers · measured December 13, 2026 · fio 3.36, direct I/O · mean of 5 rounds per test",
  { color: "666666", size: 20 }));
body.push(new Paragraph({ spacing: { before: 120, after: 200 }, border: { left: { style: BorderStyle.SINGLE, size: 24, color: "257DE0", space: 8 } },
  children: [new TextRun({ text: C.takeaway, font: FONT, size: 24 })] }));

body.push(h1("The Three Tiers"));
body.push(table(C.hardware, [1050, 1450, 1350, 1000, 1800, 900, 1810], 99, 17));

body.push(h1("Key Results"));
body.push(table(C.key, [4260, 1700, 1700, 1700], 1, 19));
body.push(p("Throughput in decimal MB/s (1 MB/s = 1,000,000 bytes per second). For IOPS and MB/s higher is better; for latency lower is better.",
  { color: "666666", size: 18, para: { spacing: { before: 80, after: 120 } } }));

body.push(h1("Findings"));
C.findings.forEach((f) => body.push(bullet(f)));

body.push(new Paragraph({ heading: HeadingLevel.HEADING_1, pageBreakBefore: true, children: [new TextRun("Charts")] }));
C.charts.forEach((ch) => {
  body.push(h2(ch.title));
  body.push(p(ch.sub, { color: "666666", size: 18, keepNext: true }));
  body.push(new Paragraph({ keepNext: false, spacing: { after: 120 }, children: [new ImageRun({ type: "png",
    data: fs.readFileSync(ch.file), transformation: { width: 540, height: 201 },
    altText: { title: ch.title, description: ch.title + ". " + ch.sub, name: ch.title } })] }));
  if (ch.note) body.push(p(ch.note, { size: 20 }));
});

body.push(new Paragraph({ heading: HeadingLevel.HEADING_1, pageBreakBefore: true, children: [new TextRun("All Results")] }));
body.push(p("Mean of 5 rounds (4 for sequential read after random writes). Variation is the coefficient of variation of IOPS across the rounds.",
  { color: "666666", size: 18 }));
body.push(table(C.all, [1050, 3510, 900, 1000, 950, 950, 1000], 2, 16));

body.push(h1("How This Was Measured"));
C.method.forEach((m) => body.push(bullet(m)));
body.push(h2("Limits of These Numbers"));
C.caveats.forEach((m) => body.push(bullet(m)));
body.push(p("Per-round data and formulas are in the companion workbook, Spark Storage Tier Performance.xlsx.",
  { color: "666666", size: 18, para: { spacing: { before: 160 } } }));

const heading = (size, before, after) => ({ run: { font: FONT, size, bold: true, color: "1F2A44" },
  paragraph: { spacing: { before, after }, keepNext: true } });
const doc = new Document({
  creator: "Adam Jones",
  title: "DGX Spark Storage Tier Performance",
  styles: {
    default: {
      document: { run: { font: FONT, size: 22 } },
      title: heading(44, 0, 80),
      heading1: { ...heading(30, 320, 140), paragraph: { ...heading(30, 320, 140).paragraph, outlineLevel: 0 } },
      heading2: { ...heading(24, 220, 60), paragraph: { ...heading(24, 220, 60).paragraph, outlineLevel: 1 } },
    },
  },
  numbering: { config: [{ reference: "bullets", levels: [{ level: 0, format: LevelFormat.BULLET, text: "•",
    alignment: AlignmentType.LEFT, style: { paragraph: { indent: { left: 360, hanging: 240 } } } }] }] },
  sections: [{
    properties: { page: { size: { width: 12240, height: 15840 }, margin: { top: 1440, bottom: 1440, left: 1440, right: 1440 } } },
    footers: { default: new Footer({ children: [new Paragraph({ alignment: AlignmentType.RIGHT, children: [
      new TextRun({ text: "DGX Spark Storage Tier Performance · page ", font: FONT, size: 16, color: "888888" }),
      new TextRun({ children: [PageNumber.CURRENT], font: FONT, size: 16, color: "888888" })] })] }) },
    children: body,
  }],
});
Packer.toBuffer(doc).then((buf) => {
  const f = path.join(OUT, C.name + ".docx");
  fs.writeFileSync(f, buf);
  console.log("wrote", f);
});
