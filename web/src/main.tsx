import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import "./styles.css";

const root = document.getElementById("root");
if (!root) throw new Error("#root missing");
createRoot(root).render(
  <StrictMode>
    <App />
  </StrictMode>,
);

// Service worker (app shell only, never /api). Needs https or localhost.
if ("serviceWorker" in navigator && import.meta.env.PROD) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js").catch(() => undefined);
  });
}

// The service worker asks an already open window to open a notification target.
if ("serviceWorker" in navigator) {
  navigator.serviceWorker.addEventListener("message", (event: MessageEvent<unknown>) => {
    const d = event.data as { type?: unknown; url?: unknown } | null;
    if (d?.type !== "navigate" || typeof d.url !== "string") return;
    const target = new URL(d.url, window.location.origin);
    if (target.origin === window.location.origin) window.location.assign(target.pathname + target.search + target.hash);
  });
}
