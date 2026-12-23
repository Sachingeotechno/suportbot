import { useEffect, useRef } from "react";
import { getSSE } from "../api/client";

export type LiveEvent = { kind: "handoff" | "message" | "mode"; conversation_id: string | null; [k: string]: unknown };

/** Keeps /handoff/stream open while mounted. The server ends each stream after ~50 s; we reconnect. */
export function useLiveEvents(enabled: boolean, onEvent: (e: LiveEvent) => void) {
  const handler = useRef(onEvent);
  handler.current = onEvent;
  useEffect(() => {
    if (!enabled) return;
    const ctrl = new AbortController();
    let stopped = false;
    (async () => {
      while (!stopped) {
        try {
          await getSSE("/handoff/stream", (event, data) => {
            if (event === "handoff" || event === "message" || event === "mode") handler.current({ kind: event, ...data } as LiveEvent);
          }, ctrl.signal);
        } catch {
          if (stopped) return;
          await new Promise((r) => setTimeout(r, 3000));
        }
      }
    })();
    return () => {
      stopped = true;
      ctrl.abort();
    };
  }, [enabled]);
}
