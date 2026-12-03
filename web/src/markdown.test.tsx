import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { Markdown, parseInline, parseMarkdown } from "./markdown";

const html = (t: string): string => renderToStaticMarkup(<Markdown text={t} />);

describe("markdown parsing", () => {
  it("parses bold and code inline", () => {
    expect(parseInline("a **b** `c` d")).toEqual([
      { t: "text", v: "a " },
      { t: "b", v: "b" },
      { t: "text", v: " " },
      { t: "code", v: "c" },
      { t: "text", v: " d" },
    ]);
  });

  it("splits paragraphs and lists", () => {
    const b = parseMarkdown("Lage heute.\n\n- Lauf 17:30\n- Atmung 18:15\n\nGute Nacht");
    expect(b.map((x) => x.t)).toEqual(["p", "ul", "p"]);
    expect(b[1]).toMatchObject({ t: "ul", items: [[{ t: "text", v: "Lauf 17:30" }], [{ t: "text", v: "Atmung 18:15" }]] });
  });

  it("supports a paragraph followed directly by a list and • bullets", () => {
    expect(parseMarkdown("Intro\n- a\n• b").map((x) => x.t)).toEqual(["p", "ul"]);
  });
});

describe("markdown rendering is XSS safe", () => {
  it("escapes raw HTML", () => {
    const out = html('<script>alert(1)</script><img src=x onerror="alert(1)">');
    expect(out).not.toContain("<script");
    expect(out).not.toContain("<img");
    expect(out).toContain("&lt;script&gt;");
  });

  it("does not turn links or javascript: URLs into anchors", () => {
    const out = html("[klick](javascript:alert(1)) und <a href='javascript:1'>x</a>");
    expect(out).not.toContain("<a ");
    expect(out).not.toContain("<a");
  });

  it("escapes HTML inside bold, code and list items", () => {
    const out = html("**<b onclick=1>x</b>**\n\n- <i>y</i>\n\n`<u>z</u>`");
    expect(out).not.toMatch(/<(i|u)>/);
    expect(out).not.toContain("onclick=1>");
    expect(out).toContain("<b>&lt;b onclick=1&gt;x&lt;/b&gt;</b>");
  });

  it("renders the supported subset", () => {
    expect(html("Hi **du**\nzweite Zeile")).toBe("<p>Hi <b>du</b><br/>zweite Zeile</p>");
    expect(html("- a\n- b")).toBe("<ul><li>a</li><li>b</li></ul>");
  });
});
