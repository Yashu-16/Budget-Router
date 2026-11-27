import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useState } from "react";

import { ErrorNote } from "./components/ui";
import { api, getToken, setToken, type Budget, type Config } from "./lib/api";
import { useLiveEvents } from "./lib/events";
import { pct } from "./lib/format";
import { useTheme } from "./lib/theme";
import { Benchmarks } from "./pages/Benchmarks";
import { Overview } from "./pages/Overview";
import { Playground } from "./pages/Playground";
import { RequestDrawer, Requests } from "./pages/Requests";
import { Settings } from "./pages/Settings";

const PAGES = ["overview", "requests", "playground", "benchmarks", "settings"] as const;
type PageId = (typeof PAGES)[number];

function currentPage(): PageId {
  const h = window.location.hash.replace("#/", "") as PageId;
  return PAGES.includes(h) ? h : "overview";
}

export function App() {
  const [authed, setAuthed] = useState<boolean>(() => !!getToken());
  const [theme, toggleTheme] = useTheme();
  if (!authed) return <Login onDone={() => setAuthed(true)} theme={theme} toggleTheme={toggleTheme} />;
  return <Shell theme={theme} toggleTheme={toggleTheme} onLogout={() => { setToken(null); setAuthed(false); }} />;
}

function Shell({ theme, toggleTheme, onLogout }: { theme: "light" | "dark"; toggleTheme: () => void; onLogout: () => void }) {
  const [page, setPage] = useState<PageId>(currentPage);
  const [openId, setOpenId] = useState<string | null>(null);
  const [warning, setWarning] = useState<Budget | null>(null);
  const qc = useQueryClient();
  const onWarn = useCallback((b: Budget) => setWarning(b), []);
  const { status, fresh } = useLiveEvents(onWarn);
  const config = useQuery({ queryKey: ["config"], queryFn: () => api<Config>("/config"), staleTime: Infinity });

  useEffect(() => {
    const onHash = () => setPage(currentPage());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  // A revoked/rotated admin token bounces back to the login screen.
  useEffect(() => qc.getQueryCache().subscribe((e) => {
    const err = e.query.state.error as { status?: number } | null;
    if (err?.status === 401) onLogout();
  }), [qc, onLogout]);

  return (
    <div className="min-h-screen">
      <header className="sticky top-0 z-30 border-b border-zinc-200 bg-white/90 backdrop-blur dark:border-zinc-800 dark:bg-zinc-950/90">
        <div className="mx-auto flex max-w-7xl items-center gap-6 px-4 py-3 sm:px-6">
          <a href="#/overview" className="flex items-center gap-2 font-semibold tracking-tight">
            <span className="grid h-7 w-7 place-items-center rounded-lg bg-emerald-600 text-white">
              <svg viewBox="0 0 24 24" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth={2.5} strokeLinecap="round" strokeLinejoin="round"><path d="M4 16l5-5 4 3 7-8" /></svg>
            </span>
            Budget Router
          </a>
          <nav className="flex flex-1 gap-1 overflow-x-auto text-sm">
            {PAGES.map((p) => (
              <a key={p} href={`#/${p}`}
                className={`rounded-md px-3 py-1.5 font-medium capitalize transition ${page === p ? "bg-zinc-100 text-zinc-900 dark:bg-zinc-800 dark:text-zinc-50" : "text-zinc-600 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"}`}>
                {p}
              </a>
            ))}
          </nav>
          <span className="hidden items-center gap-1.5 text-xs text-zinc-500 sm:flex" title="Live updates over SSE">
            <span className={`h-2 w-2 rounded-full ${status === "live" ? "bg-emerald-500" : status === "connecting" ? "bg-amber-400" : "bg-zinc-400"}`} />
            {status}
          </span>
          <button className="btn-ghost px-2 py-1 text-xs" onClick={toggleTheme} aria-label="Toggle theme">{theme === "light" ? "Dark" : "Light"}</button>
          <button className="text-xs text-zinc-500 hover:text-zinc-900 dark:hover:text-zinc-100" onClick={onLogout}>Sign out</button>
        </div>
      </header>

      {config.data?.demo_mode && (
        <div className="border-b border-amber-300 bg-amber-100 px-4 py-2 text-center text-sm font-medium text-amber-900 dark:border-amber-800 dark:bg-amber-950/60 dark:text-amber-200">
          Demo mode · all data here is simulated: synthetic history and a simulated Meta API. No real API calls, no real spend.
        </div>
      )}
      {warning && (
        <div className="border-b border-amber-200 bg-amber-50 px-4 py-2 text-center text-sm text-amber-800 dark:border-amber-900 dark:bg-amber-950/40 dark:text-amber-300">
          ▲ Budget warning: {pct(warning.fraction_used)} of the limit is spent.
          <button className="ml-3 underline" onClick={() => setWarning(null)}>Dismiss</button>
        </div>
      )}

      <main className="mx-auto max-w-7xl px-4 py-8 sm:px-6">
        {page === "overview" && <Overview theme={theme} fresh={fresh} onOpen={setOpenId} />}
        {page === "requests" && <Requests fresh={fresh} onOpen={setOpenId} />}
        {page === "playground" && <Playground onOpen={setOpenId} />}
        {page === "benchmarks" && <Benchmarks theme={theme} />}
        {page === "settings" && <Settings />}
      </main>
      <RequestDrawer id={openId} onClose={() => setOpenId(null)} />
    </div>
  );
}

function Login({ onDone, theme, toggleTheme }: { onDone: () => void; theme: string; toggleTheme: () => void }) {
  const [value, setValue] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    setToken(value.trim());
    try {
      await api("/whoami");
      onDone();
    } catch (err) {
      setToken(null);
      setError(err instanceof Error ? err.message : "Sign-in failed");
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="grid min-h-screen place-items-center px-4">
      <form onSubmit={submit} className="card w-full max-w-sm space-y-4 p-6">
        <div className="flex items-center justify-between">
          <h1 className="text-lg font-semibold tracking-tight">Budget Router</h1>
          <button type="button" className="text-xs text-zinc-500" onClick={toggleTheme}>{theme === "light" ? "Dark" : "Light"}</button>
        </div>
        <p className="text-sm text-zinc-600 dark:text-zinc-400">Enter the admin token (<code>ADMIN_TOKEN</code>) to open the dashboard.</p>
        <input className="input" type="password" autoComplete="current-password" value={value} onChange={(e) => setValue(e.target.value)} placeholder="Admin token" autoFocus />
        {error && <ErrorNote error={error} />}
        <button className="btn-primary w-full" disabled={busy || !value.trim()}>{busy ? "Checking…" : "Open dashboard"}</button>
      </form>
    </div>
  );
}
