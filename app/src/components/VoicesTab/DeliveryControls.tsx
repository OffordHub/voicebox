import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Slider } from '@/components/ui/slider';
import { apiClient } from '@/lib/api/client';
import type { DeliverySettings } from '@/lib/api/types';
import { cn } from '@/lib/utils/cn';

// What the voice engine uses when nothing is set (Chatterbox on Mac).
const DEFAULTS: Required<DeliverySettings> = {
  exaggeration: 0.1,
  cfg_weight: 0.5,
  temperature: 0.8,
};

const PRESETS: { key: string; values: DeliverySettings | null }[] = [
  { key: 'default', values: null },
  { key: 'natural', values: { exaggeration: 0.45, cfg_weight: 0.5, temperature: 0.8 } },
  { key: 'animated', values: { exaggeration: 0.65, cfg_weight: 0.35, temperature: 0.85 } },
  { key: 'lively', values: { exaggeration: 0.85, cfg_weight: 0.3, temperature: 0.9 } },
  { key: 'calm', values: { exaggeration: 0.3, cfg_weight: 0.5, temperature: 0.7 } },
];

/**
 * How the voice performs: expressiveness, pacing and variation. Fixes clones
 * that sound flat ("depressed") or over-punctuated next to an animated speaker.
 */
export function DeliveryControls({
  profileId,
  delivery,
}: {
  profileId: string;
  delivery: DeliverySettings | null | undefined;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const current = { ...DEFAULTS, ...(delivery ?? {}) };
  const [draft, setDraft] = useState(current);
  useEffect(() => setDraft({ ...DEFAULTS, ...(delivery ?? {}) }), [delivery]);

  const save = useMutation({
    mutationFn: (values: DeliverySettings | null) =>
      apiClient.updateVoiceTuning(
        profileId,
        values ? { delivery: values } : { reset_delivery: true },
      ),
    onSuccess: (data) => queryClient.setQueryData(['voice-tuning', profileId], data),
  });

  const activePreset = PRESETS.find((p) =>
    p.values === null
      ? !delivery
      : !!delivery &&
        Object.entries(p.values).every(
          ([k, v]) =>
            Math.abs((delivery[k as keyof DeliverySettings] ?? -1) - (v as number)) < 0.01,
        ),
  )?.key;

  const row = (
    key: keyof DeliverySettings,
    min: number,
    max: number,
    low: string,
    high: string,
  ) => (
    <div className="space-y-1">
      <div className="flex justify-between text-xs">
        <span className="font-medium">{t(`delivery.${key}`)}</span>
        <span className="tabular-nums text-muted-foreground">{draft[key].toFixed(2)}</span>
      </div>
      <Slider
        value={[draft[key]]}
        min={min}
        max={max}
        step={0.05}
        onValueChange={([v]) => setDraft((d) => ({ ...d, [key]: v }))}
        onValueCommit={([v]) => save.mutate({ ...draft, [key]: v })}
        aria-label={t(`delivery.${key}`)}
      />
      <div className="flex justify-between text-[10px] text-muted-foreground">
        <span>{low}</span>
        <span>{high}</span>
      </div>
    </div>
  );

  return (
    <div className="space-y-2" data-testid="delivery-controls">
      <div className="text-xs font-medium">{t('delivery.title')}</div>
      <div className="flex flex-wrap gap-1.5">
        {PRESETS.map((p) => (
          <button
            key={p.key}
            type="button"
            onClick={() => save.mutate(p.values)}
            className={cn(
              'rounded-full border px-2.5 py-0.5 text-[11px] hover:bg-accent/10',
              activePreset === p.key && 'border-accent bg-accent/10',
            )}
          >
            {t(`delivery.presets.${p.key}`)}
          </button>
        ))}
      </div>
      {row('exaggeration', 0.05, 1.2, t('delivery.flat'), t('delivery.animated'))}
      {row('cfg_weight', 0.1, 1.0, t('delivery.loose'), t('delivery.deliberate'))}
      {row('temperature', 0.4, 1.2, t('delivery.steady'), t('delivery.varied'))}
      <p className="text-[11px] text-muted-foreground">{t('delivery.hint')}</p>
    </div>
  );
}
