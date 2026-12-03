// Web Push opt-in.
// Sources:
//  - PushManager.subscribe: https://developer.mozilla.org/docs/Web/API/PushManager/subscribe
//  - VAPID key encoding (URL-safe base64): https://datatracker.ietf.org/doc/html/rfc8292#section-3.2
//  - iOS/iPadOS: Web Push only works for web apps added to the Home Screen:
//    https://webkit.org/blog/13878/web-push-for-web-apps-on-ios-and-ipados/
import { ApiError, api } from "./api";

export type PushState =
  | "unsupported"
  | "ios-install"
  | "denied"
  | "unconfigured"
  | "off"
  | "on";

export function urlBase64ToUint8Array(b64: string): Uint8Array<ArrayBuffer> {
  const padded = (b64 + "=".repeat((4 - (b64.length % 4)) % 4)).replace(/-/g, "+").replace(/_/g, "/");
  const raw = atob(padded);
  const out = new Uint8Array(new ArrayBuffer(raw.length));
  for (let i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
  return out;
}

export interface Env {
  userAgent: string;
  platform: string;
  maxTouchPoints: number;
  standalone: boolean;
  hasPush: boolean;
}

export function isIos(env: Pick<Env, "userAgent" | "platform" | "maxTouchPoints">): boolean {
  if (/iPhone|iPad|iPod/.test(env.userAgent)) return true;
  // iPadOS 13+ reports itself as a Mac
  return env.platform === "MacIntel" && env.maxTouchPoints > 1;
}

/** Pure decision: what can the opt-in button do in this environment? */
export function classifyEnv(env: Env, permission: NotificationPermission | "none"): PushState {
  if (isIos(env) && !env.standalone) return "ios-install";
  if (!env.hasPush) return "unsupported";
  if (permission === "denied") return "denied";
  return "off";
}

export function readEnv(): Env {
  const nav = navigator as Navigator & { standalone?: boolean };
  return {
    userAgent: nav.userAgent,
    platform: nav.platform,
    maxTouchPoints: nav.maxTouchPoints,
    standalone: nav.standalone === true || window.matchMedia("(display-mode: standalone)").matches,
    hasPush: "serviceWorker" in navigator && "PushManager" in window && "Notification" in window,
  };
}

export async function currentPushState(): Promise<PushState> {
  const env = readEnv();
  const base = classifyEnv(env, "Notification" in window ? Notification.permission : "none");
  if (base !== "off") return base;
  try {
    const reg = await navigator.serviceWorker.getRegistration();
    const sub = await reg?.pushManager.getSubscription();
    return sub ? "on" : "off";
  } catch {
    return "off";
  }
}

/** Must be called from a user gesture (iOS requires it for the permission prompt). */
export async function enablePush(): Promise<PushState> {
  const perm = await Notification.requestPermission();
  if (perm !== "granted") return perm === "denied" ? "denied" : "off";
  let key: string;
  try {
    key = (await api.pushKey()).key;
  } catch (e) {
    if (e instanceof ApiError && e.status === 503) return "unconfigured";
    throw e;
  }
  const reg = await navigator.serviceWorker.ready;
  const sub = await reg.pushManager.subscribe({
    userVisibleOnly: true,
    applicationServerKey: urlBase64ToUint8Array(key),
  });
  const json = sub.toJSON();
  const p256dh = json.keys?.["p256dh"];
  const auth = json.keys?.["auth"];
  if (!json.endpoint || !p256dh || !auth) throw new Error("incomplete push subscription");
  await api.pushSubscribe({ endpoint: json.endpoint, keys: { p256dh, auth } });
  return "on";
}

export async function disablePush(): Promise<PushState> {
  const reg = await navigator.serviceWorker.getRegistration();
  const sub = await reg?.pushManager.getSubscription();
  if (sub) {
    await api.pushUnsubscribe(sub.endpoint);
    await sub.unsubscribe();
  }
  return "off";
}
