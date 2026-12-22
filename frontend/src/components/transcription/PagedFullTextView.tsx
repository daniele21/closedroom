import { useEffect, useRef, useState } from 'react';
import { Search, ChevronUp, ChevronDown, ChevronLeft, ChevronRight } from 'lucide-react';
import { Button } from '../ui/Button';
import { useTranslation } from '../../i18n/i18n';
import { type PagedTranscript, turnReadKey, useAdjacentTurnPrefetch } from './useTurnQueries';
import { ApiClient, type ParagraphPage } from '../../api/apiClient';
import { PARAGRAPHS_PER_PAGE, useParagraphPage, useParagraphSearch } from './useParagraphQueries';
import { paragraphHighlights } from './paragraphHighlights';

const COLORS = [
  'text-indigo-600 dark:text-indigo-400 bg-indigo-500/5 px-1 py-0.5 rounded',
  'text-emerald-600 dark:text-emerald-400 bg-emerald-500/5 px-1 py-0.5 rounded',
  'text-amber-600 dark:text-amber-400 bg-amber-500/5 px-1 py-0.5 rounded',
  'text-rose-600 dark:text-rose-400 bg-rose-500/5 px-1 py-0.5 rounded',
  'text-sky-600 dark:text-sky-400 bg-sky-500/5 px-1 py-0.5 rounded',
  'text-violet-600 dark:text-violet-400 bg-violet-500/5 px-1 py-0.5 rounded',
  'text-teal-600 dark:text-teal-400 bg-teal-500/5 px-1 py-0.5 rounded',
  'text-fuchsia-600 dark:text-fuchsia-400 bg-fuchsia-500/5 px-1 py-0.5 rounded',
];

function pager(page: number, pages: number): Array<number | string> {
  if (pages <= 7) return Array.from({ length: pages }, (_, i) => i);
  const visible = [...new Set([0, ...[page - 1, page, page + 1].filter(i => i >= 0 && i < pages), pages - 1])].sort((a, b) => a - b);
  return visible.flatMap((index, i) => i && visible[i - 1] + 1 < index ? [`gap-${index}`, index] : [index]);
}

export default function PagedFullTextView({ source, onRefresh }: {
  source: PagedTranscript;
  onRefresh?: () => Promise<void>;
}) {
  const { lang } = useTranslation();
  const it = lang === 'it';
  const [page, setPage] = useState(0);
  const [query, setQuery] = useState('');
  const [activeMatch, setActiveMatch] = useState(0);
  const remotePage = useParagraphPage(source, page);
  const search = useParagraphSearch(source, query);
  const [metadata, setMetadata] = useState({ total: 0, words: source.index.word_count });
  const container = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (remotePage.data) setMetadata({ total: remotePage.data.total, words: remotePage.data.word_count });
  }, [remotePage.data]);
  const total = remotePage.data?.total ?? metadata.total;
  const wordCount = remotePage.data?.word_count ?? metadata.words;
  const pages = Math.max(1, Math.ceil(total / PARAGRAPHS_PER_PAGE));
  useAdjacentTurnPrefetch<ParagraphPage>(source, page, pages, Boolean(remotePage.data), !query.trim(),
    (neighbor, signal) => ApiClient.transcriptParagraphPage(source.id, source.index.revision, neighbor, signal),
    neighbor => turnReadKey(source, 'paragraphs:page:' + neighbor));
  const result = search.data;
  const hitCount = result?.total ?? 0;
  useEffect(() => {
    if (result?.total) {
      setActiveMatch(0);
      setPage(result.ends.findIndex(end => end > 0));
    }
  }, [result]);
  useEffect(() => {
    container.current?.querySelector('[aria-current="true"]')?.scrollIntoView?.({ block: 'nearest' });
  }, [activeMatch, remotePage.data]);
  const jump = (match: number) => {
    if (!result?.total) return;
    const next = ((match % result.total) + result.total) % result.total;
    setActiveMatch(next);
    setPage(result.ends.findIndex(end => end > next));
  };

  let offset = result?.ends[page - 1] ?? 0;
  const fragments = (remotePage.data?.items || []).map(fragment => {
    const highlighted = paragraphHighlights(fragment, result ? query : '', offset, activeMatch);
    offset += highlighted.count;
    return { fragment, runs: highlighted.runs };
  });

  return (
    <div className="flex flex-col gap-4" data-paged-paragraphs>
      <div className="flex flex-col sm:flex-row items-center justify-between gap-3 p-3 bg-bg-surface border border-border-subtle rounded-xl">
        <div className="relative w-full sm:w-80">
          <span className="absolute inset-y-0 left-3 flex items-center text-text-muted pointer-events-none">
            <Search className="w-4 h-4" />
          </span>
          <input
            type="text"
            value={query}
            maxLength={512}
            onChange={event => { setQuery(event.target.value); setActiveMatch(0); }}
            onKeyDown={event => { if (event.key === 'Enter') { event.preventDefault(); jump(activeMatch + (event.shiftKey ? -1 : 1)); } }}
            data-paragraph-search
            aria-label={it ? 'Cerca nella trascrizione' : 'Find in transcript'}
            placeholder={it ? 'Cerca nel testo...' : 'Find in text...'}
            className="w-full pl-9 pr-4 py-1.5 rounded-lg border border-border-subtle bg-bg-elevated text-sm text-text-primary outline-none transition-colors focus:border-border-focus"
          />
        </div>
        <div className="flex items-center gap-3 text-xs text-text-muted shrink-0">
          <span>{wordCount.toLocaleString(lang)} {it ? 'parole' : 'words'}</span>
          {!!query.trim() && (
            <div className="flex items-center gap-1 text-text-secondary">
              <span data-paragraph-result aria-live="polite">
                {search.loading ? (it ? 'Ricerca…' : 'Searching…') : search.error ? '—' :
                  hitCount > 0 ? `${activeMatch + 1}/${hitCount}` : (it ? 'Nessun risultato' : 'No results')}
              </span>
              <Button size="sm" variant="ghost" aria-label={it ? 'Risultato precedente' : 'Previous match'} onClick={() => jump(activeMatch - 1)} disabled={!hitCount} className="h-7 w-7 p-0"><ChevronUp className="w-4 h-4" /></Button>
              <Button size="sm" variant="ghost" aria-label={it ? 'Risultato successivo' : 'Next match'} onClick={() => jump(activeMatch + 1)} disabled={!hitCount} className="h-7 w-7 p-0"><ChevronDown className="w-4 h-4" /></Button>
            </div>
          )}
        </div>
      </div>

      {(remotePage.error || search.error) && (
        <div role="alert" className="flex items-center justify-between gap-2 text-sm text-text-secondary">
          <span>{it ? 'Impossibile caricare la trascrizione.' : 'Unable to load the transcript.'}</span>
          <Button size="sm" onClick={() => { void onRefresh?.(); remotePage.retry(); search.retry(); }}>
            {it ? 'Riprova' : 'Retry'}
          </Button>
        </div>
      )}
      <div ref={container} data-paragraph-page={page} className="flex flex-col gap-1.5 select-text leading-relaxed text-text-primary text-sm max-h-[60vh] overflow-y-auto pr-1" aria-busy={remotePage.loading}>
        {remotePage.loading && <p role="status" className="p-3 text-text-muted">{it ? 'Caricamento…' : 'Loading…'}</p>}
        {fragments.map(({ fragment, runs }) => {
          const label = fragment.speaker_kind === 'unattributed'
            ? (it ? 'Audio non attribuito' : 'Unattributed audio')
            : fragment.speaker_kind === 'unknown'
              ? (it ? 'Voce da identificare' : 'Unidentified voice') : fragment.speaker_name;
          return (
            <div key={fragment.ordinal} data-paragraph-fragment={fragment.ordinal} data-paragraph-continuation={Boolean(fragment.continuation)} className="py-1 px-1.5 rounded hover:bg-bg-elevated/20 transition-colors flex items-start gap-2">
              <span className={`text-xs font-extrabold ${COLORS[fragment.color_index % COLORS.length]} shrink-0 w-28 truncate text-right border-r border-border-subtle/30 pr-2`} title={label}>{label}</span>
              <p className="text-text-secondary flex-1 text-xs sm:text-sm break-words">
                {runs.map((part, i) => part.hit
                  ? <mark key={i} aria-current={part.active ? 'true' : undefined} className={part.active ? 'bg-amber-400 dark:bg-amber-500 text-black font-semibold ring-2 ring-amber-600' : 'bg-yellow-200 dark:bg-yellow-800/60 text-text-primary'}>{part.text}</mark>
                  : part.text)}
              </p>
            </div>
          );
        })}
      </div>

      {pages > 1 && (
        <nav aria-label={it ? 'Pagine della trascrizione' : 'Transcript pages'} className="flex items-center justify-between border-t border-border-subtle pt-3">
          <Button size="sm" variant="ghost" onClick={() => setPage(current => Math.max(0, current - 1))} disabled={page === 0} className="flex items-center gap-1 text-xs">
            <ChevronLeft className="w-4 h-4" /> {it ? 'Precedente' : 'Previous'}
          </Button>
          <div className="flex items-center gap-1">
            {pager(page, pages).map(index => typeof index === 'string'
              ? <span key={index} className="text-xs text-text-muted px-1">…</span>
              : <button key={index} onClick={() => setPage(index)} aria-current={index === page ? 'page' : undefined} aria-label={`${it ? 'Pagina' : 'Page'} ${index + 1}`} className={`min-w-[28px] h-7 rounded-md text-xs font-medium transition-colors cursor-pointer border-none ${index === page ? 'bg-accent text-white' : 'bg-transparent text-text-secondary hover:bg-bg-elevated hover:text-text-primary'}`}>{index + 1}</button>)}
          </div>
          <Button size="sm" variant="ghost" onClick={() => setPage(current => Math.min(pages - 1, current + 1))} disabled={page === pages - 1} className="flex items-center gap-1 text-xs">
            {it ? 'Successivo' : 'Next'} <ChevronRight className="w-4 h-4" />
          </Button>
        </nav>
      )}
    </div>
  );
}
