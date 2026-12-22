import type { ActivityFailureCode } from '../api/apiClient';
import { useTranslation } from '../i18n/i18n';

// Keep recovery and the support code on an explicit whitelist. Older
// services, or newer categories this client does not know, remain generic.
function knownFailureCode(code: ActivityFailureCode | null | undefined): ActivityFailureCode {
  switch (code) {
    case 'ffmpeg_incompatible':
    case 'audio_unreadable':
    case 'audio_not_finalized':
    case 'resources_unavailable':
      return code;
    default:
      return 'unknown';
  }
}

export function ActivityFailureDetails({ failureCode }: {
  failureCode?: ActivityFailureCode | null;
}) {
  const { t } = useTranslation();
  const code = knownFailureCode(failureCode);
  return (
    <div className="mt-2 space-y-1 text-sm" data-activity-failure-code={code}>
      <p className="text-text-primary">{t(`activities.failures.${code}.reason`)}</p>
      <p className="text-text-secondary">{t(`activities.failures.${code}.recovery`)}</p>
      <details className="mt-2 text-xs text-text-secondary">
        <summary className="w-fit cursor-pointer rounded-sm py-1 font-medium hover:text-text-primary focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-border-focus">
          {t('activities.technicalDetails')}
        </summary>
        <p className="mt-1 break-words">{t('activities.supportCode', { code })}</p>
      </details>
    </div>
  );
}
