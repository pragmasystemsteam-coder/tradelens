// Unit tests for the shared stream hub (npm run test:unit): client report issues 2 and 8.
import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { createStreamHub, tabStreamId, type SourceLike } from "./sse.ts";

class FakeSource implements SourceLike {
  static opened: FakeSource[] = [];
  readyState = 0;
  closed = false;
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  listeners = new Map<string, (msg: { data: string }) => void>();
  url: string;
  constructor(url: string) {
    this.url = url;
    FakeSource.opened.push(this);
  }
  addEventListener(name: string, fn: (msg: { data: string }) => void) {
    this.listeners.set(name, fn);
  }
  close() {
    this.closed = true;
    this.readyState = 2;
  }
  emit(name: string, data: object) {
    this.listeners.get(name)?.({ data: JSON.stringify(data) });
  }
}

function fakeTimers() {
  let now = 0;
  const timers: { at: number; fn: () => void; id: number }[] = [];
  let next = 1;
  return {
    set: (fn: () => void, ms: number) => {
      const id = next++;
      timers.push({ at: now + ms, fn, id });
      return id;
    },
    clear: (id: unknown) => {
      const i = timers.findIndex((t) => t.id === id);
      if (i >= 0) timers.splice(i, 1);
    },
    advance(ms: number) {
      now += ms;
      for (;;) {
        timers.sort((a, b) => a.at - b.at);
        const due = timers[0];
        if (!due || due.at > now) return;
        timers.shift();
        due.fn();
      }
    },
  };
}

const TAB = "3f1c2a4e-5b6d-4e7f-8a9b-0c1d2e3f4a5b";
const noop = { onEvent() {}, onReconnect() {} };

function hub() {
  FakeSource.opened = [];
  const t = fakeTimers();
  const redirects: string[] = [];
  const h = createStreamHub({
    makeSource: (url) => new FakeSource(url),
    setTimer: t.set,
    clearTimer: t.clear,
    streamId: () => TAB,
    redirect: (url) => redirects.push(url),
  });
  return { h, t, redirects };
}

describe("stream hub", () => {
  it("20 rapid instrument switches open one stream (debounced)", () => {
    const { h, t } = hub();
    let close = h.open(["chart:EUR_USD"], noop);
    for (let i = 0; i < 20; i++) {
      close();
      close = h.open([`chart:X${i}`], noop);
      t.advance(50);
    }
    t.advance(300);
    assert.equal(FakeSource.opened.length, 1);
    assert.match(FakeSource.opened[0].url, /topics=chart%3AX19/);
  });

  it("sends the tab's stream id so a reconnect replaces its own slot", () => {
    const { h, t } = hub();
    h.open(["scanner"], noop);
    t.advance(300);
    assert.match(FakeSource.opened[0].url, new RegExp(`stream=${TAB}`));
  });

  it("4 chart panes mounting one after another share one stream", () => {
    const { h, t } = hub();
    for (const code of ["EUR_USD", "GBP_USD", "USD_JPY", "AUD_USD"]) {
      h.open([`chart:${code}`, `price:${code}`], noop);
      t.advance(40);
    }
    t.advance(300);
    assert.equal(FakeSource.opened.length, 1);
    assert.match(FakeSource.opened[0].url, /AUD_USD.*EUR_USD.*GBP_USD.*USD_JPY/);
  });

  it("session.ended from another device goes to /login?ended=1", () => {
    const { h, t, redirects } = hub();
    h.open(["scanner"], noop);
    t.advance(300);
    FakeSource.opened[0].emit("session.ended", { reason: "signed_in_elsewhere" });
    assert.deepEqual(redirects, ["/login?ended=1"]);
  });

  it("ignores session.ended caused by the user's own sign-out", () => {
    const { h, t, redirects } = hub();
    h.open(["scanner"], noop);
    t.advance(300);
    const src = FakeSource.opened[0];
    h.beginLogout();
    assert.equal(src.closed, true);
    src.emit("session.ended", { reason: "logout" });
    h.open(["scanner"], noop);
    t.advance(1000);
    assert.deepEqual(redirects, []);
    assert.equal(FakeSource.opened.length, 1); // no new stream while signing out
  });
});

describe("duplicated tab (review fix)", () => {
  it("reopens the stream with the new id when told the id is taken", () => {
    FakeSource.opened = [];
    const t = fakeTimers();
    let id = TAB;
    const h = createStreamHub({
      makeSource: (url) => new FakeSource(url),
      setTimer: t.set,
      clearTimer: t.clear,
      streamId: () => id,
      redirect: () => undefined,
    });
    h.open(["scanner"], noop);
    t.advance(300);
    id = "9a8b7c6d-5e4f-4a3b-9c2d-1e0f9a8b7c6d";
    h.restart();
    assert.equal(FakeSource.opened.length, 2);
    assert.equal(FakeSource.opened[0].closed, true);
    assert.match(FakeSource.opened[1].url, /stream=9a8b7c6d/);
  });
});

describe("tabStreamId", () => {
  it("keeps one UUID per tab across reloads", () => {
    const store = new Map<string, string>();
    const storage = {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => void store.set(k, v),
    };
    const a = tabStreamId(storage, () => TAB);
    const b = tabStreamId(storage, () => "other");
    assert.equal(a, TAB);
    assert.equal(b, TAB);
  });

  it("replaces a malformed stored value", () => {
    const store = new Map<string, string>([["tl.stream", "junk"]]);
    const storage = {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => void store.set(k, v),
    };
    assert.equal(
      tabStreamId(storage, () => TAB),
      TAB,
    );
  });
});
