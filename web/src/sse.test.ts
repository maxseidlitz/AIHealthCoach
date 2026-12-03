import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, setUnauthorizedHandler } from "./api";
import { consumeChatStream, parseChatEvent, SseParser, streamChat, type ChatEvent, type SseEvent } from "./sse";

function parse(chunks: string[]): SseEvent[] {
  const out: SseEvent[] = [];
  const p = new SseParser((e) => out.push(e));
  chunks.forEach((c) => p.feed(c));
  p.end();
  return out;
}

describe("SseParser", () => {
  it("parses simple events", () => {
    expect(parse(['data: {"a":1}\n\ndata: two\n\n'])).toEqual([
      { event: "message", data: '{"a":1}' },
      { event: "message", data: "two" },
    ]);
  });

  it("handles chunks split mid-line and mid-event", () => {
    expect(parse(["da", "ta: hel", "lo\n", "\nda", "ta: x\n\n"]).map((e) => e.data)).toEqual(["hello", "x"]);
  });

  it("supports CRLF, CR and a CRLF pair split across chunks", () => {
    expect(parse(["data: a\r\n\r\ndata: b\r\r"]).map((e) => e.data)).toEqual(["a", "b"]);
    expect(parse(["data: a\r", "\n\r", "\ndata: b\n\n"]).map((e) => e.data)).toEqual(["a", "b"]);
  });

  it("joins multi-line data, reads event names, ignores comments and unknown fields", () => {
    const ev = parse([": ping\nevent: custom\nid: 7\ndata: l1\ndata: l2\n\n"]);
    expect(ev).toEqual([{ event: "custom", data: "l1\nl2" }]);
  });

  it("keeps UTF-8 text and strips only one leading space", () => {
    expect(parse(["data:  ä ö ü\n\n"])[0]?.data).toBe(" ä ö ü");
    expect(parse(["data:x\n\n"])[0]?.data).toBe("x");
  });

  it("drops an incomplete trailing event but handles an unterminated last line without blank line", () => {
    expect(parse(["data: a\n\ndata: b"])).toEqual([{ event: "message", data: "a" }]);
  });

  it("ignores events without data", () => {
    expect(parse(["event: x\n\n"])).toEqual([]);
  });
});

describe("parseChatEvent", () => {
  it("maps the server event types", () => {
    expect(parseChatEvent('{"type":"text","delta":"Hi"}')).toEqual({ type: "text", delta: "Hi" });
    expect(parseChatEvent('{"type":"tool","name":"get_overview"}')).toEqual({ type: "tool", name: "get_overview" });
    expect(parseChatEvent('{"type":"error","code":"llm_unavailable"}')).toEqual({ type: "error", code: "llm_unavailable" });
    expect(parseChatEvent('{"type":"done"}')).toEqual({ type: "done" });
  });
  it("rejects malformed input", () => {
    for (const bad of ["not json", "42", "null", '{"type":"text"}', '{"type":"x"}', '{"type":"tool"}']) {
      expect(parseChatEvent(bad)).toBeNull();
    }
    expect(parseChatEvent('{"type":"error"}')).toEqual({ type: "error", code: "internal" });
  });
});

function streamOf(parts: Uint8Array[]): ReadableStream<Uint8Array> {
  return new ReadableStream({
    start(c) {
      parts.forEach((p) => c.enqueue(p));
      c.close();
    },
  });
}

describe("consumeChatStream", () => {
  it("decodes multi-byte characters split across byte chunks", async () => {
    const bytes = new TextEncoder().encode('data: {"type":"text","delta":"Schlaf ü"}\n\ndata: {"type":"done"}\n\n');
    const cut = bytes.indexOf(0xc3) + 1; // split between the two bytes of "ü"
    const got: ChatEvent[] = [];
    await consumeChatStream(streamOf([bytes.slice(0, cut), bytes.slice(cut)]), (e) => got.push(e));
    expect(got).toEqual([{ type: "text", delta: "Schlaf ü" }, { type: "done" }]);
  });
});

describe("streamChat", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    setUnauthorizedHandler(null);
  });

  it("posts with CSRF header and streams events", async () => {
    const body = streamOf([new TextEncoder().encode('data: {"type":"tool","name":"get_plan"}\n\ndata: {"type":"done"}\n\n')]);
    const f = vi.fn().mockResolvedValue(new Response(body, { status: 200, headers: { "Content-Type": "text/event-stream" } }));
    vi.stubGlobal("fetch", f);
    const got: ChatEvent[] = [];
    await streamChat("Hallo", (e) => got.push(e));
    const [path, init] = f.mock.calls[0] as [string, RequestInit];
    expect(path).toBe("/api/chat");
    expect(init.headers).toMatchObject({ "X-Requested-With": "baseline" });
    expect(init.body).toBe('{"message":"Hallo"}');
    expect(got.map((e) => e.type)).toEqual(["tool", "done"]);
  });

  it("rejects with ApiError on 503 and triggers the login handler on 401", async () => {
    const h = vi.fn();
    setUnauthorizedHandler(h);
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(new Response('{"detail":"coach not configured"}', { status: 503 })));
    await expect(streamChat("x", () => undefined)).rejects.toMatchObject({ status: 503, message: "coach not configured" });
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(new Response("{}", { status: 401 })));
    await expect(streamChat("x", () => undefined)).rejects.toBeInstanceOf(ApiError);
    expect(h).toHaveBeenCalledTimes(1);
  });
});
