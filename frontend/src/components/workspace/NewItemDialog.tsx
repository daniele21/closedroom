import { AudioLines, Files, Layers, Mic, FileText } from 'lucide-react';
import { DialogContent, DialogBody, DialogHeader } from '../ui/Dialog';
import { useTranslation } from '../../i18n/i18n';

export function NewItemDialog({ navigate }: { navigate: (page: string, detail?: string) => void }) {
  const { lang } = useTranslation();
  const it = lang === 'it';
  const actions = [
    { icon: Mic, title: it ? 'Registra riunione' : 'Record meeting', page: 'recording' },
    { icon: AudioLines, title: it ? 'Importa audio' : 'Import audio', page: 'transcription', detail: 'import-audio' },
    { icon: Layers, title: it ? 'Unisci trascrizioni' : 'Merge transcripts', page: 'transcription', detail: 'merge-audio' },
    { icon: FileText, title: it ? 'Analizza file' : 'Analyze file', page: 'analysis', detail: 'import-file' },
    { icon: Files, title: it ? 'Apri documenti' : 'Open documents', page: 'analysis' },
  ];
  return (
    <DialogContent size="sm">
      <DialogHeader title={it ? 'Nuovo' : 'New'} description={it ? 'Scegli una sorgente o apri un documento.' : 'Choose a source or open a document.'} />
      <DialogBody>
        {actions.map(({ icon: Icon, title, page, detail }, index) => (
          <button autoFocus={index === 0} key={detail ?? page} type="button" className="workspace-nav-item w-full"
            data-create={detail ?? page} onClick={() => navigate(page, detail)}>
            <Icon size={18} aria-hidden="true" />{title}
          </button>
        ))}
      </DialogBody>
    </DialogContent>
  );
}
