import React, { useState, useEffect } from 'react';
import { useTranslation } from '../../i18n/i18n';
import { Dialog, DialogBody, DialogContent, DialogHeader } from './Dialog';
import { Button } from './Button';
import { Input } from './Input';

interface ProjectPromptModalProps {
  isOpen: boolean;
  initialValue: string;
  onConfirm: (value: string) => void;
  onCancel: () => void;
  existingProjects: string[];
}

export function ProjectPromptModal({
  isOpen,
  initialValue,
  onConfirm,
  onCancel,
  existingProjects,
}: ProjectPromptModalProps) {
  const { t } = useTranslation();
  const [saving, setSaving] = useState(false);
  const [value, setValue] = useState(initialValue);

  useEffect(() => {
    if (isOpen) {
      setValue(initialValue);
    }
  }, [isOpen, initialValue]);

  if (!isOpen) return null;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (saving) return;
    setSaving(true);
    try {
      await onConfirm(value.trim());
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open={isOpen} onOpenChange={open => { if (!open && !saving) onCancel(); }}>
      <DialogContent hideClose={saving} className="max-h-[95vh]">
        <DialogHeader title={t('transcription.assignProjectTitle')} description={t('transcription.assignProjectBody')} />
        <DialogBody>
          <form data-project-assignment onSubmit={handleSubmit} className="flex flex-col gap-4">
            <Input
              aria-label={t('recording.formProjectLabel')}
              disabled={saving}
              value={value}
              onChange={(e) => setValue(e.target.value)}
              placeholder={t('recording.formProjectPlaceholder')}
              autoFocus
            />

            {existingProjects.length > 0 && (
              <div className="flex flex-col gap-2">
                <span className="text-[11px] font-semibold text-text-muted uppercase tracking-wider">
                  {t('recording.formProjectLabel')}
                </span>
                <div className="flex flex-wrap gap-2 max-h-32 overflow-y-auto p-1 border border-border-subtle/30 rounded-lg">
                  {existingProjects.map((proj) => (
                    <button
                      key={proj}
                      type="button"
                      disabled={saving}
                      aria-pressed={value === proj}
                      onClick={() => setValue(proj)}
                      className={`text-xs px-2.5 py-1 rounded-full border transition-all cursor-pointer ${
                        value === proj
                          ? 'bg-accent/20 border-accent text-accent font-semibold'
                          : 'bg-bg-hover border-border-subtle text-text-secondary hover:text-text-primary hover:border-border-focus'
                      }`}
                    >
                      {proj}
                    </button>
                  ))}
                </div>
              </div>
            )}

            <div className="flex items-center justify-end gap-3 border-t border-border-subtle pt-4 mt-2">
              <Button type="button" variant="secondary" disabled={saving} onClick={onCancel}>
                {t('common.cancel')}
              </Button>
              <Button type="submit" isLoading={saving}>
                {t('transcription.save')}
              </Button>
            </div>
          </form>
        </DialogBody>
      </DialogContent>
    </Dialog>
  );
}

export default ProjectPromptModal;
