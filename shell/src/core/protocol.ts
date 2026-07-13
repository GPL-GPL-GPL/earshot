// Protocol surface for the webviews — thin layer over the generated types in
// protocol/gen/ts (regenerate via protocol/generate.ps1; regen-diff test guards
// drift). This file adds only what the generator doesn't emit: the name→payload
// maps and strict envelope validation. The _Missing*/_Extra* assertions below
// fail the typecheck if the maps ever drift from EVENT_NAMES/CMD_NAMES.

import type {
  AckPlayedData,
  BargeinData,
  BargeinFalseData,
  BrainTextDeltaData,
  BrainThinkingData,
  BrainToolEndData,
  BrainToolStartData,
  BrainTurnDoneData,
  CmdName,
  DeviceChangedData,
  DevicesListData,
  DoctorReportData,
  DoctorRunData,
  ErrorData,
  EventName,
  FocusChangedData,
  FocusSetData,
  InterruptData,
  MuteSetData,
  PttStartData,
  PttStopData,
  RmsData,
  SayTextData,
  SessionResumeData,
  SessionsListData,
  SessionsSearchData,
  SessionTurnSavedData,
  SettingsGetData,
  SettingsPatchData,
  StateData,
  SttFinalData,
  SttPartialData,
  TierStatusData,
  TtsEndData,
  TtsPreviewData,
  TtsProgressData,
  TtsStartData,
  WakeDetectedData,
  WakeTestData,
} from '../../../protocol/gen/ts/protocol';

export type {
  EngineState,
  EndpointReason,
  RouterMode,
  SayStatus,
  TtsEngine,
  UtteranceSource,
  VoiceTier,
} from '../../../protocol/gen/ts/protocol';

export type Kind = 'event' | 'cmd' | 'resp';

export interface Envelope<D = Record<string, unknown>> {
  v: 1;
  seq: number;
  ts: number;
  kind: Kind;
  name: string;
  data: D;
}

/** Events the engine/brain push to UIs, keyed by wire name. */
export interface EventMap {
  'ack.played': AckPlayedData;
  bargein: BargeinData;
  'bargein.false': BargeinFalseData;
  'brain.text_delta': BrainTextDeltaData;
  'brain.thinking': BrainThinkingData;
  'brain.tool_end': BrainToolEndData;
  'brain.tool_start': BrainToolStartData;
  'brain.turn_done': BrainTurnDoneData;
  'device.changed': DeviceChangedData;
  'doctor.report': DoctorReportData;
  error: ErrorData;
  'focus.changed': FocusChangedData;
  rms: RmsData;
  'session.turn_saved': SessionTurnSavedData;
  state: StateData;
  'stt.final': SttFinalData;
  'stt.partial': SttPartialData;
  'tier.status': TierStatusData;
  'tts.end': TtsEndData;
  'tts.progress': TtsProgressData;
  'tts.start': TtsStartData;
  'wake.detected': WakeDetectedData;
}

/** Commands UIs send to the engine/brain, keyed by wire name. */
export interface CmdMap {
  'devices.list': DevicesListData;
  'doctor.run': DoctorRunData;
  'focus.set': FocusSetData;
  interrupt: InterruptData;
  'mute.set': MuteSetData;
  'ptt.start': PttStartData;
  'ptt.stop': PttStopData;
  'say.text': SayTextData;
  'session.resume': SessionResumeData;
  'sessions.list': SessionsListData;
  'sessions.search': SessionsSearchData;
  'settings.get': SettingsGetData;
  'settings.patch': SettingsPatchData;
  'tts.preview': TtsPreviewData;
  'wake.test': WakeTestData;
}

// Compile-time drift guards: each alias must resolve to never.
type AssertNever<T extends never> = T;
type _MissingEvents = AssertNever<Exclude<EventName, keyof EventMap>>;
type _ExtraEvents = AssertNever<Exclude<keyof EventMap, EventName>>;
type _MissingCmds = AssertNever<Exclude<CmdName, keyof CmdMap>>;
type _ExtraCmds = AssertNever<Exclude<keyof CmdMap, CmdName>>;

/** Strict envelope validation — malformed frames are dropped, never thrown. */
export function parseEnvelope(raw: unknown): Envelope | null {
  if (typeof raw !== 'string') return null;
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return null;
  }
  if (typeof parsed !== 'object' || parsed === null) return null;
  const e = parsed as Record<string, unknown>;
  if (e['v'] !== 1) return null;
  if (typeof e['seq'] !== 'number' || typeof e['ts'] !== 'number') return null;
  if (e['kind'] !== 'event' && e['kind'] !== 'cmd' && e['kind'] !== 'resp') return null;
  if (typeof e['name'] !== 'string') return null;
  if (typeof e['data'] !== 'object' || e['data'] === null) return null;
  return e as unknown as Envelope;
}
