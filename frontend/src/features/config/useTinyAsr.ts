import { useEffect, useState } from 'react';
import { ApiClient } from '../../api/apiClient';
import { TINYASR_MODEL } from '../../api/config';
import { useTranslation } from '../../i18n/i18n';

export function useTinyAsr(provider: string, model: string, language: string, task: string) {
  const active = provider === 'local' && model === TINYASR_MODEL;
  const [installed, setInstalled] = useState<boolean>();
  const { lang } = useTranslation();
  const it = lang === 'it';
  useEffect(() => {
    let current = true;
    setInstalled(undefined);
    if (active) {
      ApiClient.checkModelCache(model).then(
        result => { if (current) setInstalled(result.cached === true); },
        () => { if (current) setInstalled(false); },
      );
    }
    return () => { current = false; };
  }, [active, model]);

  let issue = '';
  if (active) {
    if (installed === undefined) issue = it ? 'Verifica TinyASR…' : 'Checking TinyASR…';
    else if (!installed) issue = it ? 'TinyASR non disponibile. Serve una build con TinyASR installato.'
      : 'TinyASR unavailable. Use a build with TinyASR installed.';
    else if (task !== 'transcribe' || !['it', 'en', 'es', 'pt'].includes(language)) {
      issue = it ? 'Scegli Trascrizione e una lingua tra italiano, inglese, spagnolo e portoghese.'
        : 'Choose transcription and select Italian, English, Spanish or Portuguese.';
    }
  }
  return { active, issue, description: it
    ? 'TinyASR · Sul dispositivo · IT, EN, ES, PT · Rilevamento del parlato integrato'
    : 'TinyASR · On device · IT, EN, ES, PT · Built-in voice detection' };
}
