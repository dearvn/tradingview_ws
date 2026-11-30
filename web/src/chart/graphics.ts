/** SVG for Pine drawings (label.new / box.new / line.new) of the user's studies. Tables are HTML (StudyTables). */
import type { StudyGraphics, StudyLabel } from "../api";
import type { Coords } from "../drawings";

const FONT: Record<string, number> = { tiny: 8, small: 10, normal: 12, auto: 12, large: 16, huge: 22 };
const esc = (s: string) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
const visible = (c: string | null | undefined) => !!c && !/^rgba\([^)]*,\s*0(\.0+)?\)$/.test(c) && c !== "transparent";
const dash = (st: string) => (st === "dsh" ? ` stroke-dasharray="6 4"` : st === "dot" ? ` stroke-dasharray="2 3"` : "");

/** Point of an infinite line through (x1,y1)-(x2,y2) at screen x. */
function at(x1: number, y1: number, x2: number, y2: number, x: number) {
  return x2 === x1 ? y1 : y1 + ((y2 - y1) * (x - x1)) / (x2 - x1);
}

function textBlock(lines: string[], x: number, y: number, size: number, color: string, anchor: "start" | "middle" | "end", valign: "top" | "center" | "bottom") {
  const lh = size * 1.25, h = lines.length * lh;
  const top = valign === "top" ? y : valign === "bottom" ? y - h : y - h / 2;
  return lines.map((l, i) => `<text x="${x}" y="${top + lh * (i + 0.8)}" text-anchor="${anchor}" fill="${color}" font-size="${size}">${esc(l)}</text>`).join("");
}

function label(l: StudyLabel, x: number, y: number) {
  const size = FONT[l.size] ?? 12, lines = l.text ? l.text.split("\n") : [];
  const w = Math.max(0, ...lines.map((s) => s.length)) * size * 0.6 + (lines.length ? 10 : 0);
  const h = lines.length * size * 1.25 + (lines.length ? 6 : 0);
  const fill = visible(l.color) ? l.color! : null, tc = l.textColor || "#fff";
  const st = l.style;
  let out = "";
  // pure shapes: small mark at the point, text next to it
  const shape = (d: string, textBelow: boolean) => {
    out += fill ? `<path d="${d}" fill="${fill}"/>` : "";
    if (lines.length) out += textBlock(lines, x, textBelow ? y + 9 : y - 9, size, fill ?? tc, "middle", textBelow ? "top" : "bottom");
  };
  switch (st) {
    case "n": case "none":
      return lines.length ? textBlock(lines, x, y, size, tc, l.align === "left" ? "start" : l.align === "right" ? "end" : "middle", "center") : "";
    case "tup": case "aup": shape(`M${x - 5},${y + 6}L${x},${y - 3}L${x + 5},${y + 6}Z`, true); return out;
    case "tdn": case "adn": shape(`M${x - 5},${y - 6}L${x},${y + 3}L${x + 5},${y - 6}Z`, false); return out;
    case "cir": shape(`M${x - 4},${y}a4,4 0 1,0 8,0a4,4 0 1,0 -8,0`, true); return out;
    case "sq": shape(`M${x - 4},${y - 4}h8v8h-8Z`, true); return out;
    case "dia": shape(`M${x},${y - 5}L${x + 5},${y}L${x},${y + 5}L${x - 5},${y}Z`, true); return out;
    case "cr": case "xcr": case "flg":
      out += fill ? `<path d="M${x - 4},${y - 4}L${x + 4},${y + 4}M${x + 4},${y - 4}L${x - 4},${y + 4}" stroke="${fill}" stroke-width="2"/>` : "";
      if (lines.length) out += textBlock(lines, x, y + 8, size, fill ?? tc, "middle", "top");
      return out;
  }
  // speech-bubble labels: box placed relative to the anchor point, with a small pointer
  if (!lines.length) return fill ? `<circle cx="${x}" cy="${y}" r="3" fill="${fill}"/>` : "";
  const p = 6; // pointer size
  let bx: number, by: number;
  if (st === "lup" || st === "lul" || st === "lur") { bx = x - w / 2; by = y + p; }
  else if (st === "llf") { bx = x + p; by = y - h / 2; }
  else if (st === "lrg") { bx = x - p - w; by = y - h / 2; }
  else if (st === "lcn") { bx = x - w / 2; by = y - h / 2; }
  else { bx = x - w / 2; by = y - p - h; } // ldn, lll, llr, default
  if (st === "lul") bx = x - w + 10; else if (st === "lur") bx = x - 10;
  if (st === "lll") bx = x - w + 10; else if (st === "llr") bx = x - 10;
  if (fill) {
    out += `<rect x="${bx}" y="${by}" width="${w}" height="${h}" rx="3" fill="${fill}"/>`;
    if (st === "lup" || st === "lul" || st === "lur") out += `<path d="M${x - p},${y + p}L${x},${y}L${x + p},${y + p}Z" fill="${fill}"/>`;
    else if (st === "llf") out += `<path d="M${x + p},${y - p}L${x},${y}L${x + p},${y + p}Z" fill="${fill}"/>`;
    else if (st === "lrg") out += `<path d="M${x - p},${y - p}L${x},${y}L${x - p},${y + p}Z" fill="${fill}"/>`;
    else if (st !== "lcn") out += `<path d="M${x - p},${by + h}L${x},${y}L${x + p},${by + h}Z" fill="${fill}"/>`;
  }
  const anchor = l.align === "left" ? "start" : l.align === "right" ? "end" : "middle";
  const tx = anchor === "start" ? bx + 5 : anchor === "end" ? bx + w - 5 : bx + w / 2;
  out += textBlock(lines, tx, by + h / 2, size, tc, anchor, "center");
  return out;
}

export function renderStudyGraphics(all: StudyGraphics[], c: Coords, width: number) {
  let html = "";
  for (const g of all) {
    for (const b of g.boxes) {
      let x1 = c.x(b.t1), x2 = c.x(b.t2);
      const y1 = c.y(b.y1), y2 = c.y(b.y2);
      if (x1 === null || x2 === null || y1 === null || y2 === null) continue;
      if (x1 > x2) [x1, x2] = [x2, x1];
      if (b.extend === "l" || b.extend === "b") x1 = 0;
      if (b.extend === "r" || b.extend === "b") x2 = width;
      if (x2 < 0 || x1 > width) continue;
      const top = Math.min(y1, y2), h = Math.abs(y2 - y1);
      const stroke = visible(b.border) && b.width > 0 ? ` stroke="${b.border}" stroke-width="${b.width}"${dash(b.style)}` : "";
      html += `<rect x="${x1}" y="${top}" width="${Math.max(x2 - x1, 1)}" height="${Math.max(h, 0.5)}" fill="${visible(b.bg) ? b.bg : "none"}"${stroke}/>`;
      if (b.text) {
        const size = FONT[b.textSize] ?? 12;
        const anchor = b.halign === "left" ? "start" : b.halign === "right" ? "end" : "middle";
        const tx = anchor === "start" ? x1 + 4 : anchor === "end" ? x2 - 4 : (x1 + x2) / 2;
        const va = b.valign === "top" ? "top" : b.valign === "bottom" ? "bottom" : "center";
        const ty = va === "top" ? top + 3 : va === "bottom" ? top + h - 3 : top + h / 2;
        html += textBlock(b.text.split("\n"), tx, ty, size, b.textColor || "#d1d4dc", anchor, va);
      }
    }
    for (const l of g.lines) {
      let x1 = c.x(l.t1), x2 = c.x(l.t2), y1 = c.y(l.y1), y2 = c.y(l.y2);
      if (x1 === null || x2 === null || y1 === null || y2 === null || !visible(l.color)) continue;
      if (l.extend === "l" || l.extend === "b") { const nx = x1 <= x2 ? 0 : width; y1 = at(x1, y1, x2, y2, nx); x1 = nx; }
      if (l.extend === "r" || l.extend === "b") { const nx = x2 >= x1 ? width : 0; y2 = at(x1, y1, x2, y2, nx); x2 = nx; }
      if (Math.max(x1, x2) < 0 || Math.min(x1, x2) > width) continue;
      html += `<line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" stroke="${l.color}" stroke-width="${l.width || 1}"${dash(l.style)}/>`;
      const arrow = (ax: number, ay: number, bx: number, by: number) => {
        const a = Math.atan2(by - ay, bx - ax), s = 7;
        return `<path d="M${bx},${by}L${bx - s * Math.cos(a - 0.45)},${by - s * Math.sin(a - 0.45)}L${bx - s * Math.cos(a + 0.45)},${by - s * Math.sin(a + 0.45)}Z" fill="${l.color}"/>`;
      };
      if (l.style === "ar" || l.style === "ab") html += arrow(x1, y1, x2, y2);
      if (l.style === "al" || l.style === "ab") html += arrow(x2, y2, x1, y1);
    }
    for (const l of g.labels) {
      const x = c.x(l.t), y = c.y(l.y);
      if (x === null || y === null || x < -200 || x > width + 200) continue;
      html += label(l, x, y);
    }
  }
  return html;
}
