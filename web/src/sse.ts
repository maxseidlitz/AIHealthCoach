// Minimal Server-Sent-Events parser for fetch + ReadableStream.
// Spec: https://html.spec.whatwg.org/multipage/server-sent-events.html#parsing-an-event-stream
import { ApiError, detailOf, handleUnauthorized, requestInit } from "./api";

export interface SseEvent {
  event: string;
  data: string;
}

/**
 * Incremental parser: feed arbitrary string chunks (they may split lines, even CRLF pairs),
 * receive complete events via the callback. Comment lines (":") and unknown fields are ignored.
 */
export class SseParser {
  private buffer = "";
  private data: string[] = [];
  private event = "";
  private lastWasCR = false;

  constructor(private readonly onEvent: (e: SseEvent) => void) {}

  feed(chunk: string): void {
    let text = chunk;
    if (this.lastWasCR && text.startsWith("\n")) text = text.slice(1);
    if (text.length > 0) this.lastWasCR = text.endsWith("\r");
    this.buffer += text;
    let start = 0;
    for (let i = 0; i < this.buffer.length; i++) {
      const ch = this.buffer[i];
      if (ch !== "\n" && ch !== "\r") continue;
      this.line(this.buffer.slice(start, i));
      if (ch === "\r" && this.buffer[i + 1] === "\n") i++;
      start = i + 1;
    }
    this.buffer = this.buffer.slice(start);
  }

  /** End of stream: an unterminated last line is processed, an incomplete event is dropped. */
  end(): void {
    if (this.buffer) {
      this.line(this.buffer);
      this.buffer = "";
    }
    this.data = [];
    this.event = "";
  }

  private line(l: string): void {
    if (l === "") {
      if (this.data.length) this.onEvent({ event: this.event || "message", data: this.data.join("\n") });
      this.data = [];
      this.event = "";
      return;
    }
    if (l.startsWith(":")) return;
    const idx = l.indexOf(":");
    const field = idx === -1 ? l : l.slice(0, idx);
    let value = idx === -1 ? "" : l.slice(idx + 1);
    if (value.startsWith(" ")) value = value.slice(1);
    if (field === "data") this.data.push(value);
    else if (field === "event") this.event = value;
  }
}

/** Events emitted by POST /api/chat (server/app/coach/service.py). */
export type ChatEvent =
  | { type: "text"; delta: string }
  | { type: "tool"; name: string }
  | { type: "error"; code: string }
  | { type: "done" };

export function parseChatEvent(data: string): ChatEvent | null {
  let v: unknown;
  try {
    v = JSON.parse(data);
  } catch {
    return null;
  }
  if (typeof v !== "object" || v === null) return null;
  const o = v as Record<string, unknown>;
  switch (o["type"]) {
    case "text":
      return typeof o["delta"] === "string" ? { type: "text", delta: o["delta"] } : null;
    case "tool":
      return typeof o["name"] === "string" ? { type: "tool", name: o["name"] } : null;
    case "error":
      return { type: "error", code: typeof o["code"] === "string" ? o["code"] : "internal" };
    case "done":
      return { type: "done" };
    default:
      return null;
  }
}

/** Reads a byte stream and calls onEvent for each parsed chat event. */
export async function consumeChatStream(
  body: ReadableStream<Uint8Array>,
  onEvent: (e: ChatEvent) => void,
): Promise<void> {
  const parser = new SseParser((e) => {
    const ev = parseChatEvent(e.data);
    if (ev) onEvent(ev);
  });
  const reader = body.getReader();
  const decoder = new TextDecoder();
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    parser.feed(decoder.decode(value, { stream: true }));
  }
  parser.feed(decoder.decode());
  parser.end();
}

/** POST /api/chat. Rejects with ApiError for non-2xx (401 -> login, 503 -> coach not configured, 429 limit, 409 busy). */
export async function streamChat(
  message: string,
  onEvent: (e: ChatEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const res = await fetch("/api/chat", requestInit("POST", { message }, signal));
  if (!res.ok) {
    handleUnauthorized(res.status, "/api/chat");
    let data: unknown;
    try {
      data = await res.json();
    } catch {
      data = undefined;
    }
    throw new ApiError(res.status, detailOf(data, res.status));
  }
  if (!res.body) throw new ApiError(res.status, "no response body");
  await consumeChatStream(res.body, onEvent);
}
