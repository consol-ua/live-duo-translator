import React from "react";
import { Sliders, Volume2, VolumeX } from "lucide-react";
import { MAX_JITTER_BUFFER_MS, MIN_JITTER_BUFFER_MS } from "../../constants";

interface DspControlsProps {
  duckingFactor: number;
  onDuckingChange: (factor: number) => void;
  jitterBufferMs: number;
  onJitterBufferChange: (ms: number) => void;
  variant?: "compact" | "detailed";
}

export const DspControls = React.memo<DspControlsProps>(({
  duckingFactor,
  onDuckingChange,
  jitterBufferMs,
  onJitterBufferChange,
  variant = "compact",
}) => {
  if (variant === "detailed") {
    return (
      <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
        <div className="space-y-2">
          <div className="flex justify-between items-center text-xs">
            <span className="font-medium text-slate-300 flex items-center gap-1.5">
              {duckingFactor === 0 ? (
                <VolumeX className="w-3.5 h-3.5 text-rose-400" />
              ) : (
                <Volume2 className="w-3.5 h-3.5 text-indigo-400" />
              )}
              Smart Ducking (Рівень гучності відео під час мовлення ШІ)
            </span>
            <span className="font-mono text-indigo-400 font-semibold bg-slate-950 px-2 py-0.5 rounded border border-slate-800">
              {Math.round(duckingFactor * 100)}%
            </span>
          </div>
          <input
            type="range"
            min="0"
            max="1"
            step="0.05"
            value={duckingFactor}
            onChange={(e) => onDuckingChange(parseFloat(e.target.value))}
            className="w-full h-1.5 bg-slate-950 rounded-lg appearance-none cursor-pointer accent-indigo-500"
          />
          <div className="flex justify-between text-[10px] text-slate-400">
            <span>0% (Повне глушіння відео)</span>
            <span>20% (Рекомендовано)</span>
            <span>100% (Без приглушення)</span>
          </div>
        </div>

        <div className="space-y-2">
          <div className="flex justify-between items-center text-xs">
            <span className="font-medium text-slate-300">
              Jitter Buffer (Буфер плавного відтворення)
            </span>
            <span className="font-mono text-indigo-400 font-semibold bg-slate-950 px-2 py-0.5 rounded border border-slate-800">
              {jitterBufferMs} мс
            </span>
          </div>
          <input
            type="range"
            min={MIN_JITTER_BUFFER_MS}
            max={MAX_JITTER_BUFFER_MS}
            step="10"
            value={jitterBufferMs}
            onChange={(e) => onJitterBufferChange(parseInt(e.target.value, 10))}
            className="w-full h-1.5 bg-slate-950 rounded-lg appearance-none cursor-pointer accent-indigo-500"
          />
          <div className="flex justify-between text-[10px] text-slate-400">
            <span>{MIN_JITTER_BUFFER_MS} мс (Ultra-Low Latency)</span>
            <span>30 мс (Рекомендовано)</span>
            <span>{MAX_JITTER_BUFFER_MS} мс (Максимальна стабільність)</span>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
      <div className="space-y-1">
        <div className="flex justify-between items-center">
          <label className="text-[11px] font-medium text-slate-300 flex items-center gap-1">
            <VolumeX className="w-3 h-3 text-emerald-400" />
            Приглушення (Ducking)
          </label>
          <span className="text-[11px] font-mono font-semibold text-emerald-400">
            {Math.round(duckingFactor * 100)}%
          </span>
        </div>
        <input
          type="range"
          min="0.0"
          max="1.0"
          step="0.05"
          value={duckingFactor}
          onChange={(e) => onDuckingChange(parseFloat(e.target.value))}
          className="w-full h-1.5 bg-slate-800 rounded-lg appearance-none cursor-pointer accent-emerald-500"
        />
      </div>

      <div className="space-y-1">
        <div className="flex justify-between items-center">
          <label className="text-[11px] font-medium text-slate-300 flex items-center gap-1">
            <Sliders className="w-3 h-3 text-indigo-400" />
            Згладжування (Jitter)
          </label>
          <span className="text-[11px] font-mono font-semibold text-indigo-400">
            {jitterBufferMs} мс
          </span>
        </div>
        <input
          type="range"
          min={MIN_JITTER_BUFFER_MS}
          max={MAX_JITTER_BUFFER_MS}
          step="10"
          value={jitterBufferMs}
          onChange={(e) => onJitterBufferChange(parseInt(e.target.value, 10))}
          className="w-full h-1.5 bg-slate-800 rounded-lg appearance-none cursor-pointer accent-indigo-500"
        />
      </div>
    </div>
  );
});
