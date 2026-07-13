// Error humanizer — plain-English captions for the load-bearing failure modes.
// The user sees "Claude Code missing — install from claude.com/code", never
// "FileNotFoundError: claude.exe".
//
// Pattern ported from salvage
// earshot-fleet-archive/earshot-product-fleet-5/src/scripts/app.ts (~lines 64-90):
// lowercase substring probes for known failure signatures -> friendly one-liner
// with the fix; unknown errors fall back to an 80-char trim.

const MAX_RAW = 80;

export function humanizeError(raw: string, stage?: string): string {
  const m = (raw || '').toLowerCase();

  if (m.includes('python') && (m.includes('not found') || m.includes('no such file'))) {
    return 'Python is missing. Run scripts/bootstrap.ps1, then restart Earshot.';
  }
  if (
    m.includes('claude') &&
    (m.includes('not found') || m.includes('no such file') || m.includes('enoent'))
  ) {
    return 'Claude Code missing. Install from claude.com/code, then run claude auth login.';
  }
  if (m.includes('auth') || m.includes('login') || m.includes('unauthorized')) {
    return 'Claude not signed in. Run claude auth login in a terminal.';
  }
  if (
    m.includes('porcupine') ||
    m.includes('picovoice') ||
    m.includes('access_key') ||
    m.includes('accesskey')
  ) {
    return 'Wake-word key problem. Check the Picovoice key in Settings.';
  }
  if (m.includes('faster_whisper') || m.includes('whisper') || m.includes('ctranslate2')) {
    return 'Speech-to-text model unavailable. Run scripts/bootstrap.ps1 to fetch models.';
  }
  if (m.includes('kokoro')) {
    return 'Voice model missing. Run scripts/bootstrap.ps1 to fetch the Kokoro voice.';
  }
  if (m.includes('cuda') || m.includes('cudnn')) {
    return 'GPU trouble — speech recognition may fall back to CPU. See Doctor for details.';
  }
  if (
    m.includes('portaudio') ||
    m.includes('sounddevice') ||
    (m.includes('device') && (m.includes('audio') || m.includes('input') || m.includes('output')))
  ) {
    return 'Microphone or speaker problem. Check your audio devices.';
  }
  if (m.includes('connection refused') || m.includes('econnrefused') || m.includes('timed out')) {
    return 'The engine is not responding. It will restart automatically.';
  }

  const trimmed = raw.length > MAX_RAW ? raw.slice(0, MAX_RAW - 3) + '...' : raw;
  return stage ? `${stage}: ${trimmed}` : trimmed;
}
