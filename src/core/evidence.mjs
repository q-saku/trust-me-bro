// Distinguish a missing exit status from a verified zero.
const denied = 'NOT_EXECUTED | Permission denied or blocked. No tool output. Do not infer success, absence or exit code.';
const unknown = 'UNKNOWN | Execution unconfirmed. Do not claim success.';
const failed = 'FAILED | Tool error. Inspect the error below.';
const success = 'SUCCESS | Tool call only. Verify the requested outcome.';

function shell(code) {
  if (!Number.isSafeInteger(code) || code < 0) return unknown;
  return code === 0 ? 'SUCCESS | Shell exit=0 only. Verify the requested outcome.'
                    : 'FAILED | Shell exit=' + code;
}

export function piEvidence(event) {
  const { durationMs, isError, toolName, result } = event;
  if (durationMs === undefined && isError === true) return denied;
  if (!Number.isFinite(durationMs) || durationMs < 0 || typeof isError !== 'boolean') return unknown;
  if (toolName !== 'bash') return isError ? failed : success;
  const code = result?.structuredContent?.exit_code;
  return (code !== 0) === isError ? shell(code) : unknown;
}

export function openCodeEvidence(event) {
  if (event.status === 'error') {
    const tag = event.error?.error?._tag;
    if (['Permission.BlockedError', 'Permission.RejectedError'].includes(tag)) return denied;
    return event.tool === 'shell' ? unknown : failed;
  }
  if (event.status !== 'completed') return unknown;
  if (event.tool !== 'shell') return success;
  const { metadata, output } = event.result ?? {};
  return metadata?.status === 'completed' && output?.exitCode === metadata.exit
    ? shell(metadata.exit) : unknown;
}
