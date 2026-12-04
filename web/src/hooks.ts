import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api";
import { chatStreamError, coachErrorMessage } from "./errors";
import { streamChat } from "./sse";
import type { ChatMessage } from "./types";

export const VIEWS = ["heute", "trends", "coach", "plaene", "daten"] as const;
export type View = (typeof VIEWS)[number];

export function parseView(hash: string): View | null {
  const h = hash.replace(/^#/, "");
  return (VIEWS as readonly string[]).includes(h) ? (h as View) : null;
}

/** Calls onView on every hash change to a known view (e.g. a notification click while the app is open). */
export function subscribeHash(onView: (v: View) => void): () => void {
  const onHash = (): void => {
    const v = parseView(location.hash);
    if (v) onView(v);
  };
  window.addEventListener("hashchange", onHash);
  return () => window.removeEventListener("hashchange", onHash);
}

export function useHashView(): [View, (v: View) => void] {
  const [view, setView] = useState<View>(() => parseView(location.hash) ?? "heute");
  useEffect(() => subscribeHash(setView), []);
  const go = useCallback((v: View) => {
    if (location.hash !== "#" + v) history.replaceState(null, "", "#" + v);
    setView(v);
    window.scrollTo(0, 0);
  }, []);
  return [view, go];
}

export interface Async<T> {
  data: T | null;
  error: unknown;
  loading: boolean;
  reload: () => void;
  set: (v: T) => void;
}

/** Loads on mount and when `deps` change; ignores stale responses. */
export function useAsync<T>(fn: () => Promise<T>, deps: readonly unknown[] = []): Async<T> {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [loading, setLoading] = useState(true);
  const [tick, setTick] = useState(0);
  const run = useRef(0);
  const fnRef = useRef(fn);
  fnRef.current = fn;
  useEffect(() => {
    const id = ++run.current;
    setLoading(true);
    fnRef.current().then(
      (v) => {
        if (id !== run.current) return;
        setData(v);
        setError(null);
        setLoading(false);
      },
      (e: unknown) => {
        if (id !== run.current) return;
        setError(e);
        setLoading(false);
      },
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tick, ...deps]);
  const reload = useCallback(() => setTick((t) => t + 1), []);
  return { data, error, loading, reload, set: setData };
}

/** Reloads when the PWA returns to the foreground (e.g. after a Watch sync). */
export function useOnVisible(fn: () => void): void {
  const ref = useRef(fn);
  ref.current = fn;
  useEffect(() => {
    const h = (): void => {
      if (document.visibilityState === "visible") ref.current();
    };
    document.addEventListener("visibilitychange", h);
    return () => document.removeEventListener("visibilitychange", h);
  }, []);
}

export interface ChatState {
  messages: ChatMessage[];
  live: string | null;
  tool: string;
  busy: boolean;
  notice: string;
  send: (text: string) => Promise<void>;
  reloadHistory: () => Promise<void>;
  clear: () => Promise<boolean>;
}

/** Chat state lives above the screens so a running answer survives tab switches. */
export function useChat(): ChatState {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [live, setLive] = useState<string | null>(null);
  const [tool, setTool] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const busyRef = useRef(false);

  const reloadHistory = useCallback(async () => {
    try {
      setMessages(await api.chatHistory());
    } catch {
      /* history is optional; 401 is handled globally */
    }
  }, []);

  const send = useCallback(async (text: string) => {
    const q = text.trim();
    if (!q || busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    setNotice("");
    setTool("");
    setMessages((m) => [...m, { role: "user", content: q }]);
    setLive("");
    let acc = "";
    let failed = "";
    try {
      await streamChat(q, (e) => {
        if (e.type === "text") {
          acc += e.delta;
          setLive(acc);
        } else if (e.type === "tool") setTool(e.name);
        else if (e.type === "error") failed = chatStreamError(e.code);
      });
    } catch (e) {
      failed = coachErrorMessage(e);
      setMessages((m) => m.slice(0, -1)); // the server did not accept the message
    }
    if (acc) setMessages((m) => [...m, { role: "assistant", content: acc }]);
    if (failed) setNotice(failed);
    setLive(null);
    setTool("");
    busyRef.current = false;
    setBusy(false);
  }, []);

  const clear = useCallback(async () => {
    try {
      await api.clearChat();
      setMessages([]);
      setNotice("");
      return true;
    } catch (e) {
      setNotice(coachErrorMessage(e));
      return false;
    }
  }, []);

  return { messages, live, tool, busy, notice, send, reloadHistory, clear };
}
