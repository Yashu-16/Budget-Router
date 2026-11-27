import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { getToken, type Budget, type RequestRow } from "./api";

export type LiveStatus = "connecting" | "live" | "offline";

/** Subscribes to /admin/api/events (SSE). On every real request_completed event the
 * dashboard queries are refetched, and the id is remembered so the feed can flash it. */
export function useLiveEvents(onBudgetWarning?: (b: Budget) => void) {
  const qc = useQueryClient();
  const [status, setStatus] = useState<LiveStatus>("connecting");
  const [fresh, setFresh] = useState<Set<string>>(new Set());

  useEffect(() => {
    const token = getToken();
    if (!token) return;
    const es = new EventSource(`/admin/api/events?token=${encodeURIComponent(token)}`);
    es.addEventListener("hello", () => setStatus("live"));
    es.addEventListener("request_completed", (e) => {
      const row = JSON.parse((e as MessageEvent).data) as RequestRow;
      setFresh((prev) => new Set(prev).add(row.id));
      window.setTimeout(() => setFresh((prev) => {
        const next = new Set(prev);
        next.delete(row.id);
        return next;
      }), 2600);
      for (const key of ["stats", "timeseries", "requests", "feed"]) {
        void qc.invalidateQueries({ queryKey: [key] });
      }
    });
    es.addEventListener("budget_warning", (e) => onBudgetWarning?.(JSON.parse((e as MessageEvent).data)));
    es.onerror = () => setStatus(es.readyState === EventSource.CLOSED ? "offline" : "connecting");
    es.onopen = () => setStatus("live");
    return () => es.close();
  }, [qc, onBudgetWarning]);

  return { status, fresh };
}
