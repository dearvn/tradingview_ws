import type { StudyTable } from "../api";

const FONT: Record<string, number> = { tiny: 8, small: 10, normal: 12, auto: 11, large: 16, huge: 22 };
const isClear = (c: string | null | undefined) => !c || /^rgba\([^)]*,\s*0(\.0+)?\)$/.test(c);

/** Pine `table.new` panels, placed in the 9 positions Pine uses (top_left … bottom_right). */
export function StudyTables({ tables, top }: { tables: StudyTable[]; top: number }) {
  if (!tables.length) return null;
  const byPos = new Map<string, StudyTable[]>();
  for (const t of tables) byPos.set(t.pos, [...(byPos.get(t.pos) ?? []), t]);
  return (
    <>
      {[...byPos.entries()].map(([pos, ts]) => (
        <div key={pos} className={`study-tables pos-${pos}`} style={pos.startsWith("top") ? { top } : undefined}>
          {ts.map((t) => <Table key={t.id} t={t} />)}
        </div>
      ))}
    </>
  );
}

function Table({ t }: { t: StudyTable }) {
  const rows = Math.max(0, ...t.cells.map((c) => c.row + c.rowspan));
  const cols = Math.max(0, ...t.cells.map((c) => c.col + c.colspan));
  const covered = new Set<string>();
  for (const c of t.cells) for (let r = c.row; r < c.row + c.rowspan; r++) for (let k = c.col; k < c.col + c.colspan; k++) if (r !== c.row || k !== c.col) covered.add(`${r}:${k}`);
  const at = new Map(t.cells.map((c) => [`${c.row}:${c.col}`, c]));
  const border = t.borderWidth > 0 && !isClear(t.border) ? `${t.borderWidth}px solid ${t.border}` : undefined;
  return (
    <table className="study-table" style={{
      background: isClear(t.bg) ? undefined : t.bg!,
      outline: t.frameWidth > 0 && !isClear(t.frame) ? `${t.frameWidth}px solid ${t.frame}` : undefined,
    }}>
      <tbody>
        {Array.from({ length: rows }, (_, r) => (
          <tr key={r}>
            {Array.from({ length: cols }, (_, k) => {
              if (covered.has(`${r}:${k}`)) return null;
              const c = at.get(`${r}:${k}`);
              if (!c) return <td key={k} style={{ border }} />;
              return (
                <td key={k} rowSpan={c.rowspan} colSpan={c.colspan} title={c.tooltip || undefined}
                  style={{ color: c.color ?? "#d1d4dc", background: isClear(c.bg) ? undefined : c.bg!, textAlign: c.halign as "left",
                    verticalAlign: c.valign === "center" ? "middle" : (c.valign as "top"), fontSize: FONT[c.size] ?? 11, border }}>
                  {c.text.split("\n").map((l, i) => <div key={i}>{l}</div>)}
                </td>
              );
            })}
          </tr>
        ))}
      </tbody>
    </table>
  );
}
