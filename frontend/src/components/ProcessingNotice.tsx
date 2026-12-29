import { Cloud } from 'lucide-react';
import { useTranslation } from '../i18n/i18n';

/** Explain the selected operation, independently of where recordings are stored. */
export function ProcessingNotice({ speechmatics, gemini }: { speechmatics?: boolean; gemini?: boolean }) {
  const { lang } = useTranslation();
  if (!speechmatics && !gemini) return null;
  return (
    <div role="status" className="cr-remote flex items-start gap-2" data-external-processing>
      <Cloud className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
      <div>
        <strong>{lang === 'it' ? 'Elaborazione esterna' : 'External processing'}</strong>
        {speechmatics && <p>{lang === 'it' ? 'Con questa scelta, Speechmatics riceverà il file audio.' : 'With this selection, Speechmatics will receive the audio file.'}</p>}
        {gemini && <p>{lang === 'it' ? 'Con questa scelta, Gemini riceverà il testo e le istruzioni.' : 'With this selection, Gemini will receive the text and instructions.'}</p>}
      </div>
    </div>
  );
}
