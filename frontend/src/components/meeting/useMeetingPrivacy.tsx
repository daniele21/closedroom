import { useEffect, useRef, useState } from 'react';
import { ApiClient } from '../../api/apiClient';
import { isLocalLlmProvider } from '../../features/config/llmConfig';
import { useTranslation } from '../../i18n/i18n';
import { ProcessingNotice } from '../ProcessingNotice';
import { Dialog, DialogContent, DialogHeader, DialogBody, DialogFooter } from '../ui/Dialog';
import { Button } from '../ui/Button';

type Operation = 'transcribe' | 'prepare' | 'analyze';
type Decision = { speechmatics: boolean; gemini: boolean; resolve: (accepted: boolean) => void };

/** Check saved providers only on user intent. A decision is valid for one meeting and one action. */
export function useMeetingPrivacy(recordingId: string | null) {
  const { lang } = useTranslation();
  const it = lang === 'it';
  const [decision, setDecision] = useState<Decision | null>(null);
  const scope = useRef<AbortController | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    scope.current = controller;
    setDecision(null);
    return () => controller.abort();
  }, [recordingId]);

  async function check(operation: Operation) {
    const signal = scope.current?.signal;
    if (!recordingId || !signal || signal.aborted) return null;
    const saved = await ApiClient.getSettings();
    if (signal.aborted) return null;
    const asr = operation !== 'analyze';
    const llm = operation !== 'transcribe';
    const speechmatics = asr && saved.asr_provider === 'speechmatics';
    const gemini = llm && saved.llm_provider === 'gemini';
    if ((asr && !speechmatics && saved.asr_provider !== 'local') ||
        (llm && !gemini && saved.llm_provider !== 'mock' && !isLocalLlmProvider(saved.llm_provider))) {
      throw new Error(it ? 'Verifica i provider nelle impostazioni prima di procedere.' : 'Verify the providers in Settings before continuing.');
    }
    if (speechmatics || gemini) {
      const accepted = await new Promise<boolean>(resolve => {
        const cancel = () => resolve(false);
        signal.addEventListener('abort', cancel, { once: true });
        setDecision({ speechmatics, gemini, resolve: value => {
          signal.removeEventListener('abort', cancel);
          setDecision(null);
          resolve(value);
        } });
      });
      if (!accepted || signal.aborted) return null;
      if (operation === 'prepare') {
        // Preparation uses server defaults, unlike explicitly pinned standalone jobs.
        const current = await ApiClient.getSettings();
        if (signal.aborted) return null;
        if (current.asr_provider !== saved.asr_provider || current.llm_provider !== saved.llm_provider) {
          throw new Error(it ? 'Provider cambiati. Ricontrolla e riprova.' : 'Providers changed. Review and retry.');
        }
      }
    }
    return { asr: saved.asr_provider, llm: saved.llm_provider };
  }

  return { check, dialog: decision && (
    <Dialog open onOpenChange={open => { if (!open) decision.resolve(false); }}>
      <DialogContent size="sm">
        <DialogHeader title={it ? 'Usare il cloud per questa riunione?' : 'Use cloud processing for this meeting?'}
          description={it ? 'Solo per questa operazione. Se un risultato è riutilizzabile, il passaggio può essere saltato.' : 'For this operation only. Steps with reusable results may be skipped.'} />
        <DialogBody>
          <ProcessingNotice speechmatics={decision.speechmatics} gemini={decision.gemini} />
          {decision.gemini && operationHint(it)}
        </DialogBody>
        <DialogFooter>
          <Button variant="secondary" onClick={() => decision.resolve(false)}>{it ? 'Annulla' : 'Cancel'}</Button>
          <Button onClick={() => decision.resolve(true)}>{it ? 'Continua con il cloud' : 'Continue with cloud'}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  ) };
}

function operationHint(it: boolean) {
  return <p className="mt-2 text-sm text-text-secondary">{it
    ? 'Il testo può includere la trascrizione e informazioni ricavate dagli screenshot.'
    : 'Text may include the transcript and information derived from screenshots.'}</p>;
}
