import { Loader2, Scissors } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { SamplePrepareResponse } from '@/lib/api/types';

/** Explains what was kept from a recording and asks the user to check the transcript. */
export function SamplePrepNotice({
  isPreparing,
  result,
}: {
  isPreparing: boolean;
  result: SamplePrepareResponse | null;
}) {
  const { t } = useTranslation();

  if (isPreparing) {
    return (
      <div className="flex items-center gap-2 text-sm text-muted-foreground" data-testid="sample-prep-notice">
        <Loader2 className="h-4 w-4 animate-spin" />
        {t('samplePrep.preparing')}
      </div>
    );
  }
  if (!result) return null;

  return (
    <div
      className="rounded-lg border border-accent/30 bg-accent/5 p-3 text-sm space-y-1"
      data-testid="sample-prep-notice"
    >
      <div className="flex items-center gap-2 font-medium">
        <Scissors className="h-4 w-4 text-accent" />
        {result.trimmed
          ? t('samplePrep.kept', {
              kept: result.kept_seconds.toFixed(1),
              original: result.original_seconds.toFixed(1),
            })
          : t('samplePrep.keptAll', { kept: result.kept_seconds.toFixed(1) })}
      </div>
      <p className="text-muted-foreground">
        {result.transcript_status === 'ok'
          ? t('samplePrep.reviewTranscript')
          : result.transcript_status === 'downloading'
            ? t('samplePrep.whisperDownloading')
            : t('samplePrep.typeTranscript')}
      </p>
      {result.notes.map((note) => (
        <p key={note} className="text-xs text-muted-foreground">
          • {note}
        </p>
      ))}
    </div>
  );
}
