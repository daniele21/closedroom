import { Camera, Check, Loader2, PencilLine, Square, Undo2 } from 'lucide-react';

// Pure recording controls: the overlay page remains the sole owner of capture,
// persistence, admission/stop lifecycle and every version-aware Undo.
interface RecordingOverlayActionsProps {
  lang: string;
  noteComposerOpen: boolean;
  hasNoteDraft: boolean;
  noteCount: number;
  screenshotCount: number;
  isRecording: boolean;
  isStopping: boolean;
  isAnchoringNote: boolean;
  isSavingNote: boolean;
  isUndoingNote: boolean;
  isCapturingScreenshot: boolean;
  isUndoingScreenshot: boolean;
  lastSavedNoteId: string | null;
  lastSavedScreenshotId: string | null;
  captureBackend: 'native' | 'browser';
  selectedDisplayId: number | null;
  screenshotShortcut: string;
  screenshotLabel: string;
  onOpenNote: () => void;
  onUndoNote: () => void;
  onCaptureScreenshot: () => void;
  onUndoScreenshot: () => void;
  onStop: () => void;
}

export function RecordingOverlayActions({
  lang,
  noteComposerOpen,
  hasNoteDraft,
  noteCount,
  screenshotCount,
  isRecording,
  isStopping,
  isAnchoringNote,
  isSavingNote,
  isUndoingNote,
  isCapturingScreenshot,
  isUndoingScreenshot,
  lastSavedNoteId,
  lastSavedScreenshotId,
  captureBackend,
  selectedDisplayId,
  screenshotShortcut,
  screenshotLabel,
  onOpenNote,
  onUndoNote,
  onCaptureScreenshot,
  onUndoScreenshot,
  onStop,
}: RecordingOverlayActionsProps) {
  const it = lang === 'it';
  const noteAction = noteComposerOpen
    ? (it ? 'Chiudi nota' : 'Close note')
    : hasNoteDraft
      ? (it ? 'Riprendi la bozza della nota' : 'Resume unsaved note')
      : (it ? 'Aggiungi nota' : 'Add note');
  const undoNote = it ? 'Annulla ultima nota salvata' : 'Undo last saved note';
  const undoShot = it ? 'Annulla ultimo screenshot' : 'Undo last screenshot';
  const screenHint = captureBackend !== 'native'
    ? (it ? 'Schermate disponibili nell’app Mac' : 'Screenshots require the Mac app')
    : selectedDisplayId === null
      ? (it ? 'Scegli prima uno schermo' : 'Choose a screen first')
      : screenshotShortcut;

  return (
    <>
        <div role="group" aria-label={it ? 'Note' : 'Notes'} className={`flex h-9 shrink-0 overflow-hidden rounded-lg border focus-within:ring-2 focus-within:ring-white/70 ${
          lastSavedNoteId !== null
            ? 'border-amber-200/30 bg-amber-200/10'
            : noteComposerOpen || hasNoteDraft
              ? 'border-amber-200/50 bg-amber-200/10'
              : 'border-white/15 bg-white/[0.08]'
        }`}>
          <button
            type="button"
            onClick={onOpenNote}
            disabled={isStopping || isAnchoringNote || isSavingNote || isUndoingNote || !isRecording}
            className="flex h-full items-center gap-1 px-2 text-[11px] tabular-nums font-semibold text-white/90 transition hover:bg-white/[0.05] active:scale-[0.97] disabled:cursor-not-allowed disabled:opacity-35"
            aria-label={noteAction}
            aria-busy={isAnchoringNote || isSavingNote}
            aria-expanded={noteComposerOpen}
            aria-controls="overlay-note-composer"
            title={noteAction}
            data-note-action="true"
            data-note-draft={hasNoteDraft}
            data-persisted={lastSavedNoteId !== null}
          >
            {isAnchoringNote || isSavingNote ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
            ) : lastSavedNoteId !== null ? (
              <Check className="h-3.5 w-3.5 text-amber-100" aria-hidden="true" />
            ) : (
              <PencilLine className="h-3.5 w-3.5 text-amber-100/85" aria-hidden="true" />
            )}
            <span>{lang === 'it' ? 'Note' : 'Notes'} {noteCount}{hasNoteDraft && <span aria-hidden="true" className="ml-1 text-amber-100">•</span>}</span>
          </button>
          {lastSavedNoteId && (
            <button
              type="button"
              onClick={onUndoNote}
              disabled={isUndoingNote || isStopping}
              className="flex h-full items-center border-l border-amber-100/15 w-8 justify-center focus-visible:bg-white/20 text-amber-100/75 transition hover:bg-amber-100/10 disabled:opacity-35"
              data-note-undo="true"
              aria-label={undoNote}
              title={undoNote}
            >
              {isUndoingNote ? <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" /> : <Undo2 className="h-3.5 w-3.5" aria-hidden="true" />}
            </button>
          )}
        </div>

        <div role="group" aria-label={it ? 'Schermate' : 'Screenshots'} className={`flex h-9 shrink-0 overflow-hidden rounded-lg border focus-within:ring-2 focus-within:ring-white/70 ${
          lastSavedScreenshotId !== null
            ? 'border-emerald-300/30 bg-emerald-300/12'
            : 'border-white/10 bg-white/[0.08]'
        }`}>
          <button
            type="button"
            onClick={onCaptureScreenshot}
            disabled={isStopping || isCapturingScreenshot || isUndoingScreenshot || !isRecording || captureBackend !== 'native' || selectedDisplayId === null}
            className={`flex h-full items-center gap-1 px-2 text-[11px] tabular-nums font-semibold transition active:scale-[0.97] ${
              lastSavedScreenshotId !== null
                ? 'text-emerald-100'
                : 'text-white/90 hover:bg-white/[0.05]'
            } disabled:cursor-not-allowed disabled:opacity-35`}
            title={screenHint}
            aria-busy={isCapturingScreenshot}
            aria-label={screenshotLabel}
            data-screenshot-action="true"
            data-persisted={lastSavedScreenshotId !== null}
          >
            {isCapturingScreenshot ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
            ) : lastSavedScreenshotId !== null ? (
              <Check className="h-3.5 w-3.5" aria-hidden="true" />
            ) : (
              <Camera className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            <span>{lang === 'it' ? 'Scatti' : 'Shots'} {screenshotCount}</span>
          </button>

          {lastSavedScreenshotId && (
            <button
              type="button"
              onClick={onUndoScreenshot}
              disabled={isUndoingScreenshot || isStopping}
              className="flex h-full items-center border-l border-emerald-200/20 w-8 justify-center focus-visible:bg-white/20 text-emerald-100/75 transition hover:bg-emerald-200/10 hover:text-emerald-50 disabled:cursor-not-allowed disabled:opacity-35"
              aria-label={undoShot}
              title={undoShot}
              data-screenshot-undo="true"
            >
              {isUndoingScreenshot ? <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" /> : <Undo2 className="h-3.5 w-3.5" aria-hidden="true" />}
            </button>
          )}
        </div>

        <span className="sr-only" role="status" aria-atomic="true">
          {it
            ? `Note salvate: ${noteCount}. Schermate salvate: ${screenshotCount}.`
            : `Saved notes: ${noteCount}. Saved screenshots: ${screenshotCount}.`}
        </span>
        <span className="h-5 w-px shrink-0 bg-white/20" aria-hidden="true" />
        <button
          type="button"
          onClick={onStop}
          disabled={isStopping || !isRecording}
          className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-full transition active:scale-90 ${
            isStopping
              ? 'bg-amber-500/70 text-white'
              : !isRecording
              ? 'bg-white/10 text-white/30'
              : 'bg-red-500 text-white shadow-[0_0_18px_rgba(239,68,68,0.18)] hover:bg-red-400'
          } disabled:cursor-not-allowed`}
          title={it ? 'Termina e salva' : 'Stop and Save'}
          aria-label="Stop recording"
        >
          {isStopping ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
          ) : (
            <Square className="h-3.5 w-3.5 fill-current" aria-hidden="true" />
          )}
        </button>
    </>
  );
}
