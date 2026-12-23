// Live updates over Server-Sent Events (Detailed Design 4.4). Messages only say what changed:
// the page refetches over REST, and after any reconnect it refetches everything it shows.
//
// One EventSource per page: every component subscribes here and the hub opens a single stream
// with the union of their topics (a page with the scanner and a chart would otherwise hold two
// connections of the 6 a user may have, and two of the browser's 6 HTTP/1.1 slots).
// EventSource retries on its own after a network drop, but an HTTP error (502 during a deploy,
// 429 when all streams are taken) closes it for good: then the hub reopens it with backoff.
//
// Day 9 (client report issue 2): topic changes are debounced (300 ms), so switching instrument
// or mounting four chart panes reopens the stream once, and every stream carries this tab's ID
// (`stream=`, a UUID in sessionStorage): the server lets a tab's new stream replace its old
// one instead of counting both. Issue 8: during the user's own sign-out the stream is closed
// and the `session.ended` it causes is ignored, so only a real eviction shows `?ended=1`.

export type StreamHandlers = {
  onEvent: (event: string, data: Record<string, unknown>) => void;
  /** Called when the stream comes back after an error: refetch everything on screen. */
  onReconnect: () => void;
  onStateChange?: (connected: boolean) => void;
};

/** The part of EventSource the hub uses (a fake in unit tests). */
export type SourceLike = {
  readyState: number;
  onopen: (() => void) | null;
  onerror: (() => void) | null;
  addEventListener: (name: string, fn: (msg: { data: string }) => void) => void;
  close: () => void;
};

type Timer = unknown;

export type HubDeps = {
  makeSource: (url: string) => SourceLike;
  setTimer: (fn: () => void, ms: number) => Timer;
  clearTimer: (t: Timer) => void;
  streamId: () => string;
  redirect: (url: string) => void;
};

type Subscriber = { topics: string[]; handlers: StreamHandlers };

const EVENTS = [
  "scanner.updated",
  "chart.updated",
  "price",
  "series.delayed",
  "series.resumed",
  "notification",
  "plan.changed",
  "session.ended",
];
const BACKOFF_MS = [1000, 2000, 5000, 10000, 30000];
const CLOSED = 2; // EventSource.CLOSED
export const DEBOUNCE_MS = 300;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const STORAGE_KEY = "tl.stream";

/** This tab's stream ID: kept across reloads of the tab, new for a new tab. */
export function tabStreamId(
  storage: Pick<Storage, "getItem" | "setItem">,
  makeId: () => string,
): string {
  const saved = storage.getItem(STORAGE_KEY);
  if (saved && UUID.test(saved)) return saved;
  const id = makeId();
  storage.setItem(STORAGE_KEY, id);
  return id;
}

export function createStreamHub(deps: HubDeps) {
  const subscribers = new Set<Subscriber>();
  let source: SourceLike | null = null;
  let currentTopics = "";
  let failed = false;
  let attempt = 0;
  let retryTimer: Timer | null = null;
  let syncTimer: Timer | null = null;
  let loggingOut = false;

  const each = (fn: (h: StreamHandlers) => void) => {
    for (const s of subscribers) fn(s.handlers);
  };

  function close() {
    if (retryTimer !== null) deps.clearTimer(retryTimer);
    retryTimer = null;
    source?.close();
    source = null;
  }

  function connect() {
    if (subscribers.size === 0 || loggingOut) return;
    const query = `topics=${encodeURIComponent(currentTopics)}&stream=${deps.streamId()}`;
    const es = deps.makeSource(`/api/v1/stream?${query}`);
    source = es;
    es.onopen = () => {
      attempt = 0;
      each((h) => h.onStateChange?.(true));
      if (failed) {
        failed = false;
        each((h) => h.onReconnect());
      }
    };
    es.onerror = () => {
      if (source !== es) return;
      failed = true;
      each((h) => h.onStateChange?.(false));
      if (es.readyState === CLOSED) {
        const wait = BACKOFF_MS[Math.min(attempt, BACKOFF_MS.length - 1)];
        attempt += 1;
        retryTimer = deps.setTimer(connect, wait);
      }
    };
    for (const name of EVENTS) {
      es.addEventListener(name, (msg) => {
        if (source !== es || loggingOut) return;
        let data: Record<string, unknown> = {};
        try {
          data = JSON.parse(msg.data);
        } catch {
          return;
        }
        if (name === "session.ended") {
          close();
          deps.redirect("/login?ended=1");
          return;
        }
        each((h) => h.onEvent(name, data));
      });
    }
  }

  /** Reopen the shared stream when the union of topics changed (debounced). */
  function sync() {
    if (syncTimer !== null) deps.clearTimer(syncTimer);
    syncTimer = deps.setTimer(() => {
      syncTimer = null;
      if (subscribers.size === 0) {
        close();
        currentTopics = "";
        return;
      }
      const topics = [...new Set([...subscribers].flatMap((s) => s.topics))].sort().join(",");
      if (topics === currentTopics && source) return;
      close();
      currentTopics = topics;
      connect();
    }, DEBOUNCE_MS);
  }

  return {
    open(topics: string[], handlers: StreamHandlers): () => void {
      const sub: Subscriber = { topics, handlers };
      subscribers.add(sub);
      sync();
      return () => {
        subscribers.delete(sub);
        sync();
      };
    },
    /** Reopen the stream now (this tab's ID changed: a duplicated tab got a new one). */
    restart() {
      if (!source || loggingOut) return;
      close();
      connect();
    },
    /** The user is signing out: close the stream and ignore the `session.ended` it causes. */
    beginLogout() {
      loggingOut = true;
      if (syncTimer !== null) deps.clearTimer(syncTimer);
      syncTimer = null;
      close();
    },
  };
}

function newId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function")
    return crypto.randomUUID();
  // crypto.randomUUID needs a secure context; plain-HTTP origins fall back to getRandomValues.
  const b = crypto.getRandomValues(new Uint8Array(16));
  b[6] = (b[6] & 0x0f) | 0x40;
  b[8] = (b[8] & 0x3f) | 0x80;
  const h = [...b].map((x) => x.toString(16).padStart(2, "0")).join("");
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
}

let tabId: string | null = null;

/** This tab's ID; a duplicated tab (which copies sessionStorage) is told to take a new one. */
function browserStreamId(): string {
  if (tabId) return tabId;
  try {
    tabId = tabStreamId(window.sessionStorage, newId);
  } catch {
    tabId = newId(); // storage blocked: a per-page ID still avoids most duplicates
  }
  if (typeof BroadcastChannel !== "undefined") {
    const channel = new BroadcastChannel("tl.stream");
    channel.onmessage = (e: MessageEvent<{ type: string; id: string }>) => {
      if (e.data?.id !== tabId) return;
      if (e.data.type === "hello") channel.postMessage({ type: "taken", id: tabId });
      else if (e.data.type === "taken") {
        tabId = newId();
        try {
          window.sessionStorage.setItem(STORAGE_KEY, tabId);
        } catch {
          /* storage blocked */
        }
        // The open stream still uses the copied ID: reopen it, or the two tabs would keep
        // replacing each other's stream.
        defaultHub?.restart();
      }
    };
    channel.postMessage({ type: "hello", id: tabId });
  }
  return tabId;
}

let defaultHub: ReturnType<typeof createStreamHub> | null = null;

function hub() {
  defaultHub ??= createStreamHub({
    makeSource: (url) => new EventSource(url, { withCredentials: true }) as unknown as SourceLike,
    setTimer: (fn, ms) => setTimeout(fn, ms),
    clearTimer: (t) => clearTimeout(t as ReturnType<typeof setTimeout>),
    streamId: browserStreamId,
    redirect: (url) => window.location.assign(url),
  });
  return defaultHub;
}

export function openStream(topics: string[], handlers: StreamHandlers): () => void {
  return hub().open(topics, handlers);
}

/** Call before `POST /auth/logout`: a manual sign-out is not "signed in on another device". */
export function beginLogout(): void {
  hub().beginLogout();
}
