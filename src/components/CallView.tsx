import React, { useMemo } from "react";
import { AudioDevice, GeminiVoice } from "../api";
import { useChannelTelemetry, useSessionStatus } from "../hooks/useBackendState";
import { detectLoopbackRisk, filterInputDevices, filterOutputDevices } from "../utils/audioRouting";
import { DeviceSelect } from "./shared/DeviceSelect";
import { DspControls } from "./shared/DspControls";
import { VoiceSelect } from "./shared/VoiceSelect";
import { VuMeter } from "./VuMeter";
import { TranscriptBox } from "./TranscriptBox";
import { SetupGuide } from "./SetupGuide";
import {
  Mic,
  Volume2,
  Play,
  Square,
  ArrowRight,
  PhoneForwarded,
  AlertTriangle,
} from "lucide-react";

interface CallViewProps {
  devices: AudioDevice[];
  voices: GeminiVoice[];
  myMicIndex?: number;
  onSelectMyMic: (index: number) => void;
  callVirtualMicIndex?: number;
  onSelectCallVirtualMic: (index: number) => void;
  callInputIndex?: number;
  onSelectCallInput: (index: number) => void;
  headphonesIndex?: number;
  onSelectHeadphones: (index: number) => void;
  partnerLangLabel: string;
  outgoingVoice: string;
  onSelectOutgoingVoice: (voice: string) => void;
  incomingVoice: string;
  onSelectIncomingVoice: (voice: string) => void;
  duckingFactor: number;
  onDuckingChange: (factor: number) => void;
  jitterBufferMs: number;
  onJitterBufferChange: (ms: number) => void;
  isLoading: boolean;
  onToggleCall: () => void;
  onRefreshDevices?: () => void;
  isRefreshingDevices?: boolean;
}

const OutgoingLiveChannel = React.memo(({
  partnerLangLabel,
  outgoingVoice,
}: {
  partnerLangLabel: string;
  outgoingVoice: string;
}) => {
  const telemetry = useChannelTelemetry("outgoing");
  return (
    <>
      <VuMeter
        label="Рівень мого мікрофона"
        volumeDb={telemetry.volume_db}
        activeColorClass="bg-indigo-500"
      />
      <div className="space-y-2.5 flex-1 flex flex-col pt-2 border-t border-slate-800/80">
        <TranscriptBox
          title="Що я сказав (Українська)"
          text={telemetry.stt_text}
          history={telemetry.stt_history}
          placeholder="Говоріть у мікрофон українською..."
          themeColor="indigo"
        />
        <TranscriptBox
          title={`Переклад у Zoom (${partnerLangLabel}) [${outgoingVoice}]`}
          text={telemetry.translated_text}
          history={telemetry.translated_history}
          placeholder="Синхронний AI-переклад транслюватиметься сюди..."
          themeColor="sky"
        />
      </div>
    </>
  );
});

const IncomingLiveChannel = React.memo(({
  partnerLangLabel,
  incomingVoice,
}: {
  partnerLangLabel: string;
  incomingVoice: string;
}) => {
  const telemetry = useChannelTelemetry("incoming");
  return (
    <>
      <VuMeter
        label="Рівень звуку дзвінка"
        volumeDb={telemetry.volume_db}
        isDucking={telemetry.is_ducking}
        activeColorClass="bg-emerald-500"
      />
      <div className="space-y-2.5 flex-1 flex flex-col pt-2 border-t border-slate-800/80">
        <TranscriptBox
          title={`Що каже співрозмовник (${partnerLangLabel})`}
          text={telemetry.stt_text}
          history={telemetry.stt_history}
          placeholder="Очікування звуку зі співрозмовника..."
          themeColor="amber"
        />
        <TranscriptBox
          title={`Переклад у навушниках (Українська) [${incomingVoice}]`}
          text={telemetry.translated_text}
          history={telemetry.translated_history}
          placeholder="Український голос та переклад з'являться тут..."
          themeColor="emerald"
        />
      </div>
    </>
  );
});

export const CallView = React.memo<CallViewProps>(({
  devices,
  voices,
  myMicIndex,
  onSelectMyMic,
  callVirtualMicIndex,
  onSelectCallVirtualMic,
  callInputIndex,
  onSelectCallInput,
  headphonesIndex,
  onSelectHeadphones,
  partnerLangLabel,
  outgoingVoice,
  onSelectOutgoingVoice,
  incomingVoice,
  onSelectIncomingVoice,
  duckingFactor,
  onDuckingChange,
  jitterBufferMs,
  onJitterBufferChange,
  isLoading,
  onToggleCall,
  onRefreshDevices,
  isRefreshingDevices,
}) => {
  const status = useSessionStatus();
  const inputDevices = useMemo(() => filterInputDevices(devices), [devices]);
  const outputDevices = useMemo(() => filterOutputDevices(devices), [devices]);

  const selectedVirtualMic = useMemo(
    () => outputDevices.find((d) => d.index === callVirtualMicIndex),
    [outputDevices, callVirtualMicIndex]
  );
  const selectedCallInput = useMemo(
    () => inputDevices.find((d) => d.index === callInputIndex),
    [inputDevices, callInputIndex]
  );

  const isLoopbackRisk = useMemo(
    () => detectLoopbackRisk(selectedVirtualMic, selectedCallInput),
    [selectedVirtualMic, selectedCallInput]
  );

  return (
    <div className="space-y-6">
      <SetupGuide />

      {isLoopbackRisk && (
        <div className="p-4 rounded-xl bg-rose-500/10 border border-rose-500/30 flex items-start gap-3 text-rose-200 shadow-sm animate-pulse-subtle">
          <AlertTriangle className="w-5 h-5 text-rose-400 shrink-0 mt-0.5" />
          <div className="space-y-1">
            <h4 className="text-xs font-semibold text-rose-300">
              Увага: Ризик закільцьовування звуку (Loopback Conflict)!
            </h4>
            <p className="text-[11px] leading-relaxed text-rose-200/90">
              Ви обрали однаковий пристрій <strong className="text-rose-100 font-mono">"{selectedVirtualMic?.name}"</strong> одночасно для «Віртуального мікрофона для Zoom» та «Входу звуку із Zoom». У такому режимі переклад вашого власного голосу транслюватиметься вам назад у навушники.
            </p>
            <p className="text-[11px] text-rose-300 font-medium pt-0.5">
              💡 <strong>Як виправити:</strong> встановіть <code className="text-xs bg-rose-950/60 px-1 py-0.5 rounded text-rose-200 font-mono">BlackHole 2ch</code> для мікрофона та <code className="text-xs bg-rose-950/60 px-1 py-0.5 rounded text-rose-200 font-mono">BlackHole 16ch</code> для входу звуку співрозмовника.
            </p>
          </div>
        </div>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        {/* Channel 1: Outgoing (Me -> Zoom/Meet) */}
        <section className="bg-slate-900 border border-slate-800 rounded-xl p-5 shadow-sm space-y-4 flex flex-col">
          <div className="flex items-center justify-between border-b border-slate-800 pb-3">
            <div className="flex items-center gap-2">
              <span className="p-1.5 rounded-lg bg-indigo-500/10 text-indigo-400">
                <Mic className="w-4 h-4" />
              </span>
              <div>
                <h2 className="text-sm font-semibold text-slate-200">
                  Мій голос для дзвінка
                </h2>
                <p className="text-[11px] text-slate-400">
                  Українська (UA) <ArrowRight className="inline w-3 h-3 mx-0.5" /> {partnerLangLabel}
                </p>
              </div>
            </div>
            <span className="text-[10px] uppercase font-bold tracking-wider px-2 py-0.5 rounded bg-indigo-900/40 text-indigo-300 border border-indigo-700/50">
              Вихідна лінія
            </span>
          </div>

          <div className="space-y-3">
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <DeviceSelect
                label="Мій мікрофон"
                icon={<Mic className="w-3.5 h-3.5 text-indigo-400" />}
                devices={inputDevices}
                value={myMicIndex}
                onChange={onSelectMyMic}
                disabled={status.is_call_active}
                accentColor="indigo"
              />
              <VoiceSelect
                label="Голос для Zoom (AI)"
                voices={voices}
                value={outgoingVoice}
                onChange={onSelectOutgoingVoice}
                disabled={status.is_call_active}
                accentColor="indigo"
              />
            </div>

            <DeviceSelect
              label="Віртуальний мікрофон для Zoom/Meet (BlackHole)"
              icon={<PhoneForwarded className="w-3.5 h-3.5 text-indigo-400" />}
              devices={outputDevices}
              value={callVirtualMicIndex}
              onChange={onSelectCallVirtualMic}
              disabled={status.is_call_active}
              accentColor="indigo"
              emptyOptionLabel="-- Без виходу (лише транскрипт) --"
              helperText="* У Zoom або Meet виберіть цей віртуальний пристрій як свій мікрофон."
            />
          </div>

          <OutgoingLiveChannel
            partnerLangLabel={partnerLangLabel}
            outgoingVoice={outgoingVoice}
          />
        </section>

        {/* Channel 2: Incoming (Zoom/Meet -> Headphones) */}
        <section className="bg-slate-900 border border-slate-800 rounded-xl p-5 shadow-sm space-y-4 flex flex-col">
          <div className="flex items-center justify-between border-b border-slate-800 pb-3">
            <div className="flex items-center gap-2">
              <span className="p-1.5 rounded-lg bg-emerald-500/10 text-emerald-400">
                <Volume2 className="w-4 h-4" />
              </span>
              <div>
                <h2 className="text-sm font-semibold text-slate-200">
                  Звук співрозмовника
                </h2>
                <p className="text-[11px] text-slate-400">
                  {partnerLangLabel} <ArrowRight className="inline w-3 h-3 mx-0.5" /> Українська (UA)
                </p>
              </div>
            </div>
            <span className="text-[10px] uppercase font-bold tracking-wider px-2 py-0.5 rounded bg-emerald-900/40 text-emerald-300 border border-emerald-700/50">
              Вхідна лінія
            </span>
          </div>

          <div className="space-y-3">
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <DeviceSelect
                label="Вхід звуку із Zoom (BlackHole)"
                icon={<Mic className="w-3.5 h-3.5 text-emerald-400" />}
                devices={inputDevices}
                value={callInputIndex}
                onChange={onSelectCallInput}
                disabled={status.is_call_active}
                accentColor="emerald"
              />
              <VoiceSelect
                label="Голос у навушники (AI)"
                voices={voices}
                value={incomingVoice}
                onChange={onSelectIncomingVoice}
                disabled={status.is_call_active}
                accentColor="emerald"
              />
            </div>

            <DeviceSelect
              label="Мої навушники / динаміки (вихід перекладу)"
              icon={<Volume2 className="w-3.5 h-3.5 text-emerald-400" />}
              devices={outputDevices}
              value={headphonesIndex}
              onChange={onSelectHeadphones}
              disabled={status.is_call_active}
              accentColor="emerald"
              onRefresh={onRefreshDevices}
              isRefreshing={isRefreshingDevices}
            />

            <div className="pt-1 border-t border-slate-800">
              <DspControls
                duckingFactor={duckingFactor}
                onDuckingChange={onDuckingChange}
                jitterBufferMs={jitterBufferMs}
                onJitterBufferChange={onJitterBufferChange}
                variant="compact"
              />
            </div>
          </div>

          <IncomingLiveChannel
            partnerLangLabel={partnerLangLabel}
            incomingVoice={incomingVoice}
          />
        </section>
      </div>

      <div className="flex justify-center pt-2">
        <button
          onClick={onToggleCall}
          disabled={isLoading || status.is_testing_active || status.is_mic_test_active}
          className={`w-full max-w-md py-3.5 px-6 rounded-xl font-semibold text-sm flex items-center justify-center gap-2.5 shadow-lg transition-all ${
            status.is_call_active
              ? "bg-rose-600 hover:bg-rose-500 text-white shadow-rose-900/40"
              : "bg-indigo-600 hover:bg-indigo-500 text-white shadow-indigo-900/40"
          } disabled:opacity-50 disabled:cursor-not-allowed`}
        >
          {status.is_call_active ? (
            <>
              <Square className="w-5 h-5" /> Зупинити синхронний дзвінок
            </>
          ) : (
            <>
              <Play className="w-5 h-5" /> Запустити синхронний переклад дзвінка (Full Duplex)
            </>
          )}
        </button>
      </div>
    </div>
  );
});
