/**
 * InsightDetailDialog.tsx
 * Reusable drawer for viewing actions, decisions, and risks in detail.
 *
 * Features:
 * - Tab switcher: Actions | Decisions | Risks
 * - Inline search/filter
 * - Full item detail: text, owner, due date, priority, source meeting, project
 * - Empty state per tab
 */

import { lazy, Suspense } from 'react';
import { Dialog, DialogContent, DialogHeader } from '../ui/Dialog';
import { useTranslation } from '../../i18n/i18n';
import type { InsightContentProps } from './InsightDetailContent';

const InsightDetailContent = lazy(() => import('./InsightDetailContent'));

export type { InsightTab } from './InsightDetailContent';

export interface InsightDetailDialogProps extends InsightContentProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  dataTour?: string;
}

// Keep focus trapping and Escape available while the optional cards load.
export function InsightDetailDialog({ open, onOpenChange, dataTour, ...content }: InsightDetailDialogProps) {
  const { t } = useTranslation();
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent dataTour={dataTour} size="lg" className="max-h-[85vh] flex flex-col">
        <Suspense fallback={<DialogHeader title={t('common.loading')} />}>
          <InsightDetailContent {...content} />
        </Suspense>
      </DialogContent>
    </Dialog>
  );
}
