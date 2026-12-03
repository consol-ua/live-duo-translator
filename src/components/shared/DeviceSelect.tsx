import React from "react";
import { RefreshCw } from "lucide-react";
import { AudioDevice } from "../../api";

interface DeviceSelectProps {
  label: string;
  icon: React.ReactNode;
  devices: AudioDevice[];
  value?: number;
  onChange: (index: number) => void;
  disabled?: boolean;
  accentColor?: "indigo" | "emerald";
  emptyOptionLabel?: string;
  highlightBlackHole?: boolean;
  rightBadge?: string;
  helperText?: string;
  onRefresh?: () => void;
  isRefreshing?: boolean;
}

const FOCUS_RING: Record<"indigo" | "emerald", string> = {
  indigo: "focus:border-indigo-500",
  emerald: "focus:border-emerald-500",
};

export const DeviceSelect = React.memo<DeviceSelectProps>(({
  label,
  icon,
  devices,
  value,
  onChange,
  disabled = false,
  accentColor = "indigo",
  emptyOptionLabel,
  highlightBlackHole = false,
  rightBadge,
  helperText,
  onRefresh,
  isRefreshing = false,
}) => {
  return (
    <div className="space-y-1">
      <div className="flex items-center justify-between gap-2">
        <label className="text-xs font-medium text-slate-300 flex items-center gap-1.5">
          {icon}
          {label}
        </label>
        {onRefresh ? (
          <button
            type="button"
            onClick={onRefresh}
            disabled={isRefreshing || disabled}
            className="text-[11px] text-slate-400 hover:text-slate-200 flex items-center gap-1 transition-colors disabled:opacity-50"
            title="Оновити список аудіопристроїв"
          >
            <RefreshCw className={`w-3 h-3 ${isRefreshing ? "animate-spin text-emerald-400" : ""}`} />
            <span>{isRefreshing ? "Пошук…" : "Оновити"}</span>
          </button>
        ) : rightBadge ? (
          <span className="text-[11px] text-slate-400">{rightBadge}</span>
        ) : null}
      </div>

      <select
        value={value ?? ""}
        onChange={(e) => onChange(Number(e.target.value))}
        disabled={disabled}
        className={`w-full bg-slate-950 border border-slate-700 rounded-lg p-2 text-xs text-slate-200 focus:outline-none ${FOCUS_RING[accentColor]} disabled:opacity-50`}
      >
        {emptyOptionLabel && <option value="">{emptyOptionLabel}</option>}
        {devices.map((d) => (
          <option key={d.index} value={d.index}>
            {d.name}
            {highlightBlackHole && d.name.toLowerCase().includes("blackhole") ? " ★ (Рекомендовано)" : ""}
          </option>
        ))}
      </select>

      {helperText && (
        <p className="text-[10px] text-slate-500 italic">{helperText}</p>
      )}
    </div>
  );
});
