import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Loader2, SlidersHorizontal, Trophy } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { AutoCompareDialog } from '@/components/History/AutoCompareDialog';
import { Button } from '@/components/ui/button';
import { Toggle } from '@/components/ui/toggle';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { apiClient } from '@/lib/api/client';
import { DeliveryControls } from './DeliveryControls';
import type { ReferenceMode } from '@/lib/api/types';

const ENGINE_LABELS: Record<string, string> = {
  qwen: 'Qwen3-TTS',
  chatterbox: 'Chatterbox',
  chatterbox_turbo: 'Chatterbox Turbo',
  luxtts: 'LuxTTS',
  tada: 'TADA',
  omnivoice: 'OmniVoice',
};

/** Likeness Lab results for a Persona: best model, per-model corrections, and the switch. */
export function VoiceTuningPanel({
  profileId,
  profileName,
  defaultEngine,
}: {
  profileId: string;
  profileName: string;
  defaultEngine?: string | null;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [compareOpen, setCompareOpen] = useState(false);

  const { data: tuning } = useQuery({
    queryKey: ['voice-tuning', profileId],
    queryFn: () => apiClient.getVoiceTuning(profileId),
    refetchInterval: (q) => (q.state.data?.running ? 5000 : false),
  });

  const toggle = useMutation({
    mutationFn: (enabled: boolean) =>
      apiClient.updateVoiceTuning(profileId, { auto_correct: enabled }),
    onSuccess: (data) => queryClient.setQueryData(['voice-tuning', profileId], data),
  });
  const applySuggestion = useMutation({
    mutationFn: () => apiClient.updateVoiceTuning(profileId, { use_suggestion: true }),
    onSuccess: (data) => {
      queryClient.setQueryData(['voice-tuning', profileId], data);
      queryClient.invalidateQueries({ queryKey: ['profiles'] });
    },
  });
  const setMode = useMutation({
    mutationFn: (mode: ReferenceMode) =>
      apiClient.updateVoiceTuning(profileId, { reference_mode: mode }),
    onSuccess: (data) => queryClient.setQueryData(['voice-tuning', profileId], data),
  });

  const corrections = Object.entries(tuning?.corrections ?? {});
  const best = tuning?.auto_tuned;

  return (
    <div className="rounded-lg border p-3 space-y-3" data-testid="voice-tuning-panel">
      <div className="flex items-center gap-2 text-sm font-medium">
        <SlidersHorizontal className="h-4 w-4 text-accent" />
        {t('voiceTuning.title')}
      </div>

      {tuning?.variant && (
        <p
          className="text-xs rounded-md bg-accent/10 px-2 py-1.5"
          data-testid="voice-tuning-variant"
        >
          {t('voiceTuning.variant', {
            parent: tuning.variant.parent_name,
            pitch:
              tuning.variant.pitch_semitones === 0
                ? t('character.pitchNormal')
                : t('character.semitones', {
                    n:
                      tuning.variant.pitch_semitones > 0
                        ? `+${tuning.variant.pitch_semitones}`
                        : tuning.variant.pitch_semitones,
                  }),
            speed:
              Math.abs(tuning.variant.stretch - 1) < 0.005
                ? t('character.speedNormal')
                : t(tuning.variant.stretch > 1 ? 'character.faster' : 'character.slower', {
                    pct: Math.round(Math.abs(tuning.variant.stretch - 1) * 100),
                  }),
          })}
        </p>
      )}

      {tuning?.running_auto && (
        <p className="flex items-center gap-2 text-xs text-muted-foreground">
          <Loader2 className="h-3.5 w-3.5 animate-spin" />
          {t('voiceTuning.autoRunning', { name: profileName })}
        </p>
      )}

      {best ? (
        <p className="text-xs text-muted-foreground" data-testid="voice-tuning-best">
          <Trophy className="inline h-3.5 w-3.5 mr-1 text-emerald-600" />
          {t(best.applied ? 'voiceTuning.best' : 'voiceTuning.suggested', {
            model: best.label,
            score: best.score,
          })}
          {defaultEngine === best.engine
            ? ` ${t('voiceTuning.isDefault')}`
            : defaultEngine
              ? ` ${t('voiceTuning.defaultIs', { model: ENGINE_LABELS[defaultEngine] ?? defaultEngine })}`
              : ''}
          {defaultEngine !== best.engine && (
            <button
              type="button"
              className="ml-1 underline text-foreground"
              onClick={() => applySuggestion.mutate()}
              data-testid="use-suggestion"
            >
              {t('voiceTuning.useSuggestion')}
            </button>
          )}
        </p>
      ) : (
        !tuning?.running_auto && (
          <p className="text-xs text-muted-foreground">{t('voiceTuning.notYet')}</p>
        )
      )}

      <div className="space-y-1">
        <div className="text-xs font-medium">{t('voiceTuning.referenceTitle')}</div>
        <Select
          value={tuning?.reference_mode ?? 'all'}
          onValueChange={(v) => setMode.mutate(v as ReferenceMode)}
        >
          <SelectTrigger className="h-8 text-xs" data-testid="reference-mode-select">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {(['all', 'extended', 'focused'] as const).map((m) => (
              <SelectItem key={m} value={m} className="text-xs">
                {t(`voiceTuning.reference.${m}`)}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <p className="text-[11px] text-muted-foreground">{t('voiceTuning.referenceHint')}</p>
      </div>

      <DeliveryControls profileId={profileId} delivery={tuning?.delivery} />

      {corrections.length > 0 && (
        <div className="space-y-1.5">
          <div className="flex items-center justify-between gap-2">
            <label htmlFor={`auto-correct-${profileId}`} className="text-xs font-medium">
              {t('voiceTuning.autoCorrect')}
            </label>
            <Toggle
              id={`auto-correct-${profileId}`}
              checked={tuning?.auto_correct ?? true}
              onCheckedChange={(v) => toggle.mutate(v)}
            />
          </div>
          <ul className="space-y-0.5 text-xs text-muted-foreground">
            {corrections.map(([engine, corr]) => (
              <li key={engine}>
                <span className="text-foreground">{ENGINE_LABELS[engine] ?? engine}:</span>{' '}
                {corr.summary}
              </li>
            ))}
          </ul>
        </div>
      )}

      <Button
        type="button"
        variant="outline"
        size="sm"
        className="w-full"
        onClick={() => setCompareOpen(true)}
      >
        <Trophy className="h-4 w-4 mr-2" />
        {t('voiceTuning.compare')}
      </Button>
      <AutoCompareDialog
        profileId={profileId}
        profileName={profileName}
        open={compareOpen}
        onOpenChange={(o) => {
          setCompareOpen(o);
          if (!o) {
            queryClient.invalidateQueries({ queryKey: ['voice-tuning', profileId] });
            queryClient.invalidateQueries({ queryKey: ['profiles'] });
          }
        }}
      />
    </div>
  );
}
