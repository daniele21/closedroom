import { useEffect, useState } from 'react';
import { Shield } from 'lucide-react';
import { ApiClient, type Settings } from '../../api/apiClient';
import { isLocalLlmProvider } from '../../features/config/llmConfig';
import { useTranslation } from '../../i18n/i18n';
import { ProcessingNotice } from '../ProcessingNotice';
import { Button } from '../ui/Button';
import { Dialog, DialogBody, DialogContent, DialogHeader, DialogTrigger } from '../ui/Dialog';

function SavedPrivacy() {
  const { lang } = useTranslation();
  const it = lang === 'it';
  const [attempt, retry] = useState(0);
  const [saved, setSaved] = useState<Settings | null | undefined>();
  useEffect(() => {
    let current = true;
    ApiClient.getSettings().then(
      settings => { if (current) setSaved(settings); },
      () => { if (current) setSaved(null); },
    );
    return () => { current = false; };
  }, [attempt]);

  if (saved === undefined) return <p role="status">{it ? 'Verifica in corso…' : 'Checking settings…'}</p>;
  if (!saved) return <div role="alert" className="flex flex-col items-start gap-3">
    {it ? 'Impossibile verificare le impostazioni salvate.' : 'Could not verify saved settings.'}
    <Button onClick={() => { setSaved(undefined); retry(n => n + 1); }}>{it ? 'Riprova' : 'Retry'}</Button>
  </div>;

  const local = it ? 'Su questo Mac' : 'On this Mac';
  const unknown = it ? 'Da verificare' : 'Unverified';
  const speechmatics = saved.asr_provider === 'speechmatics';
  const gemini = saved.llm_provider === 'gemini';
  const rows = [
    [it ? 'Archivio attivo' : 'Active storage', saved.storage_effective_mode === 'local' ? local
      : saved.storage_effective_mode === 'gcs' ? 'Google Cloud Storage' : unknown],
    [it ? 'Trascrizione' : 'Transcription', speechmatics ? 'Speechmatics · Cloud' : saved.asr_provider === 'local' ? local : unknown],
    [it ? 'Note e analisi' : 'Notes & analysis', gemini ? 'Gemini · Cloud'
      : saved.llm_provider === 'mock' ? (it ? 'Simulazione' : 'Simulation')
      : isLocalLlmProvider(saved.llm_provider) ? (it ? 'Modello locale' : 'Local model') : unknown],
  ];
  return <div className="flex flex-col gap-4 text-sm">
    <dl className="divide-y divide-border-subtle">
      {rows.map(([key, value]) => <div key={key} className="flex flex-wrap justify-between gap-2 py-2">
        <dt className="text-text-secondary">{key}</dt><dd className="font-semibold">{value}</dd>
      </div>)}
    </dl>
    <ProcessingNotice speechmatics={speechmatics} gemini={gemini} />
    {saved.storage_preference === 'gcs' && saved.storage_effective_mode === 'local' &&
      <p className="text-warning">{it ? 'Google Cloud è una preferenza salvata. Il caricamento automatico è inattivo.' : 'Google Cloud is a saved preference. Automatic uploads are inactive.'}</p>}
    <details className="rounded-xl border border-border-subtle p-3">
      <summary className="cursor-pointer font-medium">{it ? 'Cartelle e conservazione' : 'Folders and retention'}</summary>
      <dl className="mt-3 space-y-2">
        {[[it ? 'Registrazioni' : 'Recordings', saved.recordings_dir], [it ? 'Trascrizioni' : 'Transcripts', saved.transcriptions_dir]].map(([label, path]) =>
          <div key={label}><dt>{label}</dt><dd className="break-all text-text-secondary">{path || unknown}</dd></div>)}
      </dl>
      {saved.storage_capability === 'preparation_only' &&
        <p className="mt-3 text-text-secondary">{it ? 'La finestra di doppia copia non elimina i file locali. Archiviare una riunione non la cancella.' : 'The dual-copy window does not delete local files. Archiving a meeting does not erase it.'}</p>}
    </details>
  </div>;
}

export function PrivacyCenter({ onSettings }: { onSettings?: () => void }) {
  const { lang } = useTranslation();
  const it = lang === 'it';
  const [open, setOpen] = useState(false);
  return <Dialog open={open} onOpenChange={setOpen}>
    <DialogTrigger asChild>
      <button type="button" className="workspace-nav-item workspace-activity-trigger" aria-label="Privacy" title="Privacy" data-privacy-center>
        <Shield className="h-[18px] w-[18px]" aria-hidden="true" />
        <span className="workspace-activity-label">Privacy</span>
      </button>
    </DialogTrigger>
    <DialogContent size="md">
      <DialogHeader title={it ? 'Centro privacy' : 'Privacy center'} description={it
        ? 'Impostazioni salvate. Le scelte per una singola operazione possono variare. Qui non viene mostrato lo storico degli invii.'
        : 'Saved defaults. Individual jobs can use different providers. This view does not show transfer history.'} />
      <DialogBody className="flex flex-col gap-4">
        {open && <SavedPrivacy />}
        {onSettings && <Button variant="secondary" onClick={() => { setOpen(false); onSettings(); }}>
          {it ? 'Gestisci impostazioni' : 'Manage settings'}
        </Button>}
      </DialogBody>
    </DialogContent>
  </Dialog>;
}
