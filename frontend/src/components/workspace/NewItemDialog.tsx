import { AudioLines, Files, Layers, Mic, FileText } from 'lucide-react';
import { DialogContent, DialogBody, DialogHeader } from '../ui/Dialog';
import { useTranslation } from '../../i18n/i18n';

interface NewItemDialogProps {
  project: string;
  navigate: (page: string, detail?: string) => void;
}

export function NewItemDialog({ project, navigate }: NewItemDialogProps) {
  const { lang } = useTranslation();
  const it = lang === 'it';
  const actions = [
    { icon: Mic, title: it ? 'Registra riunione' : 'Record meeting', page: 'recording',
      hint: project ? (it ? `Progetto · ${project}` : `Project · ${project}`) : (it ? 'Scegli titolo e progetto' : 'Choose a title and project') },
    { icon: AudioLines, title: it ? 'Importa audio' : 'Import audio', page: 'transcription', detail: 'import-audio',
      hint: it ? 'Trascrivi un file audio' : 'Transcribe an audio file' },
    { icon: Layers, title: it ? 'Unisci trascrizioni' : 'Merge transcripts', page: 'transcription', detail: 'merge-audio',
      hint: it ? 'Combina il testo senza unire l’audio' : 'Combine text without joining audio' },
    { icon: FileText, title: it ? 'Analizza file' : 'Analyze file', page: 'analysis', detail: 'import-file',
      hint: it ? 'Analizza testo, JSON o audio' : 'Analyze text, JSON or audio' },
    { icon: Files, title: it ? 'Apri documenti' : 'Open documents', page: 'analysis',
      hint: it ? 'Ritrova le analisi precedenti' : 'Find previous analyses' },
  ];
  return (
    <DialogContent size="sm">
      <DialogHeader title={it ? 'Nuovo' : 'New'} description={it ? 'Scegli una sorgente o apri un documento.' : 'Choose a source or open a document.'} />
      <DialogBody>
        {actions.map(({ icon: Icon, title, hint, page, detail }, index) => (
          <button autoFocus={index === 0} key={detail ?? page} type="button" className="workspace-nav-item w-full"
            aria-label={title} aria-describedby={`hint-${detail ?? page}`}
            data-create={detail ?? page} onClick={() => navigate(page, detail)}>
            <Icon size={18} className="shrink-0" aria-hidden="true" />
            <span className="min-w-0 py-2">
              {title}
              <span id={`hint-${detail ?? page}`} className={`block text-xs font-normal text-text-secondary ${page === 'recording' && project ? 'truncate' : 'break-words'}`} title={hint}>{hint}</span>
            </span>
          </button>
        ))}
      </DialogBody>
    </DialogContent>
  );
}
