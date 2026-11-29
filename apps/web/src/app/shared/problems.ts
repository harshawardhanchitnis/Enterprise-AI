/** A verifier or code-check problem as a short line for the page, with the full text kept for a details fold. */
export interface ProblemView {
  short: string;
  detail: string | null;
}

const QUOTE = /^These quoted words are not in the excerpt they cite:\s*(.*)$/s;
const LIMIT = 170;

/** Escaped line breaks and tabs ("\n", "\t") that models copy from file excerpts, shown as spaces. */
function readable(text: string): string {
  return text.replace(/\\[ntr]/g, ' ').replace(/\s+/g, ' ').trim();
}

export function problemView(problem: string): ProblemView {
  const quote = QUOTE.exec(problem);
  if (quote) {
    const handles = [...new Set(quote[1].match(/\[S\d+\]/g) ?? [])].map((h) => h.slice(1, -1));
    const where = handles.length ? ` (${handles.join(', ')})` : '';
    return {
      short: `A quote does not match the excerpt it cites${where}: it must be copied exactly, or the statement removed.`,
      detail: readable(quote[1]),
    };
  }
  const text = readable(problem);
  if (text.length <= LIMIT) return { short: text, detail: null };
  const cut = text.lastIndexOf(' ', LIMIT);
  return { short: text.slice(0, cut > 80 ? cut : LIMIT) + '…', detail: text };
}
