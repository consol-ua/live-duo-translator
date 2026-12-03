import { AudioDevice } from "../api";

export function filterInputDevices(devices: AudioDevice[]): AudioDevice[] {
  return devices.filter((d) => d.max_input_channels > 0);
}

export function filterOutputDevices(devices: AudioDevice[]): AudioDevice[] {
  return devices.filter((d) => d.max_output_channels > 0);
}

/**
 * Detect whether the same virtual audio driver (e.g. BlackHole 2ch/16ch/64ch)
 * is selected simultaneously for outgoing virtual mic and incoming call audio.
 */
export function detectLoopbackRisk(
  virtualMic?: AudioDevice,
  callInput?: AudioDevice
): boolean {
  if (!virtualMic || !callInput) return false;
  const outName = virtualMic.name.toLowerCase();
  const inName = callInput.name.toLowerCase();

  if (outName === inName) return true;
  if (outName.includes("blackhole 2ch") && inName.includes("blackhole 2ch")) return true;
  if (outName.includes("blackhole 16ch") && inName.includes("blackhole 16ch")) return true;
  if (outName.includes("blackhole 64ch") && inName.includes("blackhole 64ch")) return true;

  if (
    outName.includes("blackhole") &&
    inName.includes("blackhole") &&
    !outName.includes("16ch") &&
    !inName.includes("16ch") &&
    !outName.includes("64ch") &&
    !inName.includes("64ch")
  ) {
    return true;
  }

  return false;
}
