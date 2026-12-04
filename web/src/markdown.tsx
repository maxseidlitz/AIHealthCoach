// Minimal Markdown for coach messages. Never uses innerHTML: text becomes React text nodes
// (escaped by React); only **bold**, `code` and "- " lists are recognised. Everything else,
// including raw HTML and links, stays literal text.
import { Fragment, type ReactNode } from "react";

export type Inline = { t: "text"; v: string } | { t: "b"; v: string } | { t: "code"; v: string };
export type Block =
  | { t: "p"; lines: Inline[][] }
  | { t: "ul"; items: Inline[][] };

const INLINE = /\*\*(.+?)\*\*|`([^`\n]+)`/g;

export function parseInline(text: string): Inline[] {
  const out: Inline[] = [];
  let last = 0;
  for (const m of text.matchAll(INLINE)) {
    const idx = m.index ?? 0;
    if (idx > last) out.push({ t: "text", v: text.slice(last, idx) });
    if (m[1] !== undefined) out.push({ t: "b", v: m[1] });
    else if (m[2] !== undefined) out.push({ t: "code", v: m[2] });
    last = idx + m[0].length;
  }
  if (last < text.length) out.push({ t: "text", v: text.slice(last) });
  return out;
}

const BULLET = /^\s*[-•] (.*)$/;

export function parseMarkdown(src: string): Block[] {
  const blocks: Block[] = [];
  for (const chunk of src.replace(/\r\n?/g, "\n").split(/\n{2,}/)) {
    if (!chunk.trim()) continue;
    let para: Inline[][] = [];
    let list: Inline[][] = [];
    const flushPara = (): void => {
      if (para.length) blocks.push({ t: "p", lines: para });
      para = [];
    };
    const flushList = (): void => {
      if (list.length) blocks.push({ t: "ul", items: list });
      list = [];
    };
    for (const line of chunk.split("\n")) {
      const b = BULLET.exec(line);
      if (b) {
        flushPara();
        list.push(parseInline(b[1] ?? ""));
      } else {
        flushList();
        para.push(parseInline(line));
      }
    }
    flushPara();
    flushList();
  }
  return blocks;
}

function renderInline(parts: Inline[]): ReactNode {
  return parts.map((p, i) => {
    if (p.t === "b") return <b key={i}>{p.v}</b>;
    if (p.t === "code") return <code key={i}>{p.v}</code>;
    return <Fragment key={i}>{p.v}</Fragment>;
  });
}

export function Markdown({ text }: { text: string }): ReactNode {
  return (
    <>
      {parseMarkdown(text).map((b, i) =>
        b.t === "ul" ? (
          <ul key={i}>
            {b.items.map((it, j) => (
              <li key={j}>{renderInline(it)}</li>
            ))}
          </ul>
        ) : (
          <p key={i}>
            {b.lines.map((l, j) => (
              <Fragment key={j}>
                {j > 0 && <br />}
                {renderInline(l)}
              </Fragment>
            ))}
          </p>
        ),
      )}
    </>
  );
}
