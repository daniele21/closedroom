import { TriangleAlert } from 'lucide-react';
import type { AudioSourceHealth } from '../../hooks/useRecorder';
import { useTranslation } from '../../i18n/i18n';

// Only recovery events indicate a fault. A quiet meter can also mean intentional silence.
export function AudioSourceWarning({ health, mode, compact = false }: {
  health: AudioSourceHealth;
  mode: string;
  compact?: boolean;
}) {
  const { t, lang } = useTranslation();
  const affected = (['mic', 'system'] as const).filter(source =>
    mode !== (source === 'mic' ? 'pc_only' : 'mic_only') && health[source] !== 'healthy');
  if (!affected.length) return null;

  const recovering = affected.every(source => health[source] === 'recovering');
  const label = recovering
    ? (lang === 'it' ? 'Riconnessione' : 'Reconnecting')
    : (lang === 'it' ? 'Audio interrotto' : 'Audio interrupted');
  const compactLabel = recovering ? label : (lang === 'it' ? 'Interruzione' : 'Interrupted');
  const names = affected.map(source => t(source === 'mic' ? 'recording.sourceMic' : 'recording.sourceSystem'));
  const detail = `${label} · ${names.join(', ')}`;
  const tone = recovering
    ? 'bg-[var(--cr-warning-bg)] text-[color:var(--cr-warning)]'
    : 'bg-[var(--cr-danger-bg)] text-[color:var(--cr-danger)]';

  return (
    <span role={recovering ? 'status' : 'alert'} aria-atomic="true" title={detail}
      className={`flex min-w-0 items-center gap-1 font-semibold ${tone} ${compact
        ? 'rounded-md px-1.5 py-0.5 text-[11px]'
        : 'mt-3 rounded-lg px-3 py-2 text-sm'}`}>
      <TriangleAlert className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
      {compact ? (
        <>
          <span className="sr-only">{detail}</span>
          <span className="truncate" aria-hidden="true">
            {affected.map(source => source === 'mic' ? 'Mic' : 'Mac').join(' + ')} · {compactLabel}
          </span>
        </>
      ) : detail}
    </span>
  );
}
