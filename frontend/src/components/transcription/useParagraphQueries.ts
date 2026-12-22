import { ApiClient, type ParagraphPage, type TurnSearch } from '../../api/apiClient';
import { type PagedTranscript, turnReadKey, useTurnRead } from './useTurnQueries';

export const PARAGRAPHS_PER_PAGE = 12;

export function useParagraphPage(source: PagedTranscript | undefined, page: number) {
  return useTurnRead<ParagraphPage>(source ? turnReadKey(source, 'paragraphs:page:' + page) : null,
    signal => ApiClient.transcriptParagraphPage(source!.id, source!.index.revision, page, signal));
}

export function useParagraphSearch(source: PagedTranscript | undefined, query: string) {
  const term = query.trim() ? query : '';
  return useTurnRead<TurnSearch>(source && term ? turnReadKey(source, 'paragraphs:search:' + JSON.stringify(term)) : null,
    signal => ApiClient.searchTranscriptParagraphs(source!.id, source!.index.revision, term, signal), 35);
}
