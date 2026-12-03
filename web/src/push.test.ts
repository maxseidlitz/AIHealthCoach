import { describe, expect, it } from "vitest";
import { classifyEnv, isIos, urlBase64ToUint8Array, type Env } from "./push";

const base: Env = { userAgent: "Mozilla/5.0 (X11; Linux x86_64)", platform: "Linux x86_64", maxTouchPoints: 0, standalone: false, hasPush: true };
const iphone: Env = { ...base, userAgent: "Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X)", platform: "iPhone", maxTouchPoints: 5, hasPush: false };

describe("push helpers", () => {
  it("decodes URL-safe base64 VAPID keys", () => {
    expect(Array.from(urlBase64ToUint8Array("AQID"))).toEqual([1, 2, 3]);
    expect(Array.from(urlBase64ToUint8Array("-_8"))).toEqual([251, 255]);
  });
  it("detects iOS incl. iPadOS posing as Mac", () => {
    expect(isIos(iphone)).toBe(true);
    expect(isIos({ ...base, platform: "MacIntel", maxTouchPoints: 5 })).toBe(true);
    expect(isIos({ ...base, platform: "MacIntel", maxTouchPoints: 0 })).toBe(false);
    expect(isIos(base)).toBe(false);
  });
  it("shows the install hint on iOS outside the installed PWA", () => {
    expect(classifyEnv(iphone, "default")).toBe("ios-install");
    expect(classifyEnv({ ...iphone, standalone: true, hasPush: true }, "default")).toBe("off");
  });
  it("classifies other environments", () => {
    expect(classifyEnv({ ...base, hasPush: false }, "none")).toBe("unsupported");
    expect(classifyEnv(base, "denied")).toBe("denied");
    expect(classifyEnv(base, "default")).toBe("off");
  });
});
