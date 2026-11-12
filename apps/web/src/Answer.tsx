import { useMemo } from "react";
import ReactMarkdown from "react-markdown";

// A handle ([S3]) or a group of them ([S2, S4]); each becomes its own clickable chip.
const GROUP = /\[(S\d+(?:\s*[,;]\s*S\d+)*)\]/g;

/** Markdown with every citation handle turned into a chip that selects its source. */
export function Answer({ text, onCite }: { text: string; onCite: (handle: string) => void }) {
  const linked = useMemo(
    () => text.replace(GROUP, (_, group: string) => group.split(/\s*[,;]\s*/).map((h) => `[${h}](#cite-${h})`).join("")),
    [text],
  );
  return (
    <div className="answer">
      <ReactMarkdown
        components={{
          a: ({ href, children }) =>
            href?.startsWith("#cite-") ? (
              <button className="cite" onClick={(e) => { e.stopPropagation(); onCite(href.slice(6)); }}>{children}</button>
            ) : (
              <a href={href} target="_blank" rel="noreferrer">{children}</a>
            ),
        }}
      >
        {linked}
      </ReactMarkdown>
    </div>
  );
}
