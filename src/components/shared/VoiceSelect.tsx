import React from "react";
import { Sparkles } from "lucide-react";
import { GeminiVoice } from "../../api";

interface VoiceSelectProps {
  label: string;
  voices: GeminiVoice[];
  value: string;
  onChange: (voiceId: string) => void;
  disabled?: boolean;
  accentColor?: "indigo" | "emerald";
}

const ICON_COLOR: Record<"indigo" | "emerald", string> = {
  indigo: "text-indigo-400",
  emerald: "text-emerald-400",
};

const FOCUS_RING: Record<"indigo" | "emerald", string> = {
  indigo: "focus:border-indigo-500",
  emerald: "focus:border-emerald-500",
};

export const VoiceSelect = React.memo<VoiceSelectProps>(({
  label,
  voices,
  value,
  onChange,
  disabled = false,
  accentColor = "indigo",
}) => {
  return (
    <div className="space-y-1">
      <label className="text-xs font-medium text-slate-300 flex items-center gap-1.5">
        <Sparkles className={`w-3.5 h-3.5 ${ICON_COLOR[accentColor]}`} />
        {label}
      </label>
      <select
        value={value}
        onChange={(e) => onChange(e.target.value)}
        disabled={disabled}
        className={`w-full bg-slate-950 border border-slate-700 rounded-lg p-2 text-xs text-slate-200 focus:outline-none ${FOCUS_RING[accentColor]} disabled:opacity-50 font-medium`}
      >
        {voices.map((v) => (
          <option key={v.id} value={v.id}>
            {v.label}
          </option>
        ))}
      </select>
    </div>
  );
});
