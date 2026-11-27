import { useEffect, useState } from "react";

export type Theme = "light" | "dark";
const KEY = "br.theme";

function initialTheme(): Theme {
  try {
    const saved = window.localStorage.getItem(KEY);
    if (saved === "light" || saved === "dark") return saved;
  } catch {
    /* storage unavailable */
  }
  return "light"; // light by default (spec 8.1)
}

export function useTheme(): [Theme, () => void] {
  const [theme, setTheme] = useState<Theme>(initialTheme);
  useEffect(() => {
    document.documentElement.classList.toggle("dark", theme === "dark");
    document.documentElement.style.colorScheme = theme;
    try {
      window.localStorage.setItem(KEY, theme);
    } catch {
      /* storage unavailable */
    }
  }, [theme]);
  return [theme, () => setTheme((t) => (t === "light" ? "dark" : "light"))];
}

// Chart colors, validated with the dataviz palette validator (light on #ffffff, dark on #18181b-ish):
// actual vs counterfactual (emerald / violet) and the 3 benchmark modes (blue / orange / aqua).
export const chartColors = {
  light: {
    actual: "#059669",
    counterfactual: "#6a4ce2",
    savingsFill: "#059669",
    surface: "#ffffff",
    grid: "#e4e4e7",
    axis: "#71717a",
    modes: { ember_only: "#257de0", escalate_only: "#f47230", auto: "#00b894" },
  },
  dark: {
    actual: "#10b981",
    counterfactual: "#9887ef",
    savingsFill: "#10b981",
    surface: "#18181b",
    grid: "#27272a",
    axis: "#a1a1aa",
    modes: { ember_only: "#338ced", escalate_only: "#e76624", auto: "#00a888" },
  },
} as const;
