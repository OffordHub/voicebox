import { useQuery } from '@tanstack/react-query';
import { Loader2, Sparkles } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { apiClient } from '@/lib/api/client';
import type { LikenessResponse, VoiceDifference } from '@/lib/api/types';
import { cn } from '@/lib/utils/cn';

function ScoreRing({ score }: { score: number }) {
  const r = 42;
  const c = 2 * Math.PI * r;
  const color =
    score >= 85
      ? 'stroke-emerald-500'
      : score >= 65
        ? 'stroke-accent'
        : score >= 40
          ? 'stroke-amber-500'
          : 'stroke-destructive';
  return (
    <svg viewBox="0 0 100 100" className="h-28 w-28 shrink-0" role="img" aria-label={`${score}%`}>
      <circle cx="50" cy="50" r={r} className="stroke-muted fill-none" strokeWidth="8" />
      <circle
        cx="50"
        cy="50"
        r={r}
        className={cn('fill-none transition-all', color)}
        strokeWidth="8"
        strokeLinecap="round"
        strokeDasharray={c}
        strokeDashoffset={c * (1 - score / 100)}
        transform="rotate(-90 50 50)"
      />
      <text x="50" y="55" textAnchor="middle" className="fill-foreground text-[22px] font-semibold">
        {score}%
      </text>
    </svg>
  );
}

function formatValue(d: VoiceDifference, value: number): string {
  switch (d.key) {
    case 'pitch_hz':
    case 'brightness_hz':
      return `${Math.round(value)} Hz`;
    case 'pitch_variation_st':
      return `±${value.toFixed(1)} st`;
    case 'speaking_rate_wps':
      return `${value.toFixed(1)} words/s`;
    case 'loudness_variation_db':
      return `${value.toFixed(1)} dB`;
    case 'pause_ratio':
      return `${Math.round(value * 100)}%`;
    default:
      return '';
  }
}

/** Likeness Lab report for one generated clip. */
export function LikenessDialog({
  generationId,
  onOpenChange,
}: {
  generationId: string | null;
  onOpenChange: (open: boolean) => void;
}) {
  const { t } = useTranslation();
  const { data, isLoading, error } = useQuery<LikenessResponse>({
    queryKey: ['likeness', generationId],
    queryFn: () => apiClient.getLikeness(generationId as string),
    enabled: !!generationId,
    staleTime: 5 * 60_000,
  });

  return (
    <Dialog open={!!generationId} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-xl" data-testid="likeness-dialog">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Sparkles className="h-4 w-4 text-accent" />
            {data ? t('likeness.title', { name: data.profile_name }) : t('likeness.titleGeneric')}
          </DialogTitle>
          <DialogDescription>{t('likeness.description')}</DialogDescription>
        </DialogHeader>

        {isLoading && (
          <div className="flex items-center gap-2 text-sm text-muted-foreground py-6">
            <Loader2 className="h-4 w-4 animate-spin" />
            {t('likeness.loading')}
          </div>
        )}
        {error && (
          <p className="text-sm text-destructive">
            {error instanceof Error ? error.message : String(error)}
          </p>
        )}

        {data && (
          <div className="space-y-5">
            <div className="flex items-center gap-5">
              {data.likeness.available && data.likeness.score != null ? (
                <>
                  <ScoreRing score={data.likeness.score} />
                  <div className="space-y-1">
                    <p className="font-medium" data-testid="likeness-verdict">
                      {t(`likeness.verdict.${(data.likeness.verdict ?? '').replace(/ /g, '_')}`, {
                        name: data.profile_name,
                      })}
                    </p>
                    {data.likeness.voiceprint_score != null &&
                      data.likeness.traits_score != null && (
                        <p
                          className="text-xs text-muted-foreground"
                          data-testid="likeness-subscores"
                        >
                          {t('likeness.subscores', {
                            voiceprint: data.likeness.voiceprint_score,
                            traits: data.likeness.traits_score,
                          })}
                        </p>
                      )}
                    <p className="text-xs text-muted-foreground">
                      {t('likeness.scoreExplain', { count: data.likeness.sample_count ?? 0 })}
                    </p>
                  </div>
                </>
              ) : (
                <p className="text-sm text-muted-foreground">{t('likeness.scoreUnavailable')}</p>
              )}
            </div>

            {data.differences.length > 0 ? (
              <div className="rounded-lg border divide-y text-sm" data-testid="likeness-traits">
                <div className="grid grid-cols-[1.1fr_0.8fr_0.8fr_2fr] gap-2 px-3 py-2 text-xs text-muted-foreground">
                  <span>{t('likeness.trait')}</span>
                  <span>{data.profile_name}</span>
                  <span>{t('likeness.clone')}</span>
                  <span />
                </div>
                {data.differences.map((d) => (
                  <div
                    key={d.key}
                    className={cn(
                      'grid grid-cols-[1.1fr_0.8fr_0.8fr_2fr] gap-2 px-3 py-2 items-center',
                      d.noticeable && 'bg-amber-500/5',
                    )}
                  >
                    <span className="font-medium">{t(`likeness.traits.${d.key}`, d.label)}</span>
                    <span className="tabular-nums text-muted-foreground">
                      {formatValue(d, d.real)}
                    </span>
                    <span className="tabular-nums text-muted-foreground">
                      {formatValue(d, d.generated)}
                    </span>
                    <span
                      className={cn(
                        'text-xs',
                        d.noticeable ? 'text-foreground' : 'text-muted-foreground',
                      )}
                    >
                      {d.noticeable ? '⚠️ ' : '✓ '}
                      {d.summary}
                    </span>
                  </div>
                ))}
              </div>
            ) : (
              <p className="text-sm text-muted-foreground">{t('likeness.noSamples')}</p>
            )}

            {data.tips.length > 0 && (
              <div className="space-y-1.5">
                <p className="text-sm font-medium">{t('likeness.tipsTitle')}</p>
                <ul className="space-y-1 text-sm text-muted-foreground list-disc pl-5">
                  {data.tips.map((tip) => (
                    <li key={tip}>{tip}</li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}
