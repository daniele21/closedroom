import { useEffect, useState } from 'react';
import { ArrowLeft, ChevronRight, FileText } from 'lucide-react';
import { ApiClient, ApiResponseError, type AnalysisRun } from '../../api/apiClient';
import { useTranslation } from '../../i18n/i18n';
import { renderMarkdown } from '../../utils/markdown';
import { Button } from '../ui/Button';
import { Card } from '../ui/Card';

interface Props {
  filter: string;
  onFilter: (value: string) => void;
  route: string | null;
  navigateTo: (page: string, detail?: string | null) => void;
}

function resultBody(run: AnalysisRun) {
  const values = [run.result_markdown, run.result?.markdown, run.result?.summary, run.result];
  return values.find((value): value is string => typeof value === 'string' && !!value.trim());
}

export default function DocumentResults({ route, navigateTo, filter, onFilter }: Props) {
  const { t, lang } = useTranslation();
  const it = lang === 'it';
  const fromActivities = route?.startsWith('run/');
  const id = route?.match(/^(?:run|document)\/([a-zA-Z0-9_-]+)$/)?.[1];
  const [results, setResults] = useState<AnalysisRun[] | null>(null);
  const [failure, setFailure] = useState<'missing' | 'invalid' | 'unavailable' | null>(null);
  const [attempt, setAttempt] = useState(0);
  const title = (run: AnalysisRun) => typeof run.result?.title === 'string' && run.result.title.trim()
    ? run.result.title : it ? 'Analisi documento' : 'Document analysis';

  useEffect(() => {
    let current = true;
    async function load() {
      if (route) {
        if (!id) return null;
        const run = await ApiClient.getAnalysisRun(id);
        if (run.scope_type !== 'inline_text' || run.id !== id) return null;
        return [run];
      }
      const { items } = await ApiClient.listAnalysisRuns({ scope_type: 'inline_text', limit: 100 });
      // Structured notes may project several virtual views from the same run.
      return items.filter(run => run.scope_type === 'inline_text' && !run.id.includes('::'));
    }
    load().then(items => {
      if (!current) return;
      if (items) setResults(items);
      else setFailure('invalid');
    }).catch(error => {
      if (!current) return;
      setFailure(route && error instanceof ApiResponseError && error.status === 404 ? 'missing' : 'unavailable');
    });
    return () => { current = false; };
  }, [attempt, id, route]);

  const reload = () => {
    setResults(null);
    setFailure(null);
    setAttempt(value => value + 1);
  };
  const run = route && results?.[0];
  const body = run && resultBody(run);
  const statusLabel = (status: string) => {
    if (['completed', 'failed', 'cancelled', 'interrupted'].includes(status)) return t(`activities.${status}`);
    if (['queued', 'running', 'cancelling', 'waiting_for_service', 'retrying'].includes(status)) return t(`meetingProgress.${status}`);
    return it ? 'Stato non disponibile' : 'Status unavailable';
  };
  const query = filter.trim().toLocaleLowerCase(lang);
  const visible = results?.filter(item => title(item).toLocaleLowerCase(lang).includes(query));
  const filterLabel = it ? 'Filtra per titolo' : 'Filter by title';
  const documents = it ? 'Documenti' : 'Documents';
  return <section className="mx-auto max-w-4xl space-y-6" data-document-results>
    {route ? <Button variant="ghost" onClick={() => navigateTo(fromActivities ? 'activities' : 'analysis')}>
      <ArrowLeft size={16} aria-hidden />{fromActivities ? t('activities.title') : documents}
    </Button> : null}
    <header className="flex flex-wrap items-center justify-between gap-3">
      <h1 className="text-2xl font-bold text-text-primary">{run ? title(run) : documents}</h1>
      {!route && <div className="flex flex-wrap gap-2">
        <Button variant="secondary" onClick={() => navigateTo('analysis', 'history')}>
          {it ? 'Analizza trascrizione' : 'Analyze transcript'}
        </Button>
        <Button onClick={() => navigateTo('analysis', 'import-file')}>
          {it ? 'Analizza file' : 'Analyze file'}
        </Button>
      </div>}
    </header>
    {failure ? <Card role="alert">
      <p className="mb-3">{failure === 'missing'
        ? (it ? 'Analisi non trovata. Potrebbe essere stata rimossa.' : 'Analysis not found. It may have been removed.')
        : failure === 'invalid'
          ? (it ? 'Il link non identifica un’analisi di documento valida.' : 'This link does not identify a valid document analysis.')
          : (it ? 'Impossibile caricare i risultati. Riprova tra poco.' : 'Unable to load results. Try again shortly.')}</p>
      {failure !== 'invalid' && <Button variant="secondary" onClick={reload}>{it ? 'Riprova' : 'Retry'}</Button>}
    </Card> : !results ? <p role="status">{t('common.loading')}</p> : run ? (
      <Card className="space-y-4">
        {run.status === 'completed' && body
          ? <div className="prose prose-sm max-w-none text-text-secondary">{renderMarkdown(body)}</div>
          : <>
            <p role="status">{run.status === 'completed'
              ? (it ? 'Nessun testo disponibile.' : 'No text available.')
              : statusLabel(run.status)}</p>
            <Button variant="secondary" onClick={reload}>{t('activities.refresh')}</Button>
          </>}
      </Card>
    ) : <>
      <p className="text-sm text-text-secondary">{it ? 'Analisi recenti di file indipendenti dalle riunioni.' : 'Recent analyses of files outside meetings.'}</p>
      {results.length === 0 && <p>{it ? 'Analizza un file per iniziare.' : 'Analyze a file to get started.'}</p>}
      {results.length > 0 && <input type="search" aria-label={filterLabel} placeholder={filterLabel}
        className="w-full rounded-lg border border-border-subtle bg-bg-surface px-3 py-2 text-sm focus-visible:outline-accent"
        value={filter} onChange={event => onFilter(event.target.value)} />}
      {results.length > 0 && !visible?.length && <p role="status">{it ? 'Nessun titolo corrispondente.' : 'No matching titles.'}</p>}
      <ul className="divide-y divide-border-subtle">{visible?.map(item =>
        <li key={item.id}>
          <button type="button" className="flex w-full items-center gap-4 rounded-lg p-4 text-left hover:bg-bg-hover focus-visible:outline-accent"
            onClick={() => navigateTo('analysis', `document/${item.id}`)}>
            <FileText size={18} aria-hidden />
            <span className="min-w-0 flex-1">
              <strong className="block truncate">{title(item)}</strong>
              <span className="text-xs text-text-secondary">{new Date(item.created_at * 1000).toLocaleString(lang)} · {statusLabel(item.status)}</span>
            </span>
            <ChevronRight size={16} aria-hidden />
          </button>
        </li>)}</ul>
    </>}
  </section>;
}
